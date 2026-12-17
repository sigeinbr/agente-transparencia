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


def aceite_tribunal(uf, poder, criterio=None):
    """Fração do que os órgãos declararam como disponível que o Tribunal de Contas da UF aceitou (ciclo 2026)."""
    tab = _carregar("etapas_%d.json.gz" % CICLO).get("aceite_tribunal", {})
    pod = "camara" if poder == "camara" else "executivo"
    for chave in (["%s|%s|%s" % (uf.upper(), pod, criterio)] if criterio else []) + ["%s|%s|*" % (uf.upper(), pod)]:
        v = tab.get(chave)
        if v and v[1] >= 30:
            return v[0] / v[1]
    return None
