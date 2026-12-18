"""Testes da classificação usada na calibração (ferramentas/calibracao.py)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ferramentas"))

import calibracao  # noqa: E402


class ClasseDisponibilidadeTest(unittest.TestCase):
    def test_classes(self):
        c = calibracao._classe_d
        self.assertEqual(c(True, True, "TTNT"), "ambos_sim")
        self.assertEqual(c(False, False, "FNNF"), "ambos_nao")
        self.assertEqual(c(False, True, "TTNT"), "robo_nao_achou")
        self.assertEqual(c(True, False, "FNNF"), "orgao_nao_declarou")   # órgão respondeu "não"
        self.assertEqual(c(True, False, "NNNF"), "orgao_nao_declarou")   # órgão não respondeu
        self.assertEqual(c(True, False, ""), "orgao_nao_declarou")       # sem etapas na base
        self.assertEqual(c(True, False, "TFNF"), "tribunal_recusou")     # declarou e o Tribunal recusou


if __name__ == "__main__":
    unittest.main()
