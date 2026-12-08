"""Security rules that live in code, tested without a browser or network.

    python -m unittest discover -s tests
"""
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from diane.tools import modulos, vault, visao_guard  # noqa: E402


class Vault(unittest.TestCase):
    def test_refuses_to_start_without_a_master_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(vault.VaultConfigError):
                vault._chave_mestra()

    def test_cookies_are_encrypted_on_disk_and_read_back(self):
        cookies = [{"name": "sessao", "value": "abc123", "domain": "example.gov.pt"}]
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {"TRATAKI_MASTER_KEY": "chave-de-teste"}):
            p = Path(d) / "u1" / "cookies.enc"
            vault.guardar_cookies_utilizador("u1", p, cookies)
            self.assertNotIn(b"abc123", p.read_bytes())
            self.assertEqual(vault.carregar_cookies_utilizador("u1", p), cookies)

    def test_a_different_key_cannot_read_them(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cookies.enc"
            with mock.patch.dict(os.environ, {"TRATAKI_MASTER_KEY": "chave-a"}):
                vault.guardar_cookies_utilizador("u1", p, [{"x": 1}])
            with mock.patch.dict(os.environ, {"TRATAKI_MASTER_KEY": "chave-b"}):
                self.assertIsNone(vault.carregar_cookies_utilizador("u1", p))


class ModuleAccess(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = mock.patch.object(modulos, "_data_dir", return_value=Path(self.tmp.name))
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_unknown_users_get_nothing(self):
        modulos.bootstrap_se_necessario(["financas", "seguranca_social"])
        self.assertTrue(modulos.tem_acesso("default", "financas"))
        self.assertFalse(modulos.tem_acesso("someone_else", "financas"))

    def test_access_is_per_module(self):
        modulos.definir_modulos_do_utilizador("accountant", ["financas"])
        self.assertTrue(modulos.tem_acesso("accountant", "financas"))
        self.assertFalse(modulos.tem_acesso("accountant", "iefp"))

    def test_bootstrap_never_overwrites(self):
        modulos.definir_modulos_do_utilizador("default", ["iefp"])
        modulos.bootstrap_se_necessario(["financas", "iefp"])
        self.assertEqual(modulos.modulos_do_utilizador("default"), {"iefp"})


class VisionAgentGuard(unittest.TestCase):
    def test_paying_everything_is_always_forbidden(self):
        for texto in ("Pagar totalidade do plano", "PAGAR TOTALIDADE", "Escolher n.º prestações"):
            self.assertTrue(visao_guard.e_proibido_sempre(texto), texto)
        self.assertFalse(visao_guard.e_proibido_sempre("Obter referências para pagamento"))

    def test_forbidden_click_is_rejected_even_if_on_screen(self):
        erro = visao_guard.validar({"accao": "clicar", "texto": "Pagar totalidade do plano"},
                                   ["Pagar totalidade do plano", "Voltar"])
        self.assertIn("PROIBIDO", erro)

    def test_invented_elements_are_rejected(self):
        erro = visao_guard.validar({"accao": "clicar", "texto": "Botão que não existe"},
                                   ["Consultar", "Voltar"])
        self.assertIn("NÃO existe", erro)
        self.assertIsNone(visao_guard.validar({"accao": "clicar", "texto": "consultar"},
                                              ["Consultar", "Voltar"]))


class NoPersonalData(unittest.TestCase):
    """The code is a tool: personal data belongs in data/ (git-ignored), never in the repository."""

    PADROES = {
        "9-digit number (tax, social security or contract number)": re.compile(r"(?<![\d/])\d{9}(?![\d/])"),
        "e-mail address": re.compile(r"[\w.+-]+@(?:gmail|hotmail|outlook|sapo|icloud)\.\w+", re.I),
        "money amount": re.compile(r"\d+,\d{2}\s?€"),
        "home folder path": re.compile(r"/(?:home|Users)/\w+"),
    }

    def test_repository_has_no_personal_data(self):
        achados = []
        for p in RAIZ.rglob("*"):
            if p.suffix not in {".py", ".md", ".txt", ".json", ".yml"} or \
                    {".git", ".venv", "data", "tests"} & set(p.relative_to(RAIZ).parts):
                continue
            texto = p.read_text(encoding="utf-8", errors="ignore")
            for nome, padrao in self.PADROES.items():
                for m in padrao.finditer(texto):
                    achados.append(f"{p.relative_to(RAIZ)}: {nome}: {m.group(0)}")
        self.assertEqual(achados, [])

    def test_data_folder_is_ignored_by_git(self):
        regras = (RAIZ / ".gitignore").read_text().split()
        self.assertIn("data/", regras)
        self.assertIn(".env", regras)


if __name__ == "__main__":
    unittest.main()
