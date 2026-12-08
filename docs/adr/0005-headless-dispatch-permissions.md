# 5. Headless dispatch denies by default and can never merge

- Status: accepted
- Date: 2026-12-08

## Context
The owner relays hand-offs between a planner session and an implementer session by
hand. `claude -p` can run the implementer without a person, but then no one answers
its permission prompts: it either hangs or, with broad permissions, can do anything.
Claude Code's Bash tool also times out long commands, so a planner cannot wait on a
90-minute implementer run.

## Decision
`scripts/dispatch.py` runs `claude -p --permission-mode acceptEdits
--permission-prompts none` with explicit `--allowedTools` and `--disallowedTools`
from `scripts/dispatch.defaults.json` (copied to a git-ignored
`dispatch.config.json` for local edits). Anything not allowed is denied and listed in
the report's `permission_denials`. Merging PRs, force-pushing, `reset --hard`,
`git clean`, `rm -rf`, `sudo`, `git worktree remove` and `git branch -D` are always
denied. `--detach` runs in the background and `--status` polls, so the planner never
blocks on the Bash tool's time limit. `--resume <session>` runs fix rounds in the same
implementer session. A lock file stops two dispatches in one checkout.

## Consequences
- The implementer can push its branch and open a PR, but never merge (WORKFLOW.md).
- A repo that needs a new command (an eval, a build) must add it to the allow list;
  until then the run reports the denial instead of hanging.
- The dashboard links the dispatched session under its planner via `POST /api/dispatch`.
