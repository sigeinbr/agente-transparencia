"""Rotina de aprendizado do Avaliador: um comando que transforma o uso do dia a dia em melhoria medida.

  python ferramentas/aprender.py          (ou dois cliques em 6-aprender.bat)

O que faz, em ordem:
  1. Conta o que chegou desde a última rodada: avaliações novas, correções da equipe, regras aprovadas.
  2. Recalibra a nota prevista com as regras de hoje (calibracao.py recalibrar).
  3. Mede o sistema em todos os órgãos já avaliados por completo que têm nota oficial: concordância com o PNTP
     critério a critério e erro da nota prevista. A nota prevista é medida de forma honesta: o próprio órgão não
     entra na faixa e o histórico usado é o do ciclo anterior ao comparado.
  4. Compara com a medição anterior e avisa se algo piorou.
  5. Prepara para o Claude revisar (numa sessão do Claude Code, pelo plano): as divergências por critério
     (relatorios/calibracao/revisao/) e as correções da equipe desde a última rodada.
  6. Grava um resumo da medição em aprendizado/medicoes/ (só números gerais, vai para o Git) e um relatório
     em relatorios/calibracao/aprendizado_<data>.md (detalhes, fica neste computador).

Depois, numa sessão do Claude Code: "revisar o aprendizado" (o roteiro está no CLAUDE.md).
"""
import datetime
import glob
import json
import os
import statistics
import sys
import uuid

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RAIZ, "app"))
sys.path.insert(0, os.path.join(RAIZ, "ferramentas"))

import aprendizado  # noqa: E402
import calibracao  # noqa: E402  (também faz a nota prevista usar o ciclo anterior ao comparado)
import revisao_regras  # noqa: E402

PASTA_MED = os.path.join(RAIZ, "aprendizado", "medicoes")
PIOROU = {"erro_prevista": 0.5, "concordancia": 0.005}  # o que conta como piora entre duas rodadas


def medicoes():
    """Resumos já gravados, do mais antigo ao mais recente."""
    saida = []
    for a in sorted(glob.glob(os.path.join(PASTA_MED, "*.json")), key=os.path.basename):
        try:
            with open(a, encoding="utf-8") as f:
                saida.append(json.load(f))
        except (OSError, ValueError):
            continue
    return saida


def novidades(desde):
    """Eventos de aprendizado gravados depois de 'desde' (AAAA-MM-DD HH:MM:SS), por tipo."""
    tipos, correcoes = {}, []
    for caminho in aprendizado._arquivos_eventos():
        ev = aprendizado._ler_json(caminho, dict)
        if desde and ev.get("quando", "") <= desde:
            continue
        tipos[ev.get("tipo")] = tipos.get(ev.get("tipo"), 0) + 1
        if ev.get("tipo") == "correcao":
            correcoes.append(ev)
    return tipos, correcoes


def resumo(med):
    """Números gerais de uma medição (revisao_regras.medir), sem nomes de órgãos."""
    notas = med.get("notas") or []
    err = [abs((n["provavel"] or 0) - n["oficial"]) for n in notas]
    return {
        "quando": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "orgaos": len(notas),
        "concordancia": med.get("concordancia"),
        "classes": med.get("classes"),
        "erro_prevista": round(statistics.mean(err), 2) if err else None,
        "mediana_prevista": round(statistics.median(err), 2) if err else None,
        "vies_prevista": round(statistics.mean((n["provavel"] or 0) - n["oficial"] for n in notas), 2) if notas else None,
        "erro_tecnica": med.get("erro_tecnica"),
        "dentro_da_faixa": sum((n["min"] or 0) <= n["oficial"] <= (n["max"] or 100) for n in notas),
    }


def comparar(antes, agora):
    """Linhas de texto com a mudança entre duas medições e se algo piorou."""
    if not antes:
        return ["Primeira medição: não há com o que comparar."], False
    linhas, piorou = [], False
    if agora["erro_prevista"] is not None and antes.get("erro_prevista") is not None:
        d = agora["erro_prevista"] - antes["erro_prevista"]
        linhas.append("Erro médio da nota prevista: %.2f -> %.2f pontos (%+.2f)" % (antes["erro_prevista"], agora["erro_prevista"], d))
        piorou |= d > PIOROU["erro_prevista"]
    if agora["concordancia"] is not None and antes.get("concordancia") is not None:
        d = agora["concordancia"] - antes["concordancia"]
        linhas.append("Concordância com o PNTP: %.1f%% -> %.1f%% (%+.1f)" % (100 * antes["concordancia"], 100 * agora["concordancia"], 100 * d))
        piorou |= d < -PIOROU["concordancia"]
    linhas.append("Órgãos medidos: %d -> %d" % (antes.get("orgaos", 0), agora["orgaos"]))
    if agora["orgaos"] != antes.get("orgaos"):
        linhas.append("(com órgãos diferentes, parte da mudança vem da amostra, não do sistema)")
    return linhas, piorou


def gravar_resumo(r):
    os.makedirs(PASTA_MED, exist_ok=True)
    nome = "%s_%s.json" % (datetime.datetime.now().strftime("%Y%m%d-%H%M%S"), uuid.uuid4().hex[:8])
    with open(os.path.join(PASTA_MED, nome), "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=1)
    return nome


def rodar():
    anteriores = medicoes()
    ultima = anteriores[-1] if anteriores else None
    print("1/5 O que chegou desde a última rodada (%s)" % (ultima["quando"] if ultima else "nenhuma"))
    tipos, correcoes = novidades(ultima["quando"] if ultima else None)
    print("    avaliações: %d | correções da equipe: %d | decisões sobre regras: %d"
          % (tipos.get("avaliacao", 0), tipos.get("correcao", 0), tipos.get("regra", 0)))

    print("2/5 Recalibrando a nota prevista")
    calibracao.recalibrar()

    print("3/5 Medindo o sistema contra o PNTP (leva alguns minutos)")
    med = revisao_regras.medir("aprendizado_" + datetime.date.today().isoformat())
    agora = resumo(med)
    agora["novidades"] = tipos

    print("4/5 Comparando com a rodada anterior")
    linhas, piorou = comparar(ultima, agora)
    for ln in linhas:
        print("    " + ln)
    if piorou:
        print("    ATENÇÃO: piorou desde a última rodada. Veja o que mudou antes de aprovar regras novas.")

    print("5/5 Preparando a revisão para o Claude")
    revisao_regras.exportar()
    nome = gravar_resumo(agora)

    os.makedirs(calibracao.PASTA_CAL, exist_ok=True)
    rel = os.path.join(calibracao.PASTA_CAL, "aprendizado_%s.md" % datetime.date.today().isoformat())
    with open(rel, "w", encoding="utf-8") as f:
        f.write("# Rodada de aprendizado de %s\n\n" % agora["quando"])
        f.write("- Órgãos medidos: %d\n- Concordância com o PNTP: %.1f%%\n- Erro médio da nota prevista: %s pontos (mediana %s, viés %+.2f)\n"
                "- Oficial dentro da faixa: %d de %d\n\n" % (
                    agora["orgaos"], 100 * (agora["concordancia"] or 0), agora["erro_prevista"], agora["mediana_prevista"],
                    agora["vies_prevista"] or 0, agora["dentro_da_faixa"], agora["orgaos"]))
        f.write("## Comparação com a rodada anterior\n\n" + "".join("- %s\n" % ln for ln in linhas))
        if piorou:
            f.write("\n**Piorou desde a última rodada.**\n")
        f.write("\n## Correções da equipe desde a última rodada (%d)\n\n" % len(correcoes))
        for ev in correcoes:
            f.write("- %s | critério %s | %s | página do robô: %s | link indicado: %s | frase: %s\n" % (
                ev.get("orgao"), ev.get("criterio"), ev.get("veredito"), ev.get("url_robo") or "-", ev.get("link") or "-",
                ev.get("frase") or "-"))
        f.write("\n## Para o Claude\n\nDivergências por critério em relatorios/calibracao/revisao/criterio_*.md. "
                "Seguir o roteiro \"Revisar o aprendizado\" do CLAUDE.md.\n")
    print("\nPronto. Resumo gravado em aprendizado/medicoes/%s (vai para o Git) e detalhes em %s." % (nome, rel))
    print("Agora, numa sessão do Claude Code, peça: revisar o aprendizado.")
    return agora, piorou


if __name__ == "__main__":
    rodar()
