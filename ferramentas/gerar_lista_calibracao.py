"""Gera a lista de órgãos para calibrar o Avaliador: clientes do Portal Betha com nota oficial do PNTP validada
pelo Tribunal, espalhados por estado, poder (Prefeitura/Câmara) e faixa de nota.

Uso:  python ferramentas/gerar_lista_calibracao.py [quantidade=150] [completas=60]
Saída: ferramentas/lista_calibracao.csv  (cidade;uf;poder;indice_oficial;modo)
  modo "completa" = avaliação inteira (15 a 25 min); "rapida" = só as páginas indicadas no PNTP (2 a 3 min)
"""
import csv
import gzip
import json
import os
import re
import sys
from collections import defaultdict

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DADOS = os.path.join(RAIZ, "app", "dados")
JA_CALIBRADOS = {"4769", "1233", "1540", "1563", "1748", "1793", "8075", "2545", "2681", "2867", "8481", "8860", "8882",
                 "9380", "10769", "4127", "9696", "4195", "4299", "10183", "10374", "11"}


def carregar(nome):
    with gzip.open(os.path.join(DADOS, nome), "rt", encoding="utf-8") as f:
        return json.load(f)


def gerar(qtd=150, completas=60, ano=2026):
    av, resp, et = carregar("avaliacoes_%d.json.gz" % ano), carregar("respostas_%d.json.gz" % ano), carregar("etapas_%d.json.gz" % ano)
    grupos = defaultdict(list)
    for ent, a in av.items():
        if ent in JA_CALIBRADOS or a.get("esfera") != "Municipal" or a.get("poder") not in ("Executivo", "Legislativo"):
            continue
        if a.get("indice") is None:
            continue
        links = [l for l in (resp.get(ent, {}).get("_l") or {}).values() if l]
        if len(links) < 15 or sum("betha.cloud" in l for l in links) / len(links) < 0.3:
            continue  # não é cliente do Portal Betha
        cods = (et.get("entidades", {}).get(ent) or {}).values()
        if not any(c[1:2] in ("T", "F") for c in cods):
            continue  # sem validação do Tribunal
        m = re.match(r"(prefeitura|c[aâ]mara) municipal de (.+)", a.get("nome") or "", re.I)
        if not m:
            continue
        poder = "executivo" if a["poder"] == "Executivo" else "camara"
        grupos[(a["uf"], poder)].append((a["indice"], m.group(2).strip(), a["uf"], poder))
    # em cada estado e poder, órgãos espalhados pela faixa de nota; depois alterna entre os grupos
    filas = []
    for chave in sorted(grupos, key=lambda k: -len(grupos[k])):
        g = sorted(grupos[chave])
        n = min(len(g), 12)
        filas.append([g[round(i * (len(g) - 1) / max(1, n - 1))] for i in range(n)] if n > 1 else g)
    escolhidos, i = [], 0
    while len(escolhidos) < qtd and any(filas):
        f = filas[i % len(filas)]
        if f:
            escolhidos.append(f.pop(0))
        i += 1
    saida = os.path.join(RAIZ, "ferramentas", "lista_calibracao.csv")
    with open(saida, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["cidade", "uf", "poder", "indice_oficial", "modo"])
        for k, (ind, cidade, uf, poder) in enumerate(escolhidos):
            w.writerow([cidade, uf, poder, ("%.2f" % ind).replace(".", ","), "completa" if k < completas else "rapida"])
    print("%d órgãos em %s (%d estados)" % (len(escolhidos), saida, len({e[2] for e in escolhidos})))
    return saida


if __name__ == "__main__":
    gerar(*(int(x) for x in sys.argv[1:3]))
