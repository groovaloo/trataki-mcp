"""
Módulo "treino" — Fase 2 do plano de melhoria do modelo (13/11/2026).

Os agentes de visão gravam cada passo em data/treino/<portal>.jsonl (ver
visao_guard.py). Este módulo deixa o utilizador (por voz, através da Diane) rever
esses passos e dizer se a decisão do modelo estava certa — e, se não estava,
qual era a certa. As etiquetas ficam em data/treino/rotulos.json (os .jsonl
nunca são reescritos). Depois, scripts/exportar_treino.py junta os passos
bons/corrigidos no formato de fine-tuning da OpenAI (Fase 3).

Sem browser, sem rede: só lê e escreve ficheiros locais.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

MODULO_ID = "treino"

# Quantos exemplos bons/corrigidos por portal antes de valer a pena treinar.
META_POR_PORTAL = 50


def _dir() -> Path:
    d = Path(__file__).resolve().parent.parent.parent / "data" / "treino"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _rotulos_path() -> Path:
    return _dir() / "rotulos.json"


def carregar_rotulos() -> dict:
    p = _rotulos_path()
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except Exception:
        return {}


def _guardar_rotulos(r: dict) -> None:
    p = _rotulos_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def carregar_passos(portal: str | None = None) -> list[dict]:
    """Todos os passos de navegação gravados (não inclui os resumos do SNS24).
    Registos antigos sem id/execucao recebem uns determinísticos."""
    passos: list[dict] = []
    for f in sorted(_dir().glob("*.jsonl")):
        if portal and f.stem != portal:
            continue
        execucao_atual = None
        for linha in f.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(linha)
            except Exception:
                continue
            if "funcao" in r:          # resumos de leitura (SNS24), não navegação
                continue
            if "id" not in r:
                r["id"] = hashlib.sha1(f"{f.stem}{r.get('ts')}{r.get('passo')}".encode()).hexdigest()[:10]
            if "execucao" not in r:
                if r.get("passo") == 1 or execucao_atual is None:
                    execucao_atual = "old" + r["id"][:5]
                r["execucao"] = execucao_atual
            passos.append(r)
    return passos


def estado_automatico(passos: list[dict]) -> dict[str, str]:
    """Etiqueta provisória por passo, sem humano:
    - "auto_bom": execução terminou em "ler" (chegou aos dados) sem invenções;
    - "por_rever": todo o resto (falhou, desistiu, inventou, ficou a meio)."""
    por_exec: dict[str, list[dict]] = {}
    for p in passos:
        por_exec.setdefault(p["execucao"], []).append(p)
    estado = {}
    for lista in por_exec.values():
        ultimo = (lista[-1].get("decisao") or {}).get("accao")
        limpa = all(not p.get("rejeitada") for p in lista)
        for p in lista:
            estado[p["id"]] = "auto_bom" if (ultimo == "ler" and limpa) else "por_rever"
    return estado


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------
def estado_treino(user_id: str = "default") -> dict:
    """Quantos passos há por portal e quantos já servem para treino."""
    passos = carregar_passos()
    rot = carregar_rotulos()
    auto = estado_automatico(passos)
    porta: dict[str, dict] = {}
    for p in passos:
        c = porta.setdefault(p["portal"], {"total": 0, "certos": 0, "corrigidos": 0,
                                           "errados_sem_correcao": 0, "auto_bons": 0, "por_rever": 0})
        c["total"] += 1
        r = rot.get(p["id"])
        if r:
            if r.get("correto"):
                c["certos"] += 1
            elif r.get("decisao_correta"):
                c["corrigidos"] += 1
            else:
                c["errados_sem_correcao"] += 1
        elif auto[p["id"]] == "auto_bom":
            c["auto_bons"] += 1
        else:
            c["por_rever"] += 1
    for c in porta.values():
        c["uteis_para_treino"] = c["certos"] + c["corrigidos"] + c["auto_bons"]
        c["falta_para_meta"] = max(0, META_POR_PORTAL - c["uteis_para_treino"])
    return {"status": "ok", "meta_por_portal": META_POR_PORTAL, "portais": porta,
            "resumo": "; ".join(f"{k}: {v['uteis_para_treino']} úteis de {v['total']}, "
                                f"{v['por_rever']} por rever" for k, v in porta.items())}


def rever_passos_treino(portal: str = None, limite: int = 5, user_id: str = "default") -> dict:
    """Devolve os passos mais recentes que ainda precisam de revisão humana
    (execuções que falharam ou inventaram, e ainda sem etiqueta)."""
    passos = carregar_passos(portal)
    rot = carregar_rotulos()
    auto = estado_automatico(passos)
    pendentes = [p for p in passos if p["id"] not in rot and auto[p["id"]] == "por_rever"]
    pendentes = pendentes[-int(limite):]
    return {
        "status": "ok",
        "total_por_rever": len([p for p in passos if p["id"] not in rot and auto[p["id"]] == "por_rever"]),
        "passos": [{
            "id": p["id"], "portal": p["portal"], "objectivo": p.get("objectivo"),
            "passo": p.get("passo"), "url": p.get("url"),
            "decisao_do_modelo": p.get("decisao"), "inventou_antes": p.get("rejeitada"),
            "historico": (p.get("historico") or [])[-3:],
            "elementos_no_ecra": (p.get("elementos") or [])[:30],
            "screenshot": p.get("screenshot"),
        } for p in pendentes],
        "como_corrigir": ("Para cada passo: rotular_passo_treino(id, correto=true) se a decisão "
                          "estava certa; senão correto=false com accao_correta (clicar/scroll/"
                          "ler/desistir/...) e texto_correto (o botão/link certo)."),
    }


def rotular_passo_treino(id: str, correto: bool, accao_correta: str = None,
                         texto_correto: str = None, nota: str = None,
                         user_id: str = "default") -> dict:
    """Marca um passo como certo ou errado (com a decisão certa)."""
    passos = {p["id"]: p for p in carregar_passos()}
    if id not in passos:
        return {"status": "erro", "resumo": f"Não encontrei o passo '{id}'."}
    p = passos[id]
    decisao_correta = None
    if not correto and accao_correta:
        decisao_correta = {"accao": accao_correta, "motivo": nota or "correção humana"}
        if texto_correto:
            decisao_correta["texto"] = texto_correto
            elementos = p.get("elementos") or []
            if elementos and texto_correto not in elementos:
                from diane.tools import visao_guard as _vg
                if _vg.validar({"accao": "clicar", "texto": texto_correto}, elementos):
                    return {"status": "erro",
                            "resumo": f"'{texto_correto}' não estava no ecrã nesse passo.",
                            "elementos_no_ecra": elementos[:40]}
                decisao_correta = _vg.corrigir_texto(decisao_correta, elementos)
    rot = carregar_rotulos()
    rot[id] = {"correto": bool(correto), "decisao_correta": decisao_correta, "nota": nota,
               "ts": datetime.now().isoformat(timespec="seconds")}
    _guardar_rotulos(rot)
    return {"status": "ok", "resumo": f"Passo {id} marcado como {'certo' if correto else 'errado'}"
            + (f"; certo seria {decisao_correta}" if decisao_correta else "") + "."}


TREINO_TOOLS = [
    {"type": "function", "function": {
        "name": "estado_treino",
        "description": ("Mostra quantos passos dos agentes de visão (Segurança Social, Finanças, "
                        "gov.pt, Via Verde, SNS24) já estão gravados para treinar o modelo, "
                        "quantos servem e quantos faltam rever."),
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "rever_passos_treino",
        "description": ("Lista passos gravados dos agentes de visão que correram mal ou ficaram "
                        "a meio e precisam que o utilizador diga qual era a decisão certa."),
        "parameters": {"type": "object", "properties": {
            "portal": {"type": "string", "description": "seguranca_social, financas, govpt, viaverde ou sns24 (opcional)."},
            "limite": {"type": "integer", "description": "Quantos passos devolver (defeito 5)."}}}}},
    {"type": "function", "function": {
        "name": "rotular_passo_treino",
        "description": ("Marca um passo gravado como certo ou errado. Se errado, indica a acção "
                        "certa (clicar, scroll, ler, desistir...) e, para clicar, o texto exacto "
                        "do botão/link que devia ter sido escolhido."),
        "parameters": {"type": "object", "properties": {
            "id": {"type": "string"},
            "correto": {"type": "boolean"},
            "accao_correta": {"type": "string"},
            "texto_correto": {"type": "string"},
            "nota": {"type": "string"}},
            "required": ["id", "correto"]}}},
]

TREINO_REGISTRY = {
    "estado_treino": estado_treino,
    "rever_passos_treino": rever_passos_treino,
    "rotular_passo_treino": rotular_passo_treino,
}
