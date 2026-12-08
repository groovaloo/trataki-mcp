# diane/tools/icloud_tools.py
"""
iCloud Fotografias (www.icloud.com/photos) — só LEITURA.

REGRAS: login e códigos da Apple SEMPRE manuais do utilizador (nunca se
escrevem passwords/códigos; sem contornar verificações). Nada é apagado,
enviado, partilhado ou editado. O único ficheiro que sai do iCloud é UMA
foto escolhida, para uma pasta local indicada, e só com confirmar=True
(o utilizador tem de ter pedido esse descarregamento). Fotos e nomes de
álbuns pessoais NUNCA vão para o repo: o mapa guarda só estrutura.

Sessão: CDP (ICLOUD_CDP_URL, por omissão http://127.0.0.1:9222) ao browser
onde o utilizador já está autenticado; aba nova, fecha-se só essa. Ritmo
lento. A app Fotografias corre em iframe: procura-se em todas as frames.
"""
from __future__ import annotations

import json
import os
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import iefp_tools as _iefp

MODULO_ID = "icloud"
_CDP = os.getenv("ICLOUD_CDP_URL", "http://127.0.0.1:9222")
_URL = "https://www.icloud.com/photos"
_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="icloud-browser")


def executar_no_browser_thread(fn, *a, **kw):
    return _EXECUTOR.submit(fn, *a, **kw).result()


def _pausa(a=3, b=6):
    time.sleep(random.uniform(a, b))


def _sem_sessao(page) -> bool:
    try:
        txt = " ".join(f.inner_text("body", timeout=3000) for f in page.frames)
    except Exception:
        return True
    return bool(re.search(r"Iniciar sess|Sign in|Introduza o código|Verification code|Código de verifica", txt, re.I))


def _sessao(corpo, user_id, **kw):
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    page = None
    try:
        try:
            ctx = pw.chromium.connect_over_cdp(_CDP, timeout=8000).contexts[0]
        except Exception as e:
            return {"status": "erro", "resumo": f"Sem ligação CDP ({_CDP}): {e}"}
        page = ctx.new_page()
        page.goto(_URL, wait_until="domcontentloaded", timeout=30000)
        _pausa(6, 9)
        if _sem_sessao(page):
            return {"status": "login_necessario", "resumo": (
                "O iCloud pede login/código. Faz tu o login (e o código da Apple) na janela, "
                "até veres as fotografias, e pede para tentar de novo.")}
        return corpo(page, user_id, **kw)
    finally:
        try:
            if page is not None:
                page.close()
        except Exception:
            pass
        try:
            pw.stop()
        except Exception:
            pass


_ITENS_JS = """els => els.map(e => ({
  r: e.getAttribute('role') || e.tagName,
  l: (e.getAttribute('aria-label') || e.getAttribute('alt') || e.innerText || '').trim().split('\\n')[0].slice(0,100)
})).filter(x => x.l)"""


def _frame_fotos(page):
    """A frame da app Fotografias (photos3)."""
    for f in page.frames:
        if "applications/photos" in f.url:
            return f
    return page.main_frame


_ITEM = ".PhotoItemView"


def _abrir_vista(page, album=None):
    f = _frame_fotos(page)
    try:
        f.get_by_text(album or "Recentes", exact=True).first.click(timeout=6000)  # navegação
    except Exception:
        return None
    _pausa(4, 7)
    return f


def _mapear(page, user_id):
    frames = []
    for f in page.frames:
        try:
            frames.append({"url": re.sub(r"[?#].*$", "", f.url)[:120],
                           "botoes": sorted({x["l"] for x in f.eval_on_selector_all("button,[role=button]", _ITENS_JS)})[:60],
                           "navegacao": sorted({x["l"] for x in f.eval_on_selector_all("nav a,[role=tab],[role=treeitem],[role=link]", _ITENS_JS)})[:60]})
        except Exception:
            continue
    # Nomes de álbuns/pessoas podem ser pessoais: guardar só quantidade, não nomes.
    for fr in frames:
        fr["navegacao_total"] = len(fr["navegacao"])
        fr["navegacao"] = [n for n in fr["navegacao"] if n in _ESTRUTURAIS]
    mapa = {"gerado_em": time.strftime("%Y-%m-%d %H:%M:%S"),
            "nota": "Só estrutura; nomes de álbuns pessoais omitidos.", "frames": frames}
    p = _iefp._data_dir() / user_id / "icloud_mapa_site.json"
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(mapa, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"status": "ok", "resumo": f"Mapa do iCloud guardado ({len(frames)} frames).", "mapa_path": str(p)}


_ESTRUTURAIS = {"Biblioteca", "Recentes", "Favoritos", "Pessoas", "Mapa", "Vídeos", "Selfies", "Retratos",
                "Capturas de ecrã", "Apagados recentemente", "Ocultos", "Álbuns", "Todas as fotografias",
                "Library", "Recents", "Favorites", "People", "Videos", "Screenshots", "Recently Deleted"}


def _listar(page, user_id, limite=20, album=None):
    f = _abrir_vista(page, album)
    if f is None:
        return {"status": "erro", "resumo": f"Não encontrei a vista '{album or 'Recentes'}'."}
    for _ in range(2):
        page.mouse.wheel(0, 1500)
        time.sleep(1.5)
    itens = f.eval_on_selector_all(_ITEM, """els => els.map((e,i) => {
      const im = e.querySelector('img');
      return {i, t: (e.getAttribute('aria-label') || e.getAttribute('title') || (im && (im.alt || im.title)) || '').trim().slice(0,100),
              video: !!e.querySelector('[class*=ideo],[class*=uration]')}})""")
    itens = itens[: max(1, min(int(limite), 100))]
    return {"status": "ok", "resumo": f"{len(itens)} itens (índice 0 = primeiro visível; a ordem é a do iCloud).",
            "fotos": [{"indice": x["i"], "descricao": x["t"] or "(sem texto)", "video": x["video"]} for x in itens]}


def _descarregar(page, user_id, indice=0, pasta_destino=None, album=None):
    destino = Path(pasta_destino).expanduser()
    destino.mkdir(parents=True, exist_ok=True)
    f = _abrir_vista(page, album)
    if f is None:
        return {"status": "erro", "resumo": "Não consegui abrir a vista."}
    cel = f.locator(_ITEM)
    if cel.count() <= int(indice):
        return {"status": "erro", "resumo": f"Só há {cel.count()} itens visíveis."}
    cel.nth(int(indice)).click(timeout=8000)  # seleciona (não apaga nem altera)
    _pausa(2, 4)
    botao = f.get_by_role("button", name=re.compile(r"^(Descarregar|Download)", re.I)).first
    with page.expect_download(timeout=90000) as d:
        botao.click(timeout=8000)
    dl = d.value
    alvo = destino / dl.suggested_filename
    dl.save_as(str(alvo))
    return {"status": "ok", "resumo": f"Foto guardada em {alvo} ({alvo.stat().st_size} bytes).", "ficheiro": str(alvo)}


def mapear_icloud(user_id: str = "default") -> dict:
    """Mapeia a estrutura (botões/navegação) do iCloud Fotografias. Só leitura."""
    return _sessao(_mapear, user_id)


def listar_fotos_icloud(limite: int = 20, album: str = None, user_id: str = "default") -> dict:
    """Lista descrições das fotos visíveis (recentes ou de um álbum). Só leitura."""
    return _sessao(_listar, user_id, limite=limite, album=album)


def descarregar_foto_icloud(indice: int, pasta_destino: str, confirmar: bool = False,
                            album: str = None, user_id: str = "default") -> dict:
    """Descarrega UMA foto para pasta_destino. Só com confirmar=True (o utilizador pediu)."""
    if not confirmar:
        return {"status": "confirmacao_necessaria", "resumo": (
            f"Vou descarregar a foto de índice {indice} para {pasta_destino}. "
            "Só avanço se o utilizador o pediu: repete com confirmar=true.")}
    return _sessao(_descarregar, user_id, indice=indice, pasta_destino=pasta_destino, album=album)


def _t(nome, desc, props, req=()):
    return {"type": "function", "function": {"name": nome, "description": desc,
            "parameters": {"type": "object", "properties": props, "required": list(req)}}}


ICLOUD_TOOLS = [
    _t("mapear_icloud", "Mapeia (SÓ LEITURA, devagar) a estrutura do iCloud Fotografias; guarda só estrutura. "
       "Liga por CDP ao browser onde o utilizador já fez login; nunca escreve passwords/códigos.", {}),
    _t("listar_fotos_icloud", "Lista (SÓ LEITURA) as fotos recentes ou de um álbum (descrição + índice).",
       {"limite": {"type": "integer"}, "album": {"type": "string"}}),
    _t("descarregar_foto_icloud", "Descarrega UMA foto escolhida (índice de listar_fotos_icloud) para uma pasta "
       "local. Só quando o utilizador pedir: exige confirmar=true. Não apaga nem altera nada no iCloud.",
       {"indice": {"type": "integer"}, "pasta_destino": {"type": "string"},
        "confirmar": {"type": "boolean"}, "album": {"type": "string"}}, ("indice", "pasta_destino")),
]
ICLOUD_REGISTRY = {"mapear_icloud": mapear_icloud, "listar_fotos_icloud": listar_fotos_icloud,
                   "descarregar_foto_icloud": descarregar_foto_icloud}
