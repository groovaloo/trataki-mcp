#!/usr/bin/env python3
"""
Mantém as sessões dos portais autenticados "quentes" ao longo do dia,
chamando periodicamente uma ação de leitura leve e sem efeitos
colaterais em cada um, para renovar a sessão antes que expire sozinha.

Corre em segundo plano (headless=true, sem janela visível), independente
de qualquer conversa aberta — pensado para ser lançado com nohup/disown e
sobreviver ao fecho do terminal.

Intervalo de 15 min é um ponto de partida conservador, não um valor
confirmado — não há documentação sobre o tempo real de expiração da
sessão nestes portais. Se alguma chamada precisar de novo login, fica
registado no log; isso é sinal para descer o intervalo.
"""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime

os.environ["TRATAKI_HEADLESS"] = "true"

TRATAKI_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, TRATAKI_DIR)
os.chdir(TRATAKI_DIR)

# Carrega TRATAKI_MASTER_KEY do .env do próprio Trataki, se não vier do ambiente.
if "TRATAKI_MASTER_KEY" not in os.environ:
    env_path = os.path.join(TRATAKI_DIR, ".env")
    if os.path.exists(env_path):
        with open(env_path) as f:
            for linha in f:
                if linha.startswith("TRATAKI_MASTER_KEY="):
                    os.environ["TRATAKI_MASTER_KEY"] = linha.strip().split("=", 1)[1]

INTERVALO_S = 15 * 60
LOG_PATH = os.path.join(TRATAKI_DIR, "data", "manter_sessoes_vivas.log")
USER_ID = "default"


def _log(msg: str) -> None:
    linha = f"[{datetime.now().strftime('%d/%m/%Y %H:%M:%S')}] {msg}"
    print(linha, flush=True)
    with open(LOG_PATH, "a") as f:
        f.write(linha + "\n")


def _ping_seguranca_social() -> None:
    from diane.tools.browser_tools import executar_no_browser_thread, abrir_portal_seguranca_social

    r = executar_no_browser_thread(abrir_portal_seguranca_social, destino="home", user_id=USER_ID)
    status = r.get("status") if isinstance(r, dict) else r
    _log(f"SS  → {status} | {r.get('resumo', '') if isinstance(r, dict) else r}")


def _ping_financas() -> None:
    # Usa a thread dedicada PRÓPRIA das Finanças (financas_tools.py define
    # a sua, não partilha com a SS — ver ARQUITETURA.md, corrigido 06/08/2026).
    from diane.tools.financas_tools import executar_no_browser_thread, ler_alertas_financas

    r = executar_no_browser_thread(ler_alertas_financas, user_id=USER_ID)
    status = r.get("status") if isinstance(r, dict) else r
    _log(f"FIN → {status} | {r.get('resumo', '') if isinstance(r, dict) else r}")


def _ping_iefp() -> None:
    from diane.tools.iefp_tools import executar_no_browser_thread, ler_pagina_iefp

    r = executar_no_browser_thread(ler_pagina_iefp, user_id=USER_ID)
    status = r.get("status") if isinstance(r, dict) else r
    _log(f"IEFP → {status} | {r.get('resumo', '') if isinstance(r, dict) else r}")


def _ping_govpt() -> None:
    from diane.tools.govpt_tools import executar_no_browser_thread, _garantir_sessao

    def _fazer():
        # Navega sempre para o URL exato — o estado da aba não sobrevive
        # entre processos, só o perfil persistente (ver notas privadas,
        # "Erro operacional repetido"). lae.digital.gov.pt tem SSO
        # próprio, separado do gov.pt principal — é essa sessão que
        # precisa de ser mantida quente, não a do domínio pai.
        page = _garantir_sessao(user_id=USER_ID, url_destino="https://lae.digital.gov.pt/reclamacao")
        return page.url

    url_final = executar_no_browser_thread(_fazer)
    _log(f"GOVPT → ok | {url_final}")


# Finanças fica desligado até o utilizador confirmar que autenticou lá a sério
# através do Trataki (nesta sessão só a pesquisa pública, sem login, foi
# testada). Ligar sem sessão autenticada faria o pedido cair no ecrã de
# login e ficar preso até 600s à espera de uma autenticação que nunca
# chega (headless, sem ninguém presente) — pior do que não pingar de todo.
FINANCAS_ATIVO = False
# IEFP e gov.pt: código pronto, mas desligados por segurança — testado
# 06/08/2026 e a sessão do IEFP já tinha expirado ~1h depois do login
# (mais curta do que a da SS, que dura horas). Um ping de 15 min pode não
# chegar a tempo, e cada tentativa falhada fica presa 10 min à espera de
# login impossível (headless). Ativar só depois de confirmar sessões
# frescas com um teste de timeout apertado.
IEFP_ATIVO = False
GOVPT_ATIVO = False


def main() -> None:
    _log(
        f"Arrancou. Intervalo: {INTERVALO_S // 60} min. Headless: {os.environ['TRATAKI_HEADLESS']}. "
        f"Finanças: {'ativo' if FINANCAS_ATIVO else 'desligado'}. "
        f"IEFP: {'ativo' if IEFP_ATIVO else 'desligado'}. "
        f"gov.pt: {'ativo' if GOVPT_ATIVO else 'desligado'}."
    )
    while True:
        try:
            _ping_seguranca_social()
        except Exception as exc:
            _log(f"SS  → ERRO: {exc}")
        if FINANCAS_ATIVO:
            try:
                _ping_financas()
            except Exception as exc:
                _log(f"FIN → ERRO: {exc}")
        if IEFP_ATIVO:
            try:
                _ping_iefp()
            except Exception as exc:
                _log(f"IEFP → ERRO: {exc}")
        if GOVPT_ATIVO:
            try:
                _ping_govpt()
            except Exception as exc:
                _log(f"GOVPT → ERRO: {exc}")
        time.sleep(INTERVALO_S)


if __name__ == "__main__":
    main()
