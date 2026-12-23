# 7. Session cards: a file per session, written by hooks

- Status: proposed (the Mac checks in issue #40 are pending)
- Date: 2026-12-23

## Context
The owner and the claude.ai session need to know, for every Claude Code session on the Mac, its
model, effort, permission mode, surface, project, role, branch, context used, version and whether
it is still open. The dashboard reads transcripts (model, branch, entrypoint) but they carry no
effort or permission mode. The claude.ai session cannot read `~/.claude/projects/` (protected in
the desktop link) and cannot reach `localhost:4317`. It can read connected folders.

What the Claude Code docs say (read 2026-12-23: `hooks.md`, `statusline.md`, `env-vars.md`):

- Hook input has common fields `session_id`, `transcript_path`, `cwd`, `permission_mode`,
  `effort.level`, `model`, `context_window.context_window_size`, plus `agent_id`/`agent_type` in
  a subagent. Not every event carries every field: `model` and `context_window` arrive on
  `PreToolUse`, `PostToolUse`, `PermissionRequest`, `Stop`, `SubagentStop` (v2.1.345+), `model`
  also on `SessionStart`; `effort` on tool-use-context events and `Stop`, only on models with
  effort; `permission_mode` is in the `UserPromptSubmit` and `Stop` examples, not in
  `SessionStart` or `SessionEnd`. `$CLAUDE_EFFORT` holds the effort level.
- `SessionEnd` carries `reason`; its hooks share a 1.5 s budget, raised by any per-hook `timeout`.
- A command hook can be `async: true`: it runs in the background and cannot block.
- The status-line command receives the richest JSON (`effort.level`, `thinking.enabled`,
  `context_window.used_percentage`, `rate_limits.*`, `cost.total_cost_usd`, `session_name`,
  `version`, `output_style.name`, `worktree.*`), but a settings file holds one `statusLine` command
  and the owner already has one.
- `CLAUDE_CODE_ENTRYPOINT` is not documented.

## Decision
- **A card file per session**, `~/.agentflow/sessions/<session-id>.json`, 0600 in a 0700 folder,
  written by `scripts/session_hook.py` on `SessionStart`, `UserPromptSubmit`, `Stop` and
  `SessionEnd`, and by the inbox's `register()` (the same file, so one file per session). Readers:
  the dashboard (merged with the transcript watcher: the card wins for effort and permission mode,
  the transcript for model and usage) and `scripts/agent_sessions.py` (stdlib).
- **Merge, never erase.** Each event brings different fields; `update()` merges what is present
  and only erases names passed explicitly (`ended`, `end_reason` on a new `SessionStart`).
  Writes take an `fcntl` lock and rename a uniquely named temp file, because hooks of one event run
  in parallel (the inbox hook and the card hook both fire on `UserPromptSubmit` and `Stop`).
- **`PreToolUse` off by default.** `Stop` brings model, effort, window and permission mode once per
  turn, which is what the owner needs. `PreToolUse` would start `python3` on every tool call;
  `--cards-tools` adds it as an `async` hook for mid-turn freshness without delaying tools.
- Surface, version, branch and context tokens come from the transcript tail (rows' `entrypoint`,
  `version`, `gitBranch`, `message.usage`); content is never read into the card.

## Options not taken
- **Dashboard API only** (`GET /api/sessions` with the same fields). Rejected as the only path: the
  claude.ai session cannot reach `localhost`, and the dashboard would have to be running. The
  dashboard still shows the card fields.
- **Status-line wrapper** (later option). A script set as `statusLine.command` that tees its stdin
  JSON into the card, then runs the owner's own command with the same stdin and prints its output.
  It would add `session_name`, `thinking.enabled`, `context_window.used_percentage`, cost and rate
  limits, refreshed on every status-line update. Not done here: it replaces the owner's configured
  status line (even if it calls it), so it needs the owner's decision, and cost/rate-limit fields
  are out of scope for #40.
- **`CLAUDE_CODE_ENTRYPOINT`** for the surface: undocumented, so not used; the transcript's
  `entrypoint` is.

## Consequences
- Anything that can read `~/.agentflow/sessions/` sees every session's settings, with no network.
- Fields lag events: effort and model appear at the end of the first turn (or first tool call with
  `--cards-tools`); context % can lag one turn because the transcript is written asynchronously.
- A session that dies without `SessionEnd` never gets `ended`; after `STALE_AFTER_S` (12 h, the
  dashboard's default lookback) without an update it reads `stale` and `--open` drops it. A session
  idle for longer than that also reads `stale` until its next prompt.
- `name` stays empty until the status-line wrapper exists.
- The inbox writes `inbox_address`/`inbox_via` and the old `address`/`via` for one release; readers
  accept both. Remove the old names in the release after.
