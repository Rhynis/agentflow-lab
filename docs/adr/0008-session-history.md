# 8. Session history: a local SQLite archive of numbers, never of messages

- Status: proposed
- Date: 2026-12-28

## Context
The board keeps sessions in memory and reads only transcripts changed in the last `CC_LOOKBACK_HOURS`
(12 by default), so a restart forgets everything older. Claude Code itself deletes transcripts older
than `cleanupPeriodDays`, 30 by default ([data usage](https://code.claude.com/docs/en/data-usage.md)),
and logs nothing about what it deleted. Without a store of our own, older history cannot be recovered
(issue #46).

## Decision
**One SQLite file**, `~/.agentflow/history.sqlite3` (`AGENTFLOW_HOME` moves it), through the stdlib
`sqlite3` module.

Why SQLite: it is in Python already (the reader, `scripts/agent_sessions.py`, runs on the system
`python3` with no venv); a period, project or model query is one SQL statement; one writer and many
readers work without a server (WAL mode).

### What is stored
| Table | Content |
|---|---|
| `schema_version` | the schema's version; code refuses to write a version it does not know |
| `sessions` | one row per conversation (a session, or a subagent with `parent_id`): id, agent, surface, project and worktree folder names, role, model, per-model counts and cost, effort, first and last activity, status, turns, tool calls by name, error count, the four token kinds (cache writes split 5 min / 1 h), cost, unpriced tokens, price date, transcript path |
| `daily` | tokens and cost per conversation, local day and model (the per-day chart; the same day rule as `agent_cost.py --by day`) |
| `claims` | message id or tool call id -> the conversation that counts it |

### What is never stored
Prompt text, replies, thinking, tool input, tool output, error messages, session titles (a title is
the start of the first prompt), inbox message bodies. The working directory and the git branch are not
stored either. `tests/test_history.py` dumps the database after ingesting fixture transcripts and fails
if any of their strings appears.

### How it is written
- The watcher upserts a conversation's row as it reads it. After its first tick, a background thread
  reads every other transcript on disk (Claude Code and Codex), so the board does not wait.
- One `Archive` object holds the only writing connection, behind a lock; each commit is one short
  transaction. Readers open their own read-only connection.
- A row is replaced by the newer read of the same conversation. A row is never deleted: it outlives
  its transcript.
- A session's total is its row plus its subagents' rows, so a deleted subagent transcript loses nothing.
- `claims` keeps the counting rule of #45 (one message id counts once) across restarts: a resumed
  session's transcript repeats earlier messages, and they must stay uncounted after the original is
  deleted.

## Options not taken
- **JSON files per session** (like the cards): every period or per-day query would read thousands of files.
- **Keep copies of the transcripts**: it stores exactly the message text this archive must not hold.
- **One row per session with subagents folded in**: a later read that no longer finds a subagent's
  file would lower the total.
- **Full-text search, OpenTelemetry ingest, plan-limit blocks**: out of scope (#46).

## Consequences
- History starts with the transcripts still on disk the first time the dashboard runs; anything Claude
  Code deleted before that is gone. It grows only while the dashboard runs or when it next starts.
- Every start re-reads every transcript. Measured with 500 fixture transcripts (52.7 MB) on the
  author's Mac: 1.1 s in the background. Larger histories were not measured. Since #69 one more pass
  runs before the first tick: 0.4 s on the same fixture, so the session list fills that much later.
- A message copied into two transcripts counts for the conversation whose transcript starts earliest
  (ties by path), in the archive and in `agent_cost.py` alike (#69, [SESSIONS.md](../SESSIONS.md)). At
  startup the dashboard reads every Claude Code transcript once to settle this before the board fills.
- A request without a timestamp counts on the day it was read.
- Codex reports running totals, not requests: its tokens go to the session's first day and latest model,
  unpriced.
- Tool calls and tool errors are counted once per `tool_use` id, with the message that made the call
  (owner decision on #69). API errors are still counted per transcript row.
