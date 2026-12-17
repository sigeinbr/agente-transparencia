"""Compara, critério a critério, o link que o PNTP registrou como evidência com a página que o robô escolheu.

Categorias:
  igual        o robô escolheu o mesmo endereço do PNTP (ou a mesma página com outro filtro/parâmetro)
  mesma_secao  endereços diferentes, mas na mesma seção (um está dentro do outro, ou mesma tela do Portal Betha)
  visitou      o robô abriu a página do PNTP, mas escolheu outra (ou nenhuma) como evidência
  nao_visitou  o robô não chegou à página indicada pelo PNTP
Marcas extras:
  generico     o link do PNTP é só a página inicial (do site ou do portal), não aponta a informação
  fora_do_ar   o robô abriu o link do PNTP e ele não respondeu
"""
import re
from urllib.parse import urlparse

ROTULO = {
    "igual": "Mesma página",
    "mesma_secao": "Mesma seção",
    "visitou": "Robô abriu, mas escolheu outra",
    "nao_visitou": "Robô não chegou à página do PNTP",
}


def canon(url):
    u = (url or "").strip()
    u = re.sub(r"^http://", "https://", u)
    u = re.sub(r"^https://www\.", "https://", u)
    if "#" in u and not re.search(r"#[/!]", u):
        u = u.split("#", 1)[0]
    u = u.rstrip("/")
    return u.lower()


def _partes(url):
    """(host, caminho, rota do Portal Betha) já normalizados."""
    u = canon(url)
    p = urlparse(u)
    host = p.netloc.replace("www.", "")
    rota = []
    if "#/" in u:
        rota = [x for x in u.split("#/", 1)[1].split("?")[0].split("/") if x]
    caminho = [x for x in p.path.split("/") if x and x not in ("index.php", "index.asp", "index.html", "portal", "site")]
    return host, caminho, rota


def _sem_parametros(url):
    u = canon(url)
    if "#/" in u:
        base, rota = u.split("#/", 1)
        return base.split("?")[0] + "#/" + rota.split("?")[0]
    return u.split("?")[0]


def generico(url):
    host, caminho, rota = _partes(url)
    if "betha.cloud" in host:
        return len(rota) <= 1  # só o identificador da entidade
    return not caminho and not urlparse(canon(url)).query


def relacao(url_pntp, url_robo):
    if not url_robo:
        return None
    if canon(url_pntp) == canon(url_robo) or _sem_parametros(url_pntp) == _sem_parametros(url_robo):
        return "igual"
    h1, c1, r1 = _partes(url_pntp)
    h2, c2, r2 = _partes(url_robo)
    if h1 != h2:
        return None
    if r1 or r2:  # Portal Betha: mesma entidade e mesma tela principal
        return "mesma_secao" if (r1[:2] == r2[:2] and len(r1) >= 2) else None
    if c1 and c2 and (c1 == c2[:len(c1)] or c2 == c1[:len(c2)]):
        return "mesma_secao"
    return None


MOTIVO = {
    "empate": "As duas páginas servem: mesmos itens confirmados; o robô ficou com a mais específica ou mais perto da inicial",
    "mais_itens": "Na página do robô dá para confirmar mais itens (atualidade, série histórica, filtro)",
    "pntp_sem_info": "A página do PNTP hoje não tem a informação",
    "nao_reconhecida": "O robô não reconhece a página do PNTP como sendo deste critério",
}


def _motivo(r_pntp, r_robo):
    """Por que o robô escolheu outra página, comparando a avaliação da página do PNTP sozinha com a escolha do robô."""
    if not r_pntp or r_pntp.get("status") == "nao_encontrado":
        return "nao_reconhecida", ""
    d = r_pntp.get("itens", {}).get("D", (True, ""))
    if d[0] is False:
        return "pntp_sem_info", d[1]
    if (r_robo.get("nota_minima") or 0) > (r_pntp.get("nota_minima") or 0) + 1e-9:
        return "mais_itens", ""
    return "empate", ""


def comparar(resultados, coleta, oficial, avaliar_pagina=None):
    """Lista por critério + resumo. resultados = res['resultados'] da avaliação."""
    if not oficial or not oficial.get("links"):
        return None
    nos = {}
    for n in coleta.get("nos", []):
        nos.setdefault(canon(n.get("url")), n)
        if n.get("url_final"):
            nos.setdefault(canon(n["url_final"]), n)
    vistos_sem_param = {_sem_parametros(u): n for u, n in nos.items()}
    por_id = {r["id"]: r for r in resultados}
    # hosts do portal avaliado (site e portal da transparência), para saber se o PNTP aceitou link de outro site
    hosts_orgao = {_partes(n["url"])[0] for n in coleta.get("nos", []) if n.get("raiz_ok", True) and n.get("prof", 9) <= 2}
    site = coleta.get("site")
    if isinstance(site, dict) and site.get("url"):
        hosts_orgao.add(_partes(site["url"])[0])
    linhas = []
    for cid, link in oficial["links"].items():
        if cid not in por_id or not str(link).lower().startswith("http"):
            continue
        r = por_id[cid]
        itens = oficial.get("criterios", {}).get(cid, "")
        pntp_d = "D" in itens
        achou = r.get("status") in ("atende", "parcial")
        ev = r.get("evidencia") if achou else None
        cat = relacao(link, ev)
        no = nos.get(canon(link)) or vistos_sem_param.get(_sem_parametros(link))
        if not cat:
            cat = "visitou" if no else "nao_visitou"
        motivo = detalhe = None
        if cat == "visitou" and pntp_d and avaliar_pagina:
            try:
                motivo, detalhe = _motivo(avaliar_pagina(cid, no), r)
            except Exception:
                motivo = None
        linhas.append({
            "id": cid, "texto": r.get("texto", ""), "classe": r.get("classe"),
            "link_pntp": link, "pntp_atende": pntp_d, "evidencia_robo": ev, "robo_atende": achou,
            "categoria": cat, "generico": generico(link),
            "fora_do_ar": bool(no and no.get("fora_do_ar")),
            "pntp_outro_site": _partes(link)[0] not in hosts_orgao and "betha" not in _partes(link)[0],
            "robo_generico": bool(ev) and (generico(ev) or bool(re.search(r"#(app|menu)", ev))),
            "titulo_pntp": (no or {}).get("titulo") or (no or {}).get("texto_link"),
            "motivo": motivo, "motivo_detalhe": detalhe,
        })
    linhas.sort(key=lambda x: [int(p) if p.isdigit() else p for p in re.split(r"[.]", x["id"])])
    validas = [l for l in linhas if l["pntp_atende"] and not l["generico"]]
    contagem = {k: sum(1 for l in validas if l["categoria"] == k) for k in ROTULO}
    return {
        "linhas": linhas,
        "comparaveis": len(validas),
        "genericos": sum(1 for l in linhas if l["pntp_atende"] and l["generico"]),
        "contagem": contagem,
        "bate": contagem["igual"] + contagem["mesma_secao"],
        "robo_nao_achou_pntp_achou": sum(1 for l in validas if not l["robo_atende"]),
        "motivos": {k: sum(1 for l in validas if l.get("motivo") == k) for k in MOTIVO},
    }
