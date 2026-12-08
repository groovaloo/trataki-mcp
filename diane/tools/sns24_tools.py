# diane/tools/sns24_tools.py
"""
Portal SNS24 (app.sns24.gov.pt) — autenticação via gov.pt (Chave Móvel
Digital/Cartão de Cidadão), sessão persistente por utilizador via perfil
de browser persistente. Mesmo padrão de autenticação do gov.pt
(govpt_tools.py) — SSO próprio, não simples cookies HTTP.

Módulo novo, criado 13/08/2026 (ver notas privadas).
Só leitura por agora, decisão explícita do utilizador — sem tool de marcar/cancelar consultas nesta primeira versão.

O SNS24 não tem caixa de pesquisa (como a Segurança Social) — por isso
começamos por mapear o site (mapear_sns24), como fizemos na SS, em vez de
assumir uma estrutura de URLs conhecida.
"""
from __future__ import annotations
import json
import os
import time

from diane.tools import login_espera as _le
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Identificador do módulo para o sistema de módulos à escolha do server.py
# (ver notas privadas).
MODULO_ID = "sns24"

# Local (máquina local): browser visível, para poder autenticar manualmente.
# Servidor remoto: TRATAKI_HEADLESS=true — não há ecrã disponível.
_HEADLESS = os.getenv("TRATAKI_HEADLESS", "false").lower() == "true"

# Viewport alto — mesmo raciocínio dos outros módulos (código melhor
# compensa modelo mais pequeno, ver notas privadas).
_VIEWPORT = {"width": 1280, "height": 2000}

_SESSIONS: dict[str, dict] = {}


def _session(user_id: str) -> dict:
    return _SESSIONS.setdefault(
        user_id, {"browser": None, "page": None, "_pw": None, "context": None}
    )


# Thread dedicada própria — cada portal tem a sua, nunca partilhada (ver
# docs/ARQUITETURA.md, "Uma thread dedicada POR PORTAL").
_SNS24_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sns24-browser")


def executar_no_browser_thread(fn, *args, **kwargs):
    _pendente = _le.recusar_se_pendente(MODULO_ID)
    if _pendente is not None:
        return _pendente
    return _SNS24_EXECUTOR.submit(fn, *args, **kwargs).result()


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
    Mesma razão do gov.pt (ver govpt_tools.py): a autenticação via gov.pt
    depende de localStorage/sessionStorage que um blob de cookies encriptado
    não cobre por completo.

    Nota de segurança (mesma deviação documentada em REGRAS_SEGURANCA.md §3
    para o gov.pt): este perfil NÃO é encriptado pelo vault, fica só em
    disco local (`data/<user_id>/sns24_profile/`, fora do Git)."""
    d = _data_dir() / user_id / "sns24_profile"
    d.mkdir(parents=True, exist_ok=True)
    return d


_BASE_URL = "https://www.sns24.gov.pt/pt/area-reservada/inicio/"
_LOGIN_URL = "https://www.sns24.gov.pt/pt/login/utente"


def _sessao_autenticada(page) -> bool:
    """Deteção por texto — por confirmar/ajustar depois do primeiro login
    real (13/08/2026), tal como aconteceu com o gov.pt e com a SS."""
    try:
        texto = page.inner_text("body", timeout=5000)
        if "Terminar sessão" in texto or "Sair" in texto or "A minha área" in texto:
            return True
    except Exception:
        pass
    return False


def _pagina_pede_login(page) -> bool:
    """Deteta o ecrã de escolha de método de autenticação do gov.pt
    (mesmos marcadores do govpt_tools.py — o SNS24 delega para lá)."""
    try:
        texto = page.inner_text("body", timeout=5000)
        # Só marcadores específicos do ecrã de escolha de método de
        # autenticação do gov.pt — nunca palavras genéricas tipo "Entrar"
        # (existem em menus de páginas públicas, causavam falso positivo
        # e ficavam presas 600s à espera de um login que não estava a
        # ser pedido, achado 13/08/2026 na primeira sessão live).
        marcadores = [
            "Escolha uma forma de autenticação para iniciar sessão no Portal SNS 24",
            "Autenticar com CMD",
            "SELECIONE O MEIO DE AUTENTICAÇÃO",
            "FAÇA A SUA AUTENTICAÇÃO",
        ]
        return any(m in texto for m in marcadores) and not _sessao_autenticada(page)
    except Exception:
        return False


def _esperar_autenticacao(page, timeout_s: int = 600) -> bool:
    print("[TRATAKI] 📝 FAZ O LOGIN NO SNS24 (via gov.pt — CMD/Cartão de Cidadão)")
    print("[TRATAKI] ⏳ A aguardar autenticação (sem precisar de ENTER)...")
    if _le.esperar_login(page, modulo=MODULO_ID, portal="SNS24",
                         verificar=_sessao_autenticada, timeout_s=timeout_s):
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
        print("\n[TRATAKI] 🌐 Browser aberto — portal SNS24")
        _esperar_autenticacao(page)
    else:
        print("[TRATAKI] ✅ Sessão SNS24 restaurada automaticamente — não precisas fazer login")

    return page


def _mapa_path(user_id: str) -> Path:
    d = _data_dir() / user_id
    d.mkdir(parents=True, exist_ok=True)
    return d / "sns24_mapa_site.json"


def mapear_sns24(url: str = None, user_id: str = "default") -> dict:
    """
    Regista todos os links visíveis na página atual do SNS24 (ou num URL
    dado) em data/<user_id>/sns24_mapa_site.json. Acumula por página —
    cada chamada acrescenta/atualiza a entrada dessa página no mapa, sem
    apagar páginas mapeadas antes (mesmo padrão do mapear_govpt).
    """
    page = _garantir_sessao(user_id, url_destino=url)

    ts = time.strftime("%Y%m%d_%H%M%S")
    ss_path = str(_screenshots_dir() / f"sns24_mapa_{ts}.png")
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


def abrir_portal_sns24(url: str = None, user_id: str = "default") -> dict:
    """Abre o portal SNS24 (sessão persistente, login via gov.pt)."""
    page = _garantir_sessao(user_id, url_destino=url)
    return {"status": "ok", "url": page.url}


def ler_pagina_sns24(
    pergunta: str = "O que está nesta página? Resume o conteúdo relevante.",
    user_id: str = "default",
) -> dict:
    """Tira screenshot da página atual do SNS24 e descreve o conteúdo com visão (gpt-4o-mini)."""
    page = _garantir_sessao(user_id)
    ts = time.strftime("%Y%m%d_%H%M%S")
    ss_path = str(_screenshots_dir() / f"sns24_leitura_{ts}.png")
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
        temperature=0,
        max_tokens=1024,
        messages=[{
            "role": "user",
            "content": (
                f"Texto extraído de uma página do SNS24 (Serviço Nacional de Saúde).\n"
                f"URL: {page.url}\n\nPergunta: {pergunta}\n\n"
                f"TEXTO DA PÁGINA:\n{texto_pagina}\n\n"
                "Responde de forma concreta: lista consultas, receitas, mensagens ou dados "
                "concretos que vejas, com datas/números exatos. Distingue 'já marcado' de "
                "'só a opção de marcar'. Não generalizes nem inventes."
            )
        }]
    )
    _resumo = response.choices[0].message.content
    from diane.tools import visao_guard as _vg
    _vg.registar_passo(_data_dir(), "sns24", {"funcao": "ler_pagina_sns24", "url": page.url, "screenshot": ss_path, "texto_pagina": texto_pagina[:9000], "resumo": _resumo})
    return {
        "status": "ok",
        "resumo": _resumo,
        "texto_pagina": texto_pagina[:9000],
        "aviso": "Dados de saúde: o 'resumo' é do modelo e pode falhar; a fonte de verdade é 'texto_pagina'. Não inventes nada que lá não esteja.",
        "url": page.url,
        "screenshot": ss_path,
    }


_URL_MEDICACAO_HABITUAL = "https://www.sns24.gov.pt/pt/area-reservada/receitas-exames/medicacao-habitual/medicacao"
_URL_RENOVACOES = "https://www.sns24.gov.pt/pt/area-reservada/receitas-exames/medicacao-habitual/renovacao"
_URL_RECEITAS_ATIVAS = "https://www.sns24.gov.pt/pt/area-reservada/receitas-exames/receitas/ativas"
_URL_JORNADA_UTENTE = "https://www.sns24.gov.pt/pt/area-reservada/a-minha-saude/jornada-utente/"


def listar_medicacao_habitual_sns24(user_id: str = "default", apenas_ativos: bool = True) -> dict:
    """Lê a lista COMPLETA de medicação habitual (não o histórico de
    pedidos), percorrendo todas as páginas — tem paginação (até 4 páginas
    sem filtro, 2 com o filtro de ativos, visto em 18/10/2026). Por omissão
    usa o toggle "Mostrar apenas ativos" (apenas_ativos=True), que já reduz
    a 2 páginas; com apenas_ativos=False lê a lista completa (ativos +
    inativos), mais lenta. Usar sempre esta tool (nunca listar_receitas_*)
    para perguntas como "que medicação tomo para X" — a medicação habitual
    é a fonte certa, as receitas são só o que está disponível para aviar
    numa farmácia agora, podem não bater certo (medicamento já em casa,
    etc.)."""
    page = _garantir_sessao(user_id, url_destino=_URL_MEDICACAO_HABITUAL)

    if apenas_ativos:
        try:
            page.locator("label[for='active-only-medication-toggle']").click(timeout=5000)
            page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:
            pass

    textos_paginas = []
    pagina_num = 1
    while True:
        ts = time.strftime("%Y%m%d_%H%M%S")
        ss_path = str(_screenshots_dir() / f"sns24_medicacao_p{pagina_num}_{ts}.png")
        page.screenshot(path=ss_path, full_page=True)
        try:
            texto_pagina = page.inner_text("body", timeout=5000)[:4000]
        except Exception:
            texto_pagina = "(não foi possível extrair texto)"
        textos_paginas.append(f"--- Página {pagina_num} ---\n{texto_pagina}")

        try:
            botao_seguinte = page.locator('button:has(span:has-text("arrow_forward"))').first
            if botao_seguinte.count() == 0 or botao_seguinte.get_attribute("disabled") is not None:
                break
            botao_seguinte.click(timeout=5000)
            time.sleep(1)
            pagina_num += 1
        except Exception:
            break

    bruto = "\n\n".join(textos_paginas)

    from openai import OpenAI as _OpenAI
    client = _OpenAI()
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        temperature=0,
        max_tokens=1500,
        messages=[{
            "role": "user",
            "content": (
                f"Texto extraído de TODAS as páginas da lista 'Medicação habitual' do SNS24 "
                f"({pagina_num} página(s)).\nURL: {page.url}\n\n"
                f"TEXTO DAS PÁGINAS:\n{bruto}\n\n"
                "Lista TODOS os medicamentos visíveis em TODAS as páginas, sem repetir "
                "o que já listaste (nome, dosagem, forma, quantidade, prescritor, estado). "
                "Não generalizes nem inventes."
            )
        }]
    )
    _resumo = response.choices[0].message.content
    from diane.tools import visao_guard as _vg
    _vg.registar_passo(_data_dir(), "sns24", {"funcao": "listar_medicacao_habitual_sns24", "url": page.url, "screenshot": ss_path, "texto_pagina": bruto[:9000], "resumo": _resumo})
    return {
        "status": "ok",
        "resumo": _resumo,
        "texto_pagina": bruto[:9000],
        "aviso": "Dados de saúde: o 'resumo' é do modelo e pode falhar; a fonte de verdade é 'texto_pagina'. Não inventes nada que lá não esteja.",
        "url": page.url,
        "screenshot": ss_path,
    }


def listar_pedidos_renovacao_sns24(user_id: str = "default") -> dict:
    """Lê o histórico de pedidos de renovação de medicação habitual já
    submetidos (data, estado — ex: 'Enviado')."""
    page = _garantir_sessao(user_id, url_destino=_URL_RENOVACOES)
    ts = time.strftime("%Y%m%d_%H%M%S")
    ss_path = str(_screenshots_dir() / f"sns24_renovacoes_{ts}.png")
    page.screenshot(path=ss_path, full_page=True)

    try:
        texto_pagina = page.inner_text("body", timeout=5000)[:4000]
    except Exception:
        texto_pagina = "(não foi possível extrair texto)"

    from openai import OpenAI as _OpenAI
    client = _OpenAI()
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        temperature=0,
        max_tokens=1024,
        messages=[{
            "role": "user",
            "content": (
                f"Texto extraído da página de pedidos de renovação de medicação habitual do "
                f"SNS24.\nURL: {page.url}\n\nTEXTO DA PÁGINA:\n{texto_pagina}\n\n"
                "Lista TODOS os pedidos visíveis, com medicamento, data do pedido e estado exato "
                "(ex: 'Enviado', 'Aprovado', 'Recusado'). Não generalizes nem inventes."
            )
        }]
    )
    _resumo = response.choices[0].message.content
    from diane.tools import visao_guard as _vg
    _vg.registar_passo(_data_dir(), "sns24", {"funcao": "listar_pedidos_renovacao_sns24", "url": page.url, "screenshot": ss_path, "texto_pagina": texto_pagina[:9000], "resumo": _resumo})
    return {
        "status": "ok",
        "resumo": _resumo,
        "texto_pagina": texto_pagina[:9000],
        "aviso": "Dados de saúde: o 'resumo' é do modelo e pode falhar; a fonte de verdade é 'texto_pagina'. Não inventes nada que lá não esteja.",
        "url": page.url,
        "screenshot": ss_path,
    }


def obter_opcoes_renovacao_sns24(user_id: str = "default") -> dict:
    """Abre o modal 'Pedido de renovação de medicamentos' e devolve a lista
    exata (texto completo, tal como aparece no site) dos medicamentos
    disponíveis para renovar — usar estes textos exatos em
    submeter_renovacao_medicacao_sns24. Fluxo determinístico, sem visão."""
    page = _garantir_sessao(user_id, url_destino=_URL_MEDICACAO_HABITUAL)
    page.locator('button:has-text("Renovar medicamentos")').first.click(timeout=8000)
    page.wait_for_selector('button:has-text("Submeter pedido")', timeout=8000)
    time.sleep(0.5)

    checkboxes = page.eval_on_selector_all(
        "input[type=checkbox]",
        "els => els.map(e => e.name).filter(n => n && n !== 'active-only-medication-toggle')",
    )
    page.locator('button:has-text("Cancelar")').first.click(timeout=5000)

    return {
        "status": "ok",
        "medicamentos_disponiveis": checkboxes,
        "resumo": (
            f"{len(checkboxes)} medicamentos disponíveis para renovação: "
            + "; ".join(checkboxes)
        ),
    }


def submeter_renovacao_medicacao_sns24(medicamentos: list, user_id: str = "default") -> dict:
    """Submete um pedido de renovação de medicação habitual no SNS24.

    IMPORTANTE (ver docs/REGRAS_SEGURANCA.md): esta tool submete algo real
    ao centro de saúde do utilizador — só deve ser chamada depois de o
    utilizador confirmar explicitamente, por esta chamada, quais os
    medicamentos a pedir. Nunca encadear automaticamente a partir de uma
    tool de leitura (ex: listar_medicacao_habitual_sns24) sem essa
    confirmação humana explícita.

    `medicamentos`: lista de textos EXATOS, tal como devolvidos por
    obter_opcoes_renovacao_sns24 (ex: "Salbutamol, 100 µg/dose, ...").
    Um medicamento que não corresponda exatamente a nenhuma checkbox é
    ignorado e reportado em 'nao_encontrados' — nunca escolhe o mais
    parecido às cegas."""
    page = _garantir_sessao(user_id, url_destino=_URL_MEDICACAO_HABITUAL)
    page.locator('button:has-text("Renovar medicamentos")').first.click(timeout=8000)
    # Espera pelo modal render (não só um sleep fixo) — achado 13/08/2026:
    # um sleep curto às vezes apanhava o modal a meio da renderização.
    page.wait_for_selector('button:has-text("Submeter pedido")', timeout=8000)
    time.sleep(0.5)

    disponiveis = page.eval_on_selector_all(
        "input[type=checkbox]",
        "els => els.map(e => e.name).filter(n => n && n !== 'active-only-medication-toggle')",
    )

    # Comparação exata pode falhar por diferenças de normalização Unicode
    # entre o texto fornecido e o devolvido pelo DOM (ex: "ç"/"µ" compostos
    # de forma diferente) — normaliza os dois lados para NFC antes de comparar
    # (achado 13/08/2026: strings visualmente idênticas, repr() idêntico,
    # mas "in" falhava).
    def _norm(s):
        return unicodedata.normalize("NFC", s).strip()

    disponiveis_norm = {_norm(d): d for d in disponiveis}

    selecionados = []
    nao_encontrados = []
    for nome in medicamentos:
        nome_real = disponiveis_norm.get(_norm(nome))
        if nome_real:
            try:
                # O <label> cobre visualmente a checkbox e intercepta o
                # clique direto no input (achado 13/08/2026) — clicar na
                # label associada (comportamento HTML padrão) em vez de
                # tentar .check() no input diretamente.
                page.locator(f'label[for="{nome_real}"]').click(timeout=5000)
                selecionados.append(nome_real)
            except Exception:
                nao_encontrados.append(nome)
        else:
            nao_encontrados.append(nome)

    if not selecionados:
        page.locator('button:has-text("Cancelar")').first.click(timeout=5000)
        return {
            "status": "erro",
            "resumo": "Nenhum medicamento pedido correspondeu à lista disponível — nada foi submetido.",
            "nao_encontrados": nao_encontrados,
            "medicamentos_disponiveis": disponiveis,
        }

    page.locator('button:has-text("Submeter pedido")').first.click(timeout=8000)
    time.sleep(2)

    ts = time.strftime("%Y%m%d_%H%M%S")
    ss_path = str(_screenshots_dir() / f"sns24_renovacao_submetida_{ts}.png")
    page.screenshot(path=ss_path, full_page=True)

    return {
        "status": "ok",
        "resumo": f"Pedido de renovação submetido para {len(selecionados)} medicamento(s): {', '.join(selecionados)}.",
        "selecionados": selecionados,
        "nao_encontrados": nao_encontrados,
        "screenshot": ss_path,
    }


# Linhas da tabela de medicamentos do painel de detalhe. O estado real está na
# classe da pílula de quantidade ('pill enabled' = verde, levantável; 'pill
# disabled' = cinzenta). Achado 20/10/2026: o cabeçalho da coluna diz
# "Disponíveis" ou "Expirados" e o número sozinho engana (um 1/1 cinzento é um
# medicamento já dispensado ou com prazo de levantamento passado).
_JS_LINHAS_MEDICAMENTOS = """() => {
  const out = [];
  for (const r of document.querySelectorAll('tr')) {
    if (r.children.length < 6) continue;
    const t = r.innerText;
    if (t.includes('$$$$') || t.includes('swap_vert')) continue;
    const c = r.children[4];
    const pill = c.querySelector('.pill');
    const qtd = parseInt((pill ? pill.innerText : c.innerText).trim(), 10);
    out.push({
      med: r.children[0].innerText.split('\\n')[0].trim(),
      pos: r.children[1].innerText.trim(),
      enc: r.children[2].innerText.trim(),
      val: r.children[3].innerText.trim(),
      qtd: isNaN(qtd) ? 0 : qtd,
      presc: parseInt(r.children[5].innerText.trim(), 10) || 0,
      disp: c.innerText.includes('Ver dispensados'),
      verde: !!pill && pill.className.includes('enabled'),
    });
  }
  return out;
}"""


_MESES_PT = {"jan": 1, "fev": 2, "mar": 3, "abr": 4, "mai": 5, "jun": 6,
             "jul": 7, "ago": 8, "set": 9, "out": 10, "nov": 11, "dez": 12}


def _prazo_passou(validade: str) -> bool:
    """True se a data de validade do SNS24 (ex.: '08 abr 2026') já passou."""
    import datetime
    try:
        d, m, a = validade.split()
        return datetime.date(int(a), _MESES_PT[m.lower()[:3]], int(d)) < datetime.date.today()
    except (ValueError, KeyError):
        return False


def listar_receitas_detalhe_sns24(user_id: str = "default") -> dict:
    """Lê, para cada receita ativa do SNS24, o N.º da receita, o PIN de acesso
    e o PIN de opção (os códigos que outra pessoa precisa para levantar a
    medicação na farmácia), mais estado, prescritor e medicamentos com
    quantidades disponíveis/prescritas.

    Achados 20/10/2026: (1) os PINs aparecem desfocados (blur) com um botão
    "Mostrar" — o valor está no DOM, mas esta tool clica em "Mostrar" antes de
    ler, para não depender disso; (2) o seletor 'span:has-text("visibility")'
    apanhava 2 elementos por receita (contava cada uma a dobrar) — usar
    text-is; (3) o resumo por modelo (gpt-4o-mini) falhava e podia inventar —
    agora a extração é determinística, por regex, sobre o texto da página."""
    import re
    page = _garantir_sessao(user_id, url_destino=_URL_RECEITAS_ATIVAS)
    time.sleep(1.5)
    sel = 'span:text-is("visibility")'

    def _esperar_lista(n_min=1, timeout_s=15):
        fim = time.time() + timeout_s
        while time.time() < fim:
            if page.locator(sel).count() >= n_min:
                return
            time.sleep(0.5)

    def _ir_pagina(n):
        # Botão numerado (1, 2, ...) da paginação; o goto volta sempre à 1.
        if n > 1:
            page.get_by_role("button", name=str(n), exact=True).first.click(timeout=5000)
            time.sleep(1.5)

    def _campo(txt, rotulo):
        m = re.search(rotulo + r"\s*\n\s*([^\n]+)", txt)
        return m.group(1).strip() if m else "não visível"

    receitas, vistos = [], set()
    pagina_num = 1
    while True:
        _esperar_lista()
        n_pag = page.locator(sel).count()
        for i in range(n_pag):
            try:
                _esperar_lista(i + 1)
                page.locator(sel).nth(i).click(timeout=5000)
                time.sleep(1.5)
                for b in page.get_by_text("Mostrar", exact=True).all():
                    try:
                        b.click(timeout=1500)
                    except Exception:
                        pass
                time.sleep(0.5)
                txt = page.inner_text("body", timeout=5000)
                ts = time.strftime("%Y%m%d_%H%M%S")
                page.screenshot(path=str(_screenshots_dir() / f"sns24_receita_{len(receitas)+1}_{ts}.png"), full_page=True)
                num = _campo(txt, r"N\.º da receita")
                if num not in vistos:
                    vistos.add(num)
                    meds = []
                    # O painel de detalhe também pagina (5 medicamentos por página).
                    for _p in range(6):
                        corpo = txt.split("Prescritos", 1)[-1].split("download", 1)[0]
                        for lin in page.evaluate(_JS_LINHAS_MEDICAMENTOS):
                            med = {"medicamento": lin["med"], "posologia": lin["pos"], "encargo": lin["enc"],
                                   "validade": lin["val"], "quantidade_mostrada": lin["qtd"], "prescritos": lin["presc"],
                                   "tem_dispensas": lin["disp"],
                                   # Pílula verde = levantável; cinzenta = já dispensado ou expirado.
                                   "estado": "disponivel" if lin["verde"] else "indisponivel (dispensado ou expirado)",
                                   "disponiveis": lin["qtd"] if lin["verde"] else 0}
                            # O prazo conta mesmo com a pílula verde: passou a validade = expirado.
                            med["prazo_passou"] = _prazo_passou(med["validade"])
                            if med["prazo_passou"]:
                                med["estado"] = "indisponivel (prazo de levantamento expirado)"
                                med["disponiveis"] = 0
                            if med not in meds:
                                meds.append(med)
                        seg_med = page.locator('button:has(span:has-text("arrow_forward"))').first
                        if seg_med.count() == 0 or seg_med.is_disabled():
                            break
                        seg_med.click(timeout=5000)
                        time.sleep(1.2)
                        txt = page.inner_text("body", timeout=5000)
                    receitas.append({
                        "numero": num,
                        "pin_acesso": _campo(txt, r"PIN de acesso"),
                        "pin_opcao": _campo(txt, r"PIN de opção"),
                        "data": _campo(txt, r"Data da prescrição"),
                        "estado": _campo(txt, r"Estado"),
                        "prescritor": _campo(txt, r"Prescritor"),
                        "medicamentos": meds,
                    })
                page.goto(_URL_RECEITAS_ATIVAS, timeout=15000)
                _esperar_lista()
                _ir_pagina(pagina_num)
            except Exception as e:
                receitas.append({"erro": f"receita {i+1} (página {pagina_num}): {e}"})
        try:
            seg = page.locator('button:has(span:has-text("arrow_forward"))').first
            if seg.count() == 0 or seg.is_disabled():
                break
            seg.click(timeout=5000)
            time.sleep(1.5)
            pagina_num += 1
        except Exception:
            break

    if not receitas:
        return {"status": "aviso", "resumo": "Nenhuma receita ativa encontrada na página.", "url": page.url}
    linhas = []
    for r in receitas:
        if "erro" in r:
            linhas.append(f"- ERRO: {r['erro']}")
            continue
        meds = "; ".join(
            (f"{m['medicamento']}: {m['disponiveis']} por levantar (de {m['prescritos']}, validade {m['validade']})" if m["disponiveis"]
             else f"{m['medicamento']}: NADA por levantar (dispensado/expirado, validade {m['validade']})")
            for m in r["medicamentos"]) or "medicamentos não lidos"
        linhas.append(f"- Receita {r['numero']} | PIN acesso {r['pin_acesso']} | PIN opção {r['pin_opcao']} | {r['data']} | {r['estado']} | {meds}")
    return {
        "status": "ok",
        "resumo": "\n".join(linhas),
        "receitas": receitas,
        "total_receitas": len(receitas),
        "url": page.url,
    }


def proximas_consultas_sns24(user_id: str = "default") -> dict:
    """Lê a página 'Jornada do utente' do SNS24, que mostra as consultas/
    eventos REALMENTE marcados pelo hospital ou médico (não a marcação
    feita pelo próprio utente via SNS24 — essa é outra secção, "Marcação
    de consultas", e fica normalmente vazia). A página tem "Próximos
    eventos" (o que interessa para "que consultas tenho marcadas") e
    "Eventos passados" (histórico — urgências, consultas já realizadas,
    levantamentos de receituário). Usar sempre esta tool para perguntas
    como "que consultas tenho marcadas", "quando é a próxima consulta",
    "fui à urgência quando".

    Achado 18/10/2026: logo a seguir a abrir a página o conteúdo ainda
    está a carregar (é SPA) — por isso esta tool espera antes de ler,
    ao contrário de ler_pagina_sns24 chamada manualmente a seguir a um
    goto, que pode apanhar a página vazia."""
    page = _garantir_sessao(user_id, url_destino=_URL_JORNADA_UTENTE)
    time.sleep(3)

    ts = time.strftime("%Y%m%d_%H%M%S")
    ss_path = str(_screenshots_dir() / f"sns24_jornada_{ts}.png")
    page.screenshot(path=ss_path, full_page=True)

    try:
        texto_pagina = page.inner_text("body", timeout=5000)[:4000]
    except Exception:
        texto_pagina = "(não foi possível extrair texto)"

    from openai import OpenAI as _OpenAI
    client = _OpenAI()
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        temperature=0,
        max_tokens=1200,
        messages=[{
            "role": "user",
            "content": (
                f"Texto extraído da página 'Jornada do utente' do SNS24.\n"
                f"URL: {page.url}\n\n"
                f"TEXTO DA PÁGINA:\n{texto_pagina}\n\n"
                "Separa claramente em duas listas: 'Próximos eventos' (consultas já "
                "marcadas que ainda vão acontecer) e 'Eventos passados' (histórico). "
                "Para cada evento indica data, hora, local e tipo exatamente como "
                "aparece no texto. Não generalizes nem inventes — se uma das listas "
                "estiver vazia, diz isso explicitamente."
            )
        }]
    )
    _resumo = response.choices[0].message.content
    from diane.tools import visao_guard as _vg
    _vg.registar_passo(_data_dir(), "sns24", {"funcao": "proximas_consultas_sns24", "url": page.url, "screenshot": ss_path, "texto_pagina": texto_pagina[:9000], "resumo": _resumo})
    return {
        "status": "ok",
        "resumo": _resumo,
        "texto_pagina": texto_pagina[:9000],
        "aviso": "Dados de saúde: o 'resumo' é do modelo e pode falhar; a fonte de verdade é 'texto_pagina'. Não inventes nada que lá não esteja.",
        "url": page.url,
        "screenshot": ss_path,
    }


def estado_completo_medicacao_sns24(user_id: str = "default") -> dict:
    """
    Tool "tudo-em-um" para qualquer pergunta sobre medicação/receitas —
    seja qual for a forma da pergunta ('o que tenho', 'está a acabar',
    'posso levantar?', 'já foi entregue?'). Chama internamente, sempre
    juntas, as três leituras que dão o quadro completo: medicação
    habitual (o que está prescrito), receitas com detalhe (o que está
    REALMENTE disponível para levantar agora, com número/validade —
    nunca confundir com a quantidade da prescrição-tipo), e pedidos de
    renovação (o que já foi pedido e o estado).

    Criada 13/08/2026 porque um modelo pequeno (gpt-4o-mini, usado pela
    Diane) nem sempre encadeava as 3 tools sozinho mesmo com regra
    explícita no prompt — "código melhor compensa modelo mais barato":
    resolve-se no código, não a insistir mais no prompt."""
    resultado = {"status": "ok"}

    try:
        resultado["medicacao_habitual"] = listar_medicacao_habitual_sns24(user_id)["resumo"]
    except Exception as e:
        resultado["medicacao_habitual"] = f"(erro: {e})"

    try:
        resultado["receitas_detalhe"] = listar_receitas_detalhe_sns24(user_id)["resumo"]
    except Exception as e:
        resultado["receitas_detalhe"] = f"(erro: {e})"

    try:
        resultado["pedidos_renovacao"] = listar_pedidos_renovacao_sns24(user_id)["resumo"]
    except Exception as e:
        resultado["pedidos_renovacao"] = f"(erro: {e})"

    resultado["resumo"] = (
        "Estado completo da medicação — três fontes combinadas:\n\n"
        f"### Medicação habitual (prescrita)\n{resultado['medicacao_habitual']}\n\n"
        f"### Receitas ativas (o que está realmente disponível para levantar, com número/validade)\n{resultado['receitas_detalhe']}\n\n"
        f"### Pedidos de renovação (o que já foi pedido)\n{resultado['pedidos_renovacao']}"
    )
    return resultado


# Cliques que o agente/clique genérico NUNCA faz sozinhos: acções com efeito
# real. A renovação de medicação tem tool própria com confirmação humana.
_PALAVRAS_PROIBIDAS_CLIQUE = [
    "submeter", "confirmar", "enviar", "pedir renova", "renovar", "marcar consulta",
    "agendar", "desmarcar", "cancelar", "eliminar", "apagar", "remover", "guardar",
    "terminar sess", "sair", "logout",
]


def _clique_e_proibido(texto: str) -> bool:
    t = (texto or "").lower()
    return any(p in t for p in _PALAVRAS_PROIBIDAS_CLIQUE)


def _esperar(page, ms: int = 10000) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=ms)
    except Exception:
        pass
    time.sleep(1.5)


def clicar_texto_sns24(texto: str, user_id: str = "default") -> dict:
    """Clica num botão/link visível da página atual do SNS24 com este texto.
    12/11/2026: só clica se o texto estiver mesmo no ecrã — senão recusa e
    devolve a lista do que lá está (anti-alucinação). Acções com efeito real
    (submeter, confirmar, cancelar...) são recusadas."""
    from diane.tools import visao_guard as _vg
    page = _garantir_sessao(user_id)
    if _clique_e_proibido(texto):
        return {"status": "recusado",
                "resumo": f"'{texto}' é uma acção com efeito real — não clico sozinho. Pede confirmação ao utilizador."}
    elementos = _vg.elementos_visiveis(page)
    erro = _vg.validar({"accao": "clicar", "texto": texto}, elementos)
    if erro:
        return {"status": "erro", "resumo": erro, "elementos_visiveis": elementos, "url": page.url}
    texto = _vg.corrigir_texto({"accao": "clicar", "texto": texto}, elementos)["texto"]
    url_antes = page.url
    try:
        _vg.localizar_clicavel(page, texto).click(timeout=5000)
        _esperar(page)
    except Exception as e:
        return {"status": "erro", "resumo": f"Não consegui clicar em '{texto}': {e}",
                "elementos_visiveis": elementos}
    ts = time.strftime("%Y%m%d_%H%M%S")
    ss_path = str(_screenshots_dir() / f"sns24_clique_{ts}.png")
    page.screenshot(path=ss_path, full_page=True)
    return {"status": "ok", "resumo": f"Clicado em '{texto}'.", "url_antes": url_antes,
            "url": page.url, "screenshot": ss_path,
            "elementos_visiveis": _vg.elementos_visiveis(page)}


def navegar_e_ler_sns24(objectivo: str, url_inicial: str = None, max_passos: int = 8,
                        user_id: str = "default") -> dict:
    """Agente de navegação por visão no SNS24 (só leitura) — 12/11/2026.
    Olha para o ecrã, escolhe o próximo clique (abrir secção, avançar página,
    abrir detalhe), repete até ter os dados. Cliques validados contra os
    elementos realmente visíveis; acções com efeito real são recusadas."""
    import base64
    from openai import OpenAI as _OpenAI
    from diane.tools import visao_guard as _vg

    page = _garantir_sessao(user_id, url_destino=url_inicial)
    _esperar(page)
    client = _OpenAI()
    historico: list[str] = []
    vistos: set = set()

    for passo in range(max_passos):
        url_actual = page.url
        ts = time.strftime("%Y%m%d_%H%M%S")
        ss_path = str(_screenshots_dir() / f"sns24_nav_{passo+1}_{ts}.png")
        page.screenshot(path=ss_path, full_page=False)
        with open(ss_path, "rb") as f:
            img_b64 = base64.standard_b64encode(f.read()).decode("utf-8")

        prompt = f"""És um agente que navega no portal SNS24 (Serviço Nacional de Saúde, área reservada do utente), SÓ PARA LER.
Objectivo: {objectivo}
URL actual: {url_actual}
Passo: {passo+1} de {max_passos}
Histórico: {historico}

Responde em JSON com EXACTAMENTE um destes formatos:
{{"accao": "clicar", "texto": "texto exacto do botão/link/separador", "motivo": "porquê"}}
{{"accao": "scroll", "motivo": "porquê"}}
{{"accao": "voltar", "motivo": "porquê"}}
{{"accao": "ler", "motivo": "os dados pedidos estão no ecrã"}}
{{"accao": "desistir", "motivo": "o que viste e porque não dá"}}

Regras: usa "clicar" para abrir menus, separadores, detalhes ("Ver", "Detalhe", setas) e
avançar páginas. NUNCA cliques em submeter/confirmar/enviar/renovar/marcar/cancelar —
isto é só leitura. Se já clicaste o mesmo e nada mudou, faz scroll ou escolhe outro.
Assim que os dados pedidos estiverem VISÍVEIS no ecrã (listas, datas, valores), responde
"ler" — não cliques em "Descarregar"/"Imprimir"/"Exportar": o texto é lido da página.
Responde APENAS com o JSON."""

        decisao = _vg.decidir(client, page, img_b64, prompt, portal="sns24",
                              data_dir=_data_dir(), objectivo=objectivo, passo=passo + 1,
                              screenshot=ss_path, historico=historico)
        if decisao is None:
            break
        accao = decisao.get("accao")
        alvo = str(decisao.get("texto", ""))

        if accao == "desistir" and not any("scroll" in h for h in historico):
            accao = "scroll"
        if accao == "clicar" and any(k in alvo.lower() for k in ("descarregar", "imprimir", "exportar", "download")):
            historico.append(f"não descarrego '{alvo}' — a ler a página")
            accao = "ler"
        if accao == "clicar" and _clique_e_proibido(alvo):
            historico.append(f"recusado (acção com efeito real): {alvo}")
            continue
        if accao == "clicar":
            chave = (alvo.lower(), url_actual)
            if chave in vistos:
                # Repetir o mesmo clique na mesma página = já cá estamos; ler.
                historico.append(f"repetiu '{alvo}' — a ler a página atual")
                accao = "ler"
            vistos.add(chave)

        if accao == "ler":
            try:
                texto = page.inner_text("body", timeout=5000)[:9000]
            except Exception:
                texto = "(não foi possível extrair o texto)"
            return {"status": "ok", "texto_pagina": texto, "url": page.url,
                    "passos": passo + 1, "screenshot": ss_path, "historico": historico,
                    "aviso": "Dados de saúde: lê só o que está em 'texto_pagina'. Não inventes."}
        if accao == "desistir":
            return {"status": "aviso", "resumo": decisao.get("motivo", ""), "url": page.url,
                    "passos": passo + 1, "historico": historico}
        if accao == "scroll":
            page.mouse.wheel(0, 400); time.sleep(1)
            historico.append(f"scroll em {url_actual}")
        elif accao == "voltar":
            page.go_back(); _esperar(page)
            historico.append("voltar")
        elif accao == "clicar":
            try:
                _vg.localizar_clicavel(page, alvo).click(timeout=8000)
                _esperar(page)
                historico.append(f"cliquei '{alvo}' → {page.url}")
            except Exception as e:
                historico.append(f"falhou clicar '{alvo}': {str(e)[:80]}")

    try:
        texto = page.inner_text("body", timeout=5000)[:9000]
    except Exception:
        texto = ""
    return {"status": "aviso", "resumo": f"Limite de {max_passos} passos atingido.",
            "texto_pagina": texto, "url": page.url, "historico": historico}


def fechar_portal_sns24(user_id: str = "default") -> dict:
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
    return {"status": "ok", "resumo": "Portal SNS24 fechado — sessão fica guardada no perfil persistente."}


SNS24_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "navegar_e_ler_sns24",
            "description": (
                "Navega sozinho no SNS24 por visão (só leitura) para chegar a informação que "
                "as outras tools não cobrem: abre secções, separadores, detalhes e páginas "
                "seguintes até ver os dados, e devolve o texto real da página. Nunca submete "
                "nem confirma nada."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "objectivo": {"type": "string", "description": "O que queres encontrar, em linguagem natural."},
                    "url_inicial": {"type": "string", "description": "URL onde começar (opcional)."},
                    "max_passos": {"type": "integer", "description": "Máximo de cliques (defeito 8)."},
                },
                "required": ["objectivo"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "abrir_portal_sns24",
            "description": (
                "Abre o portal SNS24 (app.sns24.gov.pt) numa sessão persistente (perfil de "
                "browser guardado em disco, login via gov.pt com Chave Móvel Digital/Cartão de "
                "Cidadão feito uma vez pelo utilizador)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL específico para onde ir (opcional)."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "clicar_texto_sns24",
            "description": (
                "Clica no primeiro elemento visível (botão/link) cujo texto corresponde "
                "`texto` (só se estiver mesmo no ecrã; senão devolve a lista do que lá está) — usar para navegar paginação (ex.: clicar '2', '3') "
                "ou abrir algo visto numa leitura anterior com ler_pagina_sns24."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "texto": {"type": "string", "description": "Texto exato do elemento a clicar."},
                },
                "required": ["texto"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fechar_portal_sns24",
            "description": "Fecha a sessão do portal SNS24 — o perfil persistente guarda tudo sozinho para a próxima vez.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ler_pagina_sns24",
            "description": (
                "Tira um screenshot da página ATUAL do SNS24 (a que já está aberta) e descreve "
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
            "name": "listar_medicacao_habitual_sns24",
            "description": (
                "Lê a lista de medicação habitual do utente (nome, dosagem, forma, quantidade, "
                "prescritor, estado). Usar antes de decidir pedir renovação de algum medicamento."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "listar_pedidos_renovacao_sns24",
            "description": (
                "Lê o histórico de pedidos de renovação de medicação habitual já submetidos, "
                "com data e estado (ex: 'Enviado', 'Aprovado'). Usar para ver se um pedido "
                "anterior já avançou antes de submeter outro."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "proximas_consultas_sns24",
            "description": (
                "Tool a usar por omissão para QUALQUER pergunta sobre consultas marcadas — "
                "'que consultas tenho', 'quando é a próxima consulta', 'fui à urgência quando'. "
                "Lê a Jornada do utente do SNS24: consultas/eventos marcados pelo hospital ou "
                "médico (próximos e histórico), separado da marcação feita pelo próprio "
                "utente."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "estado_completo_medicacao_sns24",
            "description": (
                "Tool a usar por omissão para QUALQUER pergunta sobre medicação/receitas — "
                "'o que tenho', 'está a acabar', 'posso levantar na farmácia?', 'já foi "
                "entregue?', 'que receitas tenho', prazos de validade, etc. Devolve tudo "
                "junto: medicação habitual prescrita, detalhe de cada receita ativa (número, "
                "medicamentos por aviar, validade — o que diz mesmo se há algo disponível "
                "para levantar AGORA), e pedidos de renovação já submetidos. Preferir esta a "
                "chamar as tools individuais (listar_medicacao_habitual_sns24, "
                "listar_receitas_detalhe_sns24, listar_pedidos_renovacao_sns24) em separado."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "listar_receitas_detalhe_sns24",
            "description": (
                "Lê o detalhe de cada receita ativa: número da receita, medicamentos ainda "
                "por aviar, quantidades, e data de validade/prazo — dados que a listagem "
                "simples de receitas não mostra. Mais lento (uma chamada de visão por "
                "receita). Usar quando o utilizador pergunta especificamente por números de "
                "receita ou prazos de validade, não para perguntas gerais sobre medicação."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "obter_opcoes_renovacao_sns24",
            "description": (
                "Devolve a lista exata de medicamentos disponíveis para pedido de renovação "
                "(textos exatos, tal como aparecem no site). Usar antes de "
                "submeter_renovacao_medicacao_sns24, para saber os nomes exatos a passar."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submeter_renovacao_medicacao_sns24",
            "description": (
                "Submete um pedido de renovação de medicação habitual ao centro de saúde. "
                "AÇÃO REAL — só chamar depois de o utilizador confirmar explicitamente quais "
                "medicamentos pedir nesta chamada específica; nunca encadear automaticamente "
                "a partir de uma leitura. Os nomes em 'medicamentos' têm de ser exatamente os "
                "devolvidos por obter_opcoes_renovacao_sns24."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "medicamentos": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Textos exatos dos medicamentos a pedir renovação.",
                    },
                },
                "required": ["medicamentos"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mapear_sns24",
            "description": (
                "Regista todos os links visíveis na página ATUAL do SNS24 (ou navega para um "
                "URL dado primeiro) em data/<user_id>/sns24_mapa_site.json. Acumula por página "
                "— cada chamada acrescenta/atualiza essa página no mapa, não apaga as outras já "
                "mapeadas. O SNS24 não tem caixa de pesquisa — usar para descobrir a estrutura "
                "do site página a página."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL a mapear. Se omitido, mapeia a página já aberta."},
                },
            },
        },
    },
]

SNS24_REGISTRY: dict[str, object] = {
    "abrir_portal_sns24": abrir_portal_sns24,
    "fechar_portal_sns24": fechar_portal_sns24,
    "ler_pagina_sns24": ler_pagina_sns24,
    "mapear_sns24": mapear_sns24,
    "listar_medicacao_habitual_sns24": listar_medicacao_habitual_sns24,
    "listar_pedidos_renovacao_sns24": listar_pedidos_renovacao_sns24,
    "listar_receitas_detalhe_sns24": listar_receitas_detalhe_sns24,
    "estado_completo_medicacao_sns24": estado_completo_medicacao_sns24,
    "obter_opcoes_renovacao_sns24": obter_opcoes_renovacao_sns24,
    "submeter_renovacao_medicacao_sns24": submeter_renovacao_medicacao_sns24,
    "clicar_texto_sns24": clicar_texto_sns24,
    "navegar_e_ler_sns24": navegar_e_ler_sns24,
    "proximas_consultas_sns24": proximas_consultas_sns24,
}
