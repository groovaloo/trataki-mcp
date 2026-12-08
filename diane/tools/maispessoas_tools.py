# diane/tools/maispessoas_tools.py
"""
Cartão Mais Pessoas (Ticket Restaurant / Segurança Social, maispessoas.ticket.pt)
— leitura de saldo e movimentos. Módulo pedido pelo utilizador em 24/11/2026.

SÓ DE LEITURA: não existe aqui nenhuma tool que altere dados, delegue
utilizadores ou ligue contas.

LOGIN: o portal rejeita o Playwright/Chrome automatizado (testado em
24/11/2026: as credenciais certas falham), mas aceita o Opera normal. Por isso
este módulo NÃO abre browser próprio nem escreve credenciais: liga-se por CDP
a um Opera que o utilizador já arrancou e onde já entrou:

    opera --remote-debugging-port=9222      (Opera totalmente fechado antes)

URL de ligação alterável com TRATAKI_CDP_URL. O Opera só aceita a flag no
arranque; se já estava aberto, o comando é absorvido e a porta não abre.
"""
from __future__ import annotations

import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from diane.tools import login_espera as _le

MODULO_ID = "maispessoas"

_CDP_URL = os.getenv("TRATAKI_CDP_URL", "http://localhost:9222")
_URL_MOVIMENTOS = "https://maispessoas.ticket.pt/app/main/balances-movements"

_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mp-browser")


def _log(*args, **kwargs) -> None:
    kwargs.setdefault("file", sys.stderr)
    kwargs.setdefault("flush", True)
    print(*args, **kwargs)


def executar_no_browser_thread(fn, *args, **kwargs):
    """Playwright síncrono: sempre na mesma thread dedicada a este módulo."""
    _pendente = _le.recusar_se_pendente(MODULO_ID)
    if _pendente is not None:
        return _pendente
    return _EXECUTOR.submit(fn, *args, **kwargs).result()


def _num(txt: str) -> float:
    return float(txt.replace("€", "").replace("+", "").replace("-", "")
                 .replace(" ", "").replace("\xa0", "").replace(",", "."))


def _iso(d: str) -> str:
    """'dd/mm/aaaa' -> 'aaaa-mm-dd' (aceita já ISO)."""
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", d)
    return f"{m[3]}-{m[2]}-{m[1]}" if m else d


def _ddmmaaaa(d: str) -> str:
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", d)
    return f"{m[3]}/{m[2]}/{m[1]}" if m else d


def _pagina_logada(pw):
    """Liga ao Opera por CDP e devolve (browser, page) já no portal autenticado."""
    try:
        browser = pw.chromium.connect_over_cdp(_CDP_URL)
    except Exception:
        return None, None, {
            "status": "erro",
            "resumo": (
                f"Não consegui ligar ao Opera em {_CDP_URL}. Fecha o Opera por "
                "completo e abre-o com: opera --remote-debugging-port=9222 — "
                "depois entra em maispessoas.ticket.pt."
            ),
        }
    page = None
    for ctx in browser.contexts:
        for pg in ctx.pages:
            if "maispessoas.ticket.pt" in pg.url:
                page = pg
    if page is None:
        ctx = browser.contexts[0]
        page = ctx.new_page()
    # Recarrega sempre: parte de um estado limpo (página 1, sem filtros).
    page.goto(_URL_MOVIMENTOS, wait_until="domcontentloaded")
    page.wait_for_selector("#StartDate", timeout=15000)
    page.wait_for_timeout(1500)
    if "/account/login" in page.url:
        return browser, None, {
            "status": "erro",
            "resumo": "Sessão não iniciada no Opera: entra tu em maispessoas.ticket.pt e repete.",
        }
    return browser, page, None


def _ler(page) -> dict:
    corpo = page.inner_text("body")
    saldo = re.search(r"Saldo dispon[ií]vel\s+([\d.,]+)\s*€", corpo)
    expira = re.search(r"([\d.,]+)\s+expiram em ([^\n]+)", corpo)
    movs = []
    for linha in page.query_selector_all("tbody tr"):
        m = re.search(r"(\d{2}/\d{2}/\d{4})\s+(.+?)\s+([+-])\s+([\d.,]+)\s*€",
                      linha.inner_text(), flags=re.S)
        if m:
            movs.append({
                "data": _iso(m[1]),
                "descricao": " ".join(m[2].split()),
                "tipo": "credito" if m[3] == "+" else "debito",
                "valor": _num(m[4]),
            })
    total = re.search(r"Total:\s*(\d+)", corpo)
    return {
        "saldo_disponivel": _num(saldo[1]) if saldo else None,
        "a_expirar": ({"valor": _num(expira[1]), "ate": expira[2].strip()} if expira else None),
        "total_no_site": int(total[1]) if total else None,
        "movimentos": movs,
    }


def _pesquisar(page, inicio: str = "01/01/2025") -> dict:
    """O site só mostra a lista depois de Pesquisar (e sem datas dá só ~1 mês).
    Por isso: Pesquisar, depois datas (re-tentadas até o campo as aceitar),
    Pesquisar outra vez, e 500 linhas por página. Filtro fino é feito em código."""
    page.get_by_text("Pesquisar", exact=True).click()
    page.wait_for_selector("tbody tr", timeout=15000)
    for campo, valor in (("StartDate", _ddmmaaaa(_iso(inicio))),
                         ("EndDate", date.today().strftime("%d/%m/%Y"))):
        for _ in range(3):
            el = page.locator("#" + campo)
            el.click()
            el.fill(valor)
            page.keyboard.press("Escape")
            page.get_by_text("Saldos e Movimentos").last.click()  # fecha o calendário
            page.wait_for_timeout(500)
            if el.input_value() == valor:
                break
    page.get_by_text("Pesquisar", exact=True).click()
    page.wait_for_timeout(3000)
    dd = page.locator(".p-paginator-rpp-options").locator("visible=true").first
    if dd.count():
        dd.click()
        page.locator(".p-dropdown-item", has_text="500").first.click()
        try:
            total = _ler(page)["total_no_site"] or 0
            page.wait_for_function(
                "n => document.querySelectorAll('tbody tr').length >= n",
                arg=min(total, 500), timeout=15000)
        except Exception:
            pass
        page.wait_for_timeout(500)
    return _ler(page)


def saldo_maispessoas(user_id: str = "default") -> dict:
    """Saldo disponível e valor a expirar (LEITURA)."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser, page, erro = _pagina_logada(pw)
        if erro:
            return erro
        res = _pesquisar(page)
        return {
            "status": "ok",
            "saldo_disponivel": res["saldo_disponivel"],
            "a_expirar": res["a_expirar"],
            "resumo": f"Saldo disponível: {res['saldo_disponivel']} €"
                      + (f"; {res['a_expirar']['valor']} € expiram em {res['a_expirar']['ate']}"
                         if res["a_expirar"] else ""),
        }


def movimentos_maispessoas(data_inicio: str, data_fim: str = "", user_id: str = "default") -> dict:
    """Movimentos entre duas datas (aaaa-mm-dd ou dd/mm/aaaa). LEITURA."""
    from playwright.sync_api import sync_playwright
    ini, fim = _iso(data_inicio), _iso(data_fim) if data_fim else date.today().isoformat()
    with sync_playwright() as pw:
        browser, page, erro = _pagina_logada(pw)
        if erro:
            return erro
        res = _pesquisar(page, ini)
        res["movimentos"] = [m for m in res["movimentos"] if ini <= m["data"] <= fim]
        creditos = [m for m in res["movimentos"] if m["tipo"] == "credito"]
        _ajuste = lambda m: m["descricao"].startswith(("ANULACAO", "DEVOLUCAO"))
        ajustes = [m for m in res["movimentos"] if _ajuste(m)]
        debitos = [m for m in res["movimentos"] if m["tipo"] == "debito" and not _ajuste(m)]
        por_mes: dict[str, dict] = {}
        for m in res["movimentos"]:
            if _ajuste(m):
                continue
            mes = por_mes.setdefault(m["data"][:7], {"creditado": 0.0, "gasto": 0.0})
            mes["creditado" if m["tipo"] == "credito" else "gasto"] += m["valor"]
        meses_gasto = [v["gasto"] for v in por_mes.values() if v["gasto"]]
        totais = {
            "creditado": round(sum(m["valor"] for m in creditos), 2),
            "gasto": round(sum(m["valor"] for m in debitos), 2),
            # Anulações/devoluções (ex.: maio/2026) saem do "gasto" e do crédito líquido.
            "creditado_liquido": round(sum(m["valor"] for m in creditos)
                                       - sum(m["valor"] for m in ajustes), 2),
            "media_gasto_mensal": round(sum(meses_gasto) / len(meses_gasto), 2) if meses_gasto else 0.0,
            "por_mes": {k: {a: round(b, 2) for a, b in v.items()} for k, v in sorted(por_mes.items())},
        }
        return {
            "status": "ok",
            "saldo_disponivel": res["saldo_disponivel"],
            "a_expirar": res["a_expirar"],
            "total_no_site": res["total_no_site"],
            "primeiro_credito": min((m["data"] for m in creditos), default=None),
            "totais": totais,
            "movimentos": res["movimentos"],
            "resumo": f"{len(res['movimentos'])} movimentos no período ({res['total_no_site']} no total); "
                      f"primeiro crédito: {min((m['data'] for m in creditos), default='nenhum')}.",
        }


def _escolher(page, idx: int, texto: str) -> bool:
    """Abre o p-dropdown nº idx e escolhe a opção cujo texto é `texto` (sem acentos/maiúsculas)."""
    import unicodedata
    norm = lambda t: "".join(c for c in unicodedata.normalize("NFD", t)
                             if unicodedata.category(c) != "Mn").upper().strip()
    page.locator("p-dropdown").nth(idx).click()
    page.wait_for_timeout(600)
    for o in page.query_selector_all(".p-dropdown-item"):
        if norm(o.inner_text()) == norm(texto):
            o.click()
            page.wait_for_timeout(800)
            return True
    page.keyboard.press("Escape")
    return False


def pontos_venda_maispessoas(distrito: str, concelho: str = "", user_id: str = "default") -> dict:
    """Pontos de venda aderentes por distrito (e concelho). LEITURA."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser, page, erro = _pagina_logada(pw)
        if erro:
            return erro
        page.goto("https://maispessoas.ticket.pt/app/main/locationSales", wait_until="domcontentloaded")
        page.wait_for_selector("p-dropdown", timeout=15000)
        page.wait_for_timeout(1500)
        if not _escolher(page, 0, distrito):
            return {"status": "erro", "resumo": f"Distrito '{distrito}' não existe na lista do site."}
        if concelho and not _escolher(page, 1, concelho):
            return {"status": "erro", "resumo": f"Concelho '{concelho}' não existe nesse distrito."}
        page.get_by_text("Pesquisar", exact=True).click()
        page.wait_for_timeout(3000)
        dd = page.locator(".p-paginator-rpp-options").locator("visible=true").first
        if dd.count():
            dd.click()
            page.locator(".p-dropdown-item", has_text="500").first.click()
            page.wait_for_timeout(2500)
        pontos = []
        for linha in page.query_selector_all("tbody tr"):
            c = [" ".join(td.inner_text().split()) for td in linha.query_selector_all("td")]
            if len(c) >= 4:
                pontos.append({"nome": c[0], "morada": c[1], "distrito": c[2], "concelho": c[3]})
        return {"status": "ok", "total": len(pontos), "pontos": pontos,
                "resumo": f"{len(pontos)} pontos de venda aderentes."}


MAISPESSOAS_REGISTRY = {
    "pontos_venda_maispessoas": pontos_venda_maispessoas,
    "saldo_maispessoas": saldo_maispessoas,
    "movimentos_maispessoas": movimentos_maispessoas,
}

MAISPESSOAS_TOOLS: list[dict] = [
    {"type": "function", "function": {
        "name": "pontos_venda_maispessoas",
        "description": (
            "Pontos de venda aderentes ao cartão Mais Pessoas num distrito (e concelho, opcional). "
            "Distritos em maiúsculas sem acento, ex.: LEIRIA. LEITURA APENAS."
        ),
        "parameters": {"type": "object", "properties": {
            "distrito": {"type": "string", "description": "Ex.: LEIRIA."},
            "concelho": {"type": "string", "description": "Ex.: LISBOA. Opcional."},
        }, "required": ["distrito"]},
    }},
    {"type": "function", "function": {
        "name": "saldo_maispessoas",
        "description": (
            "Saldo disponível do cartão Mais Pessoas (cartão social, Santa Casa) e quanto "
            "expira e quando. Liga-se ao Opera do utilizador (porta 9222, sessão já iniciada). "
            "LEITURA APENAS."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
    {"type": "function", "function": {
        "name": "movimentos_maispessoas",
        "description": (
            "Movimentos (carregamentos e compras) do cartão Mais Pessoas entre duas datas, "
            "com a data do primeiro crédito. Útil para provar desde quando recebe o apoio. "
            "Datas aaaa-mm-dd ou dd/mm/aaaa. LEITURA APENAS."
        ),
        "parameters": {"type": "object", "properties": {
            "data_inicio": {"type": "string", "description": "Data inicial."},
            "data_fim": {"type": "string", "description": "Data final. Por omissão, hoje."},
        }, "required": ["data_inicio"]},
    }},
]
