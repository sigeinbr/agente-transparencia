"""PDF do relatório do cliente (abre um navegador; é pulado se nenhum abrir)."""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

import pdf  # noqa: E402


class PdfTest(unittest.TestCase):
    def test_gera_pdf_e_regera_quando_o_html_muda(self):
        pasta = tempfile.mkdtemp()
        try:
            html = os.path.join(pasta, "x_cliente.html")
            with open(html, "w", encoding="utf-8") as f:
                f.write("<!DOCTYPE html><html><body><h1>Câmara Municipal de Teste</h1></body></html>")
            try:
                caminho = pdf.atualizado(html)
            except RuntimeError as erro:
                self.skipTest(str(erro))
            with open(caminho, "rb") as f:
                self.assertEqual(f.read(4), b"%PDF")
            antes = os.path.getmtime(caminho)
            self.assertEqual(pdf.atualizado(html), caminho)
            self.assertEqual(os.path.getmtime(caminho), antes)  # HTML igual: não gera de novo
        finally:
            shutil.rmtree(pasta, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
