# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/). The version lives only in `pyproject.toml`.

## [Unreleased]

### Added
- Dispatch requests, follow-up (#95): with a policy, `scripts/inbox_bridge.py --watch` reads new requests,
  notifies the owner (sender, project, request id) and answers the sender when the job finishes (exit status,
  PR address). `"approve_dialog": true` in the policy adds a macOS Approve/Deny dialog (off by default; the
  audit log records `via: dialog`). docs/DISPATCH.md.

### Changed
- The claude.ai mailbox's `inbox_read` lists one line per message (id, sender, time, size, first words) instead
  of full text (#101). The new `inbox_open` reads one message and marks nothing. `inbox_read` takes `sender`
  and `since`. A result holds at most 16 KiB (was 64 KiB); pending messages a list has no room for stay
  pending. Restart Claude Desktop to get the new tool. docs/INBOX.md.
- The claude.ai mailbox's tool texts say when the chat should open a message and when to answer from the list
  (#103). Restart Claude Desktop to get the new wording.
- The agent inbox delivers through Claude Code's session socket when a live session holds the address
  (#85): an idle VS Code panel is woken and no channel flag is needed. `agent_send.py` does it in the
  same command; `scripts/inbox_bridge.py --watch` (optional) picks up files written through the
  claude.ai desktop mount. The session card records the socket path, never the token, so this needs
  `install_hooks.py --cards`. The hook stays as the fallback. docs/INBOX.md, ADR 6 addendum.
- `scripts/dispatch.py` refuses a `--cwd` that is the main checkout, on `main` or the default branch, in a
  repository git cannot read, or a path with whitespace (#73). `--allow-main-checkout` lifts all but the
  whitespace rule. See docs/DISPATCH.md.

### Fixed
- The claude.ai mailbox's `inbox_read` repeated every old reply (#98). Each reply is now shown once to its
  address; later reads count it, and `include_old` (with `before` to page back) shows it again. A result
  holds at most 20 replies and 64 KiB.
- A reply woke nobody (#98). A message sent from a Claude Code session records it as `from_session`, and
  the reply is also written to that session's socket. docs/INBOX.md.
- Messages for a shared role address could reach the wrong session (#92). `scripts/dispatch.py` gives each
  job the role `job-<hand-off name>` and marks it headless; a headless session gets no mail for any other
  role address, from the bridge or the hook; when several live sessions share a role address the bridge
  delivers nothing, logs it and leaves the message to the hook. `scripts/agent_sessions.py` marks such
  addresses `(shared)`. Session ids work as before. docs/INBOX.md.
- Counting in the history (#69): tool calls and tool errors copied into a resumed session count once
  (by `tool_use` id), as tokens do. The dashboard and `scripts/agent_cost.py` give a copied message to
  the same session, the one whose transcript starts earliest. A live session's totals include
  subagents whose transcripts were deleted. Archived rows are recounted while their transcripts exist.

### Added
- `scripts/agent_status.py` (#91): one command for what waits for the owner (green, non-draft pull
  requests with no unanswered review comment; `needs-owner` issues), what is running (open session
  cards) and what is stuck (failed or cancelled checks, unanswered review comments, inbox messages
  pending 30 minutes or more: address, age and msg_id only). Repositories from `--repo` or
  `~/.agentflow/status.json`; `--json`. It runs only read commands of `gh` and says "could not check"
  instead of showing an empty group. docs/SESSIONS.md.
- A claude.ai mailbox (#89): `agentflow/desktop_inbox_mcp.py` gives a Claude Desktop chat
  `inbox_read`, `inbox_send` and `inbox_reply`. Each takes `from`, which must be on your list
  `~/.agentflow/claude_ai.json` (default: `claude-ai`) and is never `owner`;
  `scripts/install_hooks.py --desktop-mcp` (`--check`, `--dry-run`, `--uninstall`) registers it.
  `scripts/inbox_bridge.py --watch` now shows a macOS notification (sender and msg_id, never the body)
  for new mail to those addresses; `--notify ADDRESS` adds one, `--no-notify` turns it off.
  The tools treat `<project>/dispatch` as what it is, not a mailbox: `inbox_send` takes only a request's
  JSON body for it, and it cannot be read or replied to. docs/INBOX.md.
- Requests for new headless jobs (#90): a JSON message to `<project>/dispatch` is checked against an owner-only
  policy (none means off) and waits until the owner approves it at a terminal with `scripts/dispatch_requests.py`;
  there is no automatic approval. Approval creates the worktree and calls `dispatch.py --cwd … --detach` without
  adding a permission. Requests, decisions and jobs are logged, the sender gets a reply, and the dashboard lists
  pending requests read-only. The policy, requests and log are in a private folder (`AGENTFLOW_PRIVATE_HOME`;
  never mount it into the desktop app's VM), and `<project>/dispatch` is no longer delivered to any session.
  See docs/DISPATCH.md.
- Explanations on the board (#47), in Vietnamese and English: what each metric, field, box and arrow
  is, how it is computed, where the data comes from and its caveats. Shown in a tooltip on hover and
  keyboard focus (Esc closes it) and all on one page behind the new "?" button.
- Session history (#46): `~/.agentflow/history.sqlite3` keeps every Claude Code and Codex session's
  numbers (never prompt, reply or tool text) beyond the live lookback and after its transcript is
  deleted. Board windows 1 h to all, or a date range; archived marker; per-day chart by project and
  model; note when `cleanupPeriodDays` is unset or 30 or less; `agent_sessions.py --since/--until`.
  ADR 8, docs/SESSIONS.md. The board's default window is now 6 h (saved 2 h and 12 h become 6 h and
  24 h).
- The retention note (#68) follows Claude Code's settings precedence: managed, project local, project,
  user. It lists the projects that set another value, names the Claude Desktop and Cowork exemption,
  and says the deletion is a background sweep after a session starts, not "when it starts".
- Cost estimate (#44): every watched Claude Code session and its subagents priced at API list price
  (`agentflow/pricing.json`, checked 2026-12-24), in the dashboard, `scripts/agent_cost.py` and the
  session card (`cost_usd`, `cost_checked`, `cost_unpriced_tokens`, on `Stop`). Not a bill.
  docs/COSTS.md.
- Session cards (#40): `install_hooks.py --cards` installs `scripts/session_hook.py` on `SessionStart`,
  `UserPromptSubmit`, `Stop` and `SessionEnd` (`--cards-tools` adds an async `PreToolUse`). Each session
  gets `~/.agentflow/sessions/<id>.json` with model, effort, permission mode, surface, project/role,
  branch/worktree, context %, Claude Code version, open/ended. `scripts/agent_sessions.py` lists them;
  the dashboard shows them. The inbox registers through the card. ADR 7, docs/SESSIONS.md.
  The inbox hook now names a session's address after the folder it started in (`$CLAUDE_PROJECT_DIR`),
  not its current `cwd`: a planner that ran `cd` into its scratchpad had become `scratchpad/implementer`.
- Agent inbox (#37): `scripts/agent_send.py` drops a message for `project/role` or a session id;
  a stdio channel server (`agentflow/inbox_channel.py`) pushes it into a terminal session started
  with `--dangerously-load-development-channels server:agentflow-inbox`, and
  `install_hooks.py --inbox` delivers it through `UserPromptSubmit`/`Stop` hooks elsewhere. Replies
  go to an outbox. The dashboard shows each session's inbox address and counts. ADR 6, docs/INBOX.md.
- Browser test of the dashboard (`pytest -m ui`, Playwright + Chromium) in CI.

### Fixed
- Replaying a past run (#63) no longer changes the connection lamp, the Run button or the run list, and
  sends no desktop notification. It ends with a "Replay finished" toast.
- Board labels (#54): many model pills wrap into rows instead of overlapping; model names on the board
  drop a trailing date (dated and undated ids of one model share a pill); at 900 px and below, Est. cost
  and Sessions stay in the header, which wraps.

### Changed
- CI actions: `actions/checkout` v7, `actions/setup-python` v7 (#22).
- CI (#42): `retry-capacity.yml` re-runs CI jobs that GitHub cancelled without ever giving them a
  hosted runner (never a job that ran and failed, at most up to attempt 3); actions pinned to commit
  SHAs; `timeout-minutes` on every job; a Python 3.9 job runs the tests of the stdlib inbox scripts
  and hooks.
- Dependencies: uvicorn 0.55.0, python-dotenv 1.2.4, fastapi 0.165.2, langchain-anthropic 1.9.0,
  pytest 9.2.0 (#24).
- Dependencies: langgraph 1.3.6 (#33), langchain-anthropic 1.9.3 (#31); the lock gains `meteorjson`.

### Removed
- The untested Arize Phoenix tracing hook and its `PHOENIX` setting (#29).

### Security
- orjson 3.13.0 advisories PYSEC-2026-4403 to 4406 have no fixed release; accepted by the owner
  until 2027-01-12 (#26). `scripts/audit.py` runs pip-audit and stops ignoring them after that date.
- orjson is no longer in the lock (#31, #33), so those four ignores are dropped (#26). The ignore
  mechanism in `scripts/audit.py` stays.

## [0.1.0] - 2026-12-09

### Added
- Repository bootstrap: workflow, issue and PR templates, CI gates (format, lint, strict
  type-check, tests with an 80% coverage floor and a no-skip guard, dependency audit,
  secret scan), Dependabot, ADR 0001.
- Agent lab: a LangGraph planner → coder → test gate → reviewer loop with per-role models
  (Ollama, Claude Code CLI, Anthropic API, a scripted fake), shared or separate sessions per
  role, token accounting, an editable flow (`flow.json`), and `run.py` with `--compare`.
- Session board backend: tails Claude Code and Codex transcripts (sub-agents nested, usage
  de-duplicated), keeps per-session activity, exports a session as Markdown. ADR 0003.
- Dashboard on 127.0.0.1:4317: the lab flow and every session live over Server-Sent Events,
  follow mode, flow editing by dragging edges, Vietnamese and English UI, Host/Origin checks
  and security headers. ADRs 0002 and 0004.
- `scripts/dispatch.py` (headless implementer with allow and deny lists, background mode,
  status, resume), `scripts/install_hooks.py` (optional permission notifications),
  `scripts/simulate_sessions.py` (demo sessions), full README. ADR 0005.

### Fixed (found in review before release)
- The busy-guard test matched pytest itself, which macOS `pgrep` never reports; it now
  starts a separate process.
- Test collection failed under the locked `opentelemetry-api` 1.46 (a third-party
  DeprecationWarning with `filterwarnings = error`); targeted ignore.
- Secret scan: replaced `gitleaks-action` (needed PR read access, deprecated Node 20) with
  the checksum-verified gitleaks binary scanning the tested commit's history.

[Unreleased]: https://github.com/Rhynis/agentflow-lab/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Rhynis/agentflow-lab/releases/tag/v0.1.0
