# Regras de segurança — não-negociáveis

Lido a partir de [../CLAUDE.md](../CLAUDE.md). Estas regras estão gravadas
em código (não só em prompt/documentação) precisamente para não dependerem
da boa vontade ou memória de um LLM numa sessão futura. Se estás a
adicionar ou alterar uma tool e ela toca nalguma destas áreas, lê isto
primeiro — não assumas que "parece razoável" chega.

## 1. Portal das Finanças é só de leitura

`diane/tools/financas_tools.py` não tem, e não deve ganhar, nenhuma tool
que submeta, entregue ou confirme declarações fiscais (IRS, IVA, IMI, etc.)
sem decisão explícita do utilizador. Um erro numa entrega ao Fisco tem
consequências muito mais graves do que um erro no site da Segurança
Social.

Se algum dia for necessário adicionar uma ação de "entregar"/"submeter":
1. Tem de ser uma **tool separada e explícita**, nunca reutilizar uma tool
   de leitura existente.
2. Tem de **exigir confirmação humana explícita por chamada** — nunca
   assumida a partir de um pedido composto ("trata de tudo" não autoriza
   isto).
3. **Nunca pode ser encadeada automaticamente** a partir de outra tool
   (ex: uma tool de leitura não pode, no fim, decidir "e já agora vou
   entregar").

### Exceção já concedida: `classificar_faturas_pendentes_financas`

Esta é a única exceção a "Finanças = leitura", e foi uma decisão explícita
do utilizador documentada no código (ver docstring da função). Justificação:
reclassificar uma fatura pendente da e-Fatura é sempre reversível até ao
prazo, ao contrário de uma declaração fiscal. Por isso, e só para esta
tool, o agente pode decidir e guardar sozinho, sem confirmação por fatura.
Quando não há correspondência de palavras-chave, mantém "Outro" (o valor já
pré-selecionado no site) — nunca adivinha às cegas. Não uses este precedente
para justificar novas exceções sem a mesma análise de reversibilidade feita
explicitamente.

## 2. Login é sempre manual

O Trataki nunca escreve, preenche nem guarda passwords em claro. O
utilizador autentica-se sempre na janela do browser (Playwright,
`headless=False` localmente) — o código só deteta quando a autenticação
ficou concluída (por polling no texto da página) e reutiliza os cookies de
sessão daí resultantes. Não adiciones nenhum fluxo que peça, receba ou
preencha uma password programaticamente.

## 3. Cookies sempre encriptadas, sem chave por omissão

`diane/tools/vault.py` recusa-se a arrancar sem `TRATAKI_MASTER_KEY`
definida no ambiente (`VaultConfigError`). Isto é deliberado: o antigo
vault de um só utilizador (projeto Diane) tinha um fallback hardcoded
(`"vibe_default_2026"`), o que num sistema multi-utilizador seria uma
chave partilhada, previsível e pública no código — uma falha de segurança
grave. **Nunca reintroduzas um valor por omissão aqui.**

### Exceção documentada: perfil persistente do gov.pt

`diane/tools/govpt_tools.py` não usa o vault — usa um perfil de browser
Chromium persistente por utilizador (`data/<user_id>/govpt_profile/`,
`launch_persistent_context`), porque a cadeia de autenticação gov.pt →
lae.digital.gov.pt → autenticacao.gov.pt depende de localStorage e
sessionStorage que um simples blob de cookies encriptado não cobre. Este
perfil fica em disco **sem encriptação adicional** — só a proteção do
próprio sistema de ficheiros do máquina local, fora do Git
(`data/` está no `.gitignore`). Decisão explícita, avaliada em 06/08/2026
ao portar este módulo da Diane: aceitável enquanto isto correr localmente,
num só utilizador de cada vez por processo; a revisitar com uma solução
de encriptação de disco (ou uma alternativa a `launch_persistent_context`)
antes de este módulo alguma vez correr num servidor remoto partilhado.

## 4. Ações destrutivas/irreversíveis exigem decisão explícita

- Mensagens da **Segurança Social**: `processar_mensagens_ss` arquiva
  automaticamente depois de ler — decisão já tomada porque "arquivar" é
  reversível no portal SS (não apaga, só tira o destaque visual).
- Mensagens das **Finanças**: `processar_mensagens_financas` **nunca
  apaga** — no Portal das Finanças o botão equivalente é "Apagar", uma
  ação permanente, não um simples arquivo como na SS. O utilizador já foi
  informado e aceitou que o contador de mensagens não lidas fique visível
  mesmo depois de lidas, precisamente para não automatizar uma ação
  irreversível sem necessidade. Não "corrijas" isto adicionando apagar
  automático — foi avaliado e recusado conscientemente.
- Qualquer tool nova que apague, cancele, ou submeta algo permanente num
  destes portais segue a mesma regra da secção 1: tool separada, explícita,
  com confirmação humana por chamada, nunca encadeada.

## 5. Isolamento multi-utilizador

Todas as tools aceitam `user_id` (default `"default"`). Sessão de browser,
cookies e vault de um utilizador nunca podem ficar acessíveis a outro. Ao
adicionar uma tool nova, garante que qualquer estado que guardes (ficheiro,
dicionário em memória) é chaveado por `user_id`, seguindo o padrão já usado
em `_SESSIONS`, `_cookies_path`, e `data/<user_id>/`.

## Onde isto já foi testado

As notas de desenvolvimento (privadas) documentam quando cada uma destas regras entrou em
jogo na prática (ex: decisão de não apagar mensagens das Finanças, decisão
de não pedir confirmação por fatura no e-Fatura). Consulta-os para contexto
histórico antes de propor mudar uma regra aqui.
