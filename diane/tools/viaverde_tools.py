# diane/tools/viaverde_tools.py
"""
Via Verde (www.viaverde.pt, área "Minha Via Verde") — leitura, com sessão
persistente. Módulo novo, pedido pelo utilizador em 04/11/2026: continuava a
receber faturas/extratos da Via Verde depois de (segundo ele) ter pedido a
baixa do contrato — objetivo inicial é conseguir consultar o estado real do
contrato, utilizações por pagar e extratos, diretamente no site.

REGRA DE OURO (mesmo princípio dos outros módulos financeiros — Finanças):
Este módulo nasce SÓ DE LEITURA. Não existe aqui nenhuma tool que cancele
contrato, altere dados de pagamento, ou confirme pagamentos — qualquer ação
desse tipo tem de ser pedida explicitamente pelo utilizador, numa tool própria,
com confirmação humana por chamada, nunca encadeada automaticamente.
"""
from __future__ import annotations
import os
import sys
import time

from diane.tools import login_espera as _le
import json
from concurrent.futures import ThreadPoolExecutor


def _log(*args, **kwargs) -> None:
    """
    Como print(), mas sempre para stderr — NUNCA stdout.

    Mesma razão que em financas_tools.py: server.py corre por stdio, o
    stdout do processo É o canal de transporte do protocolo MCP. Qualquer
    print() normal (ou uma exceção do Playwright com "Call log:" embutido)
    corrompe esse canal do lado do cliente. Ver docs/ARQUITETURA.md.
    """
    kwargs.setdefault("file", sys.stderr)
    kwargs.setdefault("flush", True)
    print(*args, **kwargs)


from pathlib import Path
from typing import Optional

# Thread dedicada PRÓPRIA — mesmo motivo que todos os outros módulos
# (Playwright síncrono só suporta um sync_playwright() vivo por thread).
_VIAVERDE_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vv-browser")


def executar_no_browser_thread(fn, *args, **kwargs):
    """Executa fn sempre na mesma thread dedicada ao browser da Via Verde."""
    _pendente = _le.recusar_se_pendente(MODULO_ID)
    if _pendente is not None:
        return _pendente
    return _VIAVERDE_EXECUTOR.submit(fn, *args, **kwargs).result()


_HEADLESS = os.getenv("TRATAKI_HEADLESS", "false").lower() == "true"
_VIEWPORT = {"width": 1280, "height": 2000}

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
    if _HEADLESS:
        context = browser.new_context(viewport=_VIEWPORT, user_agent=_USER_AGENT, locale="pt-PT", **kwargs)
    else:
        context = browser.new_context(no_viewport=True, user_agent=_USER_AGENT, locale="pt-PT", **kwargs)
    context.add_init_script(_STEALTH_INIT_SCRIPT)
    return context


_SESSIONS: dict[str, dict] = {}


def _session(user_id: str) -> dict:
    return _SESSIONS.setdefault(
        user_id, {"browser": None, "page": None, "_pw": None, "context": None}
    )


_BASE_URL = "https://www.viaverde.pt"
# URL dado pelo utilizador 04/11/2026 — entrada na área de cliente ("Minha Via
# Verde"), com returnurl para a página de início depois do login.
_LOGIN_URL = f"{_BASE_URL}/particulares/?returnurl=%2fparticulares%2fminha-via-verde%2finicio"
_HOME_URL = f"{_BASE_URL}/particulares/minha-via-verde/inicio"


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
    return d / "viaverde_cookies.json"


def _sessao_autenticada(page) -> bool:
    """
    Verifica autenticação real na Via Verde. Heurística genérica (site
    ainda não mapeado ao pormenor) — procura sinais claros de sessão
    iniciada/terminada em vez de depender de um único texto exato.
    """
    try:
        texto = page.inner_text("body", timeout=5000)
        texto_lower = texto.lower()
        sinais_autenticado = ["terminar sessão", "minha via verde", "a minha área", "sair"]
        sinais_login = ["iniciar sessão", "entrar", "esqueceu-se da palavra-passe", "palavra-passe"]
        tem_autenticado = any(s in texto_lower for s in sinais_autenticado)
        tem_login = any(s in texto_lower for s in sinais_login)
        # Página de login tem SEMPRE um campo de password visível — sinal
        # mais fiável do que o texto, que pode aparecer em ambos os estados
        # (ex: "esqueceu-se da palavra-passe" existe também depois de logado).
        try:
            tem_campo_password = page.locator("input[type='password']").first.is_visible(timeout=1500)
        except Exception:
            tem_campo_password = False
        if tem_campo_password:
            return False
        if tem_autenticado and not tem_login:
            return True
        return False
    except Exception:
        return False


def _guardar_cookies(user_id: str, context) -> None:
    cookies = context.cookies()
    from .vault import guardar_cookies_utilizador
    guardar_cookies_utilizador(user_id, _cookies_path(user_id), cookies)
    _log(f"[TRATAKI] 🍪 Cookies da Via Verde guardados ({len(cookies)} cookies)")


def _carregar_cookies(user_id: str, context) -> bool:
    p = _cookies_path(user_id)
    from .vault import carregar_cookies_utilizador
    cookies = carregar_cookies_utilizador(user_id, p)
    if cookies is None:
        return False
    try:
        context.add_cookies(cookies)
        _log(f"[TRATAKI] 🍪 Cookies da Via Verde carregados ({len(cookies)} cookies)")
        return True
    except Exception:
        return False


def _garantir_sessao(user_id: str = "default"):
    """Sessão COM login — usada por todas as tools deste módulo."""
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
        _log("[TRATAKI] 🔄 A verificar sessão guardada (Via Verde)...")
        page.goto(_HOME_URL, timeout=15000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            _log("[TRATAKI] ⚠️  networkidle não atingido — a continuar")

        autenticado_cookies = False
        for _ in range(4):
            time.sleep(2)
            if _sessao_autenticada(page):
                autenticado_cookies = True
                break

        if autenticado_cookies:
            _log("[TRATAKI] ✅ Sessão da Via Verde restaurada automaticamente")
            return page
        _log("[TRATAKI] ⚠️  Sessão da Via Verde expirada — é necessário fazer login")

    _le.ir_para_login(page, _LOGIN_URL)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    _log("\n[TRATAKI] 🌐 Browser aberto — Via Verde")
    _log("[TRATAKI] 📝 FAZ O LOGIN (email/NIF + palavra-passe)")
    _log("[TRATAKI] ⏳ A aguardar autenticação (sem precisar de ENTER)...")

    timeout_login_s = 600
    autenticado = _le.esperar_login(page, modulo=MODULO_ID, portal="Via Verde",
                                    verificar=_sessao_autenticada, timeout_s=timeout_login_s, log=_log)

    if not autenticado:
        raise RuntimeError(
            f"Passaram {timeout_login_s}s e não detetei autenticação concluída na Via "
            "Verde. O browser continua aberto — tenta autenticar e pede-me para "
            "verificar de novo."
        )
    _log("[TRATAKI] ✅ Autenticação na Via Verde detetada!")
    page.goto(_HOME_URL, timeout=15000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    time.sleep(2)
    _guardar_cookies(user_id, context)
    return page


# ---------------------------------------------------------------------------
# Tool 1 — abrir_portal_viaverde
# ---------------------------------------------------------------------------
def abrir_portal_viaverde(user_id: str = "default") -> dict:
    """
    Faz login (se necessário) e abre a área "Minha Via Verde". Usar sempre
    primeiro, antes de qualquer consulta — garante que a sessão está pronta.
    """
    try:
        page = _garantir_sessao(user_id)
        return {"status": "ok", "resumo": "Via Verde aberta e autenticada.", "url": page.url}
    except Exception as e:
        return {"status": "erro", "resumo": str(e)}


def _mapa_path(user_id: str) -> Path:
    d = _data_dir() / user_id
    d.mkdir(parents=True, exist_ok=True)
    return d / "viaverde_mapa_site.json"


# ---------------------------------------------------------------------------
# Tool 1b — mapear_viaverde
# ---------------------------------------------------------------------------
def mapear_viaverde(url: str = None, user_id: str = "default") -> dict:
    """
    Regista todos os links visíveis na página atual da Via Verde (ou num
    URL dado) em data/<user_id>/viaverde_mapa_site.json. Acumula por
    página — cada chamada acrescenta/atualiza a entrada dessa página no
    mapa, sem apagar páginas mapeadas antes.

    USAR PRIMEIRO, antes de navegar_e_ler_viaverde, sempre que for a
    primeira vez a explorar uma secção nova do site — dá uma lista exata
    de links/texto em vez de depender só de visão + scroll (mais rápido e
    mais fiável). Site ainda não mapeado ao pormenor (04/11/2026).
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    if url:
        page.goto(url if url.startswith("http") else f"{_BASE_URL}{url}", timeout=15000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        time.sleep(1.5)

    ts = time.strftime("%Y%m%d_%H%M%S")
    ss_path = str(_screenshots_dir() / f"viaverde_mapa_{ts}.png")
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

    caminho = _mapa_path(user_id)
    try:
        mapa = json.loads(caminho.read_text()) if caminho.exists() else {"paginas": {}}
    except (json.JSONDecodeError, OSError):
        mapa = {"paginas": {}}

    mapa["paginas"][page.url] = {
        "mapeado_em": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_links": len(unicos),
        "links": unicos,
        "screenshot": ss_path,
    }
    mapa["atualizado_em"] = time.strftime("%Y-%m-%d %H:%M:%S")
    caminho.write_text(json.dumps(mapa, ensure_ascii=False, indent=2))

    if _session(user_id).get("context"):
        _guardar_cookies(user_id, _session(user_id)["context"])

    return {
        "status": "ok",
        "resumo": f"Página {page.url} mapeada — {len(unicos)} links. Mapa tem {len(mapa['paginas'])} página(s) no total.",
        "url": page.url,
        "total_links": len(unicos),
        "links": unicos,
        "mapa_path": str(caminho),
        "screenshot": ss_path,
    }


# ---------------------------------------------------------------------------
# Tool 2 — ler_pagina_viaverde (LEITURA APENAS)
# ---------------------------------------------------------------------------
def ler_pagina_viaverde(
    url: str,
    pergunta: str = "O que está nesta página? Resume o conteúdo relevante.",
    user_id: str = "default",
) -> dict:
    """
    Navega para um URL específico da Via Verde e lê o conteúdo com visão.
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
        ss_path = str(_screenshots_dir() / f"viaverde_leitura_{ts}.png")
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
                    f"Texto extraído de uma página do site Via Verde (Portugal).\n"
                    f"URL: {page.url}\n\nPergunta: {pergunta}\n\n"
                    f"TEXTO DA PÁGINA:\n{texto_pagina}\n\n"
                    "REGRAS: lista todos os números/valores/datas/estados de contrato "
                    "concretos encontrados; distingue sempre 'contrato ativo' de "
                    "'contrato cancelado/suspenso'; nunca sugiras clicar em botões de "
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
# Tool 2b — ler_secao_viaverde (DETERMINÍSTICA: URLs fixos do mapa, texto do DOM,
# sem modelo de visão nem URLs adivinhados). 11/11/2026: o gpt-4o-mini inventou
# /minha-viaverde/pagamentos-em-falta (falta "/particulares") -> "Página não encontrada".
# ---------------------------------------------------------------------------
_SECOES_VIAVERDE = {
    "pagamentos_em_falta": "https://www.viaverde.pt/particulares/minha-via-verde/pagamentos-em-falta",
    "contratos": "https://www.viaverde.pt/particulares/minha-via-verde/contratos",
    "movimentos": "https://www.viaverde.pt/particulares/minha-via-verde/extratos-movimentos?tab=1",
    "extratos": "https://www.viaverde.pt/particulares/minha-via-verde/extratos-movimentos?&tab=0",
    "saldo": "https://www.viaverde.pt/particulares/minha-via-verde/saldo-via-verde",
}


def ler_secao_viaverde(secao: str, user_id: str = "default") -> dict:
    """Abre uma secção conhecida da Via Verde e devolve o TEXTO REAL da página (DOM).
    LEITURA APENAS. Secções: pagamentos_em_falta, contratos, movimentos, extratos, saldo."""
    url = _SECOES_VIAVERDE.get((secao or "").strip().lower())
    if not url:
        return {"status": "erro", "resumo": f"Secção desconhecida '{secao}'. Válidas: {', '.join(_SECOES_VIAVERDE)}."}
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
        texto = page.inner_text("body", timeout=5000)
        ss_path = str(_screenshots_dir() / f"viaverde_secao_{secao}_{time.strftime('%Y%m%d_%H%M%S')}.png")
        page.screenshot(path=ss_path, full_page=True)
        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])
        if "página não encontrada" in texto.lower():
            return {"status": "erro", "url": page.url, "resumo": "A Via Verde devolveu 'Página não encontrada' para esta secção (o URL mudou?).", "screenshot": ss_path}
        return {"status": "ok", "url": page.url, "texto_pagina": texto[:12000],
                "resumo": "Texto real da página (copiado do site, sem interpretação). Não inventar nada fora deste texto.",
                "screenshot": ss_path}
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro na leitura: {e}"}


# ---------------------------------------------------------------------------
# Tool 2b2 — ler_mensagens_viaverde (DETERMINÍSTICA, LEITURA APENAS)
# Abre o Centro de Mensagens, clica em cada mensagem (só para a ler) e grava o
# texto real em data/<user>/viaverde_textos/mensagem_<n>.txt. Serve para ver a
# data/motivo da desativação do identificador (11/11/2026).
# ---------------------------------------------------------------------------
def ler_mensagens_viaverde(user_id: str = "default") -> dict:
    """Lê o texto de cada mensagem do Centro de Mensagens da Via Verde. LEITURA APENAS."""
    url = _PAGINAS_MAPA["centro_mensagens"]
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}
    pasta = _data_dir() / user_id / "viaverde_textos"
    pasta.mkdir(parents=True, exist_ok=True)
    mensagens = []
    try:
        page.goto(url, timeout=20000, wait_until="domcontentloaded")
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        time.sleep(2)
        linhas = page.locator("tbody tr")
        total = linhas.count()
        if total == 0:
            return {"status": "erro", "resumo": "Não encontrei linhas de mensagens (sessão expirada ou layout mudou).",
                    "texto_pagina": page.inner_text("body", timeout=5000)[:3000]}
        for i in range(min(total, 10)):
            try:
                if i > 0:
                    page.goto(url, timeout=20000, wait_until="domcontentloaded")
                    time.sleep(2)
                linha = page.locator("tbody tr").nth(i)
                assunto = linha.inner_text(timeout=3000).strip()
                if _clique_e_proibido(assunto):
                    mensagens.append({"n": i, "assunto": assunto, "estado": "ignorada (palavra proibida)"})
                    continue
                # clica no assunto (leitura); tenta a 2.ª célula, senão a linha toda
                alvo = linha.locator("td").nth(1) if linha.locator("td").count() > 1 else linha
                alvo.click(timeout=5000)
                try:
                    page.wait_for_load_state("networkidle", timeout=8000)
                except Exception:
                    pass
                time.sleep(2)
                texto = page.inner_text("body", timeout=5000)
                ss = str(_screenshots_dir() / f"viaverde_mensagem_{i}_{time.strftime('%Y%m%d_%H%M%S')}.png")
                page.screenshot(path=ss, full_page=True)
                (pasta / f"mensagem_{i}.txt").write_text(texto, encoding="utf-8")
                mensagens.append({"n": i, "assunto": assunto[:120], "url": page.url,
                                  "texto_pagina": texto[:6000], "screenshot": ss})
            except Exception as e:
                mensagens.append({"n": i, "estado": f"erro: {str(e)[:100]}"})
        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])
        return {"status": "ok", "resumo": "Texto real das mensagens (copiado do site, sem interpretação).",
                "mensagens": mensagens}
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro na leitura: {e}", "mensagens": mensagens}


# ---------------------------------------------------------------------------
# Tool 2b3 — estado_conta_viaverde (DETERMINÍSTICA, LEITURA APENAS)
# Resumo de uma só chamada: contrato, identificadores, movimentos (180 dias),
# saldo e pagamentos em falta (clica só em "Ver pagamentos em falta" para LER).
# Extração por regex sobre o texto real do DOM. (11/11/2026)
# ---------------------------------------------------------------------------
def _txt_pagina(page, url: str) -> str:
    page.goto(url, timeout=20000, wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=8000)
    except Exception:
        pass
    time.sleep(1.5)
    return page.inner_text("body", timeout=5000)


def estado_conta_viaverde(user_id: str = "default") -> dict:
    """Resumo factual da conta Via Verde (contrato, veículos, movimentos, saldo,
    pagamentos em falta). LEITURA APENAS; nada é inventado: só texto copiado do site."""
    import re
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}
    r = {}
    try:
        t = _txt_pagina(page, _PAGINAS_MAPA["contratos"])
        r["contratos_texto"] = t[:1500]
        r["contratos_numeros"] = sorted(set(re.findall(r"\b5\d{8}\b", t)))
        r["pagamento_automatico_ativo"] = bool(re.search(r"ativ[ao]", t, re.I)) and "automático" in t.lower()
        t = _txt_pagina(page, _PAGINAS_MAPA["veiculos_identificadores"])
        r["veiculos_identificadores"] = "nenhum" if "não encontra veículos" in t.lower() else t[:1200]
        t = _txt_pagina(page, _PAGINAS_MAPA["movimentos"])
        r["movimentos_180_dias"] = t[:2500]
        r["movimentos_valores"] = re.findall(r"\d{2}/\d{2}/\d{4}.{0,120}?\d+,\d{2}\s*€", t, re.S)[:20]
        t = _txt_pagina(page, _PAGINAS_MAPA["saldo"])
        r["saldo"] = re.findall(r"-?\d+[.,]\d{2}\s*€", t)[:5]
        t = _txt_pagina(page, _PAGINAS_MAPA["pagamentos_em_falta"])
        try:  # clique só de leitura no botão do detalhe
            page.get_by_text("Ver pagamentos em falta", exact=False).first.click(timeout=4000)
            try:
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            time.sleep(2)
            t = page.inner_text("body", timeout=5000)
            r["pagamentos_em_falta_detalhe_lido"] = True
        except Exception:
            r["pagamentos_em_falta_detalhe_lido"] = False
        r["pagamentos_em_falta"] = t[:2500]
        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])
        return {"status": "ok", "resumo": "Estado real da conta (texto do site, sem interpretação).", **r}
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro na leitura: {e}", **r}


# ---------------------------------------------------------------------------
# Tool 2c — mapear_viaverde_completo (DETERMINÍSTICA, limitada no tempo)
# Visita os URLs conhecidos, grava links + texto real de cada página em
# data/<user>/viaverde_mapa_site.json e viaverde_textos/<secao>.txt.
# ---------------------------------------------------------------------------
_PAGINAS_MAPA = dict(_SECOES_VIAVERDE)
_PAGINAS_MAPA.update({
    "inicio": "https://www.viaverde.pt/particulares/minha-via-verde/inicio",
    "veiculos_identificadores": "https://www.viaverde.pt/particulares/minha-via-verde/veiculos-e-identificadores",
    "centro_mensagens": "https://www.viaverde.pt/particulares/minha-via-verde/centro-de-mensagens",
    "faturacao_repartida": "https://www.viaverde.pt/particulares/minha-via-verde/faturacao-repartida",
    "vouchers": "https://www.viaverde.pt/particulares/minha-via-verde/os-meus-vouchers",
    "movimentos_mes": "https://www.viaverde.pt/particulares/minha-via-verde/extratos-movimentos?tab=1&se=true&Year=2026&Month=11",
})


def mapear_viaverde_completo(user_id: str = "default") -> dict:
    """Percorre as páginas conhecidas (máx. 25 s cada) e regista links + texto real.
    LEITURA APENAS. Devolve o estado de cada página (ok / erro / 404)."""
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}
    pasta = _data_dir() / user_id / "viaverde_textos"
    pasta.mkdir(parents=True, exist_ok=True)
    caminho = _mapa_path(user_id)
    try:
        mapa = json.loads(caminho.read_text()) if caminho.exists() else {"paginas": {}}
    except (json.JSONDecodeError, OSError):
        mapa = {"paginas": {}}
    resultado = {}
    for nome, url in _PAGINAS_MAPA.items():
        inicio = time.time()
        try:
            page.goto(url, timeout=20000, wait_until="domcontentloaded")
            try:
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            time.sleep(1.5)
            texto = page.inner_text("body", timeout=5000)
            if "página não encontrada" in texto.lower():
                resultado[nome] = "404"
                continue
            (pasta / f"{nome}.txt").write_text(texto, encoding="utf-8")
            links = page.eval_on_selector_all(
                "a", "els => els.map(e => ({text: e.innerText.trim(), href: e.href}))")
            vistos, unicos = set(), []
            for l in links:
                if l["text"] and len(l["text"]) > 2 and "javascript" not in l["href"] and (l["text"], l["href"]) not in vistos:
                    vistos.add((l["text"], l["href"])); unicos.append(l)
            mapa["paginas"][page.url] = {"mapeado_em": time.strftime("%Y-%m-%d %H:%M:%S"),
                                         "total_links": len(unicos), "links": unicos, "secao": nome}
            resultado[nome] = f"ok ({len(texto)} car., {len(unicos)} links, {time.time()-inicio:.0f}s)"
        except Exception as e:
            resultado[nome] = f"erro: {str(e)[:80]}"
    mapa["atualizado_em"] = time.strftime("%Y-%m-%d %H:%M:%S")
    caminho.write_text(json.dumps(mapa, ensure_ascii=False, indent=2))
    if _session(user_id).get("context"):
        _guardar_cookies(user_id, _session(user_id)["context"])
    return {"status": "ok", "resumo": "Mapeamento concluído. Textos em " + str(pasta), "paginas": resultado}


# ---------------------------------------------------------------------------
# Tool 3 — navegar_e_ler_viaverde
# ---------------------------------------------------------------------------
# Mesma lista de palavras proibidas de clicar que o módulo das Finanças —
# este módulo nasceu já com a lição aprendida de 03/11/2026 (ver
# financas_tools.py e docs/ARQUITETURA.md).
_PALAVRAS_PROIBIDAS_CLIQUE = [
    "cancelar contrato", "cancelar adesão", "eliminar", "apagar",
    "confirmar pagamento", "pagar agora", "submeter pagamento",
    "alterar dados de pagamento", "adicionar cartão", "efetuar pagamento",
]


def _clique_e_proibido(texto: str) -> bool:
    t = texto.lower()
    return any(p in t for p in _PALAVRAS_PROIBIDAS_CLIQUE)


def navegar_e_ler_viaverde(
    objectivo: str,
    url_inicial: Optional[str] = None,
    max_passos: int = 6,
    user_id: str = "default",
) -> dict:
    """
    Navega na Via Verde usando visão — clica em links/botões/menus como um
    humano, para quando ler_pagina_viaverde (que só vai direto a um URL
    conhecido) não chega, porque o próximo passo é um botão/menu interativo.

    REGRA DE OURO (em código, não só prompt): NUNCA clica em "Cancelar
    Contrato", "Pagar Agora", "Confirmar Pagamento", "Alterar Dados de
    Pagamento" nem equivalentes — bloqueado em código
    (_clique_e_proibido). Só serve para CONSULTAR informação (contrato,
    utilizações por pagar, extratos).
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
        _log(f"\n[TRATAKI] 👁️  Via Verde passo {passo+1} — {url_actual}")

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        ss_path = str(_screenshots_dir() / f"viaverde_nav_{passo+1}_{ts}.png")
        page.screenshot(path=ss_path, full_page=False)

        with open(ss_path, "rb") as f:
            img_b64 = base64.standard_b64encode(f.read()).decode("utf-8")

        prompt = f"""És um agente que navega no site da Via Verde português (www.viaverde.pt, área "Minha Via Verde").
Objectivo: {objectivo}
URL actual: {url_actual}
Passo: {passo+1} de {max_passos}
Histórico: {historico}

REGRA ABSOLUTA: isto é um modo SÓ DE LEITURA. NUNCA escolhas clicar em
"Cancelar Contrato", "Pagar Agora", "Confirmar Pagamento", "Alterar Dados
de Pagamento", "Adicionar Cartão", "Eliminar" ou qualquer botão que pareça
submeter um pagamento, cancelar algo ou alterar dados sensíveis. Só podes
CONSULTAR informação (estado do contrato, utilizações por pagar, extratos,
faturas). Se o único caminho em frente for um desses botões proibidos,
usa "desistir".

Analisa o screenshot e responde em JSON com EXACTAMENTE um destes formatos:

Se precisas de clicar num link <a> ou botão/menu (ex: "Os Meus Contratos", "Faturação", "Movimentos"):
{{"accao": "clicar", "texto": "texto exacto do elemento a clicar", "motivo": "porquê"}}

Se precisas de clicar num botão de formulário de PESQUISA/FILTRO:
{{"accao": "submeter", "texto": "texto exacto do botão", "motivo": "porquê"}}

Se precisas de preencher um campo (ex: data, número de contrato):
{{"accao": "preencher", "campo": "texto do label/placeholder", "valor": "o que escrever", "motivo": "porquê"}}

Se não vês nada relevante mas a página pode continuar mais abaixo:
{{"accao": "scroll", "motivo": "porquê"}}

Se precisas de clicar num ícone sem texto, usa as coordenadas X/Y do CENTRO
tal como aparecem no screenshot (pixels, origem no canto superior esquerdo):
{{"accao": "clicar_posicao", "x": 123, "y": 456, "motivo": "porquê"}}

Se já tens os dados que precisas na página (estado do contrato, valores, datas):
{{"accao": "ler", "resumo": "resume os dados concretos que vês", "motivo": "dados encontrados"}}

Se não há forma de avançar sem violar a regra de só-leitura, ou se estás bloqueado:
{{"accao": "desistir", "resumo": "explica o que viste e porque não conseguiste", "motivo": "bloqueado"}}

Responde APENAS com o JSON, sem mais texto."""

        from diane.tools import visao_guard as _vg
        decisao = _vg.decidir(
            client, page, img_b64, prompt, portal="viaverde", data_dir=_data_dir(),
            objectivo=objectivo, passo=passo + 1, screenshot=ss_path, historico=historico,
        )
        if decisao is None:
            break

        accao = decisao.get("accao")

        if accao == "desistir" and not any("scroll" in h for h in historico):
            _log("[TRATAKI] 🔄 Ia desistir sem tentar scroll — a forçar scroll primeiro")
            accao = "scroll"

        texto_alvo = decisao.get("texto", "")
        if accao in ("clicar", "submeter") and _clique_e_proibido(texto_alvo):
            _log(f"[TRATAKI] 🛑 BLOQUEADO (regra de só-leitura): '{texto_alvo}'")
            return {
                "status": "aviso",
                "resumo": (
                    f"Bloqueado por regra de segurança: tentativa de clicar em "
                    f"'{texto_alvo}', que parece pagar/cancelar/alterar algo sensível. "
                    "Este módulo é só de leitura — não avancei. Se isto for mesmo "
                    "necessário, tem de ser feito manualmente pelo utilizador."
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

            _download_keywords = ["pdf", "download", "transferir", "comprovativo", "fatura", "extrato"]
            _is_download = any(k in texto_link.lower() for k in _download_keywords)

            try:
                clicou = False

                if _is_download:
                    try:
                        with page.expect_download(timeout=6000) as dl_info:
                            elem = _vg.localizar_clicavel(page, texto_link)
                            elem.click(timeout=8000)
                        download = dl_info.value
                        _docs_dir = _data_dir() / "documentos" / "ViaVerde"
                        _docs_dir.mkdir(parents=True, exist_ok=True)
                        ts_dl = datetime.now().strftime("%Y%m%d_%H%M%S")
                        _dest = str(_docs_dir / f"viaverde_{ts_dl}.pdf")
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
                    _log(f"[TRATAKI] ✅ Preencheu '{campo}'")
                    break
                except Exception:
                    continue
            if not preencheu:
                _log(f"[TRATAKI] ⚠️  Não encontrou campo '{campo}'")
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
# Tool 4 — descarregar_pdf_viaverde (LEITURA APENAS)
# ---------------------------------------------------------------------------
def descarregar_pdf_viaverde(url: str, nome_ficheiro: str, user_id: str = "default") -> dict:
    """
    Descarrega um PDF da Via Verde (ex: extrato/fatura) a partir de um URL
    direto, usando os cookies da sessão autenticada. Mesma razão de existir
    que descarregar_pdf_financas: o Chromium do Playwright não tem leitor
    de PDF embutido — um link de PDF aberto diretamente fica em branco.

    LEITURA APENAS. Só aceita URLs do domínio viaverde.pt (e subdomínios,
    ex: extracto.viaverde.pt) e só grava se a resposta for mesmo um PDF.
    """
    from urllib.parse import urlparse

    host = urlparse(url).hostname or ""
    if not (host == "viaverde.pt" or host.endswith(".viaverde.pt")):
        return {"status": "erro", "resumo": f"URL recusado — só são aceites links da Via Verde: {url}"}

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
            return {"status": "erro", "resumo": f"O site respondeu {resp.status} a {url}"}
        if not corpo.startswith(b"%PDF"):
            return {
                "status": "erro",
                "resumo": f"A resposta não é um PDF (content-type: {tipo}, {len(corpo)} bytes) — provavelmente sessão expirada ou link inválido.",
            }

        destino_dir = _data_dir() / "documentos" / "ViaVerde"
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
# Tool 5 — fechar_portal_viaverde
# ---------------------------------------------------------------------------
def fechar_portal_viaverde(user_id: str = "default") -> dict:
    """Fecha o browser da Via Verde e guarda os cookies."""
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
        return {"status": "ok", "resumo": "Browser da Via Verde fechado e cookies guardados."}
    except Exception as e:
        return {"status": "erro", "resumo": str(e)}


MODULO_ID = "viaverde"

VIAVERDE_TOOLS: list[dict] = [
    {"type": "function", "function": {
        "name": "abrir_portal_viaverde",
        "description": (
            "Faz login (se necessário) e abre a área 'Minha Via Verde' autenticada. "
            "USAR SEMPRE PRIMEIRO antes de qualquer consulta na Via Verde."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
    {"type": "function", "function": {
        "name": "mapear_viaverde",
        "description": (
            "Regista todos os links visíveis na página atual da Via Verde (ou num URL "
            "dado) num mapa acumulado do site. USAR PRIMEIRO, antes de "
            "navegar_e_ler_viaverde, ao explorar uma secção nova — dá uma lista exata "
            "de links/texto em vez de andar só por visão+scroll."
        ),
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string", "description": "URL a mapear. Opcional — por omissão mapeia a página atual."},
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "mapear_viaverde_completo",
        "description": (
            "Percorre todas as páginas conhecidas da Via Verde e grava links e texto real "
            "de cada uma em ficheiros. LEITURA APENAS. USAR quando o utilizador pedir para "
            "mapear o site da Via Verde."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
    {"type": "function", "function": {
        "name": "ler_secao_viaverde",
        "description": (
            "Abre uma secção CONHECIDA da Via Verde e devolve o texto real da página "
            "(sem visão, sem adivinhar URLs). USAR PRIMEIRO para: pagamentos_em_falta, "
            "contratos, movimentos, extratos, saldo. LEITURA APENAS."
        ),
        "parameters": {"type": "object", "properties": {
            "secao": {"type": "string", "enum": ["pagamentos_em_falta", "contratos", "movimentos", "extratos", "saldo"]},
        }, "required": ["secao"]},
    }},
    {"type": "function", "function": {
        "name": "ler_mensagens_viaverde",
        "description": (
            "Lê o texto de cada mensagem do Centro de Mensagens da Via Verde (ex.: "
            "'Desativação de Identificador' com data e motivo). LEITURA APENAS."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
    {"type": "function", "function": {
        "name": "estado_conta_viaverde",
        "description": (
            "Resumo da conta Via Verde numa só chamada: contrato, veículos/identificadores, "
            "movimentos, saldo e pagamentos em falta (lê o detalhe). USAR para 'como está a "
            "minha conta Via Verde' / 'tenho dívidas na Via Verde'. LEITURA APENAS."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
    {"type": "function", "function": {
        "name": "ler_pagina_viaverde",
        "description": (
            "Abre um URL específico da Via Verde e lê o conteúdo com visão. "
            "TRATA DA AUTENTICAÇÃO SOZINHA. USAR quando já se sabe o URL exato da "
            "página (ex: depois de navegar_e_ler_viaverde a ter descoberto). "
            "LEITURA APENAS."
        ),
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string", "description": "URL completo a abrir."},
            "pergunta": {"type": "string", "description": "Pergunta específica sobre o conteúdo."},
        }, "required": ["url"]},
    }},
    {"type": "function", "function": {
        "name": "navegar_e_ler_viaverde",
        "description": (
            "Navega na Via Verde CLICANDO em links/menus/botões, usando visão — para "
            "quando não se sabe o URL certo de antemão (o site ainda não está "
            "mapeado). USAR para perguntas como 'o contrato está mesmo cancelado', "
            "'porque continuam a chegar faturas', 'quanto devo', 'quais as "
            "utilizações por pagar'. "
            "REGRA DE OURO (em código, não só prompt): NUNCA clica em Cancelar "
            "Contrato/Pagar Agora/Confirmar Pagamento/Alterar Dados de Pagamento nem "
            "equivalentes — bloqueado mesmo que o modelo de visão tente. Só serve "
            "para CONSULTAR informação."
        ),
        "parameters": {"type": "object", "properties": {
            "objectivo": {"type": "string", "description": "O que encontrar na página, em português claro."},
            "url_inicial": {"type": "string", "description": "URL onde começar a navegar. Opcional — por omissão usa a área 'Minha Via Verde'."},
            "max_passos": {"type": "integer", "description": "Máximo de passos de navegação antes de desistir. Default 6."},
        }, "required": ["objectivo"]},
    }},
    {"type": "function", "function": {
        "name": "descarregar_pdf_viaverde",
        "description": (
            "Descarrega um PDF da Via Verde (ex: extrato/fatura) a partir de um URL "
            "direto e guarda-o em data/documentos/ViaVerde/. USAR quando um link/botão "
            "de PDF abre um separador em branco (o Chromium da automação não mostra "
            "PDFs). LEITURA APENAS: só domínios viaverde.pt, só grava se a resposta "
            "for mesmo um PDF."
        ),
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string", "description": "URL direto do PDF na Via Verde."},
            "nome_ficheiro": {"type": "string", "description": "Nome do ficheiro a gravar, ex: 'ViaVerde_extrato_outubro_2026.pdf'."},
        }, "required": ["url", "nome_ficheiro"]},
    }},
    {"type": "function", "function": {
        "name": "fechar_portal_viaverde",
        "description": "Fecha o browser da Via Verde e guarda os cookies da sessão.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
]

VIAVERDE_REGISTRY: dict[str, object] = {
    "abrir_portal_viaverde": abrir_portal_viaverde,
    "mapear_viaverde": mapear_viaverde,
    "mapear_viaverde_completo": mapear_viaverde_completo,
    "ler_secao_viaverde": ler_secao_viaverde,
    "ler_mensagens_viaverde": ler_mensagens_viaverde,
    "estado_conta_viaverde": estado_conta_viaverde,
    "ler_pagina_viaverde": ler_pagina_viaverde,
    "navegar_e_ler_viaverde": navegar_e_ler_viaverde,
    "descarregar_pdf_viaverde": descarregar_pdf_viaverde,
    "fechar_portal_viaverde": fechar_portal_viaverde,
}
