# diane/tools/linkedin_tools.py
"""
LinkedIn — só LEITURA (mapa da estrutura do site + texto do perfil).

REGRAS: login SEMPRE manual do utilizador (nunca se escrevem passwords,
códigos nem se contornam captchas/verificações). Nada é editado, publicado,
enviado, aceite nem apagado: só se navega por URL e lê texto/links.
Ritmo lento (pausas de 4–8 s) — o LinkedIn (como o IEFP) bloqueia pedidos
seguidos. Se aparecer login/checkpoint/captcha, a tool pára e avisa.

Sessão: liga-se por CDP a um Chromium já aberto e autenticado pelo utilizador
(LINKEDIN_CDP_URL, por omissão http://127.0.0.1:9222), numa aba NOVA do mesmo
contexto; nunca fecha o browser nem mexe nas outras abas. O texto do perfil
vai ENCRIPTADO para o vault (fonte `linkedin_perfil`, ler com ler_dados_cv);
o mapa guarda só estrutura/links, sem dados pessoais.
"""
from __future__ import annotations

import json
import os
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor

from diane.tools import login_espera as _le  # noqa: F401  (reservado)
from . import cv_dados_tools as _cv
from . import iefp_tools as _iefp

MODULO_ID = "linkedin"
_CDP = os.getenv("LINKEDIN_CDP_URL", "http://127.0.0.1:9222")
_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="linkedin-browser")

_BASE = "https://www.linkedin.com"
# (nome, caminho) — "/in/me/" redireciona para o perfil do próprio.
_SECCOES_PERFIL = [
    ("perfil", "/in/me/"),
    ("experiencia", "/in/me/details/experience/"),
    ("formacao", "/in/me/details/education/"),
    ("competencias", "/in/me/details/skills/"),
    ("projetos", "/in/me/details/projects/"),
    ("certificacoes", "/in/me/details/certifications/"),
    ("idiomas", "/in/me/details/languages/"),
]
_PAGINAS_MAPA = _SECCOES_PERFIL + [
    ("mensagens", "/messaging/"),
    ("candidaturas_emprego", "/jobs-tracker/"),
    ("emprego", "/jobs/"),
    ("rede", "/mynetwork/"),
    ("definicoes", "/mypreferences/d/categories/account"),
]
_BLOQUEIO = re.compile(r"/(login|checkpoint|authwall|uas/)|captcha", re.I)


def executar_no_browser_thread(fn, *a, **kw):
    return _EXECUTOR.submit(fn, *a, **kw).result()


def _pausa():
    time.sleep(random.uniform(4, 8))


def _ligar(pw):
    browser = pw.chromium.connect_over_cdp(_CDP, timeout=8000)
    ctx = browser.contexts[0]
    return browser, ctx


def _bloqueado(page) -> bool:
    return bool(_BLOQUEIO.search(page.url))


def _anonimizar(href: str) -> str:
    h = re.sub(r"/in/[^/?#]+", "/in/<eu>", href)
    h = re.sub(r"/messaging/thread/[^/?#]+", "/messaging/thread/<id>", h)
    h = re.sub(r"[?#].*$", "", h) if "/in/" in h or "/messaging/" in h else h
    return h


def _abrir(page, caminho: str):
    page.goto(_BASE + caminho, timeout=30000, wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=10000)
    except Exception:
        pass
    time.sleep(2)


def _sessao(fn_corpo, user_id: str):
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    page = None
    try:
        try:
            _, ctx = _ligar(pw)
        except Exception as e:
            return {"status": "erro", "resumo": (
                f"Não consegui ligar ao browser por CDP ({_CDP}): {e}. Abre o browser com "
                "--remote-debugging-port=9222, faz login no LinkedIn à mão e tenta de novo.")}
        page = ctx.new_page()
        _abrir(page, "/feed/")
        if _bloqueado(page):
            return {"status": "login_necessario", "resumo": (
                "O LinkedIn pede login/verificação (" + page.url.split("?")[0] + "). "
                "Faz o login tu, à mão, na janela; depois pede para tentar de novo.")}
        return fn_corpo(page, user_id)
    finally:
        try:
            if page is not None:
                page.close()  # só a aba que abrimos
        except Exception:
            pass
        try:
            pw.stop()  # desliga o CDP sem fechar o browser
        except Exception:
            pass


def _mapear(page, user_id: str) -> dict:
    paginas = {}
    for nome, caminho in _PAGINAS_MAPA:
        _pausa()
        _abrir(page, caminho)
        if _bloqueado(page):
            return {"status": "parcial", "resumo": f"Bloqueio/verificação em {nome}; parei.", "paginas": list(paginas)}
        links = page.eval_on_selector_all(
            "a", "els => els.map(e => ({t:(e.innerText||'').trim().split('\\n')[0].slice(0,80), h:e.href}))")
        vistos, lista = set(), []
        for l in links:
            h = _anonimizar(l["h"])
            if not h.startswith("http") or "linkedin.com" not in h or (l["t"], h) in vistos:
                continue
            vistos.add((l["t"], h))
            lista.append({"text": l["t"], "href": h})
        botoes = page.eval_on_selector_all(
            "button", "els => els.map(e => (e.innerText||e.getAttribute('aria-label')||'').trim().split('\\n')[0].slice(0,60))")
        paginas[nome] = {"caminho": caminho, "url_final": _anonimizar(page.url),
                         "titulo": page.title().split("|")[-1].strip(),
                         "botoes": sorted({b for b in botoes if b}), "total_links": len(lista), "links": lista}
    mapa = {"gerado_em": time.strftime("%Y-%m-%d %H:%M:%S"),
            "nota": "Só estrutura/links; sem dados pessoais.", "paginas": paginas}
    p = _iefp._data_dir() / user_id / "linkedin_mapa_site.json"
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(mapa, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"status": "ok", "resumo": f"Mapa do LinkedIn guardado: {len(paginas)} páginas.", "mapa_path": str(p)}


def _ler(page, user_id: str) -> dict:
    seccoes = []
    for nome, caminho in _SECCOES_PERFIL:
        _pausa()
        _abrir(page, caminho)
        if _bloqueado(page):
            break
        for _ in range(4):  # carregar conteúdo "preguiçoso"
            page.mouse.wheel(0, 3000)
            time.sleep(1)
        try:
            txt = page.inner_text("main", timeout=8000).strip()
        except Exception:
            txt = page.inner_text("body", timeout=8000).strip()
        seccoes.append({"seccao": nome, "texto": txt})
    if not seccoes:
        return {"status": "erro", "resumo": "Não consegui ler nenhuma secção."}
    texto = "\n\n".join(f"===== {s['seccao']} =====\n{s['texto']}" for s in seccoes)
    r = _cv._guardar(user_id, "linkedin_perfil", {"fonte": "linkedin", "seccoes": seccoes}, texto)
    return {"status": "ok", "resumo": f"Perfil LinkedIn lido ({len(seccoes)} secções) e guardado no vault como linkedin_perfil.", **r}


def mapear_linkedin(user_id: str = "default") -> dict:
    """Mapeia a estrutura do LinkedIn (links/botões de ~12 páginas), devagar. Só leitura."""
    return _sessao(_mapear, user_id)


def ler_perfil_linkedin(user_id: str = "default") -> dict:
    """Lê o texto de cada secção do perfil (só leitura) e guarda encriptado no vault."""
    return _sessao(_ler, user_id)


def _s(nome, desc):
    return {"type": "function", "function": {"name": nome, "description": desc,
            "parameters": {"type": "object", "properties": {}, "required": []}}}


LINKEDIN_TOOLS = [
    _s("mapear_linkedin", "Mapeia (SÓ LEITURA, devagar) a estrutura do LinkedIn: perfil, experiência, "
       "formação, competências, projetos, mensagens, candidaturas a emprego, definições. Liga por CDP ao "
       "browser onde o utilizador já fez login à mão; nunca escreve credenciais; guarda só links."),
    _s("ler_perfil_linkedin", "Lê (SÓ LEITURA) o texto de cada secção do perfil LinkedIn e guarda-o "
       "encriptado no vault (fonte linkedin_perfil; ler com ler_dados_cv). Não edita nem publica nada."),
]
LINKEDIN_REGISTRY = {"mapear_linkedin": mapear_linkedin, "ler_perfil_linkedin": ler_perfil_linkedin}
