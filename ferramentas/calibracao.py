"""Calibração do Avaliador com as notas oficiais do PNTP.

  python ferramentas/calibracao.py rodar [rapidas|completas|todas] [limite] [parte=K/N]
      parte=K/N divide a fila em N partes e roda só a K-ésima (1 a N): N janelas com partes diferentes
      avaliam N órgãos ao mesmo tempo (cada uma abre o seu navegador).
      Avalia os órgãos de ferramentas/lista_calibracao.csv que ainda não foram avaliados (pula os já feitos;
      pode ser interrompido e retomado). Salva em relatorios/calibracao/.
        completa = avaliação inteira (15 a 25 min por órgão): mede a nota
        rapida   = só as páginas que o PNTP registrou como evidência (2 a 3 min): mede a leitura dos itens
  python ferramentas/calibracao.py analisar
      Compara tudo o que foi avaliado (relatorios/ e relatorios/calibracao/) com o PNTP e gera
      relatorios/calibracao/resultado_<data>.html com o erro das notas e sugestões de ajuste.
      Os itens (atualidade etc.) são comparados na DATA DA RESPOSTA OFICIAL, para não contar como erro
      o que mudou no portal depois da avaliação do PNTP.
  python ferramentas/calibracao.py recalibrar
      Recalcula, com as regras de hoje, a diferença nota oficial − nota provável de cada órgão já avaliado por
      completo (coletas salvas em relatorios/) e grava um evento de aprendizado com essas diferenças e a nota
      técnica de cada órgão. É o que a faixa provável usa. Rodar depois de mudar regras ou o desconto do Tribunal.
"""
import collections
import csv
import datetime
import glob
import html
import json
import os
import re
import statistics
import sys
import time

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RAIZ, "app"))
import avaliacao  # noqa: E402
import oficial  # noqa: E402

# a nota prevista é comparada com a nota oficial do ciclo atual: o histórico usado nela tem de ser do ciclo anterior
avaliacao.PREVER_COM_CICLO = oficial.CICLO - 1
PASTA_CAL = os.path.join(RAIZ, "relatorios", "calibracao")
LISTA = os.path.join(RAIZ, "ferramentas", "lista_calibracao.csv")


def _slug(t):
    import unicodedata
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def _log(msg):
    print(time.strftime("%H:%M:%S ") + str(msg), flush=True)


def rodar(quais="todas", limite=None, parte=None):
    import avaliacao
    import robo
    os.makedirs(PASTA_CAL, exist_ok=True)
    with open(LISTA, encoding="utf-8-sig") as f:
        lista = list(csv.DictReader(f, delimiter=";"))
    feitos = {os.path.basename(p).split("_", 1)[1].rsplit(".", 1)[0] for p in glob.glob(os.path.join(PASTA_CAL, "*_*.json"))}
    fila = [x for x in lista if quais == "todas" or x["modo"] == quais.rstrip("s")]
    fila = [x for x in fila if "%s-%s_%s_%s" % (_slug(x["cidade"]), x["uf"].lower(), x["poder"], x["modo"]) not in feitos]
    if parte:  # "2/4": segunda de quatro partes, intercaladas para repartir completas e rápidas por igual
        k, n = (int(x) for x in str(parte).split("/"))
        fila = fila[k - 1::n]
    if limite and int(limite) > 0:
        fila = fila[:int(limite)]
    _log("%d órgãos na fila de calibração" % len(fila))
    for i, x in enumerate(fila, 1):
        nome = "%s_%s-%s_%s_%s" % (datetime.date.today().isoformat(), _slug(x["cidade"]), x["uf"].lower(), x["poder"], x["modo"])
        _log("(%d/%d) %s/%s %s — %s" % (i, len(fila), x["cidade"], x["uf"], x["poder"], x["modo"]))
        try:
            r = robo.Robo(x["cidade"], x["uf"], x["poder"], None, False, lambda m: None)
            if x["modo"] == "rapida":
                coleta = r.verificar_rapido()
                res = avaliacao.avaliar(coleta)
            else:
                coleta = r.executar()
                res = avaliacao.avaliar(coleta)
                res = avaliacao.pos_processar(res, coleta, PASTA_CAL, nome)  # também alimenta o aprendizado
                with open(os.path.join(PASTA_CAL, nome + ".html"), "w", encoding="utf-8") as f:
                    f.write(avaliacao.gerar_html(res))
            with open(os.path.join(PASTA_CAL, nome + ".json"), "w", encoding="utf-8") as f:
                json.dump({"modo": x["modo"], "resultado": res, "coleta": coleta}, f, ensure_ascii=False, default=str)
            of = res.get("oficial") or {}
            _log("   técnica %.1f | provável %s | oficial %s" % (res["indice"], res.get("indice_provavel"), of.get("indice")))
        except Exception as erro:
            _log("   erro: %s" % erro)
    _log("Fim. Rode 'analisar' para ver o resultado.")


def _data_oficial(of):
    d = (of or {}).get("datas")
    try:
        return datetime.date.fromisoformat(d[1]) if d else None
    except (TypeError, ValueError):
        return None


def analisar():
    import avaliacao
    import oficial
    arquivos = sorted(glob.glob(os.path.join(RAIZ, "relatorios", "*.json")) + glob.glob(os.path.join(PASTA_CAL, "*.json")))
    notas, itens, etapas = [], collections.defaultdict(collections.Counter), collections.Counter()
    disp = collections.defaultdict(collections.Counter)  # disponibilidade por critério: robô × PNTP
    vistos = set()
    for arq in arquivos:
        try:
            with open(arq, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            continue
        col = d.get("coleta")
        if not col or not col.get("cidade"):
            continue
        of = oficial.buscar(col["cidade"], col["uf"], col["poder"])
        if not of or of.get("indice") is None:
            continue
        modo = d.get("modo") or col.get("modo") or "completa"
        chave = (col["cidade"], col["uf"], col["poder"], modo)
        if chave in vistos:
            continue  # o mais recente de cada órgão (arquivos em ordem de data, o último vence)
        vistos.add(chave)
        data_col = (d.get("resultado") or {}).get("data")
        hoje = datetime.date.fromisoformat(data_col) if data_col else datetime.date.today()
        # nota: na data da coleta; itens: na data da resposta oficial (item 4)
        if modo == "completa":
            r = avaliacao.avaliar(dict(col), hoje)
            fx = r.get("faixa") or {}
            et = (r.get("oficial") or {}).get("etapas") or {}
            notas.append({"orgao": "%s/%s %s" % (col["cidade"], col["uf"], col["poder"]), "tecnica": r["indice"],
                          "provavel": fx.get("provavel", r.get("indice_provavel")), "min": fx.get("min"), "max": fx.get("max"),
                          "oficial": of["indice"], "pontos": et.get("pontos", {})})
        data_of = _data_oficial(of) or hoje
        r2 = avaliacao.avaliar(dict(col), data_of)
        if modo == "completa":
            for x in r2["resultados"]:
                letras = of["criterios"].get(x["id"])
                if letras is None or x["status"] == "manual":
                    continue
                disp[x["id"]][_classe_d(x["status"] in ("atende", "parcial"), "D" in letras,
                                        (of.get("etapas") or {}).get(x["id"], ""))] += 1
        for x in r2["resultados"]:
            letras = of["criterios"].get(x["id"])
            if not letras or "D" not in letras or x["status"] not in ("atende", "parcial"):
                continue
            if modo == "rapida" and not any(x["id"] in (n.get("criterios_oficiais") or []) for n in col["nos"]
                                            if n.get("url") == x.get("evidencia")):
                continue  # na verificação rápida, só compara quando o robô leu a mesma página do PNTP
            for item, (ok, det) in x["itens"].items():
                if item == "D":
                    continue
                rb = "T" if ok is True else ("?" if ok is None else "F")
                itens[(x["id"], item)][(rb, item in letras)] += 1
                etapas[(item, rb, item in letras)] += 1
    _relatorio(notas, itens, etapas, len(vistos), disp)


def _classe_d(robo, pntp, etapa):
    """Por que robô e PNTP concordam ou discordam sobre a disponibilidade de um critério.
    etapa: código de 4 letras do PNTP (órgão, Tribunal, ATRICON, final), T = sim."""
    if robo and pntp:
        return "ambos_sim"
    if not robo and not pntp:
        return "ambos_nao"
    if not robo:
        return "robo_nao_achou"          # erro do robô: o PNTP aceitou e ele não encontrou
    if not etapa or etapa[0] != "T":
        return "orgao_nao_declarou"      # o robô achou; o órgão não declarou (não é erro do robô)
    return "tribunal_recusou"            # o órgão declarou e o Tribunal recusou (conteúdo insuficiente?)


def _relatorio(notas, itens, etapas, n_orgaos, disp=None):
    disp = disp or {}
    os.makedirs(PASTA_CAL, exist_ok=True)
    e = lambda x: html.escape(str(x))
    linhas_notas = "".join(
        "<tr><td>%s</td><td>%.1f</td><td>%.1f</td><td>%.1f – %.1f</td><td>%.2f</td><td>%+.1f</td><td>%s</td></tr>" % (
            e(n["orgao"]), n["tecnica"], n["provavel"] or 0, n["min"] or 0, n["max"] or 0, n["oficial"],
            (n["provavel"] or 0) - n["oficial"], "sim" if (n["min"] or 0) <= n["oficial"] <= (n["max"] or 100) else "não")
        for n in sorted(notas, key=lambda n: -abs((n["provavel"] or 0) - n["oficial"])))
    if notas:
        err_t = statistics.mean(abs(n["tecnica"] - n["oficial"]) for n in notas)
        err_p = statistics.mean(abs((n["provavel"] or 0) - n["oficial"]) for n in notas)
        dentro = sum((n["min"] or 0) <= n["oficial"] <= (n["max"] or 100) for n in notas)
        comp = collections.Counter()
        for n in notas:
            comp.update(n["pontos"])
        resumo = ("<p><b>%d avaliações completas.</b> Erro médio: nota técnica %.1f pontos; nota provável %.1f pontos. "
                  "Oficial dentro da faixa: %d de %d. Diferença média por órgão: %s.</p>") % (
            len(notas), err_t, err_p, dentro, len(notas),
            "; ".join("%s %+.1f" % (k.replace("_", " "), v / len(notas)) for k, v in comp.items()))
    else:
        resumo = "<p>Nenhuma avaliação completa com nota oficial ainda.</p>"
    # sugestões: itens em que o robô diz "não" e o PNTP "sim" com frequência
    sug = []
    for (cid, item), c in itens.items():
        fneg, total = c[("F", True)], sum(c.values())
        if fneg >= 3 and fneg / max(1, c[("F", True)] + c[("F", False)]) >= 0.7:
            sug.append((fneg, cid, item, total, c[("F", False)]))
    linhas_sug = "".join("<tr><td>%s</td><td>%s</td><td>%d</td><td>%d</td><td>%d</td><td>incluir \"%s\" em itens_presumidos do critério</td></tr>" % (
        e(cid), item, fn, ff, tot, item) for fn, cid, item, tot, ff in sorted(sug, reverse=True))
    conf = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%d</td></tr>" % (
        it, rb, "sim" if of else "não", v) for (it, rb, of), v in sorted(etapas.items()))
    cols = ("ambos_sim", "ambos_nao", "robo_nao_achou", "orgao_nao_declarou", "tribunal_recusou")
    linhas_d = "".join("<tr><td>%s</td>%s<td>%d</td></tr>" % (e(cid), "".join("<td>%d</td>" % c[k] for k in cols), sum(c.values()))
                       for cid, c in sorted(disp.items(), key=lambda kv: -(kv[1]["robo_nao_achou"] + kv[1]["tribunal_recusou"])))
    # resumo em JSON, para comparar calibrações e regras
    with open(os.path.join(PASTA_CAL, "resultado_%s.json" % datetime.date.today().isoformat()), "w", encoding="utf-8") as f:
        json.dump({"notas": notas, "disponibilidade": {k: dict(v) for k, v in disp.items()}, "orgaos": n_orgaos},
                  f, ensure_ascii=False, indent=1)
    saida = os.path.join(PASTA_CAL, "resultado_%s.html" % datetime.date.today().isoformat())
    with open(saida, "w", encoding="utf-8") as f:
        f.write("""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8"><title>Calibração</title>
<style>body{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#222}table{border-collapse:collapse;margin:8px 0 24px}
th,td{border-bottom:1px solid #ddd;padding:5px 9px;font-size:13px;text-align:left}th{background:#f0f2f5}</style></head><body>
<h1>Calibração com o PNTP — %s</h1><p>%d órgãos comparados.</p>%s
<h2>Notas (avaliações completas)</h2><table><tr><th>Órgão</th><th>Técnica</th><th>Provável</th><th>Faixa</th><th>Oficial</th><th>Provável − oficial</th><th>Dentro da faixa</th></tr>%s</table>
<h2>Disponibilidade por critério: robô × PNTP (avaliações completas, na data da resposta oficial)</h2>
<p>Erro do robô: <b>robô não achou</b> (o PNTP aceitou). Não é erro do robô: <b>órgão não declarou</b> o que publica.
<b>Tribunal recusou</b>: o órgão declarou e o Tribunal não aceitou (em geral falta algum dado exigido).</p>
<table><tr><th>Critério</th><th>Ambos sim</th><th>Ambos não</th><th>Robô não achou</th><th>Órgão não declarou</th><th>Tribunal recusou</th><th>Casos</th></tr>%s</table>
<h2>Itens que o robô recusa e o PNTP aceita (na data da resposta oficial)</h2>
<table><tr><th>Critério</th><th>Item</th><th>Robô não / PNTP sim</th><th>Robô não / PNTP não</th><th>Comparações</th><th>Sugestão</th></tr>%s</table>
<h2>Leitura dos itens: robô × PNTP</h2><table><tr><th>Item</th><th>Robô (T sim, F não, ? conferir)</th><th>PNTP aceitou</th><th>Casos</th></tr>%s</table>
</body></html>""" % (datetime.date.today().strftime("%d/%m/%Y"), n_orgaos, resumo, linhas_notas, linhas_d or "<tr><td colspan=7>Nenhuma.</td></tr>", linhas_sug or "<tr><td colspan=6>Nenhuma.</td></tr>", conf))
    print("Resultado em", saida)
    return saida


def recalibrar():
    import aprendizado
    import avaliacao
    import oficial
    arqs = sorted(glob.glob(os.path.join(PASTA_CAL, "*_completa.json"))) + sorted(glob.glob(os.path.join(RAIZ, "relatorios", "*.json")))
    vistos, saida = set(), {}
    for a in sorted(arqs, key=os.path.getmtime, reverse=True):  # a coleta mais recente de cada órgão
        try:
            d = json.load(open(a, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        col = d.get("coleta") if isinstance(d, dict) else None
        if not col or not col.get("nos") or col.get("site_bloqueado"):
            continue
        chave = aprendizado.chave_orgao(col.get("cidade"), col.get("uf"), col.get("poder"))
        if chave in vistos:
            continue
        vistos.add(chave)
        of = oficial.buscar(col.get("cidade"), col.get("uf"), col.get("poder"))
        if not of or of.get("indice") is None:
            continue
        data = (d.get("resultado") or {}).get("data")
        r = avaliacao.avaliar(dict(col), datetime.date.fromisoformat(data) if data else datetime.date.today())
        saida[chave] = {"diferenca": round(of["indice"] - r["indice_provavel"], 2), "tecnica": r["indice"]}
        print("%-45s técnica %5.1f  provável sem faixa %5.1f  oficial %5.2f" % (chave, r["indice"], r["indice_provavel"], of["indice"]))
    atuais = aprendizado.residuos()
    mudou = {k: v for k, v in saida.items() if (atuais.get(k) or {}).get("diferenca") != v["diferenca"]
             or (atuais.get(k) or {}).get("tecnica") != v["tecnica"]}
    if mudou:
        aprendizado._gravar_evento("recalibracao", residuos=mudou)
    print("%d órgãos recalibrados (%d mudaram)." % (len(saida), len(mudou)))
    return mudou


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "rodar":
        args = [a for a in sys.argv[2:] if not a.startswith("parte=")]
        parte = next((a.split("=", 1)[1] for a in sys.argv[2:] if a.startswith("parte=")), None)
        rodar(*(args[:2]), parte=parte)
    elif cmd == "analisar":
        analisar()
    elif cmd == "recalibrar":
        recalibrar()
    else:
        print(__doc__)
