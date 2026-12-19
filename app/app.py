"""Servidor local do Avaliador de Transparência.

Abre uma tela no navegador (http://127.0.0.1:8765) onde se escolhe a cidade e o
poder. O robô roda em segundo plano e o relatório fica salvo na pasta 'relatorios'.
"""
import datetime
import html
import json
import os
import re
import threading
import traceback
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from avaliacao import avaliar, gerar_html, norm
from robo import Robo, slug

PASTA = os.path.dirname(os.path.abspath(__file__))
PASTA_REL = os.path.join(os.path.dirname(PASTA), "relatorios")
PASTA_DADOS = os.path.join(PASTA, "dados")
PORTA = 8765
os.makedirs(PASTA_REL, exist_ok=True)
os.makedirs(PASTA_DADOS, exist_ok=True)

TRABALHOS = {}
TRAVA = threading.Lock()
MAX_TRABALHOS = 200  # trabalhos terminados guardados na memória (os relatórios ficam no disco)
MAX_CORPO = 1_000_000  # tamanho máximo de um pedido (1 MB)


def novo_trabalho(**dados):
    """Registra um trabalho na fila e esquece os terminados mais antigos, para a memória não crescer sem fim."""
    terminados = [t for t, j in TRABALHOS.items() if j.get("status") in ("pronto", "erro")]
    for t in terminados[:max(0, len(TRABALHOS) - MAX_TRABALHOS)]:
        TRABALHOS.pop(t, None)
    tid = uuid.uuid4().hex[:10]
    TRABALHOS[tid] = dict({"status": "na fila", "log": []}, **dados)
    return tid


def municipios():
    cache = os.path.join(PASTA_DADOS, "municipios.json")
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            return json.load(f)
    url = "https://servicodados.ibge.gov.br/api/v1/localidades/municipios?view=nivelado"
    with urllib.request.urlopen(url, timeout=30) as r:
        dados = json.loads(r.read().decode("utf-8"))
    lista = sorted({"%s/%s" % (d["municipio-nome"], d["UF-sigla"]) for d in dados}, key=norm)
    with open(cache, "w", encoding="utf-8") as f:
        json.dump(lista, f, ensure_ascii=False)
    return lista


def nome_relatorio(cidade, uf, poder, agora=None):
    """Nome base dos arquivos de uma avaliação: data e hora + órgão (ex.: 2026-12-18-1430_pinheiral-rj_executivo).

    A hora evita que uma segunda avaliação do mesmo órgão no mesmo dia apague a primeira. O órgão fica no fim do
    nome porque avaliacao.buscar_anterior procura a avaliação anterior pelo final do nome.
    """
    agora = agora or datetime.datetime.now()
    orgao = "%s-%s_%s" % (slug(cidade, "-"), uf.lower(), poder)
    for extra in [""] + list("bcdefghijklmnopqrstuvwxyz"):  # duas no mesmo minuto (raro): 1430b, 1430c...
        nome = "%s%s_%s" % (agora.strftime("%Y-%m-%d-%H%M"), extra, orgao)  # letra ordena depois de "_": a mais nova fica por último
        if not os.path.exists(os.path.join(PASTA_REL, nome + ".json")):
            break
    return nome


def _modulos():
    """Recarrega as regras a cada avaliação: mudanças nesses arquivos valem sem reiniciar o programa."""
    import importlib
    import aprendizado as _ap
    import avaliacao as _av
    import evidencias as _evm
    import robo as _rb
    for m in (_ap, _evm, _av, _rb):
        importlib.reload(m)
    return _av, _rb


def _executar(tid, etapa):
    """Roda uma avaliação (completa ou reconferência) na vez dela e grava os relatórios.

    `etapa(av, rb, log)` faz a coleta e devolve (coleta, mensagem_extra); `mensagem_extra(res)` dá o texto final.
    """
    job = TRABALHOS[tid]

    def log(msg):
        job["log"].append(datetime.datetime.now().strftime("%H:%M:%S ") + msg)

    with TRAVA:
        try:
            job["status"] = "rodando"
            _av, _rb = _modulos()
            coleta, mensagem = etapa(_av, _rb, log)
            log("Calculando a nota…")
            res = _av.avaliar(coleta)
            nome = nome_relatorio(coleta["cidade"], coleta["uf"], coleta["poder"])
            res = _av.pos_processar(res, coleta, PASTA_REL, nome)  # aprendizado, comparação com a anterior, versão do cliente
            with open(os.path.join(PASTA_REL, nome + ".html"), "w", encoding="utf-8") as f:
                f.write(_av.gerar_html(res))
            with open(os.path.join(PASTA_REL, nome + ".json"), "w", encoding="utf-8") as f:
                json.dump({"resultado": res, "coleta": coleta}, f, ensure_ascii=False, indent=1, default=str)
            for aviso in coleta.get("avisos", []):
                log("Aviso: " + aviso)
            if (res.get("aprendizado") or {}).get("erro"):
                log("Aviso: esta avaliação não foi gravada no aprendizado — %s" % res["aprendizado"]["erro"])
            log(mensagem(res))
            job.update(status="pronto", relatorio=nome + ".html", indice=res["indice"], nivel=res["nivel"],
                       cliente=res.get("arquivo_cliente"), res={k: v for k, v in res.items() if k not in ("resultados", "coleta")})
        except Exception as erro:
            log("Erro: %s" % erro)
            job.update(status="erro", erro=str(erro), detalhe=traceback.format_exc())
            print(job["detalhe"])  # fica também na janela preta, para diagnóstico


def trabalhar(tid, cidade, uf, poder, site, mostrar):
    def etapa(_av, _rb, log):
        coleta = _rb.Robo(cidade, uf, poder, site, mostrar, log).executar()
        return coleta, lambda res: "Pronto! Índice %.1f%% — nível %s." % (res["indice"], res["nivel"])
    _executar(tid, etapa)


def reconferir(tid, arquivo):
    """Confere de novo só as pendências de uma avaliação salva (bem mais rápido que avaliar tudo)."""
    def etapa(_av, _rb, log):
        with open(os.path.join(PASTA_REL, arquivo), encoding="utf-8") as f:
            salvo = json.load(f)
        antigo, coleta_antiga = salvo["resultado"], salvo["coleta"]
        alvos = _av.alvos_reconferir(antigo)
        log("Avaliação de %s: %d pendências para conferir de novo." % (antigo.get("data"), len(alvos)))
        robo = _rb.Robo(coleta_antiga["cidade"], coleta_antiga["uf"], coleta_antiga["poder"], None, False, log)
        coleta = robo.reconferir(coleta_antiga, alvos)

        def mensagem(res):
            an = res.get("anterior") or {}
            return "Pronto! Índice %.1f%% (antes %.1f%%) — %d itens melhoraram, %d pioraram." % (
                res["indice"], an.get("indice") or 0, len(an.get("melhorou", [])), len(an.get("piorou", [])))
        return coleta, mensagem
    _executar(tid, etapa)


def ocupado():
    """Já tem avaliação ou fila rodando? (a fila solta a trava entre um órgão e outro)"""
    return TRAVA.locked() or any(l.get("status") == "rodando" for l in LOTES.values())


def _modulo_aprendizado():
    import importlib
    import aprendizado
    return importlib.reload(aprendizado)


def _todos_criterios():
    with open(os.path.join(PASTA, "criterios.json"), encoding="utf-8") as f:
        return json.load(f)["criterios"]


LOTES = {}
PODERES = {"executivo": "executivo", "prefeitura": "executivo", "camara": "camara", "câmara": "camara",
           "legislativo": "camara", "rpps": "rpps", "previdencia": "rpps", "previdência": "rpps", "instituto": "rpps"}


def ler_lista(texto):
    """Cada linha: Cidade/UF e o poder (ex.: 'Criciúma/SC - Câmara'). Sem poder = Prefeitura."""
    itens = []
    for linha in texto.splitlines():
        linha = linha.strip()
        if not linha or "/" not in linha:
            continue
        m = re.match(r"^(.+?/[A-Za-z]{2})\b\s*[-;,|\t]?\s*(.*)$", linha)
        if not m:
            continue
        mun, resto = m.group(1).strip(), norm(m.group(2))
        poder = next((v for k, v in PODERES.items() if norm(k) in resto), "executivo")
        itens.append({"municipio": mun, "poder": poder, "status": "na fila"})
    return itens


def rodar_lote(lid):
    lote = LOTES[lid]
    for it in lote["itens"]:
        if lote.get("cancelado"):
            it["status"] = "cancelado"
            continue
        cidade, uf = it["municipio"].rsplit("/", 1)
        tid = novo_trabalho(municipio=it["municipio"], poder=it["poder"])
        it.update(id=tid, status="rodando", inicio=datetime.datetime.now().strftime("%H:%M"))
        trabalhar(tid, cidade, uf, it["poder"], None, False)
        job = TRABALHOS[tid]
        it.update(status=job["status"], indice=job.get("indice"), nivel=job.get("nivel"), relatorio=job.get("relatorio"),
                  cliente=job.get("cliente"), res=job.get("res"), ultimo=(job["log"] or [""])[-1])
    try:
        import importlib
        import avaliacao as _av
        importlib.reload(_av)
        lote["planilha"] = _av.gerar_planilha_lote(lote["itens"], PASTA_REL, lote["nome"])
    except Exception as erro:
        lote["erro_planilha"] = str(erro)
    lote["status"] = "pronto"
    lote["fim"] = datetime.datetime.now().strftime("%H:%M")


HOSTS_LOCAIS = {"127.0.0.1", "localhost"}


def host_local(host):
    """O cabeçalho Host é deste computador? (barra o ataque de DNS rebinding, em que um site usa um nome próprio
    apontado para 127.0.0.1 para ler as respostas do programa)"""
    try:
        return urlparse("//" + (host or "")).hostname in HOSTS_LOCAIS
    except ValueError:
        return False


def origem_local(origem):
    try:
        u = urlparse(origem or "")
        return u.scheme == "http" and u.hostname in HOSTS_LOCAIS
    except ValueError:
        return False


class PedidoInvalido(Exception):
    pass


class Tela(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def responder(self, corpo, tipo="application/json; charset=utf-8", codigo=200):
        if isinstance(corpo, (dict, list)):
            corpo = json.dumps(corpo, ensure_ascii=False)
        if isinstance(corpo, str):
            corpo = corpo.encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "no-referrer")  # não manda o endereço do relatório aos portais abertos por ele
        self.end_headers()
        self.wfile.write(corpo)

    def recusa(self, escrita=False):
        """Motivo para recusar o pedido, ou None. Só a tela do próprio programa pode usá-lo: um site aberto no
        navegador não pode aprovar regras, registrar correções nem iniciar avaliações (CSRF)."""
        if not host_local(self.headers.get("Host")):
            return "Endereço não permitido. Abra o programa por http://127.0.0.1:%d" % PORTA
        if escrita:
            origem = self.headers.get("Origin")
            if origem is not None and not origem_local(origem):
                return "Pedido vindo de outro site recusado."
            if self.headers.get("Sec-Fetch-Site") == "cross-site":
                return "Pedido vindo de outro site recusado."
            # formulários e fetch "simples" de outros sites não conseguem mandar application/json sem permissão
            if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
                return "Pedido precisa ser JSON (Content-Type: application/json)."
        return None

    def ler_json(self):
        try:
            tamanho = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise PedidoInvalido("Content-Length inválido.")
        if tamanho < 0 or tamanho > MAX_CORPO:
            raise PedidoInvalido("Pedido grande demais.")
        try:
            dados = json.loads(self.rfile.read(tamanho) or b"{}")
        except (ValueError, UnicodeDecodeError):
            raise PedidoInvalido("Pedido com JSON inválido.")
        if not isinstance(dados, dict):
            raise PedidoInvalido("Pedido com JSON inválido.")
        return dados

    def do_GET(self):
        motivo = self.recusa()
        if motivo:
            return self.responder({"erro": motivo}, codigo=403)
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            with open(os.path.join(PASTA, "index.html"), encoding="utf-8") as f:
                return self.responder(f.read(), "text/html; charset=utf-8")
        if u.path == "/api/municipios":
            try:
                return self.responder(municipios())
            except Exception as erro:
                return self.responder({"erro": str(erro)}, codigo=500)
        if u.path == "/api/aprendizado":
            apr = _modulo_aprendizado()
            try:
                return self.responder(apr.painel(_todos_criterios()))
            except apr.AprendizadoCorrompido as erro:
                return self.responder({"erro": str(erro)}, codigo=500)
        if u.path == "/api/atual":  # o que está rodando agora (para retomar o acompanhamento depois de atualizar a página)
            lote = next((lid for lid, l in LOTES.items() if l.get("status") == "rodando"), None)
            job = next((tid for tid, j in TRABALHOS.items() if j.get("status") in ("rodando", "na fila")), None)
            return self.responder({"lote": lote, "job": None if lote else job})
        if u.path == "/api/status":
            tid = parse_qs(u.query).get("id", [""])[0]
            job = TRABALHOS.get(tid, {"status": "desconhecido", "log": []})
            # cópia: a avaliação continua escrevendo no trabalho enquanto a resposta é montada
            return self.responder(dict(job, log=list(job.get("log", []))))
        if u.path == "/api/lote":
            lid = parse_qs(u.query).get("id", [""])[0]
            lote = LOTES.get(lid)
            if not lote:
                return self.responder({"status": "desconhecido", "itens": []})
            return self.responder({k: v for k, v in lote.items() if k != "itens"} | {
                "itens": [{k: v for k, v in it.items() if k != "res"} for it in lote["itens"]]})
        if u.path == "/api/relatorios":
            arqs = sorted((a for a in os.listdir(PASTA_REL) if (a.endswith(".html") and not a.endswith("_cliente.html"))
                           or a.endswith(".csv")), reverse=True)
            return self.responder(arqs[:50])
        if u.path.startswith("/relatorios/"):
            nome = os.path.basename(unquote(u.path))
            caminho = os.path.join(PASTA_REL, nome)
            if re.fullmatch(r"[\w.\-]+\.html", nome) and os.path.exists(caminho):
                with open(caminho, encoding="utf-8") as f:
                    return self.responder(f.read(), "text/html; charset=utf-8")
            html_cliente = caminho[:-4] + ".html"
            if re.fullmatch(r"[\w.\-]+_cliente\.pdf", nome) and os.path.exists(html_cliente):
                try:
                    import pdf
                    pdf.atualizado(html_cliente, caminho)  # gera na hora (ou de novo, se o relatório mudou)
                except Exception as erro:
                    return self.responder("<p>Não foi possível gerar o PDF: %s</p>" % html.escape(str(erro)),
                                          "text/html; charset=utf-8", codigo=500)
                with open(caminho, "rb") as f:
                    corpo = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Disposition", 'attachment; filename="%s"' % nome)
                self.send_header("Content-Length", str(len(corpo)))
                self.end_headers()
                self.wfile.write(corpo)
                return
            if re.fullmatch(r"[\w.\-]+\.csv", nome) and os.path.exists(caminho):
                with open(caminho, "rb") as f:
                    corpo = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="%s"' % nome)
                self.send_header("Content-Length", str(len(corpo)))
                self.end_headers()
                self.wfile.write(corpo)
                return
        return self.responder({"erro": "não encontrado"}, codigo=404)

    def do_POST(self):
        motivo = self.recusa(escrita=True)
        if motivo:
            return self.responder({"erro": motivo}, codigo=403)
        try:
            dados = self.ler_json()
        except PedidoInvalido as erro:
            return self.responder({"erro": str(erro)}, codigo=400)
        rota = urlparse(self.path).path
        if rota in ("/api/feedback", "/api/aprendizado"):
            apr = _modulo_aprendizado()
            try:
                r = apr.registrar_feedback(dados) if rota == "/api/feedback" else apr.decidir(dados, _todos_criterios())
            except apr.AprendizadoCorrompido as erro:
                return self.responder({"erro": str(erro)}, codigo=500)
            return self.responder(r, codigo=400 if r.get("erro") else 200)
        if rota == "/api/reconferir":
            arquivo = os.path.basename(str(dados.get("relatorio") or "")).replace(".html", ".json")
            if not re.fullmatch(r"[\w.\-]+\.json", arquivo) or not os.path.exists(os.path.join(PASTA_REL, arquivo)):
                return self.responder({"erro": "Avaliação não encontrada."}, codigo=404)
            if ocupado():
                return self.responder({"erro": "Já tem uma avaliação rodando. Espere terminar."}, codigo=409)
            tid = novo_trabalho(municipio=arquivo, poder="")
            threading.Thread(target=reconferir, args=(tid, arquivo), daemon=True).start()
            return self.responder({"id": tid})
        if rota == "/api/lote":
            if dados.get("cancelar"):
                if dados["cancelar"] in LOTES:
                    LOTES[dados["cancelar"]]["cancelado"] = True
                return self.responder({"ok": True})
            itens = ler_lista(str(dados.get("lista") or ""))
            if not itens:
                return self.responder({"erro": "Nenhuma linha válida. Use uma por linha: Cidade/UF - Prefeitura, Câmara ou RPPS."}, codigo=400)
            if ocupado():
                return self.responder({"erro": "Já tem uma avaliação ou fila rodando. Espere terminar."}, codigo=409)
            lid = uuid.uuid4().hex[:10]
            LOTES[lid] = {"status": "rodando", "itens": itens, "inicio": datetime.datetime.now().strftime("%H:%M"),
                          "nome": datetime.datetime.now().strftime("%Y-%m-%d_%H%M") + "_lote"}
            threading.Thread(target=rodar_lote, args=(lid,), daemon=True).start()
            return self.responder({"id": lid, "itens": len(itens)})
        if rota != "/api/avaliar":
            return self.responder({"erro": "não encontrado"}, codigo=404)
        municipio = str(dados.get("municipio") or "").strip()
        poder = dados.get("poder")
        if "/" not in municipio or poder not in ("executivo", "camara", "rpps"):
            return self.responder({"erro": "Escolha a cidade na lista (formato Cidade/UF) e o poder."}, codigo=400)
        site = str(dados.get("site") or "").strip() or None
        if site and not re.match(r"^(https?://)?[\w.-]+\.[a-z]{2,}([/:?#]|$)", site, re.I):
            return self.responder({"erro": "Endereço do site inválido."}, codigo=400)
        if ocupado():
            return self.responder({"erro": "Já tem uma avaliação rodando. Espere ela terminar."}, codigo=409)
        cidade, uf = municipio.rsplit("/", 1)
        tid = novo_trabalho(municipio=municipio, poder=poder)
        threading.Thread(target=trabalhar, daemon=True,
                         args=(tid, cidade, uf, poder, site, bool(dados.get("mostrar")))).start()
        return self.responder({"id": tid})

if __name__ == "__main__":
    servidor = ThreadingHTTPServer(("127.0.0.1", PORTA), Tela)
    endereco = "http://127.0.0.1:%d" % PORTA
    print("Avaliador de Transparência rodando em " + endereco)
    print("Deixe esta janela aberta enquanto usa. Para fechar, feche esta janela.")
    webbrowser.open(endereco)
    servidor.serve_forever()
