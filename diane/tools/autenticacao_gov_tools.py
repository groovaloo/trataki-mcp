# diane/tools/autenticacao_gov_tools.py
"""
Autenticação.gov (autenticacao.gov.pt) — Cartão de Cidadão, Chave Móvel
Digital, atributos profissionais e, sobretudo, ASSINATURA DIGITAL qualificada
de PDFs (vale como assinatura manuscrita em Portugal, para documentos oficiais
e não oficiais). Mapeado ao vivo a 23/11/2026 — ver notas privadas.

Partilha a sessão de browser (perfil persistente e login) do módulo gov.pt:
corre na MESMA thread dedicada e reutiliza govpt_tools._garantir_sessao, para
nunca haver dois Chromium a abrir o mesmo perfil.

REGRA: o PIN da Chave Móvel Digital e o código SMS são sempre do utilizador —
nenhuma ferramenta os preenche. Também NÃO se automatiza alterar/desbloquear
o PIN, cancelar a Chave Móvel nem ativar a assinatura: é só ler e assinar.
"""
from __future__ import annotations
import json
import time
from pathlib import Path

from diane.tools import govpt_tools as govpt

MODULO_ID = "autenticacao_gov"
_BASE = "https://www.autenticacao.gov.pt"

executar_no_browser_thread = govpt.executar_no_browser_thread

_DESTINOS = {
    "inicio": _BASE + "/",
    "cartao_cidadao": _BASE + "/web/guest/cartao-cidadao",
    "chave_movel_digital": _BASE + "/web/guest/chave-movel-digital",
    "assinatura_cmd": _BASE + "/web/guest/cmd-assinatura",
    "assinatura_cartao_cidadao": _BASE + "/web/guest/cartao-cidadao/assinatura-digital",
    "atributos_profissionais": _BASE + "/web/guest/atributos-profissionais",
    "faturas_safe": _BASE + "/web/guest/servico-de-assinatura-de-faturas-eletronicas-safe",
    "entidades_aderentes": _BASE + "/web/guest/entidades-aderentes",
    "ajuda": _BASE + "/web/guest/perguntas-frequentes",
    "mapa_do_site": _BASE + "/web/guest/mapa",
}


def _estado_path(user_id: str) -> Path:
    d = govpt._data_dir() / user_id
    d.mkdir(parents=True, exist_ok=True)
    return d / "autenticacao_gov_estado.json"


def _guardar_estado(user_id: str) -> None:
    """Guarda cookies (incluindo os de sessão, que o perfil do browser perde ao
    fechar) e localStorage. data/ está fora do git — nunca enviar este ficheiro.
    Não prolonga a sessão no servidor: só evita perdê-la ao fechar o browser."""
    try:
        ctx = govpt._session(user_id)["context"]
        if ctx is not None:
            ctx.storage_state(path=str(_estado_path(user_id)))
            _estado_path(user_id).chmod(0o600)
    except Exception as e:
        print(f"[TRATAKI] aviso: não guardei o estado do autenticacao.gov: {e}", flush=True)


def _restaurar_estado(user_id: str) -> None:
    try:
        ctx = govpt._session(user_id)["context"]
        caminho = _estado_path(user_id)
        if ctx is not None and caminho.exists():
            ctx.add_cookies(json.loads(caminho.read_text()).get("cookies", []))
    except Exception as e:
        print(f"[TRATAKI] aviso: não restaurei o estado do autenticacao.gov: {e}", flush=True)


def _mapa_path(user_id: str) -> Path:
    d = govpt._data_dir() / user_id
    d.mkdir(parents=True, exist_ok=True)
    return d / "autenticacao_gov_mapa_site.json"


def abrir_autenticacao_gov(destino: str = "inicio", user_id: str = "default") -> dict:
    url = _DESTINOS.get(destino)
    if not url:
        return {"status": "erro", "resumo": f"Destino desconhecido: {destino}. Disponíveis: {list(_DESTINOS)}"}
    try:
        page = govpt._garantir_sessao(user_id, url_destino=url)
        time.sleep(1)
        return {"status": "ok", "url": page.url, "titulo": page.title()}
    except Exception as e:
        return {"status": "erro", "resumo": str(e)[:300]}


def ler_pagina_autenticacao_gov(user_id: str = "default") -> dict:
    """Texto visível da página atual (sem visão): título, texto e links."""
    try:
        page = govpt._garantir_sessao(user_id)
        texto = page.inner_text("body", timeout=8000)[:4000]
        return {"status": "ok", "url": page.url, "texto": texto}
    except Exception as e:
        return {"status": "erro", "resumo": str(e)[:300]}


def mapear_autenticacao_gov(url: str = None, user_id: str = "default") -> dict:
    """Regista os links da página atual (ou de um URL dado) em
    data/<user_id>/autenticacao_gov_mapa_site.json, acumulando por página."""
    try:
        page = govpt._garantir_sessao(user_id, url_destino=url)
        time.sleep(1)
        links = []
        for a in page.query_selector_all("a"):
            h = a.get_attribute("href") or ""
            t = (a.inner_text() or "").strip().replace("\n", " ")
            if t and h and not h.startswith(("javascript", "mailto", "#")):
                links.append({"texto": t[:90], "href": h})
        caminho = _mapa_path(user_id)
        mapa = json.loads(caminho.read_text()) if caminho.exists() else {}
        mapa[page.url] = {"titulo": page.title(), "links": links,
                          "mapeado_em": time.strftime("%Y-%m-%d %H:%M")}
        caminho.write_text(json.dumps(mapa, ensure_ascii=False, indent=2))
        return {"status": "ok", "url": page.url, "n_links": len(links),
                "ficheiro": str(caminho)}
    except Exception as e:
        return {"status": "erro", "resumo": str(e)[:300]}


def fechar_autenticacao_gov(user_id: str = "default") -> dict:
    return govpt.fechar_portal_govpt(user_id)


# ---------------------------------------------------------------------------
# Assinatura digital de PDF com a Chave Móvel Digital (autenticacao.gov.pt)
# Mapeado ao vivo a 23/11/2026. Passos do site:
#   Introdução -> Escolha de Documento -> Pré-Visualização -> Detalhes da
#   Assinatura -> Pedido de Assinatura (telemóvel + PIN + código SMS) ->
#   Confirmação -> Descarregar Documento.
# ARMADILHA: na "Escolha de Documento", depois de escolher o ficheiro (Pesquisar)
# é PRECISO carregar no botão azul "Carregar Documento" — sem isso não aparece
# nenhum botão para avançar. Máx. 3 MB. O selo da assinatura cai no TOPO da
# primeira página: o PDF deve ter ~30 mm em branco aí, senão tapa o título.
# O PIN e o código SMS são SEMPRE do utilizador — nunca são automatizados.
# ---------------------------------------------------------------------------
_CMD_ASSINATURA_URL = (
    "https://cmd.autenticacao.gov.pt/Ama.Authentication.Frontend/"
    "Processes/DigitalSignature/DigitalSignatureIntro.aspx"
)


def assinar_pdf_cmd(caminho_pdf: str, pasta_destino: str = None, espera_s: int = 900,
                    so_preparar: bool = False, pagina: str = "1", posicao: int = 2,
                    orientacao: str = "vertical", motivo: str = "", local: str = "",
                    user_id: str = "default") -> dict:
    """Prepara a assinatura de um PDF com a Chave Móvel Digital e espera que o
    utilizador ponha o PIN e o código SMS. Quando ele descarrega o PDF
    assinado, guarda-o em pasta_destino (por omissão, ao lado do original)
    como <nome>_ASSINADO.pdf. pagina: número ou 'ultima'. posicao: 1-18 (grelha
    3 colunas x 6 linhas; 1 = topo esquerda, 2 = topo centro). so_preparar=True
    pára no pedido do PIN (para testes, sem assinar)."""
    pdf = Path(caminho_pdf).expanduser()
    if not pdf.is_file() or pdf.suffix.lower() != ".pdf":
        return {"status": "erro", "resumo": f"PDF não encontrado: {caminho_pdf}"}
    if pdf.stat().st_size > 3 * 1024 * 1024:
        return {"status": "erro", "resumo": "O PDF tem mais de 3 MB (limite do serviço)."}
    destino = Path(pasta_destino).expanduser() if pasta_destino else pdf.parent
    destino.mkdir(parents=True, exist_ok=True)
    saida = destino / f"{pdf.stem}_ASSINADO.pdf"
    try:
        page = govpt._garantir_sessao(user_id)
        _restaurar_estado(user_id)
        page.goto(_CMD_ASSINATURA_URL, timeout=20000)
        time.sleep(2)
        page.get_by_text("Avançar", exact=False).first.click()
        time.sleep(3)
        # Ficheiro: input real (#uploadBtn). Só depois de escolhido aparece o
        # botão #MainContent_btnUploadDoc ("Carregar Documento"), que é
        # PRECISO carregar. ("PESQUISAR" é um span: clicar por texto falha.)
        page.set_input_files("#uploadBtn", str(pdf))
        page.wait_for_selector("#MainContent_btnUploadDoc", state="visible", timeout=10000)
        page.click("#MainContent_btnUploadDoc")
        time.sleep(5)
        # "Tem a certeza que é este o documento?" -> Sim
        page.click("#MainContent_btnYes")
        page.wait_for_selector("#MainContent_cbSignVisibility", timeout=15000)
        # Detalhes da assinatura: visível, orientação, página, posição (1-18)
        page.check("#MainContent_cbSignVisibility")
        page.wait_for_selector("#MainContent_txtPage", state="visible", timeout=10000)
        page.check("#MainContent_rblOrientation_1" if orientacao.lower().startswith("v") else "#MainContent_rblOrientation_0")
        if motivo:
            page.fill("#MainContent_txtReason", motivo)
        if local:
            page.fill("#MainContent_txtLocal", local)
        if str(pagina).lower().startswith("ult"):
            page.check("#MainContent_lastPage")
        else:
            page.fill("#MainContent_txtPage", str(pagina))
        n = max(1, min(18, int(posicao))) - 1
        page.click(f"#MainContent_gvSignPosition_cell{n % 3}_{n // 3}")
        time.sleep(1)
        page.click("#MainContent_btnSignDetails")
        time.sleep(5)
        texto = page.inner_text("body", timeout=8000)[:700].replace("\n", " | ")
        if so_preparar:
            return {"status": "ok", "resumo": "Chegou ao pedido de assinatura (modo teste, sem PIN).",
                    "pagina": page.url, "texto": texto}
        print("[TRATAKI] ✍️  Detalhes preenchidos. O utilizador mete o "
              "telemóvel, o PIN e o código SMS e descarrega o PDF assinado.", flush=True)
        with page.expect_download(timeout=espera_s * 1000) as dl:
            pass
        dl.value.save_as(str(saida))
        _guardar_estado(user_id)
        return {"status": "ok", "resumo": f"PDF assinado guardado em {saida}", "ficheiro": str(saida)}
    except Exception as e:
        return {"status": "erro", "resumo": f"Assinatura não concluída: {str(e)[:300]}"}



AUTENTICACAO_GOV_TOOLS = [
    {"type": "function", "function": {
        "name": "abrir_autenticacao_gov",
        "description": "Abre uma página do autenticacao.gov.pt (CC, Chave Móvel Digital, assinatura, atributos profissionais, ajuda). Só leitura.",
        "parameters": {"type": "object", "properties": {"destino": {"type": "string", "enum": list(_DESTINOS)}}}}},
    {"type": "function", "function": {
        "name": "ler_pagina_autenticacao_gov",
        "description": "Devolve o texto visível da página atual do autenticacao.gov.pt (sem visão).",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "mapear_autenticacao_gov",
        "description": "Regista os links da página atual (ou de um URL dado) em data/<user>/autenticacao_gov_mapa_site.json, acumulando por página.",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}}}}},
    {
        "type": "function",
        "function": {
            "name": "assinar_pdf_cmd",
            "description": (
                "Assina um PDF (até 3 MB) com a Chave Móvel Digital em autenticacao.gov.pt. "
                "Abre o serviço, carrega o ficheiro e carrega em 'Carregar Documento'; o "
                "UTILIZADOR segue os passos e mete o PIN e o código SMS (nunca automatizado). "
                "Quando ele descarrega o PDF assinado, guarda-o como <nome>_ASSINADO.pdf. "
                "O PDF deve ter ~30 mm de espaço em branco no topo (o selo cai aí)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "caminho_pdf": {"type": "string", "description": "Caminho completo do PDF a assinar."},
                    "pasta_destino": {"type": "string", "description": "Pasta onde guardar o assinado (por omissão, a do original)."},
                    "espera_s": {"type": "integer", "description": "Segundos a esperar pelo utilizador (por omissão 900)."},
                    "so_preparar": {"type": "boolean", "description": "Só testar até ao pedido do PIN, sem assinar."},
                    "pagina": {"type": "string", "description": "Página do selo: número ou 'ultima' (por omissão 1)."},
                    "posicao": {"type": "integer", "description": "Posição do selo, 1-18 (grelha 3x6; 1 topo esquerda, 2 topo centro; por omissão 2)."},
                    "orientacao": {"type": "string", "enum": ["vertical", "horizontal"], "description": "Orientação do PDF (por omissão vertical)."},
                    "motivo": {"type": "string"}, "local": {"type": "string"},
                },
                "required": ["caminho_pdf"],
            },
        },
    },
    {"type": "function", "function": {
        "name": "fechar_autenticacao_gov",
        "description": "Fecha a sessão de browser partilhada com o gov.pt.",
        "parameters": {"type": "object", "properties": {}}}},
]

AUTENTICACAO_GOV_REGISTRY: dict[str, object] = {
    "abrir_autenticacao_gov": abrir_autenticacao_gov,
    "ler_pagina_autenticacao_gov": ler_pagina_autenticacao_gov,
    "mapear_autenticacao_gov": mapear_autenticacao_gov,
    "assinar_pdf_cmd": assinar_pdf_cmd,
    "fechar_autenticacao_gov": fechar_autenticacao_gov,
}
