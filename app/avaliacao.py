"""Regras da avaliação (critérios ATRICON / PNTP 2026), cálculo da nota e relatório.

Este arquivo não abre navegador: recebe o que o robô coletou (robo.py) e decide
o que atende, calcula o índice e monta o relatório em HTML.
"""
import datetime
import html
import json
import os
import re
import unicodedata

PASTA = os.path.dirname(os.path.abspath(__file__))

PESO_CLASSE = {"E": 2.0, "O": 1.5, "R": 1.0}
NOME_CLASSE = {"E": "Essencial", "O": "Obrigatória", "R": "Recomendada"}
PESO_ITEM = {"D": 0.30, "A": 0.30, "S": 0.20, "G": 0.10, "F": 0.10}
NOME_ITEM = {"D": "Disponibilidade", "A": "Atualidade", "S": "Série histórica",
             "G": "Gravação (formato editável)", "F": "Filtro de pesquisa"}
NOME_PODER = {"executivo": "Executivo (Prefeitura)", "camara": "Câmara Municipal",
              "rpps": "RPPS (Previdência)"}
LIMITE_CLIQUES = 3
# critérios de canais de atendimento que podem estar em sistemas externos (Fala.BR, e-SIC de terceiros)
EXTERNOS_PERMITIDOS = {"12.1", "12.2", "12.3", "14.1", "14.2", "15.3", "2.8", "15.2"}
# canais externos aceitos sem o nome da cidade no endereço (serviços nacionais e redes sociais)
RE_EXTERNO_NACIONAL = re.compile(r"falabr\.cgu\.gov\.br|(^|[/.])fala\.br|esic\.cgu\.gov\.br|facebook\.com|instagram\.com|"
                                 r"youtube\.com|twitter\.com|//(www\.)?x\.com|linkedin\.com|tiktok\.com|wa\.me|whatsapp")
# endereços que nunca são evidência do órgão (lei federal, site institucional da empresa do sistema)
RE_NUNCA_EVIDENCIA = re.compile(r"//(www\.)?planalto\.gov\.br|//(www\.)?betha\.com\.br/|//(www\.)?gov\.br/(cgu|planalto)/pt-br/?$")
# evidência genérica: tela inicial do portal sem a informação (ex.: transparencia.betha.cloud/#app)
RE_EVIDENCIA_GENERICA = re.compile(r"#(app|menu-cards|menu)\b|betha\.cloud/?(#/[^/]+=*/?)?$")
# regras do analista
RE_VAZIO = re.compile(r"conteudo ainda nao cadastrado|ainda nao (foi |foram )?(publicad|cadastrad|informad)|nenhum documento publicado|"
                      r"pode ser solicitado pelo canal|em construcao|pagina em manutencao|sem informacoes? (disponive|cadastrad)")
RE_DECLARACAO = re.compile(r"declara(cao|mos|-se)|nao houve|nao ha |nao existe|inexistencia|nao possui|nao foram (realizad|firmad|celebrad)|"
                           r"nenhuma? [a-z ]{0,40}(foi|foram|houve)")
RE_DECLARACAO_FORTE = re.compile(r"(nao (ha|houve|existe|existem|possui|foram|constam?)|inexistencia de|sem (registros?|ocorrencias?) (de|em) )"
                                 r"[^.|]{0,90}")
# critérios em que uma declaração de inexistência NÃO atende (o órgão deveria ter o documento/serviço)
SEM_DECLARACAO = {"8.6", "11.2", "11.7", "12.5", "15.5", "15.6", "18.4", "18.5", "19.1", "19.2", "14.3", "15.1", "15.2", "15.4",
                  "2.1", "2.2", "2.3", "2.4", "2.5", "2.7", "12.1", "12.2", "12.3", "14.1", "14.2"}
DIAS_ATUALIDADE = 30
PRAZO_CONTEUDO_TABELA = 365
CONF_TITULO = 0.92
PRAZO_CONTEUDO_DOC = 400
EXT_EDITAVEIS = (".csv", ".xls", ".xlsx", ".ods", ".json", ".xml", ".txt", ".doc", ".docx", ".odt")


def norm(texto):
    texto = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", texto.lower()).strip()


def tem_palavra(rotulo, palavra):
    """Procura a palavra no início de uma palavra do texto (ex.: 'licitac' acha 'licitacoes').
    Siglas curtas (sic, ubs, faq, ppa...) precisam ser a palavra inteira ('sic' não acha 'siconfi')."""
    fim = r"(?![a-z0-9])" if len(palavra) <= 4 else ""
    return re.search(r"(?<![a-z0-9])" + re.escape(palavra) + fim, rotulo) is not None


def _canon_url(u):
    u = (u or "").strip()
    return re.sub(r"/+$", "", re.sub(r"^https?://(www\.)?", "", u.split("?")[0] if "#/" not in u else u)).lower()


def carregar_criterios(poder):
    with open(os.path.join(PASTA, "criterios.json"), encoding="utf-8") as f:
        dados = json.load(f)
    lista = [c for c in dados["criterios"] if poder in c.get("poderes", [poder])]
    try:  # palavras aprovadas na tela Aprendizado
        import aprendizado
        lista = aprendizado.aplicar_regras(lista)
    except Exception:
        pass
    return lista, dados["dimensoes"]


def _divergencia():
    try:
        with open(os.path.join(PASTA, "divergencia.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"global": {"fp": 0.15, "fn": 0.1}, "criterios": {}}


RIGOR_TRIBUNAL = 0.5

# A diferença oficial − provável muda com a nota técnica: órgãos com nota técnica alta têm poucas recusas do Tribunal
# (o desconto por UF e critério exagera) e os do meio têm mais. Calibração de 19/12/2026, 62 órgãos, deixando um de
# fora por vez: erro médio da nota provável de 11,5 (diferença de todos os órgãos) para 10,5 (diferença por faixa).
FAIXAS_TECNICA = ((0, 75), (75, 85), (85, 101))
MIN_POR_FAIXA = 8


# Nota prevista: combina a nota provável (acima) com o histórico do órgão no último ciclo oficial, critério a critério,
# e com a nota oficial desse ciclo. Calibração de 19/12/2026, 62 órgãos, prevendo 2026 só com dados de 2025 e deixando
# um órgão de fora por vez: erro médio de 10,6 (só a nota provável) para 9,1 pontos.
PESOS_PREVISAO = {"provavel": 0.4, "historico": 0.4, "oficial_anterior": 0.2}
# Chance de o critério contar na avaliação oficial seguinte, conforme o robô achou ou não e o que aconteceu com ele no
# ciclo anterior (contou, recusado pelo Tribunal, não declarado pelo órgão, ausente). Mesma calibração.
TRANSICOES = {
    (True, "contou"): 0.86, (True, "recusado"): 0.59, (True, "nao_declarou"): 0.50, (True, "ausente"): 0.55,
    (False, "contou"): 0.36, (False, "recusado"): 0.07, (False, "nao_declarou"): 0.07, (False, "ausente"): 0.18,
}
PREVER_COM_CICLO = None  # ciclo oficial usado como histórico; None = o mais recente. A calibração usa o anterior ao comparado.


def _estado_ciclo(cod):
    if not cod:
        return "ausente"
    if cod[-1:] == "T":
        return "contou"
    return "recusado" if cod[:1] == "T" else "nao_declarou"


def _historico_orgao(coleta):
    """(nota oficial, etapas por critério) do ciclo usado como histórico, ou None."""
    try:
        import oficial
        of = oficial.buscar(coleta["cidade"], coleta["uf"], coleta["poder"])
    except Exception:
        return None
    if not of:
        return None
    if PREVER_COM_CICLO in (None, of.get("ciclo")):
        return (of.get("indice"), of.get("etapas") or {}, of.get("ciclo")) if of.get("etapas") else None
    h = next((h for h in of.get("historico") or [] if h.get("ano") == PREVER_COM_CICLO), None)
    return (h.get("indice"), h.get("etapas") or {}, h["ano"]) if h and h.get("etapas") else None


def _previsao(fx, resultados, coleta):
    """Nota prevista e faixa: a nota provável combinada com o histórico do órgão. Sem histórico, fica a nota provável."""
    base = _historico_orgao(coleta)
    if not base or base[0] is None:
        return dict(fx, componentes=None)
    ind_ant, etapas, ciclo = base
    hist = sum(r["peso_indice"] * (r["nota"] if r["status"] in ("atende", "parcial") else 1.0)
               * TRANSICOES[(r["status"] in ("atende", "parcial"), _estado_ciclo(etapas.get(r["id"])))]
               for r in resultados if "peso_indice" in r)
    p = PESOS_PREVISAO
    prev = p["provavel"] * fx["provavel"] + p["historico"] * hist + p["oficial_anterior"] * ind_ant
    d = prev - fx["provavel"]
    lim = lambda v: round(max(0.0, min(100.0, v)), 1)
    return dict(fx, provavel=lim(prev), min=lim(fx["min"] + d), max=lim(fx["max"] + d),
                componentes={"provavel": fx["provavel"], "historico": round(hist, 1), "oficial_anterior": ind_ant, "ciclo": ciclo})


def _faixa(indice, tecnica=None, orgao=None):
    """Faixa provável da nota numa avaliação oficial do PNTP: a nota do sistema ajustada pela diferença
    observada entre sistema e avaliadores oficiais nos órgãos calibrados. Usa os órgãos com nota técnica parecida
    quando há pelo menos MIN_POR_FAIXA deles; o próprio órgão não entra na conta."""
    f = _divergencia().get("faixa") or {"p10": -10.0, "mediana": -4.0, "p90": 3.0, "amostras": 0}
    try:  # com 10 ou mais órgãos avaliados que têm nota oficial, a faixa passa a vir deles (calibração contínua)
        import aprendizado
        res = [x for k, x in aprendizado.residuos().items() if k != orgao and abs(x["diferenca"]) <= 30]
        v, base = sorted(x["diferenca"] for x in res), None
        if len(v) >= 10:
            q = lambda p: v[int(round((len(v) - 1) * p))]
            f = {"p10": q(.1), "mediana": q(.5), "p90": q(.9), "amostras": len(v)}
            if tecnica is not None:  # o centro vem dos órgãos parecidos; a largura, de todos (poucos órgãos dão faixa estreita demais)
                for lo, hi in FAIXAS_TECNICA:
                    vb = sorted(x["diferenca"] for x in res if x.get("tecnica") is not None and lo <= x["tecnica"] < hi)
                    if lo <= tecnica < hi and len(vb) >= MIN_POR_FAIXA:
                        desloc = vb[int(round((len(vb) - 1) * .5))] - f["mediana"]
                        f = {k: f[k] + desloc for k in ("p10", "mediana", "p90")}
                        f["amostras"], base = len(vb), (lo, min(hi, 100))
    except Exception:
        base = None
    lim = lambda v: round(max(0.0, min(100.0, v)), 1)
    return {"provavel": lim(indice + f["mediana"]), "min": lim(indice + f["p10"]), "max": lim(indice + f["p90"]),
            "amostras": f.get("amostras", 0), "faixa_tecnica": base}


def taxa_disponibilidade(poder):
    with open(os.path.join(PASTA, "criterios.json"), encoding="utf-8") as f:
        return json.load(f).get("taxa_disponibilidade", {}).get(poder, {})


def taxas_itens(poder):
    with open(os.path.join(PASTA, "criterios.json"), encoding="utf-8") as f:
        return json.load(f).get("taxas_itens", {}).get(poder, {})


def pesos_dimensao():
    with open(os.path.join(PASTA, "criterios.json"), encoding="utf-8") as f:
        return {k: float(v) for k, v in json.load(f).get("pesos_dimensao", {}).items()}


# ---------------------------------------------------------------- itens

def _item_atualidade(no, hoje, limite=DIAS_ATUALIDADE):
    if no["tipo"] == "documento" and no.get("datas"):
        recente = max(datetime.date.fromisoformat(d) for d in no["datas"])
        dias = (hoje - recente).days
        if dias <= max(limite, 400):  # documentos costumam ser anuais
            return True, "data mais recente dentro do PDF: %s (%d dias)" % (recente.strftime("%d/%m/%Y"), dias)
        return None, "a data mais recente dentro do PDF é %s (%d dias) — conferir se ainda vale" % (recente.strftime("%d/%m/%Y"), dias)
    if no["tipo"] != "pagina":
        return None, "documento/link: conferir a data manualmente"
    if no.get("atualizado_em"):
        d = datetime.date.fromisoformat(no["atualizado_em"])
        dias = (hoje - d).days
        texto = "última atualização dos dados: %s (%d dias)" % (d.strftime("%d/%m/%Y"), dias)
        if dias <= limite:
            return True, texto
    datas = [datetime.date.fromisoformat(d) for d in no.get("datas", [])]
    datas = [d for d in datas if d < hoje]
    if not datas:
        return None, "nenhuma data encontrada na página"
    recente = max(datas)
    dias = (hoje - recente).days
    # data do próprio conteúdo (último registro/documento publicado): a avaliação oficial aceita como atual
    # o que cobre o período corrente — tabelas de dados até ~6 meses, documentos e normas até ~1 ano
    prazo = max(limite, PRAZO_CONTEUDO_TABELA if no.get("registros") or no.get("exporta") else PRAZO_CONTEUDO_DOC)
    texto = "data mais recente: %s (%d dias)" % (recente.strftime("%d/%m/%Y"), dias)
    return dias <= prazo, texto + ("; prazo considerado: %d dias" % prazo)


def _item_serie(no, hoje):
    precisa = [hoje.year - 1, hoje.year - 2, hoje.year - 3]
    filtro = set(no.get("anos_filtro", []))
    if filtro and all(a in filtro for a in precisa):
        return True, "a consulta oferece os exercícios de %d a %d (filtro de ano ou varredura da tabela)" % (min(filtro), max(filtro))
    anos = set(no.get("anos", [])) | filtro
    faltam = [a for a in precisa if a not in anos]
    if not faltam:
        return True, "exercícios %s encontrados" % ", ".join(map(str, sorted(precisa)))
    if no["tipo"] != "pagina":
        return None, "documento: conferir os exercícios manualmente"
    if anos and min(anos) <= precisa[-1] and no.get("filtros", 0) > 0:
        return True, "há dados desde %d e filtro por período" % min(anos)
    if no.get("filtros", 0) > 0:
        return None, "faltam na tela os exercícios %s; pode haver no filtro de ano — conferir" % ", ".join(map(str, sorted(faltam)))
    if "betha" in no["url"]:
        return False, "faltam os exercícios " + ", ".join(map(str, sorted(faltam)))
    return None, "não encontrei na página os exercícios %s — conferir" % ", ".join(map(str, sorted(faltam)))


def _item_gravacao(no):
    if no["tipo"] == "link":
        return None, "link externo: conferir manualmente"
    if no["tipo"] == "documento":
        ok = no["url"].lower().split("?")[0].endswith(EXT_EDITAVEIS)
        return ok, "arquivo " + (no.get("ext") or "?").upper()
    if no.get("exporta"):
        return True, "opção de exportação editável encontrada"
    # calibração (21 órgãos): sem exportação editável, o PNTP aceitou a gravação em 23 de 38 casos -> fica "?" (taxa oficial)
    return None, "sem exportação em CSV/XLS/ODS (o PNTP às vezes aceita PDF; o recomendado é formato editável)"


def _item_filtro(no):
    if no["tipo"] != "pagina":
        return None, "documento/link: conferir manualmente"
    if no.get("filtros", 0) > 0:
        return True, "%d campo(s) de filtro na página" % no["filtros"]
    if "betha" in no["url"]:
        return False, "nenhum campo de filtro encontrado"
    return None, "nenhum campo de filtro visível na página — conferir"


# ---------------------------------------------------------------- critérios

def _especial(c, coleta):
    """Critérios verificados por regra própria. Retorna (atende, cliques, evidencia, detalhe)."""
    home = coleta.get("home") or {}
    portal = coleta.get("portal") or {}
    site_ok = bool(coleta.get("site", {}).get("ok"))
    cid = c["id"]
    sinais_portal = portal.get("sinais", {})
    sinais_home = home.get("sinais", {})

    def algum(chave):
        return bool(sinais_home.get(chave) or sinais_portal.get(chave))

    if cid == "1.1":
        return site_ok, 0, coleta.get("site", {}).get("url"), "site oficial encontrado" if site_ok else "site oficial não encontrado"
    if cid == "1.2":
        ok = bool(portal.get("url")) and not portal.get("login")
        det = "portal acessado" if ok else ("portal exige login" if portal.get("login") else "portal não encontrado")
        return ok, portal.get("cliques"), portal.get("url"), det
    if cid == "1.3":
        ok = bool(portal.get("link_na_capa"))
        det = 'link "%s" na página inicial' % portal.get("link_texto") if ok else "não há link para o portal na página inicial"
        return ok, 1 if ok else None, coleta.get("site", {}).get("url"), det
    if cid == "1.4":
        ok_s, ok_p = bool(sinais_home.get("busca")), bool(sinais_portal.get("busca"))
        # o portal Betha tem busca própria ("Ir para a busca") em todas as páginas
        if not ok_p and (portal.get("betha") or any("betha" in r_ for r_ in coleta.get("raizes", []))):
            ok_p = any("betha" in n["url"] and "ir para a busca" in n.get("conteudo", "")[:400]
                       for n in coleta.get("nos", []) if n["tipo"] == "pagina") or bool(portal.get("betha"))
        det = "site: %s | portal: %s" % ("sim" if ok_s else "não", "sim" if ok_p else "não")
        # o Tribunal aceita a busca do portal mesmo quando o site institucional não tem (calibração: 3 de 3 casos)
        return ok_s or ok_p, 0, coleta.get("site", {}).get("url"), det
    mapa = {"2.8": ("redes", "links de redes sociais"), "2.9": ("radar", "botão do Radar da Transparência"),
            "13.1": ("acessibilidade", "símbolo/menu de acessibilidade"), "13.3": ("contraste", "opção de alto contraste"),
            "13.4": ("fonte", "aumentar/diminuir texto"), "13.5": ("mapa", "mapa do site")}
    if cid in mapa:
        chave, nome = mapa[cid]
        ok = algum(chave)
        if not ok and cid == "2.9":
            # botão do Radar no cabeçalho das páginas do portal (ex.: barra superior do portal Betha)
            ok = any("radar da transparencia" in (n.get("conteudo") or "")[:600] for n in coleta.get("nos", [])
                     if n.get("tipo") == "pagina" and not n.get("secao"))
        return ok, 0, coleta.get("site", {}).get("url"), nome + (" encontrado" if ok else " não encontrado")
    if cid == "13.2":
        com = [n for n in coleta.get("nos", []) if n.get("breadcrumb")]
        if com:
            return True, com[0]["prof"], com[0]["url"], "caminho de navegação (breadcrumb) encontrado"
        return False, None, None, "nenhuma página mostra o caminho percorrido"
    return None, None, None, "regra não implementada"


def _melhoria(c, r):
    dicas = []
    if r["status"] == "nao_encontrado":
        dicas.append('O robô não encontrou esta informação. Publique "%s" num menu com nome claro, a no máximo %d cliques da página inicial.'
                     % (c["texto"], LIMITE_CLIQUES))
        return dicas
    if r.get("via_link_oficial") and r.get("cliques") is None:
        dicas.append("A informação está no ar (link usado na avaliação oficial), mas o robô não chegou nela navegando a partir "
                     "da página inicial: crie um caminho claro no portal, a no máximo %d cliques." % LIMITE_CLIQUES)
    if r["itens"].get("D", (True,))[0] is False and r.get("evidencia"):
        dicas.append("Publicar o conteúdo de \"%s\": %s." % (c["texto"], r["itens"]["D"][1]))
        return dicas
    for item, (ok, det) in r["itens"].items():
        if ok is None and item == "G" and det.startswith("sem exportação"):
            dicas.append("Oferecer exportação em formato editável (CSV, XLS ou ODS): garante o item gravação, que com PDF depende do avaliador.")
        if ok is not False:
            continue
        if item == "D":
            dicas.append("Disponibilizar: " + c["texto"] + " (" + det + ").")
        elif item == "A":
            dicas.append("Atualizar a informação: %s." % det)
        elif item == "S":
            dicas.append("Publicar a série histórica: " + det + ".")
        elif item == "G":
            dicas.append("Oferecer exportação em formato editável (CSV, XLS ou ODS); PDF sozinho não atende.")
        elif item == "F":
            dicas.append("Incluir filtros de pesquisa (período, credor, número, situação etc.).")
    if r.get("cliques") is not None and r["cliques"] > LIMITE_CLIQUES:
        dicas.append("Encurtar o caminho: hoje a informação está a %d cliques da página inicial (boa prática: até %d)."
                     % (r["cliques"], LIMITE_CLIQUES))
    if any(ok is None for ok, _ in r["itens"].values()):
        dicas.append("Conferir manualmente os itens marcados com ?.")
    return dicas


def avaliar_criterio(c, coleta, hoje, taxas=None, taxa_d=None):
    taxas = taxas or {}
    taxa_d = taxa_d or {}
    r = {"id": c["id"], "texto": c["texto"], "classe": c["classe"], "itens": {},
         "cliques": None, "evidencia": None, "caminho": [], "detalhe": "", "nota": 0.0}
    if c.get("manual"):
        r["status"] = "manual"
        r["detalhe"] = "o robô não consegue verificar este critério"
        r["melhorias"] = ["Conferir manualmente no portal."]
        return r

    if c.get("especial"):
        ok, cliques, evid, det = _especial(c, coleta)
        r.update(cliques=cliques, evidencia=evid, detalhe=det)
        r["itens"]["D"] = (ok, det)
        r["nota"] = 1.0 if ok else 0.0
        r["status"] = "atende" if ok else ("nao_atende" if ok is False else "manual")
        r["melhorias"] = [] if ok else ["Implementar: " + c["texto"] + "."]
        return r

    palavras = [norm(p) for p in c.get("palavras", [])]
    excluir = [norm(p) for p in c.get("excluir", []) + c.get("excluir_" + coleta.get("poder", ""), [])]
    conteudo = [norm(p) for p in c.get("conteudo", [])]

    def casa(n):
        if any(tem_palavra(n["rotulo"], p) for p in palavras):
            return True
        # termos procurados no texto da página (não na página inicial do site)
        if not conteudo:
            return False
        if n["tipo"] != "pagina":
            return False  # o texto de PDFs cita muita coisa; documento só vale pelo nome
        if re.match(r"(pagina inicial|inicio|home)\b", norm(n.get("texto_link") or "")):
            return False  # página inicial cita tudo no menu
        if re.match(r"(mapa do site|mapa do portal|sitemap|perguntas frequentes|glossario)", n["rotulo"]):
            return False  # páginas de navegação citam tudo, mas não trazem a informação
        texto = n.get("conteudo", "") + " " + n.get("rodape", "")
        # na página inicial só vale para quem pede (ex.: endereço e horário no rodapé)
        return (n["prof"] > 0 or c.get("conteudo_home")) and any(tem_palavra(texto, p) for p in conteudo)

    # só vale evidência na raiz do portal avaliado; canais externos (Fala.BR, e-SIC) só para os critérios de atendimento
    cid_slug = re.sub(r"[^a-z0-9]", "", norm(coleta.get("cidade", "")))

    def do_orgao(url):  # página externa que é do próprio órgão (o nome da cidade aparece no endereço)
        return bool(cid_slug) and cid_slug in re.sub(r"[^a-z0-9]", "", url.lower())

    def na_raiz(n):
        if RE_NUNCA_EVIDENCIA.search(n["url"]) and c["id"] not in n.get("criterios_equipe", []):
            return False
        if not n.get("raiz_ok", True) and c["id"] in ("15.1", "15.2") and not do_orgao(n["url"]):
            return False  # política de privacidade da empresa do sistema não é a do órgão
        return n.get("raiz_ok", True) or (c["id"] in EXTERNOS_PERMITIDOS and (n["tipo"] == "link" or n["prof"] <= 2)
                                          and (do_orgao(n["url"]) or RE_EXTERNO_NACIONAL.search(n["url"]))) \
            or (n.get("servico_externo") and n.get("criterio_oficial") == c["id"]) \
            or (c["id"] in n.get("criterios_equipe", []))  # link indicado pela equipe para este órgão

    erradas = coleta.get("_urls_erradas", {}).get(c["id"], set())  # marcadas pela equipe como erradas

    candidatos = [n for n in coleta.get("nos", []) if na_raiz(n) and _canon_url(n["url"]) not in erradas and (
                  (n.get("criterio_oficial") == c["id"]) or (c["id"] in n.get("criterios_oficiais", []))
                  or (c["id"] in n.get("criterios_memoria", [])) or (c["id"] in n.get("criterios_equipe", []))
                  # página trazida pela avaliação oficial de outro critério vale se o texto dela tiver o termo
                  or (n.get("criterio_oficial") and conteudo and any(tem_palavra(n.get("conteudo", ""), p) for p in conteudo)) or (
                      not n.get("criterio_oficial")
                      and not re.search(r"/noticia|/imprensa/noticias", n["url"].lower()) and not n["rotulo"].startswith("noticias")
                      and casa(n) and not any(tem_palavra(n["rotulo"], p) for p in excluir)))]
    # se a página tem seções candidatas, fica com as seções (mais precisas) e descarta a página inteira.
    # Em portais com rotas depois do "#" (Portal Betha: .../#/id/consulta/123) cada rota é uma página diferente.
    def chave_pagina(u):
        u = (u or "").rstrip("/")
        return u if "#/" in u else u.split("#")[0]
    # só conta seção que bate pelo próprio nome (cabeçalho/rodapé do tema, como "Contato" e "Horário", não)
    paginas_com_secao = {chave_pagina(n.get("pagina")) for n in candidatos
                         if n.get("secao") and any(tem_palavra(n["rotulo"], p) for p in palavras)}
    candidatos = [n for n in candidatos if n.get("secao") or chave_pagina(n["url"]) not in paginas_com_secao]
    if not candidatos:
        r["status"] = "nao_encontrado"
        r["itens"] = {i: (False, "não encontrado") for i in c["itens"]}
        r["melhorias"] = _melhoria(c, r)
        return r

    def itens_de(no):
        itens = {}
        conteudo = no.get("conteudo", "") if no.get("secao") or len(no.get("conteudo", "")) < 600 else ""
        # seção vazia: título presente, mas sem a informação
        if conteudo and RE_VAZIO.search(conteudo[:600]) and not re.search(r"\d{2}/\d{2}/\d{4}.*\d{2}/\d{2}/\d{4}", conteudo[600:2000]):
            for item in c["itens"]:
                itens[item] = (False, "seção existe, mas diz que o conteúdo não foi cadastrado/publicado")
            return itens, 0.0
        declaracao = bool(conteudo) and RE_DECLARACAO.search(conteudo[:1500]) is not None
        if not declaracao and no.get("registros") == 0:
            # consulta vazia numa página longa (o menu do portal entra no texto): aceita só uma declaração explícita
            # sobre o assunto ou o período, ex.: "não há estagiários de janeiro de 2020 a dezembro de 2026"
            for m in RE_DECLARACAO_FORTE.finditer((no.get("conteudo") or "")[:3000]):
                trecho = m.group(0)
                if re.match(r"nao ha filtros?\b", trecho):  # texto da tela de filtros da Betha ("ainda não há filtros por aqui")
                    continue
                if re.search(r"\b(19|20)\d\d\b|periodo|exercicio", trecho) or any(p in trecho for p in palavras):
                    declaracao = True
                    break
        # critérios que exigem um dado concreto no texto (ex.: nome do encarregado, número da norma)
        texto_exige = no.get("conteudo", "") or ""
        if "registros encontrados" in texto_exige:  # consulta: olha só a tabela, não o menu do portal
            texto_exige = texto_exige.split("registros encontrados", 1)[1].split("resultados por pagina", 1)[0]
        else:
            texto_exige += " " + no.get("rodape", "")
        if c.get("exige_conteudo") and no["tipo"] in ("pagina", "documento") and no.get("conteudo") is not None \
                and not re.search(c["exige_conteudo"], texto_exige):
            for item in c["itens"]:
                itens[item] = (False, c.get("exige_motivo", "a página existe, mas não traz a informação exigida"))
            return itens, 0.0
        # consulta/mapa sem nenhum registro e sem declaração de inexistência: não atende
        if no.get("registros") == 0 and not declaracao:
            for item in c["itens"]:
                itens[item] = (False, "a consulta existe, mas está vazia (0 registros) e sem declaração de inexistência")
            return itens, 0.0
        if declaracao and c["id"] in SEM_DECLARACAO:
            for item in c["itens"]:
                itens[item] = (False, "há só uma declaração de inexistência, que não atende este critério")
            return itens, 0.0
        for item in c["itens"]:
            if item == "D":
                itens["D"] = (True, "encontrado")
            elif item == "A" and declaracao and no.get("anos") and max(no["anos"]) >= hoje.year:
                itens["A"] = (True, "declaração vale para o exercício atual (%d)" % hoje.year)
            elif item == "A" and declaracao and no.get("anos") and max(no["anos"]) < hoje.year and not no.get("atualizado_em"):
                itens["A"] = (False, "declaração desatualizada (último exercício citado: %d)" % max(no["anos"]))
            elif item == "A" and c.get("atual_por_ano") and hoje.year in (no.get("anos") or []) and not _item_atualidade(no, hoje, c.get("dias", DIAS_ATUALIDADE))[0]:
                itens["A"] = (True, "a página traz o exercício atual (%d)" % hoje.year)
            elif item == "A":
                itens["A"] = _item_atualidade(no, hoje, c.get("dias", DIAS_ATUALIDADE))
            elif item == "S":
                itens["S"] = _item_serie(no, hoje)
            elif item == "G":
                itens["G"] = _item_gravacao(no)
            elif item == "F":
                itens["F"] = _item_filtro(no)
        # itens que o PNTP costuma aceitar mesmo quando o robô não confirma (calibração): ficam "?" em vez de "não"
        for item in c.get("itens_presumidos", []):
            if item in itens and itens[item][0] is False:
                itens[item] = (None, itens[item][1] + " — o PNTP costuma aceitar neste critério; conferir")
        total = sum(PESO_ITEM[i] for i in c["itens"])
        # itens "?" (que o robô não confirma) valem a chance oficial de aprovação daquele item (dados PNTP 2026)
        ganho = sum(PESO_ITEM[i] * (1.0 if ok is True else (taxas.get(i, 0.85) if ok is None else 0.0)) for i, (ok, det) in itens.items())
        return itens, (round(ganho / total, 4) if total else 0.0)

    # avalia todas as páginas candidatas e fica com a melhor (empate: a mais perto da página inicial)
    def especificidade(n):  # palavras do início da lista são as mais específicas
        return min([i for i, p in enumerate(palavras) if tem_palavra(n["rotulo"], p)] or [len(palavras)])

    avaliados = [(itens_de(n), n) for n in candidatos]
    def certa(itens):  # só o que o robô confirmou (sem presumir)
        return sum(PESO_ITEM[i] for i, (ok, _) in itens.items() if ok is True)

    # escolhe a evidência com mais itens CONFIRMADOS; só depois olha a nota presumida
    def forca(n):  # quanto a página é, de fato, sobre o critério
        if c["id"] in n.get("criterios_equipe", []) or c["id"] in n.get("criterios_memoria", []):
            return 3
        nome = norm((n.get("texto_link") or "") + " | " + (n.get("titulo") or ""))
        if c["id"] in n.get("criterios_oficiais", []) or n.get("criterio_oficial") == c["id"] \
                or any(tem_palavra(nome, p) for p in palavras):
            return 2  # o nome do link ou o título da página diz o que é
        if any(tem_palavra(n["rotulo"], p) for p in palavras):
            return 1  # o termo aparece em cabeçalhos/listas da página
        return 0      # só o texto da página cita o termo

    def d_ok(itens):
        return itens.get("D", (True,))[0] is not False

    # 1º a página que tem a informação hoje; 2º a que é sobre o critério (nome/título) e não uma que só cita o termo;
    # 3º a com mais itens confirmados; depois a nota presumida, a página específica e a mais perto da inicial
    (itens, nota), no = max(avaliados, key=lambda x: (d_ok(x[0][0]), forca(x[1]), certa(x[0][0]), x[0][1],
                                                      not RE_EVIDENCIA_GENERICA.search(x[1]["url"]),
                                                      -especificidade(x[1]), -x[1]["prof"], x[1]["tipo"] == "pagina"))
    navegados = [n["prof"] for n in candidatos if not n.get("criterio_oficial")]
    mais_perto = min(navegados) if navegados else None
    if no.get("criterio_oficial"):
        r["via_link_oficial"] = True
    r.update(cliques=mais_perto, evidencia=no["url"], caminho=no.get("caminho", []),
             detalhe=no.get("texto_link") or no.get("titulo") or "", itens=itens, nota=nota)
    total = sum(PESO_ITEM[i] for i in c["itens"])
    r["nota_minima"] = round(sum(PESO_ITEM[i] for i, (ok, _) in itens.items() if ok is True) / total, 4) if total else 0.0
    r["status"] = "atende" if r["nota"] >= 0.999 else ("nao_atende" if itens.get("D", (True,))[0] is False else "parcial")
    r["nota_itens"] = r["nota"]
    # confiança na disponibilidade: consulta estruturada da Betha com dados = evidência forte;
    # página comum/documento = meio caminho entre a taxa oficial de aprovação do critério e a certeza
    forte = "betha.cloud" in no["url"] and re.search(r"/(consulta|incorporacao|agrupador)/", no["url"])
    if not forte:
        conf = (1.0 + taxa_d.get(c["id"], 0.7)) / 2
        # nome do link/página diz exatamente o que é (ex.: "Plano Estratégico", "Tabela de Diárias"): evidência forte
        nome_no = norm((no.get("texto_link") or "") + " " + (no.get("titulo") or ""))
        if no["tipo"] in ("pagina", "documento") and any(tem_palavra(nome_no, norm(p_)) for p_ in c.get("palavras", [])
                                                         if len(p_) >= 8):
            conf = max(conf, CONF_TITULO)
        r["confianca"] = round(conf, 2)
        r["nota"] = round(r["nota"] * conf, 4)
    # campos que a pergunta oficial exige: conferidos nos cabeçalhos da tabela (quando o robô conseguiu lê-los)
    exig = CAMPOS_EXIGIDOS.get(c["id"])
    if exig and no.get("colunas"):
        faltam = [rotulo for rotulo, alternativas in exig if not any(a_ in no["colunas"] for a_ in alternativas)]
        if faltam:
            r["campos_faltando"] = faltam
    # conteúdo da tabela (quando o robô leu as linhas): campos exigidos vazios e falta do exercício atual. Só avisa: ainda
    # sem calibração suficiente para mudar a nota
    tab = no.get("tabela")
    if tab and tab.get("linhas_lidas"):
        avisos = []
        if exig:
            for rotulo, alternativas in exig:
                cols = [cnome for cnome in tab.get("preenchimento", {}) if any(a_ in cnome for a_ in alternativas)]
                if cols and max(tab["preenchimento"][cn] for cn in cols) < 0.5:
                    avisos.append("o campo %s está vazio em %d%% das linhas lidas" % (
                        rotulo, round(100 * (1 - max(tab["preenchimento"][cn] for cn in cols)))))
        if "A" in c["itens"] and tab.get("anos") and max(tab["anos"]) < hoje.year - 1:
            avisos.append("as linhas lidas vão só até %d" % max(tab["anos"]))
        if avisos:
            r["avisos_tabela"] = avisos
    r["melhorias"] = _melhoria(c, r)
    if r.get("avisos_tabela"):
        r["melhorias"] = (r.get("melhorias") or []) + ["Na tabela, " + "; ".join(r["avisos_tabela"]) + "."]
    if r.get("campos_faltando"):
        r["melhorias"] = (r.get("melhorias") or []) + [
            "A tabela não mostra: %s. O Tribunal costuma recusar quando falta algum dado exigido na pergunta." % ", ".join(r["campos_faltando"])]
    return r


# dados mínimos que a pergunta oficial do PNTP exige, procurados nos cabeçalhos da tabela (texto sem acento)
CAMPOS_EXIGIDOS = {
    "3.1": [("previsão", ["previs", "orcad", "estimad"]), ("arrecadação", ["arrecad", "realizad"])],
    "4.2": [("empenho", ["empenh"]), ("liquidação", ["liquid"]), ("pagamento", ["pago", "pagament"])],
    "4.3": [("credor/favorecido", ["credor", "favorecid", "fornecedor", "beneficiari"]), ("valor", ["valor"])],
    "5.1": [("concedente/origem", ["concedent", "origem", "orgao"]), ("objeto", ["objeto", "finalidade"]), ("valor", ["valor"]),
            ("vigência", ["vigencia", "inicio", "termino"])],
    "5.2": [("beneficiário", ["beneficiari", "convenent", "entidade", "favorecid"]), ("objeto", ["objeto", "finalidade"]),
            ("valor", ["valor"]), ("vigência", ["vigencia", "inicio", "termino"])],
    "6.1": [("cargo/função", ["cargo", "funcao"]), ("lotação", ["lotacao", "lotado", "secretaria", "setor", "orgao"]),
            ("admissão", ["admiss", "nomeac", "posse"])],
    "6.2": [("remuneração", ["remunera", "salario", "vencimento", "bruto", "liquido", "proventos"])],
    "7.1": [("destino", ["destino"]), ("motivo/finalidade", ["motivo", "finalidade", "objetivo"]), ("valor", ["valor"])],
    "8.1": [("modalidade", ["modalidade"]), ("objeto", ["objeto"]), ("situação", ["situacao", "status"])],
    "9.1": [("contratado", ["contratad", "fornecedor", "credor", "empresa"]), ("objeto", ["objeto"]), ("valor", ["valor"]),
            ("vigência", ["vigencia", "inicio", "termino"])],
    "10.1": [("objeto", ["objeto", "descricao", "obra"]), ("situação", ["situacao", "status"]),
             ("empresa contratada", ["empresa", "contratad", "fornecedor"]), ("início", ["inicio"]),
             ("percentual executado", ["percentual", "execucao", "executad", "%"])],
    "17.1": [("autor", ["autor", "parlamentar"]), ("número da emenda", ["numero", "n emenda", "emenda"]), ("valor", ["valor"])],
    "17.2": [("autor", ["autor", "parlamentar"]), ("número da emenda", ["numero", "n emenda", "emenda"]), ("valor", ["valor"])],
}


def nivel(indice, essenciais_ok):
    if indice <= 0:
        return "Inexistente"
    if indice >= 75 and essenciais_ok:
        return "Diamante" if indice >= 95 else ("Ouro" if indice >= 85 else "Prata")
    if indice >= 75:
        return "Elevado"
    if indice >= 50:
        return "Intermediário"
    if indice >= 30:
        return "Básico"
    return "Inicial"


def avaliar(coleta, hoje=None):
    try:  # endereços que a equipe marcou como errados para este órgão
        import aprendizado
        coleta["_urls_erradas"] = aprendizado.urls_erradas(
            aprendizado.chave_orgao(coleta.get("cidade"), coleta.get("uf"), coleta.get("poder")))
    except Exception as erro:  # sem o aprendizado a nota sai sem as regras aprovadas e as correções da equipe
        coleta["_urls_erradas"] = {}
        aviso = "Aprendizado não carregado (regras aprovadas e correções da equipe ficaram de fora): %s" % erro
        if aviso not in coleta.setdefault("avisos", []):
            coleta["avisos"].append(aviso)
    hoje = hoje or datetime.date.today()
    criterios, dimensoes = carregar_criterios(coleta["poder"])
    taxas = taxas_itens(coleta["poder"])
    taxa_d = taxa_disponibilidade(coleta["poder"])
    # taxas dos itens "?" do próprio estado (e do critério, quando há amostra), em vez da média nacional
    taxas_crit = {}
    try:
        import oficial as _of0
        if coleta.get("poder") in ("executivo", "camara"):
            t_uf = _of0.taxas_itens_uf(coleta.get("uf"), coleta["poder"])
            base_uf = dict(taxas, **t_uf.get("*", {}))
            taxas_crit = {c["id"]: dict(base_uf, **t_uf.get(c["id"], {})) for c in criterios}
            taxas = base_uf
    except Exception:
        taxas_crit = {}
    resultados = [avaliar_criterio(c, coleta, hoje, taxas_crit.get(c["id"], taxas), taxa_d) for c in criterios]
    coleta.pop("_urls_erradas", None)

    contam = [r for r in resultados if r["status"] != "manual"]
    pesos_dim = pesos_dimensao()

    def indice_por(campo):
        """Índice PNTP: cada dimensão vale o seu peso; dentro dela, os critérios dividem esse peso
        conforme a classe (Essencial 2, Obrigatória 1,5, Recomendada 1)."""
        soma, soma_pesos = 0.0, 0.0
        for dim in {r["id"].split(".")[0] for r in contam}:
            rs = [r for r in contam if r["id"].split(".")[0] == dim]
            w = sum(PESO_CLASSE[r["classe"]] for r in rs)
            frac = sum(PESO_CLASSE[r["classe"]] * r.get(campo, r["nota"]) for r in rs) / w
            pd = pesos_dim.get(dim, 1.0)
            soma += pd * frac
            soma_pesos += pd
        return round(100 * soma / soma_pesos, 1) if soma_pesos else 0.0

    indice = indice_por("nota")
    por_dimensao = {}
    for dim in sorted({r["id"].split(".")[0] for r in contam}, key=int):
        rs = [r for r in contam if r["id"].split(".")[0] == dim]
        w = sum(PESO_CLASSE[r["classe"]] for r in rs)
        por_dimensao[dim] = round(100 * sum(PESO_CLASSE[r["classe"]] * r["nota"] for r in rs) / w, 1)
    indice_min = indice_por("nota_minima")
    essenciais = [r for r in contam if r["classe"] == "E"]
    essenciais_ok = all(r.get("nota_itens", r["nota"]) >= 0.999 for r in essenciais)

    # quanto cada pendência soma ao índice se for corrigida por completo
    soma_pd = sum(pesos_dim.get(d, 1.0) for d in {r["id"].split(".")[0] for r in contam}) or 1.0
    for dim in {r["id"].split(".")[0] for r in contam}:
        rs = [r for r in contam if r["id"].split(".")[0] == dim]
        w = sum(PESO_CLASSE[r["classe"]] for r in rs)
        for r in rs:
            r["peso_indice"] = 100 * pesos_dim.get(dim, 1.0) * PESO_CLASSE[r["classe"]] / w / soma_pd  # pontos do índice por critério
            r["ganho"] = round(r["peso_indice"] * max(0.0, 1 - r["nota"]), 2)


    # nota provável no PNTP: parte do que o robô encontrou costuma ser recusada pelo Tribunal de Contas da UF.
    # Desconta metade da taxa de recusa de cada critério (calibração com 21 órgãos: erro médio de 12,2 para 10,4 pontos)
    ajuste_tribunal, aceite_uf = 0.0, None
    try:
        import oficial as _of
        aceite_uf = _of.aceite_tribunal(coleta["uf"], coleta["poder"]) if coleta.get("poder") in ("executivo", "camara") else None
        if aceite_uf is not None:
            for r in contam:
                if r["status"] in ("atende", "parcial") and "peso_indice" in r:
                    a_ = _of.aceite_tribunal(coleta["uf"], coleta["poder"], r["id"], _of.tipo_evidencia(r.get("evidencia"))) or aceite_uf
                    ajuste_tribunal += RIGOR_TRIBUNAL * r["nota"] * r["peso_indice"] * (1 - a_)
    except Exception:
        ajuste_tribunal = 0.0
    indice_provavel = round(max(0.0, indice - ajuste_tribunal), 1)

    encontrados = [r for r in resultados if r["cliques"] is not None and r["status"] in ("atende", "parcial")]
    ate3 = [r for r in encontrados if r["cliques"] <= LIMITE_CLIQUES]

    return {
        "coleta": {k: v for k, v in coleta.items() if k != "nos"},
        "data": hoje.isoformat(),
        "indice": indice,
        "indice_minimo": indice_min,
        "por_dimensao": por_dimensao,
        "nivel": nivel(indice, essenciais_ok),
        "essenciais_ok": essenciais_ok,
        "essenciais_falhando": [r["id"] for r in essenciais if r.get("nota_itens", r["nota"]) < 0.999],
        "dimensoes": dimensoes,
        "resultados": resultados,
        "tres_cliques": {"encontrados": len(encontrados), "ate3": len(ate3),
                         "acima": [r["id"] for r in encontrados if r["cliques"] > LIMITE_CLIQUES]},
        "paginas_visitadas": coleta.get("paginas_visitadas", 0),
        "oficial": _comparar_oficial(coleta, resultados, lambda cid, no: _avaliar_so_pagina(cid, no, criterios, coleta, hoje, taxas, taxa_d)),
        "indice_provavel": indice_provavel,
        "ajuste_tribunal": round(ajuste_tribunal, 1),
        "aceite_tribunal_uf": aceite_uf,
        "faixa": _previsao(_faixa(indice_provavel, indice, _chave_orgao(coleta)), resultados, coleta),
        "plano": _plano(indice, essenciais_ok, [r for r in essenciais if r.get("nota_itens", r["nota"]) < 0.999], contam),
    }


def _avaliar_so_pagina(cid, no, criterios, coleta, hoje, taxas, taxa_d):
    """Avalia o critério olhando só uma página (a indicada pelo PNTP), para explicar por que o robô escolheu outra."""
    c = next((x for x in criterios if x["id"] == cid), None)
    if not c or not no:
        return None
    sozinha = dict(coleta, nos=[no])
    sozinha.pop("_urls_erradas", None)
    return avaliar_criterio(c, sozinha, hoje, taxas, taxa_d)


def _comparar_oficial(coleta, resultados, avaliar_pagina=None):
    """Anexa a cada critério a resposta oficial do PNTP (quando o órgão foi avaliado)."""
    try:
        import oficial
        of = oficial.buscar(coleta["cidade"], coleta["uf"], coleta["poder"])
    except Exception:
        of = None
    if not of:
        return None
    iguais = comparados = 0
    for r in resultados:
        itens = of["criterios"].get(r["id"])
        if not itens:
            continue
        d_ok, nota = oficial.resumo_criterio(itens)
        r["oficial"] = {"itens": itens, "atende": d_ok, "nota": nota, "link": of["links"].get(r["id"])}
        if r["status"] != "manual":
            comparados += 1
            robo_ok = r["status"] in ("atende", "parcial")
            iguais += int(robo_ok == bool(d_ok))
    try:
        import evidencias
        ev = evidencias.comparar(resultados, coleta, of, avaliar_pagina)
    except Exception:
        ev = None
    return {k: of.get(k) for k in ("ciclo", "nome", "indice", "nivel", "essenciais", "site", "datas")} | {
        "concordancia": round(100 * iguais / comparados) if comparados else None, "comparados": comparados, "evidencias": ev,
        "etapas": _analisar_etapas(coleta, resultados, of)}


ETAPA_ROTULO = {
    "nao_declarado": "O órgão não declarou (respondeu \u201cnão\u201d no questionário), mas a informação está publicada",
    "recusado_tribunal": "O órgão declarou, mas o Tribunal de Contas recusou na validação",
    "robo_nao_achou": "O PNTP aceitou, mas o robô não encontrou",
}


def _analisar_etapas(coleta, resultados, of):
    """Separa a diferença entre a nota técnica (robô) e a oficial pelas etapas do PNTP:
    o que o órgão deixou de declarar, o que o Tribunal recusou e o que o robô não achou."""
    etapas = of.get("etapas") or {}
    if not etapas:
        return None
    try:
        import oficial
        aceite_uf = oficial.aceite_tribunal(coleta["uf"], coleta["poder"])
    except Exception:
        oficial, aceite_uf = None, None
    grupos = {k: [] for k in ETAPA_ROTULO}
    pontos = {k: 0.0 for k in ETAPA_ROTULO}
    pontos["itens"] = 0.0
    for r in resultados:
        o = r.get("oficial")
        if not o or r["status"] == "manual" or "peso_indice" not in r:
            continue
        cod = etapas.get(r["id"], "")
        r["etapa"] = cod
        robo_ok = r["status"] in ("atende", "parcial")
        nota_of = o["nota"] or 0.0
        dif = (r["nota"] - nota_of) * r["peso_indice"]
        if robo_ok and not o["atende"]:
            grupo = "nao_declarado" if cod[:1] in ("F", "N") else "recusado_tribunal"
        elif not robo_ok and o["atende"]:
            grupo = "robo_nao_achou"
        else:
            pontos["itens"] += dif
            continue
        pontos[grupo] += dif
        item = {"id": r["id"], "texto": r["texto"], "classe": r["classe"], "pontos": round(dif, 2),
                "evidencia": r.get("evidencia"), "link_pntp": o.get("link")}
        if grupo == "recusado_tribunal" and oficial:
            item["aceite_tribunal"] = oficial.aceite_tribunal(coleta["uf"], coleta["poder"], r["id"])
        grupos[grupo].append(item)
    for g in grupos.values():
        g.sort(key=lambda x: -abs(x["pontos"]))
    # garantia da qualidade (revisão da ATRICON): critérios em que a revisão mudou o que o Tribunal tinha validado
    gq = sorted((cid for cid, cod in etapas.items() if len(cod) == 4 and cod[2] in "TF" and cod[1] in "TF" and cod[2] != cod[1]),
                key=lambda c: [int(x) for x in c.split(".")])
    oficial_ajustado = (of.get("indice") or 0) + pontos["nao_declarado"]
    return {"grupos": grupos, "garantia_mudou": gq, "indices_etapas": of.get("indices_etapas") or {},
            "historico": of.get("historico") or [], "pontos": {k: round(v, 1) for k, v in pontos.items()},
            "oficial_se_declarasse": round(oficial_ajustado, 1), "aceite_tribunal_uf": aceite_uf}


# ---------------------------------------------------------------- relatório

COR_NIVEL = {"Diamante": "#2b7bb9", "Ouro": "#b8860b", "Prata": "#7d8790", "Elevado": "#2e7d32",
             "Intermediário": "#ef8f00", "Básico": "#d4581f", "Inicial": "#c62828", "Inexistente": "#555"}
ROTULO_STATUS = {"atende": ("Atende", "ok"), "parcial": ("Parcial", "parcial"),
                 "nao_atende": ("Não atende", "nao"), "nao_encontrado": ("Não encontrado", "nao"),
                 "manual": ("Conferir", "manual")}


def _e(x):
    return html.escape(str(x if x is not None else ""))


def _a(url, texto="abrir"):
    """Link para uma página externa. Só vira link clicável se for http(s): os links da base do PNTP são digitados
    pelos órgãos e trazem de tudo (javascript:, file:///C:/Users/..., blob:), e um javascript: rodaria dentro do
    programa ao ser clicado."""
    u = str(url or "").strip()
    if not u:
        return "—"
    if not re.match(r"https?://", u, re.I):
        return '<span title="%s">%s (link não é http)</span>' % (_e(u), _e(texto))
    return '<a href="%s" target="_blank" rel="noopener noreferrer">%s</a>' % (_e(u), _e(texto))


def _icone(ok):
    return "✔" if ok is True else ("✘" if ok is False else "?")


def _tabela_dimensoes(res):
    pd = pesos_dimensao()
    linhas = []
    for dim, pct in (res.get("por_dimensao") or {}).items():
        cor = "#2e7d32" if pct >= 85 else ("#ef8f00" if pct >= 60 else "#c62828")
        barra = '<div style="background:#eee;border-radius:4px;width:220px;display:inline-block;vertical-align:middle">' \
                '<div style="background:%s;width:%d%%;height:10px;border-radius:4px"></div></div>' % (cor, round(pct))
        linhas.append("<tr><th>%s. %s <small>(peso %g)</small></th><td>%s <b style='color:%s'>%.0f%%</b></td></tr>"
                      % (_e(dim), _e(res["dimensoes"].get(dim, "")), pd.get(dim, 1), barra, cor, pct))
    return "".join(linhas)


def _raizes_oficiais(col):
    ofi = col.get("raizes_oficiais")
    if not ofi:
        return "—"
    nossas = set(col.get("raizes", []))
    iguais = [r for r in ofi if r in nossas]
    texto = "<br>".join(_e(r) + (' <span class="ok">✔ mesma raiz</span>' if r in nossas else ' <span class="nao">⚠ diferente</span>') for r in ofi)
    outras = col.get("oficial_outra_raiz") or []
    if outras:
        texto += ("<br><small>%d evidência(s) da avaliação oficial estão em outra raiz e não foram contadas. "
                  "Confirme qual é o portal oficial do órgão: se o portal mudou, a avaliação oficial pode estar desatualizada; "
                  "se o robô entrou no portal errado, informe o endereço certo no campo opcional.</small>" % len(outras))
    elif iguais:
        texto += "<br><small>O portal avaliado é o mesmo da avaliação oficial.</small>"
    return texto


def _fora_da_raiz(col):
    fora = col.get("fora_da_raiz") or []
    if not fora:
        return "nenhum"
    itens = "".join("<li>%s — <small>%s</small></li>" % (_e(x["raiz"]), _e(x["texto"])) for x in fora[:12])
    return "<ul style='margin:0;padding-left:18px'>%s</ul>" % itens


def _card_oficial(of):
    if not of:
        return ('<div class="card"><div>Resultado oficial PNTP</div><div class="nivel" style="color:#777">—</div>'
                '<small>Órgão não encontrado nos dados oficiais do PNTP (ou RPPS, que não é avaliado separadamente).</small></div>')
    cor = COR_NIVEL.get(of.get("nivel"), "#555")
    return ('<div class="card"><div>Resultado oficial PNTP {ciclo}</div><div class="nota" style="color:{cor}">{ind}</div>'
            '<div style="color:{cor};font-weight:600">{niv}</div>{quando}<small>Robô e avaliação oficial concordam em {conc}% dos {n} critérios '
            '(linhas em amarelo divergem: a situação pode ter mudado desde a avaliação oficial ou o robô errou).</small></div>').format(
        quando=_quando_oficial(of.get("datas")),
        ciclo=of["ciclo"], cor=cor, ind=("%.2f%%" % of["indice"]).replace(".", ",") if of.get("indice") is not None else "—",
        niv=_e(of.get("nivel")), conc=of.get("concordancia"), n=of.get("comparados"))


def _secao_evidencias(res):
    """Compara o link que o PNTP registrou como evidência com a página escolhida pelo robô."""
    ev = (res.get("oficial") or {}).get("evidencias")
    if not ev or not ev.get("linhas"):
        return ""
    import evidencias as _ev
    c = ev["contagem"]
    n = ev["comparaveis"] or 1
    pct = lambda x: round(100 * x / n)
    resumo = ("<p>O PNTP registrou %d evidências que apontam uma página específica (e outras %d que são só a página inicial). "
              "O robô escolheu <b>a mesma página em %d (%d%%)</b> e <b>a mesma seção em %d (%d%%)</b>; "
              "em %d (%d%%) abriu a página do PNTP mas escolheu outra; em %d (%d%%) não chegou à página do PNTP. "
              "Em <b>%d</b> critérios o PNTP achou a informação e o robô não.</p>%s") % (
        ev["comparaveis"], ev["genericos"], c["igual"], pct(c["igual"]), c["mesma_secao"], pct(c["mesma_secao"]),
        c["visitou"], pct(c["visitou"]), c["nao_visitou"], pct(c["nao_visitou"]), ev["robo_nao_achou_pntp_achou"],
        ("<p><small>Quando o robô escolheu outra página: " + "; ".join(
            "%s: %d" % (_e(_ev.MOTIVO[k]), v) for k, v in (ev.get("motivos") or {}).items() if v) + ".</small></p>")
        if any((ev.get("motivos") or {}).values()) else "")
    cor = {"igual": "ok", "mesma_secao": "ok", "visitou": "parcial", "nao_visitou": "nao"}
    linhas = []
    for l in ev["linhas"]:
        marcas = []
        if not l["pntp_atende"]:
            marcas.append("PNTP não aceitou")
        if l["generico"]:
            marcas.append("link do PNTP é a página inicial")
        if l["pntp_outro_site"]:
            marcas.append("PNTP aceitou link de outro site")
        if l["fora_do_ar"]:
            marcas.append("link do PNTP fora do ar hoje")
        if l["pntp_atende"] and not l["robo_atende"]:
            marcas.append("<b>robô não achou</b>")
        if l.get("motivo"):
            marcas.append(_e(_ev.MOTIVO[l["motivo"]]) + (": " + _e(l["motivo_detalhe"]) if l.get("motivo_detalhe") else ""))
        if l.get("robo_generico") and not l["generico"]:
            marcas.append("robô indicou página genérica")
        robo = _a(l["evidencia_robo"])
        linhas.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
                      "<td><span class='st %s'%s>%s</span></td><td><small>%s</small></td></tr>" % (
                          _e(l["id"]), _e(l["texto"]), _a(l["link_pntp"]), robo,
                          cor[l["categoria"]] if l["pntp_atende"] and not l["generico"] else "",
                          "" if l["pntp_atende"] and not l["generico"] else " style='color:#888;font-weight:400'",
                          _e(_ev.ROTULO[l["categoria"]]), " · ".join(marcas)))
    return ("<section id='evid_pntp'><h2>Evidências: PNTP × robô</h2>%s<details><summary>Ver critério a critério (%d)</summary>"
            "<table><tr><th>Nº</th><th>Critério</th><th>Link do PNTP</th><th>Página do robô</th><th>Comparação</th><th>Observações</th></tr>"
            "%s</table></details><p class='aviso'>“Mesma seção”: os dois endereços estão no mesmo trecho do site (um dentro do outro) "
            "ou na mesma tela do Portal da Transparência. Quando o robô escolhe outra página, as duas podem ser válidas: confira e, "
            "se a do PNTP for a certa, use o botão 🔗 na tabela de critérios para ensinar o sistema.</p></section>") % (
        resumo, len(ev["linhas"]), "".join(linhas))


def _pts(v):
    return ("%+.1f" % v).replace(".", ",")


def _secao_etapas(res, cliente=False):
    """Explica a diferença entre a nota técnica (o que está publicado) e a nota oficial do PNTP pelas etapas:
    autoavaliação do órgão, validação do Tribunal de Contas e o que o robô não achou."""
    of = res.get("oficial") or {}
    et = of.get("etapas")
    if not et:
        return ""
    g, p = et["grupos"], et["pontos"]
    nd = g["nao_declarado"]
    if cliente:
        if not nd:
            return ""
        linhas = "".join("<li><b>%s</b> %s <span class='tag %s'>%s</span> <span class='ganho'>%s pts</span></li>" % (
            _e(x["id"]), _e(x["texto"]), x["classe"], NOME_CLASSE[x["classe"]], _pts(x["pontos"])) for x in nd)
        return ("<h3>3. Declarar no questionário do PNTP (PNTP %s)</h3>"
                "<p>Estas informações já estão publicadas, mas o órgão respondeu “não” no questionário do PNTP. "
                "Basta declará-las, com o link, no próximo ciclo: juntas valem cerca de <b>%s pontos</b> no índice.</p><ul>%s</ul>") % (
            of.get("ciclo", ""), ("%.1f" % p["nao_declarado"]).replace(".", ","), linhas)

    def tabela(itens, extra=False):
        if not itens:
            return "<p class='aviso'>Nenhum.</p>"
        cab = "<tr><th>Nº</th><th>Critério</th><th>Pontos</th><th>Página do robô</th><th>Link do PNTP</th>%s</tr>" % (
            "<th>Aceite do Tribunal neste critério</th>" if extra else "")
        lin = []
        for x in itens:
            ac = x.get("aceite_tribunal")
            lin.append("<tr><td>%s</td><td>%s%s</td><td>%s</td><td>%s</td><td>%s</td>%s</tr>" % (
                _e(x["id"]), _e(x["texto"]), _icone_ajuda(x["id"], res["coleta"]["poder"]), _pts(x["pontos"]),
                _a(x.get("evidencia")),
                _a(x["link_pntp"]) if str(x.get("link_pntp") or "").startswith("http") else "—",
                ("<td>%d%%</td>" % round(100 * ac) if ac is not None else "<td>—</td>") if extra else ""))
        return "<table>%s%s</table>" % (cab, "".join(lin))

    au = et.get("aceite_tribunal_uf")
    resumo = (
        "<table class='info'>"
        "<tr><th>Nota técnica do robô (o que está publicado hoje)</th><td><b>%s%%</b></td></tr>"
        "<tr><th>Nota oficial do PNTP</th><td><b>%s%%</b></td></tr>"
        "<tr><th>Diferença explicada por:</th><td></td></tr>"
        "<tr><th>&nbsp;&nbsp;O órgão não declarou o que publica (%d critérios)</th><td>%s pts</td></tr>"
        "<tr><th>&nbsp;&nbsp;O Tribunal recusou o que o órgão declarou (%d critérios)</th><td>%s pts</td></tr>"
        "<tr><th>&nbsp;&nbsp;O robô não achou o que o PNTP aceitou (%d critérios)</th><td>%s pts</td></tr>"
        "<tr><th>&nbsp;&nbsp;Itens de atualidade, série, gravação e filtro</th><td>%s pts</td></tr>"
        "<tr><th>Nota oficial se o órgão tivesse declarado tudo o que publica</th><td><b>%s%%</b></td></tr>"
        "%s</table>") % (
        ("%.1f" % res["indice"]).replace(".", ","), ("%.2f" % (of.get("indice") or 0)).replace(".", ","),
        len(nd), _pts(p["nao_declarado"]), len(g["recusado_tribunal"]), _pts(p["recusado_tribunal"]),
        len(g["robo_nao_achou"]), _pts(p["robo_nao_achou"]), _pts(p["itens"]),
        ("%.1f" % et["oficial_se_declarasse"]).replace(".", ","),
        ("<tr><th>Rigor do Tribunal de Contas (%s)</th><td>aceitou %d%% do que os órgãos declararam no ciclo</td></tr>" % (
            _e(res["coleta"]["uf"]), round(100 * au))) if au is not None else "")
    resumo = resumo.replace("</table>", _linhas_etapas_pntp(et) + "</table>", 1)
    return ("<section id='etapas_pntp'><h2>Por que a nota oficial é diferente</h2>"
            "<p>No PNTP, o próprio órgão responde o questionário e o Tribunal de Contas valida as respostas. "
            "O robô olha o portal como está publicado. A diferença entre as duas notas vem destas etapas:</p>%s"
            "<details><summary>O órgão não declarou, mas está publicado (%d) — pontos fáceis de recuperar</summary>%s</details>"
            "<details><summary>O Tribunal recusou (%d) — conferir se a página tem tudo o que a pergunta exige</summary>%s"
            "<p class='aviso'>Use o ícone ? para ver a pergunta completa: o Tribunal costuma recusar quando falta algum dado exigido "
            "(ex.: número do empenho, credor, situação da obra) ou quando a consulta está vazia ou desatualizada.</p></details>"
            "<details><summary>O robô não achou (%d) — ensine pelo botão 🔗 na tabela de critérios</summary>%s</details>"
            "%s</section>") % (resumo, len(nd), tabela(nd), len(g["recusado_tribunal"]), tabela(g["recusado_tribunal"], True),
                               len(g["robo_nao_achou"]), tabela(g["robo_nao_achou"]), _secao_historico(et, nd))


def _fmt(v, casas=2):
    return ("%%.%df%%%%" % casas % v).replace(".", ",") if isinstance(v, (int, float)) else "—"


def _linhas_etapas_pntp(et):
    """Caminho da nota dentro do PNTP: autoavaliação do órgão, validação do Tribunal, revisão da ATRICON."""
    ie = et.get("indices_etapas") or {}
    linhas = ""
    if ie:
        passos = [("Autoavaliação do órgão", ie.get("avaliacao")), ("Validação do Tribunal", ie.get("validacao")),
                  ("Garantia da qualidade (ATRICON)", ie.get("revisao"))]
        linhas += "<tr><th>Nota em cada etapa do PNTP</th><td>%s</td></tr>" % " → ".join(
            "%s: <b>%s</b>%s" % (n, _fmt(x["indice"]), (" (%s)" % _e(x["nivel"])) if x.get("nivel") else "")
            for n, x in passos if x)
    if et.get("garantia_mudou"):
        linhas += ("<tr><th>A garantia da qualidade (ATRICON) mudou a validação do Tribunal em</th><td>%s</td></tr>"
                   % ", ".join(_e(c) for c in et["garantia_mudou"]))
    return linhas


def _secao_historico(et, nao_declarados_agora):
    hist = et.get("historico") or []
    if not hist:
        return ("<p class='aviso'>Histórico do órgão nos ciclos anteriores: converta as bases de 2023 a 2025 da ATRICON com "
                "<b>3-atualizar-dados-pntp.bat</b> para ver a evolução e o que o órgão deixa de declarar de um ano para o outro.</p>")
    agora = {x["id"] for x in nao_declarados_agora}
    lin = "".join("<tr><td>%d</td><td>%s</td><td>%s</td><td>%d</td><td>%d</td></tr>" % (
        h["ano"], _fmt(h.get("indice")), _e(h.get("nivel") or "—"), len(h["nao_declarados"]), len(h["recusados"])) for h in hist)
    repetidos = sorted(agora & set(hist[0]["nao_declarados"]), key=lambda c: [int(x) for x in c.split(".")])
    rep_txt = ("<p>Já publicados e não declarados também em %d: <b>%s</b>. É um padrão do órgão: vale orientar quem "
               "preenche o questionário.</p>" % (hist[0]["ano"], ", ".join(repetidos))) if repetidos else ""
    return ("<h3>Histórico do órgão no PNTP</h3><table><tr><th>Ciclo</th><th>Índice</th><th>Nível</th>"
            "<th>Critérios não declarados</th><th>Declarados e recusados</th></tr>%s</table>%s") % (lin, rep_txt)


def _quando_oficial(datas):
    if not datas:
        return ""
    ini, fim = (datetime.date.fromisoformat(d) for d in datas)
    meses = max(0, round((datetime.date.today() - fim).days / 30.4))
    periodo = fim.strftime("%d/%m/%Y") if ini == fim else "%s a %s" % (ini.strftime("%d/%m"), fim.strftime("%d/%m/%Y"))
    return ("<div style='margin:4px 0;font-size:13px'>Respostas registradas no PNTP em <b>%s</b>%s</div>"
            % (periodo, (" — <b>há %d %s</b>; o portal pode ter mudado desde então" % (meses, "mês" if meses == 1 else "meses")) if meses >= 1 else ""))


def _card_faixa(res):
    fx = res.get("faixa")
    if not fx:
        return ""
    au = res.get("aceite_tribunal_uf")
    rigor = ("O Tribunal de Contas de %s aceitou %d%% do que os órgãos declararam no último ciclo; "
             "por isso a nota provável desconta %s pontos da nota técnica. " % (
                 _e(res["coleta"].get("uf")), round(100 * au), ("%.1f" % res.get("ajuste_tribunal", 0)).replace(".", ","))) if au else ""
    ft = fx.get("faixa_tecnica")
    quais = ("órgãos com nota técnica entre %d%% e %d%%" % tuple(ft)) if ft else "órgãos"
    comp = fx.get("componentes")
    if comp:
        rigor += ("Nota prevista = 40%% da nota provável sem histórico (%s%%) + 40%% do histórico do órgão no PNTP %s, critério a "
                  "critério (%s%%) + 20%% da nota oficial %s (%s%%). " % (
                      _br(comp["provavel"]), comp["ciclo"], _br(comp["historico"]), comp["ciclo"], _br(comp["oficial_anterior"])))
    nv = nivel(fx["provavel"], res.get("essenciais_ok"))
    return ('<div class="card"><div>Nota prevista no PNTP</div><div class="nota" style="color:#1d3557">{p}%</div>'
            '<div class="nivel" style="color:{cn}">{nv}</div>'
            '<small>{rigor}Faixa: entre <b>{a}%</b> e <b>{b}%</b> (diferença medida em {n} {quais} com nota oficial). '
            'Se o órgão deixar de declarar o que publica, a nota oficial fica abaixo da faixa.</small></div>').format(
        p=("%.1f" % fx["provavel"]).replace(".", ","), a=("%.1f" % fx["min"]).replace(".", ","), rigor=rigor,
        b=("%.1f" % fx["max"]).replace(".", ","), n=fx.get("amostras") or "vários", quais=quais,
        nv=_e(nv), cn=COR_NIVEL.get(nv, "#555"))


def _chave_orgao(col):
    try:
        import aprendizado
        return aprendizado.chave_orgao(col.get("cidade"), col.get("uf"), col.get("poder"))
    except Exception:
        return ""


_PERGUNTAS = None
NOME_ITEM = {"D": "Disponibilidade", "A": "Atualidade", "S": "Série histórica", "G": "Gravação de relatórios", "F": "Filtro de pesquisa"}
EXPLICA_CLASSE = {
    "E": "Essencial (peso 2): precisa ser atendido para o órgão chegar a Prata, Ouro ou Diamante.",
    "O": "Obrigatória (peso 1,5): exigida por lei; conta na nota, mas não bloqueia o selo.",
    "R": "Recomendada (peso 1): boa prática; soma pontos na nota.",
}


def _ajuda_criterio(cid, poder):
    """Texto da legenda "?" de cada critério: pergunta oficial da Matriz PNTP 2026, classe, itens e regras do critério."""
    global _PERGUNTAS
    if _PERGUNTAS is None:
        try:
            with open(os.path.join(PASTA, "dados", "perguntas_2026.json"), encoding="utf-8") as f:
                _PERGUNTAS = json.load(f)
        except Exception:
            _PERGUNTAS = {}
    try:
        c = next((x for x in carregar_criterios(poder)[0] if x["id"] == cid), None)
    except Exception:
        c = None
    if not c:
        return ""
    linhas = ["Critério %s — %s" % (cid, _PERGUNTAS.get(cid) or c["texto"]), "", EXPLICA_CLASSE.get(c["classe"], ""), "", "O avaliador confere:"]
    dias = c.get("dias", DIAS_ATUALIDADE)
    explica = {
        "D": "a informação está publicada e acessível no site ou no portal",
        "A": ("traz o exercício atual" if c.get("atual_por_ano") else
              "está atualizada para o exercício (documento anual, prazo de até %d dias)" % dias if dias >= 360 else
              "foi atualizada nos últimos %d dias" % dias),
        "S": "mostra o histórico dos últimos 3 anos",
        "G": "permite baixar em formato editável (planilha, CSV, ODS...)",
        "F": "tem filtro ou campo de pesquisa para localizar os dados",
    }
    pesos = {"D": "30%", "A": "30%", "S": "20%", "G": "10%", "F": "10%"}
    for i in c["itens"]:
        linhas.append("• %s (%s): %s" % (NOME_ITEM[i], pesos[i], explica[i]))
    if "D" in c["itens"]:
        linhas.append("Sem disponibilidade, o critério vale zero.")
    if cid in DECLARAVEIS:
        linhas += ["", "Se não houve %s no período, uma declaração de inexistência publicada no portal atende." % DECLARAVEIS[cid]]
    elif cid in SEM_DECLARACAO:
        linhas += ["", "Declaração de inexistência não atende: o órgão precisa publicar a informação."]
    return "\n".join(l for l in linhas if l is not None).replace("\n\n\n", "\n\n")


def _icone_ajuda(cid, poder):
    texto = _ajuda_criterio(cid, poder)
    return ("<span class='ajuda' tabindex='0' data-dica='%s'>?</span>" % _e(texto)) if texto else ""


def gerar_html(res):
    col = res["coleta"]
    site, portal = col.get("site", {}), col.get("portal", {})
    cor = COR_NIVEL.get(res["nivel"], "#555")
    data_br = datetime.date.fromisoformat(res["data"]).strftime("%d/%m/%Y")
    t3 = res["tres_cliques"]

    def linha_info(rotulo, valor):
        return "<tr><th>%s</th><td>%s</td></tr>" % (_e(rotulo), valor)

    def link(url):
        return _a(url, url)

    def sim_nao(v):
        return '<span class="ok">Sim</span>' if v else '<span class="nao">Não</span>'

    acesso = "".join([
        linha_info("Site oficial", link(site.get("url")) + (" <small>(%s)</small>" % _e(site.get("como")) if site.get("como") else "")),
        linha_info("Tempo para abrir o site", "%.1f s" % site["tempo"] if site.get("tempo") else "—"),
        linha_info("Link do portal na página inicial", sim_nao(portal.get("link_na_capa"))
                   + (' — "%s"' % _e(portal.get("link_texto")) if portal.get("link_texto") else "")
                   + (" <small>(no topo da página)</small>" if portal.get("link_no_topo") else "")),
        linha_info("Portal da transparência", link(portal.get("url"))),
        linha_info("Portal da Betha", sim_nao(portal.get("betha"))),
        linha_info("Cliques até o portal", (_e(portal["cliques"]) + " <small>(sobram %d para chegar às informações)</small>" % max(LIMITE_CLIQUES - portal["cliques"], 0)) if portal.get("cliques") is not None else "—"),
        linha_info("Tempo para abrir o portal", "%.1f s" % portal["tempo"] if portal.get("tempo") else "—"),
        linha_info("Raiz do portal avaliada", "<br>".join(_e(x) for x in col.get("raizes", [])) or "—"),
        linha_info("Raiz usada na avaliação oficial", _raizes_oficiais(col)),
        linha_info("Links para outras raízes (não contados)", _fora_da_raiz(col)),
        linha_info("Exige login", ('<span class="nao">Sim</span>' if portal.get("login") else '<span class="ok">Não</span>') if portal.get("url") else "—"),
    ])

    prioridades = [r for r in res["resultados"] if r["status"] in ("nao_encontrado", "nao_atende", "parcial")]
    prioridades.sort(key=lambda r: (-PESO_CLASSE[r["classe"]], r["nota"]))
    lista_prior = "".join(
        "<li><b>%s</b> <span class='tag %s'>%s</span> %s<br><small>%s</small></li>"
        % (_e(r["id"]), r["classe"], NOME_CLASSE[r["classe"]], _e(r["texto"]) + _icone_ajuda(r["id"], col["poder"]), _e(" ".join(r["melhorias"])))
        for r in prioridades[:15])

    blocos = []
    for dim, nome in res["dimensoes"].items():
        rs = [r for r in res["resultados"] if r["id"].split(".")[0] == dim]
        if not rs:
            continue
        linhas = []
        for r in rs:
            rot, css = ROTULO_STATUS[r["status"]]
            itens = " ".join('<span title="%s: %s" class="it">%s %s</span>' % (_e(NOME_ITEM[i]), _e(det), i, _icone(ok))
                             for i, (ok, det) in r["itens"].items())
            cliques = "—" if r["cliques"] is None else str(r["cliques"])
            if r["cliques"] is not None and r["cliques"] > LIMITE_CLIQUES:
                cliques = '<span class="nao">%s</span>' % cliques
            pc = portal.get("cliques")
            if r["cliques"] is not None and pc and r["cliques"] > pc:
                cliques += "<br><small>%d até o portal + %d no portal</small>" % (pc, r["cliques"] - pc)
            evid = _a(r["evidencia"])
            caminho = " › ".join(r.get("caminho") or [])
            of = r.get("oficial")
            if of:
                of_itens = " ".join('<span class="it">%s %s</span>' % (ch.upper(), "✔" if ch.isupper() else "✘") for ch in sorted(of["itens"], key=lambda c: "DASGF".index(c.upper())))
                of_cel = "<span class='st %s'>%s</span><br>%s" % ("ok" if of["atende"] else "nao", "Atende" if of["atende"] else "Não atende", of_itens)
                if of.get("link"):
                    of_cel += '<br>' + _a(of["link"], "evidência oficial")
                diverge = r["status"] != "manual" and (r["status"] in ("atende", "parcial")) != bool(of["atende"])
            else:
                of_cel, diverge = "—", False
            achou = r["status"] in ("atende", "parcial")
            frase = ""
            if r.get("evidencia"):
                no_ev = next((n for n in col.get("nos", []) if n.get("url") == r["evidencia"]), None)
                if no_ev:
                    try:
                        import aprendizado
                        frase = aprendizado.frase_do_no(no_ev) or ""
                    except Exception:
                        frase = ""
            fb = ("<div class='fb' data-crit='%s' data-url='%s' data-frase='%s'>"
                  "<button type='button' class='fbb' data-v='acertou' data-dica='%s'>✔</button>"
                  "<button type='button' class='fbb' data-v='errou' data-dica='%s'>✘</button>"
                  "<button type='button' class='fbb' data-v='link' data-dica='Informar o link certo desta informação'>🔗</button></div>"
                  % (_e(r["id"]), _e(r.get("evidencia") or ""), _e(frase),
                     "O robô acertou: a evidência é essa mesmo" if achou else "O robô acertou: o órgão não publica isso",
                     "O robô errou: essa página não serve" if achou else "O robô errou: a informação existe (informe o link)"))
            linhas.append(
                "<tr%s><td>%s</td><td>%s<br><small>%s</small></td><td><span class='tag %s'>%s</span></td>"
                "<td><span class='st %s'>%s</span><br><small>%d%%</small></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td><small>%s</small></td><td>%s</td></tr>"
                % (" class='diverge'" if diverge else "", _e(r["id"]), _e(r["texto"]) + _icone_ajuda(r["id"], col["poder"]), _e(caminho), r["classe"], NOME_CLASSE[r["classe"]], css, rot,
                   round(r["nota"] * 100), itens, of_cel, cliques, evid, _e(" ".join(r.get("melhorias", []))), fb))
        blocos.append("<h3>%s. %s</h3><table class='crit'><tr><th>Nº</th><th>Critério</th><th>Classe</th><th>Situação</th>"
                      "<th>Itens (robô hoje)</th><th>Oficial PNTP</th><th>Cliques</th><th>Evidência</th><th>Melhoria sugerida</th><th>Robô acertou?</th></tr>%s</table>"
                      % (_e(dim), _e(nome), "".join(linhas)))

    essenciais = ("Todos os critérios essenciais foram atendidos." if res["essenciais_ok"] else
                  "Critérios essenciais com pendência: " + ", ".join(res["essenciais_falhando"])
                  + ". Sem eles não há selo (Diamante, Ouro ou Prata).")

    return """<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<title>Avaliação de transparência — {orgao}</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;margin:0;background:#f4f5f7;color:#222}}
.pg{{max-width:1150px;margin:0 auto;padding:24px}}
header{{background:#1d3557;color:#fff;padding:20px 24px;border-radius:10px}}
header h1{{margin:0 0 4px;font-size:22px}} header p{{margin:0;opacity:.85}}
.cards{{display:flex;gap:16px;margin:18px 0;flex-wrap:wrap}}
.card{{background:#fff;border-radius:10px;padding:16px 20px;flex:1;min-width:200px;box-shadow:0 1px 3px #0002}}
.nota{{font-size:44px;font-weight:700;color:{cor}}} .nivel{{font-size:22px;font-weight:600;color:{cor}}}
section{{background:#fff;border-radius:10px;padding:16px 20px;margin:16px 0;box-shadow:0 1px 3px #0002}}
table{{border-collapse:collapse;width:100%}} th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid #eee;vertical-align:top;font-size:13px}}
.info th{{width:260px;color:#555}} .crit th{{background:#f0f2f5}}
.tag{{font-size:11px;padding:2px 6px;border-radius:8px;color:#fff;white-space:nowrap}} .tag.E{{background:#c62828}} .tag.O{{background:#1565c0}} .tag.R{{background:#6d6d6d}}
.st{{font-weight:600}} .ok{{color:#2e7d32;font-weight:600}} .nao{{color:#c62828;font-weight:600}} .parcial{{color:#ef8f00}} .manual{{color:#6a1b9a}}
.it{{display:inline-block;font-size:11px;background:#f0f2f5;border-radius:4px;padding:1px 4px;margin:1px;cursor:help}}
small{{color:#666}} li{{margin-bottom:8px}}
.aviso{{font-size:12px;color:#666}} tr.diverge td{{background:#fff6e5}}
.ganho{{font-weight:700;color:#2e7d32;white-space:nowrap}} .meta{{font-size:14px}} .duas{{display:flex;gap:20px}} .duas>div{{flex:1}}
pre{{white-space:pre-wrap;background:#fafafa;border:1px solid #ddd;padding:12px;font-family:Georgia,serif;font-size:13px}}
.fb{{display:flex;gap:4px}} .fbb{{position:relative;width:28px;height:28px;border:1px solid #d5dbe5;border-radius:6px;background:#fff;cursor:pointer;font-size:13px;padding:0}}
.fbb:hover{{background:#1d3557;color:#fff}} .fbb.marcado{{background:#1d3557;color:#fff}}
.fbb[data-dica]:hover::after{{content:attr(data-dica);position:absolute;bottom:calc(100% + 6px);right:0;background:#222;color:#fff;font-size:12px;white-space:nowrap;padding:5px 9px;border-radius:5px;z-index:10}}
.fbok{{font-size:11px;color:#2e7d32}}
.ajuda{{position:relative;display:inline-flex;align-items:center;justify-content:center;width:16px;height:16px;margin-left:5px;border-radius:50%;background:#1d3557;color:#fff;font-size:11px;font-weight:700;cursor:help;vertical-align:1px;font-style:normal}}
.ajuda:hover::after,.ajuda:focus::after{{content:attr(data-dica);position:absolute;top:calc(100% + 7px);left:-8px;width:360px;background:#222;color:#fff;font-size:12px;font-weight:400;line-height:1.45;white-space:pre-line;text-align:left;padding:9px 11px;border-radius:6px;z-index:20;box-shadow:0 3px 10px #0004}}
.ajuda:hover::before,.ajuda:focus::before{{content:"";position:absolute;top:calc(100% + 2px);left:3px;border:5px solid transparent;border-bottom-color:#222;z-index:20}}
@media print{{body{{background:#fff}} section,.card{{box-shadow:none;border:1px solid #ddd}} .fb,.ajuda{{display:none}}}}
</style></head><body><div class="pg">
<header><h1>{orgao}</h1><p>{poder} · {cidade}/{uf} · avaliado em {data}</p></header>
<div class="cards">
 <div class="card"><div>Nota técnica (o que está publicado)</div><div class="nota">{indice:.1f}%</div><small>Pela fórmula do PNTP, com o que o robô encontrou no portal. Mínimo garantido: {indice_min:.1f}% (se nenhum item "?" for aceito)</small></div>
 <div class="card"><div>Nível</div><div class="nivel">{nivel}</div><small>{essenciais}</small></div>
 {card_faixa}
 {card_oficial}
 <div class="card"><div>Regra dos {lim} cliques</div><div class="nota" style="color:#1d3557">{ate3}/{enc}</div><small>informações a até {lim} cliques contados desde a página inicial do site oficial, incluindo o clique para entrar no portal</small></div>
</div>
{etapas}
<section><h2>Facilidade de acesso</h2><table class="info">{acesso}</table></section>
<section><h2>Nota por dimensão</h2><table class="info">{dims}</table></section>
{anterior}
<section><h2>Plano de melhoria (em ordem de impacto na nota)</h2>{plano}{link_cliente}
<p class="aviso">Depois que o órgão corrigir as pendências, use <a href="/?reconferir={nome_rel}">Conferir de novo só as pendências</a>
(2 a 5 minutos, sem refazer a avaliação inteira). O resultado sai como nova avaliação, comparada com esta.</p></section>
{declaracoes}
<section><h2>Critérios avaliados</h2>
<p class="aviso">Itens: D = disponibilidade, A = atualidade (até {dias} dias), S = série histórica (3 anos), G = gravação em formato editável, F = filtro de pesquisa. ✔ atende · ✘ não atende · ? conferir manualmente (em documentos PDF/planilha, o "?" é presumido como atendido no índice estimado). Passe o mouse sobre o item para ver o detalhe.</p>
{blocos}</section>
{evidencias}
<p class="aviso">Na coluna "Robô acertou?", marque ✔ ou ✘ e, se souber, informe o link certo (🔗). O sistema guarda onde está cada informação deste órgão e usa as correções para propor regras novas na tela Aprendizado. Funciona com o relatório aberto pelo programa.</p>
<script>
(function () {{
  var ORGAO = {orgao_js}, REL = {rel_js};
  document.addEventListener('click', function (ev) {{
    var b = ev.target.closest && ev.target.closest('.fbb');
    if (!b) return;
    var box = b.parentNode, v = b.getAttribute('data-v'), link = '';
    if (v === 'link') {{
      link = (prompt('Cole o link onde está a informação do critério ' + box.getAttribute('data-crit') + ':') || '').trim();
      if (!link) return;
      if (!/^https?:/.test(link)) {{ alert('O link precisa começar com http:// ou https://'); return; }}
      v = 'errou';
      if (box.getAttribute('data-url') && box.getAttribute('data-url') === link) v = 'acertou';
    }}
    fetch('/api/feedback', {{method: 'POST', headers: {{'Content-Type': 'application/json'}}, body: JSON.stringify({{
      orgao: ORGAO, relatorio: REL, criterio: box.getAttribute('data-crit'), veredito: v,
      url_robo: box.getAttribute('data-url') || null, frase: box.getAttribute('data-frase') || null, link: link || null}})}})
      .then(function (r) {{ return r.json().then(function (d) {{ if (!r.ok || d.erro) throw new Error(d.erro || 'erro'); }}); }})
      .then(function () {{
        box.querySelectorAll('.fbb').forEach(function (x) {{ x.classList.remove('marcado'); }});
        b.classList.add('marcado');
        var ok = box.parentNode.querySelector('.fbok') || document.createElement('div');
        ok.className = 'fbok'; ok.textContent = link ? 'Link guardado' : 'Registrado'; box.parentNode.appendChild(ok);
      }})
      .catch(function (e) {{ alert('Não foi possível registrar: abra o relatório pelo programa (Relatórios anteriores). ' + e.message); }});
  }});
}})();
</script>
<p class="aviso">Avaliação automática e estimada, feita por robô com base na Cartilha PNTP 2026 da ATRICON ({paginas} páginas visitadas). Índice calculado com os pesos por dimensão (Tabela 2) e por classe de critério (Essencial 2, Obrigatória 1,5, Recomendada 1). Itens marcados com ? ou "Conferir" precisam de verificação humana. O resultado oficial é o da autoavaliação do controle interno validada pelo Tribunal de Contas.</p>
</div></body></html>""".format(
        orgao=_e(col.get("orgao") or "Órgão avaliado"), poder=_e(NOME_PODER.get(col["poder"], col["poder"])),
        cidade=_e(col["cidade"]), uf=_e(col["uf"]), data=data_br, cor=cor, indice=res["indice"], indice_min=res.get("indice_minimo", res["indice"]),
        nivel=_e(res["nivel"]), essenciais=_e(essenciais), lim=LIMITE_CLIQUES, ate3=t3["ate3"], enc=t3["encontrados"],
        acesso=acesso, prior=lista_prior or "<li>Nenhuma pendência encontrada.</li>", dias=DIAS_ATUALIDADE,
        blocos="".join(blocos), paginas=res["paginas_visitadas"], dims=_tabela_dimensoes(res), card_oficial=_card_oficial(res.get("oficial")), card_faixa=_card_faixa(res),
        nome_rel=_e((res.get("arquivo_cliente") or "").replace("_cliente.html", ".html")),
        orgao_js=json.dumps(_chave_orgao(col)).replace("<", "\\u003c"),
        rel_js=json.dumps((res.get("arquivo_cliente") or "").replace("_cliente.html", ".html")).replace("<", "\\u003c"),
        anterior=_secao_anterior(res), plano=_secao_plano(res), declaracoes=_secao_declaracoes(res),
        evidencias=_secao_evidencias(res), etapas=_secao_etapas(res),
        link_cliente=('<p><a href="%s" target="_blank">Abrir a versão resumida para enviar ao cliente</a></p>' % _e(res["arquivo_cliente"])
                      if res.get("arquivo_cliente") else ""))


# ---------------------------------------------------------------- plano de melhoria, declarações, histórico

FAIXAS = [(30, "Básico"), (50, "Intermediário"), (75, "Prata"), (85, "Ouro"), (95, "Diamante")]

# critérios em que uma declaração de inexistência ("não houve") é aceita, e o assunto da declaração
DECLARAVEIS = {
    "5.1": "recebimento de recursos por meio de convênios, acordos ou instrumentos congêneres",
    "5.2": "repasse de recursos por meio de convênios, acordos, termos de fomento ou instrumentos congêneres",
    "5.3": "celebração de acordos sem transferência de recursos financeiros (acordos de cooperação técnica, termos de colaboração sem repasse)",
    "6.4": "contratação de estagiários",
    "6.5": "contratação de empresas terceirizadas com prestação de serviços por mão de obra residente",
    "6.6": "realização de concursos públicos ou processos seletivos",
    "6.7": "atos de concursos públicos ou processos seletivos (convocações, homologações e nomeações)",
    "7.1": "concessão de diárias",
    "8.5": "adesão a atas de registro de preços de outros órgãos",
    "8.7": "aplicação de sanções administrativas a licitantes ou contratados",
    "9.3": "contratos vigentes que exigissem designação de fiscal",
    "10.1": "execução de obras públicas",
    "10.2": "execução de obras públicas (quantitativos e preços contratados)",
    "10.3": "execução de obras públicas (quantitativos executados e preços pagos)",
    "10.4": "obras paralisadas",
    "12.8": "documentos classificados em grau de sigilo (reservado, secreto ou ultrassecreto)",
    "12.9": "informações desclassificadas nos últimos 12 (doze) meses",
    "16.1": "concessão de renúncia de receitas (incentivos ou benefícios fiscais)",
    "16.2": "renúncia de receitas na forma de desonerações tributárias",
    "16.3": "renúncia de receitas por beneficiário",
    "16.4": "projetos de incentivo à cultura ou ao esporte com renúncia de receita",
    "17.1": "recebimento de emendas parlamentares federais",
    "17.2": "recebimento de emendas parlamentares estaduais ou municipais",
    "17.3": "execução de recursos de emendas parlamentares",
    "20.10": "instituição de cota para o exercício da atividade parlamentar",
}


def _plano(indice, essenciais_ok, essenciais_pend, contam):
    """Pendências em ordem de impacto e o que falta para o próximo nível."""
    pend = sorted((r for r in contam if r.get("ganho", 0) > 0.05), key=lambda r: -r["ganho"])
    proxima = next(((v, n) for v, n in FAIXAS if v > indice), None)
    if not essenciais_ok and indice >= 75:
        proxima = (75, "Prata")  # o selo só vem com todos os essenciais
    plano = {"proxima": None, "faltam": 0.0, "corrigir": [], "essenciais": [r["id"] for r in essenciais_pend]}
    if proxima:
        alvo, nome = proxima
        acumulado, corrigir = indice, []
        # essenciais primeiro quando o alvo é um selo
        ordem = ([r for r in pend if r["id"] in plano["essenciais"]] if alvo >= 75 else []) + \
                [r for r in pend if not (alvo >= 75 and r["id"] in plano["essenciais"])]
        for r in ordem:
            if acumulado >= alvo and (alvo < 75 or all(e in corrigir for e in plano["essenciais"])):
                break
            corrigir.append(r["id"])
            acumulado += r["ganho"]
        plano.update(proxima=nome, alvo=alvo, faltam=round(max(alvo - indice, 0), 1),
                     corrigir=corrigir, chega_a=round(acumulado, 1), alcanca=acumulado >= alvo)
    plano["pendencias"] = [{"id": r["id"], "texto": r["texto"], "classe": r["classe"], "ganho": r["ganho"],
                            "status": r["status"], "melhorias": r.get("melhorias", []),
                            "declaravel": r["id"] in DECLARAVEIS and r["status"] in ("nao_encontrado", "nao_atende")}
                           for r in pend]
    return plano


def declaracao(cid, orgao, cidade, uf, hoje=None):
    hoje = hoje or datetime.date.today()
    anos = "%d, %d, %d e %d" % (hoje.year - 3, hoje.year - 2, hoje.year - 1, hoje.year)
    meses = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]
    return ("DECLARAÇÃO DE INEXISTÊNCIA\n\n"
            "A {orgao}, em atendimento à Lei Federal nº 12.527/2011 (Lei de Acesso à Informação) e aos critérios do "
            "Programa Nacional de Transparência Pública (PNTP), DECLARA, para os devidos fins, que nos exercícios de {anos} "
            "não houve {assunto}.\n\n"
            "Esta declaração será atualizada sempre que houver alteração da situação aqui informada.\n\n"
            "{cidade}/{uf}, {dia} de {mes} de {ano}.\n\n\n"
            "______________________________________\n"
            "Nome do responsável\nCargo").format(orgao=orgao, anos=anos, assunto=DECLARAVEIS[cid], cidade=cidade, uf=uf,
                                                  dia=hoje.day, mes=meses[hoje.month - 1], ano=hoje.year)


def _nome_orgao(col):
    # o nome lido do site só vale quando parece nome de órgão (não título de página, como "Home - Prefeitura de X")
    o = (col.get("orgao") or "").strip()
    if o and " - " not in o and " | " not in o and re.match(r"(prefeitura|camara|instituto|fundo|municipio)\b", norm(o)):
        return o
    base = {"executivo": "Prefeitura Municipal de ", "camara": "Câmara Municipal de ", "rpps": "Instituto de Previdência de "}
    return base.get(col.get("poder"), "") + col.get("cidade", "")


def buscar_anterior(coleta, pasta_rel, ignorar=None):
    """Resultado mais recente já salvo para o mesmo órgão (antes de gravar o atual)."""
    fim = "_%s-%s_%s.json" % (re.sub(r"[^a-z0-9]+", "-", norm(coleta["cidade"])).strip("-"), coleta["uf"].lower(), coleta["poder"])
    try:
        arqs = sorted((a for a in os.listdir(pasta_rel) if a.endswith(fim) and a != ignorar), reverse=True)
    except OSError:
        return None
    for a in arqs:
        try:
            with open(os.path.join(pasta_rel, a), encoding="utf-8") as f:
                ant = json.load(f)["resultado"]
            return ant
        except Exception:
            continue
    return None


def comparar_anterior(res, ant):
    if not ant:
        return None
    a = {r["id"]: r for r in ant.get("resultados", [])}
    melhorou, piorou = [], []
    for r in res["resultados"]:
        o = a.get(r["id"])
        if not o or r["status"] == "manual" or o["status"] == "manual":
            continue
        d = round(100 * (r["nota"] - o["nota"]))
        if d >= 10:
            melhorou.append({"id": r["id"], "texto": r["texto"], "antes": round(100 * o["nota"]), "agora": round(100 * r["nota"])})
        elif d <= -10:
            piorou.append({"id": r["id"], "texto": r["texto"], "antes": round(100 * o["nota"]), "agora": round(100 * r["nota"])})
    return {"data": ant.get("data"), "indice": ant.get("indice"), "nivel": ant.get("nivel"),
            "melhorou": melhorou, "piorou": piorou}


def pos_processar(res, coleta, pasta_rel, nome):
    """Chamado pelo programa depois da avaliação: compara com a anterior e grava a versão para o cliente."""
    try:  # aprende com esta avaliação (observações, memória do órgão, diferença para a nota oficial)
        import aprendizado
        res["aprendizado"] = aprendizado.registrar_avaliacao(res, coleta)
    except Exception as erro:
        res["aprendizado"] = {"erro": str(erro)}
    coleta.pop("_urls_erradas", None)
    try:
        res["anterior"] = comparar_anterior(res, buscar_anterior(coleta, pasta_rel))
    except Exception:
        res["anterior"] = None
    try:
        with open(os.path.join(pasta_rel, nome + "_cliente.html"), "w", encoding="utf-8") as f:
            f.write(gerar_html_cliente(res))
        res["arquivo_cliente"] = nome + "_cliente.html"
    except Exception:
        pass
    return res


def _secao_plano(res, cliente=False):
    pl = res.get("plano") or {}
    if not pl.get("pendencias"):
        return "<p>Nenhuma pendência encontrada.</p>"
    topo = ""
    corrigir = set(pl.get("corrigir", []))
    if cliente:  # metas pela nota prevista, não pela nota do portal
        prev = (res.get("faixa") or {}).get("provavel", res["indice"])
        prox = next(((v, n) for v, n in FAIXAS if v > prev), None)
        corrigir = set()
        if prox:
            falta, acum = prox[0] - prev, 0.0
            for p in pl["pendencias"]:
                if acum * FRACAO_CONTA >= falta:
                    break
                corrigir.add(p["id"])
                acum += p["ganho"]
            texto = ("<p class='meta'>Nota prevista: <b>%s%%</b>. Próximo nível: <b>%s</b> (%d%%), faltam <b>%s pontos</b>. "
                     "Pela experiência dos últimos ciclos, cerca de 6 em cada 10 pontos que se publicam passam a contar na "
                     "avaliação oficial. " % (_br(prev), _e(prox[1]), prox[0], _br(falta)))
            if acum * FRACAO_CONTA >= falta:
                texto += "Os itens marcados com ★ são os que, juntos, devem bastar para chegar lá.</p>"
            else:
                corrigir = set()
                texto += ("Publicar tudo o que falta soma %s pontos no portal (cerca de %s na nota prevista): para chegar lá é "
                          "preciso também reforçar o conteúdo e declarar no questionário (itens 2 e 3 abaixo).</p>"
                          % (_br(acum), _br(acum * FRACAO_CONTA)))
            topo = texto
    elif pl.get("proxima"):
        if pl["faltam"] <= 0:
            topo = ("<p class='meta'>A nota já alcança o nível <b>%s</b> (%d%%), mas o selo depende de cumprir 100%% dos "
                    "critérios essenciais (marcados com ★).</p>" % (_e(pl["proxima"]), pl["alvo"]))
        elif pl.get("alcanca"):
            topo = ("<p class='meta'>Para chegar ao nível <b>%s</b> (%d%%) faltam <b>%.1f pontos</b>. "
                    "Corrigindo os %d itens marcados com ★ o índice estimado vai para <b>%.1f%%</b>.</p>"
                    % (_e(pl["proxima"]), pl["alvo"], pl["faltam"], len(pl["corrigir"]), pl["chega_a"]))
        else:
            topo = ("<p class='meta'>Próximo nível: <b>%s</b> (%d%%), faltam <b>%.1f pontos</b>. "
                    "Mesmo corrigindo todas as pendências que o robô identificou, o índice chega a %.1f%%; "
                    "o restante depende de itens a conferir manualmente.</p>"
                    % (_e(pl["proxima"]), pl["alvo"], pl["faltam"], pl["chega_a"]))
    if pl.get("essenciais"):
        topo += ("<p class='meta' style='color:#c62828'>Critérios essenciais pendentes: <b>%s</b>. Sem eles não há selo "
                 "(Prata, Ouro ou Diamante), qualquer que seja a nota.</p>" % ", ".join(pl["essenciais"]))
    linhas = []
    lim = 25 if cliente else 40
    for p in pl["pendencias"][:lim]:
        estrela = "★ " if p["id"] in corrigir else ""
        acao = " ".join(p["melhorias"]) or "Publicar a informação."
        if p["declaravel"]:
            acao += " <i>Se não houve o fato no período, publique a declaração de inexistência (modelo abaixo).</i>"
        linhas.append("<tr><td>%s%s</td><td>%s <span class='tag %s'>%s</span></td><td>%s</td><td class='ganho'>+%.1f</td></tr>"
                      % (estrela, _e(p["id"]), _e(p["texto"]) + _icone_ajuda(p["id"], (res.get("coleta") or {}).get("poder", "executivo")),
                         p["classe"], NOME_CLASSE[p["classe"]], acao, p["ganho"]))
    return topo + ("<table class='crit'><tr><th>Nº</th><th>Critério</th><th>O que fazer</th><th>%s</th></tr>%s</table>"
                   % ("Pontos no portal" if cliente else "Pontos", "".join(linhas)))


FRACAO_CONTA = 0.6  # do que o robô acha e não contava no ciclo anterior, 50% a 65% contou no ciclo seguinte (TRANSICOES)


def _br(v):
    return ("%.1f" % v).replace(".", ",")


def _riscos_tribunal(res):
    """Critérios publicados que podem não contar: o Tribunal recusou no último ciclo, ou o Tribunal da UF aceita pouco."""
    col = res["coleta"]
    try:
        import oficial
    except Exception:
        oficial = None
    saida = []
    for r in res.get("resultados", []):
        if r["status"] not in ("atende", "parcial") or "peso_indice" not in r:
            continue
        cod = r.get("etapa") or ""
        aceite = None
        if oficial and col.get("poder") in ("executivo", "camara"):
            aceite = oficial.aceite_tribunal(col["uf"], col["poder"], r["id"])
        if cod[:1] == "T" and cod[-1:] == "F":
            motivo = "O Tribunal de Contas recusou este critério na última avaliação oficial."
        elif cod[-1:] != "T" and cod[:1] not in ("F", "N") and aceite is not None and aceite < 0.7:
            motivo = "O Tribunal de Contas de %s aceita só %d%% do que os órgãos declaram neste critério." % (col["uf"], round(100 * aceite))
        else:
            continue
        saida.append({"id": r["id"], "texto": r["texto"], "classe": r["classe"], "pontos": r["peso_indice"] * r["nota"],
                      "motivo": motivo, "evidencia": r.get("evidencia")})
    return sorted(saida, key=lambda x: -x["pontos"])


def _secao_reforcar(res):
    itens = _riscos_tribunal(res)
    if not itens:
        return ""
    linhas = "".join("<tr><td>%s</td><td>%s <span class='tag %s'>%s</span></td><td>%s Confira se a página traz tudo o que o "
                     "critério pede (veja o ícone ?), atualizado, e se o link declarado leva direto a ela.</td>"
                     "<td class='ganho'>%s</td></tr>" % (
                         _e(x["id"]), _e(x["texto"]) + _icone_ajuda(x["id"], res["coleta"].get("poder", "executivo")),
                         x["classe"], NOME_CLASSE[x["classe"]], _e(x["motivo"]), _br(x["pontos"])) for x in itens[:20])
    return ("<h3>2. Reforçar o conteúdo do que já está publicado</h3><p>Estas informações estão no portal, mas correm risco de "
            "não contar na avaliação oficial. Juntas valem até <b>%s pontos</b>.</p><table class='crit'><tr><th>Nº</th>"
            "<th>Critério</th><th>Por que há risco</th><th>Pontos</th></tr>%s</table>") % (
        _br(sum(x["pontos"] for x in itens)), linhas)


def _secao_declaracoes(res):
    col = res["coleta"]
    pend = [p for p in (res.get("plano") or {}).get("pendencias", []) if p["declaravel"]]
    if not pend:
        return ""
    hoje = datetime.date.fromisoformat(res["data"])
    blocos = "".join("<details><summary><b>%s</b> — %s</summary><pre>%s</pre></details>"
                     % (_e(p["id"]), _e(p["texto"]), _e(declaracao(p["id"], _nome_orgao(col), col["cidade"], col["uf"], hoje)))
                     for p in pend)
    return ("<section><h2>Modelos de declaração de inexistência</h2><p class='aviso'>Use somente quando o fato realmente não "
            "ocorreu no período. A declaração deve ser publicada na mesma seção do portal onde a informação ficaria, "
            "assinada e atualizada a cada exercício.</p>%s</section>" % blocos)


def _secao_anterior(res):
    an = res.get("anterior")
    if not an:
        return ""
    def lista(itens, sinal):
        return "".join("<li><b>%s</b> %s: %d%% → %d%%</li>" % (_e(i["id"]), _e(i["texto"]), i["antes"], i["agora"]) for i in itens) \
            or "<li><small>nenhum</small></li>"
    dif = res["indice"] - (an.get("indice") or 0)
    data_ant = datetime.date.fromisoformat(an["data"]).strftime("%d/%m/%Y") if an.get("data") else "?"
    return ("<section><h2>Comparação com a avaliação anterior</h2><p>Avaliação de %s: <b>%.1f%%</b> (%s) → agora <b>%.1f%%</b> (%s) "
            "<b style='color:%s'>%+.1f pontos</b></p><div class='duas'><div><h3 class='ok'>Melhorou</h3><ul>%s</ul></div>"
            "<div><h3 class='nao'>Piorou</h3><ul>%s</ul></div></div></section>"
            % (data_ant, an.get("indice") or 0, _e(an.get("nivel")), res["indice"], _e(res["nivel"]),
               "#2e7d32" if dif >= 0 else "#c62828", dif, lista(an["melhorou"], "+"), lista(an["piorou"], "-")))


def gerar_html_cliente(res):
    col = res["coleta"]
    fx = res.get("faixa") or {}
    nivel_prev = nivel(fx.get("provavel", res["indice"]), res.get("essenciais_ok"))
    comp = fx.get("componentes")
    base_prev = (" Combina o que está publicado com o histórico do órgão no PNTP %s." % comp["ciclo"]) if comp else ""
    of = res.get("oficial") or {}
    card_oficial = ('<div class="card"><div>Último resultado oficial (PNTP %s)</div><div class="nota" style="color:%s">%s%%</div>'
                    '<div class="nivel" style="color:%s">%s</div><small>Avaliação validada pelo Tribunal de Contas.</small></div>' % (
                        of.get("ciclo", ""), COR_NIVEL.get(of.get("nivel"), "#555"), ("%.2f" % of["indice"]).replace(".", ","),
                        COR_NIVEL.get(of.get("nivel"), "#555"), _e(of.get("nivel")))) if of.get("indice") is not None else ""
    cor = COR_NIVEL.get(res["nivel"], "#555")
    data_br = datetime.date.fromisoformat(res["data"]).strftime("%d/%m/%Y")
    dims = "".join("<tr><td>%s</td><td><div class='barra'><div style='width:%d%%;background:%s'></div></div></td><td>%.0f%%</td></tr>"
                   % (_e(res["dimensoes"].get(d, d)), v, "#2e7d32" if v >= 85 else ("#ef8f00" if v >= 50 else "#c62828"), v)
                   for d, v in res.get("por_dimensao", {}).items())
    return """<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8"><title>Transparência — {orgao}</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;margin:0;color:#222;background:#f4f5f7}} .pg{{max-width:900px;margin:0 auto;padding:24px}}
header{{background:#1d3557;color:#fff;padding:20px 24px;border-radius:10px}} header h1{{margin:0;font-size:22px}} header p{{margin:4px 0 0;opacity:.85}}
section{{background:#fff;border-radius:10px;padding:16px 20px;margin:16px 0;box-shadow:0 1px 3px #0002}}
.cards{{display:flex;gap:16px;margin:16px 0}} .card{{background:#fff;border-radius:10px;padding:14px 18px;flex:1;box-shadow:0 1px 3px #0002}}
.nota{{font-size:40px;font-weight:700;color:{cor}}} .nivel{{font-size:22px;font-weight:600;color:{cor}}}
.card.principal{{flex:1.3;border-top:4px solid #1d3557}} .card small{{display:block;margin-top:6px;color:#555}} h3{{font-size:16px;margin:18px 0 6px;color:#1d3557}}
table{{border-collapse:collapse;width:100%}} th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid #eee;font-size:13px;vertical-align:top}}
th{{background:#f0f2f5}} .ganho{{font-weight:700;color:#2e7d32;white-space:nowrap}} .meta{{font-size:14px}}
.tag{{font-size:10px;padding:1px 5px;border-radius:8px;color:#fff}} .tag.E{{background:#c62828}} .tag.O{{background:#1565c0}} .tag.R{{background:#6d6d6d}}
.areas td:nth-child(2){{width:55%}} .barra{{background:#eee;border-radius:4px;height:12px;width:100%}} .barra div{{height:12px;border-radius:4px}}
pre{{white-space:pre-wrap;background:#fafafa;border:1px solid #ddd;padding:12px;font-family:Georgia,serif;font-size:13px}}
.ajuda{{position:relative;display:inline-flex;align-items:center;justify-content:center;width:16px;height:16px;margin-left:5px;border-radius:50%;background:#1d3557;color:#fff;font-size:11px;font-weight:700;cursor:help;vertical-align:1px;font-style:normal}}
.ajuda:hover::after,.ajuda:focus::after{{content:attr(data-dica);position:absolute;top:calc(100% + 7px);left:-8px;width:360px;background:#222;color:#fff;font-size:12px;font-weight:400;line-height:1.45;white-space:pre-line;text-align:left;padding:9px 11px;border-radius:6px;z-index:20;box-shadow:0 3px 10px #0004}}
.ajuda:hover::before,.ajuda:focus::before{{content:"";position:absolute;top:calc(100% + 2px);left:3px;border:5px solid transparent;border-bottom-color:#222;z-index:20}}
.aviso{{font-size:12px;color:#666}} .imprimir{{float:right;background:#fff;color:#1d3557;border:0;padding:8px 14px;border-radius:6px;cursor:pointer;font-weight:600}}
@media print{{body{{background:#fff}} .imprimir,.ajuda{{display:none}} section,.card{{box-shadow:none;border:1px solid #ddd}} details{{display:block}} details>*{{display:block}}}}
</style></head><body><div class="pg">
<header><button class="imprimir" onclick="document.querySelectorAll('details').forEach(d=>d.open=true);window.print()">Salvar em PDF</button>
<h1>{orgao}</h1><p>Diagnóstico de transparência pelos critérios do PNTP 2026 (ATRICON) · {data}</p></header>
<div class="cards"><div class="card principal"><div>Nota prevista no PNTP</div><div class="nota" style="color:{cor_prev}">{fprov}%</div>
<div class="nivel" style="color:{cor_prev}">{nivel_prev}</div><small>Provavelmente entre {fmin}% e {fmax}%.{base_prev}</small></div>
<div class="card"><div>Potencial do portal</div><div class="nota">{indice_br}%</div><div class="nivel">{nivel}</div>
<small>O que já está publicado, pela fórmula do PNTP. É a nota que o órgão alcança se declarar tudo no questionário e o Tribunal aceitar.</small></div>
{card_oficial}</div>
<section><h2>Situação por área</h2><table class="areas">{dims}</table></section>
<section><h2>O que fazer para subir a nota</h2><h3>1. Publicar o que falta (em ordem de impacto)</h3>{plano}{reforcar}{etapas}</section>
{declaracoes}
<p class="aviso">Diagnóstico automático e estimado, com base na Cartilha PNTP 2026 da ATRICON. O resultado oficial é o da avaliação validada pelo Tribunal de Contas.</p>
</div></body></html>""".format(orgao=_e(_nome_orgao(col)), data=data_br, cor=cor, indice=res["indice"], nivel=_e(res["nivel"]),
                               cor_prev=COR_NIVEL.get(nivel_prev, "#1d3557"), nivel_prev=_e(nivel_prev), base_prev=base_prev,
                               card_oficial=card_oficial, reforcar=_secao_reforcar(res), indice_br=_br(res["indice"]),
                               dims=dims, plano=_secao_plano(res, cliente=True), declaracoes=_secao_declaracoes(res),
                               etapas=_secao_etapas(res, cliente=True),
                               fmin=("%.0f" % fx.get("min", res["indice"])),
                               fmax=("%.0f" % fx.get("max", res["indice"])),
                               fprov=_br(fx.get("provavel", res["indice"])))


def gerar_planilha_lote(itens, pasta_rel, nome):
    """Planilha (CSV para Excel) com o resumo de uma avaliação em lote."""
    import csv
    caminho = os.path.join(pasta_rel, nome + ".csv")
    with open(caminho, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Município", "Poder", "Situação", "Índice estimado", "Mínimo garantido", "Nível",
                    "Nota prevista", "Faixa prevista", "Nível previsto", "Essenciais pendentes",
                    "Índice oficial PNTP", "Nível oficial", "Concordância com o PNTP (%)", "Próximo nível", "Faltam (pontos)",
                    "Principais pendências (pontos)", "Relatório"])
        br = lambda v: ("%.1f" % v).replace(".", ",") if isinstance(v, (int, float)) else ""
        for it in itens:
            res = it.get("res") or {}
            of = res.get("oficial") or {}
            pl = res.get("plano") or {}
            pend = "; ".join("%s (+%s)" % (p["id"], br(p["ganho"])) for p in pl.get("pendencias", [])[:6])
            fx = res.get("faixa") or {}
            w.writerow([it["municipio"], NOME_PODER.get(it["poder"], it["poder"]), it.get("status", ""),
                        br(res.get("indice")), br(res.get("indice_minimo")), res.get("nivel", ""),
                        br(fx.get("provavel")), ("%s a %s" % (br(fx.get("min")), br(fx.get("max")))) if fx else "",
                        nivel(fx["provavel"], res.get("essenciais_ok")) if fx.get("provavel") is not None else "",
                        ", ".join(res.get("essenciais_falhando", [])), br(of.get("indice")), of.get("nivel", ""),
                        of.get("concordancia", ""), pl.get("proxima") or "", br(pl.get("faltam")), pend, it.get("relatorio", "")])
    return nome + ".csv"



def alvos_reconferir(res):
    """Critérios pendentes de uma avaliação salva e onde procurar de novo (evidência antiga, link oficial)."""
    crit = {c["id"]: c for c in carregar_criterios(res["coleta"]["poder"])[0]}
    alvos = {}
    for r in res.get("resultados", []):
        if r["status"] not in ("nao_encontrado", "nao_atende", "parcial") or r["id"] not in crit:
            continue
        urls = [u for u in (r.get("evidencia"), (r.get("oficial") or {}).get("link")) if u]
        alvos[r["id"]] = {"urls": urls, "palavras": crit[r["id"]].get("palavras", [])}
    return alvos
