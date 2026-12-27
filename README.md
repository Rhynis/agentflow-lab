# agentflow-lab

Watch and steer your AI coding agents, locally: a live board of every Claude Code and Codex
session on your machine, a planner → coder → reviewer lab you rewire by dragging arrows, and a
script that hands work from a planner session to a headless implementer.

[Tiếng Việt](README.vi.md)

## What it does

- **Every session, no setup.** The dashboard tails the transcripts Claude Code
  (`~/.claude/projects`) and Codex (`~/.codex/sessions`) already write: model, effort, tokens,
  tools, status. Sub-agents and dispatched implementers sit under the session that started them.
- **Follow one session.** Click a box: prompts, every tool call, errors, replies, tokens over
  time, most used tools. Replay it on the board or download it as Markdown.
- **A lab you can rewire.** Planner, coder, a plain-code test gate and a reviewer (LangGraph).
  Drag the diamond at an arrow head onto another box to change the flow. Each role picks its own
  model: local Ollama, Claude through your plan (`claude -p`), the Anthropic API, or a free
  scripted fake.
- **Measure session strategy.** `python run.py --compare` runs one task with a shared
  planner + reviewer session and with split, stateless sessions, and prints tokens per role.
- **Headless dispatch.** `scripts/dispatch.py` runs `claude -p` on a hand-off file with an allow
  list and a hard deny list (no merging, no force-push, no `rm -rf`), in the background, and
  returns a JSON report that lists every denied permission. See [docs/DISPATCH.md](docs/DISPATCH.md).
- **Agent inbox.** `scripts/agent_send.py --to Gasbot/planner "…"` drops a message that a running
  session receives: live in a terminal started with the channel flag, with the next prompt in VS
  Code (hook). Replies come back through an outbox. See [docs/INBOX.md](docs/INBOX.md).
- **Session cards.** `install_hooks.py --cards` keeps one small file per Claude Code session in
  `~/.agentflow/sessions/`: model, effort, permission mode, surface, project/role, context %, version,
  open or ended. `python3 scripts/agent_sessions.py --open` lists them; the dashboard shows them.
  See [docs/SESSIONS.md](docs/SESSIONS.md).
- **Cost estimate.** Each Claude Code session and its subagents priced at API list price from their token
  counts, on the board, in `python3 scripts/agent_cost.py` and on the card. An estimate, not your bill.
  See [docs/COSTS.md](docs/COSTS.md).
- **Session history.** Claude Code deletes transcripts after 30 days by default. The dashboard keeps each
  session's numbers (never its messages) in `~/.agentflow/history.sqlite3`: windows up to all time or a
  date range, a per-day chart, and `python3 scripts/agent_sessions.py --since 2026-12-01`.
  See [docs/SESSIONS.md](docs/SESSIONS.md#history-sessions-beyond-the-live-lookback).

![The board: the lab on the left, Claude Code and Codex sessions on the right](docs/screenshot.png)

## Architecture

```
~/.claude/projects/**/*.jsonl ─┐
~/.codex/sessions/**/*.jsonl ──┼─► dashboard/sessions/ (tail, parse) ─┐
scripts/dispatch.py ── POST ───┘                                      ├─► dashboard/server.py ──SSE──► browser
agentflow/ (LangGraph lab) ── trace.emit() ───────────────────────────┘    (FastAPI, 127.0.0.1)
```

The lab graph is built from `flow.json`, so an edge dragged in the browser changes the next run.
Decisions and their reasons: [docs/adr/](docs/adr/).

## Tech stack

| Layer | Choice | Why |
|---|---|---|
| Language | Python 3.11+ (`mypy --strict`) | The agent libraries are Python |
| Agent loop | LangGraph | Conditional edges map 1:1 to a rewireable flow |
| Models | Ollama, `claude -p`, Anthropic API, scripted fake | Local, plan-based, API, and free for tests |
| Server | FastAPI + Server-Sent Events, bound to 127.0.0.1 | One-way live updates over plain HTTP |
| UI | Plain JavaScript + SVG, no build, no CDN | Nothing to install; strict CSP |
| Storage | Files (`runs/<id>/trace.jsonl`, `flow.json`) | No database needed on one machine |

## Local setup

```bash
git clone https://github.com/Rhynis/agentflow-lab && cd agentflow-lab
python3 -m venv .venv && . .venv/bin/activate     # Python 3.11 or newer
pip install -r requirements.txt
cp .env.example .env                               # every variable is listed and optional

python -m dashboard.server                         # http://127.0.0.1:4317
python scripts/simulate_sessions.py                # another terminal: demo sessions for the board
```

In the board, pick **Demo (scripted model, free)** and press **Run**: the first attempt fails its
tests and goes back without calling the reviewer, the reviewer asks for a missing test, and the
third attempt is approved.

For real models: [Ollama](https://ollama.com) with `ollama pull qwen3:8b`, and/or the `claude`
CLI signed in to your plan. From the terminal:

```bash
DEFAULT_MODEL=fake:demo python run.py                    # free
python run.py "Write a function that validates IBANs"    # models from .env
python run.py --compare "…"                              # shared vs split sessions
```

Each run writes `runs/<id>/trace.jsonl` and a standalone `runs/<id>/report.html`.

**Optional permission hook.** Transcripts do not say when Claude Code waits for your approval.
One `Notification` hook adds that (the box turns amber):
`python scripts/install_hooks.py --dry-run`, then without `--dry-run`; `--uninstall` removes it.
The settings file is backed up first. Codex records approval requests itself.

## Testing

```bash
pip install -r requirements-dev.txt
ruff format --check . && ruff check . && mypy
pytest -q --cov                                  # fails under 80% coverage
python scripts/audit.py                          # pip-audit; accepted advisories expire
python -m playwright install chromium && pytest -m ui   # the dashboard in a real browser
```

Tests never touch `~/.claude` or `~/.codex` and never call a real model: they use the scripted
model and a fake `claude` binary. The browser tests load the board in headless Chromium, run the demo,
rewire an edge by dragging it, follow a session and switch the language; any console error fails them. CI runs all of the above plus a secret scan, and fails on any
skipped test.

## Project layout

```
agentflow/            the lab: graph.py, flow.py, llm.py (providers, sessions, tokens), trace.py, fake.py;
                      inbox.py + inbox_channel.py (agent inbox), session_card.py (session cards),
                      pricing.py + transcripts.py + card_cost.py (cost estimate); stdlib only
dashboard/server.py   FastAPI app, SSE stream, endpoints
dashboard/security.py Host/Origin checks and security headers
dashboard/sessions/   Claude Code and Codex transcript parsers, the file watcher, Markdown export
dashboard/static/     index.html, css/, js/ (i18n, board, panels, main)
scripts/              dispatch.py, install_hooks.py, agent_send.py, inbox_hook.py, session_hook.py,
                      agent_sessions.py, agent_cost.py, simulate_sessions.py
run.py                the lab from the terminal
tests/                pytest
docs/                 DISPATCH.md, INBOX.md, SESSIONS.md, COSTS.md, adr/, screenshots
```

## Deployment

None: it is a local tool. The server binds to 127.0.0.1 only and rejects other `Host` and
cross-site `Origin` headers ([ADR 4](docs/adr/0004-local-server-hardening.md)).

## Privacy and safety

- Transcripts contain your prompts and code. Nothing leaves your machine.
- The lab runs model-written code in a subprocess with a timeout. That is **not** a sandbox:
  use small, self-contained tasks, or run the lab in a container.
- Transcript formats are not public APIs. Unknown rows are skipped instead of crashing.

## Roadmap

- Arize Phoenix tracing (`PHOENIX=1`): the hook exists in `run.py` but is not tested; it needs
  `pip install arize-phoenix arize-phoenix-otel openinference-instrumentation-langchain`.
- macOS and Linux are the targets; the CI matrix runs both. Windows is not tried.

## Related projects

- [zoetrope](https://github.com/furkankly/zoetrope): a detailed live graph of one Claude Code or Codex session.
- [agents-observe](https://github.com/simple10/agents-observe): hook-based observability with SQLite storage.

## License

MIT. See [LICENSE](LICENSE). Changes: [CHANGELOG.md](CHANGELOG.md). How work is done here:
[WORKFLOW.md](WORKFLOW.md).
