# Trataki

Automação por browser de portais governamentais portugueses (Segurança
Social Direta, Portal das Finanças, IEFP Online, gov.pt), exposta como
servidor MCP standalone — plugável em qualquer agente (Diane, Relex, ou
outro cliente MCP), sem depender de import direto de código Python. Cada
portal é um módulo à escolha (ver notas privadas).

Extraído do projeto Diane (assistente pessoal) em 26/07/2026, para poder
ser reutilizado noutros contextos (ex: Relex, assistente para
advogados/contabilistas).

## Como correr

```bash
pip install -r requirements.txt
playwright install chromium

export TRATAKI_MASTER_KEY=$(openssl rand -base64 32)  # obrigatório, sem valor por omissão
python3 server.py
```

O servidor corre por stdio — liga um cliente MCP a este processo (não há
porta HTTP nesta versão).

## Estrutura

- `diane/tools/browser_tools.py` — Segurança Social Direta.
- `diane/tools/financas_tools.py` — Portal das Finanças (só leitura, exceto
  classificação de faturas pendentes do e-Fatura — exceção explícita, ver
  comentário no próprio ficheiro).
- `diane/tools/iefp_tools.py` — IEFP Online (só leitura).
- `diane/tools/govpt_tools.py` — gov.pt / Livro Amarelo Eletrónico.
- `diane/tools/modulos.py` — controlo de acesso por módulo/`user_id`
  (`data/entitlements.json`).
- `diane/tools/vault.py` — cookies de sessão encriptadas por utilizador
  (`user_id`), sem chave-mestra por omissão. Exceção: gov.pt usa perfil de
  browser persistente, não vault — ver `docs/REGRAS_SEGURANCA.md`.
- `server.py` — servidor MCP que expõe as tools de cada módulo ativo.
- notas privadas / notas privadas —
  histórico do que já foi testado e confirmado a funcionar em cada portal.

## Multi-utilizador

Todas as tools aceitam um `user_id` opcional (omitir usa `"default"`).
Cada utilizador tem sessão de browser, cookies e vault completamente
isolados dos outros.

## Regras de segurança gravadas em código (não negociáveis)

- O Portal das Finanças é **só de leitura** — nenhuma tool pode submeter
  ou entregar declarações fiscais sem decisão explícita e uma tool
  separada, com confirmação humana por chamada.
- O login é sempre manual (o utilizador autentica-se na janela do browser
  aberta); o Trataki nunca escreve nem guarda passwords em claro — só
  reutiliza cookies de sessão já autenticada, encriptados em disco.

## Limitações conhecidas

- `_BROWSER_EXECUTOR` (em `browser_tools.py`) é uma única thread partilhada
  por todos os utilizadores — pedidos concorrentes de utilizadores
  diferentes são serializados, não paralelizados. Aceitável para o volume
  atual; a revisitar se isso mudar.
- Transporte MCP só por stdio por agora — sem HTTP/SSE remoto ainda.
