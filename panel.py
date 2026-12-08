#!/usr/bin/env python3
"""
Painel local de teste/uso do Trataki — corre em localhost, liga-se ao
server.py por MCP (o mesmo protocolo que qualquer outro cliente usaria) e
deixa chamar qualquer tool a partir do browser, sem escrever scripts
Python para cada teste.

Isto NÃO substitui o server.py (que é a interface real, para agentes) —
é só uma ferramenta de desenvolvimento/depuração por cima dele.
"""
from __future__ import annotations

import os
from contextlib import AsyncExitStack

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from pydantic import BaseModel

app = FastAPI(title="Trataki — Painel de teste")

_stack: AsyncExitStack | None = None
_session: ClientSession | None = None


@app.on_event("startup")
async def _iniciar_sessao_mcp() -> None:
    global _stack, _session
    _stack = AsyncExitStack()
    params = StdioServerParameters(
        command="python3",
        args=["server.py"],
        env={"TRATAKI_MASTER_KEY": os.environ.get("TRATAKI_MASTER_KEY", "")},
    )
    read, write = await _stack.enter_async_context(stdio_client(params))
    _session = await _stack.enter_async_context(ClientSession(read, write))
    await _session.initialize()


@app.on_event("shutdown")
async def _fechar_sessao_mcp() -> None:
    if _stack is not None:
        await _stack.aclose()


@app.get("/api/tools")
async def listar_tools() -> JSONResponse:
    resp = await _session.list_tools()
    return JSONResponse([
        {"name": t.name, "description": t.description, "inputSchema": t.inputSchema}
        for t in resp.tools
    ])


class ChamadaTool(BaseModel):
    nome: str
    argumentos: dict


@app.post("/api/call")
async def chamar_tool(chamada: ChamadaTool) -> JSONResponse:
    resp = await _session.call_tool(chamada.nome, chamada.argumentos)
    textos = [c.text for c in resp.content if hasattr(c, "text")]
    return JSONResponse({"resultado": textos})


@app.get("/", response_class=HTMLResponse)
async def home() -> str:
    return _HTML


_HTML = """
<!DOCTYPE html>
<html lang="pt">
<head>
<meta charset="utf-8">
<title>Trataki — Painel de teste</title>
<style>
  body { font-family: -apple-system, sans-serif; max-width: 900px; margin: 2rem auto; padding: 0 1rem; }
  h1 { font-size: 1.4rem; }
  select, textarea, input, button { font: inherit; width: 100%; box-sizing: border-box; margin: .3rem 0; }
  textarea { height: 8rem; font-family: monospace; }
  button { cursor: pointer; padding: .6rem; background: #222; color: #fff; border: none; border-radius: 6px; }
  pre { background: #f4f4f4; padding: 1rem; overflow-x: auto; white-space: pre-wrap; border-radius: 6px; }
  .desc { color: #555; font-size: .9rem; margin: .3rem 0 1rem; }
</style>
</head>
<body>
  <h1>Trataki — Painel de teste</h1>
  <p class="desc">Chama qualquer tool do servidor MCP diretamente do browser. Ferramenta de desenvolvimento, não a interface final.</p>

  <label>Tool</label>
  <select id="tool"></select>
  <div id="desc" class="desc"></div>

  <label>Argumentos (JSON)</label>
  <textarea id="args">{"user_id": "default"}</textarea>

  <button onclick="chamar()">Chamar</button>

  <h3>Resultado</h3>
  <pre id="resultado">(ainda sem chamadas)</pre>

<script>
let tools = [];

async function carregar() {
  const r = await fetch('/api/tools');
  tools = await r.json();
  const sel = document.getElementById('tool');
  sel.innerHTML = tools.map(t => `<option value="${t.name}">${t.name}</option>`).join('');
  mostrarDescricao();
}

function mostrarDescricao() {
  const nome = document.getElementById('tool').value;
  const t = tools.find(t => t.name === nome);
  document.getElementById('desc').textContent = t ? t.description : '';
}

document.addEventListener('DOMContentLoaded', () => {
  carregar();
  document.getElementById('tool').addEventListener('change', mostrarDescricao);
});

async function chamar() {
  const nome = document.getElementById('tool').value;
  let argumentos;
  try {
    argumentos = JSON.parse(document.getElementById('args').value);
  } catch (e) {
    document.getElementById('resultado').textContent = 'JSON inválido: ' + e;
    return;
  }
  document.getElementById('resultado').textContent = 'A chamar ' + nome + '...';
  const r = await fetch('/api/call', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({nome, argumentos}),
  });
  const data = await r.json();
  document.getElementById('resultado').textContent = JSON.stringify(data, null, 2);
}
</script>
</body>
</html>
"""


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8766)
