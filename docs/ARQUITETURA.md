# Arquitetura do Trataki

Lido a partir de [../CLAUDE.md](../CLAUDE.md). Este documento explica como as
peças encaixam antes de mexeres em código. Para regras de segurança
não-negociáveis, ver [REGRAS_SEGURANCA.md](REGRAS_SEGURANCA.md).

## ⚠️ BUG CRÍTICO CONHECIDO (03/11/2026, por corrigir) — print() corrompe o canal MCP

`server.py` corre por **stdio** (ver camadas abaixo) — o `stdout` do
processo do Trataki É o canal de transporte do protocolo MCP (JSON-RPC,
uma mensagem por linha). Qualquer `print()` para stdout nas tools (ex:
`print(f"[TRATAKI] ✅ ...")`, espalhados por `browser_tools.py` e
`financas_tools.py`) escreve texto solto nesse mesmo canal — e os logs
internos do próprio Playwright (ex: "- retrying click action", "- waiting
500ms", emitidos quando um `.click()` demora/repete) fazem exatamente o
mesmo, sem controlo nosso.

**Confirmado ao vivo 03/11/2026**: ao testar `navegar_e_ler_financas`
contra um clique que demorou a resolver, o cliente MCP do lado da Diane
(`mcp.client.stdio`) recebeu linhas como `  - retrying click action` e
`    - waiting 500ms` onde esperava JSON, e rebentou com
`pydantic_core.ValidationError: Invalid JSON ... Failed to parse JSONRPC
message from server`. A tool pode ter continuado a correr do lado do
Trataki, mas a resposta nunca chegou inteira/válida à Diane — parece uma
falha da tool, mas é a fundação (stdio partilhado) que está errada.

**Correção necessária (ainda não feita)**: nenhum código deste repositório
deve escrever para `stdout` depois do servidor MCP arrancar — trocar todos
os `print()` por `print(..., file=sys.stderr)` ou por `logging` configurado
para stderr, e verificar se há forma de silenciar/redirecionar os logs
internos do Playwright (ex: variável de ambiente `DEBUG` do Playwright, ou
correr com `PWDEBUG` desligado — confirmar qual variável está a causar os
logs "retrying click action"). Até isto estar corrigido, qualquer tool
nova deve assumir que uma chamada pode falhar silenciosamente por este
motivo sempre que um clique/ação demorar ou repetir internamente — não é
necessariamente um bug da lógica da tool em si.

## Camadas

```
Cliente MCP (Diane, Relex, panel.py, ...)
        │  protocolo MCP, stdio
        ▼
server.py                 — monta _MODULOS, injeta user_id, impõe acesso, expõe list_tools/call_tool
        │
        ├── diane/tools/browser_tools.py    (módulo "seguranca_social")
        ├── diane/tools/financas_tools.py   (módulo "financas")
        ├── diane/tools/iefp_tools.py       (módulo "iefp")
        ├── diane/tools/govpt_tools.py      (módulo "govpt")
        ├── diane/tools/modulos.py          (quem tem acesso a quê — data/entitlements.json)
        └── diane/tools/vault.py            (cookies encriptadas por user_id — exceto govpt, ver REGRAS_SEGURANCA.md §3)
```

`server.py` não tem lógica de negócio própria — só junta os `_TOOLS` (schemas
formato OpenAI function-calling) e `_REGISTRY` (nome → função) de cada módulo
declarado em `_MODULOS`, acrescenta `user_id` ao `inputSchema` de cada tool,
e valida no arranque que `_REGISTRY` e os schemas estão sincronizados
(`_MISSING` levanta `RuntimeError` se não estiverem).

## Módulos à escolha (o mecanismo que torna o modelo de venda real)

Ver notas privadas para o modelo de negócio —
esta secção é só o mecanismo. Corrigido em 06/08/2026 (Fase 1.5 de
notas privadas): até esta data, `server.py` expunha todas as tools a
qualquer `user_id`, tornando impossível vender só Segurança Social +
Finanças a um contabilista e negar-lhe outro módulo.

- Cada tool module declara `MODULO_ID = "..."` (ex: `"seguranca_social"`,
  `"financas"`) e é listado em `_MODULOS` no `server.py`. Acrescentar um
  módulo novo é só adicionar uma entrada a essa lista — nada mais no
  `server.py` muda.
- `diane/tools/modulos.py` guarda, por `user_id`, que módulos tem ativos
  (`data/entitlements.json`, fora do Git). Um `user_id` desconhecido do
  ficheiro **não tem nenhum módulo** — negar por omissão, nunca conceder
  por omissão (mesmo espírito de [REGRAS_SEGURANCA.md](REGRAS_SEGURANCA.md)).
  No primeiro arranque, `bootstrap_se_necessario()` dá ao `user_id`
  `"default"` (o utilizador, em desenvolvimento local) todos os módulos
  instalados — só uma vez, nunca sobrescreve um ficheiro já existente.
- **`list_tools()` continua a mostrar o catálogo completo**, de todos os
  módulos, para qualquer ligação — o protocolo MCP não passa `user_id`
  nesse pedido (é descoberta de capacidades da ligação, não uma chamada
  por utilizador). A imposição real acontece em `call_tool()`, onde o
  `user_id` já é conhecido: se o módulo da tool não estiver nos módulos do
  utilizador, a chamada é recusada (`PermissionError`, devolvido pelo SDK
  do MCP como resultado com `isError: true`, não uma exceção do lado do
  cliente). Um front-end (`panel.py` e sucessores) deve esconder da UI os
  módulos que o utilizador não tem — mas isso é UX, a segurança real está
  aqui.

## Uma thread dedicada POR PORTAL (o gotcha mais importante do repo)

O Playwright síncrono usa greenlets presos à thread onde a sessão de browser
foi criada — chamar a mesma `page`/`context` de outra thread rebenta com
`"Cannot switch to a different thread"`. Como um servidor MCP (ou FastAPI,
no caso do `panel.py`) pode despachar cada pedido numa thread
diferente do threadpool, cada portal é forçado a correr sempre na sua
própria thread dedicada:

- `browser_tools.py` (SS) define `_BROWSER_EXECUTOR = ThreadPoolExecutor(max_workers=1)`
  e `executar_no_browser_thread(fn, *args, **kwargs)`; as suas próprias
  tools já vêm pré-embrulhadas nessa thread (histórico).
- Cada módulo mais recente (`financas_tools.py`, `iefp_tools.py`,
  `govpt_tools.py`) define o seu **próprio** executor e a sua própria
  função `executar_no_browser_thread` — nenhum partilha o executor de
  outro.
- `server.py` embrulha o registo de cada módulo (exceto a SS, já vem
  embrulhada) com `_na_thread_do_modulo(<executor do módulo>)`, uma função
  genérica única em `server.py` — acrescentar um módulo novo não exige
  escrever um wrapper novo, só chamar a mesma função com o executor desse
  módulo.

> **Histórico (corrigido em 06/08/2026):** até esta data, `financas_tools.py`
> reutilizava a mesma thread da SS, por decisão documentada aqui como
> intencional. Era um bug: o Playwright síncrono só suporta **um**
> `sync_playwright()` vivo por thread, e a SS mantém a sua sessão aberta
> indefinidamente (para os cookies ficarem "quentes"). Qualquer sessão de
> processo que usasse SS e depois Finanças rebentava com `"Playwright Sync
> API inside the asyncio loop"` — o caso normal de uso, não um caso extremo.
> Ver notas privadas para o diagnóstico completo. A thread partilhada
> nunca deve voltar — cada portal novo (IEFP, gov.pt, IMT, ...) precisa da
> sua própria.

Implicação prática: pedidos concorrentes de utilizadores diferentes, DENTRO
do mesmo portal, são **serializados**, nunca paralelos — mas portais
diferentes já correm em threads diferentes, não bloqueiam um ao outro.
Aceitável para o volume atual (ver [../README.md](../README.md), secção
"Limitações conhecidas"); revisitar se isso mudar — nesse caso, a solução
mais provável é um executor por `user_id` em vez de um único por portal.

## Sessão de browser e cookies por utilizador

Cada módulo (`browser_tools.py`, `financas_tools.py`) mantém o seu próprio
dicionário `_SESSIONS: dict[str, dict]`, chaveado por `user_id`, com
`{"browser", "page", "_pw", "context"}`. `_session(user_id)` devolve
(criando se necessário) o estado desse utilizador — nunca há partilha entre
utilizadores diferentes dentro do mesmo processo.

Fluxo de `_garantir_sessao(user_id)` (replicado, com pequenas variações, em
ambos os módulos):

1. Se já existe uma `page` viva para este `user_id`, reutiliza-a.
2. Senão, lança um browser novo (`headless=True` se `TRATAKI_HEADLESS=true`,
   senão visível — ver variável de ambiente abaixo) e tenta carregar cookies
   guardados (`vault.carregar_cookies_utilizador`).
3. Se os cookies carregarem e a sessão parecer válida (heurística de texto
   na página — ver `_sessao_autenticada`), reutiliza sem pedir login.
4. Senão, navega para a página de login e **espera por polling** (não
   bloqueia à espera de ENTER no terminal — importante para correr em
   segundo plano/servidor remoto) até detetar autenticação ou passar o
   timeout (600s).
5. Depois de autenticar, guarda os cookies (`_guardar_cookies`) para a
   próxima vez.

**Espera pelo login — `diane/tools/login_espera.py` (13/11/2026), comum a
todos os portais:**
- o passo 1 usa `verificar_viva` (`page.url` não serve: continua a devolver
  o último URL de uma janela fechada) e uma sessão morta é fechada por
  completo com `fechar_sessao` — incluindo o `sync_playwright()`, sem o qual
  relançar o browser na mesma thread rebenta;
- o passo 4 usa `esperar_login`: traz a janela para a frente, mostra uma
  notificação no ecrã (fechada sozinha no fim), e deixa de esperar logo que
  o utilizador fecha a janela (`JanelaFechada` — nunca reabre sozinho);
- enquanto um portal espera por login, `executar_no_browser_thread` desse
  portal responde já `status: login_pendente` a pedidos novos (em vez de os
  pôr em fila até 10 min) e volta a pôr a janela à frente;
- do lado da Diane, `trataki_bridge` devolve `status: sem_resposta` com a
  explicação certa quando o tempo esgota (antes rebentava e o LLM inventava
  "o site está em baixo").

`TRATAKI_HEADLESS`: `"false"` (default) → browser visível, usado no Mac do utilizador para poder autenticar manualmente. `"true"` → sem ecrã, usado em
servidor remoto (ex: Render, ou o `Dockerfile` deste repo, que já define
`ENV TRATAKI_HEADLESS=true`).

### Deteção de autenticação difere por portal

- **Segurança Social**: procura `"Iniciar sessão"` (não autenticado) vs
  `"Terminar sessão"` ou avatar com iniciais (autenticado).
- **Finanças**: procura `"Sair"` + (`"NIF:"` ou `"Bom dia/Boa tarde/Boa
  noite"`) para autenticado; `"Iniciar Sessão"` para não autenticado. É
  **diferente de propósito** do texto usado na SS — já houve bug por causa
  disto (ver notas privadas, "Deteção de autenticação").

## Vault (`diane/tools/vault.py`)

Cookies de sessão são sempre encriptadas em disco com Fernet
(`cryptography`), chave derivada de `TRATAKI_MASTER_KEY` (SHA-256 →
base64). **Não há chave por omissão** — `_chave_mestra()` levanta
`VaultConfigError` se a variável não estiver definida. Isto é deliberado:
um vault multi-utilizador com chave hardcoded seria uma falha de segurança
partilhada por todos os utilizadores. Ver
[REGRAS_SEGURANCA.md](REGRAS_SEGURANCA.md).

Caminho dos ficheiros: `data/<user_id>/ss_cookies.json` e
`data/<user_id>/financas_cookies.json` (conteúdo sempre encriptado, apesar
da extensão `.json`). `data/` está no `.gitignore`.

## Padrões de tool que vais encontrar

- **Determinístico** (ex: `obter_declaracao_contributiva`,
  `obter_nota_remuneracoes`, `processar_mensagens_ss`,
  `classificar_faturas_pendentes_financas`): fluxo fixo de seletores/cliques,
  sem chamar nenhum LLM. Mais fiável, usar sempre que o caminho já é
  conhecido.
- **Leitura com visão** (`ler_pagina_ss`, `ler_pagina_financas`): navega,
  tira screenshot, extrai texto (`page.inner_text`) e pede a um modelo
  (`gpt-4o-mini` via `openai` SDK) para resumir com regras explícitas
  anti-alucinação (listar números concretos, distinguir "já pedido" de "só
  a opção de pedir", nunca inventar).
- **Navegação autónoma** (`navegar_e_ler`, `browser_agent`): loop próprio
  que decide clicar/submeter com base em screenshot (`navegar_e_ler`, usa
  `gpt-4o` com visão) ou em links extraídos por texto (`browser_agent`, usa
  `gpt-4o-mini`, mais barato). Usar quando não há destino mapeado em
  `_DESTINOS_URL`.
- **Mapeamento de destinos** (`_DESTINOS_URL` em `browser_tools.py`): um
  dicionário `nome_destino -> [passos]` onde cada passo é um path relativo
  ou uma pseudo-instrução `__click__:texto` / `__click_any__:opção1|opção2`.
  Adicionar um novo destino aqui é preferível a usar `navegar_e_ler` sempre
  que o caminho for estável — mais rápido e mais previsível.

## Como adicionar uma tool nova

1. Escreve a função no módulo certo (`browser_tools.py` para SS,
   `financas_tools.py` para Finanças). Aceita `user_id: str = "default"`.
2. Adiciona o schema (formato OpenAI function-calling) à lista
   `BROWSER_TOOLS` ou `FINANCAS_TOOLS` do mesmo módulo, e a função ao
   `BROWSER_REGISTRY`/`FINANCAS_REGISTRY` correspondente.
3. Se a tool tocar em Playwright, não precisas de te preocupares com a
   thread — `server.py` já embrulha tudo o que vem da Finanças com
   `_na_thread_do_browser`, e o `BROWSER_REGISTRY` já vem embrulhado.
4. Se a tool submete, apaga ou confirma algo num portal, lê
   [REGRAS_SEGURANCA.md](REGRAS_SEGURANCA.md) **antes** de escrever código —
   há uma regra explícita sobre confirmação humana por chamada.
