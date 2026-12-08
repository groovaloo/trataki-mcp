"""
Controlo de acesso por módulo — a peça que falta para o modelo de venda
"módulos à escolha" (ver notas privadas) ser real em código,
não só um documento de negócio.

Sem isto, server.py expunha TODAS as tools a QUALQUER user_id, sem exceção
— tornava impossível vender só Segurança Social + Finanças a um
contabilista e negar-lhe o IEFP. Corrigido em 06/08/2026 (Fase 1.5 do
plano de migração).

Cada tool module (browser_tools.py, financas_tools.py, ...) declara um
MODULO_ID. server.py monta o catálogo de tools a partir desses módulos e,
antes de executar qualquer tool, verifica aqui se o `user_id` que fez o
pedido tem esse módulo ativo.

Nota deliberada sobre `list_tools()` do MCP: o protocolo não passa
`user_id` nesse pedido (é descoberta de capacidades da ligação, não uma
chamada por utilizador) — por isso o catálogo devolvido por list_tools()
mostra sempre TODAS as tools de todos os módulos instalados, independente
de quem vai chamar. A imposição real acontece em call_tool(), quando o
user_id é conhecido. Um front-end (panel.py e sucessores) deve esconder
da UI os módulos que o utilizador não tem, mas isso é UX, não segurança —
a segurança real está aqui.
"""
from __future__ import annotations

import json
from pathlib import Path


def _data_dir() -> Path:
    root = Path(__file__).resolve().parent.parent.parent
    d = root / "data"
    d.mkdir(exist_ok=True)
    return d


def _entitlements_path() -> Path:
    return _data_dir() / "entitlements.json"


def bootstrap_se_necessario(todos_os_modulos: list[str]) -> None:
    """
    Se ainda não existir ficheiro de entitlements, cria um que dá ao
    utilizador 'default' (o utilizador local, em desenvolvimento) acesso
    a todos os módulos instalados. Nunca sobrescreve um ficheiro existente
    — só arranca vazio na primeira vez.
    """
    caminho = _entitlements_path()
    if caminho.exists():
        return
    dados = {"default": list(todos_os_modulos)}
    caminho.write_text(json.dumps(dados, ensure_ascii=False, indent=2))


def _carregar() -> dict[str, list[str]]:
    caminho = _entitlements_path()
    if not caminho.exists():
        return {}
    try:
        return json.loads(caminho.read_text())
    except (json.JSONDecodeError, OSError):
        return {}


def modulos_do_utilizador(user_id: str) -> set[str]:
    """
    Módulos que este user_id tem ativos. Um user_id desconhecido do
    ficheiro de entitlements não tem NENHUM módulo — negar por omissão,
    nunca conceder por omissão (ver docs/REGRAS_SEGURANCA.md, mesmo
    espírito das outras regras deste repositório).
    """
    return set(_carregar().get(user_id, []))


def tem_acesso(user_id: str, modulo_id: str) -> bool:
    return modulo_id in modulos_do_utilizador(user_id)


def definir_modulos_do_utilizador(user_id: str, modulos: list[str]) -> None:
    """Define explicitamente os módulos de um user_id (substitui a lista)."""
    dados = _carregar()
    dados[user_id] = list(modulos)
    _entitlements_path().write_text(json.dumps(dados, ensure_ascii=False, indent=2))
