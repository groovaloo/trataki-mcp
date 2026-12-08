# diane/tools/bancoportugal_tools.py
"""
Banco de Portugal — Portal do Cliente Bancário e Central de Responsabilidades
de Crédito (CRC). Mapeado ao vivo a 03/12/2026 — ver notas privadas.

Só leitura. A tool principal, `obter_mapa_crc`, pede o mapa de responsabilidades
de crédito do próprio utilizador (formulário 227 do bportugal.pt), lê o texto do
PDF e APAGA o PDF logo a seguir (o site recomenda-o: tem o NIF).

Corre na thread e no browser do módulo Finanças (financas_tools._garantir_browser_leve),
mas NÃO força o login das Finanças: o Banco de Portugal tem o seu próprio login
(credenciais das Finanças + dois fatores). O estado do Banco de Portugal fica em
data/<user>/bancoportugal_estado.json (fora do git).

REGRAS:
- Aceitar as "condições de acesso" da CRC é um ato do utilizador: a tool só o
  faz se for chamada com aceito_condicoes=True, que o agente só pode pôr depois
  de o utilizador o dizer explicitamente.
- O login (Finanças / Chave Móvel) é SEMPRE do utilizador; nenhuma tool o preenche.
- Cloudflare: o portal pode mostrar uma verificação de "humano". Nunca se
  contorna; devolve-se erro a pedir ao utilizador que a passe no browser.
- Nunca contactar credores, nunca pagar nada a cobradores; só ler o mapa.

Estado (03/12/2026): site mapeado à mão no Chrome e fluxo do PDF confirmado;
a tool ainda NÃO foi testada ponta a ponta no Playwright do Trataki.
"""
from __future__ import annotations
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from diane.tools import financas_tools as fin

MODULO_ID = "bancoportugal"

executar_no_browser_thread = fin.executar_no_browser_thread

_PORTAL = "https://clientebancario.bportugal.pt"
_DESTINOS = {
    "inicio": _PORTAL + "/pt-pt",
    "responsabilidades_credito": _PORTAL + "/pt-pt/responsabilidades-de-credito",
    "formulario_crc": "https://www.bportugal.pt/area-cidadao/formulario/227",
}


def _estado_path(user_id: str) -> Path:
    d = fin._data_dir() / user_id
    d.mkdir(parents=True, exist_ok=True)
    return d / "bancoportugal_estado.json"


def _pagina(user_id: str):
    """Browser SEM forçar login nas Finanças (o Banco de Portugal pede o seu
    próprio login, com dois fatores — visto a 03/12/2026). Repõe os cookies
    guardados do Banco de Portugal, se existirem."""
    page = fin._garantir_browser_leve(user_id)
    try:
        caminho = _estado_path(user_id)
        if caminho.exists():
            page.context.add_cookies(json.loads(caminho.read_text()).get("cookies", []))
    except Exception as e:
        print(f"[TRATAKI] aviso: não repus os cookies do Banco de Portugal: {e}", flush=True)
    return page


def _guardar_estado(user_id: str, page) -> None:
    """data/ está fora do git — nunca enviar este ficheiro."""
    try:
        page.context.storage_state(path=str(_estado_path(user_id)))
        _estado_path(user_id).chmod(0o600)
    except Exception as e:
        print(f"[TRATAKI] aviso: não guardei o estado do Banco de Portugal: {e}", flush=True)


def _bloqueado_cloudflare(page) -> bool:
    try:
        return "Um momento" in (page.title() or "") or "ligação é segura" in page.inner_text("body", timeout=3000)[:400]
    except Exception:
        return False


def abrir_bancoportugal(destino: str = "inicio", user_id: str = "default") -> dict:
    url = _DESTINOS.get(destino)
    if not url:
        return {"status": "erro", "resumo": f"Destino desconhecido: {destino}. Disponíveis: {list(_DESTINOS)}"}
    try:
        page = _pagina(user_id)
        page.goto(url, timeout=20000)
        time.sleep(1)
        if _bloqueado_cloudflare(page):
            return {"status": "erro", "resumo": "O Banco de Portugal mostrou a verificação de segurança (Cloudflare). Passa-a no browser e repete."}
        return {"status": "ok", "url": page.url, "titulo": page.title()}
    except Exception as e:
        return {"status": "erro", "resumo": str(e)[:300]}


def ler_pagina_bancoportugal(user_id: str = "default") -> dict:
    """Texto visível da página atual (sem visão)."""
    try:
        page = _pagina(user_id)
        texto = page.inner_text("body", timeout=8000)[:4000]
        return {"status": "ok", "url": page.url, "texto": texto}
    except Exception as e:
        return {"status": "erro", "resumo": str(e)[:300]}


def _mascarar_nif(texto: str) -> str:
    return re.sub(r"(Nº de Identificação:\s*)(\d{3})\d{4}(\d{2})", r"\1\2****\3", texto)


def obter_mapa_crc(aceito_condicoes: bool = False, mes: str = None, ano: str = None,
                   espera_s: int = 600, user_id: str = "default") -> dict:
    """Pede o mapa da Central de Responsabilidades de Crédito, lê o texto do PDF
    (pdftotext) e apaga o PDF. Devolve sem_responsabilidades (True/False) e o
    texto com o NIF mascarado. mes/ano: mês de referência (por omissão o que o
    site traz, o último disponível, normalmente o mês anterior)."""
    if not aceito_condicoes:
        return {"status": "erro", "resumo": "Falta a confirmação do utilizador: aceitar as condições de acesso à CRC é um ato dele. Pergunta-lhe e repete com aceito_condicoes=True."}
    if not shutil.which("pdftotext"):
        return {"status": "erro", "resumo": "Falta o pdftotext (pacote poppler-utils)."}
    pasta = fin._data_dir() / user_id / "crc_tmp"
    pasta.mkdir(parents=True, exist_ok=True)
    pdf = pasta / "Mapa_CRC.pdf"
    try:
        page = _pagina(user_id)
        page.goto(_DESTINOS["formulario_crc"], timeout=20000)
        time.sleep(1)
        if _bloqueado_cloudflare(page):
            return {"status": "erro", "resumo": "O Banco de Portugal mostrou a verificação de segurança (Cloudflare). Passa-a no browser e repete."}
        if ano:
            page.select_option("#edit-year", str(ano))
        if mes:
            page.select_option("#edit-month", str(mes).zfill(2) if str(mes).isdigit() else str(mes))
        if not page.is_checked("#edit-agree"):
            page.check("#edit-agree")
        print("[TRATAKI] 🏦 Pedido do mapa CRC feito. Se pedir autenticação nas Finanças, "
              "o utilizador autentica-se no browser (nunca automatizado).", flush=True)
        fin._le.trazer_para_frente(page)
        with page.context.expect_event("download", timeout=espera_s * 1000) as dl:
            page.click("#edit-submit")
        dl.value.save_as(str(pdf))
        _guardar_estado(user_id, page)
        texto = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True,
                               text=True, timeout=30).stdout
        pdf.unlink(missing_ok=True)
        if not texto.strip():
            return {"status": "erro", "resumo": "O PDF veio sem texto legível."}
        sem = "Sem responsabilidades registadas" in texto
        ref = re.search(r"referentes a ([^\n]+?)\s{2,}|referentes a ([^\n]+)", texto)
        referencia = (ref.group(1) or ref.group(2)).strip() if ref else None
        return {"status": "ok", "sem_responsabilidades": sem, "referencia": referencia,
                "texto": _mascarar_nif(texto)[:6000],
                "resumo": ("Sem responsabilidades registadas" if sem else "Há responsabilidades registadas: ler o texto")
                          + (f" (referentes a {referencia})." if referencia else "."),
                "nota": "O PDF foi apagado. A CRC é mensal: não cobre ainda o mês corrente."}
    except Exception as e:
        pdf.unlink(missing_ok=True)
        return {"status": "erro", "resumo": f"Mapa CRC não obtido: {str(e)[:300]}",
                "paginas": _diagnostico(user_id)}


def _diagnostico(user_id: str) -> list:
    """URL e início do texto de cada separador aberto, para perceber onde parou
    (ex.: erro depois da autenticação). Só local; não guarda nada."""
    out = []
    try:
        ctx = fin._session(user_id)["context"]
        for p in (ctx.pages if ctx else []):
            try:
                out.append({"url": p.url, "titulo": p.title(),
                            "texto": _mascarar_nif(p.inner_text("body", timeout=3000))[:800]})
            except Exception as e2:
                out.append({"url": getattr(p, "url", "?"), "erro": str(e2)[:120]})
    except Exception:
        pass
    return out


def fechar_bancoportugal(user_id: str = "default") -> dict:
    return fin.fechar_portal_financas(user_id)


BANCOPORTUGAL_TOOLS = [
    {"type": "function", "function": {
        "name": "abrir_bancoportugal",
        "description": "Abre uma página pública do Banco de Portugal (Portal do Cliente Bancário, responsabilidades de crédito, formulário da CRC). Só leitura.",
        "parameters": {"type": "object", "properties": {"destino": {"type": "string", "enum": list(_DESTINOS)}}}}},
    {"type": "function", "function": {
        "name": "ler_pagina_bancoportugal",
        "description": "Devolve o texto visível da página atual do Banco de Portugal (sem visão).",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "obter_mapa_crc",
        "description": (
            "Pede o mapa de responsabilidades de crédito (Central de Responsabilidades de Crédito, "
            "Banco de Portugal) do utilizador, lê o PDF e apaga-o. Diz se há dívidas registadas. "
            "Só leitura. O UTILIZADOR faz o login nas Finanças e deve ter dito que aceita as "
            "condições de acesso (aceito_condicoes=True só depois disso). A CRC é mensal: não "
            "mostra ainda o mês corrente."),
        "parameters": {"type": "object", "properties": {
            "aceito_condicoes": {"type": "boolean", "description": "True só se o utilizador aceitou explicitamente as condições de acesso à CRC."},
            "mes": {"type": "string", "description": "Mês de referência (ex. 10), por omissão o do site."},
            "ano": {"type": "string", "description": "Ano de referência (ex. 2026), por omissão o do site."},
            "espera_s": {"type": "integer", "description": "Segundos a esperar pelo login do utilizador (por omissão 600)."}},
            "required": ["aceito_condicoes"]}}},
    {"type": "function", "function": {
        "name": "fechar_bancoportugal",
        "description": "Fecha a sessão de browser partilhada com as Finanças.",
        "parameters": {"type": "object", "properties": {}}}},
]

BANCOPORTUGAL_REGISTRY: dict[str, object] = {
    "abrir_bancoportugal": abrir_bancoportugal,
    "ler_pagina_bancoportugal": ler_pagina_bancoportugal,
    "obter_mapa_crc": obter_mapa_crc,
    "fechar_bancoportugal": fechar_bancoportugal,
}
