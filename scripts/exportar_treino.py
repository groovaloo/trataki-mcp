"""
Exporta os passos de navegação revistos para o formato de fine-tuning da
OpenAI (chat + imagem) — Fase 3 do plano de melhoria do modelo.

Entram:
  - passos marcados "certo" pelo utilizador (decisão do modelo);
  - passos marcados "errado" com correção (decisão certa do utilizador);
  - com --incluir-auto, passos de execuções que chegaram aos dados sem inventar.
Ficam de fora passos sem prompt gravado (anteriores a 13/11/2026) ou cujo
screenshot já não existe.

Uso:
  python scripts/exportar_treino.py                    # todos os portais
  python scripts/exportar_treino.py --portal sns24 --incluir-auto
  python scripts/exportar_treino.py --validacao 0.15   # separa 15% para avaliar

Não envia nada para a OpenAI: só escreve os ficheiros .jsonl em
data/treino/export/. O envio/treino é um passo à parte, com confirmação.
"""
from __future__ import annotations

import argparse
import base64
import json
import random
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from diane.tools import treino_tools as tt  # noqa: E402


def _exemplo(passo: dict, decisao: dict) -> dict | None:
    ss = Path(passo.get("screenshot") or "")
    if not passo.get("prompt") or not ss.is_file():
        return None
    img = base64.standard_b64encode(ss.read_bytes()).decode()
    return {"messages": [
        {"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img}", "detail": "high"}},
            {"type": "text", "text": passo["prompt"]},
        ]},
        {"role": "assistant", "content": json.dumps(decisao, ensure_ascii=False)},
    ]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--portal")
    ap.add_argument("--incluir-auto", action="store_true")
    ap.add_argument("--validacao", type=float, default=0.15)
    a = ap.parse_args()

    passos = tt.carregar_passos(a.portal)
    rot = tt.carregar_rotulos()
    auto = tt.estado_automatico(passos)
    exemplos, motivos = [], Counter()
    for p in passos:
        r = rot.get(p["id"])
        if r and r.get("correto"):
            dec = p.get("decisao")
        elif r and r.get("decisao_correta"):
            dec = r["decisao_correta"]
        elif not r and a.incluir_auto and auto[p["id"]] == "auto_bom":
            dec = p.get("decisao")
        else:
            motivos["sem etiqueta útil"] += 1
            continue
        ex = _exemplo(p, dec) if dec else None
        if ex is None:
            motivos["sem prompt ou screenshot"] += 1
            continue
        exemplos.append((p["portal"], ex))

    random.Random(42).shuffle(exemplos)
    n_val = int(len(exemplos) * a.validacao)
    out = tt._dir() / "export"
    out.mkdir(exist_ok=True)
    for nome, parte in (("validacao", exemplos[:n_val]), ("treino", exemplos[n_val:])):
        with open(out / f"{nome}.jsonl", "w", encoding="utf-8") as f:
            for _, ex in parte:
                f.write(json.dumps(ex, ensure_ascii=False) + "\n")
    print(f"Exemplos: {len(exemplos)} (treino {len(exemplos) - n_val}, validação {n_val}) "
          f"por portal {dict(Counter(p for p, _ in exemplos))}")
    print(f"De fora: {dict(motivos)}")
    print(f"Ficheiros em {out}")
    if len(exemplos) < 10:
        print("AVISO: a OpenAI exige pelo menos 10 exemplos; recomenda-se 50-100+ por portal.")


if __name__ == "__main__":
    main()
