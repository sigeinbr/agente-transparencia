"""Testes do aprendizado guardado em eventos: várias pessoas ao mesmo tempo, arquivo quebrado e mesma lógica de antes.

Usam pastas temporárias: nada do repositório é alterado.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RAIZ, "app"))

import aprendizado  # noqa: E402

ORGAO = "pinheiral-rj_executivo"


def res_e_coleta(cid="3.1", url="https://x.gov.br/receitas", oficial_atende=True, indice=60.0, oficial=70.0):
    no = {"url": url, "texto_link": "Receitas arrecadadas", "titulo": "Receitas arrecadadas", "registros": 5}
    res = {"indice": indice, "indice_provavel": indice, "oficial": {"indice": oficial},
           "resultados": [{"id": cid, "status": "atende", "evidencia": url,
                           "oficial": {"atende": oficial_atende, "link": url}}]}
    coleta = {"cidade": "Pinheiral", "uf": "RJ", "poder": "executivo", "nos": [no]}
    return res, coleta


def ler(caminho):
    with open(caminho, "rb") as f:
        return f.read()


class NaPasta(unittest.TestCase):
    """Aprendizado numa pasta temporária, que começa vazia ou com uma cópia da base do repositório."""
    copiar_base = False

    def setUp(self):
        self.pasta = tempfile.mkdtemp()
        if self.copiar_base:
            for n in aprendizado.BASE:
                origem = os.path.join(RAIZ, "aprendizado", n + ".json")
                if os.path.exists(origem):
                    shutil.copy(origem, self.pasta)
        self.patch = mock.patch.object(aprendizado, "PASTA", self.pasta)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        shutil.rmtree(self.pasta, ignore_errors=True)

    def arquivos(self):
        return sorted(os.path.relpath(os.path.join(r, a), self.pasta) for r, _, fs in os.walk(self.pasta) for a in fs)


class BaseDoRepositorioTest(NaPasta):
    copiar_base = True

    def test_base_atual_carrega_inteira(self):
        with open(os.path.join(RAIZ, "aprendizado", "memoria.json"), encoding="utf-8") as f:
            memoria = json.load(f)
        est = aprendizado.estado()
        self.assertEqual(est["memoria"], memoria)
        self.assertEqual(len(aprendizado.residuos()), 21)

    def test_base_nunca_e_regravada(self):
        antes = {n: ler(os.path.join(self.pasta, n)) for n in os.listdir(self.pasta)}
        aprendizado.registrar_avaliacao(*res_e_coleta())
        aprendizado.registrar_feedback({"orgao": ORGAO, "criterio": "3.1", "veredito": "acertou",
                                        "url_robo": "https://x.gov.br/receitas"})
        depois = {n: ler(os.path.join(self.pasta, n)) for n in antes}
        self.assertEqual(antes, depois)  # só arquivos novos em eventos/: o Git não tem o que conflitar


class MesmaLogicaTest(NaPasta):
    def test_avaliacao_grava_memoria_observacao_e_residuo(self):
        r = aprendizado.registrar_avaliacao(*res_e_coleta())
        self.assertEqual(r["orgao"], ORGAO)
        self.assertEqual(aprendizado.memoria_orgao(ORGAO)["3.1"]["fonte"], "robo")
        self.assertIn(ORGAO, aprendizado.estado()["observacoes"]["3.1"]["receitas arrecadadas"]["aceitos"])
        self.assertEqual(aprendizado.residuos()[ORGAO]["diferenca"], 10.0)

    def test_robo_nao_sobrescreve_link_da_equipe(self):
        aprendizado.registrar_feedback({"orgao": ORGAO, "criterio": "3.1", "veredito": "errou",
                                        "link": "https://x.gov.br/certo"})
        aprendizado.registrar_avaliacao(*res_e_coleta(url="https://x.gov.br/outra"))
        m = aprendizado.memoria_orgao(ORGAO)["3.1"]
        self.assertEqual((m["url"], m["fonte"]), ("https://x.gov.br/certo", "equipe"))

    def test_errou_tira_da_memoria_e_marca_url_errada(self):
        aprendizado.registrar_avaliacao(*res_e_coleta())
        aprendizado.registrar_feedback({"orgao": ORGAO, "criterio": "3.1", "veredito": "errou",
                                        "url_robo": "https://x.gov.br/receitas"})
        self.assertNotIn("3.1", aprendizado.memoria_orgao(ORGAO))
        self.assertEqual(aprendizado.urls_erradas(ORGAO), {"3.1": {"x.gov.br/receitas"}})

    def test_regra_aprovada_e_desfeita(self):
        obs = {"3.1": {"arrecadacao municipal": {"aceitos": ["a", "b", "c", "d", "e"], "recusados": []}}}
        with open(os.path.join(self.pasta, "observacoes.json"), "w", encoding="utf-8") as f:
            json.dump(obs, f)
        crit = [{"id": "3.1", "texto": "Receitas", "palavras": ["receita"], "excluir": []}]
        ident = "3.1|palavras|arrecadacao municipal"
        self.assertEqual(aprendizado.decidir({"acao": "aprovar", "id": ident}, crit), {"ok": True})
        self.assertEqual(aprendizado.regras_aprovadas(), {"3.1": {"palavras": ["arrecadacao municipal"]}})
        self.assertEqual(aprendizado.propostas(crit), [])
        self.assertEqual(aprendizado.decidir({"acao": "desfazer", "id": ident}, crit), {"ok": True})
        self.assertEqual(aprendizado.regras_aprovadas(), {"3.1": {"palavras": []}})


class ArquivoQuebradoTest(NaPasta):
    def test_conflito_do_git_para_com_aviso_e_nao_apaga_nada(self):
        quebrado = '{\n<<<<<<< HEAD\n "a-sc_executivo": {}\n=======\n "b-sc_executivo": {}\n>>>>>>> origin/main\n}\n'
        caminho = os.path.join(self.pasta, "memoria.json")
        with open(caminho, "w", encoding="utf-8") as f:
            f.write(quebrado)
        with self.assertRaises(aprendizado.AprendizadoCorrompido) as ctx:
            aprendizado.registrar_avaliacao(*res_e_coleta())
        self.assertIn("conflito do Git", str(ctx.exception))
        with self.assertRaises(aprendizado.AprendizadoCorrompido):
            aprendizado.registrar_feedback({"orgao": ORGAO, "criterio": "3.1", "veredito": "acertou"})
        with open(caminho, encoding="utf-8") as f:
            self.assertEqual(f.read(), quebrado)  # o arquivo ficou como estava
        self.assertEqual(self.arquivos(), ["memoria.json"])  # e nenhum evento foi gravado

    def test_evento_quebrado_tambem_para(self):
        aprendizado.registrar_avaliacao(*res_e_coleta())
        ev = [a for a in self.arquivos() if a.startswith("eventos")][0]
        with open(os.path.join(self.pasta, ev), "w", encoding="utf-8") as f:
            f.write("{meio arquivo")
        with self.assertRaises(aprendizado.AprendizadoCorrompido):
            aprendizado.memoria_orgao(ORGAO)


def git(pasta, *args):
    r = subprocess.run(["git", "-C", pasta, "-c", "user.name=teste", "-c", "user.email=teste@exemplo",
                        "-c", "core.autocrlf=false"] + list(args), capture_output=True, text=True)
    if r.returncode:
        raise AssertionError("git %s falhou:\n%s%s" % (" ".join(args), r.stdout, r.stderr))
    return r.stdout


@unittest.skipUnless(shutil.which("git"), "git não instalado")
class DuasPessoasComGitTest(unittest.TestCase):
    """Duas pessoas, cada uma no seu clone, aprendem ao mesmo tempo e enviam ao Git: tudo se junta sem conflito."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        servidor, ana = os.path.join(self.tmp, "servidor.git"), os.path.join(self.tmp, "ana")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", servidor], check=True)
        subprocess.run(["git", "clone", "-q", servidor, ana], check=True, capture_output=True)
        os.makedirs(os.path.join(ana, "aprendizado"))
        for n in aprendizado.BASE:
            origem = os.path.join(RAIZ, "aprendizado", n + ".json")
            if os.path.exists(origem):
                shutil.copy(origem, os.path.join(ana, "aprendizado"))
        git(ana, "add", "-A")
        git(ana, "commit", "-q", "-m", "base")
        git(ana, "push", "-q", "origin", "HEAD:main")
        bia = os.path.join(self.tmp, "bia")
        subprocess.run(["git", "clone", "-q", servidor, bia], check=True, capture_output=True)
        self.ana, self.bia = ana, bia

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def aprender(self, clone, acao):
        with mock.patch.object(aprendizado, "PASTA", os.path.join(clone, "aprendizado")):
            acao()

    def test_sem_conflito_e_sem_perda(self):
        # as duas avaliam órgãos diferentes e corrigem o MESMO critério do mesmo órgão, ao mesmo tempo
        self.aprender(self.ana, lambda: (
            aprendizado.registrar_avaliacao(*res_e_coleta(url="https://x.gov.br/a")),
            aprendizado.registrar_feedback({"orgao": "cidade-a-sc_executivo", "criterio": "6.1", "veredito": "errou",
                                            "link": "https://a.sc.gov.br/servidores"})))
        self.aprender(self.bia, lambda: (
            aprendizado.registrar_avaliacao(*res_e_coleta(cid="4.2", url="https://x.gov.br/b")),
            aprendizado.registrar_feedback({"orgao": "cidade-a-sc_executivo", "criterio": "6.1", "veredito": "errou",
                                            "link": "https://a.sc.gov.br/pessoal"})))
        for clone, nome in ((self.ana, "ana"), (self.bia, "bia")):
            git(clone, "add", "-A")
            git(clone, "commit", "-q", "-m", "aprendizado da " + nome)
        git(self.ana, "push", "-q", "origin", "HEAD:main")
        git(self.bia, "pull", "-q", "--no-rebase", "origin", "main")  # sem conflito, senão git() falha
        git(self.bia, "push", "-q", "origin", "HEAD:main")
        git(self.ana, "pull", "-q", "--no-rebase", "origin", "main")

        for clone in (self.ana, self.bia):
            with mock.patch.object(aprendizado, "PASTA", os.path.join(clone, "aprendizado")):
                mem = aprendizado.memoria_orgao(ORGAO)
                self.assertTrue(set(mem) >= {"3.1", "4.2"})  # as duas avaliações estão lá
                corr = [c for c in aprendizado.estado()["correcoes"] if c["orgao"] == "cidade-a-sc_executivo"]
                self.assertEqual(len(corr), 2)  # as duas correções foram guardadas
                # no mesmo ponto vale a mais recente (a da Bia), igual nos dois computadores
                self.assertEqual(aprendizado.memoria_orgao("cidade-a-sc_executivo")["6.1"]["url"],
                                 "https://a.sc.gov.br/pessoal")


if __name__ == "__main__":
    unittest.main()


class FaixaPorNotaTecnicaTest(NaPasta):
    """A faixa provável usa os órgãos com nota técnica parecida, sem o próprio órgão."""

    def gravar(self, residuos):
        aprendizado._gravar_evento("recalibracao", residuos=residuos)

    def test_recalibracao_guarda_tecnica(self):
        self.gravar({"a-rj_camara": {"diferenca": -5.0, "tecnica": 70.0}})
        self.assertEqual(aprendizado.residuos()["a-rj_camara"]["tecnica"], 70.0)

    def test_avaliacao_depois_da_recalibracao_vale(self):
        self.gravar({ORGAO: {"diferenca": -5.0, "tecnica": 70.0}})
        res, col = res_e_coleta(indice=60.0, oficial=70.0)
        aprendizado.registrar_avaliacao(res, col)
        self.assertEqual(aprendizado.residuos()[ORGAO], {"diferenca": 10.0, "tecnica": 60.0,
                                                         "data": aprendizado.residuos()[ORGAO]["data"], "base": "provavel"})

    def test_faixa_usa_orgaos_parecidos(self):
        import avaliacao
        altos = {"alto%d-rj_executivo" % i: {"diferenca": 6.0, "tecnica": 90.0} for i in range(8)}
        medios = {"medio%d-rj_executivo" % i: {"diferenca": -10.0, "tecnica": 70.0} for i in range(8)}
        self.gravar(dict(altos, **medios))
        self.assertEqual(avaliacao._faixa(80.0, 92.0)["provavel"], 86.0)
        self.assertEqual(avaliacao._faixa(60.0, 70.0)["provavel"], 50.0)
        self.assertEqual(avaliacao._faixa(80.0, 92.0)["faixa_tecnica"], (85, 100))
        fx = avaliacao._faixa(80.0, 92.0)  # a largura vem de todos os órgãos (de -10 a +6): 16 pontos
        self.assertAlmostEqual(fx["max"] - fx["min"], 16.0)
        # nota técnica sem órgãos suficientes na faixa (75 a 85): usa todos
        self.assertIsNone(avaliacao._faixa(80.0, 80.0)["faixa_tecnica"])
        # sem o próprio órgão, a faixa alta fica com 7 órgãos: volta para todos
        self.assertIsNone(avaliacao._faixa(80.0, 92.0, "alto0-rj_executivo")["faixa_tecnica"])
