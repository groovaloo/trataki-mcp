# diane/tools/govpt_tools.py
"""
Portal gov.pt — autenticação (CMD/Cartão de Cidadão) com sessão persistente
por utilizador, via perfil de browser persistente (não cookies simples —
ver nota abaixo). Login uma vez → sessão reutilizada nas seguintes.

Usado, para já, para o serviço "Fazer reclamação de um serviço público"
(Livro Amarelo Eletrónico), acessível em lae.digital.gov.pt.

Portado da Diane em 06/08/2026 (Fase 2 do plano de migração), adaptado
para `user_id` e thread dedicada própria (já tinha thread própria na
Diane — só a SS e as Finanças tiveram esse bug). Simplificação feita no
porte: a Diane definia `_carregar_cookies`/`_cookies_path` mas nunca
chegou a chamar `_carregar_cookies` em lado nenhum — o perfil persistente
já cobre a persistência sozinho, o ficheiro de cookies era código morto
copiado do padrão dos outros portais. Removido aqui.
"""
from __future__ import annotations
import json
import os
import time

from diane.tools import login_espera as _le
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Identificador do módulo para o sistema de módulos à escolha do server.py
# (ver notas privadas).
MODULO_ID = "govpt"

# Local (máquina local): browser visível, para poder autenticar manualmente.
# Servidor remoto (ex: Render): TRATAKI_HEADLESS=true — não há ecrã disponível.
# (Faltava esta variável aqui — herdado da Diane, onde também faltava;
# este módulo abria sempre janela visível, ignorando a variável que os
# outros três módulos já respeitam. Corrigido 06/08/2026.)
_HEADLESS = os.getenv("TRATAKI_HEADLESS", "false").lower() == "true"

# Janela mais alta do que o padrão do Playwright (1280x720) — ver
# browser_tools.py para a explicação completa (princípio: código melhor
# compensa modelo mais pequeno). Ainda mais importante aqui: foi ao não
# ver o botão "Iniciar pedido" no viewport curto por omissão que o
# gpt-4o-mini desistiu no primeiro teste ao vivo (06/08/2026).
_VIEWPORT = {"width": 1280, "height": 2000}

_SESSIONS: dict[str, dict] = {}


def _session(user_id: str) -> dict:
    return _SESSIONS.setdefault(
        user_id, {"browser": None, "page": None, "_pw": None, "context": None}
    )


# Thread dedicada própria (mesmo padrão dos outros módulos) — cada portal
# tem a sua própria thread, para nunca ter dois "motores" Playwright sync a
# correr em paralelo na mesma thread (isso causa "using Playwright Sync API
# inside the asyncio loop", visto em testes 05-06/08/2026).
_GOVPT_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="govpt-browser")


def executar_no_browser_thread(fn, *args, **kwargs):
    _pendente = _le.recusar_se_pendente(MODULO_ID)
    if _pendente is not None:
        return _pendente
    return _GOVPT_EXECUTOR.submit(fn, *args, **kwargs).result()


def _data_dir() -> Path:
    root = Path(__file__).resolve().parent.parent.parent
    d = root / "data"
    d.mkdir(exist_ok=True)
    return d


def _screenshots_dir() -> Path:
    d = _data_dir() / "screenshots"
    d.mkdir(exist_ok=True)
    return d


def _perfil_persistente_dir(user_id: str) -> Path:
    """Perfil de browser persistente (Chromium user-data-dir) por utilizador.
    Guarda MUITO mais do que cookies (localStorage, sessionStorage, etc.) —
    necessário porque a cadeia de autenticação gov.pt -> lae.digital.gov.pt ->
    autenticacao.gov.pt usa mecanismos de sessão que simples cookies HTTP não
    cobrem por completo.

    Nota de segurança (deviação documentada de REGRAS_SEGURANCA.md §3): ao
    contrário dos cookies dos outros portais, este perfil NÃO é encriptado
    pelo vault — é uma pasta de perfil Chromium viva, não um blob de cookies
    que se possa cifrar com Fernet da mesma forma. Fica só em disco local
    (`data/<user_id>/govpt_profile/`, fora do Git). A revisitar se algum dia
    isto correr num servidor partilhado em vez do máquina local."""
    d = _data_dir() / user_id / "govpt_profile"
    d.mkdir(parents=True, exist_ok=True)
    return d


_BASE_URL = "https://www.gov.pt"
_LOGIN_URL = f"{_BASE_URL}/login"
_RECLAMACAO_URL = f"{_BASE_URL}/servicos/fazer-reclamacao-de-um-servico-publico"


def _sessao_autenticada(page) -> bool:
    """No gov.pt: detetar autenticado por URL (redireciona para
    area-reservada.digital.gov.pt após login) ou por saudação pessoal
    ('Olá, <Nome>') visível no corpo da página."""
    try:
        if "area-reservada" in page.url:
            return True
        texto = page.inner_text("body", timeout=5000)
        if "Olá," in texto or "Terminar sessão" in texto:
            return True
    except Exception:
        pass
    return False


def _pagina_pede_login(page) -> bool:
    """Deteta o ecrã de escolha de método de autenticação (CMD/CC/etc),
    usado tanto no gov.pt principal como em subdomínios com SSO próprio
    (ex: lae.digital.gov.pt) que nem sempre herdam a sessão do domínio pai."""
    try:
        texto = page.inner_text("body", timeout=5000)
        marcadores = [
            "Autenticar com CMD",
            "Escolha um meio de autenticação",
            "SELECIONE O MEIO DE AUTENTICAÇÃO",
            "FAÇA A SUA AUTENTICAÇÃO",
        ]
        return any(m in texto for m in marcadores)
    except Exception:
        return False


def _esperar_autenticacao(page, timeout_s: int = 600) -> bool:
    print("[TRATAKI] 📝 FAZ O LOGIN (Chave Móvel Digital / Cartão de Cidadão)")
    print("[TRATAKI] ⏳ A aguardar autenticação (sem precisar de ENTER)...")
    if _le.esperar_login(page, modulo=MODULO_ID, portal="gov.pt",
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
                if _pagina_pede_login(page):
                    _esperar_autenticacao(page)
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
    # Perfil persistente (não browser.new_context()): guarda cookies,
    # localStorage e sessionStorage entre execuções, o que os cookies HTTP
    # sozinhos não cobrem nesta cadeia de autenticação gov.pt.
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

    if _pagina_pede_login(page):
        print("\n[TRATAKI] 🌐 Browser aberto — portal gov.pt")
        _esperar_autenticacao(page)
    else:
        print("[TRATAKI] ✅ Sessão gov.pt restaurada automaticamente — não precisas fazer login")

    return page


def _mapa_path(user_id: str) -> Path:
    d = _data_dir() / user_id
    d.mkdir(parents=True, exist_ok=True)
    return d / "govpt_mapa_site.json"


def mapear_govpt(url: str = None, user_id: str = "default") -> dict:
    """
    Regista todos os links visíveis na página atual do gov.pt (ou num URL
    dado) em data/<user_id>/govpt_mapa_site.json. Ao contrário do IEFP (um
    site pequeno, mapeável de uma vez), o gov.pt tem milhares de serviços
    — cada chamada acrescenta/atualiza a entrada dessa página no mapa, sem
    apagar páginas mapeadas antes. Chamar uma vez por página relevante que
    se queira documentar, não um crawl completo do site.
    """
    page = _garantir_sessao(user_id, url_destino=url)

    ts = time.strftime("%Y%m%d_%H%M%S")
    ss_path = str(_screenshots_dir() / f"govpt_mapa_{ts}.png")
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

    return {
        "status": "ok",
        "resumo": f"Página {page.url} mapeada — {len(unicos)} links. Mapa tem {len(mapa['paginas'])} página(s) no total.",
        "url": page.url,
        "total_links": len(unicos),
        "mapa_path": str(caminho),
        "screenshot": ss_path,
    }


def abrir_portal_govpt(destino: str = None, user_id: str = "default") -> dict:
    """Abre o portal gov.pt (sessão persistente) num destino conhecido.
    destino: 'reclamacao' (Livro Amarelo — fazer reclamação de um serviço público)."""
    url = _RECLAMACAO_URL if destino == "reclamacao" else None
    page = _garantir_sessao(user_id, url_destino=url)
    return {"status": "ok", "url": page.url}


def ler_pagina_govpt(
    pergunta: str = "O que está nesta página? Resume o conteúdo relevante.",
    user_id: str = "default",
) -> dict:
    """Tira screenshot da página atual do gov.pt e descreve o conteúdo com visão (gpt-4o-mini)."""
    page = _garantir_sessao(user_id)
    ts = time.strftime("%Y%m%d_%H%M%S")
    ss_path = str(_screenshots_dir() / f"govpt_leitura_{ts}.png")
    page.screenshot(path=ss_path, full_page=True)
    print(f"[TRATAKI] 📸 Screenshot: {ss_path}", flush=True)

    try:
        texto_pagina = page.inner_text("body", timeout=5000)[:4000]
    except Exception:
        texto_pagina = "(não foi possível extrair texto)"

    from openai import OpenAI as _OpenAI
    client = _OpenAI()
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        max_tokens=1024,
        messages=[{
            "role": "user",
            "content": (
                f"Texto extraído de uma página do gov.pt (Livro Amarelo Eletrónico ou serviço "
                f"associado).\nURL: {page.url}\n\nPergunta: {pergunta}\n\n"
                f"TEXTO DA PÁGINA:\n{texto_pagina}\n\n"
                "Responde de forma concreta: se houver um formulário, descreve cada campo visível "
                "e o passo atual (ex: 'Passo 1 de 4'). Se houver mensagens de erro ou pedido de "
                "autenticação, diz isso claramente. Não generalizes nem inventes."
            )
        }]
    )
    return {
        "status": "ok",
        "resumo": response.choices[0].message.content,
        "url": page.url,
        "screenshot": ss_path,
    }


def navegar_e_ler_govpt(
    objectivo: str,
    url_inicial: str = None,
    max_passos: int = 6,
    user_id: str = "default",
) -> dict:
    """
    Navega no gov.pt / Livro Amarelo Eletrónico usando visão — como um humano.
    Tira screenshot, pergunta ao gpt-4o o que fazer a seguir (clicar, submeter,
    preencher um campo, escolher uma opção, ou ler os dados), executa, repete.
    Usar para mapear e avançar em formulários novos sem seletores DOM pré-definidos.
    """
    import base64
    from openai import OpenAI as _OpenAI

    page = _garantir_sessao(user_id, url_destino=url_inicial)
    client = _OpenAI()
    historico = []

    for passo in range(max_passos):
        url_actual = page.url
        print(f"\n[TRATAKI] 👁️  Passo {passo+1} — {url_actual}", flush=True)

        ts = time.strftime("%Y%m%d_%H%M%S")
        ss_path = str(_screenshots_dir() / f"govpt_nav_{passo+1}_{ts}.png")
        page.screenshot(path=ss_path, full_page=False)

        with open(ss_path, "rb") as f:
            img_b64 = base64.standard_b64encode(f.read()).decode("utf-8")

        prompt = f"""És um agente que navega no site gov.pt / Livro Amarelo Eletrónico (lae.digital.gov.pt).
Objectivo: {objectivo}
URL actual: {url_actual}
Passo: {passo+1} de {max_passos}
Histórico de ações já feitas: {historico}

Analisa o screenshot e responde APENAS com um JSON, EXACTAMENTE um destes formatos:

Clicar num link ou botão que não é de submissão de formulário:
{{"accao": "clicar", "texto": "texto exacto do link/botão", "motivo": "porquê"}}

Escolher uma opção (radio button, checkbox, dropdown):
{{"accao": "selecionar", "texto": "texto exacto da opção a escolher", "motivo": "porquê"}}

Preencher um campo de texto:
{{"accao": "preencher", "campo": "texto do label/placeholder do campo", "valor": "o que escrever", "motivo": "porquê"}}

Avançar para o passo seguinte de um formulário (botão tipo "Seguinte", "Continuar", "Submeter"):
{{"accao": "submeter", "texto": "texto exacto do botão", "motivo": "porquê"}}

Se não vês nenhum botão relevante mas a página pode continuar mais abaixo (ecrã cortado):
{{"accao": "scroll", "motivo": "porquê"}}

Se já tens os dados que precisas (confirmação, número de reclamação, resumo):
{{"accao": "ler", "resumo": "resume o que vês, incluindo qualquer número/confirmação", "motivo": "objectivo atingido"}}

Se não há forma de avançar ou precisa de decisão humana (ex: pede autenticação, ou o texto a escrever
deve ser decidido pelo utilizador):
{{"accao": "desistir", "resumo": "explica exactamente o que viste e o que falta decidir", "motivo": "bloqueado"}}

Não repitas uma ação já no histórico se não mudou nada na página — nesse caso usa "desistir".
Responde APENAS com o JSON, sem mais texto."""

        from diane.tools import visao_guard as _vg
        decisao = _vg.decidir(
            client, page, img_b64, prompt, portal="govpt", data_dir=_data_dir(),
            objectivo=objectivo, passo=passo + 1, screenshot=ss_path, historico=historico,
        )
        if decisao is None:
            return {"status": "erro", "resumo": "Resposta inválida do modelo (sem JSON).", "url": url_actual}

        accao = decisao.get("accao")

        # Guard-rail determinístico (não confiar só no modelo para lembrar
        # de tentar scroll antes de desistir — sobretudo com gpt-4o-mini,
        # decisão de 06/08/2026 por custo). Se ainda não tentou scroll
        # neste histórico, força um antes de aceitar a desistência.
        if accao == "desistir" and not any("scroll" in h for h in historico):
            print("[TRATAKI] 🔄 Ia desistir sem tentar scroll — a forçar scroll primeiro", flush=True)
            accao = "scroll"

        print(f"[TRATAKI] 🤖 Decisão: {accao} — {decisao.get('motivo','')}", flush=True)

        if accao == "ler":
            return {"status": "ok", "resumo": decisao.get("resumo", ""), "url": page.url,
                    "passos": passo + 1, "screenshot": ss_path}

        if accao == "desistir":
            return {"status": "aviso", "resumo": decisao.get("resumo", "Não foi possível avançar."),
                    "url": page.url, "passos": passo + 1, "screenshot": ss_path}

        if accao == "clicar" or accao == "selecionar":
            alvo = decisao.get("texto", "")
            historico.append(f"{accao}: {alvo} em {url_actual}")
            clicou = False
            for tentativa in [
                lambda: page.get_by_role("button", name=alvo, exact=False).first,
                lambda: page.get_by_role("link", name=alvo, exact=False).first,
                lambda: page.get_by_text(alvo, exact=False).last,
                lambda: _vg.localizar_clicavel(page, alvo),
            ]:
                try:
                    elem = tentativa()
                    elem.click(timeout=5000)
                    clicou = True
                    break
                except Exception:
                    continue
            if clicou:
                try:
                    page.wait_for_load_state("networkidle", timeout=10000)
                except Exception:
                    pass
                time.sleep(1.5)
                print(f"[TRATAKI] ✅ {accao}: {alvo} → {page.url}", flush=True)
            else:
                print(f"[TRATAKI] ⚠️  Falhou {accao} '{alvo}'", flush=True)
                historico.append(f"Falhou {accao}: {alvo}")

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
                    print(f"[TRATAKI] ✅ Preencheu '{campo}' → '{valor}'", flush=True)
                    break
                except Exception:
                    continue
            if not preencheu:
                print(f"[TRATAKI] ⚠️  Não encontrou campo '{campo}'", flush=True)
                historico.append(f"Falhou preencher: {campo}")

        elif accao == "scroll":
            historico.append(f"scroll em {url_actual}")
            page.mouse.wheel(0, 700)
            time.sleep(1)
            print("[TRATAKI] ⬇️  Scroll", flush=True)

        elif accao == "submeter":
            botao = decisao.get("texto", "")
            historico.append(f"submeter: {botao} em {url_actual}")
            try:
                submeteu = False
                for selector in [
                    f"button:has-text('{botao}')",
                    f"a:has-text('{botao}')",
                    f"input[type='submit'][value*='{botao}']",
                ]:
                    try:
                        elem = page.locator(selector).first
                        if elem.is_visible(timeout=3000):
                            elem.click(timeout=8000)
                            submeteu = True
                            break
                    except Exception:
                        continue
                if submeteu:
                    try:
                        page.wait_for_load_state("networkidle", timeout=10000)
                    except Exception:
                        pass
                    time.sleep(1.5)
                    print(f"[TRATAKI] ✅ Submeteu '{botao}' → {page.url}", flush=True)
                else:
                    print(f"[TRATAKI] ⚠️  Não encontrou botão '{botao}'", flush=True)
                    historico.append(f"Falhou submeter: {botao}")
            except Exception as e:
                print(f"[TRATAKI] ⚠️  Erro ao submeter '{botao}': {e}", flush=True)
                historico.append(f"Falhou submeter: {botao}")
        else:
            return {"status": "erro", "resumo": f"Ação desconhecida: {accao}", "url": page.url}

    return {"status": "aviso", "resumo": f"Atingido limite de {max_passos} passos sem terminar.",
            "url": page.url, "passos": max_passos}


def fechar_portal_govpt(user_id: str = "default") -> dict:
    # Perfil persistente: fechar o context grava tudo em disco sozinho
    # (não há um "browser" separado a fechar, nem cookies.json a gerir).
    if _session(user_id).get("context"):
        try:
            _session(user_id)["context"].close()
        except Exception:
            pass
    if _session(user_id).get("_pw"):
        _session(user_id)["_pw"].stop()
    _session(user_id)["browser"] = None
    _session(user_id)["page"] = None
    _session(user_id)["context"] = None
    _session(user_id)["_pw"] = None
    return {"status": "ok", "resumo": "Portal gov.pt fechado — sessão fica guardada no perfil persistente."}


GOVPT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "abrir_portal_govpt",
            "description": (
                "Abre o portal gov.pt numa sessão persistente (perfil de browser guardado em "
                "disco, login com Chave Móvel Digital/Cartão de Cidadão feito uma vez pelo "
                "utilizador). Usar para o serviço de 'Fazer reclamação de um serviço público' "
                "(Livro Amarelo Eletrónico) — destino='reclamacao'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "destino": {"type": "string", "enum": ["reclamacao"]},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fechar_portal_govpt",
            "description": "Fecha a sessão do portal gov.pt — o perfil persistente guarda tudo sozinho para a próxima vez.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ler_pagina_govpt",
            "description": (
                "Tira um screenshot da página ATUAL do gov.pt (a que já está aberta) e descreve "
                "o conteúdo com visão. Usar para saber o que está visível agora, sem navegar."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "pergunta": {"type": "string", "description": "O que queres saber sobre a página."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mapear_govpt",
            "description": (
                "Regista todos os links visíveis na página ATUAL do gov.pt (ou navega para um "
                "URL dado primeiro) em data/<user_id>/govpt_mapa_site.json. Acumula por página "
                "— cada chamada acrescenta/atualiza essa página no mapa, não apaga as outras já "
                "mapeadas. O gov.pt tem milhares de serviços; usar página a página nas áreas "
                "relevantes, não como um crawl completo do site."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL a mapear. Se omitido, mapeia a página já aberta."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "navegar_e_ler_govpt",
            "description": (
                "Navega no gov.pt / Livro Amarelo Eletrónico passo a passo usando visão (como um "
                "humano) — clica, seleciona opções, preenche campos, e submete formulários, até "
                "atingir o objetivo ou precisar de decisão do utilizador. Usar para preencher e "
                "submeter a reclamação (destino='reclamacao' em abrir_portal_govpt primeiro)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "objectivo": {"type": "string", "description": "O que se quer alcançar nesta navegação."},
                    "url_inicial": {"type": "string", "description": "URL para onde ir antes de começar (opcional)."},
                    "max_passos": {"type": "integer", "description": "Máximo de passos antes de parar (default 6)."},
                },
                "required": ["objectivo"],
            },
        },
    },
]

GOVPT_REGISTRY: dict[str, object] = {
    "abrir_portal_govpt": abrir_portal_govpt,
    "fechar_portal_govpt": fechar_portal_govpt,
    "ler_pagina_govpt": ler_pagina_govpt,
    "mapear_govpt": mapear_govpt,
    "navegar_e_ler_govpt": navegar_e_ler_govpt,
}
