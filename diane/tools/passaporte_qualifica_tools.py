# diane/tools/passaporte_qualifica_tools.py
"""
Portal Passaporte Qualifica (www.passaportequalifica.gov.pt) — registo
individual de competências/formações do utilizador (Catálogo Nacional de
Qualificações). Só de LEITURA — nenhuma tool submete ou altera nada.

Domínio SEPARADO do IEFP Online (iefponline.iefp.pt), mas alcançado por
SSO a partir de lá: o link "Passaporte Qualifica" na Área de Gestão do
IEFP (`/IEFP/passaporteQualifica.do`) autentica automaticamente aqui,
desde que já haja sessão válida no IEFP.

Decisão de arquitetura (04/09/2026, depois de um perfil de browser
persistente próprio ter entrado em ciclo no autenticacao.gov.pt — um
perfil Chromium novo, sem histórico/cookies de terceiros já aceites,
nunca completa o login): **este módulo não abre a sua própria sessão**.
Reutiliza sempre a sessão já autenticada e persistente do
`iefp_tools.py` (`iefp._garantir_sessao`, cookies no vault) e continua a
navegação a partir dali, no mesmo browser/context — sem perfil próprio,
sem novo login separado. Mais simples e mais fiável do que replicar o
padrão de perfil persistente do `govpt_tools.py`.

Mapeado manualmente em 04/09/2026 (ver notas privadas secção 2.1) —
este módulo formaliza esse mapeamento em tools reutilizáveis.
"""
from __future__ import annotations
import json
import time
from pathlib import Path

from . import iefp_tools as _iefp

MODULO_ID = "passaporte_qualifica"

# Reaproveita a mesma thread dedicada do IEFP — este módulo nunca abre
# browser próprio, só navega dentro da sessão que o iefp_tools já gere,
# por isso tem de correr sempre na mesma thread que essa sessão.
executar_no_browser_thread = _iefp.executar_no_browser_thread


def _data_dir() -> Path:
    return _iefp._data_dir()


def _screenshots_dir() -> Path:
    return _iefp._screenshots_dir()


_IEFP_ESCOLHA_PERFIL_URL = _iefp._HOME_URL
_PQ_COMPETENCIAS_URL = "https://www.passaportequalifica.gov.pt/competencias/competencias.xhtml"


def _sessao_pq_autenticada(page) -> bool:
    """No Passaporte Qualifica: sinal claro é o cabeçalho 'Bem Vindo(a):
    <NOME>' com botão 'Sair' — visto ao vivo em 04/09/2026."""
    try:
        if "passaportequalifica.gov.pt" not in page.url:
            return False
        texto = page.inner_text("body", timeout=5000)
        return "Bem Vindo" in texto and "Sair" in texto
    except Exception:
        return False


def _entrar_via_iefp(page, user_id: str = "default"):
    """Percurso de cliques confirmado manualmente (notas privadas):
    escolhaPerfil.do -> 'Continuar como <nome>' -> link 'Passaporte
    Qualifica' na Área de Gestão. NÃO faz page.goto direto a nenhuma
    URL interna do IEFP a meio deste percurso — quebra a sessão (regra já
    documentada em CLAUDE.md/REGRAS_SEGURANCA.md)."""
    seletor_continuar = 'a[href*="loginute2.do"]:not([href*="goTo"])'
    ultimo_erro = None
    for tentativa in range(5):
        try:
            page.goto(_IEFP_ESCOLHA_PERFIL_URL, timeout=20000)
        except Exception:
            pass
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        try:
            page.wait_for_selector(seletor_continuar, timeout=10000)
            page.click(seletor_continuar, timeout=10000)
            ultimo_erro = None
            break
        except Exception as e:
            ultimo_erro = e
            time.sleep(3)
    if ultimo_erro is not None:
        raise ultimo_erro
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    time.sleep(1)

    # Link "Passaporte Qualifica" na Área de Gestão -> SSO para
    # passaportequalifica.gov.pt. É target="_blank" com
    # onclick="event.preventDefault()" (abre por JS, não navegação normal)
    # e o seletor por href resolve a 2 elementos (um deles escondido por
    # CSS, ex: versão mobile do menu) — por isso: apanhar a nova aba com
    # expect_page(), e usar o primeiro elemento visível com force=True
    # para ignorar a checagem de visibilidade do Playwright.
    contexto = page.context
    locator = page.locator('a[href*="passaporteQualifica.do"]')
    alvo = locator.first
    try:
        if not locator.first.is_visible():
            alvo = locator.nth(1)
    except Exception:
        pass
    with contexto.expect_page(timeout=20000) as nova_aba_info:
        try:
            alvo.click(timeout=10000, force=True)
        except Exception:
            # último recurso: disparar o clique diretamente no DOM,
            # ignorando por completo as checagens de visibilidade do
            # Playwright (o elemento pode estar escondido por CSS mas
            # ainda ter o handler de clique ligado).
            page.eval_on_selector_all(
                'a[href*="passaporteQualifica.do"]',
                "els => els[0].click()",
            )
    nova_pagina = nova_aba_info.value
    try:
        nova_pagina.wait_for_load_state("networkidle", timeout=20000)
    except Exception:
        pass
    time.sleep(2)

    # Substitui a "page" ativa desta sessão pela nova aba (o resto do
    # módulo — ler/mapear — deve continuar a atuar sobre ela).
    _iefp._session(user_id)["page"] = nova_pagina
    return nova_pagina


def _garantir_sessao(user_id: str = "default"):
    """Garante sessão no Passaporte Qualifica reaproveitando SEMPRE a
    sessão (já autenticada, com cookies no vault) do IEFP — nunca abre
    browser/perfil próprio."""
    page = _iefp._garantir_sessao(user_id)

    page.goto(_PQ_COMPETENCIAS_URL, timeout=20000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    time.sleep(1)

    if _sessao_pq_autenticada(page):
        return page

    # Ainda não tem SSO feito para este domínio nesta sessão — refaz o
    # percurso a partir do IEFP (a sessão do IEFP em si já está garantida
    # por _iefp._garantir_sessao acima, incluindo login manual se preciso).
    # Abre numa aba nova (target="_blank" no link do IEFP) — passa a ser
    # essa a página ativa da sessão.
    page = _entrar_via_iefp(page, user_id=user_id)

    if not _sessao_pq_autenticada(page):
        raise RuntimeError(
            "Não foi possível confirmar autenticação no Passaporte Qualifica "
            "depois do percurso de SSO a partir do IEFP. O browser continua "
            "aberto — verifica o ecrã e pede para tentar de novo."
        )

    print("[TRATAKI] ✅ Sessão do Passaporte Qualifica confirmada")
    return page


# ---------------------------------------------------------------------------
# Tool 1 — ler_pagina_passaporte_qualifica (LEITURA APENAS)
# ---------------------------------------------------------------------------
def ler_pagina_passaporte_qualifica(
    url: str = None,
    pergunta: str = "O que está nesta página? Resume o conteúdo relevante.",
    user_id: str = "default",
) -> dict:
    """
    Faz SSO a partir do IEFP (login manual se necessário) e lê uma página
    do Passaporte Qualifica com visão — por exemplo o Resumo de
    Competências, Modalidades de Qualificação ou Outras Formações.
    LEITURA APENAS.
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
        ss_path = str(_screenshots_dir() / f"passaporte_qualifica_leitura_{ts}.png")
        page.screenshot(path=ss_path, full_page=True)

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
                    f"Texto extraído de uma página do Passaporte Qualifica (registo individual "
                    f"de competências/formações do Catálogo Nacional de Qualificações).\n"
                    f"URL: {page.url}\n\nPergunta: {pergunta}\n\nTEXTO DA PÁGINA:\n{texto_pagina}\n\n"
                    "REGRAS: lista todas as formações/unidades de competência encontradas com "
                    "código, entidade, datas e estado (Certificado/Desistente/etc); distingue "
                    "'Componente Escolar/Base' de 'Componente Profissional/Tecnológica'; "
                    "nunca sugiras clicar em botões de submissão — este é um modo só de leitura."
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
# Tool 2 — mapear_passaporte_qualifica (descoberta de estrutura)
# ---------------------------------------------------------------------------
def mapear_passaporte_qualifica(user_id: str = "default") -> dict:
    """
    Faz SSO a partir do IEFP (login manual se necessário), lê a página
    principal de competências e regista todos os links visíveis em
    data/<user_id>/passaporte_qualifica_mapa_site.json. Os 3 separadores
    (Resumo de Competências, Modalidades de Qualificação, Outras
    Formações) são abas geridas por JavaScript, não URLs distintas — este
    mapa não os apanha automaticamente; ver notas privadas secção 2.1
    para a estrutura de cada um, mapeada manualmente.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    try:
        ts = time.strftime("%Y%m%d_%H%M%S")
        ss_path = str(_screenshots_dir() / f"passaporte_qualifica_mapa_{ts}.png")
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
        mapa_path = _data_dir() / user_id / "passaporte_qualifica_mapa_site.json"
        mapa_path.parent.mkdir(exist_ok=True)
        with open(mapa_path, "w", encoding="utf-8") as f:
            json.dump(mapa, f, ensure_ascii=False, indent=2)

        return {
            "status": "ok",
            "resumo": f"Mapa do Passaporte Qualifica guardado — {len(unicos)} links encontrados.",
            "mapa_path": str(mapa_path),
            "screenshot": ss_path,
        }
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao mapear: {e}"}


# ---------------------------------------------------------------------------
# Tool 3 — fechar_portal_passaporte_qualifica
# ---------------------------------------------------------------------------
def fechar_portal_passaporte_qualifica(user_id: str = "default") -> dict:
    """Este módulo não tem browser próprio — reaproveita sempre a sessão
    do IEFP. Fechar aqui fecha a sessão do IEFP também (é o mesmo
    browser)."""
    return _iefp.fechar_portal_iefp(user_id)


PASSAPORTE_QUALIFICA_TOOLS: list[dict] = [
    {"type": "function", "function": {
        "name": "ler_pagina_passaporte_qualifica",
        "description": (
            "Faz SSO a partir do IEFP Online (login manual se necessário) e lê uma página "
            "do Passaporte Qualifica com visão — o registo individual de competências e "
            "formações do utilizador (Catálogo Nacional de Qualificações). LEITURA APENAS."
        ),
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string", "description": "URL específico do Passaporte Qualifica a abrir. Se omitido, lê a página principal de competências."},
            "pergunta": {"type": "string", "description": "Pergunta específica sobre o conteúdo."},
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "mapear_passaporte_qualifica",
        "description": (
            "Faz SSO a partir do IEFP Online e regista todos os links visíveis na página "
            "principal de competências do Passaporte Qualifica."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
    {"type": "function", "function": {
        "name": "fechar_portal_passaporte_qualifica",
        "description": "Fecha o browser do Passaporte Qualifica.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
]

PASSAPORTE_QUALIFICA_REGISTRY: dict[str, object] = {
    "ler_pagina_passaporte_qualifica": ler_pagina_passaporte_qualifica,
    "mapear_passaporte_qualifica": mapear_passaporte_qualifica,
    "fechar_portal_passaporte_qualifica": fechar_portal_passaporte_qualifica,
}
