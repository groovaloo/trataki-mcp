"""Teste de segurança: confirma que tudo continua a arrancar depois de uma limpeza.

Trabalha numa cópia temporária do código, sem abrir browser, sem rede e sem
tocar em `data/`, cookies ou vault. Não testa o que as ferramentas fazem nos
portais.

    .venv/bin/python -m unittest discover -s tests
"""
import ast
import builtins
import os
import shutil
import subprocess
import sys
import symtable
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CODIGO = sorted(
    p for p in RAIZ.rglob("*.py")
    if not {".venv", ".git", "data", "__pycache__"} & set(p.relative_to(RAIZ).parts)
)
_DO_MODULO = {"__file__", "__name__", "__doc__", "__package__", "__spec__"}


def _nomes_por_definir(caminho: Path) -> list[str]:
    """Nomes usados no ficheiro que não são importados nem definidos lá."""
    fonte = caminho.read_text(encoding="utf-8")
    topo = symtable.symtable(fonte, str(caminho), "exec")
    definidos = {
        s.get_name() for s in topo.get_symbols()
        if s.is_assigned() or s.is_imported() or s.is_namespace()
    }
    # nomes criados com `global x` dentro de uma função também contam
    definidos |= {
        nome for no in ast.walk(ast.parse(fonte))
        if isinstance(no, ast.Global) for nome in no.names
    }
    conhecidos = definidos | set(dir(builtins)) | _DO_MODULO

    em_falta, por_ver = set(), [topo]
    while por_ver:
        tabela = por_ver.pop()
        por_ver.extend(tabela.get_children())
        for s in tabela.get_symbols():
            usa_global = s.is_global() or tabela is topo
            if s.is_referenced() and usa_global and s.get_name() not in conhecidos:
                em_falta.add(s.get_name())
    return sorted(em_falta)


class Arranque(unittest.TestCase):
    def test_nenhum_nome_por_definir(self):
        for caminho in CODIGO:
            with self.subTest(ficheiro=str(caminho.relative_to(RAIZ))):
                self.assertEqual(_nomes_por_definir(caminho), [])

    def test_modulos_importam_e_servidor_lista_ferramentas(self):
        programa = """
import asyncio, importlib, pkgutil
import diane.tools
for m in pkgutil.iter_modules(diane.tools.__path__):
    importlib.import_module("diane.tools." + m.name)
import server, panel
ferramentas = asyncio.run(server.list_tools())
nomes = [f.name for f in ferramentas]
assert nomes, "o servidor não lista ferramentas"
assert len(nomes) == len(set(nomes)), "há ferramentas com o mesmo nome"
assert set(nomes) == set(server._REGISTRY), "lista e registo diferentes"
print(len(nomes))
"""
        with tempfile.TemporaryDirectory() as pasta:
            copia = Path(pasta) / "trataki"
            shutil.copytree(
                RAIZ, copia,
                ignore=shutil.ignore_patterns(
                    ".git", ".venv", "data", ".env", "__pycache__", "*.bak*"),
            )
            ambiente = {"PATH": os.environ.get("PATH", ""), "HOME": pasta,
                        "PYTHONDONTWRITEBYTECODE": "1"}
            r = subprocess.run(
                [sys.executable, "-c", programa], cwd=copia, env=ambiente,
                capture_output=True, text=True, timeout=120,
            )
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        print(f"\n{r.stdout.strip()} ferramentas MCP", file=sys.stderr)


if __name__ == "__main__":
    unittest.main()
