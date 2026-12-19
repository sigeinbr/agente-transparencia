"""Piloto: a IA (Claude) julga se o Tribunal aceitaria o que o robô achou.

Pergunta do piloto: nos critérios em que o robô ACHOU a página e o órgão DECLAROU ao PNTP, a IA, lendo o conteúdo
da página, acerta quais o Tribunal aceitou e quais recusou? E quanto isso aproxima a nota da oficial?

Etapas (os arquivos ficam em relatorios/piloto_ia/, fora do Git):
  python ferramentas/piloto_ia.py montar            casos dos órgãos calibrados (relatorios/calibracao/*_completa.json)
  python ferramentas/piloto_ia.py baixar            abre cada página com o navegador e guarda o texto (grátis)
  python ferramentas/piloto_ia.py tokens            conta os tokens e estima o custo, sem julgar (precisa de login)
  python ferramentas/piloto_ia.py julgar [limite]   envia os casos em lote para a IA (CUSTA DINHEIRO)
  python ferramentas/piloto_ia.py buscar            baixa as respostas do lote, quando ele terminar
  python ferramentas/piloto_ia.py analisar          compara IA × PNTP e gera o relatório HTML

Sem API paga (pelo plano do Claude, numa sessão do Claude Code):
  python ferramentas/piloto_ia.py exportar [n]      sorteia n casos (metade aceitos, metade recusados; padrão 200)
  python ferramentas/piloto_ia.py exportar 11,16    ou: todos os casos ainda não julgados dessas dimensões
                                                    e grava as partes em relatorios/piloto_ia/plano/
  (o Claude Code lê cada parte_XX.md e grava a resposta em parte_XX.resp.json)
  python ferramentas/piloto_ia.py importar          junta as respostas das partes em respostas.json

A IA nunca vê a resposta do PNTP: só o critério, a data da avaliação oficial e o texto da página.
Login da API: `ant auth login` (ou a variável ANTHROPIC_API_KEY).
"""
import collections
import datetime
import glob
import html
import io
import json
import os
import sys

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RAIZ, "app"))
sys.path.insert(0, os.path.join(RAIZ, "ferramentas"))
PASTA = os.path.join(RAIZ, "relatorios", "piloto_ia")
CASOS = os.path.join(PASTA, "casos.json")
PAGINAS = os.path.join(PASTA, "paginas.json")
LOTE = os.path.join(PASTA, "lote.json")
RESPOSTAS = os.path.join(PASTA, "respostas.json")

MODELO = "claude-opus-5-5"
LIMITE_TEXTO = 24000  # caracteres da página enviados à IA (cerca de 6 a 8 mil tokens)
PRECO_ENTRADA, PRECO_SAIDA = 4.00 / 2, 20.00 / 2  # US$ por milhão de tokens, com o desconto de 50% do lote

ITENS = ("D = disponibilidade (a informação exigida está publicada); A = atualidade; S = série histórica; "
         "G = gravação/download em formato aberto; F = filtro de pesquisa.")

SISTEMA = """Você é auditor do Programa Nacional de Transparência Pública (PNTP), da ATRICON, e faz a validação \
que o Tribunal de Contas faz sobre as respostas dos órgãos públicos.

O órgão declarou que atende um critério da Matriz PNTP e indicou uma página. Você recebe o critério e o texto \
dessa página, lido pelo robô. Julgue somente o item D (disponibilidade): a informação exigida pelo critério está \
de fato publicada nessa página (ou num documento ou consulta acessível diretamente dela), com conteúdo suficiente \
para o Tribunal aceitar?

Como o Tribunal costuma decidir:
- Recusa página só com título, menu, texto genérico, aviso de "em construção", consulta vazia ou sem registros.
- Recusa conteúdo de outro assunto, de outro órgão ou de outra esfera (estado, União).
- Recusa quando faltam os dados centrais exigidos pelo critério (por exemplo: lista de licitações sem os \
documentos das fases; emendas sem autor, valor ou objeto; relatório de gestão ausente ou de anos muito antigos).
- Aceita quando o conteúdo exigido aparece, mesmo com layout ruim, desde que dê para consultar.

Seja objetivo. Se o texto da página não mostrar o conteúdo, não presuma que ele existe. Responda em português."""

FORMATO = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {
            "atende": {"type": "boolean"},
            "confianca": {"type": "string", "enum": ["alta", "media", "baixa"]},
            "motivo": {"type": "string"},
            "trecho": {"type": "string"},
        },
        "required": ["atende", "confianca", "motivo", "trecho"],
        "additionalProperties": False,
    },
}


def _ler(caminho):
    with open(caminho, encoding="utf-8") as f:
        return json.load(f)


def _gravar(caminho, dados):
    os.makedirs(PASTA, exist_ok=True)
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=1)
    os.replace(tmp, caminho)


def montar():
    """Casos: critério que o robô achou (atende/parcial) e o órgão declarou (etapa começa com T)."""
    import avaliacao
    import oficial
    from calibracao import _data_oficial
    perguntas = _ler(os.path.join(RAIZ, "app", "dados", "perguntas_2026.json"))
    casos, orgaos = [], []
    for arq in sorted(glob.glob(os.path.join(RAIZ, "relatorios", "calibracao", "*_completa.json"))):
        col = _ler(arq)["coleta"]
        of = oficial.buscar(col["cidade"], col["uf"], col["poder"])
        if not of or of.get("indice") is None:
            continue
        data_of = _data_oficial(of) or datetime.date.today()
        r = avaliacao.avaliar(dict(col), data_of)
        orgao = "%s/%s %s" % (col["cidade"], col["uf"], col["poder"])
        orgaos.append({"orgao": orgao, "arquivo": os.path.basename(arq), "data_oficial": str(data_of),
                       "oficial": of["indice"], "tecnica": r["indice"],
                       "provavel": (r.get("faixa") or {}).get("provavel", r.get("indice_provavel"))})
        for x in r["resultados"]:
            letras = of["criterios"].get(x["id"])
            etapa = (of.get("etapas") or {}).get(x["id"], "")
            if letras is None or x["status"] not in ("atende", "parcial") or not etapa or etapa[0] != "T":
                continue
            if not x.get("evidencia"):
                continue
            casos.append({"id": "%d-%s" % (len(casos), x["id"]), "orgao": orgao, "poder": col["poder"],
                          "criterio": x["id"], "texto": x["texto"], "pergunta": perguntas.get(x["id"], x["texto"]),
                          "classe": x["classe"], "url": x["evidencia"], "data_oficial": str(data_of),
                          "tribunal_aceitou": "D" in letras})
    _gravar(CASOS, {"orgaos": orgaos, "casos": casos})
    c = collections.Counter(k["tribunal_aceitou"] for k in casos)
    print("%d órgãos, %d casos (Tribunal aceitou %d, recusou %d), %d páginas diferentes."
          % (len(orgaos), len(casos), c[True], c[False], len({k["url"] for k in casos})))


def _texto_pdf(dados):
    from pypdf import PdfReader
    leitor = PdfReader(io.BytesIO(dados))
    partes = []
    for pg in leitor.pages[:15]:
        partes.append(pg.extract_text() or "")
        if sum(map(len, partes)) > LIMITE_TEXTO:
            break
    return "\n".join(partes)


def _vazia(info):
    return len((info.get("texto") or "").strip()) < 200


def baixar(refazer_vazias=False):
    """Abre cada página com o navegador e guarda o texto visível. Retoma de onde parou.
    Usa o mesmo navegador e a mesma identificação do robô: portais como a Betha recusam (403) o navegador automático."""
    from playwright.sync_api import sync_playwright
    from robo import CONFIG
    urls = sorted({k["url"] for k in _ler(CASOS)["casos"]})
    paginas = _ler(PAGINAS) if os.path.exists(PAGINAS) else {}
    faltam = [u for u in urls if u not in paginas or (refazer_vazias and _vazia(paginas[u]))]
    print("%d páginas, faltam %d." % (len(urls), len(faltam)))
    with sync_playwright() as p:
        nav = None
        for canal in CONFIG["navegadores"]:
            try:
                nav = p.chromium.launch(channel=canal) if canal else p.chromium.launch()
                break
            except Exception:
                continue
        versao = (nav.version or "150").split(".")[0]
        agente = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/%s.0.0.0 Safari/537.36 Edg/%s.0.0.0" % (versao, versao))
        ctx = nav.new_context(ignore_https_errors=True, locale="pt-BR", viewport={"width": 1366, "height": 900},
                              user_agent=agente, extra_http_headers={"Accept-Language": "pt-BR,pt;q=0.9"})
        page = ctx.new_page()
        for i, url in enumerate(faltam, 1):
            info = {"erro": None, "texto": ""}
            try:
                if url.lower().split("?")[0].endswith(".pdf"):
                    resp = ctx.request.get(url, timeout=60000)
                    info["texto"] = _texto_pdf(resp.body())
                else:
                    resp = page.goto(url, timeout=45000, wait_until="domcontentloaded")
                    try:
                        page.wait_for_load_state("networkidle", timeout=12000)
                    except Exception:
                        pass
                    page.wait_for_timeout(2500)  # portais que montam a tela com JavaScript (Betha, Fiorilli...)
                    tipo = (resp.headers.get("content-type", "") if resp else "")
                    if "pdf" in tipo:
                        info["texto"] = _texto_pdf(ctx.request.get(url, timeout=60000).body())
                    else:
                        info["titulo"] = page.title()
                        info["texto"] = page.evaluate("() => document.body ? document.body.innerText : ''")
            except Exception as erro:
                info["erro"] = str(erro)[:300]
                try:
                    page.close()
                except Exception:
                    pass
                page = ctx.new_page()
            info["texto"] = (info["texto"] or "")[:LIMITE_TEXTO * 2]
            paginas[url] = info
            if i % 20 == 0 or i == len(faltam):
                _gravar(PAGINAS, paginas)
                print("  %d/%d" % (i, len(faltam)), flush=True)
        nav.close()
    _gravar(PAGINAS, paginas)
    vazias = sum(1 for u in urls if _vazia(paginas[u]))
    print("Pronto. %d páginas com menos de 200 caracteres de texto (vazias ou com erro)." % vazias)


def _mensagem(caso, pagina):
    texto = (pagina.get("texto") or "").strip()
    if len(texto) > LIMITE_TEXTO:
        texto = texto[:LIMITE_TEXTO] + "\n[... texto cortado ...]"
    if not texto:
        texto = "[a página não mostrou texto%s]" % ((": " + pagina["erro"]) if pagina.get("erro") else "")
    return ("Critério %s (classe %s, %s): %s\nPergunta da Matriz: %s\nItens da Matriz: %s\n"
            "Data da validação oficial: %s (o texto abaixo foi lido depois dessa data)\n\n"
            "Página indicada: %s\nTítulo: %s\n\n<texto_da_pagina>\n%s\n</texto_da_pagina>\n\n"
            "O Tribunal aceitaria o item D deste critério com base nesta página? Em \"trecho\", copie até 300 "
            "caracteres do texto que sustentam sua decisão (vazio se não houver)."
            % (caso["criterio"], caso["classe"], caso["poder"], caso["texto"], caso["pergunta"], ITENS,
               caso["data_oficial"], caso["url"], pagina.get("titulo") or "", texto))


def _parametros(caso, pagina):
    return {"model": MODELO, "max_tokens": 4000, "output_config": {"effort": "medium", "format": FORMATO},
            "system": [{"type": "text", "text": SISTEMA, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": _mensagem(caso, pagina)}]}


def _cliente():
    try:
        import anthropic
    except ImportError:
        sys.exit("Falta a biblioteca da IA: .venv\\Scripts\\python.exe -m pip install anthropic")
    return anthropic.Anthropic()


def _selecionar(limite=None):
    casos = _ler(CASOS)["casos"]
    paginas = _ler(PAGINAS)
    casos = [c for c in casos if c["url"] in paginas]
    if limite:  # amostra pequena e equilibrada (metade aceitos, metade recusados) para teste
        aceitos = [c for c in casos if c["tribunal_aceitou"]][: (limite + 1) // 2]
        recusados = [c for c in casos if not c["tribunal_aceitou"]][: limite // 2]
        casos = aceitos + recusados
    return casos, paginas


def tokens(limite=None):
    """Conta os tokens de entrada com a API (não julga, quase não custa) e estima o custo do lote."""
    cliente = _cliente()
    casos, paginas = _selecionar(limite)
    amostra = casos[:: max(1, len(casos) // 25)]  # ~25 casos espalhados
    total = 0
    for c in amostra:
        p = _parametros(c, paginas[c["url"]])
        total += cliente.messages.count_tokens(model=p["model"], system=p["system"], messages=p["messages"]).input_tokens
    media = total / len(amostra)
    saida = 700  # estimativa de saída por caso (raciocínio + resposta curta)
    custo = len(casos) * (media * PRECO_ENTRADA + saida * PRECO_SAIDA) / 1e6
    print("%d casos; entrada média %.0f tokens; custo estimado do lote ~ US$ %.2f (saída estimada em %d tokens/caso)."
          % (len(casos), media, custo, saida))


def julgar(limite=None):
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request
    if os.path.exists(LOTE) and not _ler(LOTE).get("buscado"):
        sys.exit("Já existe um lote enviado (%s). Rode 'buscar' antes de enviar outro." % _ler(LOTE)["id"])
    cliente = _cliente()
    casos, paginas = _selecionar(limite)
    lote = cliente.messages.batches.create(requests=[
        Request(custom_id=c["id"], params=MessageCreateParamsNonStreaming(**_parametros(c, paginas[c["url"]])))
        for c in casos])
    _gravar(LOTE, {"id": lote.id, "casos": len(casos), "enviado": datetime.datetime.now().isoformat(timespec="seconds")})
    print("Lote %s enviado com %d casos. Rode 'buscar' daqui a algum tempo (normalmente menos de 1 hora)." % (lote.id, len(casos)))


def buscar():
    cliente = _cliente()
    info = _ler(LOTE)
    lote = cliente.messages.batches.retrieve(info["id"])
    if lote.processing_status != "ended":
        print("Lote ainda processando: %s" % lote.request_counts)
        return
    respostas = _ler(RESPOSTAS) if os.path.exists(RESPOSTAS) else {}
    uso = collections.Counter()
    for r in cliente.messages.batches.results(info["id"]):
        if r.result.type != "succeeded":
            respostas[r.custom_id] = {"erro": r.result.type}
            continue
        msg = r.result.message
        uso.update({"entrada": msg.usage.input_tokens + (msg.usage.cache_read_input_tokens or 0)
                    + (msg.usage.cache_creation_input_tokens or 0), "saida": msg.usage.output_tokens})
        if msg.stop_reason == "refusal":
            respostas[r.custom_id] = {"erro": "recusa"}
            continue
        texto = next((b.text for b in msg.content if b.type == "text"), "")
        try:
            respostas[r.custom_id] = json.loads(texto)
        except ValueError:
            respostas[r.custom_id] = {"erro": "json", "bruto": texto[:500]}
    _gravar(RESPOSTAS, respostas)
    info.update(buscado=True, uso=dict(uso),
                custo_usd=round((uso["entrada"] * PRECO_ENTRADA + uso["saida"] * PRECO_SAIDA) / 1e6, 2))
    _gravar(LOTE, info)
    print("Respostas: %d. Tokens: %s. Custo aproximado: US$ %.2f" % (len(respostas), dict(uso), info["custo_usd"]))


PLANO = os.path.join(PASTA, "plano")
CAMPOS = ("atende", "confianca", "motivo", "trecho")


def exportar(n=None, dimensoes=None):
    """Grava casos em partes para o Claude Code julgar pelo plano (sem API paga).

    Sem dimensões: sorteia uma amostra equilibrada de n casos. Com dimensões (ex.: "11,16,17"): todos os casos
    dessas dimensões que ainda não foram julgados. As amostras anteriores continuam valendo na importação."""
    import random
    n = n or 200
    casos, paginas = _selecionar()
    sorteio = random.Random(2026)
    anteriores = set(_ler(os.path.join(PLANO, "amostra.json"))["ids"]) if os.path.exists(os.path.join(PLANO, "amostra.json")) else set()
    if dimensoes:
        julgados = set(_ler(RESPOSTAS)) if os.path.exists(RESPOSTAS) else set()
        amostra = [c for c in casos if c["criterio"].split(".")[0] in dimensoes and c["id"] not in julgados]
    else:
        aceitos = [c for c in casos if c["tribunal_aceitou"]]
        recusados = [c for c in casos if not c["tribunal_aceitou"]]
        amostra = sorteio.sample(aceitos, min(len(aceitos), (n + 1) // 2)) + sorteio.sample(recusados, min(len(recusados), n // 2))
    sorteio.shuffle(amostra)  # a ordem não revela a resposta do Tribunal
    os.makedirs(PLANO, exist_ok=True)
    for f in glob.glob(os.path.join(PLANO, "parte_*")):
        os.remove(f)
    por_parte = 40
    formato = ('{"<id do caso>": {"atende": true ou false, "confianca": "alta" | "media" | "baixa", '
               '"motivo": "...", "trecho": "..."}, ...}')
    for i in range(0, len(amostra), por_parte):
        parte = amostra[i:i + por_parte]
        nome = "parte_%02d" % (i // por_parte + 1)
        corpo = ["# %s: %d casos\n\n## Instruções\n\n%s\n\nJulgue cada caso de forma independente, só pelo texto "
                 "dele. Grave a resposta em `%s.resp.json`, nesta mesma pasta, em UTF-8, no formato:\n\n%s\n\n"
                 % (nome, len(parte), SISTEMA, nome, formato)]
        for c in parte:
            corpo.append("---\n\n## CASO %s\n\n%s\n\n" % (c["id"], _mensagem(c, paginas[c["url"]])))
        with open(os.path.join(PLANO, nome + ".md"), "w", encoding="utf-8") as f:
            f.write("".join(corpo))
    _gravar(os.path.join(PLANO, "amostra.json"), {"ids": sorted(anteriores | {c["id"] for c in amostra})})
    print("Amostra: %d casos (%d aceitos e %d recusados pelo Tribunal), em %d partes, em %s"
          % (len(amostra), sum(c["tribunal_aceitou"] for c in amostra), sum(not c["tribunal_aceitou"] for c in amostra),
             (len(amostra) + por_parte - 1) // por_parte, PLANO))


def importar():
    """Junta as respostas das partes julgadas pelo Claude Code em respostas.json (as da API, se houver, ficam)."""
    ids = set(_ler(os.path.join(PLANO, "amostra.json"))["ids"])
    respostas = _ler(RESPOSTAS) if os.path.exists(RESPOSTAS) else {}
    novas, problemas = 0, []
    for arq in sorted(glob.glob(os.path.join(PLANO, "parte_*.resp.json"))):
        try:
            dados = _ler(arq)
        except ValueError as e:
            problemas.append("%s: JSON inválido (%s)" % (os.path.basename(arq), e))
            continue
        for cid, r in dados.items():
            if cid not in ids:
                problemas.append("%s: caso desconhecido %s" % (os.path.basename(arq), cid))
            elif not isinstance(r, dict) or not isinstance(r.get("atende"), bool):
                problemas.append("%s: resposta sem 'atende' em %s" % (os.path.basename(arq), cid))
            else:
                respostas[cid] = dict({k: r.get(k, "") for k in CAMPOS}, fonte="plano")
                novas += 1
    _gravar(RESPOSTAS, respostas)
    faltam = sorted(ids - set(respostas))
    print("Importadas %d respostas. Faltam %d casos da amostra." % (novas, len(faltam)))
    for p in problemas[:20]:
        print("  aviso:", p)


def analisar():
    """IA × Tribunal, caso a caso, e o efeito na nota de cada órgão."""
    import avaliacao
    from calibracao import _data_oficial  # noqa: F401  (mesma base de datas da montagem)
    dados = _ler(CASOS)
    respostas = _ler(RESPOSTAS)
    casos = [c for c in dados["casos"] if c["id"] in respostas and "erro" not in respostas[c["id"]]]
    mat = collections.Counter((c["tribunal_aceitou"], respostas[c["id"]]["atende"]) for c in casos)
    acerto = (mat[(True, True)] + mat[(False, False)]) / max(1, len(casos))
    base = sum(c["tribunal_aceitou"] for c in casos) / max(1, len(casos))  # robô: aceita tudo que achou
    porcrit = collections.defaultdict(collections.Counter)
    for c in casos:
        porcrit[c["criterio"]][(c["tribunal_aceitou"], respostas[c["id"]]["atende"])] += 1

    # nota com a IA: critérios que a IA recusou valem zero; o resto fica como a nota técnica.
    # Numa amostra, o caso não julgado entra pela taxa de recusa da IA nos casos da mesma resposta do Tribunal
    # (estimativa: a IA continua sem ver a resposta do Tribunal de nenhum caso que julgou).
    taxa = {t: sum(not respostas[c["id"]]["atende"] for c in casos if c["tribunal_aceitou"] == t)
            / max(1, sum(c["tribunal_aceitou"] == t for c in casos)) for t in (True, False)}
    notas = []
    julgados = collections.defaultdict(dict)
    for c in dados["casos"]:
        r_ = respostas.get(c["id"])
        julgados[c["orgao"]][c["criterio"]] = (
            (0.0 if r_["atende"] else 1.0) if r_ and "erro" not in r_ else taxa[c["tribunal_aceitou"]])
    estimado = len(casos) < len(dados["casos"])
    for o in dados["orgaos"]:
        if o["orgao"] not in julgados:
            continue
        col = _ler(os.path.join(RAIZ, "relatorios", "calibracao", o["arquivo"]))["coleta"]
        r = avaliacao.avaliar(dict(col), datetime.date.fromisoformat(o["data_oficial"]))
        perda = sum(x.get("peso_indice", 0) * x.get("nota", 0) * julgados[o["orgao"]].get(x["id"], 0.0)
                    for x in r["resultados"])
        notas.append(dict(o, tecnica_data=r["indice"], com_ia=r["indice"] - perda))

    def erro(chave):
        v = [abs(n[chave] - n["oficial"]) for n in notas if n.get(chave) is not None]
        return sum(v) / max(1, len(v))

    linhas = "".join(
        "<tr><td>%s</td><td>%d</td><td>%d</td><td>%d</td><td>%d</td></tr>" % (
            cid, m[(True, True)], m[(True, False)], m[(False, False)], m[(False, True)])
        for cid, m in sorted(porcrit.items(), key=lambda kv: -(kv[1][(False, True)] + kv[1][(True, False)])))
    linhas_n = "".join(
        "<tr><td>%s</td><td>%.1f</td><td>%s</td><td>%.1f</td><td>%.1f</td></tr>" % (
            html.escape(n["orgao"]), n["tecnica_data"], "%.1f" % n["provavel"] if n.get("provavel") is not None else "—",
            n["com_ia"], n["oficial"]) for n in notas)
    exemplos = "".join(
        "<tr><td>%s</td><td>%s</td><td>%s</td><td><a href=\"%s\">página</a></td><td>%s</td></tr>" % (
            html.escape(c["orgao"]), c["criterio"], "aceitou" if c["tribunal_aceitou"] else "recusou",
            html.escape(c["url"]) if c["url"].startswith("http") else "#",
            html.escape(respostas[c["id"]]["motivo"][:300]))
        for c in casos if c["tribunal_aceitou"] != respostas[c["id"]]["atende"])[:200000]
    saida = os.path.join(PASTA, "resultado_%s.html" % datetime.date.today())
    with open(saida, "w", encoding="utf-8") as f:
        f.write("""<!DOCTYPE html><html lang="pt-BR"><meta charset="utf-8"><title>Piloto IA × PNTP</title>
<style>body{font-family:system-ui,sans-serif;max-width:1100px;margin:2em auto;padding:0 1em}table{border-collapse:collapse;margin:1em 0}
td,th{border:1px solid #ccc;padding:4px 8px;text-align:left;font-size:14px}th{background:#f3f3f3}</style>
<h1>Piloto: IA julgando o que o robô achou</h1>
<p><b>%d casos</b> (critério achado pelo robô e declarado pelo órgão). Acerto da IA: <b>%.1f%%</b>.
Acerto do robô (aceita tudo o que achou): %.1f%%.</p>
<table><tr><th></th><th>IA aceitou</th><th>IA recusou</th></tr>
<tr><th>Tribunal aceitou</th><td>%d</td><td>%d</td></tr><tr><th>Tribunal recusou</th><td>%d</td><td>%d</td></tr></table>
<p>Erro médio da nota em relação à oficial: técnica %.1f · provável %.1f · <b>com a IA %.1f</b> pontos.%s</p>
<h2>Notas por órgão</h2><table><tr><th>Órgão</th><th>Técnica</th><th>Provável</th><th>Com a IA</th><th>Oficial</th></tr>%s</table>
<h2>Por critério</h2><table><tr><th>Critério</th><th>Ambos aceitaram</th><th>IA recusou o aceito</th><th>Ambos recusaram</th><th>IA aceitou o recusado</th></tr>%s</table>
<h2>Divergências IA × Tribunal</h2><table><tr><th>Órgão</th><th>Critério</th><th>Tribunal</th><th>Página</th><th>Motivo da IA</th></tr>%s</table>
""" % (len(casos), 100 * acerto, 100 * base, mat[(True, True)], mat[(True, False)], mat[(False, True)], mat[(False, False)],
            erro("tecnica_data"), erro("provavel"), erro("com_ia"),
            " A nota com a IA é <b>estimada</b>: a amostra julgada tem %d de %d casos, e os demais entram pela taxa "
            "de recusa da IA (%.0f%% dos aceitos pelo Tribunal, %.0f%% dos recusados)."
            % (len(casos), len(dados["casos"]), 100 * taxa[True], 100 * taxa[False]) if estimado else "",
            linhas_n, linhas, exemplos))
    print("IA recusa %.0f%% dos aceitos e %.0f%% dos recusados pelo Tribunal%s"
          % (100 * taxa[True], 100 * taxa[False], " (nota com IA estimada)" if estimado else ""))
    print("Casos %d | acerto IA %.1f%% | robô %.1f%% | erro médio: técnica %.1f, provável %.1f, com IA %.1f | %s"
          % (len(casos), 100 * acerto, 100 * base, erro("tecnica_data"), erro("provavel"), erro("com_ia"), saida))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    arg = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else None
    acoes = {"montar": montar, "baixar": lambda: baixar(len(sys.argv) > 2 and sys.argv[2] == "vazias"),"analisar": analisar, "buscar": buscar,
             "tokens": lambda: tokens(arg), "julgar": lambda: julgar(arg),
             "exportar": lambda: exportar(arg, None if arg or len(sys.argv) < 3 else set(sys.argv[2].split(","))),
             "importar": importar}
    if cmd not in acoes:
        sys.exit(__doc__)
    acoes[cmd]()
