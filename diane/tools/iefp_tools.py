# diane/tools/iefp_tools.py
"""
Portal IEFP Online (Instituto do Emprego e Formação Profissional) —
leitura, com sessão persistente por utilizador. Login por gov.pt/Chave
Móvel Digital ou NISS+senha, feito sempre manualmente pelo utilizador
(nunca por aqui).

REGRA DE OURO (mesma dos outros portais): só de LEITURA. Nenhuma tool
submete pedidos, planos pessoais de emprego, nem confirma nada em nome
do utilizador — isso continua a exigir decisão explícita e presencial.

Portado da Diane em 06/08/2026 (Fase 2 do plano de migração) — nessa
versão, de um só utilizador, este módulo reutilizava a thread dedicada
da Segurança Social (bug herdado do mesmo padrão que já tinha sido
corrigido nas Finanças, ver ARQUITETURA.md). Aqui já entra com a sua
própria thread, `user_id` e vault — corrigido à entrada, não replicado.
"""
from __future__ import annotations
import os
import time

from diane.tools import login_espera as _le
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Identificador do módulo para o sistema de módulos à escolha do server.py
# (ver notas privadas).
MODULO_ID = "iefp"

_HEADLESS = os.getenv("TRATAKI_HEADLESS", "false").lower() == "true"

# Janela mais alta do que o padrão do Playwright (1280x720) — ver
# browser_tools.py para a explicação completa (princípio: código melhor
# compensa modelo mais pequeno).
_VIEWPORT = {"width": 1280, "height": 2000}

_SESSIONS: dict[str, dict] = {}


def _session(user_id: str) -> dict:
    return _SESSIONS.setdefault(
        user_id, {"browser": None, "page": None, "_pw": None, "context": None}
    )


# Thread dedicada PRÓPRIA — não partilhar com a da SS nem das Finanças
# (mesmo motivo documentado em ARQUITETURA.md: o Playwright síncrono só
# suporta um sync_playwright() vivo por thread).
_IEFP_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="iefp-browser")


def executar_no_browser_thread(fn, *args, **kwargs):
    """Executa fn sempre na mesma thread dedicada ao browser do IEFP."""
    _pendente = _le.recusar_se_pendente(MODULO_ID)
    if _pendente is not None:
        return _pendente
    return _IEFP_EXECUTOR.submit(fn, *args, **kwargs).result()


def _data_dir() -> Path:
    root = Path(__file__).resolve().parent.parent.parent
    d = root / "data"
    d.mkdir(exist_ok=True)
    return d


def _screenshots_dir() -> Path:
    d = _data_dir() / "screenshots"
    d.mkdir(exist_ok=True)
    return d


def _cookies_path(user_id: str) -> Path:
    d = _data_dir() / user_id
    d.mkdir(exist_ok=True)
    return d / "iefp_cookies.json"


_BASE_URL = "https://iefponline.iefp.pt"
_HOME_URL = f"{_BASE_URL}/IEFP/registo/escolhaPerfil.do"
_LOGIN_URL = _HOME_URL


def _sessao_autenticada(page) -> bool:
    """
    Verifica autenticação real no IEFP Online.

    Nota: a página "Escolha o Perfil" aparece DEPOIS de um login bem
    sucedido (para escolher o papel a atuar — ex: Candidato a Emprego) —
    NÃO é sinal de sessão por autenticar. Só o botão "Entrar/Registe-se"
    visível é sinal claro de que ainda não há sessão.
    """
    try:
        texto = page.inner_text("body", timeout=5000)
        if "Entrar/Registe-se" in texto or "Entrar / Registe-se" in texto:
            return False
        # Sinal real confirmado (28/07/2026): a página autenticada mostra
        # "UTILIZADOR" seguido do email de login — não usa "Sair" nem
        # "Terminar Sessão" como noutros portais do Estado.
        if "UTILIZADOR" in texto or "Sair" in texto or "Terminar Sessão" in texto or "Terminar sessão" in texto:
            return True
    except Exception:
        pass
    return False


def _guardar_cookies(user_id: str, context) -> None:
    cookies = context.cookies()
    from .vault import guardar_cookies_utilizador
    guardar_cookies_utilizador(user_id, _cookies_path(user_id), cookies)
    print(f"[TRATAKI] 🍪 Cookies do IEFP guardados ({len(cookies)} cookies)")


def _carregar_cookies(user_id: str, context) -> bool:
    p = _cookies_path(user_id)
    from .vault import carregar_cookies_utilizador
    cookies = carregar_cookies_utilizador(user_id, p)
    if cookies is None:
        return False
    try:
        context.add_cookies(cookies)
        print(f"[TRATAKI] 🍪 Cookies do IEFP carregados ({len(cookies)} cookies)")
        return True
    except Exception:
        return False


def _garantir_sessao(user_id: str = "default"):
    """Sessão COM login — usada por todas as tools do IEFP."""
    from playwright.sync_api import sync_playwright

    if _session(user_id)["page"] is not None and _session(user_id)["browser"] is not None:
        try:
            _le.verificar_viva(_session(user_id)["page"])
            return _session(user_id)["page"]
        except Exception:
            _le.fechar_sessao(_session(user_id))
            _le.repropagar_se_fechada()
            _session(user_id)["browser"] = None
            _session(user_id)["page"] = None
            _session(user_id)["context"] = None
            _session(user_id)["_pw"] = None

    pw_ctx = sync_playwright().start()
    _session(user_id)["_pw"] = pw_ctx
    _session(user_id)["browser"] = pw_ctx.chromium.launch(headless=_HEADLESS, args=["--no-sandbox"] if _HEADLESS else [])
    # headed (local, login manual): sem viewport fixo — a página segue o
    # tamanho real da janela e faz scroll normal. Com o viewport virtual
    # de 2000px o utilizador fica sem scroll e tem de diminuir o zoom para
    # chegar ao botão de autenticar (mesmo bug já corrigido em
    # browser_tools.py, Segurança Social).
    # headless (servidor): mantém o viewport alto para os screenshots
    # apanharem mais conteúdo.
    if _HEADLESS:
        context = _session(user_id)["browser"].new_context(viewport=_VIEWPORT)
    else:
        context = _session(user_id)["browser"].new_context(no_viewport=True)
    _session(user_id)["context"] = context
    page = context.new_page()
    _session(user_id)["page"] = page

    cookies_carregados = _carregar_cookies(user_id, context)

    if cookies_carregados:
        print("[TRATAKI] 🔄 A verificar sessão guardada (IEFP)...")
        page.goto(_HOME_URL, timeout=15000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            print("[TRATAKI] ⚠️  networkidle não atingido — a continuar")

        autenticado_cookies = False
        for _ in range(4):
            time.sleep(2)
            if _sessao_autenticada(page):
                autenticado_cookies = True
                break

        if autenticado_cookies:
            print("[TRATAKI] ✅ Sessão do IEFP restaurada automaticamente")
            return page
        print("[TRATAKI] ⚠️  Sessão do IEFP expirada — é necessário fazer login")

    _le.ir_para_login(page, _LOGIN_URL)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    print("\n[TRATAKI] 🌐 Browser aberto — IEFP Online")
    print("[TRATAKI] 📝 FAZ O LOGIN (gov.pt/Chave Móvel Digital ou NISS+senha)")
    print("[TRATAKI] ⏳ A aguardar autenticação (sem precisar de ENTER)...")

    # O servidor de autenticação do Estado (cmd.autenticacao.gov.pt) já
    # mostrou instabilidade real (ex: "Server-unavailable!" em 28/07/2026)
    # — timeout generoso para não desistir cedo demais por causa disso.
    timeout_login_s = 600
    autenticado = _le.esperar_login(page, modulo=MODULO_ID, portal="IEFP Online",
                                    verificar=_sessao_autenticada, timeout_s=timeout_login_s, log=print)

    if not autenticado:
        raise RuntimeError(
            f"Passaram {timeout_login_s}s e não detetei autenticação concluída no IEFP "
            "Online. O browser continua aberto — tenta autenticar e pede-me para verificar "
            "de novo."
        )
    print("[TRATAKI] ✅ Autenticação no IEFP detetada!")
    page.goto(_HOME_URL, timeout=15000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    time.sleep(2)
    _guardar_cookies(user_id, context)
    return page


# ---------------------------------------------------------------------------
# Tool 1 — ler_pagina_iefp (LEITURA APENAS)
# ---------------------------------------------------------------------------
def ler_pagina_iefp(
    url: str = None,
    pergunta: str = "O que está nesta página? Resume o conteúdo relevante.",
    user_id: str = "default",
) -> dict:
    """
    Faz login (se necessário) e navega para um URL do IEFP Online (ou a
    página inicial autenticada, se url não for dado), lendo o conteúdo com
    visão. LEITURA APENAS — nunca clica em botões de submissão/confirmação.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    try:
        if url:
            page.goto(url, timeout=20000)
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass
            time.sleep(2)

        ts = time.strftime("%Y%m%d_%H%M%S")
        ss_path = str(_screenshots_dir() / f"iefp_leitura_{ts}.png")
        page.screenshot(path=ss_path, full_page=True)

        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])

        from openai import OpenAI as _OpenAI
        client = _OpenAI()
        try:
            texto_pagina = page.inner_text("body", timeout=5000)[:4000]
        except Exception:
            texto_pagina = "(não foi possível extrair texto)"

        response = client.chat.completions.create(
            model="gpt-4o-mini",
            max_tokens=1024,
            messages=[{
                "role": "user",
                "content": (
                    f"Texto extraído de uma página do IEFP Online (Instituto do Emprego e "
                    f"Formação Profissional português).\nURL: {page.url}\n\n"
                    f"Pergunta: {pergunta}\n\nTEXTO DA PÁGINA:\n{texto_pagina}\n\n"
                    "REGRAS: lista todos os números/valores/datas concretos encontrados "
                    "(ex: Plano Pessoal de Emprego, ações agendadas, prazos); distingue "
                    "sempre 'já existe algo registado' de 'só existe a opção para iniciar "
                    "algo novo'; nunca sugiras clicar em botões de submissão/confirmação — "
                    "este é um modo só de leitura."
                ),
            }],
        )
        analise = response.choices[0].message.content

        return {
            "status": "ok",
            "resumo": analise,
            "url": page.url,
            "screenshot": ss_path,
        }
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro na leitura: {e}"}


# ---------------------------------------------------------------------------
# Tool 2 — mapear_iefp (descoberta de estrutura do site — o site muda com
# frequência, por isso este mapa deve ser refeito de vez em quando, não
# tratado como definitivo)
# ---------------------------------------------------------------------------
def mapear_iefp(user_id: str = "default") -> dict:
    """
    Faz login (se necessário), lê a página inicial autenticada do IEFP
    Online e regista todos os links do menu/dashboard visível, guardando-os
    em data/<user_id>/iefp_mapa_site.json. Não navega para além da página
    inicial — é um primeiro mapa de superfície, a repetir sempre que o
    site mudar (o IEFP Online muda de estrutura com alguma frequência).
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    try:
        ts = time.strftime("%Y%m%d_%H%M%S")
        ss_path = str(_screenshots_dir() / f"iefp_mapa_{ts}.png")
        page.screenshot(path=ss_path, full_page=True)

        links = page.eval_on_selector_all(
            "a",
            "els => els.map(e => ({text: e.innerText.trim(), href: e.href}))",
        )
        links_filtrados = [
            l for l in links
            if l["text"] and len(l["text"]) > 2 and "javascript" not in l["href"]
        ]
        vistos = set()
        unicos = []
        for l in links_filtrados:
            chave = (l["text"], l["href"])
            if chave not in vistos:
                vistos.add(chave)
                unicos.append(l)

        mapa = {
            "gerado_em": time.strftime("%Y-%m-%d %H:%M:%S"),
            "url_partida": page.url,
            "total_links": len(unicos),
            "links": unicos,
        }
        mapa_path = _data_dir() / user_id / "iefp_mapa_site.json"
        mapa_path.parent.mkdir(exist_ok=True)
        with open(mapa_path, "w", encoding="utf-8") as f:
            json.dump(mapa, f, ensure_ascii=False, indent=2)

        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])

        return {
            "status": "ok",
            "resumo": f"Mapa do IEFP Online guardado — {len(unicos)} links encontrados na página inicial autenticada.",
            "mapa_path": str(mapa_path),
            "screenshot": ss_path,
        }
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao mapear: {e}"}


# ---------------------------------------------------------------------------
# Tool 3 — fechar_portal_iefp
# ---------------------------------------------------------------------------
def fechar_portal_iefp(user_id: str = "default") -> dict:
    """Fecha o browser do IEFP Online e guarda os cookies."""
    try:
        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])
        if _session(user_id).get("browser"):
            _session(user_id)["browser"].close()
        if _session(user_id).get("_pw"):
            _session(user_id)["_pw"].stop()
        _session(user_id)["browser"] = None
        _session(user_id)["page"] = None
        _session(user_id)["context"] = None
        _session(user_id)["_pw"] = None
        return {"status": "ok", "resumo": "Browser do IEFP fechado e cookies guardados."}
    except Exception as e:
        return {"status": "erro", "resumo": str(e)}


IEFP_TOOLS: list[dict] = [
    {"type": "function", "function": {
        "name": "ler_pagina_iefp",
        "description": (
            "Faz login (se necessário) no IEFP Online e lê uma página com visão — por "
            "exemplo o Plano Pessoal de Emprego, ações/medidas agendadas, ou a página "
            "inicial autenticada se não for dado um URL específico. TRATA DA AUTENTICAÇÃO "
            "SOZINHA: abre o browser, espera o utilizador autenticar (gov.pt/Chave Móvel "
            "Digital ou NISS+senha), sem bloquear. LEITURA APENAS — nunca clica em botões "
            "de submissão/confirmação."
        ),
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string", "description": "URL específico do IEFP Online a abrir. Se omitido, lê a página inicial autenticada."},
            "pergunta": {"type": "string", "description": "Pergunta específica sobre o conteúdo."},
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "mapear_iefp",
        "description": (
            "Faz login (se necessário) e regista todos os links visíveis na página inicial "
            "autenticada do IEFP Online, guardando-os em data/<user_id>/iefp_mapa_site.json. "
            "Usar quando não se souber que destino/URL usar em ler_pagina_iefp, ou para "
            "atualizar o mapa se o site tiver mudado de estrutura — o IEFP Online muda com "
            "alguma frequência, por isso este mapa não deve ser tratado como definitivo."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
    {"type": "function", "function": {
        "name": "fechar_portal_iefp",
        "description": "Fecha o browser do IEFP Online e guarda os cookies da sessão.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
]

IEFP_REGISTRY: dict[str, object] = {
    "ler_pagina_iefp": ler_pagina_iefp,
    "mapear_iefp": mapear_iefp,
    "fechar_portal_iefp": fechar_portal_iefp,
}
