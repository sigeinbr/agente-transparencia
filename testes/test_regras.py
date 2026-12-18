"""Testes das regras de reconhecimento de página (criterios.json) e dos sinais de acessibilidade do robô.

Os casos vêm de páginas que o PNTP aceitou nos órgãos calibrados. Os sinais de acessibilidade rodam o script de
coleta do robô num navegador de verdade (pulados se o Playwright não estiver instalado).
"""
import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

import avaliacao as av  # noqa: E402

HOJE = datetime.date(2026, 12, 18)


def pagina(rotulo, url="https://x.gov.br/p"):
    return {"url": url, "tipo": "pagina", "rotulo": av.norm(rotulo), "texto_link": rotulo, "titulo": rotulo,
            "prof": 2, "caminho": [rotulo], "conteudo": "", "raiz_ok": True, "atualizado_em": "2026-12-10"}


def status(cid, rotulo, poder="executivo"):
    """'atende' quando a página é reconhecida para o critério (atende ou parcial); senão 'nao_encontrado'."""
    crit = next(c for c in av.carregar_criterios(poder)[0] if c["id"] == cid)
    col = {"cidade": "X", "uf": "ZZ", "poder": poder, "nos": [pagina(rotulo)], "_urls_erradas": {}}
    st = av.avaliar_criterio(crit, col, HOJE)["status"]
    return "atende" if st in ("atende", "parcial") else st


class PlanejamentoTest(unittest.TestCase):
    """LOA, LDO e PPA (Essenciais): páginas com o nome geral das leis de planejamento, aceitas pelo PNTP."""

    def test_paginas_gerais_valem_para_os_tres(self):
        for rotulo in ("Leis Orçamentárias", "Peças de Planejamento", "Instrumentos de Planejamento"):
            for cid in ("11.8", "11.9", "11.10"):
                self.assertEqual(status(cid, rotulo), "atende", (cid, rotulo))

    def test_lei_orcamentaria_no_singular_e_da_loa(self):
        self.assertEqual(status("11.10", "Lei Orçamentária 2026"), "atende")
        self.assertEqual(status("11.9", "Lei Orçamentária 2026"), "nao_encontrado")

    def test_nomes_que_ja_valiam_continuam(self):
        self.assertEqual(status("11.10", "LOA 2026"), "atende")
        self.assertEqual(status("11.9", "Lei de Diretrizes Orçamentárias"), "atende")
        self.assertEqual(status("11.8", "Plano Plurianual 2026-2029"), "atende")

    def test_fluxo_de_caixa_continua_excluido(self):
        self.assertEqual(status("11.10", "Leis orçamentárias - fluxo de caixa"), "nao_encontrado")


class PautaTest(unittest.TestCase):
    def test_expediente_e_sessoes_plenarias(self):
        for rotulo in ("Expediente das Sessões Ordinárias", "Sessões Plenárias", "Pauta"):
            self.assertEqual(status("20.4", rotulo, "camara"), "atende", rotulo)

    def test_horario_de_expediente_nao_e_pauta(self):
        self.assertEqual(status("20.4", "Horário de expediente", "camara"), "nao_encontrado")


try:
    from playwright.sync_api import sync_playwright
except ImportError:  # ambiente sem o robô instalado
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "Playwright não instalado (rode o 1-instalar.bat)")
class SinaisAcessibilidadeTest(unittest.TestCase):
    """Roda o script de coleta do robô (JS_COLETA) num navegador de verdade, com páginas de exemplo."""

    @classmethod
    def setUpClass(cls):
        import robo
        cls.robo = robo
        cls.pw = sync_playwright().start()
        try:
            cls.nav = cls.pw.chromium.launch()
        except Exception as erro:  # navegador interno não baixado
            cls.pw.stop()
            raise unittest.SkipTest("navegador do Playwright indisponível: %s" % erro)
        cls.page = cls.nav.new_page()
        cls.r = robo.Robo("X", "ZZ", "executivo", log=lambda m: print(m) if os.environ.get("LOG_ROBO") else None)

    @classmethod
    def tearDownClass(cls):
        cls.nav.close()
        cls.pw.stop()

    def sinais(self, corpo):
        self.page.set_content("<html><body>%s</body></html>" % corpo)
        info = self.page.evaluate(self.robo.JS_COLETA)
        return self.r.sinais(info)

    def test_widget_userway(self):
        s = self.sinais('<p>Prefeitura</p><script src="https://cdn.userway.org/widget.js" data-account="x"></script>')
        self.assertTrue(s["contraste"])
        self.assertTrue(s["fonte"])
        self.assertTrue(s["acessibilidade"])

    def test_botoes_proprios_continuam(self):
        s = self.sinais('<a href="#" class="alto-contraste">Alto contraste</a> <button>A+</button> <button>A-</button>')
        self.assertTrue(s["contraste"])
        self.assertTrue(s["fonte"])

    def links(self, corpo):
        self.page.set_content("<html><body>%s</body></html>" % corpo)
        return {l["texto"]: l["href"] for l in self.page.evaluate(self.robo.JS_COLETA)["links"]}

    def test_menu_com_endereco_em_data_x(self):
        # menu de site de prefeitura: href="javascript:void(0)" e o endereço em base64 no atributo data-x
        import base64
        alvo = "https://www.cidade.pr.gov.br/transparencia/contabilidade"
        l = self.links('<ul><li><a href="javascript:void(0);" data-x="%s">Contabilidade</a></li>'
                       '<li><a href="#" data-href="https://www.cidade.pr.gov.br/pessoal">Pessoal</a></li>'
                       '<li><a href="javascript:void(0);" data-x="nao-e-base64">Outro</a></li>'
                       '<li><a href="javascript:void(0);" data-x="%s">Perigoso</a></li></ul>'
                       % (base64.b64encode(alvo.encode()).decode(), base64.b64encode(b"javascript:alert(1)").decode()))
        self.assertEqual(l["Contabilidade"], alvo)
        self.assertEqual(l["Pessoal"], "https://www.cidade.pr.gov.br/pessoal")
        self.assertTrue(l["Outro"].startswith("javascript:"))   # sem endereço válido: fica como estava
        self.assertTrue(l["Perigoso"].startswith("javascript:"))  # só aceita http(s)

    def test_aba_travada_e_trocada(self):
        # "Page crashed" (falta de memória em sites pesados): o robô abre uma aba nova e continua
        import http.server, threading
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                corpo = "<html><head><title>Transparência</title></head><body><a href='/x'>Portal da Transparência</a></body></html>".encode()
                self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(corpo))); self.end_headers(); self.wfile.write(corpo)
            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        ctx = self.nav.new_context()
        try:
            aba = self.robo.Aba(ctx)
            url = "http://127.0.0.1:%d/" % srv.server_address[1]
            self.assertIsNotNone(self.r.abrir(aba, url))
            try:  # derruba a aba, como acontece em sites pesados
                aba.goto("chrome://crash", timeout=5000)
                aba.wait_for_timeout(500)
            except Exception:
                pass
            info = self.r.abrir(aba, url)
            self.assertIsNotNone(info)
            self.assertEqual(info["titulo"], "Transparência")
        finally:
            ctx.close()
            srv.shutdown()
            srv.server_close()

    def test_pagina_sem_acessibilidade(self):
        s = self.sinais("<p>Prefeitura municipal. Notícias do dia.</p>")
        self.assertFalse(s["contraste"])
        self.assertFalse(s["fonte"])


class RaizBethaTest(unittest.TestCase):
    """Código do órgão no Portal Betha: o retorno do login e a página genérica não identificam órgão."""

    def test_raiz(self):
        import robo
        b = "transparencia.betha.cloud"
        self.assertEqual(robo.raiz("https://%s/#/pEAECnf5YJUCZD5uZeS-Qw==/consulta/1" % b), b + "#pEAECnf5YJUCZD5uZeS-Qw==")
        self.assertEqual(robo.raiz("https://%s/#wsvFenw8_-2paQ7nVbrX_A==" % b), b + "#wsvFenw8_-2paQ7nVbrX_A==")
        self.assertEqual(robo.raiz("https://%s/#/" % b), b)
        self.assertEqual(robo.raiz("https://%s/#access_token=b8bb-f3e3&token_type=bearer" % b), b)


class SiteDoOrgaoTest(unittest.TestCase):
    def test_portal_do_estado_nao_e_do_orgao(self):
        import robo
        self.assertTrue(robo.portal_de_outra_esfera("http://transparencia.mg.gov.br/"))
        self.assertTrue(robo.portal_de_outra_esfera("https://portaldatransparencia.gov.br/despesas"))
        self.assertFalse(robo.portal_de_outra_esfera("https://transparencia.turvo.sc.gov.br/"))
        self.assertFalse(robo.portal_de_outra_esfera("https://www.cidade.mg.gov.br/transparencia"))

    def test_dominio_principal(self):
        import robo
        self.assertEqual(robo.dominio_principal("legislacao.pmna.ms.gov.br"), "pmna.ms.gov.br")
        self.assertEqual(robo.dominio_principal("pmna.ms.gov.br"), "pmna.ms.gov.br")
        self.assertEqual(robo.dominio_principal("sapl.cidade.sp.leg.br"), "cidade.sp.leg.br")

if __name__ == "__main__":
    unittest.main()
