# Trataki MCP

An **MCP server** that lets an AI assistant read a person's own data from Portuguese public-service websites (Social Security, Tax Authority, employment service, national health service and others) through a real browser, with the person logging in themselves.

[![Tests](https://github.com/groovaloo/trataki-mcp/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/groovaloo/trataki-mcp/actions/workflows/tests.yml)

It is a standalone tool: any MCP client can use it. I built it first inside my own voice assistant, then split it out so the assistant and the portal automation are separate pieces.

## What it does

- About 80 MCP tools in 15 modules, one per website: Segurança Social Direta, Portal das Finanças, IEFP Online, gov.pt, Autenticação.gov, SNS 24, Passaporte Qualifica, Via Verde, Banco de Portugal (credit register), a bank, iCloud, LinkedIn, the "+ Pessoas" support card, a CV-data collector and a module for reviewing the vision agent's decisions.
- Mostly **read-only**: balances, payments, debts and payment plans, messages, declarations, appointments, job-centre records.
- Each tool returns a short summary for the assistant plus structured data and a screenshot.

## How it works

```
AI assistant ──MCP stdio──> server.py ──> module (Playwright) ──> the real website, in a visible browser
```

- `server.py` builds the tool catalogue from the modules and checks, on every call, that the `user_id` has that module enabled (`diane/tools/modulos.py`; unknown users get nothing).
- Each module runs its browser in its own thread (Playwright's sync API is not thread-safe).
- Session cookies are kept per user, **encrypted** with a key that has no default: without `TRATAKI_MASTER_KEY` the server refuses to start (`diane/tools/vault.py`).
- Where a page is too irregular for fixed selectors, a small vision agent picks the next click from a screenshot; a guard rejects clicks on elements that are not on the screen and clicks that are always forbidden (`diane/tools/visao_guard.py`).

## Safety rules in code

- **Login is always done by the person.** The server never types or stores passwords or one-time codes; it waits, with a visible window, until the person has logged in.
- **Read-only by default.** Nothing that submits, pays or deletes runs without a separate tool and the person's explicit request. Paying a whole debt plan, or changing the number of instalments, is blocked in every portal.
- **"Could not read" is never turned into "zero".** An early version told the user there were no debts because a page section was collapsed; the tool now opens every section and marks what it could not read.
- **Personal data stays out of the repository:** everything a user's session produces goes to `data/<user_id>/` (git-ignored), and a test fails if the code contains tax numbers, e-mail addresses, money amounts or home paths.

## Run

```bash
pip install -r requirements.txt
playwright install chromium
export TRATAKI_MASTER_KEY=$(openssl rand -base64 32)
python3 server.py        # MCP over stdio; connect any MCP client
```

`panel.py` is a small local web page for calling the tools by hand.

## Tests

```bash
python -m unittest discover -s tests -v
```

Run on every push by GitHub Actions, without a browser or network: every module imports, the server lists its tools with no duplicates, and the security rules above hold (encryption, per-module access, forbidden clicks, no personal data in the code). The browser automation itself is tested by hand against the live websites, because they need a real login.

## Limits

- Built for Portuguese websites; code comments and tool descriptions are in Portuguese.
- Websites change: selectors break and need fixing.
- MCP over stdio only; one browser thread per module, so concurrent requests are queued.
- Tested by one user. The development notes (maps of each website, logs of live sessions) stay private because they contain that user's data.

MIT licence.
