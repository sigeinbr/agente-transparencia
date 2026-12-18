"""Aprendizado do Avaliador de Transparência.

O sistema aprende de três formas, e nada muda nas regras sem aprovação:

1. Com a avaliação oficial do PNTP, a cada avaliação: guarda o nome das páginas que o PNTP aceitou
   (e que o robô confirmou que existem) e das páginas que o robô aceitou e o PNTP recusou.
   Quando um nome se repete em vários órgãos, vira uma PROPOSTA de regra.
2. Com a correção da equipe no relatório ("o robô acertou" / "o robô errou" / "o link certo é…").
3. Memória por órgão: onde cada informação estava na última avaliação (ou onde a equipe indicou).
   Na próxima avaliação o robô confere esses endereços primeiro.

Tudo fica na pasta "aprendizado", ao lado de "relatorios":
  observacoes.json   nomes de página vistos por critério (aceitos / recusados, por órgão)
  memoria.json       endereço de cada informação, por órgão
  correcoes.json     histórico das correções da equipe
  residuos.json      diferença entre a nota oficial e a do robô, por órgão (ajusta a faixa provável)
  regras.json        regras aprovadas (palavras a procurar / a ignorar) e propostas ignoradas
"""
import contextlib
import datetime
import json
import os
import re
import threading
import time
import unicodedata

PASTA_APP = os.path.dirname(os.path.abspath(__file__))
PASTA = os.path.join(os.path.dirname(PASTA_APP), "aprendizado")
TRAVA = threading.Lock()
ESPERA_TRAVA_SEG = 120  # quanto esperar outro processo terminar de gravar antes de desistir

# quantos órgãos diferentes precisam confirmar um nome de página para ele virar proposta
MIN_ORGAOS = 4
# proporção mínima de concordância para propor (o restante pode ser erro do avaliador ou mudança no portal)
MIN_CONCORDANCIA = 0.8

GENERICOS = {"pagina inicial", "inicio", "home", "transparencia", "portal da transparencia", "acessar", "clique aqui",
             "saiba mais", "ver mais", "abrir", "download", "baixar", "consultar", "consulta", "link", "aqui", "voltar",
             "menu", "mais informacoes", "publicacoes", "documentos", "arquivos", "anexos", "detalhes", "visualizar"}


def norm(t):
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9/ ]+", " ", t)).strip()


def chave_orgao(cidade, uf, poder):
    return "%s-%s_%s" % (re.sub(r"[^a-z0-9]+", "-", norm(cidade)).strip("-"), (uf or "").lower(), poder)


def _arq(nome):
    return os.path.join(PASTA, nome)


@contextlib.contextmanager
def _trava():
    """Só um por vez lê-e-grava os arquivos do aprendizado, mesmo em programas diferentes (a tela e a calibração
    rodando juntas). A trava do Python sozinha não basta: ela só vale dentro de um processo e é recriada quando o
    módulo é recarregado a cada avaliação."""
    with TRAVA:
        os.makedirs(PASTA, exist_ok=True)
        with open(_arq(".trava"), "a+b") as f:
            limite = time.time() + ESPERA_TRAVA_SEG
            while True:
                try:
                    _bloquear(f)
                    break
                except OSError:
                    if time.time() > limite:
                        raise TimeoutError("o aprendizado está ocupado por outro programa há mais de %d s" % ESPERA_TRAVA_SEG)
                    time.sleep(0.2)
            try:
                yield
            finally:
                _liberar(f)


if os.name == "nt":
    import msvcrt

    def _bloquear(f):
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)

    def _liberar(f):
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _bloquear(f):
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _liberar(f):
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def _ler(nome, padrao):
    try:
        with open(_arq(nome), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return padrao


def _gravar(nome, dados):
    os.makedirs(PASTA, exist_ok=True)
    tmp = _arq(nome + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=1)
    os.replace(tmp, _arq(nome))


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


# ------------------------------------------------------------------ regras aprovadas (usadas pela avaliação)

def regras_aprovadas():
    """{criterio: {"palavras": [...], "excluir": [...]}} aprovadas na tela Aprendizado."""
    return _ler("regras.json", {}).get("aprovadas", {})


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
    return _ler("memoria.json", {}).get(chave, {})


def urls_erradas(chave):
    """Endereços que a equipe marcou como errados para cada critério deste órgão: o robô não os usa mais."""
    errados = {}
    for c in _ler("correcoes.json", []):
        if c.get("orgao") == chave and c.get("veredito") == "errou" and c.get("url_robo"):
            errados.setdefault(c["criterio"], set()).add(_canon(c["url_robo"]))
        if c.get("orgao") == chave and c.get("veredito") == "acertou" and c.get("url_robo"):
            errados.get(c["criterio"], set()).discard(_canon(c["url_robo"]))
    return errados


# ------------------------------------------------------------------ faixa provável

def residuos():
    """Diferença nota oficial − nota provável de cada órgão já avaliado (só as calculadas pela regra atual)."""
    return {k: v for k, v in _ler("residuos.json", {}).items() if v.get("base") == "provavel"}


# ------------------------------------------------------------------ aprender com uma avaliação

def registrar_avaliacao(res, coleta):
    """Chamado depois de cada avaliação. Guarda observações, memória e a diferença para a nota oficial."""
    chave = chave_orgao(coleta.get("cidade"), coleta.get("uf"), coleta.get("poder"))
    if coleta.get("site_bloqueado") or not coleta.get("nos"):
        return {"orgao": chave, "aprendeu": 0}
    hoje = datetime.date.today().isoformat()
    por_url = {}
    for n in coleta.get("nos", []):
        por_url.setdefault(_canon(n.get("url")), []).append(n)

    def no_valido(url):
        for n in por_url.get(_canon(url), []):
            if n.get("raiz_ok", True) is not False and not n.get("fora_do_ar") and n.get("registros") != 0:
                return n
        return None

    novas = 0
    with _trava():
        obs = _ler("observacoes.json", {})
        mem = _ler("memoria.json", {})
        resid = _ler("residuos.json", {})
        mem_org = mem.setdefault(chave, {})
        for r in res.get("resultados", []):
            cid, of = r["id"], r.get("oficial")
            achou = r["status"] in ("atende", "parcial")
            # memória: onde o robô achou (não sobrescreve o que a equipe indicou)
            if achou and r.get("evidencia") and mem_org.get(cid, {}).get("fonte") != "equipe":
                n = no_valido(r["evidencia"])
                mem_org[cid] = {"url": r["evidencia"], "frase": frase_do_no(n) if n else None, "fonte": "robo", "data": hoje}
            if not of:
                continue
            # o PNTP aceitou esta página: o nome dela é um bom sinal para o critério
            if of.get("atende") and of.get("link"):
                n = no_valido(of["link"])
                f = frase_do_no(n) if n else None
                if f:
                    _marcar(obs, cid, f, "aceitos", chave)
                    novas += 1
            # o robô aceitou uma página e o PNTP recusou (com outra evidência ou nenhuma)
            if achou and not of.get("atende") and r.get("evidencia") and _canon(r["evidencia"]) != _canon(of.get("link")):
                n = no_valido(r["evidencia"])
                f = frase_do_no(n) if n else None
                if f:
                    _marcar(obs, cid, f, "recusados", chave)
                    novas += 1
            # os dois concordam que a página do robô serve
            if achou and of.get("atende") and r.get("evidencia"):
                n = no_valido(r["evidencia"])
                f = frase_do_no(n) if n else None
                if f:
                    _marcar(obs, cid, f, "aceitos", chave)
        oficial = res.get("oficial") or {}
        if oficial.get("indice") is not None and res.get("indice") is not None:
            base = res.get("indice_provavel", res["indice"])
            resid[chave] = {"diferenca": round(oficial["indice"] - base, 2), "data": hoje, "base": "provavel"}
        _gravar("observacoes.json", obs)
        _gravar("memoria.json", mem)
        _gravar("residuos.json", resid)
    return {"orgao": chave, "aprendeu": novas}


def _marcar(obs, cid, frase, lado, orgao, fonte="pntp"):
    item = obs.setdefault(cid, {}).setdefault(frase, {"aceitos": [], "recusados": [], "equipe_aceitos": [], "equipe_recusados": []})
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
    link = (dados.get("link") or "").strip()
    if link and not re.match(r"^https?://", link):
        return {"erro": "O link precisa começar com http:// ou https://"}
    hoje = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    with _trava():
        cor = _ler("correcoes.json", [])
        cor.append({"orgao": chave, "criterio": cid, "veredito": veredito, "url_robo": dados.get("url_robo"),
                    "frase": dados.get("frase"), "link": link or None, "relatorio": dados.get("relatorio"), "data": hoje})
        _gravar("correcoes.json", cor)
        mem = _ler("memoria.json", {})
        mem_org = mem.setdefault(chave, {})
        if link:
            mem_org[cid] = {"url": link, "frase": None, "fonte": "equipe", "data": hoje[:10]}
        elif veredito == "acertou" and dados.get("url_robo"):
            mem_org[cid] = {"url": dados["url_robo"], "frase": norm(dados.get("frase")) or None, "fonte": "equipe", "data": hoje[:10]}
        elif veredito == "errou" and mem_org.get(cid) and _canon(mem_org[cid].get("url")) == _canon(dados.get("url_robo")):
            del mem_org[cid]
        _gravar("memoria.json", mem)
        frase = norm(dados.get("frase"))
        if frase and frase not in GENERICOS:
            obs = _ler("observacoes.json", {})
            _marcar(obs, cid, frase, "aceitos" if veredito == "acertou" else "recusados", chave, fonte="equipe")
            _gravar("observacoes.json", obs)
    return {"ok": True}


# ------------------------------------------------------------------ propostas e tela

def propostas(criterios):
    """Regras sugeridas pelo que foi observado, que ainda não foram aprovadas nem ignoradas."""
    obs = _ler("observacoes.json", {})
    reg = _ler("regras.json", {})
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
    obs = _ler("observacoes.json", {})
    mem = _ler("memoria.json", {})
    cor = _ler("correcoes.json", [])
    reg = _ler("regras.json", {})
    return {
        "orgaos": len(mem),
        "avaliacoes_oficiais": len(residuos()),
        "frases": sum(len(v) for v in obs.values()),
        "correcoes": len(cor),
        "correcoes_recentes": cor[-8:][::-1],
        "aprovadas": reg.get("aprovadas", {}),
        "propostas": propostas(criterios),
        "minimo_orgaos": MIN_ORGAOS,
    }


def decidir(dados, criterios):
    """dados: {acao: 'aprovar'|'ignorar'|'desfazer', id: 'criterio|tipo|frase'}"""
    acao, ident = dados.get("acao"), dados.get("id", "")
    partes = ident.split("|", 2)
    if acao not in ("aprovar", "ignorar", "desfazer") or len(partes) != 3 or partes[1] not in ("palavras", "excluir"):
        return {"erro": "Decisão inválida."}
    cid, tipo, frase = partes
    with _trava():
        reg = _ler("regras.json", {})
        aprov = reg.setdefault("aprovadas", {})
        ignor = reg.setdefault("ignoradas", [])
        hist = reg.setdefault("historico", [])
        # só se aprova ou ignora o que o sistema propôs, e só se desfaz o que foi aprovado: uma regra inventada
        # (ex.: ignorar "receitas" no 3.1) zeraria o critério em todos os órgãos
        if acao in ("aprovar", "ignorar") and ident not in {p["id"] for p in propostas(criterios)}:
            return {"erro": "Esta proposta não existe mais. Atualize a página."}
        if acao == "desfazer" and frase not in aprov.get(cid, {}).get(tipo, []):
            return {"erro": "Esta regra não está aprovada."}
        if acao == "aprovar":
            lista = aprov.setdefault(cid, {}).setdefault(tipo, [])
            if frase not in lista:
                lista.append(frase)
        elif acao == "ignorar":
            if ident not in ignor:
                ignor.append(ident)
        else:  # desfazer uma regra aprovada
            lista = aprov.get(cid, {}).get(tipo, [])
            if frase in lista:
                lista.remove(frase)
        hist.append({"acao": acao, "id": ident, "data": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")})
        _gravar("regras.json", reg)
    return {"ok": True}
