"""
Espera pelo login manual nos portais — comum a todos os módulos (13/11/2026).

Problema real (13/11/2026, Segurança Social): um pedido abriu a janela de
login e ficou 10 min à espera. O utilizador tentou o código do gov.pt, que não
chegou; um segundo pedido ("abre e espera pelo login") ficou em fila atrás
do primeiro sem abrir janela nenhuma, e a Diane, ao fim de 2 min sem
resposta, disse que "o site pode estar em baixo". Se o utilizador fechasse a
janela, o Trataki nem dava por isso.

Este módulo:
  - traz a janela de login para a frente e mostra uma notificação no ecrã;
  - deixa de esperar logo que a janela de login é fechada (JanelaFechada);
  - responde de imediato a pedidos novos enquanto há um login pendente
    (recusar_se_pendente), voltando a pôr a janela à frente;
  - fecha uma sessão morta por completo, incluindo o sync_playwright() da
    thread — sem isso, relançar o browser na mesma thread rebenta.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from datetime import datetime
from typing import Callable, Optional

_HEADLESS = os.getenv("TRATAKI_HEADLESS", "false").lower() == "true"

# modulo_id -> {"desde": datetime, "portal": str, "trazer": Event, "notif": id}
_PENDENTES: dict[str, dict] = {}


class JanelaFechada(RuntimeError):
    """O utilizador fechou a janela de login antes de concluir a autenticação."""


# ---------------------------------------------------------------------------
# Estado da página / sessão
# ---------------------------------------------------------------------------
def pagina_viva(page) -> bool:
    """False se a janela/separador foi fechado ou o browser morreu.
    (page.url NÃO serve para isto: continua a devolver o último URL.)"""
    try:
        if page is None or page.is_closed():
            return False
        browser = page.context.browser
        if browser is not None and not browser.is_connected():
            return False
        return True
    except Exception:
        return False


def verificar_viva(page) -> None:
    """Levanta exceção se a página já não serve — para usar nos blocos
    'reutilizar sessão existente' de cada módulo."""
    if not pagina_viva(page):
        raise RuntimeError("A janela do browser foi fechada.")


def fechar_sessao(sessao: dict) -> None:
    """Fecha tudo o que a sessão tiver aberto, incluindo o sync_playwright().
    Seguro de chamar com coisas já fechadas."""
    for chave, metodo in (("context", "close"), ("browser", "close"), ("_pw", "stop")):
        obj = sessao.get(chave)
        if obj is not None:
            try:
                getattr(obj, metodo)()
            except Exception:
                pass
    for chave in ("page", "context", "browser", "_pw"):
        if chave in sessao:
            sessao[chave] = None


# ---------------------------------------------------------------------------
# Chamar a atenção do utilizador
# ---------------------------------------------------------------------------
def trazer_para_frente(page) -> bool:
    """Põe a janela do browser à frente e com foco. Devolve True se conseguiu."""
    if _HEADLESS or page is None:
        return False
    try:
        page.bring_to_front()
        time.sleep(0.5)
        if page.evaluate("document.hasFocus()"):
            return True
    except Exception:
        pass
    # Plano B: minimizar e restaurar a janela (o gestor de janelas volta a
    # mostrá-la à frente).
    cdp = None
    try:
        cdp = page.context.new_cdp_session(page)
        wid = cdp.send("Browser.getWindowForTarget")["windowId"]
        try:
            cdp.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "minimized"}})
            time.sleep(0.5)
        finally:
            cdp.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "normal"}})
        time.sleep(0.5)
        page.bring_to_front()
        return bool(page.evaluate("document.hasFocus()"))
    except Exception:
        return False
    finally:
        try:
            if cdp is not None:
                cdp.detach()
        except Exception:
            pass


def notificar(titulo: str, texto: str, substituir: Optional[str] = None) -> Optional[str]:
    """Notificação do ambiente de trabalho. Devolve o id (para fechar depois)."""
    if _HEADLESS or not shutil.which("notify-send"):
        return None
    cmd = ["notify-send", "-a", "Trataki", "-u", "critical", "-i", "dialog-password", "-p"]
    if substituir:
        cmd += ["-r", str(substituir)]
    try:
        r = subprocess.run(cmd + [titulo, texto], capture_output=True, text=True, timeout=5)
        return (r.stdout or "").strip() or substituir
    except Exception:
        return substituir


def fechar_notificacao(notif_id: Optional[str]) -> None:
    if not notif_id or not shutil.which("gdbus"):
        return
    try:
        subprocess.run(
            ["gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
             "--object-path", "/org/freedesktop/Notifications",
             "--method", "org.freedesktop.Notifications.CloseNotification", str(notif_id)],
            capture_output=True, timeout=5,
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Espera pelo login
# ---------------------------------------------------------------------------
def esperar_login(page, *, modulo: str, portal: str, verificar: Callable, timeout_s: int = 600,
                  intervalo_s: int = 3, log: Callable = print) -> bool:
    """Espera que o utilizador conclua o login na janela aberta.

    True = autenticado; False = tempo esgotado (a janela fica aberta).
    Levanta JanelaFechada se a janela de login for fechada.
    """
    interativo = timeout_s >= 60   # jobs automáticos usam timeouts curtos: sem notificação
    estado = {"desde": datetime.now(), "portal": portal, "trazer": threading.Event(), "notif": None}
    _PENDENTES[modulo] = estado
    try:
        if interativo:
            trazer_para_frente(page)
            estado["notif"] = notificar(f"{portal}: falta o teu login",
                                        "Abri a janela do browser. Faz o login lá — eu continuo sozinho.")
        esperado = 0
        while True:
            if not pagina_viva(page):
                log(f"[TRATAKI] ✋ Janela de login de {portal} fechada — deixo de esperar.")
                raise JanelaFechada(
                    f"A janela de login de {portal} foi fechada antes de concluir o login. "
                    "Pede outra vez para eu abrir uma nova."
                )
            if estado["trazer"].is_set():
                estado["trazer"].clear()
                trazer_para_frente(page)
            try:
                if verificar(page):
                    return True
            except Exception:
                pass   # a página pode estar a meio de um redireccionamento
            if esperado >= timeout_s:
                return False
            time.sleep(intervalo_s)
            esperado += intervalo_s
    finally:
        _PENDENTES.pop(modulo, None)
        fechar_notificacao(estado.get("notif"))


def recusar_se_pendente(modulo: str) -> Optional[dict]:
    """Chamar ANTES de pôr um pedido na fila da thread do módulo. Se essa
    thread estiver bloqueada à espera de um login, responde já (em vez de
    ficar em fila até 10 min) e volta a pôr a janela à frente."""
    p = _PENDENTES.get(modulo)
    if not p:
        return None
    p["trazer"].set()
    p["notif"] = notificar(f"{p['portal']}: falta o teu login",
                           f"A janela de login está aberta desde as {p['desde']:%H:%M}. "
                           "Faz o login lá — eu continuo sozinho.", substituir=p.get("notif"))
    return {
        "status": "login_pendente",
        "resumo": (f"Há um login de {p['portal']} à espera desde as {p['desde']:%H:%M} numa janela "
                   "do browser (voltei a pô-la à frente e mostrei uma notificação). O utilizador tem de "
                   "concluir o login nessa janela; assim que o fizer, o pedido anterior continua "
                   "sozinho. Se ele fechou a janela, a espera termina e o próximo pedido abre uma "
                   "nova. NÃO digas que o site está em baixo."),
    }


def repropagar_se_fechada() -> None:
    """Usar dentro de um 'except Exception:' que, por omissão, relança o
    browser: se a exceção foi JanelaFechada, propaga-a (o utilizador fechou a
    janela de propósito — não abrir outra sozinho)."""
    import sys
    e = sys.exc_info()[1]
    if isinstance(e, JanelaFechada):
        raise e


def ir_para_login(page, url: str, timeout: int = 15000) -> None:
    """page.goto tolerante a 'net::ERR_ABORTED' — 13/11/2026: a tentativa de
    sessão automática (SSO) deixa a página a meio de um redireccionamento para
    o login e o goto seguinte era abortado, rebentando antes de abrir o login."""
    try:
        page.goto(url, timeout=timeout)
    except Exception as e:
        msg = str(e)
        if "ERR_ABORTED" not in msg and "interrupted by another navigation" not in msg:
            raise
        try:
            page.wait_for_load_state("load", timeout=timeout)
        except Exception:
            pass
        if not page.url or page.url.startswith("about:") or page.url.startswith("chrome-error:"):
            page.goto(url, timeout=timeout)
