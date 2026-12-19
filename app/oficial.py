"""Resultado oficial do PNTP (dados abertos da ATRICON) para comparar com a avaliação do robô.

Arquivos em app/dados/ (gerados a partir de https://pntp.atricon.org.br/dados-abertos/):
  avaliacoes_2026.json.gz  -> índice, nível e site oficial de cada órgão
  respostas_2026.json.gz   -> resposta final de cada item de cada critério (D A S G F; maiúscula = atende)
  etapas_2026.json.gz      -> disponibilidade em cada etapa: o que o órgão declarou, o que o Tribunal validou e o final
                              ("T"=sim, "F"=não, "N"=sem resposta; ex.: "TFF" = órgão disse sim, Tribunal recusou)
                              e a taxa de aceite de cada Tribunal por UF/poder/critério
"""
import gzip
import json
import os
import re

from avaliacao import norm

PASTA_DADOS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dados")
CICLO = 2026
PODER_PNTP = {"executivo": "Executivo", "camara": "Legislativo"}
_cache = {}


def _carregar(nome):
    if nome not in _cache:
        caminho = os.path.join(PASTA_DADOS, nome)
        if not os.path.exists(caminho):
            _cache[nome] = {}
        else:
            with gzip.open(caminho, "rt", encoding="utf-8") as f:
                _cache[nome] = json.load(f)
    return _cache[nome]


def buscar(cidade, uf, poder):
    """Devolve o resultado oficial do órgão ou None (RPPS e órgãos sem avaliação não têm)."""
    alvo_poder = PODER_PNTP.get(poder)
    if not alvo_poder:
        return None
    avaliacoes = _carregar("avaliacoes_%d.json.gz" % CICLO)
    cid = norm(cidade)
    prefixo = "prefeitura municipal de " if poder == "executivo" else "camara municipal de "
    achado = None
    for ent_id, a in avaliacoes.items():
        if a.get("uf") != uf.upper() or a.get("poder") != alvo_poder or a.get("esfera") != "Municipal":
            continue
        nome = norm(a.get("nome", ""))
        if nome == prefixo + cid:
            achado = (ent_id, a)
            break
        if achado is None and nome.endswith(" " + cid) and nome.startswith(prefixo.split()[0]):
            achado = (ent_id, a)
    if not achado:
        return None
    ent_id, a = achado
    respostas = _carregar("respostas_%d.json.gz" % CICLO).get(ent_id, {})
    try:
        datas = _carregar("datas_%d.json.gz" % CICLO).get(ent_id)  # [primeira, última] resposta registrada
    except Exception:
        datas = None
    try:
        etapas_arq = _carregar("etapas_%d.json.gz" % CICLO)
        etapas = etapas_arq.get("entidades", {}).get(ent_id, {})
    except Exception:
        etapas = {}
    return {
        "datas": datas,
        "etapas": etapas,
        "indices_etapas": a.get("etapas") or {},
        "historico": historico(ent_id, a.get("nome"), uf, alvo_poder),
        "ciclo": CICLO, "entidade_id": ent_id, "nome": a.get("nome"), "indice": a.get("indice"),
        "nivel": a.get("nivel"), "essenciais": a.get("essenciais"), "site": a.get("site"),
        "criterios": {k: v for k, v in respostas.items() if not k.startswith("_")},
        "links": respostas.get("_l", {}),
    }


def resumo_criterio(itens):
    """'DAsgF' -> (atende_disponibilidade, nota do critério pela regra do PNTP)."""
    pesos = {"D": 0.30, "A": 0.30, "S": 0.20, "G": 0.10, "F": 0.10}
    if not itens:
        return None, None
    if "d" in itens:
        return False, 0.0
    total = sum(pesos.get(c.upper(), 0) for c in itens)
    ganho = sum(pesos.get(c, 0) for c in itens if c.isupper())
    return True, (ganho / total if total else 0.0)


def _taxa(tab, chave, minimo=30):
    v = tab.get(chave)
    return (v[0] / v[1]) if v and v[1] >= minimo else None


def aceite_tribunal(uf, poder, criterio=None, tipo=None):
    """Fração do que os órgãos declararam como disponível que o Tribunal de Contas da UF aceitou (ciclo atual).
    Com `tipo` (tipo de página da evidência, ver tipo_evidencia), ajusta pela diferença de rigor daquele tipo de página."""
    tab = _carregar("etapas_%d.json.gz" % CICLO).get("aceite_tribunal", {})
    pod = "camara" if poder == "camara" else "executivo"
    u = (uf or "").upper()
    geral = _taxa(tab, "%s|%s|*" % (u, pod))
    base = (_taxa(tab, "%s|%s|%s" % (u, pod, criterio)) if criterio else None) or geral
    if base is None or not tipo:
        return base
    exato = _taxa(tab, "%s|%s|%s|%s" % (u, pod, criterio, tipo)) if criterio else None
    if exato is not None:
        return exato
    por_tipo = _taxa(tab, "%s|%s|*|%s" % (u, pod, tipo))
    if por_tipo is None or not geral:
        return base
    return max(0.0, min(1.0, base * por_tipo / geral))


def taxas_itens_uf(uf, poder):
    """Taxa de aprovação dos itens A, S, G, F (quando a informação está disponível) no estado: {"*": {item: taxa}, criterio: {...}}"""
    tab = _carregar("etapas_%d.json.gz" % CICLO).get("taxas_itens_uf", {})
    pod = "camara" if poder == "camara" else "executivo"
    pref = "%s|%s|" % ((uf or "").upper(), pod)
    saida = {}
    for k, v in tab.items():
        if k.startswith(pref) and v[1] >= 30:
            _, _, cid, item = k.split("|")
            saida.setdefault(cid, {})[item] = round(v[0] / v[1], 3)
    return saida


def tipo_evidencia(link):
    """Classifica o link de uma evidência (mesma regra do conversor da base): o rigor do Tribunal muda conforme o tipo."""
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


def historico(ent_id, nome, uf, poder_pntp, anos=3):
    """Resultado do mesmo órgão nos ciclos anteriores (se a base daquele ciclo foi convertida para app/dados)."""
    saida = []
    for ano in range(CICLO - 1, CICLO - 1 - anos, -1):
        av = _carregar("avaliacoes_%d.json.gz" % ano)
        if not av:
            continue
        a = av.get(str(ent_id))
        if not a or a.get("uf") != (uf or "").upper():  # o id pode mudar entre ciclos: confere pelo nome
            alvo = norm(nome or "")
            a_id = next((k for k, v in av.items() if v.get("uf") == (uf or "").upper() and v.get("poder") == poder_pntp
                         and norm(v.get("nome", "")) == alvo), None)
            a = av.get(a_id) if a_id else None
            chave = a_id
        else:
            chave = str(ent_id)
        if not a:
            continue
        et = _carregar("etapas_%d.json.gz" % ano).get("entidades", {}).get(chave, {})
        saida.append({"ano": ano, "indice": a.get("indice"), "nivel": a.get("nivel"), "etapas": et,
                      "nao_declarados": sorted((c for c, cod in et.items() if cod[:1] in ("F", "N")),
                                               key=lambda c: [int(x) for x in c.split(".")]),
                      "recusados": sorted((c for c, cod in et.items() if cod[:1] == "T" and cod[-1:] == "F"),
                                          key=lambda c: [int(x) for x in c.split(".")])})
    return saida
