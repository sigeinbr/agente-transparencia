"""Converte a base de dados aberta do PNTP (ATRICON) nos arquivos que o Avaliador usa em app/dados.

Fonte: https://pntp.atricon.org.br/dados-abertos/  (um ZIP por ciclo, ex.: dados_pntp_2026.zip)

Uso:  python ferramentas/atualizar_dados_pntp.py <caminho do zip> [ano]
  - ciclo atual (o CICLO de app/oficial.py): gera avaliacoes_, respostas_, etapas_ e datas_<ano>.json.gz
  - ciclos anteriores: gera avaliacoes_ e etapas_<ano>.json.gz (usados no histórico do órgão)

Arquivos gerados (em app/dados):
  avaliacoes_<ano>.json.gz  {entidade_id: {nome, uf, poder, esfera, indice, nivel, essenciais, site,
                             etapas: {avaliacao|validacao|revisao: {indice, nivel}}}}
  respostas_<ano>.json.gz   {entidade_id: {criterio: letras dos itens (maiúscula = atende), "_l": {criterio: link}}}
  etapas_<ano>.json.gz      {"entidades": {entidade_id: {criterio: "AVRF"}},
                             "aceite_tribunal": {"UF|poder|criterio" ou "UF|poder|criterio|tipo de página": [aceitos, total]},
                             "taxas_itens_uf": {"UF|poder|criterio|item": [aprovados, total]}}
                            A=órgão (autoavaliação), V=Tribunal (validação), R=ATRICON (revisão/garantia da qualidade),
                            F=final; cada letra T (sim), F (não) ou N (sem resposta) — só o item Disponibilidade
  datas_<ano>.json.gz       {entidade_id: [primeira, última data de resposta do órgão]}
"""
import datetime
import gzip
import io
import json
import os
import re
import sys
import time
import zipfile

import openpyxl

PASTA_DADOS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "dados")
LETRA = {"Disponibilidade": "D", "Atualidade": "A", "Série Histórica": "S", "Gravação de Relatórios": "G",
         "Filtros de Pesquisa": "F"}


def _sn(v):
    s = str(v).strip().lower()
    return "T" if s == "true" else ("F" if s == "false" else "N")


def _txt(v):
    """A planilha de avaliações vem com acentos trocados (UTF-8 lido como Mac Roman: "C√¢mara"); desfaz quando for o caso."""
    if v is None:
        return None
    s = str(v)
    if any(m in s for m in ("√", "Ã", "‚Ä")):
        for enc in ("mac_roman", "latin-1"):
            try:
                return s.encode(enc).decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                pass
    return s


def _num(v):
    try:
        return round(float(str(v).replace(",", ".")), 2)
    except (TypeError, ValueError):
        return None


def tipo_evidencia(link):
    """Classifica o link de evidência: o rigor do Tribunal muda conforme o tipo de página."""
    u = str(link or "").strip().split()[0].lower() if link else ""
    if not u.startswith("http"):
        return "sem_link"
    if re.search(r"\.(pdf|docx?|odt|xlsx?|ods|csv)(\?|$)", u):
        return "documento"
    if "betha.cloud" in u:
        if re.search(r"/(consultas?|agrupador|incorporacao)/", u):
            return "betha_consulta"
        if re.search(r"#/[^/]+=*/?$", u) or u.rstrip("/").endswith("betha.cloud"):
            return "pagina_inicial"
        return "betha_pagina"
    caminho = re.sub(r"^https?://[^/]+", "", u).split("#")[0].split("?")[0].strip("/")
    if caminho in ("", "index.php", "index.html", "portal", "site", "home"):
        return "pagina_inicial"
    return "site_pagina"


def _gravar(nome, dados):
    caminho = os.path.join(PASTA_DADOS, nome)
    with gzip.open(caminho, "wt", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, separators=(",", ":"))
    print("  gravado %s (%.1f MB)" % (nome, os.path.getsize(caminho) / 1e6), flush=True)


def _linhas(z, nome):
    wb = openpyxl.load_workbook(io.BytesIO(z.read(nome)), read_only=True)
    it = wb.worksheets[0].iter_rows(values_only=True)
    cab = {c: i for i, c in enumerate(next(it))}
    for row in it:
        yield cab, row


def converter(caminho_zip, ano=None, completo=None):
    z = zipfile.ZipFile(caminho_zip)
    if ano is None:
        m = re.search(r"(20\d\d)", os.path.basename(caminho_zip))
        ano = int(m.group(1)) if m else datetime.date.today().year
    if completo is None:
        sys.path.insert(0, os.path.join(os.path.dirname(PASTA_DADOS)))
        try:
            import oficial
            completo = ano == oficial.CICLO
        except Exception:
            completo = True
    print("Ciclo %d — %s" % (ano, "base completa" if completo else "histórico (avaliações e etapas)"), flush=True)

    # 1) avaliações: uma linha por órgão
    nome_av = next(n for n in z.namelist() if re.search(r"avaliacoes_pntp_\d+\.xlsx$", n))
    av = {}
    for cab, row in _linhas(z, nome_av):
        g = lambda c: _txt(row[cab[c]]) if c in cab else None
        ent = str(g("entidade_id"))
        etapas = {}
        for et in ("avaliacao", "validacao", "revisao"):
            if g("indice_" + et) not in (None, ""):
                etapas[et] = {"indice": _num(g("indice_" + et)), "nivel": g("nivel_" + et)}
        av[ent] = {"nome": g("nome"), "uf": g("uf"), "poder": g("poder"), "esfera": g("esfera"),
                   "indice": _num(g("indice_final")), "nivel": g("nivel_final"),
                   "essenciais": _num(g("essenciais_revisao") or g("essenciais_validacao") or g("essenciais_avaliacao")),
                   "site": g("site"), "etapas": etapas}
    _gravar("avaliacoes_%d.json.gz" % ano, av)

    # 2) respostas: uma planilha por estado
    resp, etapas, datas, aceite = {}, {}, {}, {}
    for nome in sorted(n for n in z.namelist() if "/respostas/" in n and n.endswith(".xlsx")):
        t0 = time.time()
        for cab, row in _linhas(z, nome):
            ent = str(row[cab["entidade_id"]])
            m = re.match(r"\s*(\d+\.\d+)", str(row[cab["criterio_texto"]]))
            if not m:
                continue
            cid, letra = m.group(1), LETRA.get(row[cab["item_avaliacao"]], "?")
            fim = _sn(row[cab["resposta_final"]])
            if completo:
                e = resp.setdefault(ent, {})
                e[cid] = e.get(cid, "") + (letra if fim == "T" else letra.lower())
                if letra == "D" and not e.get("_l", {}).get(cid):
                    lk = row[cab["links_final"]] if "links_final" in cab else None
                    if lk:
                        e.setdefault("_l", {})[cid] = str(lk).split("\n")[0][:200]
                d = row[cab["created_at"]] if "created_at" in cab else None
                if d:
                    ds = d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d)[:10]
                    par = datas.setdefault(ent, [ds, ds])
                    par[0], par[1] = min(par[0], ds), max(par[1], ds)
            if letra != "D":
                continue
            a = _sn(row[cab["resposta_avaliacao"]])
            lk_av = row[cab["links_avaliacao"]] if "links_avaliacao" in cab else None
            v = _sn(row[cab["resposta_validacao"]]) if "resposta_validacao" in cab else "N"
            r = _sn(row[cab["resposta_revisao"]]) if "resposta_revisao" in cab else "N"
            etapas.setdefault(ent, {})[cid] = a + v + r + fim
            if a == "T" and v != "N":
                pod = "camara" if row[cab["poder"]] == "Legislativo" else "executivo"
                tp = tipo_evidencia(lk_av)
                for k in ("%s|%s|%s" % (row[cab["uf"]], pod, cid), "%s|%s|*" % (row[cab["uf"]], pod),
                          "%s|%s|*|%s" % (row[cab["uf"]], pod, tp), "%s|%s|%s|%s" % (row[cab["uf"]], pod, cid, tp),
                          "*|%s|%s|%s" % (pod, cid, tp)):
                    par = aceite.setdefault(k, [0, 0])
                    par[0] += fim == "T"
                    par[1] += 1
        print("  %s (%ds)" % (nome.rsplit("/", 1)[-1], time.time() - t0), flush=True)
    # taxa de aprovação dos itens A, S, G, F quando a informação está disponível, por UF/poder (e por critério)
    taxas = {}
    if completo:
        for ent, crits in resp.items():
            info = av.get(ent) or {}
            if not info.get("uf"):
                continue
            pod = "camara" if info.get("poder") == "Legislativo" else "executivo"
            for cid, letras in crits.items():
                if cid.startswith("_") or "D" not in letras:
                    continue
                for l in letras:
                    if l.upper() == "D":
                        continue
                    for k in ("%s|%s|*|%s" % (info["uf"], pod, l.upper()), "%s|%s|%s|%s" % (info["uf"], pod, cid, l.upper())):
                        par = taxas.setdefault(k, [0, 0])
                        par[0] += l.isupper()
                        par[1] += 1
    _gravar("etapas_%d.json.gz" % ano, {"entidades": etapas, "aceite_tribunal": aceite, "taxas_itens_uf": taxas})
    if completo:
        _gravar("respostas_%d.json.gz" % ano, resp)
        _gravar("datas_%d.json.gz" % ano, datas)
    print("Concluído: %d órgãos." % len(av), flush=True)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    converter(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else None)
