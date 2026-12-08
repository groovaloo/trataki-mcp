# diane/tools/cgd_tools.py
"""
Caixa Geral de Depósitos — Caixadirecta Online, com sessão persistente
por utilizador (mesmo padrão de govpt_tools.py: perfil de browser
Chromium persistente, não cookies simples).

Módulo novo, criado 15/08/2026, a partir do caso real de assinar
digitalmente (via CMD/autenticacao.gov.pt) um pedido de SMS Token da
CGD e depois precisar de o entregar sem usar o correio — via
Caixadirecta Online ou email.

Ainda por mapear: URLs reais de login e das áreas relevantes (envio de
documentos, mensagens, etc.) — ver notas privadas, que vai sendo
atualizado à medida que se navega ao vivo com o utilizador.
"""
from __future__ import annotations
import os
import time

from diane.tools import login_espera as _le
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MODULO_ID = "cgd"

_HEADLESS = os.getenv("TRATAKI_HEADLESS", "false").lower() == "true"
_VIEWPORT = {"width": 1280, "height": 2000}

_SESSIONS: dict[str, dict] = {}

_CGD_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cgd-browser")


def _session(user_id: str) -> dict:
    return _SESSIONS.setdefault(
        user_id, {"browser": None, "page": None, "_pw": None, "context": None}
    )


def executar_no_browser_thread(fn, *args, **kwargs):
    _pendente = _le.recusar_se_pendente(MODULO_ID)
    if _pendente is not None:
        return _pendente
    return _CGD_EXECUTOR.submit(fn, *args, **kwargs).result()


def _data_dir() -> Path:
    root = Path(__file__).resolve().parent.parent.parent
    d = root / "data"
    d.mkdir(exist_ok=True)
    return d


def _perfil_persistente_dir(user_id: str) -> Path:
    """Perfil de browser persistente por utilizador (mesma nota de segurança
    de govpt_tools.py: não encriptado pelo vault, fica só em disco local,
    fora do Git)."""
    d = _data_dir() / user_id / "cgd_profile"
    d.mkdir(parents=True, exist_ok=True)
    return d


_BASE_URL = "https://www.cgd.pt/"


def _sessao_autenticada(page) -> bool:
    """Heurística inicial, por confirmar ao vivo: procurar saudação pessoal
    ou "Terminar sessão"/"Sair" típico de área reservada bancária."""
    try:
        texto = page.inner_text("body", timeout=5000)
        marcadores_autenticado = ["Terminar sessão", "Sair", "Saldo", "Caixadirecta"]
        return any(m in texto for m in marcadores_autenticado)
    except Exception:
        return False


def _pagina_pede_login(page) -> bool:
    """Por confirmar ao vivo — marcadores prováveis de ecrã de login CGD
    (código de acesso / cartão matriz / número de cliente)."""
    try:
        texto = page.inner_text("body", timeout=5000)
        marcadores = [
            "Número de Cliente",
            "Código de Acesso",
            "Cartão Matriz",
            "Iniciar Sessão",
        ]
        return any(m in texto for m in marcadores)
    except Exception:
        return False


def _esperar_autenticacao(page, timeout_s: int = 600) -> bool:
    print("[TRATAKI] 📝 FAZ O LOGIN na Caixadirecta Online")
    print("[TRATAKI] ⏳ A aguardar autenticação (sem precisar de ENTER)...")
    if _le.esperar_login(page, modulo=MODULO_ID, portal="Caixadirecta Online",
                         verificar=lambda p: not _pagina_pede_login(p), timeout_s=timeout_s):
        print("[TRATAKI] ✅ Autenticação detetada!")
        return True
    print("[TRATAKI] ⚠️  Tempo esgotado à espera de autenticação.")
    return False


def _garantir_sessao(user_id: str = "default", url_destino: str = None):
    from playwright.sync_api import sync_playwright

    if _session(user_id)["page"] is not None and _session(user_id)["browser"] is not None:
        try:
            _le.verificar_viva(_session(user_id)["page"])
            page = _session(user_id)["page"]
            if url_destino:
                page.goto(url_destino, timeout=20000)
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except Exception:
                    pass
            return page
        except Exception:
            _le.fechar_sessao(_session(user_id))
            _le.repropagar_se_fechada()
            _session(user_id)["browser"] = None
            _session(user_id)["page"] = None
            _session(user_id)["context"] = None
            _session(user_id)["_pw"] = None

    pw_ctx = sync_playwright().start()
    _session(user_id)["_pw"] = pw_ctx
    context = pw_ctx.chromium.launch_persistent_context(
        str(_perfil_persistente_dir(user_id)),
        headless=_HEADLESS,
        args=["--no-sandbox"] if _HEADLESS else [],
        **({"viewport": _VIEWPORT} if _HEADLESS else {"no_viewport": True}),
    )
    _session(user_id)["context"] = context
    _session(user_id)["browser"] = context.browser
    page = context.pages[0] if context.pages else context.new_page()
    _session(user_id)["page"] = page

    page.goto(url_destino or _BASE_URL, timeout=20000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    time.sleep(1)

    print("[TRATAKI] 🌐 Browser aberto — cgd.pt (login ainda por fazer manualmente)")

    return page


def abrir_portal_cgd(user_id: str = "default", destino: str = None) -> dict:
    """Abre o site da CGD (sessão persistente). Ainda sem destinos mapeados
    — vai-se descobrindo ao vivo com o utilizador (ver notas privadas)."""
    def _abrir():
        page = _garantir_sessao(user_id, url_destino=destino)
        return {"status": "ok", "url": page.url}

    return executar_no_browser_thread(_abrir)
