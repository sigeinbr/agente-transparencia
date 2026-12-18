"""Testes do servidor (app.py): leitura da fila e nome dos relatórios. Não abre navegador nem servidor."""
import datetime
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

import app  # noqa: E402


class FilaTest(unittest.TestCase):
    def test_ler_lista(self):
        itens = app.ler_lista("Criciúma/SC - Câmara\nPinheiral/RJ\n\nlinha sem uf\nTubarão/SC; RPPS")
        self.assertEqual([(i["municipio"], i["poder"]) for i in itens],
                         [("Criciúma/SC", "camara"), ("Pinheiral/RJ", "executivo"), ("Tubarão/SC", "rpps")])


class NomeRelatorioTest(unittest.TestCase):
    def setUp(self):
        self.pasta = tempfile.mkdtemp()
        self.patch = mock.patch.object(app, "PASTA_REL", self.pasta)
        self.patch.start()
        self.agora = datetime.datetime(2026, 12, 18, 14, 30)

    def tearDown(self):
        self.patch.stop()

    def test_formato(self):
        self.assertEqual(app.nome_relatorio("São José", "SC", "executivo", self.agora),
                         "2026-12-18-1430_sao-jose-sc_executivo")

    def test_nao_sobrescreve(self):
        primeiro = app.nome_relatorio("Pinheiral", "RJ", "camara", self.agora)
        open(os.path.join(self.pasta, primeiro + ".json"), "w").close()
        segundo = app.nome_relatorio("Pinheiral", "RJ", "camara", self.agora)
        self.assertNotEqual(primeiro, segundo)
        # o órgão continua no fim do nome: é por ele que a avaliação anterior é encontrada
        self.assertTrue(segundo.endswith("_pinheiral-rj_camara"))
        self.assertGreater(segundo, primeiro)  # e a ordem dos nomes segue a ordem das avaliações

    def test_ocupado(self):
        self.assertFalse(app.ocupado())
        with mock.patch.dict(app.LOTES, {"x": {"status": "rodando"}}):
            self.assertTrue(app.ocupado())


class ExecutarTest(unittest.TestCase):
    """Fluxo do servidor com um robô falso: grava os relatórios ou registra o erro com o detalhe."""

    def setUp(self):
        self.pasta = tempfile.mkdtemp()
        self.patches = [mock.patch.object(app, "PASTA_REL", self.pasta)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def _rodar(self, robo):
        import avaliacao
        tid = "t1"
        app.TRABALHOS[tid] = {"status": "na fila", "log": []}
        # pos_processar grava no aprendizado do repositório: aqui só marca a versão do cliente
        with mock.patch.object(app, "_modulos", return_value=(avaliacao, robo)), \
                mock.patch.object(avaliacao, "pos_processar", side_effect=lambda res, *a: dict(res, arquivo_cliente="c.html")):
            app.trabalhar(tid, "Cidade Teste", "ZZ", "executivo", None, False)
        return app.TRABALHOS.pop(tid)

    def test_sucesso_grava_relatorios(self):
        robo = mock.Mock()
        robo.Robo.return_value.executar.return_value = {"cidade": "Cidade Teste", "uf": "ZZ", "poder": "executivo", "nos": []}
        job = self._rodar(robo)
        self.assertEqual(job["status"], "pronto", job.get("detalhe"))
        nome = job["relatorio"][:-5]
        for ext in (".html", ".json"):
            self.assertTrue(os.path.exists(os.path.join(self.pasta, nome + ext)))
        self.assertTrue(job["log"][-1].endswith("Pronto! Índice %.1f%% — nível %s." % (job["indice"], job["nivel"])))
        self.assertFalse(app.TRAVA.locked())

    def test_erro_guarda_detalhe_e_solta_a_trava(self):
        robo = mock.Mock()
        robo.Robo.return_value.executar.side_effect = RuntimeError("site fora do ar")
        with mock.patch("builtins.print"):
            job = self._rodar(robo)
        self.assertEqual(job["status"], "erro")
        self.assertEqual(job["erro"], "site fora do ar")
        self.assertIn("RuntimeError", job["detalhe"])
        self.assertFalse(app.TRAVA.locked())


if __name__ == "__main__":
    unittest.main()
