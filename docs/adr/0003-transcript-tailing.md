# 3. Read session transcripts instead of relying on hooks

- Status: accepted
- Date: 2026-12-08

## Context
The first version learned about Claude Code sessions from hooks. On the owner's
machine it showed zero sessions: hooks must be installed per settings file, miss
sessions started before installation, and do not exist for Codex or the VS Code
extension's history.

## Decision
Tail the transcript files the agents already write:
`~/.claude/projects/<project>/<session>.jsonl` (plus `subagents/*.jsonl`) and
`~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`. Files present at startup are read
silently; new lines stream as events. The folders are read-only to this code.
Hooks remain optional and are used for one thing only: the `Notification` event
("Claude needs your permission"), which no transcript records.

## Consequences
- Works for CLI, VS Code and SDK sessions alike, including old ones, with no setup.
- The transcript format is undocumented and may change. The parsers tolerate unknown
  rows, and tests pin the fields we rely on (usage is de-duplicated by message id,
  Codex `total_token_usage` includes cached input).
- `~/.claude` is sensitive: the dashboard never sends transcript content anywhere but
  the local page.
