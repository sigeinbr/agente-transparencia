"""Testes do motor de avaliação (avaliacao.py), sem navegador e sem internet.

Rodar na pasta do repositório:  .venv\\Scripts\\python.exe -m unittest discover -s testes -v
(ou dois cliques em 5-testes.bat)
"""
import datetime
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

import avaliacao as av  # noqa: E402

HOJE = datetime.date(2026, 12, 18)


def pagina(url, rotulo, **extra):
    """Página coletada pelo robô, com os campos mínimos que o motor lê."""
    no = {"url": url, "tipo": "pagina", "rotulo": av.norm(rotulo), "texto_link": rotulo, "titulo": rotulo,
          "prof": 2, "caminho": ["Início", rotulo], "conteudo": "", "raiz_ok": True}
    no.update(extra)
    return no


def criterio(cid):
    lista, _ = av.carregar_criterios("executivo")
    return next(c for c in lista if c["id"] == cid)


def coleta_com(*nos):
    return {"cidade": "Cidade Teste", "uf": "ZZ", "poder": "executivo", "nos": list(nos), "_urls_erradas": {}}


class TextoTest(unittest.TestCase):
    def test_norm_tira_acento_e_espacos(self):
        self.assertEqual(av.norm("  Licitações   e CONTRATOS "), "licitacoes e contratos")
        self.assertEqual(av.norm(None), "")

    def test_tem_palavra_prefixo(self):
        self.assertTrue(av.tem_palavra("licitacoes em andamento", "licitac"))
        self.assertFalse(av.tem_palavra("prelicitacoes", "licitac"))

    def test_sigla_curta_so_palavra_inteira(self):
        self.assertTrue(av.tem_palavra("e-sic do municipio", "sic"))
        self.assertFalse(av.tem_palavra("siconfi", "sic"))


class NivelTest(unittest.TestCase):
    def test_faixas(self):
        self.assertEqual(av.nivel(0, True), "Inexistente")
        self.assertEqual(av.nivel(96, True), "Diamante")
        self.assertEqual(av.nivel(90, True), "Ouro")
        self.assertEqual(av.nivel(80, True), "Prata")
        self.assertEqual(av.nivel(96, False), "Elevado")  # sem 100% dos essenciais não há selo
        self.assertEqual(av.nivel(60, False), "Intermediário")
        self.assertEqual(av.nivel(40, False), "Básico")
        self.assertEqual(av.nivel(10, False), "Inicial")

    def test_pesos_dos_itens_somam_um(self):
        self.assertAlmostEqual(sum(av.PESO_ITEM.values()), 1.0)


class ItensTest(unittest.TestCase):
    def test_gravacao(self):
        doc = {"tipo": "documento", "url": "https://x.gov.br/dados.csv", "ext": "csv"}
        self.assertIs(av._item_gravacao(doc)[0], True)
        self.assertIs(av._item_gravacao(dict(doc, url="https://x.gov.br/a.pdf", ext="pdf"))[0], False)
        self.assertIs(av._item_gravacao({"tipo": "pagina", "url": "u", "exporta": True})[0], True)
        self.assertIsNone(av._item_gravacao({"tipo": "pagina", "url": "u"})[0])

    def test_filtro(self):
        self.assertIs(av._item_filtro({"tipo": "pagina", "url": "u", "filtros": 2})[0], True)
        self.assertIs(av._item_filtro({"tipo": "pagina", "url": "https://betha.cloud/x", "filtros": 0})[0], False)
        self.assertIsNone(av._item_filtro({"tipo": "pagina", "url": "https://x.gov.br", "filtros": 0})[0])

    def test_serie_historica(self):
        no = {"tipo": "pagina", "url": "u", "anos": [2023, 2024, 2025]}
        self.assertIs(av._item_serie(no, HOJE)[0], True)
        self.assertIs(av._item_serie(dict(no, anos=[2025], url="https://betha.cloud/x"), HOJE)[0], False)

    def test_atualidade(self):
        recente = pagina("u", "x", atualizado_em="2026-12-10")
        self.assertIs(av._item_atualidade(recente, HOJE)[0], True)
        velha = pagina("u", "x", datas=["2024-01-01"])
        self.assertIs(av._item_atualidade(velha, HOJE)[0], False)
        self.assertIsNone(av._item_atualidade(pagina("u", "x"), HOJE)[0])


class CriterioTest(unittest.TestCase):
    def test_nao_encontrado(self):
        r = av.avaliar_criterio(criterio("3.1"), coleta_com(), HOJE)
        self.assertEqual(r["status"], "nao_encontrado")
        self.assertEqual(r["nota"], 0.0)

    def test_consulta_completa_atende(self):
        no = pagina("https://e-gov.betha.com.br/transparencia/01/consulta/receitas", "Receitas",
                    atualizado_em="2026-12-15", anos=[2023, 2024, 2025, 2026], filtros=3, exporta=True, registros=120)
        no["url"] = "https://transparencia.betha.cloud/#/abc/consulta/123"
        r = av.avaliar_criterio(criterio("3.1"), coleta_com(no), HOJE)
        self.assertEqual(r["status"], "atende")
        self.assertAlmostEqual(r["nota"], 1.0)
        self.assertEqual(r["cliques"], 2)

    def test_consulta_vazia_nao_atende(self):
        no = pagina("https://x.gov.br/receitas", "Receitas", registros=0)
        r = av.avaliar_criterio(criterio("3.1"), coleta_com(no), HOJE)
        self.assertEqual(r["status"], "nao_atende")
        self.assertIs(r["itens"]["D"][0], False)

    def test_palavra_de_exclusao_descarta_pagina(self):
        no = pagina("https://x.gov.br/renuncia", "Renúncia de receitas")
        r = av.avaliar_criterio(criterio("3.1"), coleta_com(no), HOJE)
        self.assertEqual(r["status"], "nao_encontrado")

    def test_url_marcada_errada_pela_equipe_e_ignorada(self):
        no = pagina("https://x.gov.br/receitas", "Receitas", atualizado_em="2026-12-15")
        col = coleta_com(no)
        col["_urls_erradas"] = {"3.1": {av._canon_url(no["url"])}}
        self.assertEqual(av.avaliar_criterio(criterio("3.1"), col, HOJE)["status"], "nao_encontrado")

    def test_prefere_pagina_com_informacao(self):
        vazia = pagina("https://x.gov.br/receitas-a", "Receitas", registros=0, prof=1)
        cheia = pagina("https://x.gov.br/receitas-b", "Receitas", registros=50, atualizado_em="2026-12-15", prof=3)
        r = av.avaliar_criterio(criterio("3.1"), coleta_com(vazia, cheia), HOJE)
        self.assertEqual(r["evidencia"], cheia["url"])


class AvaliacaoCompletaTest(unittest.TestCase):
    """Fluxo inteiro com um portal fictício: nota, nível e os dois relatórios em HTML."""

    def test_portal_vazio(self):
        res = av.avaliar(coleta_com(), HOJE)
        self.assertGreaterEqual(res["indice"], 0)
        self.assertLess(res["indice"], 30)
        self.assertEqual(res["data"], "2026-12-18")
        self.assertIn("<html", av.gerar_html(res).lower())
        self.assertIn("<html", av.gerar_html_cliente(res).lower())

    def test_mais_paginas_nao_baixa_a_nota(self):
        vazio = av.avaliar(coleta_com(), HOJE)["indice"]
        no = pagina("https://transparencia.betha.cloud/#/abc/consulta/123", "Receitas", atualizado_em="2026-12-15",
                    anos=[2023, 2024, 2025, 2026], filtros=3, exporta=True, registros=120)
        self.assertGreater(av.avaliar(coleta_com(no), HOJE)["indice"], vazio)


class NotaPrevistaTest(unittest.TestCase):
    """Nota prevista com o histórico do órgão e o novo relatório do cliente."""

    def resultados(self):
        return [{"id": "1.1", "status": "atende", "nota": 1.0, "peso_indice": 50.0},
                {"id": "1.2", "status": "nao_encontrado", "nota": 0.0, "peso_indice": 50.0}]

    def test_sem_historico_fica_a_nota_provavel(self):
        fx = {"provavel": 60.0, "min": 50.0, "max": 70.0}
        with mock.patch.object(av, "_historico_orgao", return_value=None):
            self.assertEqual(av._previsao(fx, self.resultados(), {})["provavel"], 60.0)

    def test_combina_com_o_historico(self):
        fx = {"provavel": 60.0, "min": 50.0, "max": 70.0}
        hist = (80.0, {"1.1": "TTTT", "1.2": "FFNF"}, 2026)
        with mock.patch.object(av, "_historico_orgao", return_value=hist):
            r = av._previsao(fx, self.resultados(), {})
        h = 50 * 1.0 * av.TRANSICOES[(True, "contou")] + 50 * av.TRANSICOES[(False, "nao_declarou")]
        esperado = 0.4 * 60 + 0.4 * h + 0.2 * 80
        self.assertAlmostEqual(r["provavel"], round(esperado, 1))
        self.assertAlmostEqual(r["max"] - r["min"], 20.0, places=1)  # a faixa só é deslocada
        self.assertEqual(r["componentes"]["ciclo"], 2026)

    def test_estado_do_ciclo(self):
        self.assertEqual(av._estado_ciclo("TTTT"), "contou")
        self.assertEqual(av._estado_ciclo("TFNF"), "recusado")
        self.assertEqual(av._estado_ciclo("FFNF"), "nao_declarou")
        self.assertEqual(av._estado_ciclo(None), "ausente")

    def test_risco_de_recusa(self):
        res = {"coleta": {"uf": "ZZ", "poder": "rpps"}, "resultados": [
            {"id": "4.2", "texto": "x", "classe": "E", "status": "atende", "nota": 1.0, "peso_indice": 3.0, "etapa": "TFNF"},
            {"id": "4.3", "texto": "y", "classe": "O", "status": "atende", "nota": 1.0, "peso_indice": 2.0, "etapa": "TTTT"}]}
        self.assertEqual([x["id"] for x in av._riscos_tribunal(res)], ["4.2"])

    def test_nome_do_orgao_ignora_titulo_de_pagina(self):
        col = {"poder": "executivo", "cidade": "Resende"}
        self.assertEqual(av._nome_orgao(dict(col, orgao="Home - Prefeitura de Resende")), "Prefeitura Municipal de Resende")
        self.assertEqual(av._nome_orgao(dict(col, orgao="Câmara Municipal de Pinheiral/RJ")), "Câmara Municipal de Pinheiral/RJ")

    def test_relatorio_do_cliente_mostra_nota_prevista(self):
        h = av.gerar_html_cliente(av.avaliar(coleta_com(), HOJE))
        self.assertIn("Nota prevista no PNTP", h)
        self.assertIn("Potencial do portal", h)
        self.assertIn("O que fazer para subir a nota", h)


if __name__ == "__main__":
    unittest.main()


class BuscaNoiteTest(unittest.TestCase):
    """Ajustes de busca medidos na calibração de 19/12/2026."""

    MENU = "inicio municipio governo servicos publicacoes transparencia noticias " * 12  # menu do portal no texto

    def test_consulta_vazia_com_declaracao_do_periodo_atende(self):
        no = pagina("https://x.gov.br/estagiarios", "Estagiários", registros=0,
                    conteudo=self.MENU + "nao ha estagiarios de janeiro de 2020 a dezembro de 2026")
        r = av.avaliar_criterio(criterio("6.4"), coleta_com(no), HOJE)
        self.assertNotEqual(r["status"], "nao_atende")
        self.assertTrue(r["itens"]["D"][0])

    def test_tela_de_filtros_da_betha_nao_e_declaracao(self):
        no = pagina("https://x.gov.br/estagiarios", "Estagiários", registros=0,
                    conteudo=self.MENU + "ainda nao ha filtros por aqui 2026")
        self.assertEqual(av.avaliar_criterio(criterio("6.4"), coleta_com(no), HOJE)["status"], "nao_atende")

    def test_radar_no_cabecalho_do_portal(self):
        no = pagina("https://x.gov.br/portal", "Portal", conteudo="radar da transparencia publica acesso a informacao")
        col = coleta_com(no)
        col.update(site={"url": "https://x.gov.br", "sinais": {}}, portal={"url": "https://x.gov.br/portal", "sinais": {}})
        self.assertEqual(av.avaliar_criterio(criterio("2.9"), col, HOJE)["status"], "atende")

    def test_busca_so_no_portal_atende(self):
        col = coleta_com()
        col.update(site={"url": "https://x.gov.br", "sinais": {}},
                   portal={"url": "https://x.gov.br/portal", "sinais": {"busca": True}})
        self.assertEqual(av.avaliar_criterio(criterio("1.4"), col, HOJE)["status"], "atende")
