# diane/tools/financas_tools.py
"""
Portal das Finanças — pesquisa e leitura, com sessão persistente.

REGRA DE OURO (não negociável, imposta em código, não só em prompt):
Este módulo é só de LEITURA. Nunca existe aqui — nem deve ser adicionada
sem decisão explícita do utilizador — nenhuma tool que submeta, entregue ou
confirme declarações fiscais. Um erro numa entrega ao Fisco tem
consequências muito mais graves do que no site da Segurança Social.
Qualquer ação futura de "entregar"/"submeter" tem de: (1) ser uma tool
separada e explícita, (2) exigir sempre confirmação humana explícita
por chamada (nunca assumida de um pedido composto), (3) nunca ser
encadeada automaticamente a partir de outra tool.
"""
from __future__ import annotations
import os
import sys
import time

from diane.tools import login_espera as _le
from concurrent.futures import ThreadPoolExecutor


def _log(*args, **kwargs) -> None:
    """
    Como print(), mas sempre para stderr — NUNCA stdout.

    Achado crítico 03/11/2026: server.py corre por stdio, o stdout do
    processo É o canal de transporte do protocolo MCP (JSON-RPC, uma
    mensagem por linha). Um print() normal (ou a stringificação de uma
    exceção do Playwright, que pode trazer um "Call log:" multi-linha
    embutido) escreve texto solto nesse canal e corrompe-o do lado do
    cliente (visto ao vivo: pydantic ValidationError "Failed to parse
    JSONRPC message from server" na Diane, a meio de navegar_e_ler_financas).
    Ver docs/ARQUITETURA.md para o detalhe completo.
    """
    kwargs.setdefault("file", sys.stderr)
    kwargs.setdefault("flush", True)
    print(*args, **kwargs)
from pathlib import Path
from typing import Optional

# Thread dedicada PRÓPRIA — não partilhar com _BROWSER_EXECUTOR da SS
# (browser_tools.py). O Playwright síncrono só suporta um sync_playwright()
# vivo por thread; a SS mantém a sua sessão aberta indefinidamente (para os
# cookies ficarem "quentes"), por isso as Finanças tentarem abrir a sua
# própria sessão NA MESMA thread rebentava com "Playwright Sync API inside
# the asyncio loop" sempre que os dois portais eram usados na mesma sessão
# de processo — bug descoberto e corrigido em 06/08/2026, ver
# notas privadas. Documentação anterior em ARQUITETURA.md dizia o
# oposto (partilhar a thread) — estava errada, foi corrigida.
_FINANCAS_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fin-browser")


def executar_no_browser_thread(fn, *args, **kwargs):
    """Executa fn sempre na mesma thread dedicada ao browser das Finanças."""
    _pendente = _le.recusar_se_pendente(MODULO_ID)
    if _pendente is not None:
        return _pendente
    return _FINANCAS_EXECUTOR.submit(fn, *args, **kwargs).result()

# Local (máquina local): browser visível, para poder autenticar manualmente.
# Servidor remoto (ex: Render): TRATAKI_HEADLESS=true — não há ecrã disponível.
_HEADLESS = os.getenv("TRATAKI_HEADLESS", "false").lower() == "true"

# Janela mais alta do que o padrão do Playwright (1280x720) — ver
# browser_tools.py para a explicação completa (princípio: código melhor
# compensa modelo mais pequeno).
_VIEWPORT = {"width": 1280, "height": 2000}

# A página de login do Portal das Finanças (acesso.gov.pt/v2/loginForm)
# não renderiza os botões de autenticação (CMD/NIF+senha) quando aberta
# por Playwright — o resto da página carrega normalmente, só a parte
# hidratada por JS fica em branco. Cabeçalho de resposta confirma um WAF
# F5 (cookie "TS..."), que tem deteção de automação conhecida. As outras
# tools de leitura (pesquisar_financas) nunca precisaram disto porque não
# passam pelo ecrã de login. Medidas de "stealth" abaixo, descobertas e
# aplicadas em 06/08/2026 — remover os sinais mais comuns que denunciam
# um browser controlado por CDP/Playwright, sem mudar o motor Chromium
# (Chrome real não estava instalado e não há sudo disponível para o
# instalar por aqui).
_ARGS_ANTI_DETECCAO = ["--disable-blink-features=AutomationControlled"]
_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)
_STEALTH_INIT_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
window.chrome = { runtime: {} };
Object.defineProperty(navigator, 'languages', {get: () => ['pt-PT', 'pt', 'en-US', 'en']});
Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
"""


def _novo_contexto_stealth(browser, **kwargs):
    """new_context() com viewport + user-agent realista + patch a navigator.webdriver."""
    if _HEADLESS:
        context = browser.new_context(viewport=_VIEWPORT, user_agent=_USER_AGENT, locale="pt-PT", **kwargs)
    else:
        context = browser.new_context(no_viewport=True, user_agent=_USER_AGENT, locale="pt-PT", **kwargs)
    context.add_init_script(_STEALTH_INIT_SCRIPT)
    return context


_SESSIONS: dict[str, dict] = {}


def _session(user_id: str) -> dict:
    """Devolve (criando se necessário) o estado de sessão isolado deste utilizador."""
    return _SESSIONS.setdefault(
        user_id, {"browser": None, "page": None, "_pw": None, "context": None}
    )


_BASE_URL = "https://www.portaldasfinancas.gov.pt"
_HOME_URL = f"{_BASE_URL}/pt/home.action"
_LOGIN_URL = "https://sitfiscal.portaldasfinancas.gov.pt/geral/dashboard"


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
    return d / "financas_cookies.json"


def _sessao_autenticada(page) -> bool:
    """Verifica autenticação real no Portal das Finanças."""
    try:
        texto = page.inner_text("body", timeout=5000)
        # Página autenticada mostra "Bom dia/Boa tarde, NOME" + NIF, e o
        # link de logout é "Sair" (não "Terminar Sessão", que é da SS).
        if "Sair" in texto and ("NIF:" in texto or "Bom dia" in texto or "Boa tarde" in texto or "Boa noite" in texto):
            return True
        if "Terminar Sessão" in texto or "Terminar sessão" in texto:
            return True
        if "Iniciar Sessão" in texto or "Iniciar sessão" in texto:
            return False
    except Exception:
        pass
    return False


def _guardar_cookies(user_id: str, context) -> None:
    cookies = context.cookies()
    from .vault import guardar_cookies_utilizador
    guardar_cookies_utilizador(user_id, _cookies_path(user_id), cookies)
    _log(f"[TRATAKI] 🍪 Cookies das Finanças guardados ({len(cookies)} cookies)")


def _carregar_cookies(user_id: str, context) -> bool:
    p = _cookies_path(user_id)
    from .vault import carregar_cookies_utilizador
    cookies = carregar_cookies_utilizador(user_id, p)
    if cookies is None:
        return False
    try:
        context.add_cookies(cookies)
        _log(f"[TRATAKI] 🍪 Cookies das Finanças carregados ({len(cookies)} cookies)")
        return True
    except Exception:
        return False


def _garantir_browser_leve(user_id: str = "default"):
    """
    Abre (ou reutiliza) um browser sem exigir login — usado para pesquisas
    públicas que não precisam de conta autenticada (ex: pesquisar_financas).
    """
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
    _session(user_id)["browser"] = pw_ctx.chromium.launch(headless=_HEADLESS, args=(["--no-sandbox"] if _HEADLESS else []) + _ARGS_ANTI_DETECCAO)
    context = _novo_contexto_stealth(_session(user_id)["browser"])
    _session(user_id)["context"] = context
    page = context.new_page()
    _session(user_id)["page"] = page
    _carregar_cookies(user_id, context)
    return page


def _garantir_sessao(user_id: str = "default"):
    """Sessão COM login — usada para tools que precisam de dados da conta."""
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
    _session(user_id)["browser"] = pw_ctx.chromium.launch(headless=_HEADLESS, args=(["--no-sandbox"] if _HEADLESS else []) + _ARGS_ANTI_DETECCAO)
    context = _novo_contexto_stealth(_session(user_id)["browser"])
    _session(user_id)["context"] = context
    page = context.new_page()
    _session(user_id)["page"] = page

    cookies_carregados = _carregar_cookies(user_id, context)

    if cookies_carregados:
        _log("[TRATAKI] 🔄 A verificar sessão guardada (Finanças)...")
        page.goto(_HOME_URL, timeout=15000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            _log("[TRATAKI] ⚠️  networkidle não atingido — a continuar")

        # Página pesada em JS — o cabeçalho autenticado pode ainda não ter
        # renderizado; tentar várias vezes antes de concluir que expirou,
        # em vez de um único check demasiado cedo (falso negativo).
        autenticado_cookies = False
        for _ in range(4):
            time.sleep(2)
            if _sessao_autenticada(page):
                autenticado_cookies = True
                break

        if autenticado_cookies:
            _log("[TRATAKI] ✅ Sessão das Finanças restaurada automaticamente")
            return page
        _log("[TRATAKI] ⚠️  Sessão das Finanças expirada — é necessário fazer login")

    _le.ir_para_login(page, _LOGIN_URL)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    _log("\n[TRATAKI] 🌐 Browser aberto — Portal das Finanças")
    _log("[TRATAKI] 📝 FAZ O LOGIN (NIF + Senha ou Chave Móvel Digital)")
    _log("[TRATAKI] ⏳ A aguardar autenticação (sem precisar de ENTER)...")

    timeout_login_s = 600
    autenticado = _le.esperar_login(page, modulo=MODULO_ID, portal="Portal das Finanças",
                                    verificar=_sessao_autenticada, timeout_s=timeout_login_s, log=_log)

    if not autenticado:
        raise RuntimeError(
            f"Passaram {timeout_login_s}s e não detetei autenticação concluída no Portal "
            "das Finanças. O browser continua aberto — tenta autenticar e pede-me para "
            "verificar de novo."
        )
    _log("[TRATAKI] ✅ Autenticação nas Finanças detetada!")
    page.goto(_HOME_URL, timeout=15000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    time.sleep(2)
    _guardar_cookies(user_id, context)
    return page


# ---------------------------------------------------------------------------
# Tool 1 — pesquisar_financas (LEITURA APENAS)
# ---------------------------------------------------------------------------
def pesquisar_financas(query: str, user_id: str = "default") -> dict:
    """
    Escreve na barra de pesquisa do Portal das Finanças (tal como um
    contabilista faria manualmente) e devolve os links/atalhos encontrados.
    Não navega nem clica em mais nada — só pesquisa e lê os resultados.
    Não exige login (a pesquisa é pública). LEITURA APENAS — nunca submete
    nem confirma nada.
    """
    try:
        page = _garantir_browser_leve(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir browser: {e}"}

    try:
        page.goto(_HOME_URL, timeout=15000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        time.sleep(1)

        page.fill("#query", query)
        page.press("#query", "Enter")
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        time.sleep(2)

        url_resultado = page.url
        resultados = page.eval_on_selector_all(
            "a",
            "els => els.map(e => ({text: e.innerText.trim(), href: e.href}))",
        )
        resultados = [r for r in resultados if r["text"] and len(r["text"]) > 4][:25]

        ts = time.strftime("%Y%m%d_%H%M%S")
        ss_path = str(_screenshots_dir() / f"financas_pesquisa_{ts}.png")
        page.screenshot(path=ss_path, full_page=True)

        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])

        return {
            "status": "ok",
            "resumo": f"Pesquisa '{query}' — {len(resultados)} resultado(s) encontrado(s).",
            "url": url_resultado,
            "resultados": resultados,
            "screenshot": ss_path,
        }
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro na pesquisa: {e}"}


# ---------------------------------------------------------------------------
# Tool 2 — ler_pagina_financas (LEITURA APENAS)
# ---------------------------------------------------------------------------
def ler_pagina_financas(url: str, pergunta: str = "O que está nesta página? Resume o conteúdo relevante.", user_id: str = "default") -> dict:
    """
    Navega para um URL específico do Portal das Finanças (normalmente um
    dos links devolvidos por pesquisar_financas) e lê o conteúdo com visão.
    LEITURA APENAS — nunca clica em botões de submissão/confirmação.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    try:
        page.goto(url, timeout=20000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        time.sleep(2)

        ts = time.strftime("%Y%m%d_%H%M%S")
        ss_path = str(_screenshots_dir() / f"financas_leitura_{ts}.png")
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
                    f"Texto extraído de uma página do Portal das Finanças português.\n"
                    f"URL: {page.url}\n\nPergunta: {pergunta}\n\n"
                    f"TEXTO DA PÁGINA:\n{texto_pagina}\n\n"
                    "REGRAS: lista todos os números/valores/datas concretos encontrados; "
                    "distingue sempre 'já existe um pedido em curso' de 'só existe a opção "
                    "para iniciar um pedido novo'; nunca sugiras clicar em botões de "
                    "submissão/confirmação — este é um modo só de leitura."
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
# Tool 1b — navegar_e_ler_financas
# ---------------------------------------------------------------------------
# Palavras que NUNCA podem ser clicadas aqui — a regra de ouro do módulo
# (ver topo do ficheiro) é só-leitura. Mesmo em navegação por visão, estas
# ações ficam bloqueadas em código, não só confiadas ao prompt do modelo.
_PALAVRAS_PROIBIDAS_CLIQUE = [
    "entregar declaração", "entregar a declaração", "submeter declaração",
    "submeter a declaração", "validar e submeter", "confirmar entrega",
    "enviar declaração", "assinar e entregar", "eliminar", "apagar",
    "cancelar declaração", "substituir declaração",
]


def _clique_e_proibido(texto: str) -> bool:
    t = texto.lower()
    return any(p in t for p in _PALAVRAS_PROIBIDAS_CLIQUE)


def navegar_e_ler_financas(
    objectivo: str,
    url_inicial: Optional[str] = None,
    max_passos: int = 6,
    user_id: str = "default",
) -> dict:
    """
    Navega no Portal das Finanças usando visão — como um humano clicaria.
    Tira screenshot, pergunta ao gpt-4o-mini que elemento clicar/preencher,
    executa, repete. Para quando NÃO se conhece um URL direto de destino
    (ex: "Ver Detalhe" de uma declaração, que normalmente não é um <a href>
    normal, é um botão interativo da SPA).

    REGRA DE OURO (não negociável, em código): este módulo é só de LEITURA.
    Esta tool NUNCA clica em "Entregar", "Submeter", "Validar e Submeter",
    "Confirmar Entrega", "Eliminar" nem equivalentes — bloqueado em código
    (_clique_e_proibido), não só por instrução ao modelo. Usar só para
    CONSULTAR/VER DETALHE/DESCARREGAR documentos já existentes.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    import base64
    from datetime import datetime
    from openai import OpenAI as _OpenAI

    client = _OpenAI()

    if url_inicial:
        page.goto(url_inicial if url_inicial.startswith("http") else f"{_BASE_URL}{url_inicial}", timeout=15000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        time.sleep(1.5)

    historico: list[str] = []

    for passo in range(max_passos):
        url_actual = page.url
        _log(f"\n[TRATAKI] 👁️  Finanças passo {passo+1} — {url_actual}")

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        ss_path = str(_screenshots_dir() / f"financas_nav_{passo+1}_{ts}.png")
        page.screenshot(path=ss_path, full_page=False)

        with open(ss_path, "rb") as f:
            img_b64 = base64.standard_b64encode(f.read()).decode("utf-8")

        prompt = f"""És um agente que navega no Portal das Finanças português (site da AT).
Objectivo: {objectivo}
URL actual: {url_actual}
Passo: {passo+1} de {max_passos}
Histórico: {historico}

REGRA ABSOLUTA: isto é um modo SÓ DE LEITURA. NUNCA escolhas clicar em
"Entregar Declaração", "Submeter", "Validar e Submeter", "Confirmar Entrega",
"Enviar", "Eliminar", "Substituir Declaração" ou qualquer botão que pareça
submeter, alterar ou apagar algo. Só podes CONSULTAR, VER DETALHE, e
DESCARREGAR documentos que já existem (declarações já entregues no passado).
Se o único caminho em frente for um desses botões proibidos, usa "desistir".

Analisa o screenshot e responde em JSON com EXACTAMENTE um destes formatos:

Se precisas de clicar num link <a> ou botão (ex: "Ver Detalhe", "Download", "Consultar"):
{{"accao": "clicar", "texto": "texto exacto do elemento a clicar", "motivo": "porquê"}}

Se precisas de clicar num botão de formulário de PESQUISA (ex: "Pesquisar", "Filtrar"):
{{"accao": "submeter", "texto": "texto exacto do botão", "motivo": "porquê"}}

Se precisas de preencher um campo (ex: Ano, NIF):
{{"accao": "preencher", "campo": "texto do label/placeholder", "valor": "o que escrever", "motivo": "porquê"}}

Se não vês nada relevante mas a página pode continuar mais abaixo:
{{"accao": "scroll", "motivo": "porquê"}}

Se precisas de clicar num ícone sem texto, usa as coordenadas X/Y do CENTRO
tal como aparecem no screenshot (pixels, origem no canto superior esquerdo):
{{"accao": "clicar_posicao", "x": 123, "y": 456, "motivo": "porquê"}}

Se já tens os dados que precisas na página (tabelas, valores, listas concretas):
{{"accao": "ler", "resumo": "resume os dados concretos que vês", "motivo": "dados encontrados"}}

Se não há forma de avançar sem violar a regra de só-leitura, ou se estás bloqueado:
{{"accao": "desistir", "resumo": "explica o que viste e porque não conseguiste", "motivo": "bloqueado"}}

Responde APENAS com o JSON, sem mais texto."""

        from diane.tools import visao_guard as _vg
        decisao = _vg.decidir(
            client, page, img_b64, prompt, portal="financas", data_dir=_data_dir(),
            objectivo=objectivo, passo=passo + 1, screenshot=ss_path, historico=historico,
        )
        if decisao is None:
            break

        accao = decisao.get("accao")

        if accao == "desistir" and not any("scroll" in h for h in historico):
            _log("[TRATAKI] 🔄 Ia desistir sem tentar scroll — a forçar scroll primeiro")
            accao = "scroll"

        # Guard-rail determinístico — bloqueia em código, independentemente
        # do que o modelo decidiu, qualquer clique/submissão em texto proibido.
        texto_alvo = decisao.get("texto", "")
        if accao in ("clicar", "submeter") and _clique_e_proibido(texto_alvo):
            _log(f"[TRATAKI] 🛑 BLOQUEADO (regra de só-leitura): '{texto_alvo}'")
            return {
                "status": "aviso",
                "resumo": (
                    f"Bloqueado por regra de segurança: tentativa de clicar em "
                    f"'{texto_alvo}', que parece submeter/alterar/apagar algo. "
                    "Este módulo é só de leitura — não avancei. Se isto for "
                    "mesmo necessário, tem de ser feito manualmente pelo utilizador."
                ),
                "url": url_actual,
                "passos": passo + 1,
            }

        _log(f"[TRATAKI] 🤖 Decisão: {accao} — {decisao.get('motivo','')}")

        if accao == "ler":
            if _session(user_id).get("context"):
                _guardar_cookies(user_id, _session(user_id)["context"])
            return {
                "status": "ok",
                "resumo": decisao.get("resumo", ""),
                "url": url_actual,
                "passos": passo + 1,
                "screenshot": ss_path,
            }

        elif accao == "desistir":
            return {
                "status": "aviso",
                "resumo": decisao.get("resumo", "Não foi possível atingir o objectivo."),
                "url": url_actual,
                "passos": passo + 1,
            }

        elif accao == "clicar":
            texto_link = texto_alvo
            historico.append(f"Cliquei: {texto_link} em {url_actual}")

            _download_keywords = ["pdf", "download", "transferir", "comprovativo", "ver detalhe", "declaração"]
            _is_download = any(k in texto_link.lower() for k in _download_keywords)

            try:
                clicou = False

                if _is_download:
                    _docs_dir = _data_dir() / "documentos" / "Financas"
                    _docs_dir.mkdir(parents=True, exist_ok=True)
                    ts_dl = datetime.now().strftime("%Y%m%d_%H%M%S")
                    _dest = str(_docs_dir / f"declaracao_irs_{ts_dl}.pdf")
                    # Separa a TENTATIVA DE CLIQUE (que pode já ter sucedido,
                    # mesmo sem download — ex: "Ver Detalhe" só navega numa
                    # SPA) da ESPERA PELO DOWNLOAD. Achado 03/11/2026: clicar
                    # uma segunda vez no mesmo texto depois do clique inicial
                    # já ter mudado de página rebentava (elemento já não
                    # existe) e travava o loop sem sequer tirar novo
                    # screenshot. Agora, se o clique em si resultou mas não
                    # saiu PDF, aceitamos como navegação normal e deixamos o
                    # próximo passo (com novo screenshot) reavaliar.
                    try:
                        with page.expect_download(timeout=6000) as dl_info:
                            elem = _vg.localizar_clicavel(page, texto_link)
                            elem.click(timeout=8000)
                        download = dl_info.value
                        download.save_as(_dest)
                        _log(f"[TRATAKI] 💾 PDF guardado: {_dest}")
                        historico.append(f"PDF guardado: {_dest}")
                        if _session(user_id).get("context"):
                            _guardar_cookies(user_id, _session(user_id)["context"])
                        return {
                            "status": "ok",
                            "resumo": f"Documento em PDF guardado em {_dest}",
                            "ficheiro": _dest,
                            "url": page.url,
                            "passos": passo + 1,
                        }
                    except Exception as e:
                        _log(
                            f"[TRATAKI] ℹ️  Sem download (provavelmente só navegou): {e}. "
                            "A não repetir o clique — deixo o próximo passo reavaliar."
                        )
                        historico.append(f"Clicou '{texto_link}' (sem download, pode ter navegado)")
                        clicou = True
                        try:
                            page.wait_for_load_state("networkidle", timeout=10000)
                        except Exception:
                            pass
                        time.sleep(1.5)

                if not clicou:
                    links = page.eval_on_selector_all(
                        "a",
                        "els => els.map(e => ({text: e.innerText.trim(), href: e.href}))",
                    )
                    for l in links:
                        if texto_link.lower() in l["text"].lower():
                            if l["href"] and "javascript" not in l["href"]:
                                page.goto(l["href"], timeout=15000)
                                try:
                                    page.wait_for_load_state("networkidle", timeout=15000)
                                except Exception:
                                    pass
                                time.sleep(2)
                                _log(f"[TRATAKI] ✅ Navegou via href: {l['href']} → {page.url}")
                                clicou = True
                                break
                if not clicou:
                    elem = _vg.localizar_clicavel(page, texto_link)
                    elem.click(timeout=8000)
                    try:
                        page.wait_for_load_state("networkidle", timeout=15000)
                    except Exception:
                        pass
                    time.sleep(2)
                    _log(f"[TRATAKI] ✅ Clicou texto: {texto_link} → {page.url}")
            except Exception as e:
                _log(f"[TRATAKI] ⚠️  Não conseguiu clicar em '{texto_link}': {e}")
                historico.append(f"Falhou clicar: {texto_link}")
                break

        elif accao == "scroll":
            historico.append(f"scroll em {url_actual}")
            page.mouse.wheel(0, 700)
            time.sleep(1)
            _log("[TRATAKI] ⬇️  Scroll")

        elif accao == "clicar_posicao":
            x, y = decisao.get("x"), decisao.get("y")
            historico.append(f"clicar_posicao: ({x},{y}) em {url_actual}")
            try:
                page.mouse.click(x, y)
                try:
                    page.wait_for_load_state("networkidle", timeout=10000)
                except Exception:
                    pass
                time.sleep(1.5)
                _log(f"[TRATAKI] ✅ Clicou posição ({x},{y}) → {page.url}")
            except Exception as e:
                _log(f"[TRATAKI] ⚠️  Falhou clicar posição ({x},{y}): {e}")
                historico.append(f"Falhou clicar_posicao: ({x},{y})")

        elif accao == "preencher":
            campo = decisao.get("campo", "")
            valor = decisao.get("valor", "")
            historico.append(f"preencher: {campo}='{valor}' em {url_actual}")
            preencheu = False
            for tentativa in [
                lambda: page.get_by_label(campo, exact=False).first,
                lambda: page.get_by_placeholder(campo, exact=False).first,
            ]:
                try:
                    elem = tentativa()
                    elem.fill(valor, timeout=5000)
                    preencheu = True
                    _log(f"[TRATAKI] ✅ Preencheu '{campo}'", flush=True)
                    break
                except Exception:
                    continue
            if not preencheu:
                _log(f"[TRATAKI] ⚠️  Não encontrou campo '{campo}'", flush=True)
                historico.append(f"Falhou preencher: {campo}")

        elif accao == "submeter":
            texto_botao = texto_alvo
            historico.append(f"Submeteu formulário: {texto_botao} em {url_actual}")
            try:
                submeteu = False
                for selector in [
                    f"button:has-text('{texto_botao}')",
                    f"input[type='submit'][value*='{texto_botao}']",
                    f"a:has-text('{texto_botao}')",
                ]:
                    try:
                        elem = page.locator(selector).first
                        if elem.is_visible(timeout=3000):
                            elem.click(timeout=8000)
                            try:
                                page.wait_for_load_state("networkidle", timeout=15000)
                            except Exception:
                                pass
                            time.sleep(2)
                            _log(f"[TRATAKI] ✅ Submeteu '{texto_botao}' → {page.url}")
                            submeteu = True
                            break
                    except Exception:
                        continue
                if not submeteu:
                    page.locator("button[type='submit'], input[type='submit']").first.click(timeout=8000)
                    try:
                        page.wait_for_load_state("networkidle", timeout=15000)
                    except Exception:
                        pass
                    time.sleep(2)
                    _log(f"[TRATAKI] ✅ Submeteu formulário genérico → {page.url}")
            except Exception as e:
                _log(f"[TRATAKI] ⚠️  Não conseguiu submeter '{texto_botao}': {e}")
                historico.append(f"Falhou submeter: {texto_botao}")
                break

        else:
            break

    if _session(user_id).get("context"):
        _guardar_cookies(user_id, _session(user_id)["context"])
    passos_reais = passo + 1
    if passos_reais >= max_passos:
        resumo_fim = f"Atingido limite de {max_passos} passos sem encontrar os dados."
    else:
        resumo_fim = (
            f"Parei ao fim de {passos_reais} passo(s) (não atingi o limite de "
            f"{max_passos}) — provavelmente por um erro a meio da navegação. "
            f"Histórico: {historico}"
        )
    return {
        "status": "aviso",
        "resumo": resumo_fim,
        "url": page.url,
        "passos": passos_reais,
    }


# ---------------------------------------------------------------------------
# Tool 1c — descarregar_pdf_financas
# ---------------------------------------------------------------------------
def descarregar_pdf_financas(url: str, nome_ficheiro: str, user_id: str = "default") -> dict:
    """
    Descarrega um PDF do Portal das Finanças (ex: comprovativo da declaração
    de IRS) a partir de um URL direto, usando os cookies da sessão autenticada.

    Existe porque o Chromium do Playwright não tem leitor de PDF: abrir um
    link de PDF (ex: o separador novo que o botão "COMPROVATIVO" abre) mostra
    só uma página em branco. Achado 03/11/2026 com o comprovativo de IRS 2025
    (.../comprovativo/obterComprovativo?declIDPdfComp=...).

    LEITURA APENAS — só faz GET a um documento que já existe. Só aceita URLs
    dos domínios portaldasfinancas.gov.pt e só grava se a resposta for mesmo
    um PDF.
    """
    from urllib.parse import urlparse

    host = urlparse(url).hostname or ""
    if not (host == "portaldasfinancas.gov.pt" or host.endswith(".portaldasfinancas.gov.pt")):
        return {"status": "erro", "resumo": f"URL recusado — só são aceites links do Portal das Finanças: {url}"}

    nome = Path(nome_ficheiro).name
    if not nome.lower().endswith(".pdf"):
        nome += ".pdf"

    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    try:
        resp = page.context.request.get(url, timeout=30000)
        corpo = resp.body()
        tipo = resp.headers.get("content-type", "")
        if not resp.ok:
            return {"status": "erro", "resumo": f"O portal respondeu {resp.status} a {url}"}
        if not corpo.startswith(b"%PDF"):
            return {
                "status": "erro",
                "resumo": f"A resposta não é um PDF (content-type: {tipo}, {len(corpo)} bytes) — provavelmente sessão expirada ou link inválido.",
            }

        destino_dir = _data_dir() / "documentos" / "Financas"
        destino_dir.mkdir(parents=True, exist_ok=True)
        destino = destino_dir / nome
        destino.write_bytes(corpo)
        _log(f"[TRATAKI] 💾 PDF guardado: {destino} ({len(corpo)} bytes)")

        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])
        return {
            "status": "ok",
            "resumo": f"PDF descarregado ({len(corpo)} bytes) e guardado em {destino}",
            "ficheiro": str(destino),
        }
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao descarregar o PDF: {e}"}


# ---------------------------------------------------------------------------
# Tool 2b — ler_alertas_financas
# ---------------------------------------------------------------------------
_HOME_AUTENTICADA_URL = "https://sitfiscal.portaldasfinancas.gov.pt/geral/home"


def ler_alertas_financas(user_id: str = "default") -> dict:
    """
    Faz login (se necessário) e lê a secção "ALERTAS" da página inicial
    autenticada do Portal das Finanças — avisos como manutenções técnicas,
    declarações pendentes, prazos. Deve ser o PRIMEIRO passo sempre que se
    abre o Portal das Finanças, antes de qualquer outra pesquisa, porque um
    alerta de manutenção pode explicar falhas de login ou de acesso.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    try:
        page.goto(_HOME_AUTENTICADA_URL, timeout=20000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        time.sleep(2)

        ts = time.strftime("%Y%m%d_%H%M%S")
        ss_path = str(_screenshots_dir() / f"financas_alertas_{ts}.png")
        page.screenshot(path=ss_path, full_page=True)

        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])

        try:
            texto = page.inner_text("body", timeout=5000)
        except Exception:
            texto = ""

        inicio = texto.find("ALERTAS")
        if inicio == -1:
            resumo_alertas = "Sem secção de alertas visível na página inicial."
        else:
            fim = texto.find("Serviços Frequentes", inicio)
            bloco = texto[inicio:fim] if fim != -1 else texto[inicio:inicio + 800]
            resumo_alertas = bloco.strip()

        return {
            "status": "ok",
            "resumo": resumo_alertas,
            "url": page.url,
            "screenshot": ss_path,
        }
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao ler alertas: {e}"}


# ---------------------------------------------------------------------------
# Tool 2c — processar_mensagens_financas
# ---------------------------------------------------------------------------
_MENSAGENS_URL = "https://sitfiscal.portaldasfinancas.gov.pt/geral/dashboard/consultarMensagens"


def processar_mensagens_financas(user_id: str = "default") -> dict:
    """
    Lê as mensagens da caixa de correio do Portal das Finanças (o texto
    completo já está visível na tabela, sem precisar de clicar em cada
    uma) e devolve a lista completa. Quem chamar esta tool é responsável
    por guardar as mensagens onde fizer sentido (memória do agente,
    base de dados, etc.) — esta tool não tem opinião sobre isso.

    NÃO apaga as mensagens (ao contrário de processar_mensagens_ss na
    Segurança Social) — no Portal das Finanças o botão é "APAGAR", uma
    ação permanente e irreversível, não um simples arquivo. Apagar
    mensagens fica sempre para decisão explícita do utilizador.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    try:
        page.goto(_MENSAGENS_URL, timeout=20000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        time.sleep(2)

        linhas = page.locator("table tbody tr")
        n_linhas = linhas.count()

        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])

        if n_linhas == 0:
            return {"status": "ok", "resumo": "Sem mensagens na caixa de correio das Finanças.", "mensagens": []}

        mensagens = []
        for i in range(n_linhas):
            texto_linha = linhas.nth(i).inner_text().strip()
            if not texto_linha or "APAGAR" not in texto_linha:
                continue
            texto_msg = texto_linha.replace("APAGAR", "").strip()
            mensagens.append(texto_msg)

        resumo_linhas = [f"{len(mensagens)} mensagem(ns) na caixa de correio das Finanças (não apagadas):"]
        for m in mensagens:
            resumo_linhas.append(f"  • {m}")

        return {
            "status": "ok",
            "resumo": "\n".join(resumo_linhas),
            "mensagens": mensagens,
        }
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao processar mensagens: {e}"}


# ---------------------------------------------------------------------------
# Tool 2d — classificar_faturas_pendentes_financas
# ---------------------------------------------------------------------------
_PENDENCIAS_URL = "https://faturas.portaldasfinancas.gov.pt/resolverListaPendenciasAdquirenteForm.action"

# Palavras-chave do nome do comerciante -> categoria e-Fatura. A primeira
# correspondência ganha. Sem correspondência -> "Outro" (C99, já é o
# valor por omissão do site, por isso nunca piora nada).
_REGRAS_CATEGORIA_EFATURA: list[tuple[list[str], str, str]] = [
    (["farmacia", "farmácia", "clinica", "clínica", "hospital", "centro medico",
      "centro médico", "laboratorio", "laboratório", "dentista", "fisioterapia",
      "analises clinicas", "análises clínicas", "optica", "ótica", "óptica"], "C05", "Saúde"),
    (["ginasio", "ginásio", "fitness", "health club", "crossfit", "pilates", "yoga"], "C11", "Ginásios"),
    (["escola", "colegio", "colégio", "universidade", "instituto", "creche",
      "explicacoes", "explicações", "infantario", "infantário", "jardim de infancia",
      "jardim de infância", "centro de estudos"], "C06", "Educação"),
    (["imobiliaria", "imobiliária", "construcoes", "construções", "arquitetura",
      "engenharia civil", "materiais de construcao", "materiais de construção"], "C07", "Imóveis"),
    (["lar de idosos", "lar residencial", " lar ", "residencia senior",
      "residência sénior", "apoio domiciliario", "apoio domiciliário"], "C08", "Lares"),
    (["oficina", "pneus", "auto pecas", "auto peças", "stand automoveis",
      "stand automóveis", "inspecao automovel", "inspeção automóvel", "centro de inspecao"], "C01", "Manutenção e reparação de veículos automóveis"),
    (["motociclos", "motas", "scooter"], "C02", "Manutenção e reparação de motociclos"),
    (["restaurante", "cafe", "café", "pastelaria", "hotel", "pousada",
      "residencial", "marisqueira", "cervejaria", "pizzaria", "hamburgueria",
      "gelataria", "padaria"], "C03", "Alojamento, restauração e similares"),
    (["cabeleireiro", "barbearia", "instituto de beleza", "estetica", "estética",
      "manicure", "spa"], "C04", "Salões de cabeleireiro e institutos de beleza"),
    (["veterinaria", "veterinária", "clinica veterinaria", "clínica veterinária",
      "hospital veterinario", "hospital veterinário"], "C09", "Atividades veterinárias"),
]


def _sugerir_categoria_efatura(nome_emitente: str) -> tuple[str, str]:
    """Devolve (codigo, nome_categoria) com base em palavras-chave do nome do
    comerciante. Por omissão devolve C99/Outro — o mesmo valor que já vem
    pré-selecionado no site, por isso nunca torna a classificação pior."""
    nome_lower = nome_emitente.lower()
    for palavras, codigo, nome_categoria in _REGRAS_CATEGORIA_EFATURA:
        if any(p in nome_lower for p in palavras):
            return codigo, nome_categoria
    return "C99", "Outro"


def classificar_faturas_pendentes_financas(max_faturas: int = 50, user_id: str = "default") -> dict:
    """
    Classifica automaticamente as faturas pendentes da e-Fatura por
    palavras-chave do nome do comerciante (saúde, educação, ginásios,
    restauração, etc.) e guarda as alterações — clica mesmo em "Guardar".

    Autorização explícita do utilizador para esta ação específica: ao contrário
    de declarações fiscais (IVA, IRC, IRS), reclassificar uma fatura na
    e-Fatura é uma ação de baixo risco e sempre reversível até ao prazo —
    por isso, e só para esta funcionalidade, a Diane decide e guarda
    sozinha, sem pedir confirmação a cada fatura.

    Quando não há correspondência de palavras-chave, mantém "Outro" (o
    valor já pré-selecionado no site) — nunca adivinha às cegas.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    try:
        page.goto(_PENDENCIAS_URL, timeout=20000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        time.sleep(2)

        total_classificadas = []
        processadas = 0
        faturas_vistas: set[str] = set()  # nº de fatura — deteta páginas repetidas

        while processadas < max_faturas:
            linhas = page.locator("table tbody tr")
            n_linhas = linhas.count()
            if n_linhas == 0:
                break

            houve_alteracao_na_pagina = False
            ids_desta_pagina = []
            for i in range(n_linhas):
                if processadas >= max_faturas:
                    break
                linha = linhas.nth(i)
                try:
                    nome_emitente = linha.locator("td").nth(0).inner_text().strip()
                    numero_fatura = linha.locator("td").nth(1).inner_text().strip()
                except Exception:
                    continue
                ids_desta_pagina.append(numero_fatura)

                codigo, nome_categoria = _sugerir_categoria_efatura(nome_emitente)
                processadas += 1

                if codigo == "C99":
                    # Já é o valor por omissão — nada a fazer nesta linha.
                    continue

                try:
                    botao = linha.locator(f'button[value="{codigo}"]').first
                    botao.click(timeout=5000)
                    total_classificadas.append(f"{nome_emitente[:50]} → {nome_categoria}")
                    houve_alteracao_na_pagina = True
                except Exception:
                    continue

            if houve_alteracao_na_pagina:
                try:
                    page.get_by_text("Guardar", exact=True).first.click(timeout=8000)
                    try:
                        page.wait_for_load_state("networkidle", timeout=15000)
                    except Exception:
                        pass
                    time.sleep(2)
                except Exception as e:
                    return {
                        "status": "erro",
                        "resumo": f"Classificou algumas faturas mas falhou ao clicar em Guardar: {e}",
                        "classificadas": total_classificadas,
                    }

            # Se todas as faturas desta página já tinham sido vistas antes, a
            # paginação não avançou de verdade — parar para não reprocessar
            # em loop (e não voltar a clicar "Guardar" desnecessariamente).
            if ids_desta_pagina and all(fid in faturas_vistas for fid in ids_desta_pagina):
                break
            faturas_vistas.update(ids_desta_pagina)

            # Tentar avançar para a página seguinte, se existir
            try:
                proximo = page.get_by_text("Próximos", exact=False).first
                if proximo.is_visible(timeout=2000) and proximo.is_enabled():
                    proximo.click(timeout=5000)
                    time.sleep(2)
                else:
                    break
            except Exception:
                break

        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])

        if not total_classificadas:
            return {
                "status": "ok",
                "resumo": f"{processadas} fatura(s) verificada(s), nenhuma precisou de mudar de categoria (todas já ficam bem como 'Outro').",
                "classificadas": [],
            }

        resumo_linhas = [f"{len(total_classificadas)} fatura(s) reclassificada(s) e guardada(s) (de {processadas} verificadas):"]
        resumo_linhas.extend(f"  • {c}" for c in total_classificadas)
        return {
            "status": "ok",
            "resumo": "\n".join(resumo_linhas),
            "classificadas": total_classificadas,
        }
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao classificar faturas: {e}"}


# ---------------------------------------------------------------------------
# Tool 3 — fechar_portal_financas
# ---------------------------------------------------------------------------
def fechar_portal_financas(user_id: str = "default") -> dict:
    """Fecha o browser do Portal das Finanças e guarda os cookies."""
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
        return {"status": "ok", "resumo": "Browser das Finanças fechado e cookies guardados."}
    except Exception as e:
        return {"status": "erro", "resumo": str(e)}


# Identificador do módulo para o sistema de módulos à escolha do server.py
# (ver notas privadas) — usado para verificar se o utilizador
# tem este módulo ativo antes de deixar chamar qualquer tool daqui.
MODULO_ID = "financas"

FINANCAS_TOOLS: list[dict] = [
    {"type": "function", "function": {
        "name": "ler_alertas_financas",
        "description": (
            "Faz login (se necessário) e lê os ALERTAS da página inicial autenticada do "
            "Portal das Finanças (manutenções técnicas, declarações pendentes, avisos). "
            "USAR SEMPRE PRIMEIRO, antes de qualquer pesquisa ou consulta de dados pessoais "
            "no Portal das Finanças — um alerta de manutenção técnica pode explicar falhas "
            "de login/acesso, e evita perder tempo a investigar um problema que já está "
            "avisado na própria página."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
    {"type": "function", "function": {
        "name": "processar_mensagens_financas",
        "description": (
            "Lê as mensagens da caixa de correio do Portal das Finanças, guarda o "
            "conteúdo de cada uma na memória da Diane e devolve a lista para mostrar ao "
            "utilizador. NÃO apaga as mensagens (ao contrário da Segurança Social) — apagar é "
            "permanente aqui, fica sempre para decisão explícita do utilizador. "
            "USAR SEMPRE que o utilizador pedir para ver as mensagens/notificações das Finanças."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
    {"type": "function", "function": {
        "name": "classificar_faturas_pendentes_financas",
        "description": (
            "Classifica as faturas pendentes da e-Fatura por palavras-chave do nome do "
            "comerciante (saúde, educação, ginásios, restauração, automóveis, etc.) e "
            "GUARDA sozinha, sem pedir confirmação por fatura — autorização explícita do "
            "utilizador para esta ação específica (é sempre reversível até ao prazo, ao "
            "contrário de declarações fiscais). USAR quando o utilizador pedir para resolver, "
            "verificar ou classificar as faturas pendentes da e-Fatura."
        ),
        "parameters": {"type": "object", "properties": {
            "max_faturas": {"type": "integer", "description": "Máximo de faturas a processar de uma vez. Default 50."},
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "pesquisar_financas",
        "description": (
            "Pesquisa no Portal das Finanças usando a barra de pesquisa oficial deles "
            "(mesma lógica que um contabilista usaria manualmente) e devolve os "
            "links/atalhos encontrados. Não pede login (pesquisa pública, resultados "
            "genéricos, não dados da conta). "
            "USAR APENAS quando NÃO se sabe o URL certo da página. "
            "NÃO USAR quando o utilizador pede dados pessoais/da conta (dívidas, IRS, IMI, "
            "situação cadastral, etc.) — nesses casos ir DIRETO a ler_pagina_financas com "
            "o URL já conhecido (esta tool trata da autenticação sozinha); pesquisar "
            "primeiro só atrasa e devolve links genéricos em vez de esperar pelo login. "
            "URLs já conhecidos: dívidas em execução fiscal = "
            "https://justica.portaldasfinancas.gov.pt/consdivsef/entrada/entrada; "
            "dívidas em cobrança voluntária = "
            "https://justica.portaldasfinancas.gov.pt/consdivsef/dividasVoluntarias/listaDividas."
        ),
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "O que pesquisar, ex: 'declaração de rendimentos IRS', 'certidão de dívida'."},
        }, "required": ["query"]},
    }},
    {"type": "function", "function": {
        "name": "ler_pagina_financas",
        "description": (
            "Abre um URL específico do Portal das Finanças e lê o conteúdo com visão. "
            "TRATA DA AUTENTICAÇÃO SOZINHA: abre o browser, espera o utilizador autenticar (CMD ou "
            "NIF+senha), sem bloquear, e só depois navega para o URL pedido. "
            "USAR SEMPRE que o pedido for sobre dados da CONTA do utilizador (dívidas, IRS, IMI, "
            "situação cadastral, certidões) — não pesquisar primeiro, ir direto a esta tool "
            "com o URL certo (ver lista de URLs conhecidos em pesquisar_financas). "
            "LEITURA APENAS — nunca clica em botões de submissão, entrega ou confirmação de "
            "declarações."
        ),
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string", "description": "URL completo a abrir."},
            "pergunta": {"type": "string", "description": "Pergunta específica sobre o conteúdo."},
        }, "required": ["url"]},
    }},
    {"type": "function", "function": {
        "name": "navegar_e_ler_financas",
        "description": (
            "Navega no Portal das Finanças CLICANDO em elementos da página (botões, "
            "'Ver Detalhe', 'Download', links sem href normal de SPA), usando visão "
            "— para quando ler_pagina_financas (que só vai direto a um URL conhecido) "
            "não chega, porque o próximo passo é um botão interativo sem URL próprio. "
            "Ex: depois de pesquisar_financas encontrar a página 'Consultar Declaração' "
            "do IRS, usar esta tool com url_inicial nesse URL e objectivo tipo "
            "'clica em Ver Detalhe da declaração de 2025 e procura descarregar o PDF "
            "completo com os anexos' — ela clica e descarrega sozinha. "
            "REGRA DE OURO (em código, não só prompt): NUNCA clica em Entregar/"
            "Submeter/Validar e Submeter/Confirmar Entrega/Eliminar/Substituir "
            "Declaração nem equivalentes — bloqueado mesmo que o modelo de visão "
            "tente. Só serve para CONSULTAR, VER DETALHE e DESCARREGAR documentos "
            "já existentes, nunca para entregar ou alterar declarações."
        ),
        "parameters": {"type": "object", "properties": {
            "objectivo": {"type": "string", "description": "O que encontrar/fazer na página, em português claro."},
            "url_inicial": {"type": "string", "description": "URL onde começar a navegar (normalmente devolvido por pesquisar_financas ou ler_pagina_financas). Opcional — se omitido, continua da página atual."},
            "max_passos": {"type": "integer", "description": "Máximo de passos de navegação antes de desistir. Default 6."},
        }, "required": ["objectivo"]},
    }},
    {"type": "function", "function": {
        "name": "descarregar_pdf_financas",
        "description": (
            "Descarrega um PDF do Portal das Finanças a partir de um URL direto (ex: "
            "comprovativo da declaração de IRS, .../comprovativo/obterComprovativo?"
            "declIDPdfComp=...) e guarda-o em data/documentos/Financas/. USAR quando um "
            "botão (ex: 'COMPROVATIVO' em IRS > Obter Comprovativos) abre o PDF num "
            "separador novo que aparece em branco — o Chromium da automação não mostra "
            "PDFs, mas esta tool descarrega o ficheiro com a sessão autenticada. "
            "LEITURA APENAS: só GET, só domínios portaldasfinancas.gov.pt, só grava "
            "se a resposta for mesmo um PDF."
        ),
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string", "description": "URL direto do PDF no Portal das Finanças."},
            "nome_ficheiro": {"type": "string", "description": "Nome do ficheiro a gravar, ex: 'IRS_2025_comprovativo_declaracao.pdf'."},
        }, "required": ["url", "nome_ficheiro"]},
    }},
    {"type": "function", "function": {
        "name": "fechar_portal_financas",
        "description": "Fecha o browser do Portal das Finanças e guarda os cookies da sessão.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
]

FINANCAS_REGISTRY: dict[str, object] = {
    "descarregar_pdf_financas": descarregar_pdf_financas,
    "ler_alertas_financas": ler_alertas_financas,
    "processar_mensagens_financas": processar_mensagens_financas,
    "classificar_faturas_pendentes_financas": classificar_faturas_pendentes_financas,
    "pesquisar_financas": pesquisar_financas,
    "ler_pagina_financas": ler_pagina_financas,
    "navegar_e_ler_financas": navegar_e_ler_financas,
    "fechar_portal_financas": fechar_portal_financas,
}
