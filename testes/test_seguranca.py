"""Testes das proteções: pedidos de outros sites, regras inventadas, trava entre programas e links perigosos.

Usam uma cópia temporária da pasta 'aprendizado': nada do repositório é alterado.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")
sys.path.insert(0, APP)

import app  # noqa: E402
import aprendizado  # noqa: E402
import avaliacao as av  # noqa: E402


class PastaTemporaria(unittest.TestCase):
    def setUp(self):
        self.pasta = tempfile.mkdtemp()
        self.patches = [mock.patch.object(aprendizado, "PASTA", self.pasta),
                        mock.patch.object(app, "_modulo_aprendizado", lambda: aprendizado)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.pasta, ignore_errors=True)


class ServidorTest(PastaTemporaria):
    def setUp(self):
        super().setUp()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Tela)
        self.porta = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def pedido(self, metodo, caminho, corpo=None, host=None, **cabecalhos):
        dados = (corpo if isinstance(corpo, str) else json.dumps(corpo)).encode() if corpo is not None else b""
        linhas = ["%s %s HTTP/1.1" % (metodo, caminho), "Host: %s" % (host or "127.0.0.1:%d" % self.porta),
                  "Content-Length: %d" % len(dados), "Connection: close"]
        linhas += ["%s: %s" % (k.replace("_", "-"), v) for k, v in cabecalhos.items()]
        with socket.create_connection(("127.0.0.1", self.porta), timeout=10) as c:
            c.sendall(("\r\n".join(linhas) + "\r\n\r\n").encode() + dados)
            resposta = b""
            while True:
                parte = c.recv(65536)
                if not parte:
                    break
                resposta += parte
        cab, _, corpo_r = resposta.partition(b"\r\n\r\n")
        return int(cab.split()[1]), corpo_r.decode("utf-8", "replace")

    REGRA = {"acao": "aprovar", "id": "3.1|excluir|receitas"}

    def test_post_de_outro_site_e_recusado(self):
        codigo, _ = self.pedido("POST", "/api/aprendizado", self.REGRA, Content_Type="application/json",
                                Origin="https://site-qualquer.com")
        self.assertEqual(codigo, 403)
        self.assertEqual(aprendizado.regras_aprovadas(), {})

    def test_post_simples_text_plain_e_recusado(self):
        # é o pedido que um site consegue mandar sem permissão do navegador (formulário ou fetch no-cors)
        codigo, _ = self.pedido("POST", "/api/aprendizado", self.REGRA, Content_Type="text/plain")
        self.assertEqual(codigo, 403)

    def test_post_cross_site_e_recusado(self):
        codigo, _ = self.pedido("POST", "/api/avaliar", {"municipio": "X/SC", "poder": "executivo"},
                                Content_Type="application/json", Sec_Fetch_Site="cross-site")
        self.assertEqual(codigo, 403)

    def test_host_de_outro_dominio_e_recusado(self):  # DNS rebinding
        codigo, _ = self.pedido("GET", "/api/relatorios", host="atacante.example:%d" % self.porta)
        self.assertEqual(codigo, 403)

    def test_tela_do_programa_continua_funcionando(self):
        self.assertEqual(self.pedido("GET", "/", host="localhost:%d" % self.porta)[0], 200)
        codigo, corpo = self.pedido("POST", "/api/feedback", {"orgao": "x"}, Content_Type="application/json",
                                    Origin="http://127.0.0.1:%d" % self.porta)
        self.assertEqual(codigo, 400)  # chegou ao aprendizado, que recusou a correção incompleta
        self.assertIn("incompleta", corpo)

    def test_json_invalido_responde_400(self):
        codigo, corpo = self.pedido("POST", "/api/avaliar", "{x}", Content_Type="application/json")
        self.assertEqual(codigo, 400)
        self.assertIn("JSON", corpo)

    def test_site_informado_invalido(self):
        codigo, _ = self.pedido("POST", "/api/avaliar", {"municipio": "X/SC", "poder": "executivo",
                                                         "site": "file:///C:/Windows"}, Content_Type="application/json")
        self.assertEqual(codigo, 400)


class RegrasTest(PastaTemporaria):
    def _observar(self, frase, n):
        obs = {"3.1": {frase: {"aceitos": ["orgao%d" % i for i in range(n)], "recusados": [],
                               "equipe_aceitos": [], "equipe_recusados": []}}}
        with open(os.path.join(self.pasta, "observacoes.json"), "w", encoding="utf-8") as f:
            json.dump(obs, f)

    def criterios(self):
        return app._todos_criterios()

    def test_regra_inventada_e_recusada(self):
        r = aprendizado.decidir({"acao": "aprovar", "id": "3.1|excluir|receitas"}, self.criterios())
        self.assertIn("erro", r)
        self.assertEqual(aprendizado.regras_aprovadas(), {})

    def test_proposta_real_pode_ser_aprovada_e_desfeita(self):
        self._observar("arrecadacao municipal", 5)
        ident = "3.1|palavras|arrecadacao municipal"
        self.assertIn(ident, [p["id"] for p in aprendizado.propostas(self.criterios())])
        self.assertEqual(aprendizado.decidir({"acao": "aprovar", "id": ident}, self.criterios()), {"ok": True})
        self.assertIn("arrecadacao municipal", aprendizado.regras_aprovadas()["3.1"]["palavras"])
        self.assertEqual(aprendizado.decidir({"acao": "desfazer", "id": ident}, self.criterios()), {"ok": True})

    def test_desfazer_regra_nao_aprovada(self):
        self.assertIn("erro", aprendizado.decidir({"acao": "desfazer", "id": "3.1|excluir|x"}, self.criterios()))


class TravaEntreProgramasTest(PastaTemporaria):
    def test_outro_programa_gravando_faz_esperar(self):
        # outro processo (como a calibração) segura a trava do aprendizado por 3 segundos
        script = textwrap.dedent("""
            import sys, time
            sys.path.insert(0, sys.argv[1])
            import aprendizado
            aprendizado.PASTA = sys.argv[2]
            with aprendizado._trava():
                print("travado", flush=True)
                time.sleep(3)
        """)
        outro = subprocess.Popen([sys.executable, "-c", script, APP, self.pasta], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(outro.stdout.readline().strip(), "travado")
            with mock.patch.object(aprendizado, "ESPERA_TRAVA_SEG", 0.5):
                with self.assertRaises(TimeoutError):
                    with aprendizado._trava():
                        pass
            inicio = time.time()
            with aprendizado._trava():  # espera o outro terminar e consegue
                pass
            self.assertGreater(time.time() - inicio, 0.5)
        finally:
            outro.wait(10)
            outro.stdout.close()


class LinksTest(unittest.TestCase):
    def test_so_http_vira_link(self):
        self.assertIn('href="https://x.gov.br/a?b=1&amp;c=2"', av._a("https://x.gov.br/a?b=1&c=2"))
        self.assertIn('rel="noopener noreferrer"', av._a("http://x.gov.br"))
        for perigoso in ("javascript:alert(1)", " JavaScript:void(0)", "file:///C:/Users/x/a.pdf", "data:text/html,<b>"):
            saida = av._a(perigoso)
            self.assertNotIn("href", saida, perigoso)
            self.assertNotIn("<b>", saida)
        self.assertEqual(av._a(None), "—")


class TrabalhosTest(unittest.TestCase):
    def test_memoria_nao_cresce_sem_fim(self):
        with mock.patch.dict(app.TRABALHOS, clear=True), mock.patch.object(app, "MAX_TRABALHOS", 5):
            for _ in range(20):
                tid = app.novo_trabalho()
                app.TRABALHOS[tid]["status"] = "pronto"
            ativo = app.novo_trabalho()
            self.assertLessEqual(len(app.TRABALHOS), 6)
            self.assertIn(ativo, app.TRABALHOS)


if __name__ == "__main__":
    unittest.main()
