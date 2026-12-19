"""PDF do relatório do cliente, gerado pelo mesmo navegador que o robô usa (Edge, Chrome ou o interno do Playwright)."""
import os
import pathlib
import threading

_TRAVA = threading.Lock()  # um PDF por vez: cada um abre um navegador


def gerar(caminho_html, caminho_pdf=None):
    """Converte o HTML em PDF (A4, com as cores). Devolve o caminho do PDF; levanta erro se nenhum navegador abrir."""
    from playwright.sync_api import sync_playwright
    import robo
    caminho_pdf = caminho_pdf or os.path.splitext(caminho_html)[0] + ".pdf"
    tmp = caminho_pdf + ".tmp"
    with _TRAVA, sync_playwright() as p:
        nav, erro = None, None
        for canal in robo.CONFIG["navegadores"]:
            try:
                nav = p.chromium.launch(channel=canal, headless=True) if canal else p.chromium.launch(headless=True)
                break
            except Exception as e:
                erro = e
        if nav is None:
            raise RuntimeError("Nenhum navegador abriu para gerar o PDF (Edge, Chrome ou o interno). "
                               "Rode o 1-instalar.bat de novo. Detalhe: %s" % erro)
        try:
            pg = nav.new_page()
            pg.goto(pathlib.Path(os.path.abspath(caminho_html)).as_uri(), wait_until="load")
            pg.emulate_media(media="print")
            pg.pdf(path=tmp, format="A4", print_background=True,
                   margin={"top": "12mm", "bottom": "14mm", "left": "10mm", "right": "10mm"},
                   display_header_footer=True, header_template="<span></span>",
                   footer_template="<div style='font-size:8px;color:#888;width:100%;text-align:center'>"
                                   "página <span class='pageNumber'></span> de <span class='totalPages'></span></div>")
        finally:
            nav.close()
    os.replace(tmp, caminho_pdf)
    return caminho_pdf


def atualizado(caminho_html, caminho_pdf=None):
    """Gera o PDF só se ele não existe ou é mais antigo que o HTML."""
    caminho_pdf = caminho_pdf or os.path.splitext(caminho_html)[0] + ".pdf"
    if not os.path.exists(caminho_pdf) or os.path.getmtime(caminho_pdf) < os.path.getmtime(caminho_html):
        gerar(caminho_html, caminho_pdf)
    return caminho_pdf
