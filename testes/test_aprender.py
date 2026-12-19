"""Rotina de aprendizado (ferramentas/aprender.py): resumo, comparação entre rodadas e novidades."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RAIZ, "app"))
sys.path.insert(0, os.path.join(RAIZ, "ferramentas"))

import aprender  # noqa: E402
import aprendizado  # noqa: E402


def medicao(erro, conc, n=10):
    return {"erro_prevista": erro, "concordancia": conc, "orgaos": n}


class AprenderTest(unittest.TestCase):
    def test_resumo_sem_nomes_de_orgaos(self):
        med = {"concordancia": 0.8, "classes": {"ambos_sim": 3}, "erro_tecnica": 15.0, "notas": [
            {"orgao": "X/RJ camara", "tecnica": 80, "provavel": 60.0, "min": 50.0, "max": 70.0, "oficial": 65.0},
            {"orgao": "Y/RJ camara", "tecnica": 70, "provavel": 50.0, "min": 40.0, "max": 60.0, "oficial": 70.0}]}
        r = aprender.resumo(med)
        self.assertEqual(r["erro_prevista"], 12.5)
        self.assertEqual(r["dentro_da_faixa"], 1)
        self.assertNotIn("X/RJ", str(r))

    def test_comparar_avisa_quando_piora(self):
        _, piorou = aprender.comparar(medicao(9.0, 0.78), medicao(10.0, 0.78))
        self.assertTrue(piorou)
        _, piorou = aprender.comparar(medicao(9.0, 0.78), medicao(8.8, 0.781))
        self.assertFalse(piorou)
        _, piorou = aprender.comparar(medicao(9.0, 0.78), medicao(9.0, 0.77))
        self.assertTrue(piorou)
        linhas, piorou = aprender.comparar(None, medicao(9.0, 0.78))
        self.assertFalse(piorou)

    def test_novidades_conta_so_o_que_veio_depois(self):
        pasta = tempfile.mkdtemp()
        try:
            with mock.patch.object(aprendizado, "PASTA", pasta):
                aprendizado._gravar_evento("correcao", orgao="a-rj_camara", criterio="2.1", veredito="errou")
                tipos, corr = aprender.novidades(None)
                self.assertEqual(tipos, {"correcao": 1})
                self.assertEqual(len(corr), 1)
                tipos, _ = aprender.novidades("2999-01-01 00:00:00")
                self.assertEqual(tipos, {})
        finally:
            shutil.rmtree(pasta, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
