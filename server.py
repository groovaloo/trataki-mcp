#!/usr/bin/env python3
"""
Trataki — servidor MCP standalone de automação de portais governamentais
(Segurança Social Direta, Portal das Finanças, IEFP Online, gov.pt).

Corre localmente por stdio (`python3 server.py`). Qualquer cliente MCP
(Diane, Relex, ou outro agente) liga-se a este processo sem importar
nenhum código Python diretamente — a única fronteira é o protocolo MCP.

Cada chamada de tool recebe um `user_id` opcional (default "default"),
que isola sessão de browser, cookies e vault entre utilizadores
diferentes — ver diane/tools/vault.py.
"""
from __future__ import annotations

import asyncio
import json

import mcp.server.stdio
from mcp import types
from mcp.server import NotificationOptions, Server
from mcp.server.models import InitializationOptions

from diane.tools import browser_tools as ss
from diane.tools import financas_tools as fin
from diane.tools import iefp_tools as iefp
from diane.tools import govpt_tools as govpt
from diane.tools import autenticacao_gov_tools as autgov
from diane.tools import sns24_tools as sns24
from diane.tools import passaporte_qualifica_tools as pq
from diane.tools import viaverde_tools as vv
from diane.tools import maispessoas_tools as mp
from diane.tools import bancoportugal_tools as bdp
from diane.tools import treino_tools as treino
from diane.tools import cv_dados_tools as cvd
from diane.tools import linkedin_tools as lki
from diane.tools import icloud_tools as icl
from diane.tools import modulos as mods

# ---------------------------------------------------------------------------
# Módulos à escolha (ver notas privadas): cada módulo declara o
# seu MODULO_ID, os seus schemas e o seu registo nome -> função. Acrescentar
# um módulo novo (IMT, Registo Predial, ...) é só adicionar uma entrada a
# _MODULOS abaixo — nada mais no server.py precisa de mudar.
#
# Cada módulo tem a sua própria thread dedicada (Playwright síncrono só
# suporta um sync_playwright() vivo por thread — dois portais na mesma
# thread rebenta com "Playwright Sync API inside the asyncio loop", visto
# em testes 05-06/08/2026, ver notas privadas). O registo da SS já vem
# pré-embrulhado na sua própria thread de dentro de browser_tools.py
# (histórico); os módulos mais recentes (Finanças, IEFP, gov.pt) usam o
# wrapper genérico abaixo, feito uma vez para todos.
# ---------------------------------------------------------------------------


def _na_thread_do_modulo(executar_no_browser_thread):
    """Devolve um decorador que embrulha fn para correr sempre na thread
    dedicada desse módulo (executar_no_browser_thread é a função própria
    de cada módulo, ex: fin.executar_no_browser_thread)."""
    def _decorador(fn):
        def _wrapped(*args, **kwargs):
            return executar_no_browser_thread(fn, *args, **kwargs)
        _wrapped.__name__ = getattr(fn, "__name__", "fn")
        return _wrapped
    return _decorador


_MODULOS: list[dict] = [
    {
        "id": ss.MODULO_ID,
        "tools": ss.BROWSER_TOOLS,
        "registry": ss.BROWSER_REGISTRY,
    },
    {
        "id": fin.MODULO_ID,
        "tools": fin.FINANCAS_TOOLS,
        "registry": {nome: _na_thread_do_modulo(fin.executar_no_browser_thread)(f)
                     for nome, f in fin.FINANCAS_REGISTRY.items()},
    },
    {
        "id": iefp.MODULO_ID,
        "tools": iefp.IEFP_TOOLS,
        "registry": {nome: _na_thread_do_modulo(iefp.executar_no_browser_thread)(f)
                     for nome, f in iefp.IEFP_REGISTRY.items()},
    },
    {
        "id": govpt.MODULO_ID,
        "tools": govpt.GOVPT_TOOLS,
        "registry": {nome: _na_thread_do_modulo(govpt.executar_no_browser_thread)(f)
                     for nome, f in govpt.GOVPT_REGISTRY.items()},
    },
    {
        "id": autgov.MODULO_ID,
        "tools": autgov.AUTENTICACAO_GOV_TOOLS,
        "registry": {nome: _na_thread_do_modulo(autgov.executar_no_browser_thread)(f)
                     for nome, f in autgov.AUTENTICACAO_GOV_REGISTRY.items()},
    },
    {
        "id": sns24.MODULO_ID,
        "tools": sns24.SNS24_TOOLS,
        "registry": {nome: _na_thread_do_modulo(sns24.executar_no_browser_thread)(f)
                     for nome, f in sns24.SNS24_REGISTRY.items()},
    },
    {
        "id": pq.MODULO_ID,
        "tools": pq.PASSAPORTE_QUALIFICA_TOOLS,
        "registry": {nome: _na_thread_do_modulo(pq.executar_no_browser_thread)(f)
                     for nome, f in pq.PASSAPORTE_QUALIFICA_REGISTRY.items()},
    },
    {
        "id": vv.MODULO_ID,
        "tools": vv.VIAVERDE_TOOLS,
        "registry": {nome: _na_thread_do_modulo(vv.executar_no_browser_thread)(f)
                     for nome, f in vv.VIAVERDE_REGISTRY.items()},
    },
    {
        "id": mp.MODULO_ID,
        "tools": mp.MAISPESSOAS_TOOLS,
        "registry": {nome: _na_thread_do_modulo(mp.executar_no_browser_thread)(f)
                     for nome, f in mp.MAISPESSOAS_REGISTRY.items()},
    },
    {
        "id": bdp.MODULO_ID,
        "tools": bdp.BANCOPORTUGAL_TOOLS,
        "registry": {nome: _na_thread_do_modulo(bdp.executar_no_browser_thread)(f)
                     for nome, f in bdp.BANCOPORTUGAL_REGISTRY.items()},
    },
    {
        # IEFP/Passaporte na thread do IEFP; Europass com thread própria (já embrulhado no módulo).
        "id": cvd.MODULO_ID,
        "tools": cvd.CV_DADOS_TOOLS,
        "registry": cvd.CV_DADOS_REGISTRY,
    },
    {
        "id": lki.MODULO_ID,
        "tools": lki.LINKEDIN_TOOLS,
        "registry": {nome: _na_thread_do_modulo(lki.executar_no_browser_thread)(f)
                     for nome, f in lki.LINKEDIN_REGISTRY.items()},
    },
    {
        "id": icl.MODULO_ID,
        "tools": icl.ICLOUD_TOOLS,
        "registry": {nome: _na_thread_do_modulo(icl.executar_no_browser_thread)(f)
                     for nome, f in icl.ICLOUD_REGISTRY.items()},
    },
    {
        # Sem browser: só ficheiros locais em data/treino/ (revisão p/ fine-tuning).
        "id": treino.MODULO_ID,
        "tools": treino.TREINO_TOOLS,
        "registry": treino.TREINO_REGISTRY,
    },
]

mods.bootstrap_se_necessario([m["id"] for m in _MODULOS])

_ALL_SCHEMAS: list[dict] = [schema for m in _MODULOS for schema in m["tools"]]

_REGISTRY: dict[str, object] = {}
_TOOL_MODULO: dict[str, str] = {}
for _m in _MODULOS:
    _REGISTRY.update(_m["registry"])
    for _nome in _m["registry"]:
        _TOOL_MODULO[_nome] = _m["id"]

_MISSING = set(_REGISTRY) ^ {s["function"]["name"] for s in _ALL_SCHEMAS}
if _MISSING:
    raise RuntimeError(f"Schemas e registo de tools dessincronizados: {_MISSING}")


def _com_user_id(schema: dict) -> dict:
    """Acrescenta o parâmetro user_id (opcional) ao inputSchema de cada tool."""
    params = dict(schema["function"]["parameters"])
    props = dict(params.get("properties", {}))
    props["user_id"] = {
        "type": "string",
        "description": (
            "Identificador do utilizador cuja sessão/cookies/vault deve ser "
            "usada. Omitir usa 'default' (uso de um só utilizador)."
        ),
    }
    params["properties"] = props
    return params


server = Server("trataki")


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name=schema["function"]["name"],
            description=schema["function"]["description"],
            inputSchema=_com_user_id(schema),
        )
        for schema in _ALL_SCHEMAS
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict | None) -> list[types.ContentBlock]:
    fn = _REGISTRY.get(name)
    if fn is None:
        raise ValueError(f"Tool desconhecida: {name}")

    kwargs = dict(arguments or {})
    kwargs.setdefault("user_id", "default")
    user_id = kwargs["user_id"]

    modulo_id = _TOOL_MODULO[name]
    if not mods.tem_acesso(user_id, modulo_id):
        raise PermissionError(
            f"O utilizador '{user_id}' não tem o módulo '{modulo_id}' ativo "
            f"(necessário para a tool '{name}')."
        )

    loop = asyncio.get_running_loop()
    resultado = await loop.run_in_executor(None, lambda: fn(**kwargs))

    return [types.TextContent(type="text", text=json.dumps(resultado, ensure_ascii=False))]


async def _main() -> None:
    # 10/11/2026: browser_tools.py tem dezenas de print() para stdout; num servidor
    # MCP por stdio isso corrompe o canal JSON-RPC (ValidationError "Invalid JSON ...
    # [TRATAKI] Passo ..." e TimeoutError no cliente). Guardamos o stdout REAL só para
    # o MCP e apontamos o resto (fd 1 e sys.stdout) para stderr.
    import io, os, sys
    import anyio
    _fd_mcp = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    _mcp_stdout = anyio.wrap_file(io.TextIOWrapper(os.fdopen(_fd_mcp, "wb"), encoding="utf-8"))
    async with mcp.server.stdio.stdio_server(stdout=_mcp_stdout) as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name="trataki",
                server_version="0.1.0",
                capabilities=server.get_capabilities(
                    notification_options=NotificationOptions(), experimental_capabilities={}
                ),
            ),
        )


if __name__ == "__main__":
    asyncio.run(_main())
