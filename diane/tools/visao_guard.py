"""
Guarda-costas dos agentes de navegação por visão (Fase 1 do plano de melhoria
do modelo, 12/11/2026).

Os portais institucionais mudam muito — por isso a navegação é por VISÃO e não
por URLs/mapas guardados. Mas o gpt-4o-mini às vezes inventa textos de links
que não existem no ecrã. Este módulo:

1. extrai, AO VIVO, os elementos clicáveis visíveis da página atual (nunca de
   um mapa antigo — se o site mudar, a lista muda com ele);
2. valida a decisão do modelo contra essa lista: se ele escolher um texto que
   não está no ecrã, a decisão é rejeitada e o modelo tem uma segunda tentativa
   já a saber que errou;
3. regista cada passo em data/treino/<portal>.jsonl (screenshot, prompt,
   decisão, validação, resultado) — base para o fine-tuning da Fase 3.
"""
from __future__ import annotations

import json
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path

_JS_ELEMENTOS = """
() => {
  const sel = 'a, button, [role=button], [role=link], [role=menuitem], [role=tab], input[type=submit], input[type=button]';
  const out = [];
  const vh = window.innerHeight, vw = window.innerWidth;
  for (const e of document.querySelectorAll(sel)) {
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    if (r.bottom < 0 || r.top > vh || r.right < 0 || r.left > vw) continue;
    const st = getComputedStyle(e);
    if (st.visibility === 'hidden' || st.display === 'none' || st.opacity === '0') continue;
    let t = (e.innerText || e.value || e.getAttribute('aria-label') || e.title || '').trim().replace(/\\s+/g, ' ');
    if (!t || t.length > 120) continue;
    out.push(t);
  }
  return [...new Set(out)];
}
"""

# Acções que apontam para um elemento por texto e que por isso têm de ser validadas.
_ACCOES_COM_TEXTO = {"clicar", "submeter"}


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return " ".join(s.lower().split())


def elementos_visiveis(page, limite: int = 80) -> list[str]:
    """Textos dos elementos clicáveis visíveis no ecrã agora (lidos do DOM ao vivo)."""
    try:
        return page.evaluate(_JS_ELEMENTOS)[:limite]
    except Exception:
        return []


def bloco_prompt(elementos: list[str]) -> str:
    """Texto a juntar ao prompt do modelo de visão."""
    if not elementos:
        return ""
    lista = "\n".join(f"- {t}" for t in elementos)
    return f"""
ELEMENTOS CLICÁVEIS VISÍVEIS AGORA NO ECRÃ (lidos da página real, neste momento):
{lista}

REGRA: em "clicar" e "submeter", o campo "texto" TEM de ser um destes elementos
(copia o texto tal como está). Nunca inventes um link que não esteja na lista nem
no screenshot. Se o que procuras não está aqui, faz "scroll" ou "desistir" —
é melhor dizer que não encontraste do que adivinhar."""


# Proibidos em TODOS os portais, sempre (regra de segurança, 13/11/2026): pedir a
# totalidade, ou outro número de prestações, troca os documentos do mês e
# pode baralhar os planos. Só se lêem as referências da prestação do mês.
PROIBIDO_SEMPRE = ("pagar totalidade", "totalidade do plano", "escolher n.º prestações",
                   "escolher nº prestações", "escolher n.o prestações", "liquidar totalidade")


def e_proibido_sempre(texto: str) -> bool:
    t = _norm(texto)
    return any(_norm(p) in t for p in PROIBIDO_SEMPRE)


def validar(decisao: dict, elementos: list[str]) -> str | None:
    """Devolve None se a decisão é válida, ou uma mensagem de erro para o modelo."""
    accao = decisao.get("accao")
    if accao in _ACCOES_COM_TEXTO and e_proibido_sempre(decisao.get("texto", "")):
        return (f'"{decisao.get("texto")}" é PROIBIDO (regra de segurança): nunca pedir a totalidade nem '
                'outro número de prestações. Faz "ler" ou "desistir".')
    if accao not in _ACCOES_COM_TEXTO or not elementos:
        return None
    alvo = _norm(decisao.get("texto", ""))
    if not alvo:
        return f'A acção "{accao}" veio sem "texto".'
    for e in elementos:
        ne = _norm(e)
        if alvo == ne or alvo in ne or (len(ne) >= 4 and ne in alvo):
            return None
    return (f'O texto "{decisao.get("texto")}" NÃO existe no ecrã. '
            f'Escolhe um elemento da lista, faz "scroll", ou "desistir".')


def corrigir_texto(decisao: dict, elementos: list[str]) -> dict:
    """Substitui o texto do modelo pelo texto exacto do elemento correspondente."""
    if decisao.get("accao") in _ACCOES_COM_TEXTO:
        alvo = _norm(decisao.get("texto", ""))
        for e in elementos:
            if alvo == _norm(e):
                decisao["texto"] = e
                break
    return decisao


_EXECUCOES: dict = {}


def _id_execucao(portal: str, objectivo, passo) -> str:
    """Agrupa os passos de uma mesma execução do agente (passo 1 abre uma nova)."""
    chave = (portal, objectivo)
    if passo in (1, None) or chave not in _EXECUCOES:
        _EXECUCOES[chave] = uuid.uuid4().hex[:8]
    return _EXECUCOES[chave]


def registar_passo(data_dir: Path, portal: str, registo: dict) -> None:
    """Acrescenta um passo a data/treino/<portal>.jsonl. Nunca rebenta o agente."""
    try:
        d = Path(data_dir) / "treino"
        d.mkdir(parents=True, exist_ok=True)
        registo = {"id": uuid.uuid4().hex[:10],
                   "execucao": _id_execucao(portal, registo.get("objectivo"), registo.get("passo")),
                   "ts": datetime.now().isoformat(timespec="seconds"), "portal": portal, **registo}
        with open(d / f"{portal}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(registo, ensure_ascii=False) + "\n")
    except Exception:
        pass


_SEL_CLICAVEIS = ('a, button, [role=button], [role=link], [role=menuitem], [role=tab], '
                  'input[type=submit], input[type=button]')


def localizar_clicavel(page, texto: str):
    """Localiza o elemento clicável visível com este texto.

    get_by_text falha quando o texto do link está partido em vários nós
    (ex.: <a><span>Consultar e obter</span> <b>declaração</b></a>) — visto ao
    vivo na SS a 12/11/2026. has_text junta o texto de todos os filhos.
    """
    if e_proibido_sempre(texto):
        raise PermissionError(f"Clique proibido (regra de segurança): '{texto}'")
    # 12/11/2026 (SNS24): botões só com ícone têm o nome em aria-label e o
    # texto visível num <span> irmão que NÃO é clicável — procurar também
    # pelo aria-label/title antes de cair no get_by_text.
    _t = texto.replace('"', '\\"')
    for cand in (
        page.locator(_SEL_CLICAVEIS).filter(has_text=texto),
        page.locator(f'[aria-label="{_t}" i], [title="{_t}" i]'),
        page.locator(f'[aria-label*="{_t}" i]'),
    ):
        try:
            for i in range(cand.count()):
                if cand.nth(i).is_visible():
                    return cand.nth(i)
        except Exception:
            pass
    return page.get_by_text(texto, exact=False).first


def decidir(client, page, img_b64: str, prompt: str, *, portal: str, data_dir,
            objectivo: str, passo: int, screenshot: str, historico: list,
            model: str = "gpt-4o-mini", log=print) -> dict | None:
    """Pede a decisão ao modelo de visão com validação anti-invenção e registo.

    Devolve o dict da decisão, ou None se o modelo não devolveu JSON.
    """
    elementos = elementos_visiveis(page)
    mensagens = [{
        "role": "user",
        "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
            {"type": "text", "text": prompt + bloco_prompt(elementos)},
        ],
    }]
    decisao, erro, rejeitada = None, None, None
    for _ in range(2):
        resp = client.chat.completions.create(
            model=model, max_tokens=512, temperature=0,
            response_format={"type": "json_object"}, messages=mensagens,
        )
        texto = resp.choices[0].message.content.strip()
        texto = texto.replace("```json", "").replace("```", "").strip()
        try:
            decisao = json.loads(texto)
        except Exception:
            log(f"[TRATAKI] ⚠️  JSON inválido: {texto}")
            decisao = None
            break
        erro = validar(decisao, elementos)
        if not erro:
            decisao = corrigir_texto(decisao, elementos)
            break
        log(f"[TRATAKI] 🚫 Decisão rejeitada: {erro}")
        rejeitada = decisao
        mensagens += [{"role": "assistant", "content": texto},
                      {"role": "user", "content": erro}]
    if decisao is not None and erro:
        decisao = {"accao": "scroll", "motivo": "modelo inventou elemento duas vezes"}
    registar_passo(data_dir, portal, {
        "objectivo": objectivo, "url": page.url, "passo": passo,
        "screenshot": screenshot, "elementos": elementos, "historico": list(historico),
        "prompt": prompt + bloco_prompt(elementos),
        "decisao": decisao, "rejeitada": rejeitada,
    })
    return decisao
