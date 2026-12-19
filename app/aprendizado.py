"""Aprendizado do Avaliador de Transparência.

O sistema aprende de três formas, e nada muda nas regras sem aprovação:

1. Com a avaliação oficial do PNTP, a cada avaliação: guarda o nome das páginas que o PNTP aceitou
   (e que o robô confirmou que existem) e das páginas que o robô aceitou e o PNTP recusou.
   Quando um nome se repete em vários órgãos, vira uma PROPOSTA de regra.
2. Com a correção da equipe no relatório ("o robô acertou" / "o robô errou" / "o link certo é…").
3. Memória por órgão: onde cada informação estava na última avaliação (ou onde a equipe indicou).
   Na próxima avaliação o robô confere esses endereços primeiro.

Como fica guardado (pasta "aprendizado", que vai para o Git):

  eventos/AAAA-MM/*.json   um arquivo NOVO para cada avaliação, correção ou decisão sobre regra. Nenhum arquivo é
                           alterado depois de criado: duas pessoas podem aprender ao mesmo tempo, em computadores
                           diferentes, e o Git junta tudo sem conflito.
  memoria.json, observacoes.json, correcoes.json, residuos.json, regras.json
                           base inicial (aprendizado até 18/12/2026). Só são lidos, nunca mais gravados.

A memória, as observações, as correções, os resíduos e as regras de hoje são recalculados juntando a base com
todos os eventos, em ordem de data. Arquivo ilegível (ex.: marcas de conflito do Git) faz o aprendizado PARAR
com um aviso: nunca é tratado como vazio, o que apagaria o histórico na gravação seguinte.
"""
import copy
import datetime
import json
import os
import re
import unicodedata
import uuid

PASTA_APP = os.path.dirname(os.path.abspath(__file__))
PASTA = os.path.join(os.path.dirname(PASTA_APP), "aprendizado")

# quantos órgãos diferentes precisam confirmar um nome de página para ele virar proposta
MIN_ORGAOS = 4
# proporção mínima de concordância para propor (o restante pode ser erro do avaliador ou mudança no portal)
MIN_CONCORDANCIA = 0.8

GENERICOS = {"pagina inicial", "inicio", "home", "transparencia", "portal da transparencia", "acessar", "clique aqui",
             "saiba mais", "ver mais", "abrir", "download", "baixar", "consultar", "consulta", "link", "aqui", "voltar",
             "menu", "mais informacoes", "publicacoes", "documentos", "arquivos", "anexos", "detalhes", "visualizar"}

# arquivos da base inicial e o formato de cada um
BASE = {"observacoes": dict, "memoria": dict, "correcoes": list, "residuos": dict, "regras": dict}


class AprendizadoCorrompido(Exception):
    """Um arquivo do aprendizado não pôde ser lido. O aprendizado para até alguém corrigir o arquivo."""


def norm(t):
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9/ ]+", " ", t)).strip()


def chave_orgao(cidade, uf, poder):
    return "%s-%s_%s" % (re.sub(r"[^a-z0-9]+", "-", norm(cidade)).strip("-"), (uf or "").lower(), poder)


def _arq(nome):
    return os.path.join(PASTA, nome)


def _pasta_eventos():
    return os.path.join(PASTA, "eventos")


def _ler_json(caminho, tipo):
    """Lê um arquivo do aprendizado. Arquivo que não existe = vazio; arquivo que existe e está quebrado = erro."""
    if not os.path.exists(caminho):
        return tipo()
    texto = ""
    try:
        with open(caminho, encoding="utf-8") as f:
            texto = f.read()
        dados = json.loads(texto)
    except (OSError, ValueError, UnicodeDecodeError) as erro:
        conflito = " Ele tem marcas de conflito do Git (<<<<<<<)." if "<<<<<<<" in texto else ""
        raise AprendizadoCorrompido(
            "O arquivo %s está ilegível.%s O aprendizado foi pausado para não perder dados: restaure o arquivo pelo "
            "histórico do Git (GitHub Desktop > History) ou peça ajuda. Detalhe: %s"
            % (os.path.relpath(caminho, os.path.dirname(PASTA)), conflito, str(erro)[:200]))
    if not isinstance(dados, tipo):
        raise AprendizadoCorrompido("O arquivo %s não está no formato esperado." % os.path.relpath(caminho, os.path.dirname(PASTA)))
    return dados


def _canon(u):
    u = (u or "").strip()
    return re.sub(r"/+$", "", re.sub(r"^https?://(www\.)?", "", u.split("?")[0] if "#/" not in u else u)).lower()


def frase_do_no(no):
    """Nome curto que identifica a página: o texto do link clicado ou o título da página."""
    for t in (no.get("texto_link"), no.get("titulo")):
        f = norm(t)
        f = re.sub(r"^(portal da transparencia|transparencia)\s*[-|:/]?\s*", "", f).strip()
        if re.match(r"(link oficial|memoria)\b", f):
            continue  # rótulos criados pelo próprio robô, não são nome de página
        if 4 <= len(f) <= 70 and len(f.split()) <= 9 and f not in GENERICOS and not re.fullmatch(r"[\d /]+", f):
            return f
    return None


# ------------------------------------------------------------------ eventos

def _gravar_evento(tipo, **dados):
    """Cria um arquivo novo para o evento. Nome único (data e hora + código aleatório): nunca coincide com o de
    outra pessoa, então o Git nunca tem conflito na pasta de eventos."""
    agora = datetime.datetime.now()
    pasta = os.path.join(_pasta_eventos(), agora.strftime("%Y-%m"))
    os.makedirs(pasta, exist_ok=True)
    nome = "%s_%s_%s.json" % (agora.strftime("%Y%m%d-%H%M%S-%f"), tipo, uuid.uuid4().hex[:8])
    evento = dict(dados, tipo=tipo, quando=agora.strftime("%Y-%m-%d %H:%M:%S"))
    tmp = os.path.join(pasta, "." + nome + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(evento, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(pasta, nome))  # o arquivo aparece completo ou não aparece
    return nome


def _arquivos_eventos():
    """Caminhos dos eventos em ordem de data (o nome começa pela data e hora)."""
    saida = []
    for raiz, _, arquivos in os.walk(_pasta_eventos()):
        saida += [os.path.join(raiz, a) for a in arquivos if a.endswith(".json") and not a.startswith(".")]
    return sorted(saida, key=os.path.basename)


def _estado_inicial():
    est = {nome: _ler_json(_arq(nome + ".json"), tipo) for nome, tipo in BASE.items()}
    for chave in ("aprovadas",):
        est["regras"].setdefault(chave, {})
    for chave in ("ignoradas", "historico"):
        est["regras"].setdefault(chave, [])
    return est


def _aplicar(est, ev):
    """Aplica um evento ao estado, na mesma lógica que antes gravava direto nos arquivos."""
    tipo = ev.get("tipo")
    if tipo == "avaliacao":
        chave, dia = ev["orgao"], ev["quando"][:10]
        mem_org = est["memoria"].setdefault(chave, {})
        for cid, m in (ev.get("memoria") or {}).items():
            if mem_org.get(cid, {}).get("fonte") != "equipe":  # não sobrescreve o que a equipe indicou
                mem_org[cid] = {"url": m["url"], "frase": m.get("frase"), "fonte": "robo", "data": dia}
        for cid, frase, lado in ev.get("observacoes") or []:
            _marcar(est["observacoes"], cid, frase, lado, chave)
        if ev.get("residuo") is not None:
            est["residuos"][chave] = {"diferenca": ev["residuo"], "tecnica": ev.get("tecnica"), "data": dia, "base": "provavel"}
    elif tipo == "recalibracao":  # diferenças recalculadas com as regras atuais (ferramentas/calibracao.py recalibrar)
        for chave, x in (ev.get("residuos") or {}).items():
            est["residuos"][chave] = {"diferenca": x["diferenca"], "tecnica": x.get("tecnica"), "data": ev["quando"][:10],
                                      "base": "provavel"}
    elif tipo == "correcao":
        chave, cid, veredito, link = ev["orgao"], ev["criterio"], ev["veredito"], ev.get("link")
        hora = ev["quando"][:16]
        est["correcoes"].append({"orgao": chave, "criterio": cid, "veredito": veredito, "url_robo": ev.get("url_robo"),
                                 "frase": ev.get("frase"), "link": link, "relatorio": ev.get("relatorio"), "data": hora})
        mem_org = est["memoria"].setdefault(chave, {})
        if link:
            mem_org[cid] = {"url": link, "frase": None, "fonte": "equipe", "data": hora[:10]}
        elif veredito == "acertou" and ev.get("url_robo"):
            mem_org[cid] = {"url": ev["url_robo"], "frase": norm(ev.get("frase")) or None, "fonte": "equipe", "data": hora[:10]}
        elif veredito == "errou" and mem_org.get(cid) and _canon(mem_org[cid].get("url")) == _canon(ev.get("url_robo")):
            del mem_org[cid]
        frase = norm(ev.get("frase"))
        if frase and frase not in GENERICOS:
            _marcar(est["observacoes"], cid, frase, "aceitos" if veredito == "acertou" else "recusados", chave, fonte="equipe")
    elif tipo == "regra":
        acao, ident = ev["acao"], ev["id"]
        cid, tipo_r, frase = ident.split("|", 2)
        reg = est["regras"]
        if acao == "aprovar":
            lista = reg["aprovadas"].setdefault(cid, {}).setdefault(tipo_r, [])
            if frase not in lista:
                lista.append(frase)
        elif acao == "ignorar":
            if ident not in reg["ignoradas"]:
                reg["ignoradas"].append(ident)
        elif acao == "desfazer":
            lista = reg["aprovadas"].get(cid, {}).get(tipo_r, [])
            if frase in lista:
                lista.remove(frase)
        reg["historico"].append({"acao": acao, "id": ident, "data": ev["quando"][:16]})


_CACHE = {}


def estado():
    """Aprendizado de hoje: base inicial + todos os eventos. Recalcula só quando algum arquivo muda."""
    eventos = _arquivos_eventos()
    assinatura = (tuple(eventos),) + tuple(
        (os.path.getmtime(_arq(n + ".json")), os.path.getsize(_arq(n + ".json"))) if os.path.exists(_arq(n + ".json"))
        else None for n in BASE)
    if _CACHE.get("assinatura") != assinatura or _CACHE.get("pasta") != PASTA:
        est = _estado_inicial()
        for caminho in eventos:
            ev = _ler_json(caminho, dict)
            try:
                _aplicar(est, ev)
            except (KeyError, ValueError, TypeError, AttributeError) as erro:
                raise AprendizadoCorrompido("O evento %s está incompleto (%s)." % (os.path.basename(caminho), erro))
        _CACHE.update(assinatura=assinatura, pasta=PASTA, estado=est)
    return _CACHE["estado"]


# ------------------------------------------------------------------ regras aprovadas (usadas pela avaliação)

def regras_aprovadas():
    """{criterio: {"palavras": [...], "excluir": [...]}} aprovadas na tela Aprendizado."""
    return copy.deepcopy(estado()["regras"].get("aprovadas", {}))


def aplicar_regras(criterios):
    """Acrescenta aos critérios as palavras aprovadas. Não altera o criterios.json."""
    aprov = regras_aprovadas()
    if not aprov:
        return criterios
    saida = []
    for c in criterios:
        a = aprov.get(c["id"])
        if a:
            c = dict(c)
            c["palavras"] = list(c.get("palavras", [])) + [p for p in a.get("palavras", []) if p not in c.get("palavras", [])]
            c["excluir"] = list(c.get("excluir", [])) + [p for p in a.get("excluir", []) if p not in c.get("excluir", [])]
        saida.append(c)
    return saida


# ------------------------------------------------------------------ memória por órgão

def memoria_orgao(chave):
    """{criterio: {"url", "frase", "fonte": "robo"|"equipe", "data"}}"""
    return copy.deepcopy(estado()["memoria"].get(chave, {}))


def urls_erradas(chave):
    """Endereços que a equipe marcou como errados para cada critério deste órgão: o robô não os usa mais."""
    errados = {}
    for c in estado()["correcoes"]:
        if c.get("orgao") == chave and c.get("veredito") == "errou" and c.get("url_robo"):
            errados.setdefault(c["criterio"], set()).add(_canon(c["url_robo"]))
        if c.get("orgao") == chave and c.get("veredito") == "acertou" and c.get("url_robo"):
            errados.get(c["criterio"], set()).discard(_canon(c["url_robo"]))
    return errados


# ------------------------------------------------------------------ faixa provável

def residuos():
    """Diferença nota oficial − nota provável de cada órgão já avaliado (só as calculadas pela regra atual)."""
    return {k: dict(v) for k, v in estado()["residuos"].items() if v.get("base") == "provavel"}


# ------------------------------------------------------------------ aprender com uma avaliação

def registrar_avaliacao(res, coleta):
    """Chamado depois de cada avaliação. Grava um evento com a memória, as observações e a diferença para a nota
    oficial."""
    chave = chave_orgao(coleta.get("cidade"), coleta.get("uf"), coleta.get("poder"))
    if coleta.get("site_bloqueado") or not coleta.get("nos"):
        return {"orgao": chave, "aprendeu": 0}
    estado()  # confere antes se o aprendizado está legível: arquivo quebrado para tudo com aviso
    por_url = {}
    for n in coleta.get("nos", []):
        por_url.setdefault(_canon(n.get("url")), []).append(n)

    def no_valido(url):
        for n in por_url.get(_canon(url), []):
            if n.get("raiz_ok", True) is not False and not n.get("fora_do_ar") and n.get("registros") != 0:
                return n
        return None

    def frase(url):
        n = no_valido(url)
        return frase_do_no(n) if n else None

    memoria, observacoes, novas = {}, [], 0
    for r in res.get("resultados", []):
        cid, of = r["id"], r.get("oficial")
        achou = r["status"] in ("atende", "parcial")
        if achou and r.get("evidencia"):  # memória: onde o robô achou
            memoria[cid] = {"url": r["evidencia"], "frase": frase(r["evidencia"])}
        if not of:
            continue
        # o PNTP aceitou esta página: o nome dela é um bom sinal para o critério
        if of.get("atende") and of.get("link"):
            f = frase(of["link"])
            if f:
                observacoes.append([cid, f, "aceitos"])
                novas += 1
        # o robô aceitou uma página e o PNTP recusou (com outra evidência ou nenhuma)
        if achou and not of.get("atende") and r.get("evidencia") and _canon(r["evidencia"]) != _canon(of.get("link")):
            f = frase(r["evidencia"])
            if f:
                observacoes.append([cid, f, "recusados"])
                novas += 1
        # os dois concordam que a página do robô serve
        if achou and of.get("atende") and r.get("evidencia"):
            f = frase(r["evidencia"])
            if f:
                observacoes.append([cid, f, "aceitos"])
    oficial = res.get("oficial") or {}
    residuo = None
    if oficial.get("indice") is not None and res.get("indice") is not None:
        residuo = round(oficial["indice"] - res.get("indice_provavel", res["indice"]), 2)
    _gravar_evento("avaliacao", orgao=chave, memoria=memoria, observacoes=observacoes, residuo=residuo,
                   tecnica=res.get("indice"))
    return {"orgao": chave, "aprendeu": novas}


def _marcar(obs, cid, frase, lado, orgao, fonte="pntp"):
    item = obs.setdefault(cid, {}).setdefault(frase, {"aceitos": [], "recusados": [], "equipe_aceitos": [], "equipe_recusados": []})
    for k in ("equipe_aceitos", "equipe_recusados"):
        item.setdefault(k, [])
    lista = item[("equipe_" if fonte == "equipe" else "") + lado]
    if orgao not in lista:
        lista.append(orgao)
    # um órgão conta de um lado só: a decisão mais recente vale
    oposto = item[("equipe_" if fonte == "equipe" else "") + ("recusados" if lado == "aceitos" else "aceitos")]
    if orgao in oposto:
        oposto.remove(orgao)


# ------------------------------------------------------------------ correção da equipe

def registrar_feedback(dados):
    """dados: {orgao, criterio, veredito: 'acertou'|'errou', url_robo?, frase?, link?, relatorio?}"""
    chave, cid, veredito = dados.get("orgao"), dados.get("criterio"), dados.get("veredito")
    if not chave or not cid or veredito not in ("acertou", "errou"):
        return {"erro": "Correção incompleta."}
    link = str(dados.get("link") or "").strip()
    if link and not re.match(r"^https?://", link):
        return {"erro": "O link precisa começar com http:// ou https://"}
    estado()  # aprendizado ilegível: para com aviso em vez de gravar
    _gravar_evento("correcao", orgao=str(chave), criterio=str(cid), veredito=veredito,
                   url_robo=dados.get("url_robo"), frase=dados.get("frase"), link=link or None,
                   relatorio=dados.get("relatorio"))
    return {"ok": True}


# ------------------------------------------------------------------ propostas e tela

def propostas(criterios):
    """Regras sugeridas pelo que foi observado, que ainda não foram aprovadas nem ignoradas."""
    est = estado()
    obs, reg = est["observacoes"], est["regras"]
    aprov, ignor = reg.get("aprovadas", {}), set(reg.get("ignoradas", []))
    por_id = {c["id"]: c for c in criterios}
    saida = []
    for cid, frases in obs.items():
        c = por_id.get(cid)
        if not c:
            continue
        palavras = [norm(p) for p in c.get("palavras", []) + aprov.get(cid, {}).get("palavras", [])]
        excluir = [norm(p) for p in c.get("excluir", []) + aprov.get(cid, {}).get("excluir", [])]
        for frase, v in frases.items():
            # a equipe vale por dois órgãos: é a resposta certa de hoje
            ac = len(set(v["aceitos"]) | set(v.get("equipe_aceitos", []))) + len(v.get("equipe_aceitos", []))
            rc = len(set(v["recusados"]) | set(v.get("equipe_recusados", []))) + len(v.get("equipe_recusados", []))
            total = ac + rc
            coberta = any(re.search(r"(?<![a-z0-9])" + re.escape(p), frase) for p in palavras if p)
            excluida = any(re.search(r"(?<![a-z0-9])" + re.escape(p), frase) for p in excluir if p)
            if ac >= MIN_ORGAOS and ac / total >= MIN_CONCORDANCIA and (not coberta or excluida):
                tipo = "palavras"
            elif rc >= MIN_ORGAOS and rc / total >= MIN_CONCORDANCIA and coberta and not excluida:
                tipo = "excluir"
            else:
                continue
            ident = "%s|%s|%s" % (cid, tipo, frase)
            if ident in ignor:
                continue
            saida.append({"id": ident, "criterio": cid, "texto_criterio": c.get("texto", ""), "tipo": tipo, "frase": frase,
                          "aceitos": ac, "recusados": rc,
                          "orgaos": sorted(set(v["aceitos"] if tipo == "palavras" else v["recusados"]))[:12],
                          "equipe": len(v.get("equipe_aceitos" if tipo == "palavras" else "equipe_recusados", []))})
    saida.sort(key=lambda p: -(p["aceitos"] if p["tipo"] == "palavras" else p["recusados"]))
    return saida


def painel(criterios):
    est = estado()
    return {
        "orgaos": len(est["memoria"]),
        "avaliacoes_oficiais": len(residuos()),
        "frases": sum(len(v) for v in est["observacoes"].values()),
        "correcoes": len(est["correcoes"]),
        "correcoes_recentes": est["correcoes"][-8:][::-1],
        "aprovadas": est["regras"].get("aprovadas", {}),
        "propostas": propostas(criterios),
        "minimo_orgaos": MIN_ORGAOS,
    }


def decidir(dados, criterios):
    """dados: {acao: 'aprovar'|'ignorar'|'desfazer', id: 'criterio|tipo|frase'}"""
    acao, ident = dados.get("acao"), str(dados.get("id") or "")
    partes = ident.split("|", 2)
    if acao not in ("aprovar", "ignorar", "desfazer") or len(partes) != 3 or partes[1] not in ("palavras", "excluir"):
        return {"erro": "Decisão inválida."}
    cid, tipo, frase = partes
    # só se aprova ou ignora o que o sistema propôs, e só se desfaz o que foi aprovado: uma regra inventada
    # (ex.: ignorar "receitas" no 3.1) zeraria o critério em todos os órgãos
    if acao in ("aprovar", "ignorar") and ident not in {p["id"] for p in propostas(criterios)}:
        return {"erro": "Esta proposta não existe mais. Atualize a página."}
    if acao == "desfazer" and frase not in estado()["regras"]["aprovadas"].get(cid, {}).get(tipo, []):
        return {"erro": "Esta regra não está aprovada."}
    _gravar_evento("regra", acao=acao, id=ident)
    return {"ok": True}
