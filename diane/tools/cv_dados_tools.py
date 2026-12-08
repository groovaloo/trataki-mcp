# diane/tools/cv_dados_tools.py
"""
Recolha de dados de emprego/CV (só LEITURA) para alimentar um CV.

Fontes:
  - IEFP Online: Meus Currículos -> "Visualizar" (assistente só de leitura,
    8 passos: dados pessoais, contacto, educação, experiência, competências,
    formação profissional, conhecimentos, profissão pretendida).
  - Passaporte Qualifica: separadores Resumo de Competências, Modalidades
    de Qualificação e Outras Formações (reutiliza pq).
  - Europass (europass.europa.eu): perfil do utilizador, login EU Login
    feito SEMPRE manualmente, janela visível, perfil de browser persistente.

REGRAS (não negociáveis):
  - Nunca escreve passwords, códigos ou credenciais — o login é sempre do
    utilizador. Nunca clica em nada que grave/submeta/altere/apague: os
    únicos cliques são navegação (Próximo, separadores, "Visualizar").
  - Resultado guardado ENCRIPTADO no vault (data/<user_id>/cv_dados/*.enc);
    lê-se por MCP com ler_dados_cv.

O IEFP corre na thread do IEFP (partilha a sessão); o Europass corre numa
thread própria (um sync_playwright() vivo por thread — ver ARQUITETURA.md).
"""
from __future__ import annotations

import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from diane.tools import login_espera as _le
from . import iefp_tools as _iefp
from . import passaporte_qualifica_tools as _pq

MODULO_ID = "cv_dados"

_HEADLESS = os.getenv("TRATAKI_HEADLESS", "false").lower() == "true"

# Cliques permitidos: só estes textos (navegação). Tudo o resto é ignorado.
_CLIQUES_PROIBIDOS = re.compile(
    r"gravar|guardar|submeter|enviar|apagar|remover|eliminar|anular|confirmar|"
    r"alterar|editar|delete|save|submit|remove|edit", re.I)

_EUROPASS_URL = "https://europass.europa.eu/pt/europass-digital-tools/europass-profile"
_EUROPASS_PERFIL_URL = "https://europa.eu/europass/eportfolio/screen/profile"

_EUROPASS_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cvdados-europass")
_EUROPASS: dict[str, dict] = {}

# O IEFP e o Passaporte Qualifica usam a thread do IEFP.
executar_no_browser_thread = _iefp.executar_no_browser_thread


def _saida_dir(user_id: str) -> Path:
    d = _iefp._data_dir() / user_id / "cv_dados"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _guardar(user_id: str, nome: str, dados: dict, texto: str) -> dict:
    """Guarda ENCRIPTADO no vault (Fernet, TRATAKI_MASTER_KEY) — nunca em claro.
    Ficheiro: data/<user_id>/cv_dados/<nome>.enc (sempre a versão mais recente;
    a anterior fica em <nome>_anterior.enc). Lê-se com a tool ler_dados_cv."""
    from .vault import guardar_cookies_utilizador, carregar_cookies_utilizador
    d = _saida_dir(user_id)
    atual = d / f"{nome}.enc"
    if atual.exists():
        atual.replace(d / f"{nome}_anterior.enc")
    pacote = {"fonte": nome, "gerado_em": time.strftime("%Y-%m-%d %H:%M:%S"),
              "dados": dados, "texto": texto}
    guardar_cookies_utilizador(user_id, atual, pacote)  # o vault aceita qualquer JSON
    return {"guardado_em": str(atual), "encriptado": True}


def _texto(page) -> str:
    try:
        return page.inner_text("body", timeout=8000).strip()
    except Exception:
        return ""


def _espera(page, s: float = 1.0) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=12000)
    except Exception:
        pass
    time.sleep(s)


# ---------------------------------------------------------------------------
# IEFP — currículo (assistente "Consultar Currículo", só leitura)
# ---------------------------------------------------------------------------
def _ir_meus_curriculos(page):
    """escolhaPerfil -> 'Continuar como' -> link Meus Currículos (por clique;
    goto direto a URLs internas quebra a sessão — ver notas privadas)."""
    seletor = 'a[href*="loginute2.do"]:not([href*="goTo"])'
    ultimo = None
    for _ in range(4):
        try:
            page.goto(_iefp._HOME_URL, timeout=20000)
        except Exception:
            pass
        _espera(page, 0)
        try:
            page.wait_for_selector(seletor, timeout=10000)
            page.click(seletor, timeout=10000)
            ultimo = None
            break
        except Exception as e:
            ultimo = e
            time.sleep(3)
    if ultimo is not None:
        raise ultimo
    _espera(page, 1)
    link = page.locator('a[href*="cvUtente2.do"]')
    alvo = link.first
    try:
        if not alvo.is_visible() and link.count() > 1:
            alvo = link.nth(1)
    except Exception:
        pass
    try:
        alvo.click(timeout=10000, force=True)
    except Exception:
        page.eval_on_selector_all('a[href*="cvUtente2.do"]', "els => els[0].click()")
    _espera(page, 1)


def recolher_curriculo_iefp(user_id: str = "default") -> dict:
    """
    Lê (só leitura) o Currículo Principal no IEFP Online, percorrendo o
    assistente "Consultar Currículo" com "Próximo", e guarda o texto de cada
    passo em data/<user_id>/cv_dados/curriculo_iefp_*.json/.txt.
    Login: manual (janela visível); nunca escreve credenciais.
    """
    try:
        page = _iefp._garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão do IEFP: {e}"}
    try:
        _ir_meus_curriculos(page)
        # marcar a 1.ª linha (ativa os botões) e abrir "Visualizar" — só leitura
        cb = page.locator('input[type="checkbox"], input[type="radio"]').first
        try:
            cb.check(timeout=5000, force=True)
        except Exception:
            try:
                cb.click(timeout=5000, force=True)
            except Exception:
                pass
        lista_texto = _texto(page)
        page.click("#ver-curriculoprincipal", timeout=10000)
        _espera(page, 1)

        passos = []
        vistos = set()
        for i in range(1, 12):
            txt = _texto(page)
            chave = txt[:300]
            if chave in vistos:
                break
            vistos.add(chave)
            titulo = ""
            m = re.search(r"(Dados Pessoais|Dados Contacto|Educa[çc][ãa]o e Forma[çc][ãa]o|"
                          r"Experi[êe]ncia Profissional|Compet[êe]ncias|Forma[çc][ãa]o Profissional|"
                          r"Conhecimentos Espec[íi]ficos|Profiss[ãa]o Pretendida)", txt)
            if m:
                titulo = m.group(1)
            passos.append({"passo": i, "titulo": titulo, "texto": txt})
            prox = page.get_by_role("button", name=re.compile(r"^\s*Pr[óo]ximo", re.I))
            if prox.count() == 0:
                prox = page.get_by_text(re.compile(r"^\s*Pr[óo]ximo", re.I))
            if prox.count() == 0:
                break
            alvo = prox.first
            rotulo = (alvo.inner_text() or "").strip()
            if _CLIQUES_PROIBIDOS.search(rotulo):
                break
            # "Próximo" só fica ativo depois de a página ser lida (scroll até ao fim).
            ativo = False
            for _t in range(6):
                try:
                    page.mouse.wheel(0, 4000)
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                except Exception:
                    pass
                time.sleep(1)
                try:
                    if alvo.is_enabled():
                        ativo = True
                        break
                except Exception:
                    break
            if not ativo:
                break
            alvo.click(timeout=8000)
            _espera(page, 1)

        if not passos:
            return {"status": "erro", "resumo": "Não consegui abrir o assistente do currículo."}
        texto = "\n\n".join(f"===== PASSO {p['passo']} {p['titulo']} =====\n{p['texto']}" for p in passos)
        caminhos = _guardar(user_id, "curriculo_iefp",
                            {"fonte": "iefp_online", "lista_curriculos": lista_texto, "passos": passos}, texto)
        if _iefp._session(user_id).get("context"):
            _iefp._guardar_cookies(user_id, _iefp._session(user_id)["context"])
        return {"status": "ok", "resumo": f"Currículo IEFP lido: {len(passos)} passos guardados.", **caminhos}
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao ler o currículo do IEFP: {e}"}


# ---------------------------------------------------------------------------
# Passaporte Qualifica — formações (reutiliza a sessão do IEFP)
# ---------------------------------------------------------------------------
def recolher_formacoes_passaporte(user_id: str = "default") -> dict:
    """
    Lê (só leitura) os 3 separadores do Passaporte Qualifica (Resumo de
    Competências, Modalidades de Qualificação, Outras Formações), com
    paginação das tabelas, e guarda em data/<user_id>/cv_dados/formacoes_pq_*.
    """
    try:
        page = _pq._garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir o Passaporte Qualifica: {e}"}
    try:
        separadores = []
        for nome in ("Resumo de Compet", "Modalidades de Qualifica", "Outras Forma"):
            sep = page.get_by_text(re.compile(nome, re.I)).first
            try:
                sep.click(timeout=8000)
            except Exception:
                continue
            _espera(page, 1.5)
            paginas = []
            vistos = set()
            for _ in range(30):  # limite de segurança na paginação
                txt = _texto(page)
                if txt[:400] in vistos and paginas:
                    break
                vistos.add(txt[:400])
                paginas.append(txt)
                seg = page.locator("a.ui-paginator-next:not(.ui-state-disabled), "
                                   "span.ui-paginator-next:not(.ui-state-disabled)")
                if seg.count() == 0:
                    break
                try:
                    seg.first.click(timeout=5000)
                except Exception:
                    break
                _espera(page, 1)
            separadores.append({"separador": nome, "paginas": paginas})
        if not separadores:
            return {"status": "erro", "resumo": "Não consegui abrir nenhum separador."}
        texto = "\n\n".join(f"===== {s['separador']} =====\n" + "\n---\n".join(s["paginas"])
                            for s in separadores)
        caminhos = _guardar(user_id, "formacoes_pq", {"fonte": "passaporte_qualifica", "separadores": separadores}, texto)
        if _iefp._session(user_id).get("context"):
            _iefp._guardar_cookies(user_id, _iefp._session(user_id)["context"])
        return {"status": "ok", "resumo": f"Passaporte Qualifica lido: {len(separadores)} separadores.", **caminhos}
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao ler o Passaporte Qualifica: {e}"}


# ---------------------------------------------------------------------------
# Europass — perfil (thread própria, perfil persistente, login manual EU Login)
# ---------------------------------------------------------------------------
def _europass_sessao(user_id: str) -> dict:
    return _EUROPASS.setdefault(user_id, {"pw": None, "context": None, "page": None})


def _europass_autenticado(page) -> bool:
    try:
        url = page.url
        if "ecas" in url or "login" in url.lower() or "eulogin" in url.lower():
            return False
        if "europa.eu/europass" not in url and "europass.europa.eu" not in url:
            return False
        txt = page.inner_text("body", timeout=5000)
        return bool(re.search(r"Terminar sess|Sign out|Log out|Logout|O meu perfil|My profile", txt, re.I))
    except Exception:
        return False


def _europass_garantir(user_id: str):
    from playwright.sync_api import sync_playwright
    s = _europass_sessao(user_id)
    if s["page"] is not None:
        try:
            _le.verificar_viva(s["page"])
            return s["page"]
        except Exception:
            _le.fechar_sessao({"browser": s["context"], "page": s["page"], "_pw": s["pw"], "context": s["context"]})
            s.update(pw=None, context=None, page=None)
    perfil = _iefp._data_dir() / user_id / "cv_dados_europass_profile"
    perfil.mkdir(parents=True, exist_ok=True)
    s["pw"] = sync_playwright().start()
    kw = {"headless": _HEADLESS}
    if not _HEADLESS:
        kw["no_viewport"] = True
    s["context"] = s["pw"].chromium.launch_persistent_context(str(perfil), **kw)
    s["page"] = s["context"].pages[0] if s["context"].pages else s["context"].new_page()
    page = s["page"]
    page.goto(_EUROPASS_PERFIL_URL, timeout=30000)
    _espera(page, 2)
    if _europass_autenticado(page):
        return page
    print("[TRATAKI] 🌐 Europass aberto — FAZ O LOGIN (EU Login) na janela.", flush=True)
    ok = _le.esperar_login(page, modulo=MODULO_ID, portal="Europass",
                           verificar=_europass_autenticado, timeout_s=600, log=print)
    if not ok:
        raise RuntimeError("Passaram 600s sem login no Europass. A janela continua aberta — "
                           "faz o login e pede para tentar de novo.")
    _espera(page, 2)
    return page


def _europass_correr(fn, *a, **kw):
    return _EUROPASS_EXECUTOR.submit(fn, *a, **kw).result()


def _recolher_perfil_europass(user_id: str) -> dict:
    try:
        page = _europass_garantir(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir o Europass: {e}"}
    try:
        _espera(page, 2)
        secoes = [{"url": page.url, "texto": _texto(page)}]
        # Só segue links de navegação do perfil (leitura) com estes temas.
        alvos = re.compile(r"experi|educa|forma|compet|idioma|l[ií]ngua|dados pessoais|"
                           r"personal|work|education|skills|language|projet|certif", re.I)
        links = page.eval_on_selector_all(
            "a", "els => els.map(e => ({t: (e.innerText||'').trim(), h: e.href}))")
        feitos = {page.url}
        for l in links:
            if not l["t"] or len(l["t"]) > 60 or l["h"] in feitos:
                continue
            if not alvos.search(l["t"]) or _CLIQUES_PROIBIDOS.search(l["t"]):
                continue
            if "europa.eu" not in l["h"] and "europass" not in l["h"]:
                continue
            feitos.add(l["h"])
            if len(secoes) >= 12:
                break
            try:
                page.goto(l["h"], timeout=20000)
                _espera(page, 1.5)
                secoes.append({"titulo": l["t"], "url": page.url, "texto": _texto(page)})
            except Exception:
                continue
        texto = "\n\n".join(f"===== {s.get('titulo','perfil')} ({s['url']}) =====\n{s['texto']}" for s in secoes)
        caminhos = _guardar(user_id, "perfil_europass", {"fonte": "europass", "secoes": secoes}, texto)
        vazio = all(len(s["texto"]) < 400 for s in secoes)
        resumo = f"Europass lido: {len(secoes)} páginas guardadas."
        if vazio:
            resumo += " Atenção: muito pouco texto — o perfil pode estar vazio."
        return {"status": "ok", "resumo": resumo, **caminhos}
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao ler o Europass: {e}"}


def recolher_perfil_europass(user_id: str = "default") -> dict:
    """Lê (só leitura) o perfil Europass; login EU Login manual, sessão persistente."""
    _pendente = _le.recusar_se_pendente(MODULO_ID)
    if _pendente is not None:
        return _pendente
    return _europass_correr(_recolher_perfil_europass, user_id)


# ---------------------------------------------------------------------------
# Leitura do que já foi guardado (sem browser)
# ---------------------------------------------------------------------------
def ver_dados_cv_guardados(user_id: str = "default") -> dict:
    """Lista o que já foi recolhido (nomes e datas, sem conteúdo)."""
    from .vault import carregar_cookies_utilizador
    out = []
    for p in sorted(_saida_dir(user_id).glob("*.enc")):
        pac = carregar_cookies_utilizador(user_id, p)
        out.append({"nome": p.stem, "gerado_em": (pac or {}).get("gerado_em", "ilegível")})
    return {"status": "ok", "recolhas": out, "resumo": f"{len(out)} recolhas no vault."}


def guardar_dados_cv(fonte: str, conteudo: str, user_id: str = "default") -> dict:
    """RECEBE e guarda encriptado no vault texto enviado por outra sessão (ex: Claude
    Code) — percurso, formações, CV, Europass. `fonte` = nome livre (a-z, 0-9, _)."""
    if not re.fullmatch(r"[a-z0-9_]{1,40}", fonte or ""):
        return {"status": "erro", "resumo": "fonte inválida (usa a-z, 0-9, _; máx. 40)."}
    if not conteudo or not conteudo.strip():
        return {"status": "erro", "resumo": "conteúdo vazio."}
    r = _guardar(user_id, fonte, {"origem": "enviado_por_mcp"}, conteudo)
    return {"status": "ok", "resumo": f"Guardado '{fonte}' ({len(conteudo)} caracteres) no vault.", **r}


def ler_dados_cv(fonte: str = "todas", formato: str = "texto", user_id: str = "default") -> dict:
    """Devolve o conteúdo desencriptado. fonte: curriculo_iefp | formacoes_pq |
    perfil_europass | todas. formato: texto | json."""
    from .vault import carregar_cookies_utilizador
    nomes = [p.stem for p in _saida_dir(user_id).glob("*.enc") if not p.stem.endswith("_anterior")] if fonte == "todas" else [fonte]
    res = {}
    for n in nomes:
        if not re.fullmatch(r"[a-z0-9_]{1,40}", n):
            return {"status": "erro", "resumo": f"Fonte inválida: {n}"}
        pac = carregar_cookies_utilizador(user_id, _saida_dir(user_id) / f"{n}.enc")
        if pac:
            res[n] = {"gerado_em": pac["gerado_em"],
                      "conteudo": pac["texto"] if formato == "texto" else pac["dados"]}
    if not res:
        return {"status": "vazio", "resumo": "Ainda não há dados recolhidos para essa fonte."}
    return {"status": "ok", "resumo": f"{len(res)} fonte(s).", "fontes": res}


# ---------------------------------------------------------------------------
def _schema(nome: str, desc: str) -> dict:
    return {"type": "function", "function": {
        "name": nome, "description": desc,
        "parameters": {"type": "object", "properties": {}, "required": []}}}


CV_DADOS_TOOLS: list[dict] = [
    _schema("recolher_curriculo_iefp",
            "Lê (SÓ LEITURA) o Currículo Principal no IEFP Online (assistente 'Consultar "
            "Currículo', 8 passos: dados, educação, experiência, competências, formação, "
            "profissão pretendida) e guarda em data/<user_id>/cv_dados/. Login manual do "
            "utilizador na janela; nunca escreve credenciais; nunca grava/submete."),
    _schema("recolher_formacoes_passaporte",
            "Lê (SÓ LEITURA) o Passaporte Qualifica — Resumo de Competências, Modalidades de "
            "Qualificação e Outras Formações, com paginação — por SSO a partir do IEFP, e "
            "guarda em data/<user_id>/cv_dados/. Login manual no IEFP se necessário."),
    _schema("recolher_perfil_europass",
            "Lê (SÓ LEITURA) o perfil Europass (europass.europa.eu) e guarda em "
            "data/<user_id>/cv_dados/. Login EU Login sempre manual na janela visível, "
            "sessão persistente. Nunca escreve credenciais; nunca grava/submete."),
    {"type": "function", "function": {
        "name": "guardar_dados_cv",
        "description": "Recebe e guarda ENCRIPTADO no vault texto enviado por outra sessão (ex: Claude "
                       "Code): percurso, formações, CV, perfil Europass. Não lê portais.",
        "parameters": {"type": "object", "properties": {
            "fonte": {"type": "string", "description": "nome livre a-z0-9_ (ex: percurso, formacoes, cv_base, europass)"},
            "conteudo": {"type": "string", "description": "texto a guardar (markdown/JSON em texto)"}},
            "required": ["fonte", "conteudo"]}}},
    _schema("ver_dados_cv_guardados",
            "Lista as recolhas de CV já guardadas no vault (curriculo_iefp, formacoes_pq, "
            "perfil_europass) com a data. Sem browser."),
    {"type": "function", "function": {
        "name": "ler_dados_cv",
        "description": "Devolve (desencriptado, do vault) o que foi recolhido para o CV: percurso, "
                       "formações, perfil Europass. Sem browser. Fonte única para o CV do utilizador.",
        "parameters": {"type": "object", "properties": {
            "fonte": {"type": "string", "description": "nome da fonte ou 'todas'"},
            "formato": {"type": "string", "enum": ["texto", "json"]}}, "required": []}}},
]

# IEFP e PQ correm na thread do IEFP (decorados em server.py); o Europass e a
# listagem tratam da sua própria thread / não precisam de browser.
_NA_THREAD_IEFP = {"recolher_curriculo_iefp": recolher_curriculo_iefp,
                   "recolher_formacoes_passaporte": recolher_formacoes_passaporte}
_PROPRIAS = {"recolher_perfil_europass": recolher_perfil_europass,
             "ver_dados_cv_guardados": ver_dados_cv_guardados,
             "ler_dados_cv": ler_dados_cv,
             "guardar_dados_cv": guardar_dados_cv}


def _embrulhar_iefp(fn):
    def _w(*a, **kw):
        return executar_no_browser_thread(fn, *a, **kw)
    _w.__name__ = fn.__name__
    return _w


CV_DADOS_REGISTRY: dict[str, object] = {
    **{n: _embrulhar_iefp(f) for n, f in _NA_THREAD_IEFP.items()},
    **_PROPRIAS,
}
