# diane/tools/browser_tools.py
"""
Família 3 — Browser & Portais
Sessão persistente com cookies guardados em disco.
Login uma vez → cookies reutilizados automaticamente nas sessões seguintes.
"""
from __future__ import annotations
import os
import time

from diane.tools import login_espera as _le
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Optional

# Local (máquina local): browser visível, para poder autenticar manualmente.
# Servidor remoto (ex: Render): TRATAKI_HEADLESS=true — não há ecrã disponível.
_HEADLESS = os.getenv("TRATAKI_HEADLESS", "false").lower() == "true"

# Janela mais alta do que o padrão do Playwright (1280x720) — dá a
# navegar_e_ler mais conteúdo por screenshot sem depender do modelo
# decidir corretamente "scroll" antes de desistir. Princípio: quanto
# menor o modelo (gpt-4o-mini em vez de gpt-4o, decisão de 06/08/2026 por
# custo), melhor tem de ser o código à volta dele — menos decisões
# difíceis para o modelo tomar, não mais capacidade exigida dele.
_VIEWPORT = {"width": 1280, "height": 2000}

_SESSIONS: dict[str, dict] = {}


def _session(user_id: str) -> dict:
    """Devolve (criando se necessário) o estado de sessão isolado deste utilizador."""
    return _SESSIONS.setdefault(
        user_id, {"browser": None, "page": None, "_pw": None, "context": None}
    )


# O Playwright (API síncrona) usa greenlets presos à thread onde a sessão foi
# criada — não pode ser chamado de threads diferentes. O FastAPI corre cada
# pedido sync numa thread do threadpool (pode variar entre pedidos), o que
# causava "Cannot switch to a different thread". Todas as tools de browser
# devem correr sempre nesta única thread dedicada.
_BROWSER_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ss-browser")


def executar_no_browser_thread(fn, *args, **kwargs):
    """Executa fn sempre na mesma thread dedicada ao browser da SS."""
    _pendente = _le.recusar_se_pendente(MODULO_ID)
    if _pendente is not None:
        return _pendente
    return _BROWSER_EXECUTOR.submit(fn, *args, **kwargs).result()

def _data_dir() -> Path:
    root = Path(__file__).resolve().parent.parent.parent
    d = root / "data"; d.mkdir(exist_ok=True); return d

def _screenshots_dir() -> Path:
    d = _data_dir() / "screenshots"; d.mkdir(exist_ok=True); return d

def _cookies_path(user_id: str) -> Path:
    d = _data_dir() / user_id
    d.mkdir(exist_ok=True)
    return d / "ss_cookies.json"

_BASE_URL = "https://www.seg-social.pt"
_LOGIN_URL = f"{_BASE_URL}/seguranca-social-direta"
_HOME_URL  = f"{_BASE_URL}/ptss/pssd/home"

_DESTINOS_URL: dict[str, list[str]] = {
    # HOME
    "home":                         ["/ptss/pssd/home"],
    # PERFIL
    "perfil":                       ["/ptss/pssd/menu/perfil"],
    "dados_pessoais":               ["/ptss/id/contactos-base/dados-identificacao"],
    "atividade":                    ["/ptss/fraw/acessos"],
    "mensagens":                    ["/ptss/fraw/mensagens"],
    # Área de mensagens/notificações mais recente (descoberta 03/08/2026) — diferente da
    # "mensagens" antiga acima. É aqui que aparecem notificações de fecho de pedidos e-Clic
    # (ex: "Pedido Nº X fechado"). Tem abas Caixa de entrada / Notificações Eletrónicas /
    # Não lidas / Arquivadas, e botões "Marcar como não lida" / "Arquivar" por mensagem.
    "area_mensagens_notificacoes":  ["/ptss/sgm/mensagens"],
    # e-Clic — canal de pedidos/esclarecimentos por escrito à Segurança Social.
    "eclic_consultar_pedidos":      ["/ptss/gac/consultar-pedido"],
    "eclic_criar_pedido":           ["/ptss/gac/criar-pedido"],
    "conta_bancaria":               ["/ptss/ci/gestao-bancaria"],
        "representacao":                ["/ptss/gus/representacao/pesquisa/novo"],
    # PAGAMENTOS E DÍVIDAS
    "pagamentos":                   ["/ptss/ci/canais-pagamento/seleciona-pacote"],
    "dividas":                      ["/ptss/sef/pagamentos/pagamentos-realizados"],
    "conta_corrente":               ["/ptss/ci/canais-pagamento/seleciona-pacote"],
    "valores_pagar":                ["/ptss/pssd/menu/pagamentos-dividas/valores-a-pagar"],
    "situacao_contributiva":        ["/ptss/ascd/pesquisa-entidade"],
    "dividas_execucao":             ["/ptss/sef/pagamentos/pagamentos-realizados"],
    "valores_receber":              ["/ptss/sicc/recebimentos"],
    "retencoes":                    ["/ptss/ascd/obterDeclaracoesPensoes"],
    "planos_prestacoes":            ["/ptss/sef/planos/consulta-planos-prestacionais"],
    "debito_direto":                ["/ptss/micap/cidadao/gestao_ssd"],
    "referencias_pagamento":        ["/ptss/ci/canais-pagamento/seleciona-pacote"],
    # verificado 2026-07-23: a pagina antiga (/ptss/ci/pesquisar-comprovativo) e uma
    # pesquisa de comprovativos, nao mostra valores em aberto. A pagina real de
    # "notificacoes de contribuicoes em atraso" (o que realmente responde "tenho
    # algo a pagar?") e um passo mais fundo, capturada aqui:
    "pagamentos_concretos":          ["/ptss/pssd/menu/pagamentos-dividas/valores-a-pagar"],
    "notificacoes_atraso":           ["/ptss/gc/gpc/gestaoNotificacao/listarCidadao"],
    "pagamentos_indevidos":          ["/ptss/pssd/menu/pagamentos-dividas/valores-a-pagar/pagamentos-indevidos"],
    "notificacoes_entidade":         ["/ptss/gds/v2/notificacao"],
    "simulador_desemprego":          ["/ptss/sps/simulador/inicio/8"],
    "simulador_parentalidade":       ["/ptss/sps/simulador/inicio/4"],
    "simulador_certificados_reforma":["/ptss/rpc/simuladorregimepublicocapitalizacao"],
    "simulador_pensoes":             ["/ptss/sip/simulador/paginaPrincipal"],
    "guias_praticos":                ["/ptss/pssd/menu/ajuda/guias-praticos"],
    "contactos":                     ["/ptss/pssd/menu/ajuda/contactos-canais-atendimento"],
    # ACÇÕES REAIS — nível 3 com dados do utilizador
    "comprovativos_pagamento":        ["/ptss/ci/pesquisar-comprovativo"],
    "plano_prestacional":             ["/ptss/ci/canais-pagamento/seleciona-pacote"],
    "debitos_diretos_gestao":         ["/ptss/micap/cidadao/gestao_ssd"],
    "coimas_processos":               ["/ptss/co/processo/consultaremitirsancao"],
    # TRABALHO
    "menu_trabalho":                ["/ptss/pssd/menu/trabalho"],
    "remuneracoes":                 ["/ptss/cci/carreiraContributiva/consultar"],
    "carreira_contributiva":        ["/ptss/cci/carreiraContributiva/consultar"],
    "consultar_carreira":           ["/ptss/cci/carreiraContributiva/consultar"],
    "declaracoes_trimestrais":      ["/ptss/qlf/trabalhadores-independentes/consultar-declaracao"],
    "desemprego":                   ["/ptss/pssd/menu/trabalho/desemprego"],
    "subsidio_desemprego":          ["/ptss/des/consultar/pedido/pesquisar"],
    "declaracao_desemprego":        ["/ptss/pssd/menu/trabalho/desemprego/declaracao-desemprego"],
    "trabalhadores_ind":            ["/ptss/pssd/menu/trabalho/trabalhadores-independentes"],
    "trabalhadores_ind_atividade":  ["/ptss/gc/extratoContaCorrente/consulta"],
    "trabalhadores_ind_regime":     ["/ptss/pssd/menu/trabalho/trabalhadores-independentes/regime"],
    # REFORMA E INVALIDEZ
    "reforma":                      ["/ptss/sip/externo/consulta/pensao/invalidez"],
    "pensoes":                      ["/ptss/sip/externo/consulta/pensao/velhice"],
    "pedido_reforma":               ["/ptss/pssd/menu/trabalho/reforma-invalidez/pensao-invalidez"],
    "certificado_reforma":          ["/ptss/pssd/menu/trabalho/reforma-invalidez/certificado"],
    "declaracao_irs_reforma":       ["/ptss/ascd/obterDeclaracoesPensoes"],
            "simulador_pensao":             ["/ptss/sip/simulador/paginaPrincipal"],
    # DOENÇA
    "doenca":                       ["/ptss/pssd/menu/doenca"],
    "subsidio_doenca":              ["/ptss/pssd/menu/doenca/subsidio-doenca"],
    "declaracao_doenca":            ["/ptss/pssd/menu/doenca/declaracao-impedimento"],
    "cartao_europeu_seguro_doenca": ["/ptss/pssd/menu/doenca/cartao-europeu-seguro-doenca"],
    "parentalidade":                ["/ptss/pssd/menu/doenca/parentalidade"],
    # FAMÍLIA
    "familia":                      ["/ptss/pssd/menu/familia"],
    "abono_familia":                ["/ptss/pssd/home", "/ptss/pf/pesquisar-prestacao-beneficiario"],
    # Descoberto 01/09/2026, navegando manualmente: mostra o VALOR REAL pago
    # (não a "Situação atual" da prestação, que só dá uma componente do
    # cálculo). Tem Data, Tipo de recebimento, Valor €, Estado.
    "historico_recebimentos":       ["/ptss/sicc/recebimentos"],
    # Calendário NACIONAL genérico por categoria (não personalizado) — dá o
    # dia do mês em que cada prestação costuma ser paga.
    "calendario_pagamentos":        ["/ptss/pssd/pagamentos"],
    # Mapa completo de ações da SS Direta (snapshot 01/09/2026, pós-redesign):
    # data/ss_acoes_online.json (35 ações) + data/ss_mapa_site_completo.json (70 páginas).
    "provas_escolares":             ["/ptss/pf/provas-escolares"],
    "declaracao_prestacoes_familiares": ["/ptss/pf/declaracao-situacao"],
    "declaracao_prestacoes_apoios": ["/ptss/sicc/declaracao-prestacoes-apoios"],
    "recibos_pensao":               ["/ptss/hsip/consulta/recibo"],
    "maternidade_paternidade":      ["/ptss/pssd/menu/familia/maternidade-paternidade"],
    "gravidez":                     ["/ptss/pssd/menu/familia/gravidez"],
    "nascimento_adopcao":           ["/ptss/pssd/menu/familia/nascimento-adopcao"],
    "cuidador_informal":            ["/ptss/pssd/menu/familia/cuidador-informal"],
    "funeral":                      ["/ptss/pssd/menu/familia/funeral"],
    "prestacoes_inclusao":          ["/ptss/pssd/menu/familia/prestacoes-inclusao"],
    # REFORMA — apps JSF reais
    "recibos_pensao":               ["/ptss/hsip/consulta/recibo"],
    "situacao_familiar_pensionista": ["/ptss/sip/externo/situacaofamiliar"],
    "pensao_invalidez":             ["/ptss/sip/externo/consulta/pensao/invalidez"],
    "pensao_velhice":               ["/ptss/sip/externo/consulta/pensao/velhice"],
    # SITUAÇÃO CONTRIBUTIVA
    "declaracao_contributiva":      ["/ptss/ascd/pesquisa-entidade"],
    "consentimentos_entidades":     ["/ptss/ascd/consentimentos"],
    # TRABALHADORES INDEPENDENTES
    "extrato_contribuicoes_ti":     ["/ptss/gc/extratoContaCorrente/consulta"],
    "declaracao_trimestral":        ["/ptss/qlf/trabalhadores-independentes/registar-declaracao"],
    # VALORES A RECEBER
    "declaracao_prestacoes":        ["/ptss/sicc/declaracao-prestacoes-apoios"],
    "recebimentos_ss":              ["/ptss/sicc/recebimentos"],
    # PERFIL — apps reais
    "historico_conta":              ["/ptss/gus/historico-conta"],
    # FAMÍLIA — submenus
    "subsidio_parental":            ["/ptss/pssd/menu/familia/maternidade-paternidade/subsidio-parental-inicial"],
    "abono_pre_natal":              ["/ptss/pssd/menu/familia/gravidez/abono-pre-natal"],
    # EXECUÇÃO FISCAL — apps reais
    "notificacoes_execucao":        ["/ptss/sef/notificacoes/consulta-notificacoes"],
    "pagamentos_dividas_execucao":  ["/ptss/sef/pagamentos/pagamentos-realizados"],
    # DESEMPREGO — apps reais
    "declaracao_desemprego_app":    ["/ptss/des/consultar/dsd"],
    "majoracao_desemprego":         ["/ptss/des/consultar/majoracao/pesquisar"],
    # HEADER — apps directas
    "agenda":                       ["/ptss/fraw/agenda"],
    # REFORMA — submenus com apps JSF
    "pensao_social_velhice":        ["/ptss/sip/externo/consulta/pensao/velhice"],
    "prova_vida":                   ["/ptss/sip/provadevida"],
    "prova_escolar":                ["/ptss/pssd/menu/familia/desenvolvimento-criancas-jovens/prova-escolar"],
    # DESEMPREGO — submenus adicionais
    "subsidio_social_desemprego":   ["/ptss/des/consultar/pedido/pesquisar"],
    "cessacao_atividade":           ["/ptss/des/consultar/pedido/pesquisar"],
    "declaracao_situacao_desemprego": ["/ptss/des/consultar/dsd"],
    # SIMULADORES — apps JSF reais
    "simular_pensao_invalidez":     ["/ptss/sip/simulador/manual/invalidez"],
    "simular_pensao_velhice":       ["/ptss/sip/simulador/manual/velhice"],
    # SIMULADORES — URLs JSF reais descobertos
    "simular_prestacoes_sociais":   ["/ptss/sps/simulador/inicio"],
    "simular_parentalidade":        ["/ptss/sps/simulador/inicio/4"],
    "simular_desemprego":           ["/ptss/sps/simulador/inicio/8"],
    "simular_doenca":               ["/ptss/sps/simulador/inicio/7"],
    "simular_abono_familia":        ["/ptss/sps/simulador/inicio/6"],
    "simular_certificados_reforma": ["/ptss/rpc/simuladorregimepublicocapitalizacao"],
    "simular_protecao_juridica":    ["/ptss/apj/simulador"],
    # AÇÃO SOCIAL
    "acao_social":                  ["/ptss/pssd/menu/acao-social"],
    # SIMULADORES
    "simuladores":                  ["/ptss/pssd/menu/simuladores"],
    "simulador_prestacoes":         ["/ptss/sps/simulador/inicio"],
    # AJUDA
    "ajuda":                        ["/ptss/pssd/menu/ajuda"],
    # MOMENTOS DE VIDA
    "momento_filhos":               ["/ptss/pssd/vida/momento-filhos"],
    "momento_reforma":              ["/ptss/pssd/vida/momento-reforma"],
    "momento_empregador":           ["/ptss/pssd/vida/momento-empregador"],
}


def _sessao_autenticada(page) -> bool:
    """Verifica autenticacao real — procura Iniciar sessao vs avatar autenticado."""
    try:
        texto = page.inner_text('body', timeout=5000)
        if 'Iniciar sessão' in texto or 'Iniciar sessao' in texto:
            return False
        if 'Terminar sessão' in texto or 'Terminar sessao' in texto:
            return True
        # Avatar com iniciais NJ indica sessao activa
        avatar = page.locator('text=NJ').first
        if avatar.is_visible(timeout=2000):
            return True
    except Exception:
        pass
    return False
    try:
        texto = page.inner_text("body", timeout=5000).lower()
        # Indicadores de NÃO autenticado
        if any(x in texto for x in ["autenticar", "autenticação com o cartão", "chave móvel digital", "palavra-passe"]):
            return False
        # Indicadores de autenticado
        if any(x in texto for x in ["terminar sessão", "mensagens", "família", "trabalho", "doença"]):
            return True
    except Exception:
        pass
    return False


def _guardar_cookies(user_id: str, context) -> None:
    cookies = context.cookies()
    from .vault import guardar_cookies_utilizador
    guardar_cookies_utilizador(user_id, _cookies_path(user_id), cookies)
    print(f"[TRATAKI] 🍪 Cookies guardados ({len(cookies)} cookies)")


def _carregar_cookies(user_id: str, context) -> bool:
    p = _cookies_path(user_id)
    from .vault import carregar_cookies_utilizador
    cookies = carregar_cookies_utilizador(user_id, p)
    if cookies is None:
        return False
    try:
        context.add_cookies(cookies)
        print(f"[TRATAKI] 🍪 Cookies carregados ({len(cookies)} cookies)")
        return True
    except Exception:
        return False


def _reinstalar_chromium(motivo: str = "") -> bool:
    """Rede de segurança: reinstala o browser do Playwright quando o executável
    desapareceu (a limpeza diária de cache do utilizador já apagou o ms-playwright
    mais do que uma vez — ver ~/.bashrc PLAYWRIGHT_BROWSERS_PATH). Devolve True
    se o 'playwright install chromium' correu sem erro."""
    import subprocess
    import sys

    print(
        f"[TRATAKI] 🔧 Chromium do Playwright em falta"
        f"{(' — ' + motivo) if motivo else ''}. A reinstalar automaticamente..."
    )
    try:
        subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            check=True, capture_output=True, text=True, timeout=600,
        )
        print("[TRATAKI] ✅ Chromium reinstalado.")
        return True
    except Exception as exc:  # noqa: BLE001 — degradar com log, não rebentar
        print(f"[TRATAKI] ❌ Falha a reinstalar o Chromium automaticamente: {exc}")
        return False


def _parece_chromium_em_falta(exc: Exception) -> bool:
    msg = str(exc).lower()
    return (
        "executable doesn't exist" in msg
        or "playwright install" in msg
        or "looks like playwright was just installed" in msg
    )


_SSO_URL = f"{_BASE_URL}/sso/login?service=https%3A%2F%2Fwww.seg-social.pt%2Fptss%2Fcaslogin"


def _ativar_sessao_sso(page) -> bool:
    """Reativa a sessão com os cookies do SSO, sem pedir credenciais.

    13/11/2026, dica do utilizador: com os cookies guardados basta carregar no botão de
    sessão do cabeçalho ("Iniciar sessão" — a bola que depois mostra as iniciais).
    Conforme a largura da janela é um <button> ou um <a>; antes só se procurava
    o <a> e, estando escondido, desistia-se e pedia-se login à mão. Sem nenhum
    visível, vai-se direto ao endereço de entrada (SSO), que faz o mesmo.
    """
    alvo = None
    for loc in (page.get_by_role("button", name="Iniciar sessão"),
                page.get_by_role("link", name="Iniciar sessão")):
        for i in range(loc.count()):
            if loc.nth(i).is_visible():
                alvo = loc.nth(i)
                break
        if alvo is not None:
            break
    if alvo is not None:
        alvo.click(timeout=5000)
    else:
        page.goto(_SSO_URL, timeout=20000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    time.sleep(2)
    if _sessao_autenticada(page):
        return True
    if "/sso/login" in (page.url or ""):
        return False   # o SSO também expirou: é preciso login à mão (ficamos nesta página)
    page.goto(_HOME_URL, timeout=15000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    time.sleep(2)
    return _sessao_autenticada(page)


def _garantir_sessao(user_id: str = "default"):
    from playwright.sync_api import sync_playwright

    # Reutilizar sessão existente se browser ainda estiver aberto
    if _session(user_id)["page"] is not None and _session(user_id)["browser"] is not None:
        try:
            # Verificar se o browser ainda está vivo
            _le.verificar_viva(_session(user_id)["page"])
            return _session(user_id)["page"]
        except Exception:
            _le.fechar_sessao(_session(user_id))
            _le.repropagar_se_fechada()
            # Browser fechou entretanto — limpar
            _session(user_id)["browser"] = None
            _session(user_id)["page"] = None
            _session(user_id)["context"] = None
            _session(user_id)["_pw"] = None

    # Criar nova sessão. Se o Chromium arrancar mas fechar/crashar logo a
    # seguir (ex: máquina bloqueada ou sem sessão gráfica ativa no momento
    # de uma verificação automática), tenta relançar uma segunda vez antes
    # de desistir — evita reportar erro por uma falha transitória.
    cookies_carregados = False
    ultima_excecao = None
    ja_reinstalou = False
    for tentativa in range(3):
        try:
            pw_ctx = sync_playwright().start()
            _session(user_id)["_pw"] = pw_ctx
            _session(user_id)["browser"] = pw_ctx.chromium.launch(headless=_HEADLESS, args=["--no-sandbox"] if _HEADLESS else [])
            # headed (local, o utilizador autentica à mão): sem viewport fixo → a
            # página segue o tamanho real da janela e faz scroll normal. Com o
            # viewport virtual de 2000px o utilizador ficava sem scroll e tinha de
            # diminuir o zoom para chegar ao botão de autenticar.
            # headless (servidor): mantém o viewport alto para os screenshots
            # do navegar_e_ler apanharem mais conteúdo.
            if _HEADLESS:
                context = _session(user_id)["browser"].new_context(viewport=_VIEWPORT)
            else:
                context = _session(user_id)["browser"].new_context(no_viewport=True)
            _session(user_id)["context"] = context
            page = context.new_page()
            _session(user_id)["page"] = page

            # Tentar carregar cookies guardados
            cookies_carregados = _carregar_cookies(user_id, context)
            break
        except Exception as exc:
            ultima_excecao = exc
            print(f"[TRATAKI] ⚠️  Falha ao iniciar o browser (tentativa {tentativa + 1}/3): {exc}")
            for chave, valor in list(_session(user_id).items()):
                try:
                    if chave == "browser" and valor:
                        valor.close()
                    elif chave == "_pw" and valor:
                        valor.stop()
                except Exception:
                    pass
                _session(user_id)[chave] = None

            if not ja_reinstalou and _parece_chromium_em_falta(exc):
                ja_reinstalou = True
                _reinstalar_chromium(motivo="detetado em _garantir_sessao")
    else:
        raise ultima_excecao

    if cookies_carregados:
        # Testar se os cookies ainda são válidos
        print("[TRATAKI] 🔄 A verificar sessão guardada...")
        page.goto(_HOME_URL, timeout=15000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            # O site tem actividade de rede contínua (analytics/polling) que nunca
            # fica "idle" — a página já carregou o essencial, seguir em frente.
            print("[TRATAKI] ⚠️  networkidle não atingido (normal neste site) — a continuar")
        time.sleep(2)

        if _sessao_autenticada(page):
            print("[TRATAKI] ✅ Sessão restaurada automaticamente — não precisas fazer login")
            return page
        else:
            print("[TRATAKI] 🔄 A tentar activar sessão com SSO...")
            try:
                if _ativar_sessao_sso(page):
                    print("[TRATAKI] ✅ Sessão activada via SSO — sem necessidade de login")
                    return page
            except Exception:
                pass
            print("[TRATAKI] ⚠️  Sessão expirada — é necessário fazer login")

    # Sem cookies válidos — pedir login. Se a tentativa de SSO já nos deixou na
    # página de entrada da SS (/sso/login), ficamos lá: é onde o utilizador autentica.
    if "/sso/login" not in (page.url or ""):
        _le.ir_para_login(page, _LOGIN_URL)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    print("\n[TRATAKI] 🌐 Browser aberto — portal SS")
    print("[TRATAKI] 📝 FAZ O LOGIN (NISS + Senha + verificação SMS/Email/Chave Móvel Digital)")
    print("[TRATAKI] ⏳ A aguardar autenticação (sem precisar de ENTER)...")

    # Não bloqueamos à espera de ENTER (não há terminal interativo quando
    # corremos em segundo plano) — em vez disso, detetamos sozinhos quando a
    # autenticação ficou concluída, verificando a página periodicamente.
    # 10 min para o utilizador autenticar com calma. Jobs headless não-interativos
    # (ex.: vigia_seguranca_social) põem TRATAKI_LOGIN_TIMEOUT_S=5 para
    # falharem depressa em vez de bloquearem 10 min quando os cookies morrem.
    timeout_login_s = int(os.getenv("TRATAKI_LOGIN_TIMEOUT_S", "600"))
    # 02/12/2026: o utilizador fez o login completo (SMS + CMD) e os cookies não ficaram
    # guardados, porque só se gravavam quando a página inicial mostrava "Terminar
    # sessão"/"NJ". Agora, assim que a página sai do formulário de login (volta a
    # seg-social.pt, fora de /sso/login e de autenticacao.gov) gravam-se logo os cookies.
    _estado_ck = {"vistos_login": False, "guardados": False}

    def _verificar_login_ss(pg) -> bool:
        if _sessao_autenticada(pg):
            return True
        try:
            url = pg.url or ""
            if "/sso/login" in url or "autenticacao.gov" in url:
                _estado_ck["vistos_login"] = True
            elif _estado_ck["vistos_login"] and "seg-social.pt" in url and not _estado_ck["guardados"]:
                time.sleep(2)
                _guardar_cookies(user_id, context)
                _estado_ck["guardados"] = True
        except Exception:
            pass
        return False

    autenticado = _le.esperar_login(page, modulo=MODULO_ID, portal="Segurança Social",
                                    verificar=_verificar_login_ss, timeout_s=timeout_login_s, log=print)

    if not autenticado:
        try:
            if _estado_ck["vistos_login"] and "/sso/login" not in (page.url or ""):
                _guardar_cookies(user_id, context)
        except Exception:
            pass
        raise RuntimeError(
            f"Passaram {timeout_login_s}s e não detetei autenticação concluída no portal SS. "
            "O browser continua aberto — tenta autenticar e pede-me para verificar de novo."
        )
    print("[TRATAKI] ✅ Autenticação detetada!")

    # Navegar para home para confirmar sessão e guardar cookies
    page.goto(_HOME_URL, timeout=15000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    import time as _t; _t.sleep(2)
    _guardar_cookies(user_id, context)
    return page


def _fechar_cookies_banner(page) -> None:
    try:
        page.get_by_role("button", name="Compreendi").click(timeout=2000)
        time.sleep(0.5)
    except Exception:
        pass


def _navegar_passos(page, passos: list[str]) -> str:
    for passo in passos:
        if passo.startswith("__click__:"):
            texto = passo.replace("__click__:", "")
            try:
                page.get_by_text(texto, exact=False).first.click(timeout=8000)
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except Exception:
                    pass
                time.sleep(2)
                print(f"[TRATAKI] ✅ Clicou '{texto}': {page.url}")
            except Exception as e:
                print(f"[TRATAKI] ⚠️  Não encontrou '{texto}': {e}")
        elif passo.startswith("__click_any__:"):
            opcoes = passo.replace("__click_any__:", "").split("|")
            clicou = False
            for texto in opcoes:
                try:
                    elem = page.get_by_text(texto.strip(), exact=False).first
                    elem.wait_for(timeout=5000)
                    elem.click(timeout=6000)
                    try:
                        page.wait_for_load_state("networkidle", timeout=15000)
                    except Exception:
                        pass
                    time.sleep(2)
                    print(f"[TRATAKI] ✅ Clicou '{texto}': {page.url}")
                    clicou = True
                    break
                except Exception:
                    continue
            if not clicou:
                # Fallback — clicar o primeiro link <a> que não seja menu
                try:
                    links = page.locator("main a, article a, [class*='card'] a").first
                    links.click(timeout=6000)
                    try:
                        page.wait_for_load_state("networkidle", timeout=15000)
                    except Exception:
                        pass
                    time.sleep(2)
                    print(f"[TRATAKI] ✅ Clicou primeiro link disponível: {page.url}")
                except Exception as e:
                    print(f"[TRATAKI] ⚠️  Nenhuma opção encontrada: {e}")
        else:
            page.goto(f"{_BASE_URL}{passo}", timeout=20000)
            try:
                page.wait_for_load_state("networkidle", timeout=20000)
            except Exception:
                pass
            # Páginas pssd são React — aguardar renderização dos componentes
            if "/pssd/" in passo:
                try:
                    page.wait_for_selector("main, article, .card, [class*='card'], h1, h2", timeout=8000)
                except Exception:
                    pass
                time.sleep(3)
            else:
                time.sleep(1.5)
            print(f"[TRATAKI] ✅ {page.url}")
    return page.url


# ---------------------------------------------------------------------------
# Tool 1 — abrir_portal_seguranca_social
# ---------------------------------------------------------------------------
def abrir_portal_seguranca_social(
    destino: str = "home",
    screenshot_path: Optional[str] = None,
 user_id: str = "default") -> dict:
    """Abre o portal SS e navega para o destino pedido. Sessão persistente com cookies."""
    try:
        page = _garantir_sessao(user_id)
    except ImportError:
        return {"status": "erro", "resumo": "Playwright não instalado."}
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    if screenshot_path is None:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        screenshot_path = str(_screenshots_dir() / f"ss_{destino}_{ts}.png")

    passos = _DESTINOS_URL.get(destino)
    if not passos:
        return {"status": "erro", "resumo": f"Destino desconhecido: '{destino}'. Disponíveis: {list(_DESTINOS_URL.keys())}"}

    try:
        _fechar_cookies_banner(page)
        print(f"\n[TRATAKI] 🧭 A navegar para: {destino}")
        url_final = _navegar_passos(page, passos)
        time.sleep(2)
        page.screenshot(path=screenshot_path, full_page=True)
        print(f"[TRATAKI] 📸 Screenshot: {screenshot_path}")
        # Actualizar cookies após navegação
        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])
        return {
            "status": "ok",
            "resumo": f"Portal SS aberto em '{destino}'.",
            "destino": destino,
            "url_final": url_final,
            "screenshot": screenshot_path,
        }
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro na navegação: {e}"}


# ---------------------------------------------------------------------------
# Tool 2 — mapear_portal_seguranca_social
# ---------------------------------------------------------------------------
def mapear_portal_seguranca_social(user_id: str = "default") -> dict:
    """Explora todas as secções do portal SS e regista URLs reais + screenshots."""
    try:
        page = _garantir_sessao(user_id)
    except ImportError:
        return {"status": "erro", "resumo": "Playwright não instalado."}
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    _fechar_cookies_banner(page)

    seccoes = [
        ("home",                    "/ptss/pssd/home"),
        ("pagamentos_dividas",      "/ptss/pssd/menu/pagamentos-dividas"),
        ("menu_trabalho",           "/ptss/pssd/menu/trabalho"),
        ("remuneracoes",            "/ptss/pssd/menu/trabalho/remuneracoes-contribuicoes"),
        ("carreira_contributiva",   "/ptss/pssd/menu/trabalho/remuneracoes-contribuicoes/carreira-contributiva"),
        ("desemprego",              "/ptss/pssd/menu/trabalho/desemprego"),
        ("doenca",                  "/ptss/pssd/menu/doenca"),
        ("reforma_invalidez",       "/ptss/pssd/menu/trabalho/reforma-invalidez"),
        ("trabalhadores_ind",       "/ptss/pssd/menu/trabalho/trabalhadores-independentes"),
        ("simuladores",             "/ptss/pssd/menu/simuladores"),
        ("menu_familia",            "/ptss/pssd/menu/familia"),
        ("maternidade_paternidade", "/ptss/pssd/menu/familia/maternidade-paternidade"),
        ("gravidez",                "/ptss/pssd/menu/familia/gravidez"),
        ("acao_social",             "/ptss/pssd/menu/acao-social"),
        ("perfil",                  "/ptss/pssd/menu/perfil"),
        ("dados_pessoais",          "/ptss/pssd/menu/perfil/dados-pessoais"),
        ("atividade",               "/ptss/pssd/menu/perfil/atividade"),
        ("ajuda",                   "/ptss/pssd/menu/ajuda"),
        ("momento_filhos",          "/ptss/pssd/vida/momento-filhos"),
        ("momento_reforma",         "/ptss/pssd/vida/momento-reforma"),
    ]

    mapa = {}
    erros = []
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    for nome, path in seccoes:
        try:
            print(f"\n[TRATAKI] 🗺️  A explorar: {nome}")
            page.goto(f"{_BASE_URL}{path}", timeout=20000)
            try:
                page.wait_for_load_state("networkidle", timeout=20000)
            except Exception:
                pass
            time.sleep(1.5)

            url_real = page.url
            titulo = page.title()
            ss_path = str(_screenshots_dir() / f"mapa_{nome}_{ts}.png")
            page.screenshot(path=ss_path, full_page=True)

            links = page.eval_on_selector_all(
                "a[href*='/ptss/pssd/']",
                "els => els.map(e => ({text: e.innerText.trim(), href: e.href}))"
            )
            links_filtrados = [
                l for l in links
                if l["text"] and len(l["text"]) > 2 and "javascript" not in l["href"]
            ]

            redirecionado = not url_real.startswith(f"{_BASE_URL}{path}")
            mapa[nome] = {
                "path_tentado": path,
                "url_real": url_real,
                "titulo": titulo,
                "screenshot": ss_path,
                "links_encontrados": links_filtrados[:25],
                "redirecionado": redirecionado,
            }
            status = "✅" if not redirecionado else "↩️  (redireccionado)"
            print(f"[TRATAKI] {status} {url_real} — '{titulo}'")

        except Exception as e:
            erros.append({"nome": nome, "path": path, "erro": str(e)})
            print(f"[TRATAKI] ❌ Erro em {nome}: {e}")

    # Guardar cookies actualizados
    if _session(user_id).get("context"):
        _guardar_cookies(user_id, _session(user_id)["context"])

    mapa_path = str(_data_dir() / "ss_url_map.json")
    with open(mapa_path, "w", encoding="utf-8") as f:
        json.dump({
            "gerado_em": datetime.now().isoformat(),
            "base_url": _BASE_URL,
            "seccoes": mapa,
            "erros": erros,
        }, f, ensure_ascii=False, indent=2)

    print(f"\n[TRATAKI] 💾 Mapa guardado: {mapa_path}")
    return {
        "status": "ok",
        "resumo": f"Mapeamento concluído. {len(mapa)} secções exploradas, {len(erros)} erros.",
        "mapa_path": mapa_path,
        "seccoes_ok": [k for k, v in mapa.items() if not v["redirecionado"]],
        "seccoes_redirecionadas": [k for k, v in mapa.items() if v["redirecionado"]],
        "erros": erros,
    }


# ---------------------------------------------------------------------------
# Tool 2b — mapear_jsf_em_menu (descobre URLs JSF dentro de menus pssd)
# ---------------------------------------------------------------------------
def mapear_jsf_em_menu(urls_menu: list = None, user_id: str = "default") -> dict:
    """
    Para cada URL de menu pssd fornecido, clica em cada card/link e regista
    o URL JSF real de destino. Resolve o problema de menus React sem <a href>.
    Retorna um dicionário {nome_card: url_jsf_real}.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    if not urls_menu:
        urls_menu = [
            "/ptss/pssd/menu/familia/abono-familia",
            "/ptss/pssd/menu/trabalho/remuneracoes-contribuicoes",
            "/ptss/pssd/menu/trabalho/desemprego",
            "/ptss/pssd/menu/trabalho/reforma-invalidez",
            "/ptss/pssd/menu/doenca",
            "/ptss/pssd/menu/acao-social",
        ]

    _fechar_cookies_banner(page)
    descobertos = {}
    import json as _json

    for menu_path in urls_menu:
        url_menu = f"{_BASE_URL}{menu_path}" if not menu_path.startswith("http") else menu_path
        print(f"\n[TRATAKI] 🗺️  A mapear menu: {menu_path}")
        try:
            page.goto(url_menu, timeout=20000)
            try:
                page.wait_for_load_state("networkidle", timeout=20000)
            except Exception:
                pass
            time.sleep(2)

            # Extrair todos os hrefs dos cards — incluindo data-href e onclick
            todos_links = page.eval_on_selector_all(
                "a, [data-href], [onclick]",
                """els => els.map(e => ({
                    text: e.innerText.trim().replace(/\\n/g,' ').substring(0,80),
                    href: e.href || e.getAttribute('data-href') || '',
                    onclick: e.getAttribute('onclick') || ''
                }))"""
            )
            # Filtrar só links para ptss não-pssd (são os JSF reais)
            jsf_links = [
                l for l in todos_links
                if "/ptss/" in l["href"]
                and "/pssd/" not in l["href"]
                and l["text"]
                and len(l["text"]) > 3
            ]

            if jsf_links:
                for l in jsf_links:
                    import re as _re
                    path_base = _re.sub(r'\?.*', '', l["href"].replace(_BASE_URL, ""))
                    descobertos[l["text"][:50]] = path_base
                    print(f"[TRATAKI] ✅ JSF directo: {l['text'][:40]} → {path_base}")
            else:
                # Sem links directos — tentar clicar cada card e registar URL
                cards = page.locator("article, .card, [class*='card'], [class*='item']").all()
                print(f"[TRATAKI] 🔍 {len(cards)} cards encontrados — a clicar um a um")
                for i, card in enumerate(cards[:8]):
                    try:
                        texto_card = card.inner_text().strip().split("\n")[0][:50]
                        card.click(timeout=5000)
                        try:
                            page.wait_for_load_state("networkidle", timeout=10000)
                        except Exception:
                            pass
                        time.sleep(1.5)
                        url_dest = page.url
                        import re as _re
                        path_dest = _re.sub(r'\?.*', '', url_dest.replace(_BASE_URL, ""))
                        if "/pssd/" not in path_dest and "/ptss/" in path_dest:
                            descobertos[texto_card] = path_dest
                            print(f"[TRATAKI] ✅ JSF via clique: {texto_card} → {path_dest}")
                        else:
                            print(f"[TRATAKI] ↩️  Ainda pssd: {path_dest}")
                        # Voltar ao menu
                        page.goto(url_menu, timeout=15000)
                        try:
                            page.wait_for_load_state("networkidle", timeout=15000)
                        except Exception:
                            pass
                        time.sleep(1.5)
                    except Exception as e:
                        print(f"[TRATAKI] ⚠️  Card {i+1}: {e}")
                        continue

        except Exception as e:
            print(f"[TRATAKI] ❌ Erro em {menu_path}: {e}")
            continue

    # Guardar resultado
    resultado_path = str(_data_dir() / "ss_jsf_descobertos.json")
    with open(resultado_path, "w", encoding="utf-8") as f:
        _json.dump(descobertos, f, ensure_ascii=False, indent=2)
    print(f"\n[TRATAKI] 💾 {len(descobertos)} URLs JSF guardados em {resultado_path}")

    if _session(user_id).get("context"):
        _guardar_cookies(user_id, _session(user_id)["context"])

    return {
        "status": "ok",
        "resumo": f"Descobertos {len(descobertos)} URLs JSF reais.",
        "descobertos": descobertos,
        "ficheiro": resultado_path,
    }


# ---------------------------------------------------------------------------
# Tool 3 — fechar_portal_seguranca_social
# ---------------------------------------------------------------------------
def fechar_portal_seguranca_social(user_id: str = "default") -> dict:
    """Fecha o browser do portal SS e limpa a sessão."""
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
        return {"status": "ok", "resumo": "Browser fechado e cookies guardados."}
    except Exception as e:
        return {"status": "erro", "resumo": str(e)}


# ---------------------------------------------------------------------------
# Tool 4 — guia_sns24
# ---------------------------------------------------------------------------
def guia_sns24(tipo_episodio: Optional[str] = None) -> dict:
    """Guia passo-a-passo para aceder ao SNS24. Knowledge tool — sem browser."""
    foco = f" (foco: episódios '{tipo_episodio}')" if tipo_episodio else ""
    passos = [
        {"passo": 1, "accao": "Aceder ao portal", "detalhe": "https://servicos.sns24.gov.pt/"},
        {"passo": 2, "accao": "Fazer login", "detalhe": "Cartão de Cidadão ou Chave Móvel Digital."},
        {"passo": 3, "accao": "Jornada do Utente", "detalhe": "Jornada do Utente → Eventos Passados."},
        {"passo": 4, "accao": "Filtrar", "detalhe": f"Tipo '{tipo_episodio}'." if tipo_episodio else "Filtrar por data ou tipo."},
        {"passo": 5, "accao": "Descarregar Notas de Alta", "detalhe": "Ver Detalhes → PDF Nota de Alta."},
        {"passo": 6, "accao": "Guardar", "detalhe": "data/documentos/02_Relatorios_Medicos/"},
    ]
    return {
        "status": "ok",
        "resumo": f"Guia SNS24{foco} — {len(passos)} passos.",
        "url": "https://servicos.sns24.gov.pt/",
        "passos": passos,
        "nota": "Login requer Cartão de Cidadão ou Chave Móvel Digital.",
    }



# ---------------------------------------------------------------------------
# Tool 4b — obter_declaracao_contributiva (fluxo determinístico)
# ---------------------------------------------------------------------------
def obter_declaracao_contributiva(user_id: str = "default") -> dict:
    """
    Fluxo determinístico para obter a declaração de situação contributiva em PDF.
    1. Navega para pesquisa-entidade
    2. Lê o número de declaração existente
    3. Clica 'Ver declaração' com intercepção de download
    4. Guarda em data/documentos/SS/
    Não usa visão para decidir — o fluxo é fixo.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    try:
        _fechar_cookies_banner(page)
        print("\n[TRATAKI] 🧭 A navegar para: situacao_contributiva")
        _navegar_passos(page, _DESTINOS_URL["situacao_contributiva"])
        time.sleep(2)

        # Ler número de declaração existente
        try:
            corpo = page.inner_text("body", timeout=5000)
        except Exception:
            corpo = ""

        num_declaracao = ""
        import re as _re
        match = _re.search(r"N[ºo°]\s*declar[aã]o[o:]?\s*([A-Z0-9]+)", corpo, _re.IGNORECASE)
        if match:
            num_declaracao = match.group(1)
            print(f"[TRATAKI] 📋 Declaração existente: {num_declaracao}")

        # Preparar pasta de destino
        _docs_dir = _data_dir() / "documentos" / "SS"
        _docs_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        sufixo = num_declaracao if num_declaracao else ts
        _dest = str(_docs_dir / f"declaracao_contributiva_{sufixo}.pdf")

        # Tentar download via "Ver declaração"
        try:
            with page.expect_download(timeout=15000) as dl_info:
                btn = page.get_by_text("Ver declaração", exact=False).first
                btn.click(timeout=8000)
            download = dl_info.value
            download.save_as(_dest)
            print(f"[TRATAKI] 💾 PDF guardado: {_dest}")
            if _session(user_id).get("context"):
                _guardar_cookies(user_id, _session(user_id)["context"])
            return {
                "status": "ok",
                "resumo": f"Declaração contributiva guardada em {_dest}. Número: {num_declaracao or 'ver ficheiro'}.",
                "ficheiro": _dest,
                "num_declaracao": num_declaracao,
            }
        except Exception as e:
            # Se não há download, a declaração pode já estar disponível como página
            print(f"[TRATAKI] ⚠️  Download directo falhou: {e}")
            # Tentar 'Obter nova declaração' e depois 'Ver declaração'
            try:
                page.get_by_text("Obter nova declaração", exact=False).first.click(timeout=8000)
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except Exception:
                    pass
                time.sleep(2)
                with page.expect_download(timeout=15000) as dl_info:
                    page.get_by_text("Ver declaração", exact=False).first.click(timeout=8000)
                download = dl_info.value
                download.save_as(_dest)
                print(f"[TRATAKI] 💾 PDF guardado após nova declaração: {_dest}")
                if _session(user_id).get("context"):
                    _guardar_cookies(user_id, _session(user_id)["context"])
                return {
                    "status": "ok",
                    "resumo": f"Nova declaração contributiva pedida e guardada em {_dest}.",
                    "ficheiro": _dest,
                }
            except Exception as e2:
                return {"status": "erro", "resumo": f"Não foi possível obter o PDF: {e2}"}

    except Exception as e:
        return {"status": "erro", "resumo": f"Erro no fluxo da declaração: {e}"}


# ---------------------------------------------------------------------------
# Tool 4c — obter_nota_remuneracoes (fluxo determinístico)
# ---------------------------------------------------------------------------
def obter_nota_remuneracoes(ano: str = None, user_id: str = "default") -> dict:
    """
    Obtém a nota de remunerações (declaração de rendimentos) em PDF e guarda em data/documentos/SS/.
    Usar quando o utilizador pede nota de remunerações, declaração de salários/rendimentos,
    comprovativos de descontos para IRS ou banco.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    try:
        _fechar_cookies_banner(page)
        print("\n[TRATAKI] 🧭 A navegar para: remuneracoes")
        _navegar_passos(page, _DESTINOS_URL["remuneracoes"])
        time.sleep(2)

        _docs_dir = _data_dir() / "documentos" / "SS"
        _docs_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        sufixo = f"_{ano}" if ano else f"_{ts}"
        _dest = str(_docs_dir / f"nota_remuneracoes{sufixo}.pdf")

        # Tentar download directo — botões comuns nesta página
        for texto_btn in ["Exportar PDF", "Imprimir", "Descarregar", "PDF", "Nota de Remunerações"]:
            try:
                with page.expect_download(timeout=10000) as dl_info:
                    page.get_by_text(texto_btn, exact=False).first.click(timeout=6000)
                download = dl_info.value
                download.save_as(_dest)
                print(f"[TRATAKI] 💾 PDF guardado: {_dest}")
                if _session(user_id).get("context"):
                    _guardar_cookies(user_id, _session(user_id)["context"])
                return {
                    "status": "ok",
                    "resumo": f"Nota de remunerações guardada em {_dest}.",
                    "ficheiro": _dest,
                }
            except Exception:
                continue

        # Se não há download directo, tirar screenshot e ler conteúdo
        ts2 = datetime.now().strftime("%Y%m%d_%H%M%S")
        ss_path = str(_screenshots_dir() / f"remuneracoes_{ts2}.png")
        page.screenshot(path=ss_path, full_page=True)
        corpo = page.inner_text("body", timeout=5000)[:4000]
        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])
        return {
            "status": "ok",
            "resumo": f"Página de remunerações aberta. Conteúdo:\n{corpo[:1500]}",
            "screenshot": ss_path,
            "nota": "Não foi possível fazer download automático — a página pode requerer selecção de período.",
        }

    except Exception as e:
        return {"status": "erro", "resumo": f"Erro na nota de remunerações: {e}"}


# ---------------------------------------------------------------------------
# Tool 4d — processar_mensagens_ss (ler + guardar + arquivar)
# ---------------------------------------------------------------------------
def processar_mensagens_ss(max_mensagens: int = 10, user_id: str = "default") -> dict:
    """
    Lê as mensagens da caixa de correspondência da Segurança Social, devolve
    o conteúdo de cada uma e arquiva-as no portal a seguir, para o ícone de
    notificações deixar de mostrar a bolinha vermelha. Quem chamar esta tool
    é responsável por guardar as mensagens onde fizer sentido (memória do
    agente, base de dados, etc.) — esta tool não tem opinião sobre isso.

    Fluxo determinístico (sem visão): navega para a lista, abre cada mensagem
    pelo assunto, extrai o texto entre "Assunto:" e "Lista de mensagens",
    clica em "Arquivar", volta para a lista e passa à seguinte.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    try:
        _fechar_cookies_banner(page)
        print("\n[TRATAKI] 🧭 A navegar para: mensagens")
        _navegar_passos(page, _DESTINOS_URL["mensagens"])
        time.sleep(2)

        processadas = []
        tentativas_sem_assuntos = 0

        while len(processadas) < max_mensagens:
            # Recolher assuntos ainda visíveis na lista (linhas da tabela)
            linhas = page.locator("table tbody tr")
            n_linhas = linhas.count()
            if n_linhas == 0:
                break

            assunto_link = None
            for i in range(n_linhas):
                linha = linhas.nth(i)
                # Coluna 1 = remetente (De), coluna 2 = assunto — queremos o assunto
                links_linha = linha.locator("a")
                try:
                    if links_linha.count() > 1:
                        assunto_link = links_linha.nth(1)
                        break
                except Exception:
                    continue

            if assunto_link is None:
                tentativas_sem_assuntos += 1
                if tentativas_sem_assuntos >= 2:
                    break
                continue

            assunto_texto = assunto_link.inner_text().strip()
            assunto_link.click()
            time.sleep(1.5)

            corpo = page.inner_text("body", timeout=5000)
            # Isolar o conteúdo relevante entre marcadores conhecidos
            inicio = corpo.find("Assunto:")
            fim = corpo.find("Lista de mensagens")
            texto_mensagem = corpo[inicio:fim].strip() if (inicio != -1 and fim != -1) else corpo[:1500]

            # Arquivar esta mensagem
            arquivada = False
            try:
                page.get_by_text("Arquivar", exact=False).first.click(timeout=5000)
                time.sleep(1)
                arquivada = True
            except Exception as e:
                print(f"[TRATAKI] ⚠️  Não consegui arquivar '{assunto_texto}': {e}")

            processadas.append({
                "assunto": assunto_texto,
                "texto": texto_mensagem,
                "arquivada": arquivada,
            })

            # Voltar à lista de mensagens para a próxima iteração
            _navegar_passos(page, _DESTINOS_URL["mensagens"])
            time.sleep(1.5)

        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])

        if not processadas:
            return {"status": "ok", "resumo": "Não encontrei mensagens novas para processar.", "mensagens": []}

        resumo_linhas = [f"📬 {len(processadas)} mensagem(ns) processada(s):"]
        for p in processadas:
            estado = "arquivada" if p["arquivada"] else "NÃO consegui arquivar"
            resumo_linhas.append(f"  • {p['assunto']} ({estado})")

        return {
            "status": "ok",
            "resumo": "\n".join(resumo_linhas),
            "mensagens": processadas,
        }

    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao processar mensagens: {e}"}


# ---------------------------------------------------------------------------
# Tool 4e — consultar_planos_prestacionais (fluxo determinístico)
# ---------------------------------------------------------------------------
def consultar_planos_prestacionais(user_id: str = "default") -> dict:
    """
    Consulta os planos de pagamento em prestações de dívidas em execução
    fiscal (ex.: dívidas ao Fundo de Garantia de Alimentos Devidos a Menores
    pagas em prestações). Abre a lista, entra em cada plano e lê: início/fim,
    prestações pagas vs. total, estado, e histórico de pagamentos.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    try:
        _fechar_cookies_banner(page)
        print("\n[TRATAKI] 🧭 A navegar para: planos_prestacoes")
        _navegar_passos(page, _DESTINOS_URL["planos_prestacoes"])
        time.sleep(2)

        linhas = page.locator("table tbody tr")
        try:
            # 13/11/2026: a tabela é carregada por AJAX — esperar por ela antes de
            # concluir que está vazia.
            linhas.first.wait_for(state="visible", timeout=8000)
        except Exception:
            pass
        _reais, _portal_vazio = _ler_tabela_planos(page)
        n_linhas = len(_reais)   # 13/11: a linha "Não foram encontrados registos" não conta
        if n_linhas == 0:
            if _session(user_id).get("context"):
                _guardar_cookies(user_id, _session(user_id)["context"])
            # 13/11/2026: "zero linhas" pode ser página que não carregou. Só dizemos
            # "não tens planos" se o portal o disser expressamente.
            try:
                _corpo = page.inner_text("body", timeout=5000).lower()
            except Exception:
                _corpo = ""
            if any(k in _corpo for k in ("não existem", "nao existem", "sem resultados", "não tem planos", "não foram encontrad")):
                return {"status": "ok", "resumo": "O portal indica que não há planos prestacionais em execução fiscal.", "planos": []}
            return {"status": "aviso", "planos": [],
                    "resumo": ("Não consegui ler a tabela de planos prestacionais (a página pode não ter "
                               "carregado). NÃO concluas que não há planos — usa posicao_atual_ss.")}

        planos = []
        for i in range(n_linhas):
            linha = linhas.nth(i)
            try:
                botao = linha.locator("button, [role=button]").last
                botao.click(timeout=5000)
                time.sleep(0.8)
                page.get_by_text("Ver detalhe", exact=False).first.click(timeout=5000)
                time.sleep(1.5)
            except Exception as e:
                print(f"[TRATAKI] ⚠️  Não consegui abrir detalhe da linha {i}: {e}")
                continue

            corpo = page.inner_text("body", timeout=5000)
            inicio = corpo.find("Detalhe do plano prestacional")
            fim = corpo.find("Documentos para pagamento")
            texto_plano = corpo[inicio:fim].strip() if (inicio != -1 and fim != -1) else corpo[:2000]
            planos.append(texto_plano)

            try:
                page.get_by_text("Voltar", exact=False).first.click(timeout=5000)
                time.sleep(1)
            except Exception:
                _navegar_passos(page, _DESTINOS_URL["planos_prestacoes"])
                time.sleep(1.5)

        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])

        if not planos:
            return {"status": "erro", "resumo": "Encontrei planos na lista mas não consegui abrir os detalhes."}

        return {
            "status": "ok",
            "resumo": "\n\n---\n\n".join(planos),
            "planos": planos,
        }

    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao consultar planos prestacionais: {e}"}


# ---------------------------------------------------------------------------
# Tool 4a — posicao_atual_ss (o que pago, recebo, devolvo e planos — 13/11/2026)
# ---------------------------------------------------------------------------
# Página "Posição atual" (/ptss/ci/posicao-atual/posicao-atual): resume TUDO o que
# há a pagar, receber, devolver e em planos/acordos. Os valores estão escondidos
# em 4 grupos que só aparecem depois de clicar em "Mostrar valores ...". A 13/11
# a Diane leu a página fechada (e a página de "notificações de contribuições em
# atraso", que não cobre execuções fiscais) e disse "não há dívidas" — havia
# dívida em execução fiscal. Esta tool abre os grupos de forma determinística
# e nunca transforma "não consegui ler" em "zero".
_URL_POSICAO_ATUAL = "/ptss/ci/posicao-atual/posicao-atual"
_GRUPOS_POSICAO = [
    ("a_receber", "Valores a receber", "Mostrar valores a receber"),
    ("a_devolver", "Valores a devolver", "Mostrar valores a devolver"),
    ("a_pagar", "Valores a pagar", "Mostrar valores a pagar"),
    ("planos_e_acordos", "Valores em acordo ou plano prestacional",
     "Mostrar valores em acordo ou plano prestacional"),
]


def _euros(txt: str) -> Optional[float]:
    import re as _re
    m = _re.fullmatch(r"\s*(-?[\d.\s]*\d,\d{2})\s*€\s*", txt or "")
    if not m:
        return None
    return float(m.group(1).replace(".", "").replace(" ", "").replace(",", "."))


def _linha_apos(linhas: list[str], rotulo: str) -> Optional[str]:
    for i, l in enumerate(linhas):
        if l.strip() == rotulo:
            for seguinte in linhas[i + 1:]:
                if seguinte.strip():
                    return seguinte.strip()
    return None


def _ler_detalhe_plano(texto: str) -> dict:
    """Extrai os campos principais do texto de detalhe de um plano prestacional."""
    import re as _re
    linhas = texto.splitlines()
    m = _re.search(r"plano prestacional n\.º\s*(\S+)", texto)
    prestacoes = []
    for l in linhas:
        cols = [c.strip() for c in l.split("\t")]
        if len(cols) >= 6 and cols[0].isdigit():
            prestacoes.append({"n": cols[0], "mes": cols[1], "situacao": cols[2],
                               "data_pagamento": cols[3], "valor": cols[5]})
    return {
        "numero": m.group(1) if m else None,
        "inicio_fim": _linha_apos(linhas, "Início / fim do plano"),
        "prestacoes_pagas": _linha_apos(linhas, "Prestações pagas"),
        "prestacoes_a_pagamento": _linha_apos(linhas, "Prestações a pagamento"),
        "estado": _linha_apos(linhas, "Estado do plano"),
        "debito_direto": _linha_apos(linhas, "Débito direto"),
        "prestacoes": prestacoes,
        "por_situacao": {sit: sum(1 for p in prestacoes if p["situacao"] == sit)
                         for sit in dict.fromkeys(p["situacao"] for p in prestacoes)},
        "prestacoes_por_pagar": [p for p in prestacoes if p["situacao"].lower() != "paga"],
        "ultima_paga": next((p for p in prestacoes if p["situacao"].lower() == "paga"), None),
    }


def _interpretar_posicao(corpo: str) -> tuple[dict, list[str]]:
    """Interpreta o texto da página Posição atual: título do grupo, depois pares
    (descrição, valor). Grupo sem "Ocultar valores" = não abriu = NAO_LIDO."""
    avisos: list[str] = []
    linhas = [l.strip() for l in corpo.splitlines()]
    titulos = {t: c for c, t, _m in _GRUPOS_POSICAO}
    grupos = {c: {"titulo": t, "aberto": False, "itens": []} for c, t, _m in _GRUPOS_POSICAO}
    atual, anterior = None, None
    for l in linhas:
        if not l:
            continue
        if l.startswith("A sua opinião"):
            break
        if l in titulos:
            atual, anterior = titulos[l], None
            continue
        if atual is None:
            continue
        if l.startswith("Ocultar valores"):
            grupos[atual]["aberto"] = True
            continue
        if l.startswith("Mostrar valores") or l.startswith("Saiba "):
            continue
        v = _euros(l)
        if v is not None and anterior:
            grupos[atual]["itens"].append({"descricao": anterior, "valor": v, "valor_texto": l})
            anterior = None
        else:
            anterior = l

    for c, g in grupos.items():
        g["total"] = round(sum(i["valor"] for i in g["itens"]), 2)
        if not g["aberto"]:
            g["estado"] = "NAO_LIDO"
            g["total"] = None   # nunca 0: não lido ≠ nada a pagar
            avisos.append(f"Grupo '{g['titulo']}' não abriu — os valores dele NÃO foram lidos "
                          "(não concluas que é zero).")
        else:
            g["estado"] = "lido"

    return grupos, avisos


def posicao_atual_ss(incluir_detalhe_planos: bool = True, user_id: str = "default") -> dict:
    """
    Lê a "Posição atual" da Segurança Social Direta: valores a pagar (dívidas,
    contribuições, execução fiscal), a receber, a devolver e planos prestacionais
    — abrindo os 4 grupos da página. Opcionalmente junta o detalhe dos planos de
    execução fiscal (prestação do mês, pagas/total, estado).
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    avisos: list[str] = []
    try:
        _fechar_cookies_banner(page)
        page.goto(f"{_BASE_URL}{_URL_POSICAO_ATUAL}", timeout=20000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        time.sleep(2)

        for _chave, titulo, mostrar in _GRUPOS_POSICAO:
            try:
                link = page.locator("a").filter(has_text=mostrar)
                for i in range(link.count()):
                    if link.nth(i).is_visible():
                        link.nth(i).click(timeout=8000)
                        try:
                            page.wait_for_load_state("networkidle", timeout=15000)
                        except Exception:
                            pass
                        time.sleep(1.5)
                        break
            except Exception as e:
                avisos.append(f"Falhou abrir o grupo '{titulo}': {str(e)[:80]}")

        corpo = page.inner_text("body", timeout=8000)
        ss_path = str(_screenshots_dir() / f"posicao_atual_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png")
        try:
            page.screenshot(path=ss_path, full_page=True)
        except Exception:
            ss_path = None
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao ler a posição atual: {e}"}

    grupos, _av = _interpretar_posicao(corpo)
    avisos += _av

    # Detalhe dos planos de execução fiscal (prestação do mês, pagas/total).
    detalhe_planos: list[dict] = []
    if incluir_detalhe_planos and grupos["planos_e_acordos"]["itens"]:
        try:
            r = consultar_planos_prestacionais(user_id)
            if r.get("status") == "ok":
                detalhe_planos = [_ler_detalhe_plano(t) for t in r.get("planos", [])]
            else:
                avisos.append(f"Detalhe dos planos: {r.get('resumo')}")
        except Exception as e:
            avisos.append(f"Não consegui ler o detalhe dos planos: {str(e)[:80]}")
        numeros = {d["numero"] for d in detalhe_planos if d.get("numero")}
        for item in grupos["planos_e_acordos"]["itens"]:
            if detalhe_planos and not any(n and n in item["descricao"] for n in numeros):
                avisos.append(f"'{item['descricao']}' não aparece na lista de planos de execução "
                              "fiscal — sem detalhe de prazos por esta via; vale o valor da posição atual.")

    if _session(user_id).get("context"):
        _guardar_cookies(user_id, _session(user_id)["context"])

    def _fmt(v: float) -> str:
        return f"{v:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")

    # 13/11/2026: a Diane dizia "este mês tens uma dívida de <total>" — misturava o
    # total em dívida com o que se paga no mês. As duas contas vão já feitas no topo.
    partes = []
    este_mes = None
    planos_g, pagar_g = grupos["planos_e_acordos"], grupos["a_pagar"]
    if planos_g["estado"] == "lido" and pagar_g["estado"] == "lido":
        _exec = [i for i in pagar_g["itens"] if "execução fiscal" in i["descricao"].lower() and i["valor"]]
        _agora = [i for i in pagar_g["itens"] if i not in _exec and i["valor"]]
        _parcelas = [i for i in planos_g["itens"] if i["valor"]] + _agora
        este_mes = round(sum(i["valor"] for i in _parcelas), 2)
        partes.append(f"PARA PAGAR ESTE MÊS: {_fmt(este_mes)}"
                      + (" (" + " + ".join(f"{i['descricao']} {_fmt(i['valor'])}" for i in _parcelas) + ")"
                         if _parcelas else ""))
        if _exec:
            partes.append(f"TOTAL EM DÍVIDA em execução fiscal: {_fmt(sum(i['valor'] for i in _exec))} — é o que "
                          "falta pagar no total, vai sendo pago pelas prestações; NÃO é para pagar de uma vez este mês.")
    else:
        partes.append("PARA PAGAR ESTE MÊS: não consegui calcular (grupo de planos ou de valores a pagar não lido).")
    for c, g in grupos.items():
        if g["estado"] != "lido":
            partes.append(f"{g['titulo']}: NÃO LIDO")
            continue
        com_valor = [i for i in g["itens"] if i["valor"]]
        det = "; ".join(f"{i['descricao']} {_fmt(i['valor'])}" for i in com_valor) or "tudo a zero"
        partes.append(f"{g['titulo']}: {det}")
    for d in detalhe_planos:
        pend = ", ".join(f"{p['mes']} ({p['situacao']})" for p in d["prestacoes_por_pagar"]) or "nenhuma"
        ult = d.get("ultima_paga") or {}
        partes.append(
            f"Plano {d.get('numero')}: {d.get('estado')}, {d.get('prestacoes_pagas')} prestações pagas, "
            f"por pagar: {pend}; última paga {ult.get('valor', '?')} € em {ult.get('data_pagamento', '?')}"
        )

    return {
        "status": "ok" if all(g["estado"] == "lido" for g in grupos.values()) else "aviso",
        "resumo": "\n".join(partes),
        "para_pagar_este_mes": este_mes,
        "grupos": grupos,
        "detalhe_planos": detalhe_planos,
        "avisos": avisos,
        "nota": ("Valores lidos da página real 'Posição atual'. Nos planos/acordos, o valor indicado é a "
                 "prestação do mês corrente (confirmado no portal real a 13/11/2026). 'Dívida em execução fiscal' é o total em dívida, não o que "
                 "se paga num mês. Não inventes nem arredondes; grupos NAO_LIDO não são zero."),
        "url": f"{_BASE_URL}{_URL_POSICAO_ATUAL}",
        "screenshot": ss_path,
    }


# ---------------------------------------------------------------------------
# Tool 4c — planos_por_processo_ss (planos de cada processo de execução fiscal)
# ---------------------------------------------------------------------------
# 13/11/2026, pedido do utilizador: guardar os números dos processos de execução
# fiscal e pesquisar, na página "Consultar planos prestacionais em execução
# fiscal", os planos de CADA processo individualmente, com TODOS os estados
# (o filtro por omissão — "A decorrer e aguarda decisão" — escondia um plano
# já inativo). Sem resultados, o portal mostra UMA linha com
# "Não foram encontrados registos que satisfaçam a procura".
_URL_PLANOS = "/ptss/sef/planos/consulta-planos-prestacionais"
_SEL_PLANOS_ESTADO = "#sefFormConsultaPlanos\\:sefConsultaPlanosSelectEstado"
_SEL_PLANOS_PROCESSO = "#sefFormConsultaPlanos\\:sefConsultaPlanosInputNumProcesso"


def _processos_path(user_id: str) -> Path:
    d = _data_dir() / user_id
    d.mkdir(exist_ok=True)
    return d / "ss_processos_execucao.json"


def _carregar_processos(user_id: str) -> dict:
    p = _processos_path(user_id)
    try:
        dados = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except Exception:
        dados = {}
    dados.setdefault("processos", {})
    return dados


def _guardar_processos(user_id: str, dados: dict) -> None:
    _processos_path(user_id).write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")


def _ler_tabela_planos(page) -> tuple[list[dict], bool]:
    """Lê a tabela de planos. Devolve (planos, portal_disse_que_nao_ha)."""
    planos, vazio = [], False
    linhas = page.locator("table tbody tr")
    for i in range(linhas.count()):
        cel = [c.strip() for c in linhas.nth(i).locator("td").all_inner_texts()]
        if len(cel) == 1 and "não foram encontrados" in cel[0].lower():
            vazio = True
        elif len(cel) >= 6:
            planos.append({"plano": cel[1], "processo_principal": cel[2], "inicio": cel[3],
                           "prestacoes_a_pagamento": cel[4], "estado": cel[5]})
    return planos, vazio


def _pesquisar_planos(page, numero_processo: Optional[str] = None) -> tuple[list[dict], bool]:
    """Pesquisa planos com estado '- Todos -' e, opcionalmente, um n.º de processo."""
    page.goto(f"{_BASE_URL}{_URL_PLANOS}", timeout=20000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    time.sleep(1.5)
    page.click(_SEL_PLANOS_ESTADO, timeout=8000)
    time.sleep(0.6)
    page.click(f"{_SEL_PLANOS_ESTADO}_panel li[data-label='- Todos -']", timeout=8000)
    time.sleep(0.6)
    if numero_processo:
        page.fill(_SEL_PLANOS_PROCESSO, numero_processo, timeout=8000)
    # 13/11/2026: o cabeçalho do site também tem um botão "Pesquisar" (desativado) —
    # usar o do formulário dos planos.
    page.locator("#sefFormConsultaPlanos").get_by_role("button", name="Pesquisar").first.click(timeout=8000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    time.sleep(1.5)
    try:
        page.locator("table tbody tr").first.wait_for(state="visible", timeout=8000)
    except Exception:
        pass
    return _ler_tabela_planos(page)


def _abrir_detalhe_plano(page, numero_plano: str) -> Optional[dict]:
    """Na lista de planos já pesquisada, abre o detalhe de um plano e interpreta-o."""
    linhas = page.locator("table tbody tr")
    for i in range(linhas.count()):
        if numero_plano in linhas.nth(i).inner_text():
            linhas.nth(i).locator("button, [role=button]").last.click(timeout=5000)
            time.sleep(0.8)
            page.get_by_text("Ver detalhe", exact=False).first.click(timeout=5000)
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass
            time.sleep(1.5)
            # A lista de prestações é paginada (10 por página): pedir o máximo por página.
            try:
                rpp = page.locator("select.ui-paginator-rpp-options").first
                if rpp.count():
                    opcoes = [o for o in rpp.locator("option").all_inner_texts() if o.strip().isdigit()]
                    if opcoes:
                        rpp.select_option(max(opcoes, key=int))
                        try:
                            page.wait_for_load_state("networkidle", timeout=10000)
                        except Exception:
                            pass
                        time.sleep(1.5)
            except Exception:
                pass
            corpo = page.inner_text("body", timeout=8000)
            ini = corpo.find("Detalhe do plano")
            fim = corpo.find("A sua opinião")
            det = _ler_detalhe_plano(corpo[ini:fim] if ini != -1 else corpo)
            # A data do pedido só aparece no separador "Dados do pedido".
            try:
                page.get_by_role("tab", name="Dados do pedido").first.click(timeout=4000)
                time.sleep(1.5)
                det["data_pedido"] = _linha_apos(page.inner_text("body", timeout=8000).splitlines(), "Data do pedido")
            except Exception:
                det["data_pedido"] = None
            return det
    return None


def planos_por_processo_ss(numeros_processo: Optional[list] = None, incluir_detalhe: bool = False,
                           user_id: str = "default") -> dict:
    """
    Guarda os números dos processos de execução fiscal (os descobertos no
    portal e os que o utilizador indicar) e pesquisa os planos prestacionais de cada
    processo individualmente, com todos os estados.
    """
    import re as _re
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    hoje = datetime.now().strftime("%Y-%m-%d")
    dados = _carregar_processos(user_id)
    invalidos = []
    for n in numeros_processo or []:
        digitos = _re.sub(r"\D", "", str(n))
        if len(digitos) == 16:
            dados["processos"].setdefault(digitos, {"origem": "indicado pelo utilizador", "guardado_em": hoje})
        else:
            invalidos.append(str(n))

    avisos: list[str] = []
    try:
        _fechar_cookies_banner(page)
        todos, vazio_todos = _pesquisar_planos(page)
        if not todos and not vazio_todos:
            avisos.append("Não consegui ler a lista geral de planos (a página pode não ter carregado).")
        for pl in todos:
            if _re.fullmatch(r"\d{16}", pl["processo_principal"] or ""):
                dados["processos"].setdefault(pl["processo_principal"],
                                              {"origem": "descoberto na lista de planos", "guardado_em": hoje})
        _guardar_processos(user_id, dados)

        por_processo: dict[str, dict] = {}
        for num in sorted(dados["processos"]):
            try:
                planos, vazio = _pesquisar_planos(page, num)
                if incluir_detalhe:
                    for pl in planos:
                        try:
                            pl["detalhe"] = _abrir_detalhe_plano(page, pl["plano"])
                        except Exception as e:
                            pl["detalhe"] = {"erro": str(e)[:120]}
                        _pesquisar_planos(page, num)   # voltar à lista (o filtro reinicia)
                por_processo[num] = {"planos": planos,
                                     "pesquisa": "lido" if (planos or vazio) else "NAO_LIDO"}
            except Exception as e:
                por_processo[num] = {"planos": [], "pesquisa": "NAO_LIDO", "erro": str(e)[:120]}
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro a pesquisar planos por processo: {e}"}

    if _session(user_id).get("context"):
        _guardar_cookies(user_id, _session(user_id)["context"])

    partes = [f"Processos de execução fiscal guardados: {len(por_processo)}."]
    for num, r in por_processo.items():
        if r["pesquisa"] != "lido":
            partes.append(f"Processo {num}: NÃO LIDO (não concluas que não tem planos).")
        elif not r["planos"]:
            partes.append(f"Processo {num}: o portal diz que não há planos para este processo.")
        else:
            det = "; ".join(f"plano {p['plano']} — {p['estado']}, início {p['inicio']}, "
                            f"prestações a pagamento: {p['prestacoes_a_pagamento']}" for p in r["planos"])
            partes.append(f"Processo {num}: {det}")
            for p in r["planos"]:
                d = p.get("detalhe") or {}
                if d.get("prestacoes") is not None and not d.get("erro"):
                    nao_pagas = [f"{x['mes']} ({x['situacao']})" for x in d["prestacoes"]
                                 if x["situacao"].lower() != "paga"]
                    partes.append(f"  Plano {p['plano']}: pedido {d.get('data_pedido') or '?'}, {d.get('inicio_fim')}, "
                                  f"prestações pagas {d.get('prestacoes_pagas')} (contagem oficial do portal)"
                                  + (f"; não pagas entre as {len(d['prestacoes'])} listadas: {', '.join(nao_pagas)}"
                                     if nao_pagas else f"; nenhuma por pagar entre as {len(d['prestacoes'])} listadas"))
    if invalidos:
        partes.append("Números ignorados (um n.º de processo de execução fiscal tem 16 dígitos): "
                      + ", ".join(invalidos))
    partes.append("Se o utilizador tiver outros números de processo (cartas, citações), passa-os em "
                  "numeros_processo — ficam guardados e são pesquisados um a um.")

    return {
        "status": "ok" if all(r["pesquisa"] == "lido" for r in por_processo.values()) else "aviso",
        "resumo": "\n".join(partes),
        "processos": por_processo,
        "processos_guardados": dados["processos"],
        "invalidos": invalidos,
        "avisos": avisos,
    }


# ---------------------------------------------------------------------------
# Tool 4d — referencias_mes_ss (referências de pagamento do mês — 13/11/2026)
# ---------------------------------------------------------------------------
# Objetivo: o assistente tem, todos os meses, as referências para pagar as
# prestações dos planos. REGRA ABSOLUTA (segurança):
# NUNCA "Pagar totalidade do plano", nunca "Escolher n.º prestações", nunca
# "Pagar agora"/MB WAY. Só:
#  - execução fiscal: "Obter referências para pagamento" (= ver referências do
#    documento do mês, que a SS emite no início do mês; não cria nada);
#  - outros valores (ex.: prestação mensal do Fundo de Garantia), em "Fazer
#    pagamentos": Pagar -> método Multibanco ("MB") -> Continuar. Isto CRIA uma
#    referência Multibanco (não paga nada) — só com criar_referencia_fundo=True.
_URL_OBTER_DOCS = "/ptss/sef/obter/obter-documentos"
_URL_FAZER_PAGAMENTOS = "/ptss/ci/canais-pagamento/seleciona-pacote"


def _esperar_pagina(page, s: float = 2.0) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    time.sleep(s)


def _ler_ref_execucao(texto: str) -> dict:
    import re as _re
    def g(padrao):
        m = _re.search(padrao, texto)
        return m.group(1).strip() if m else None
    return {
        "plano": g(r"Plano\s+(\S+)\s*\|"),
        "processo": g(r"Processo principal:\s*\n?\s*(\d+)"),
        "emitido_em": g(r"Data de emissão:\s*\n?\s*([\d/]+)"),
        "documento": g(r"Número de documento:\s*\n?\s*(\d+)"),
        "pagar_ate": g(r"Data lim\. pag\.:\s*\n?\s*([\d/]+)"),
        "multibanco_entidade": g(r"Multibanco\s+Entidade:\s*(\d+)"),
        "multibanco_referencia": g(r"Multibanco\s+Entidade:\s*\d+\s+Referência:\s*([\d ]+)"),
        "valor": g(r"Multibanco\s+Entidade:\s*\d+\s+Referência:\s*[\d ]+\s+Valor:\s*([\d.,]+\s*€)"),
        "banca_referencia": g(r"Banca\s+Referência:\s*(\d+)"),
    }


def _ler_ref_generica(texto: str) -> dict:
    import re as _re
    def g(padrao):
        m = _re.search(padrao, texto, _re.I)
        return m.group(1).strip() if m else None
    return {
        "multibanco_entidade": g(r"Entidade\s*:?\s*\n?\s*(\d{5})"),
        "multibanco_referencia": g(r"Refer[êe]ncia\s*:?\s*\n?\s*(\d{3}\s?\d{3}\s?\d{3})"),
        "valor": g(r"(?:Valor|Montante|Total a pagar)\s*:?\s*\n?\s*([\d.,]+\s*€)"),
        "pagar_ate": g(r"(?:Data limite[^:\n]*|Pagar até|Válid[ao] até)\s*:?\s*\n?\s*([\d./-]{8,10})"),
    }


def _cartoes_fazer_pagamentos(page) -> list[dict]:
    import re as _re
    page.goto(f"{_BASE_URL}{_URL_FAZER_PAGAMENTOS}", timeout=25000)
    _esperar_pagina(page, 2.5)
    # Se ficou presa na página do método (o fluxo guarda estado), voltar à lista.
    if page.locator("#continuarMetodoPagamento").count():
        try:
            page.get_by_role("button", name="Voltar").first.click(timeout=5000)
            _esperar_pagina(page, 2.5)
        except Exception:
            pass
    try:
        page.locator("div.card.full-card-btn").first.wait_for(state="visible", timeout=12000)
    except Exception:
        pass
    cartoes = []
    for i in range(page.locator("div.card.full-card-btn").count()):
        c = page.locator("div.card.full-card-btn").nth(i)
        t = c.inner_text()
        btn = c.locator("button[id$=':bt_pagar']")
        cartoes.append({
            "descricao": t.strip().splitlines()[0].strip(),
            "valor": (_re.search(r"Valor:\s*([\d.,]+\s*€)", t) or [None, None])[1],
            "pagar_ate": (_re.search(r"Pagar até:\s*([\d.]+)", t) or [None, None])[1],
            "id_pagar": btn.first.get_attribute("id") if btn.count() else None,
        })
    return cartoes


def _criar_ref_multibanco(page, descricao: str, so_preparar: bool = False, metodo: str = "MB") -> dict:
    """Fazer pagamentos -> Pagar (cartão com esta descrição) -> Multibanco -> Continuar -> ler a referência.

    Cada pedido corre num SEPARADOR NOVO: o portal guarda o passo do fluxo por
    separador (dswid) e, no mesmo separador, a lista deixava de aparecer.
    """
    from diane.tools import visao_guard as _vg
    # Só Multibanco: dá entidade + referência, que o utilizador paga no MB WAY/Revolut em
    # "Pagar serviços". MB WAY ("MBW") neste portal ENVIA um pedido de pagamento
    # para o telemóvel — nunca automático. Transferência ("IBV") também não.
    if metodo != "MB":
        raise PermissionError(f"Método {metodo} proibido: só se obtém a referência Multibanco.")
    pg = page.context.new_page()
    try:
        alvo = next((c for c in _cartoes_fazer_pagamentos(pg)
                     if c["descricao"] == descricao and c.get("id_pagar")), None)
        if alvo is None:
            raise RuntimeError(f"Não encontrei '{descricao}' em Fazer pagamentos.")
        botao = pg.locator(f"[id='{alvo['id_pagar']}']")
        if not alvo["id_pagar"].endswith(":bt_pagar") or _vg.e_proibido_sempre(botao.inner_text()):
            raise PermissionError(f"Botão inesperado: {alvo['id_pagar']}")
        botao.click(timeout=8000)
        _esperar_pagina(pg, 2.5)
        # Rádios PrimeFaces com layout próprio: os <input> estão escondidos noutro
        # sítio e os quadrados visíveis seguem a ordem das opções (MBW, MB, IBV).
        valores = pg.evaluate("""()=>[...document.querySelectorAll('input[name=selectedRadio]')]
            .filter(x=>!x.id.endsWith('_clone')).map(x=>x.value)""")
        if metodo not in valores:
            raise RuntimeError(f"Método {metodo} não disponível (há: {valores}) — parei.")
        pg.locator(".ui-radiobutton .ui-radiobutton-box").nth(valores.index(metodo)).click(timeout=6000)
        time.sleep(1)
        marcado = pg.evaluate("""()=>[...new Set([...document.querySelectorAll('input[name=selectedRadio]')]
            .filter(x=>x.checked).map(x=>x.value))]""")
        if marcado != [metodo]:
            raise RuntimeError(f"Não consegui escolher só {metodo} (selecionado: {marcado}) — parei antes de Continuar.")
        if so_preparar:
            # Sair pelo "Voltar" verdadeiro desta página: se o fluxo ficar a meio,
            # o portal esconde a lista de pagamentos em toda a sessão.
            pg.locator("#uxdsShowcaseLeadingVoltar2").click(timeout=6000)
            _esperar_pagina(pg, 2.5)
            return {"preparado": True, "metodo": metodo,
                    "lista_de_volta": pg.locator("div.card.full-card-btn").count() > 0}
        pg.locator("#continuarMetodoPagamento").click(timeout=8000)
        _esperar_pagina(pg, 3)
        texto = pg.inner_text("body", timeout=8000)
        ini_z = max(0, texto.find("Marcar como favorito"))
        fim_z = texto.find("A sua opinião")
        zona = texto[ini_z:fim_z if fim_z != -1 else None]
        ref = _ler_ref_generica(zona)
        ref["texto_pagina"] = zona.strip()[:1500]
        ref["url"] = pg.url
        try:   # fechar o fluxo, para uma 2.ª visita encontrar a lista
            v = pg.locator("#uxdsShowcaseLeadingVoltar2")
            if v.count():
                v.click(timeout=5000)
                _esperar_pagina(pg, 2)
        except Exception:
            pass
        return ref
    finally:
        try:
            pg.close()
        except Exception:
            pass


def referencias_mes_ss(criar_referencia_fundo: bool = False, repetir_para_comparar: bool = False,
                       user_id: str = "default") -> dict:
    """
    Referências de pagamento do mês na Segurança Social: execução fiscal (só
    leitura) e, se pedido, cria a referência Multibanco dos outros valores do
    mês (ex.: prestação do Fundo de Garantia). NUNCA paga nem pede totalidades.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}
    avisos: list[str] = []
    execucao: list[dict] = []
    outros: list[dict] = []
    try:
        _fechar_cookies_banner(page)
        # A) Execução fiscal — ver as referências do documento do mês de cada plano.
        page.goto(f"{_BASE_URL}{_URL_OBTER_DOCS}", timeout=25000)
        _esperar_pagina(page, 3)
        corpo = page.inner_text("body", timeout=8000)
        if "Sem plano prestacional" in corpo:
            avisos.append("ATENÇÃO: há documentos de execução fiscal SEM plano prestacional — dívida fora de plano!")
        n_planos = page.locator("[aria-label='Toggle Row']").count()
        for i in range(n_planos):
            page.goto(f"{_BASE_URL}{_URL_OBTER_DOCS}", timeout=25000)
            _esperar_pagina(page, 2.5)
            page.locator("[aria-label='Toggle Row']").nth(i).click(timeout=6000)
            _esperar_pagina(page, 1.5)
            page.locator(f"[id='sefFormObterDocs:sefTabelaPlanosP:{i}:sefTabelaPlanosPVerRef']").click(timeout=8000)
            _esperar_pagina(page, 3)
            execucao.append(_ler_ref_execucao(page.inner_text("body", timeout=8000)))

        # B) Outros valores do mês (cartões de "Fazer pagamentos"), menos a execução fiscal.
        for c in _cartoes_fazer_pagamentos(page):
            if "execução fiscal" in c["descricao"].lower() or not c.get("valor"):
                continue
            item = {k: v for k, v in c.items() if k != "id_pagar"}
            if criar_referencia_fundo and c.get("id_pagar"):
                try:
                    item["referencia"] = _criar_ref_multibanco(page, c["descricao"])
                    if repetir_para_comparar:
                        segunda = _criar_ref_multibanco(page, c["descricao"])
                        item["segunda_visita"] = segunda
                        chave = lambda r: (r.get("multibanco_entidade"), r.get("multibanco_referencia"))
                        item["igual_na_segunda_visita"] = chave(item["referencia"]) == chave(segunda)
                except Exception as e:
                    item["erro"] = str(e)[:200]
                    avisos.append(f"Não consegui obter a referência de '{c['descricao']}': {str(e)[:120]}")
            outros.append(item)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro a obter referências: {e}", "execucao_fiscal": execucao,
                "outros": outros}

    if _session(user_id).get("context"):
        _guardar_cookies(user_id, _session(user_id)["context"])

    partes = []
    for r in execucao:
        partes.append(f"Execução fiscal (plano {r.get('plano')}): Multibanco entidade {r.get('multibanco_entidade')}, "
                      f"referência {r.get('multibanco_referencia')}, {r.get('valor')}, pagar até {r.get('pagar_ate')}")
    for o in outros:
        ref = o.get("referencia") or {}
        if ref.get("multibanco_referencia"):
            partes.append(f"{o['descricao']}: Multibanco entidade {ref.get('multibanco_entidade')}, referência "
                          f"{ref.get('multibanco_referencia')}, {ref.get('valor') or o.get('valor')}, pagar até {o.get('pagar_ate')}"
                          + ("" if "igual_na_segunda_visita" not in o else
                             f" (2.ª visita: {'mesma referência' if o['igual_na_segunda_visita'] else 'referência DIFERENTE'})"))
        else:
            partes.append(f"{o['descricao']}: {o.get('valor')}, pagar até {o.get('pagar_ate')} — referência por obter")
    if not execucao and not outros:
        partes.append("Não há nada a pagamento na Segurança Social este mês.")
    return {"status": "ok" if not any("Não consegui" in a for a in avisos) else "aviso",
            "resumo": "\n".join(partes + avisos), "execucao_fiscal": execucao, "outros": outros,
            "avisos": avisos,
            "regra": "Nunca pagar a totalidade nem outro número de prestações; nunca 'Pagar agora'."}


# ---------------------------------------------------------------------------
# Tool 4b — listar_atalhos_ss (menu vivo da Segurança Social Direta)
# ---------------------------------------------------------------------------
def listar_atalhos_ss(user_id: str = "default") -> dict:
    """
    Abre a página inicial da Segurança Social Direta e devolve TODOS os
    atalhos e itens de menu com o rótulo humano e o href atual —
    ex: {"rotulo": "Consultar e alterar conta bancária",
         "href": "/ptss/ci/gestao-bancaria"}.

    A SS NÃO tem pesquisa global (a caixa "Em que podemos ajudar?" é só o
    filtro das mensagens). A forma resistente de navegar é: chamar esta
    tool, escolher o atalho cujo rótulo corresponde à intenção do utilizador, e
    depois abrir esse href com ler_pagina_ss/navegar_e_ler. Se a SS mudar
    um URL numa atualização, o href novo vem aqui sob o mesmo rótulo — não
    é preciso manter _DESTINOS_URL à mão.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    try:
        page.goto(_HOME_URL, timeout=20000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        time.sleep(2)
        _fechar_cookies_banner(page)

        brutos = page.eval_on_selector_all(
            "a[href]",
            """els => els.map(e => ({
                 rotulo: (e.innerText || e.getAttribute('aria-label') || '').replace(/\\s+/g,' ').trim(),
                 href: e.getAttribute('href') || ''
               }))""",
        )
        vistos = set()
        atalhos = []
        for b in brutos:
            rot, href = b["rotulo"], b["href"]
            if not rot or len(rot) < 3 or len(rot) > 90:
                continue
            if not (href.startswith("/ptss/") or href.startswith("http")):
                continue
            if href.startswith("#") or "javascript" in href:
                continue
            chave = (rot, href)
            if chave in vistos:
                continue
            vistos.add(chave)
            atalhos.append({"rotulo": rot, "href": href})

        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])

        return {
            "status": "ok",
            "resumo": f"{len(atalhos)} atalhos/menus na página inicial da Segurança Social Direta.",
            "url": page.url,
            "atalhos": atalhos,
        }
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao listar atalhos da Segurança Social: {e}"}


# ---------------------------------------------------------------------------
# Tool 5 — ler_pagina_ss
# ---------------------------------------------------------------------------
def ler_pagina_ss(
    destino: Optional[str] = None,
    pergunta: str = "O que está nesta página? Resume o conteúdo relevante.",
 user_id: str = "default") -> dict:
    """
    Navega para um destino no portal SS (ou usa a página actual),
    tira screenshot e analisa o conteúdo com visão.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    try:
        if destino:
            passos = _DESTINOS_URL.get(destino)
            if not passos:
                return {"status": "erro", "resumo": f"Destino desconhecido: '{destino}'"}
            _fechar_cookies_banner(page)
            print(f"\n[TRATAKI] 🧭 A navegar para: {destino}")
            _navegar_passos(page, passos)
            time.sleep(2)

        url_actual = page.url
        print(f"[TRATAKI] 👁️  A ler página: {url_actual}")

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        ss_path = str(_screenshots_dir() / f"leitura_{ts}.png")
        page.screenshot(path=ss_path, full_page=True)
        print(f"[TRATAKI] 📸 Screenshot: {ss_path}")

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
                    f"Texto extraído de uma página da Segurança Social Direta portuguesa.\n"
                    f"URL: {url_actual}\n\n"
                    f"Pergunta: {pergunta}\n\n"
                    f"TEXTO DA PÁGINA:\n{texto_pagina}\n\n"
                    "REGRAS OBRIGATÓRIAS DE RESPOSTA:\n"
                    "1. Lista TODOS os números concretos que encontrares (anos de carreira, "
                    "valores em euros, datas, percentagens), cada um com a etiqueta ao lado.\n"
                    "2. Distingue sempre 'já existe um pedido/processo em curso' de 'só existe a "
                    "opção/botão para iniciar um pedido novo' — um botão como 'Pedir X' significa "
                    "que NÃO há pedido em curso, não digas que 'está tudo bem' ou 'está acessível' "
                    "sem dizeres isto explicitamente.\n"
                    "3. PROIBIDO responder com frases vagas tipo 'a página está acessível', 'não há "
                    "avisos', 'consulta a página para mais detalhes' como se fosse a resposta — "
                    "essas frases só podem aparecer DEPOIS de já teres dado os factos concretos "
                    "encontrados, nunca em vez deles.\n"
                    "4. Se a página mostrar login ou erro, diz isso claramente.\n"
                    "5. Se não encontrares nenhum número/estado relevante para a pergunta, diz "
                    "explicitamente 'não encontrei esse dado nesta página', não inventes nem "
                    "generalizes."
                )
            }]
        )
        analise = response.choices[0].message.content
        print(f"[TRATAKI] 🔍 Análise concluída")

        return {
            "status": "ok",
            "resumo": analise,
            "url": url_actual,
            "screenshot": ss_path,
        }

    except Exception as e:
        return {"status": "erro", "resumo": f"Erro na leitura: {e}"}


# ---------------------------------------------------------------------------
# Tool 6 — navegar_e_ler (navegação visual inteligente)
# ---------------------------------------------------------------------------
def navegar_e_ler(
    objectivo: str,
    url_inicial: Optional[str] = None,
    max_passos: int = 5,
 user_id: str = "default") -> dict:
    """
    Navega num portal web usando visão — como um humano.
    Tira screenshot, pergunta ao gpt-4o que link clicar, clica, repete.
    Funciona em qualquer site sem mapeamento prévio de URLs.
    Usar quando abrir_portal_seguranca_social não chega aos dados concretos.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    import base64
    from openai import OpenAI as _OpenAI

    client = _OpenAI()
    _fechar_cookies_banner(page)

    if url_inicial:
        page.goto(url_inicial if url_inicial.startswith("http") else f"{_BASE_URL}{url_inicial}", timeout=15000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        time.sleep(1.5)

    historico = []
    _acoes_vistas = set()

    for passo in range(max_passos):
        url_actual = page.url
        print(f"\n[TRATAKI] 👁️  Passo {passo+1} — {url_actual}")

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        ss_path = str(_screenshots_dir() / f"nav_{passo+1}_{ts}.png")
        page.screenshot(path=ss_path, full_page=False)

        with open(ss_path, "rb") as f:
            img_b64 = base64.standard_b64encode(f.read()).decode("utf-8")

        prompt = f"""És um agente que navega no portal da Segurança Social Direta portuguesa.
Objectivo: {objectivo}
URL actual: {url_actual}
Passo: {passo+1} de {max_passos}
Histórico: {historico}

Analisa o screenshot e responde em JSON com EXACTAMENTE um destes formatos:

Se precisas de clicar num link <a>:
{{"accao": "clicar", "texto": "texto exacto do link a clicar", "motivo": "porquê"}}

Se precisas de clicar num botão de formulário (submit, Pesquisar, Emitir, Confirmar, etc.):
{{"accao": "submeter", "texto": "texto exacto do botão", "motivo": "porquê"}}

Se precisas de preencher um campo de texto (input ou textarea):
{{"accao": "preencher", "campo": "texto do label/placeholder do campo", "valor": "o que escrever", "motivo": "porquê"}}

IMPORTANTE: Se a página tem um formulário de pesquisa (ex: situação contributiva, pesquisa de entidade),
usa SEMPRE "submeter" para o botão Pesquisar ANTES de tentar clicar "Ver declaração" ou qualquer resultado.
Nunca cliques "Ver declaração" sem ter submetido o formulário primeiro.
Se já clicaste o mesmo elemento antes (histórico), experimenta "submeter" em vez de "clicar".
Se vês uma TABELA com uma linha do plano/registo pedido e ao fundo da linha um menu de três pontos (⋮),
abre-o com {{"accao": "abrir_menu_linha", "linha": "texto único da linha, ex: o número do plano", "motivo": "..."}}
(NÃO uses "clicar_posicao" para o ⋮: as coordenadas falham). Depois do menu aberto, clica na opção de detalhe/consulta
com "clicar". NUNCA uses "desistir" nem "ler"
enquanto o menu ⋮ da linha pedida ainda não tiver sido aberto. Se o ⋮ estiver cortado no topo do ecrã, faz "scroll".

Se não vês nenhum elemento relevante mas a página pode continuar mais abaixo (ecrã cortado):
{{"accao": "scroll", "motivo": "porquê"}}

Se precisas de clicar num ícone sem texto (ex: uma seta →, um chevron, um "..."), usa as coordenadas
X e Y do CENTRO do ícone tal como aparecem no screenshot (em pixels, origem no canto superior esquerdo):
{{"accao": "clicar_posicao", "x": 123, "y": 456, "motivo": "porquê"}}

Se já tens os dados que precisas na página (tabelas, valores, listas concretas):
{{"accao": "ler", "resumo": "resume os dados concretos que vês — valores, datas, estados", "motivo": "dados encontrados"}}

Se não há forma de avançar:
{{"accao": "desistir", "resumo": "explica o que viste e porque não conseguiste", "motivo": "bloqueado"}}

Responde APENAS com o JSON, sem mais texto."""

        # Fase 1 (12/11/2026): decisão validada contra os elementos visíveis AO VIVO
        # (não um mapa guardado — os portais mudam) e gravada para treino.
        import json as _json
        from diane.tools import visao_guard as _vg
        decisao = _vg.decidir(
            client, page, img_b64, prompt, portal="seguranca_social", data_dir=_data_dir(),
            objectivo=objectivo, passo=passo + 1, screenshot=ss_path, historico=historico,
        )
        if decisao is None:
            break

        accao = decisao.get("accao")

        # Guard-rail determinístico (não confiar só no modelo para lembrar
        # de tentar scroll antes de desistir — sobretudo com gpt-4o-mini,
        # decisão de 06/08/2026 por custo). Se ainda não tentou scroll
        # neste histórico, força um antes de aceitar a desistência.
        if accao == "desistir" and not any("scroll" in h for h in historico):
            print("[TRATAKI] 🔄 Ia desistir sem tentar scroll — a forçar scroll primeiro")
            accao = "scroll"

        # Guard-rail anti-repetição (10/11/2026): o gpt-4o-mini via só o topo da
        # página e carregava em "Pesquisar" vezes sem conta, sem nunca descer à
        # tabela de resultados (ex.: planos prestacionais em execução fiscal).
        # Se repetir a mesma acção+texto, força scroll para ver o resto da página.
        if accao in ("clicar", "submeter"):
            _chave = (accao, str(decisao.get("texto", "")).strip().lower(), url_actual)
            if _chave in _acoes_vistas:
                print(f"[TRATAKI] 🔁 Repetiu '{_chave[1]}' — a forçar scroll para ver os resultados")
                historico.append(f"scroll forçado: repetiu '{_chave[1]}'")
                accao = "scroll"
            else:
                _acoes_vistas.add(_chave)

        print(f"[TRATAKI] 🤖 Decisão: {accao} — {decisao.get('motivo','')}")

        if accao == "ler":
            if _session(user_id).get("context"):
                _guardar_cookies(user_id, _session(user_id)["context"])
            # 10/11/2026: o modelo dizia "ler" só com o topo da página no ecrã e o "resumo"
            # dele (e depois a Diane) INVENTAVA linhas de tabela que não tinha visto
            # (prestações "em atraso" que não existiam). Devolvemos também o TEXTO REAL
            # da página (DOM, inclui tabelas fora do ecrã) como fonte de verdade.
            try:
                _texto_real = page.inner_text("body", timeout=5000)[:9000]
            except Exception:
                _texto_real = "(não foi possível extrair o texto da página)"
            return {
                "status": "ok",
                "resumo": decisao.get("resumo", ""),
                "texto_pagina": _texto_real,
                "aviso": "O 'resumo' pode estar incompleto ou errado; a fonte de verdade é 'texto_pagina'. Não inventes dados que não estejam lá.",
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
            texto_link = decisao.get("texto", "")
            historico.append(f"Cliquei: {texto_link} em {url_actual}")

            # Detectar se é um clique que vai gerar download (PDF)
            _download_keywords = ["declaração", "declaracao", "pdf", "download", "transferir", "imprimir"]
            _is_download = any(k in texto_link.lower() for k in _download_keywords)

            try:
                clicou = False

                if _is_download:
                    # Interceptar download com Playwright
                    import os
                    _docs_dir = _data_dir() / "documentos" / "SS"
                    _docs_dir.mkdir(parents=True, exist_ok=True)
                    ts_dl = datetime.now().strftime("%Y%m%d_%H%M%S")
                    _dest = str(_docs_dir / f"declaracao_contributiva_{ts_dl}.pdf")
                    try:
                        with page.expect_download(timeout=15000) as dl_info:
                            # Tentar clicar por texto
                            elem = _vg.localizar_clicavel(page, texto_link)
                            elem.click(timeout=8000)
                        download = dl_info.value
                        download.save_as(_dest)
                        print(f"[TRATAKI] 💾 PDF guardado: {_dest}")
                        historico.append(f"PDF guardado: {_dest}")
                        if _session(user_id).get("context"):
                            _guardar_cookies(user_id, _session(user_id)["context"])
                        return {
                            "status": "ok",
                            "resumo": f"Declaração em PDF guardada em {_dest}",
                            "ficheiro": _dest,
                            "url": page.url,
                            "passos": passo + 1,
                        }
                    except Exception as e:
                        print(f"[TRATAKI] ⚠️  Download falhou, a tentar clique normal: {e}")
                        # 12/11/2026: o clique dentro do expect_download muitas vezes
                        # JÁ navegou (link com "declaração" que abre um formulário, não
                        # um PDF). Se a página mudou, o clique valeu — não repetir.
                        if page.url != url_actual:
                            print(f"[TRATAKI] ✅ Clique navegou (sem PDF) → {page.url}")
                            continue
                        # Fallback para clique normal se download não disparar

                # Clique normal (não-download ou fallback)
                links = page.eval_on_selector_all(
                    "a",
                    "els => els.map(e => ({text: e.innerText.trim(), href: e.href, label: e.getAttribute('aria-labelledby') || ''}))",
                )
                for l in links:
                    if texto_link.lower() in l["text"].lower() or texto_link.lower() in l["label"].lower():
                        if l["href"] and "javascript" not in l["href"]:
                            page.goto(l["href"], timeout=15000)
                            try:
                                page.wait_for_load_state("networkidle", timeout=15000)
                            except Exception:
                                pass
                            time.sleep(2)
                            print(f"[TRATAKI] ✅ Navegou via href: {l['href']} → {page.url}")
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
                    print(f"[TRATAKI] ✅ Clicou texto: {texto_link} → {page.url}")
            except Exception as e:
                print(f"[TRATAKI] ⚠️  Não conseguiu clicar em '{texto_link}': {e}")
                historico.append(f"Falhou clicar: {texto_link}")
                break

        elif accao == "scroll":
            historico.append(f"scroll em {url_actual}")
            # 10/11/2026: 700px saltava por cima de linhas de tabela (o menu ⋮ ficava
            # cortado no topo do ecrã). 400px dá sobreposição entre screenshots.
            page.mouse.wheel(0, 400)
            time.sleep(1)
            print("[TRATAKI] ⬇️  Scroll")

        elif accao == "abrir_menu_linha":
            # 10/11/2026: o gpt-4o-mini acertava mal nas coordenadas do ⋮ (clicava ao
            # lado, 10 passos seguidos). Aqui o Playwright localiza a linha pelo texto
            # e carrega no último botão dela (o menu de ações).
            linha = str(decisao.get("linha", "")).strip()
            historico.append(f"abrir_menu_linha: '{linha}' em {url_actual}")
            try:
                _row = page.locator("tr, [role=row]").filter(has_text=linha).first
                _row.scroll_into_view_if_needed(timeout=5000)
                _row.locator("button, [role=button]").last.click(timeout=8000)
                time.sleep(1.5)
                print(f"[TRATAKI] ✅ Abriu menu da linha '{linha}'")
                # O menu ⋮ do portal SS tem a opção "Ver detalhe". O modelo pequeno abria o
                # menu e voltava a carregar no ⋮ (fechando-o) em vez de escolher a opção:
                # escolhemos já aqui, por texto (ou a "opcao" indicada pelo modelo).
                _opcao = str(decisao.get("opcao") or "Ver detalhe").strip()
                try:
                    page.get_by_text(_opcao, exact=True).first.click(timeout=4000)
                    try:
                        page.wait_for_load_state("networkidle", timeout=10000)
                    except Exception:
                        pass
                    time.sleep(1.5)
                    historico.append(f"abriu opção '{_opcao}' do menu da linha '{linha}'")
                    print(f"[TRATAKI] ✅ Escolheu '{_opcao}' → {page.url}")
                except Exception:
                    print(f"[TRATAKI] ℹ️  Menu aberto, opção '{_opcao}' não encontrada")
            except Exception as e:
                print(f"[TRATAKI] ⚠️  Falhou abrir_menu_linha '{linha}': {e}")
                historico.append(f"Falhou abrir_menu_linha '{linha}'")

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
                print(f"[TRATAKI] ✅ Clicou posição ({x},{y}) → {page.url}")
            except Exception as e:
                print(f"[TRATAKI] ⚠️  Falhou clicar posição ({x},{y}): {e}")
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
                    print(f"[TRATAKI] ✅ Preencheu '{campo}'", flush=True)
                    break
                except Exception:
                    continue
            if not preencheu:
                print(f"[TRATAKI] ⚠️  Não encontrou campo '{campo}'", flush=True)
                historico.append(f"Falhou preencher: {campo}")

        elif accao == "submeter":
            texto_botao = decisao.get("texto", "")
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
                            print(f"[TRATAKI] ✅ Submeteu '{texto_botao}' → {page.url}")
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
                    print(f"[TRATAKI] ✅ Submeteu formulário genérico → {page.url}")
            except Exception as e:
                print(f"[TRATAKI] ⚠️  Não conseguiu submeter '{texto_botao}': {e}")
                historico.append(f"Falhou submeter: {texto_botao}")
                break

        else:
            break

    if _session(user_id).get("context"):
        _guardar_cookies(user_id, _session(user_id)["context"])
    return {
        "status": "aviso",
        "resumo": f"Atingido limite de {max_passos} passos sem encontrar os dados.",
        "url": page.url,
        "passos": max_passos,
    }


# ---------------------------------------------------------------------------
# Tool 7 — browser_agent (navegação inteligente + leitura visual)
# ---------------------------------------------------------------------------
def browser_agent(
    objectivo: str,
    url_inicial: Optional[str] = None,
    max_passos: int = 8,
 user_id: str = "default") -> dict:
    """
    Agente de browser com loop interno próprio.
    Fase 1: navega por extracção de links (rápido, sem visão).
    Fase 2: quando chega aos dados, lê com screenshot + gpt-4o vision.
    Funciona em qualquer site sem mapeamento prévio.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}

    import base64
    from openai import OpenAI as _OpenAI
    import json as _json

    client = _OpenAI()
    _fechar_cookies_banner(page)

    # Navegar para URL inicial se fornecida
    if url_inicial:
        url = url_inicial if url_inicial.startswith("http") else f"{_BASE_URL}{url_inicial}"
        page.goto(url, timeout=15000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        time.sleep(1)

    historico_urls = []

    for passo in range(max_passos):
        url_actual = page.url
        print(f"\n[TRATAKI] 🔗 Passo {passo+1} — {url_actual}")

        if url_actual in historico_urls[-3:]:
            print("[TRATAKI] ⚠️  Loop detectado — a tentar caminho alternativo")

        historico_urls.append(url_actual)

        # Extrair links e texto da página (sem screenshot)
        try:
            dados_pagina = page.eval_on_selector_all(
                "a, h1, h2, h3, p, td, th, span[class*='value'], div[class*='amount']",
                """els => els.slice(0, 80).map(e => ({
                    tag: e.tagName,
                    text: e.innerText.trim().substring(0, 100),
                    href: e.href || null
                })).filter(e => e.text.length > 1)"""
            )
        except Exception:
            dados_pagina = []

        # Separar links de conteúdo
        links = [d for d in dados_pagina if d["href"] and "javascript" not in d["href"] and d["href"] != url_actual]
        conteudo = [d["text"] for d in dados_pagina if not d["href"] and len(d["text"]) > 3]

        # Deduplicate links por href
        links_unicos = {}
        for l in links:
            if l["href"] not in links_unicos and "/ptss/" in l["href"]:
                links_unicos[l["href"]] = l["text"] or l["href"]

        conteudo_resumido = "\n".join(conteudo[:20])
        links_formatados = "\n".join([f"[{txt[:60]}] → {href}" for href, txt in list(links_unicos.items())[:20]])

        prompt = f"""És um agente que navega na Segurança Social Direta portuguesa.

OBJECTIVO: {objectivo}
URL ACTUAL: {url_actual}
PASSO: {passo+1}/{max_passos}
HISTÓRICO: {historico_urls[-4:]}

CONTEÚDO DA PÁGINA:
{conteudo_resumido}

LINKS DISPONÍVEIS:
{links_formatados}

Analisa e responde em JSON com UM destes formatos:

Se a página já tem dados concretos do utilizador (valores €, datas, tabelas, estados como "Pago"):
{{"decisao": "ler", "motivo": "página tem dados concretos"}}

Se precisas de navegar para outro link:
{{"decisao": "navegar", "href": "URL_EXACTO_DO_LINK", "motivo": "porquê este link"}}

Se estás em loop ou não há caminho:
{{"decisao": "ler_assim_mesmo", "motivo": "explica o que encontraste"}}

IMPORTANTE: Escolhe hrefs EXACTOS da lista acima. Não inventes URLs."""

        response = client.chat.completions.create(
            model="gpt-4o-mini",
            max_tokens=256,
            messages=[{"role": "user", "content": prompt}]
        )

        texto = response.choices[0].message.content.strip()
        texto = texto.replace("```json", "").replace("```", "").strip()

        try:
            decisao = _json.loads(texto)
        except Exception:
            print(f"[TRATAKI] ⚠️  JSON inválido: {texto[:100]}")
            decisao = {"decisao": "ler_assim_mesmo", "motivo": "parse error"}

        d = decisao.get("decisao")
        print(f"[TRATAKI] 🧠 Decisão: {d} — {decisao.get('motivo','')[:60]}")

        if d in ("ler", "ler_assim_mesmo"):
            # Fase 2: extrair texto da página — SEM enviar screenshot para a API
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            ss_path = str(_screenshots_dir() / f"agent_{ts}.png")
            page.screenshot(path=ss_path, full_page=True)
            print(f"[TRATAKI] 📸 Screenshot guardado localmente: {ss_path}")

            # Extrair texto completo da página
            try:
                texto_pagina = page.inner_text("body", timeout=5000)
                # Limitar tamanho
                texto_pagina = texto_pagina[:4000]
            except Exception:
                texto_pagina = "(não foi possível extrair texto)"

            prompt_ler = f"""Tens o texto extraído de uma página da Segurança Social Direta portuguesa.
URL: {url_actual}
Objectivo do utilizador: {objectivo}

TEXTO DA PÁGINA:
{texto_pagina}

Responde em português. Extrai e resume todos os dados concretos:
- Valores em euros
- Datas
- Estados (Pago, Pendente, Em atraso, etc.)
- Nomes de prestações ou acordos
- Qualquer informação relevante para o objectivo

Se não há dados concretos, diz claramente o que está na página."""

            resp_texto = client.chat.completions.create(
                model="gpt-4o-mini",
                max_tokens=1024,
                messages=[{"role": "user", "content": prompt_ler}]
            )

            analise = resp_texto.choices[0].message.content
            print(f"[TRATAKI] 📄 Análise de texto concluída")

            if _session(user_id).get("context"):
                _guardar_cookies(user_id, _session(user_id)["context"])

            return {
                "status": "ok",
                "resumo": analise,
                "url": url_actual,
                "passos": passo + 1,
                "screenshot": ss_path,
            }

        elif d == "navegar":
            href = decisao.get("href", "")
            if not href or href == url_actual:
                print(f"[TRATAKI] ⚠️  href inválido ou igual à página actual")
                continue
            try:
                page.goto(href, timeout=15000)
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except Exception:
                    pass
                time.sleep(1.5)
                print(f"[TRATAKI] ✅ Navegou → {page.url}")
            except Exception as e:
                print(f"[TRATAKI] ❌ Erro ao navegar para {href}: {e}")
                continue

    # Chegou ao limite — ler o que está
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    ss_path = str(_screenshots_dir() / f"agent_final_{ts}.png")
    page.screenshot(path=ss_path, full_page=True)
    if _session(user_id).get("context"):
        _guardar_cookies(user_id, _session(user_id)["context"])

    return {
        "status": "aviso",
        "resumo": f"Atingido limite de {max_passos} passos. Última página: {page.url}",
        "url": page.url,
        "passos": max_passos,
        "screenshot": ss_path,
    }


# ---------------------------------------------------------------------------
# Tool 8 — simular_pensao_invalidez
# ---------------------------------------------------------------------------
def simular_pensao_invalidez(data_reforma: str = None, tipo: str = "absoluta", user_id: str = "default") -> dict:
    """Abre o simulador de Pensao de Invalidez e navega ate a pagina de simulacao manual."""
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessao: {e}"}

    try:
        page.goto(f"{_BASE_URL}/ptss/sip/simulador/paginaPrincipal", timeout=15000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        time.sleep(1.5)

        # Clicar em simulacao manual de invalidez
        for btn in page.locator("button").all():
            txt = btn.inner_text().strip().lower()
            if "manual" in txt and "invalidez" in txt:
                btn.click(timeout=5000)
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except Exception:
                    pass
                time.sleep(1)
                break

        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        ss_path = str(_screenshots_dir() / f"simulador_{ts}.png")
        page.screenshot(path=ss_path, full_page=True)

        return {
            "status": "ok",
            "resumo": f"Simulador de Pensao de Invalidez aberto. Preenche a data pretendida e segue os passos do formulario.",
            "url": page.url,
            "screenshot": ss_path,
        }
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir simulador: {e}"}


# ---------------------------------------------------------------------------
# Tool 15 — ler_pedidos_eclic (lista + detalhe dos pedidos e-Clic, determinístico)
# ---------------------------------------------------------------------------
def ler_pedidos_eclic(user_id: str = "default", so_por_responder: bool = False,
                      abrir_detalhe: bool = True, limite: int = 15) -> dict:
    """
    Lê os pedidos e-Clic da Segurança Social Direta de forma DETERMINÍSTICA
    (sem depender da visão do modelo).

    Site (SPA PrimeVue, mapeado 09/09/2026):
    - Lista em /ptss/gac/consultar-pedido — cada pedido é <div class="p-card">.
    - No rodapé há <a href="/ptss/gac/detalhe-pedido/{ID}" id="...-link-detalhe-{ID}">
      ({ID} = id interno do pedido, ex.: 10166782).
    - O detalhe (/ptss/gac/detalhe-pedido/{ID}) tem Assunto, Motivo, Estado,
      Data de registo, Descrição e um Histórico com cada Mensagem, além dos
      botões "Cancelar pedido" e "Enviar mensagem".

    Devolve por pedido: numero, id, estado, evento_vida, assunto, motivo,
    canal, e (se abrir_detalhe) data_registo, numero_processo, descricao e
    historico [{data_hora, mensagem}]. so_por_responder filtra estados que
    aguardam ação.
    """
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}
    try:
        page.goto(f"{_BASE_URL}/ptss/gac/consultar-pedido", timeout=25000,
                  wait_until="domcontentloaded")
        _fechar_cookies_banner(page)
        try:
            page.wait_for_selector("a[id*='link-detalhe-']", timeout=20000)
        except Exception:
            pass
        time.sleep(1.5)

        cards = page.eval_on_selector_all(
            "div.p-card",
            r"""els => els.map(card => {
              const link = card.querySelector("a[href*='/gac/detalhe-pedido/']");
              if (!link) return null;
              const href = link.getAttribute('href') || '';
              const id = (href.match(/detalhe-pedido\/(\d+)/) || [])[1] || '';
              const g = (lbl) => {
                const ps = [...card.querySelectorAll('p.p-label')];
                const m = ps.find(p => p.textContent.trim().toLowerCase().startsWith(lbl));
                return m && m.nextElementSibling ? m.nextElementSibling.textContent.trim() : '';
              };
              const titulo = (card.querySelector('h4') || {}).textContent || '';
              const estado = (card.querySelector('.p-tag-value') || {}).textContent || '';
              return {
                numero: titulo.replace('Pedido', '').trim(),
                id, href, estado: estado.trim(),
                evento_vida: g('evento'), assunto: g('assunto'),
                motivo: g('motivo'), canal: g('canal'),
              };
            }).filter(Boolean)""",
        )

        ESTADOS_ABERTOS = ("em análise", "em analise", "aguarda", "pendente",
                           "por responder", "em curso")
        if so_por_responder:
            cards = [c for c in cards
                     if any(e in c["estado"].lower() for e in ESTADOS_ABERTOS)]
        cards = cards[:limite]

        if abrir_detalhe:
            for c in cards:
                if not c["id"]:
                    continue
                try:
                    page.goto(f"{_BASE_URL}/ptss/gac/detalhe-pedido/{c['id']}",
                              timeout=25000, wait_until="domcontentloaded")
                    time.sleep(2)
                    det = page.evaluate(
                        r"""() => {
                          const txt = document.body.innerText;
                          const grab = (label) => {
                            const re = new RegExp(label + "\\s*\\n+([\\s\\S]*?)(?:\\n\\n|$)");
                            const m = txt.match(re); return m ? m[1].trim() : '';
                          };
                          const hist = [];
                          const parts = txt.split(/Data \/ Hora/).slice(1);
                          for (const p of parts) {
                            const dh = (p.match(/([0-9]{4}-[0-9]{2}-[0-9]{2} \/ [0-9]{2}:[0-9]{2})/) || [])[1] || '';
                            const mi = p.indexOf('Mensagem');
                            let msg = mi >= 0 ? p.slice(mi + 8).trim() : '';
                            msg = msg.split(/\nA sua opinião|\nPartilhar opinião|\nQuem Somos/)[0].trim();
                            if (dh || msg) hist.push({data_hora: dh, mensagem: msg.slice(0, 4000)});
                          }
                          return {
                            data_registo: grab('Data de registo'),
                            numero_processo: grab('Número de processo'),
                            descricao: grab('Descrição').split('\nCancelar pedido')[0].trim().slice(0, 6000),
                            historico: hist,
                          };
                        }"""
                    )
                    c.update(det)
                except Exception as e:
                    c["erro_detalhe"] = str(e)[:200]

        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])

        abertos = [c["numero"] for c in cards
                   if any(e in c["estado"].lower() for e in ESTADOS_ABERTOS)]
        return {
            "status": "ok",
            "resumo": (f"{len(cards)} pedido(s) e-Clic. "
                       f"Por responder/em análise: {', '.join(abertos) or 'nenhum'}."),
            "pedidos": cards,
        }
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao ler pedidos e-Clic: {e}"}


# ---------------------------------------------------------------------------
# Tool 16 — responder_pedido_eclic (ESCREVE — confirmação humana por chamada)
# ---------------------------------------------------------------------------
def responder_pedido_eclic(pedido_id: str, texto: str, confirmar: bool = False,
                           user_id: str = "default") -> dict:
    """
    Envia uma mensagem num pedido e-Clic existente
    (/ptss/gac/detalhe-pedido/{pedido_id} -> "Enviar mensagem").

    SUBMETE ALGO PERMANENTE NUM PORTAL DO ESTADO — ver docs/REGRAS_SEGURANCA.md:
    - confirmar=False (default): NÃO envia; devolve pré-visualização para
      revisão humana.
    - só envia com confirmar=True explícito na chamada. Nunca encadear a
      confirmação na mesma sequência automática.
    """
    texto = (texto or "").strip()
    if not texto:
        return {"status": "erro", "resumo": "Texto da mensagem vazio."}
    if not confirmar:
        return {
            "status": "confirmacao_necessaria",
            "resumo": ("Pré-visualização — nada foi enviado. Para enviar, "
                       "voltar a chamar com confirmar=True."),
            "pedido_id": pedido_id, "texto": texto,
        }
    try:
        page = _garantir_sessao(user_id)
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao abrir sessão: {e}"}
    try:
        page.goto(f"{_BASE_URL}/ptss/gac/detalhe-pedido/{pedido_id}",
                  timeout=25000, wait_until="domcontentloaded")
        _fechar_cookies_banner(page)
        time.sleep(2)
        page.get_by_role("button", name="Enviar mensagem").first.click(timeout=8000)
        time.sleep(2)
        ta = page.locator("textarea").first
        ta.wait_for(timeout=8000)
        ta.fill(texto)
        time.sleep(1)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        antes = str(_screenshots_dir() / f"eclic_resposta_{pedido_id}_{ts}.png")
        page.screenshot(path=antes, full_page=True)
        for nome in ("Enviar", "Submeter", "Confirmar"):
            try:
                page.get_by_role("button", name=nome).last.click(timeout=4000)
                break
            except Exception:
                continue
        time.sleep(3)
        depois = str(_screenshots_dir() / f"eclic_resposta_{pedido_id}_{ts}_pos.png")
        page.screenshot(path=depois, full_page=True)
        if _session(user_id).get("context"):
            _guardar_cookies(user_id, _session(user_id)["context"])
        return {
            "status": "ok",
            "resumo": f"Mensagem enviada no pedido e-Clic {pedido_id}.",
            "screenshot_antes": antes, "screenshot_depois": depois,
        }
    except Exception as e:
        return {"status": "erro", "resumo": f"Erro ao enviar mensagem no e-Clic: {e}"}


# ---------------------------------------------------------------------------
# Exportações
# ---------------------------------------------------------------------------
# Identificador do módulo para o sistema de módulos à escolha do server.py
# (ver notas privadas) — usado para verificar se o utilizador
# tem este módulo ativo antes de deixar chamar qualquer tool daqui.
MODULO_ID = "seguranca_social"

BROWSER_TOOLS: list[dict] = [
    {"type": "function", "function": {
        "name": "abrir_portal_seguranca_social",
        "description": (
            "Abre o portal da Segurança Social com sessão persistente. "
            "Cookies guardados em disco — não pede login se sessão ainda for válida. "
            "USAR APENAS para abrir/navegar sem necessidade de LER dados. "
            "NUNCA usar quando o utilizador quer VER, CONSULTAR ou SABER dados — usar ler_pagina_ss em vez disso. "
            "Destinos disponíveis: home, pagamentos, dividas, conta_corrente, simuladores, simulador_pensao, "
            "menu_trabalho, remuneracoes, carreira_contributiva, consultar_carreira, desemprego, "
            "doenca, reforma, pensoes, familia, maternidade_paternidade, gravidez, "
            "acao_social, perfil, dados_pessoais, atividade, ajuda, momento_filhos, momento_reforma."
        ),
        "parameters": {"type": "object", "properties": {
            "destino": {
                "type": "string",
                "enum": list(_DESTINOS_URL.keys()),
                "description": "Secção a abrir no portal SS.",
            },
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "mapear_jsf_em_menu",
        "description": (
            "Descobre os URLs JSF reais dentro de menus do portal SS (pssd React). "
            "Clica em cada card/opção e regista para onde vai. "
            "Usar quando uma secção como abono de família, remunerações, desemprego, doença "
            "está a abrir página em branco ou menu sem dados — esta tool descobre o URL real. "
            "Guarda resultados em data/ss_jsf_descobertos.json."
        ),
        "parameters": {"type": "object", "properties": {
            "urls_menu": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Lista de paths de menu a explorar. Ex: ['/ptss/pssd/menu/familia/abono-familia']. Se omitido explora os menus principais.",
            },
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "mapear_portal_seguranca_social",
        "description": (
            "Explora TODAS as secções do portal SS e regista URLs reais + screenshots. "
            "Usar após login para criar/actualizar o mapa. Guarda em data/ss_url_map.json."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
    {"type": "function", "function": {
        "name": "obter_declaracao_contributiva",
        "description": (
            "Obtém a declaração de situação contributiva em PDF e guarda em data/documentos/SS/. "
            "Usar SEMPRE que o utilizador pede 'declaração contributiva', 'pede declaração em PDF', "
            "'guarda a declaração da SS', 'declaração de não dívida'. "
            "Fluxo determinístico — não usa loop de visão. Mais fiável que navegar_e_ler para este caso."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
    {"type": "function", "function": {
        "name": "obter_nota_remuneracoes",
        "description": (
            "Obtém a nota de remunerações (declaração de rendimentos/salários) em PDF e guarda em data/documentos/SS/. "
            "Usar quando o utilizador pede 'nota de remunerações', 'declaração de salários', "
            "'declaração de rendimentos', 'comprovativos de descontos', 'declaração para o banco', "
            "'quanto ganhei', 'rendimentos para IRS'. "
            "Fluxo determinístico — navega directamente para a secção de remunerações."
        ),
        "parameters": {"type": "object", "properties": {
            "ano": {"type": "string", "description": "Ano pretendido, ex: '2025'. Opcional."},
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "processar_mensagens_ss",
        "description": (
            "Lê as mensagens novas da caixa de correio da Segurança Social Direta, guarda o "
            "conteúdo de cada uma na memória da Diane (para o utilizador ler mais tarde) e ARQUIVA-as "
            "no portal automaticamente a seguir, para o número vermelho de notificações desaparecer. "
            "Usar SEMPRE que o utilizador pedir para 'ver as mensagens da Segurança Social', 'ler as "
            "notificações', 'limpar a bolinha vermelha das mensagens', ou como parte do resumo "
            "diário. Ação irreversível pelo portal (arquivar não é apagar, mas muda o estado) — "
            "só usar quando pedido ou no contexto do resumo diário automático."
        ),
        "parameters": {"type": "object", "properties": {
            "max_mensagens": {"type": "integer", "description": "Número máximo de mensagens a processar de uma vez. Default 10."},
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "posicao_atual_ss",
        "description": (
            "Tool a usar por omissão para QUALQUER pergunta sobre dinheiro na Segurança Social: "
            "'tenho dívidas?', 'o que tenho a pagar este mês?', 'quanto devo?', 'o que vou receber?', "
            "'contas do mês', 'situação financeira na SS'. Lê a página 'Posição atual' com os 4 grupos "
            "abertos (a pagar — inclui dívida em execução fiscal —, a receber, a devolver, planos/acordos) "
            "e junta o detalhe dos planos de execução fiscal (prestação do mês por pagar, pagas/total). "
            "Uma só chamada responde a pagar E a receber. Grupos com estado NAO_LIDO não são zero."
        ),
        "parameters": {"type": "object", "properties": {
            "incluir_detalhe_planos": {"type": "boolean", "description": "Juntar o detalhe dos planos de execução fiscal (defeito: true)."},
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "planos_por_processo_ss",
        "description": (
            "Guarda os números dos processos de execução fiscal da Segurança Social (os que encontrar "
            "no portal e os que o utilizador indicar) e pesquisa os planos prestacionais de CADA processo "
            "individualmente, com todos os estados (a decorrer, inativos, indeferidos). Usar quando o "
            "utilizador perguntar pelos processos de execução fiscal, pelos planos de um processo, ou der "
            "números de processo (16 dígitos) de cartas/citações para pesquisar."
        ),
        "parameters": {"type": "object", "properties": {
            "numeros_processo": {"type": "array", "items": {"type": "string"},
                                 "description": "Números de processo (16 dígitos) a juntar aos guardados (opcional)."},
            "incluir_detalhe": {"type": "boolean",
                                "description": "Abrir o detalhe de cada plano e listar as prestações (pagas, por pagar, em incumprimento). Usar para perguntas como 'porque é que o plano ficou inativo?'. Mais lento."},
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "referencias_mes_ss",
        "description": (
            "Referências de pagamento do mês na Segurança Social (Multibanco: entidade, referência, valor, "
            "data limite) das prestações dos planos: execução fiscal (só leitura) e, com "
            "criar_referencia_fundo=true, cria a referência Multibanco da prestação mensal do Fundo de "
            "Garantia (não paga nada). Antes de criar, ver se já há referências deste mês em "
            "ler_perfil(secao='referencias_pagamento_ss'). NUNCA paga nem pede a totalidade."
        ),
        "parameters": {"type": "object", "properties": {
            "criar_referencia_fundo": {"type": "boolean", "description": "Criar a referência Multibanco dos valores fora da execução fiscal (defeito: false)."},
            "repetir_para_comparar": {"type": "boolean", "description": "Pedir a referência do Fundo duas vezes para ver se muda (só para testar)."},
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "consultar_planos_prestacionais",
        "description": (
            "Consulta os planos de pagamento em prestações de dívidas em execução fiscal na "
            "Segurança Social (ex.: dívida ao Fundo de Garantia de Alimentos Devidos a Menores, "
            "paga mensalmente em prestações desde o Covid). Devolve para cada plano: início/fim, "
            "quantas prestações já foram pagas e quantas faltam, estado, e histórico de "
            "pagamentos. Usar quando o utilizador perguntar 'quanto falta pagar', 'quantas prestações "
            "faltam', 'quando acaba esta dívida', 'plano de pagamento à Segurança Social'."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
    {"type": "function", "function": {
        "name": "listar_atalhos_ss",
        "description": (
            "Abre a página inicial da Segurança Social Direta e devolve todos os atalhos e itens "
            "de menu com rótulo humano e href atual (ex: 'Consultar e alterar conta bancária' -> "
            "/ptss/ci/gestao-bancaria). USAR PRIMEIRO para descobrir para onde ir: a SS não tem "
            "pesquisa global. Depois abrir o href escolhido com ler_pagina_ss ou navegar_e_ler. "
            "Resistente a mudanças de URL do site — o href novo vem sob o mesmo rótulo."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
    {"type": "function", "function": {
        "name": "ler_pagina_ss",
        "description": (
            "Navega para uma secção do portal SS e LÊ o conteúdo com visão. Usar SEMPRE que se quer saber dados reais do portal. "
            "MAPEAMENTO de destinos por tipo de pergunta: "
            "DÍVIDAS / o que tenho a pagar / quanto devo / a receber / contas do mês / situação financeira SS → NÃO usar "
            "esta tool: usar posicao_atual_ss (lê tudo de uma vez, com os valores reais). "
            "notificacoes_atraso só cobre CONTRIBUIÇÕES em atraso (empregadores/independentes) — 'Não existem resultados' lá "
            "NÃO quer dizer que não há dívidas (não mostra execuções fiscais nem planos). "
            "pagamentos_concretos/valores_pagar são só menus, sem valores. "
            "IMPORTANTE — NÃO CONFUNDIR: 'situação contributiva' é um conceito DIFERENTE de 'situação financeira'. "
            "'Situação contributiva' refere-se exclusivamente à declaração oficial de descontos/contribuições em dia perante "
            "a SS (usada para concursos, empréstimos, contratos) — NUNCA envolve pagamentos_concretos nem valores_receber. "
            "dívidas à SEGURANÇA SOCIAL (ex: Fundo de Garantia de Alimentos Devidos a Menores) → dividas_execucao; "
            "ATENÇÃO — esta tool é só para o portal da Segurança Social. Dívidas ou execuções fiscais nas "
            "FINANÇAS/Autoridade Tributária (IRS, IVA, IMI, penhoras fiscais) NUNCA usam esta tool — "
            "usar pesquisar_financas/ler_pagina_financas em vez disso. "
            "situação contributiva/declaração de situação contributiva/declaração de não dívida/certidão de dívida → situacao_contributiva (chamada ÚNICA, não é 'situação financeira'); "
            "valores a receber/subsídios/prestações pendentes/o que tenho a receber → valores_receber; "
            "retenções → retencoes; "
            "planos de pagamento → planos_prestacoes; "
            "carreira contributiva/anos de descontos → carreira_contributiva; "
            "desemprego/subsídio desemprego → subsidio_desemprego; "
            "doença/baixa médica → subsidio_doenca; "
            "reforma/pensão/quando me reformo → reforma; "
            "simular pensão/reforma → simulador_pensoes; simular prestações sociais/o que tenho direito → simular_prestacoes_sociais; simular desemprego → simular_desemprego; simular doença → simular_doenca; simular abono família → simular_abono_familia; simular parentalidade → simular_parentalidade; simular certificados reforma → simular_certificados_reforma; "
            "dados pessoais → dados_pessoais; "
            "conta bancária → conta_bancaria; "
            "histórico de pagamentos/quanto recebi/valores recebidos/recibo de pagamento → historico_recebimentos "
            "(dá o valor REAL pago, data e estado — usar em vez de ler a 'Situação atual' de uma prestação, "
            "que só dá uma componente do cálculo, não o total recebido); "
            "quando é pago/dia do pagamento/calendário de pagamentos → calendario_pagamentos "
            "(calendário nacional genérico por categoria, não personalizado); "
            "mensagens → mensagens; "
            "remunerações/salários/rendimentos/declaração de rendimentos → remuneracoes; "
            "abono de família/abono/filhos/prestação familiar → abono_familia; "
            "prova escolar/provas registadas/provas por registar/comprovativo escolar para abono ou bolsa → prova_escolar "
            "(caminho real: Família > Desenvolvimento de crianças e jovens > Prova Escolar); "
            "recibo de pensão/recibos pensão/valor da pensão → recibos_pensao; "
            "pensão velhice/reforma velhice/consultar pensão velhice → pensao_velhice; "
            "pensão invalidez/consultar pensão invalidez → pensao_invalidez. "
            "NUNCA usar destino de menu geral quando existe submenu específico. "
            "comprovativos/histórico pagamentos → comprovativos_pagamento; plano prestacional/acordo pagamento → plano_prestacional."
        ),
        "parameters": {"type": "object", "properties": {
            "destino": {
                "type": "string",
                "enum": list(_DESTINOS_URL.keys()),
                "description": "Secção a abrir e ler. Opcional — se omitido lê a página actual.",
            },
            "pergunta": {
                "type": "string",
                "description": "Pergunta específica sobre o conteúdo da página.",
            },
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "navegar_e_ler",
        "description": (
            "Navega num portal web usando visão — como um humano. "
            "Tira screenshot, decide que link/botão clicar (incluindo botões de formulário), clica, repete até encontrar os dados. "
            "USAR OBRIGATORIAMENTE quando o pedido envolve: pedir PDF, obter declaração, descarregar documento, "
            "clicar botão 'Obter nova declaração', 'Ver declaração', 'Emitir PDF', 'Confirmar', ou qualquer acção "
            "que exija clicar botões no portal SS. "
            "Para declaração contributiva: url_inicial='/ptss/ascd/pesquisa-entidade', objectivo='clicar Obter nova declaração e depois Ver declaração para guardar o PDF'. "
            "Funciona em qualquer site sem mapeamento prévio. "
        ),
        "parameters": {"type": "object", "properties": {
            "objectivo": {"type": "string", "description": "O que procurar em linguagem natural."},
            "url_inicial": {"type": "string", "description": "URL ou path onde começar. Opcional."},
            "max_passos": {"type": "integer", "description": "Máximo de cliques (default 5)."},
        }, "required": ["objectivo"]},
    }},
    {"type": "function", "function": {
        "name": "fechar_portal_seguranca_social",
        "description": "Fecha o browser do portal SS, guarda cookies e termina a sessão.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},


    {"type": "function", "function": {
        "name": "simular_pensao_invalidez",
        "description": (
            "Abre o simulador de Pensão de Invalidez na Segurança Social Direta. "
            "Usar APENAS quando o utilizador pede EXPLICITAMENTE pensão de invalidez. "
            "NAO usar para prestações sociais genéricas, doença, desemprego ou abono de família."
        ),
        "parameters": {"type": "object", "properties": {
            "tipo": {"type": "string", "enum": ["absoluta", "relativa"], "description": "Tipo de invalidez."},
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "guia_sns24",
        "description": "Guia passo-a-passo para aceder ao SNS24 e descarregar Notas de Alta.",
        "parameters": {"type": "object", "properties": {
            "tipo_episodio": {"type": "string", "description": "Tipo de episódio a filtrar (opcional)."},
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "ler_pedidos_eclic",
        "description": (
            "Lê os pedidos e-Clic da Segurança Social Direta (lista + detalhe de cada um), "
            "de forma determinística. Devolve numero, id, estado, assunto, motivo e, por "
            "omissão, também a descrição e o histórico de mensagens de cada pedido. "
            "Usar para acompanhar reclamações/pedidos de esclarecimento à Segurança Social, "
            "ver se já houve resposta, ou ler o que foi submetido num pedido."
        ),
        "parameters": {"type": "object", "properties": {
            "so_por_responder": {"type": "boolean", "description": "Se true, só os que aguardam ação (Em Análise, Aguarda resposta, Pendente)."},
            "abrir_detalhe": {"type": "boolean", "description": "Se true (default), abre o detalhe de cada pedido e lê descrição + histórico."},
            "limite": {"type": "integer", "description": "Máximo de pedidos a ler (default 15)."},
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "responder_pedido_eclic",
        "description": (
            "Envia uma mensagem/resposta num pedido e-Clic existente da Segurança Social. "
            "AÇÃO QUE SUBMETE ALGO PERMANENTE: com confirmar=False (default) NÃO envia, só "
            "devolve pré-visualização; só envia com confirmar=True explícito na chamada."
        ),
        "parameters": {"type": "object", "properties": {
            "pedido_id": {"type": "string", "description": "Id interno do pedido (ver 'id' em ler_pedidos_eclic)."},
            "texto": {"type": "string", "description": "Texto da mensagem a enviar."},
            "confirmar": {"type": "boolean", "description": "Tem de ser true para enviar mesmo. Nunca encadear com a pré-visualização."},
        }, "required": ["pedido_id", "texto"]},
    }},
]

def _na_thread_do_browser(fn):
    """Envolve fn para correr sempre na thread dedicada do Playwright."""
    def _wrapped(*args, **kwargs):
        return executar_no_browser_thread(fn, *args, **kwargs)
    _wrapped.__name__ = getattr(fn, "__name__", "fn")
    return _wrapped


BROWSER_REGISTRY: dict[str, object] = {
    nome: _na_thread_do_browser(fn)
    for nome, fn in {
        "abrir_portal_seguranca_social": abrir_portal_seguranca_social,
        "mapear_jsf_em_menu": mapear_jsf_em_menu,
        "mapear_portal_seguranca_social": mapear_portal_seguranca_social,
        "obter_declaracao_contributiva": obter_declaracao_contributiva,
        "obter_nota_remuneracoes": obter_nota_remuneracoes,
        "processar_mensagens_ss": processar_mensagens_ss,
        "consultar_planos_prestacionais": consultar_planos_prestacionais,
        "posicao_atual_ss": posicao_atual_ss,
        "planos_por_processo_ss": planos_por_processo_ss,
        "referencias_mes_ss": referencias_mes_ss,
        "listar_atalhos_ss": listar_atalhos_ss,
        "ler_pagina_ss": ler_pagina_ss,
        "ler_pedidos_eclic": ler_pedidos_eclic,
        "responder_pedido_eclic": responder_pedido_eclic,
        "navegar_e_ler": navegar_e_ler,
        "fechar_portal_seguranca_social": fechar_portal_seguranca_social,
        "simular_pensao_invalidez": simular_pensao_invalidez,
        "guia_sns24": guia_sns24,
    }.items()
}
