# Collaboration Workflow

Three parties work on this repo: a **planner/reviewer** Claude Code session, one fresh
**implementer** session per issue, and the **owner** (Rhynis). An implementer reads only
this file, its issue (with every comment) and its hand-off, so every rule it must follow
lives in one of those three.

## Roles

| Role | Who | Responsibility |
|---|---|---|
| Planner / Reviewer | Claude Code, Opus, one long-lived session | Writes issues (template below) and hand-offs, reviews PRs by **reproducing** the claims that matter, requests changes. Does not write feature code. Merges only under standing merge authority (below). |
| Implementer | Claude Code, Sonnet, a fresh session per issue (interactive, or headless via `scripts/dispatch.py`) | Implements the issue in its own worktree, runs every acceptance command, opens the PR, reports, then **stops. Never merges.** |
| Owner | Rhynis | Decides design questions and every exception to a gate, holds secrets, runs destructive commands, grants or revokes merge authority. |

**Standing merge authority:** granted to the reviewer on 2026-12-08 by the owner. The
reviewer merges a PR only when CI is green on its head commit, the review reproduced
cleanly, and no change request or open question remains. Anything else goes to the
owner. The owner can revoke this at any time; record the revocation here.

## Per-issue flow

1. **Plan.** Open an issue from `.github/ISSUE_TEMPLATE/task.md`. Title = the observed
   behaviour, not the fix. Write the hand-off (template below) and save it as
   `~/Projects/build-foundation/projects/agentflow-lab/handoffs/handoff-<N>.txt`.
   Branch name: `feat-<slug>`, `fix-<slug>`, `chore-<slug>`, `docs-<slug>`, or
   `phase-N.M-<slug>` for a build-plan phase.
2. **Implement.** New worktree from the latest `origin/main` (below). Build only the
   issue's scope. Run every acceptance command. Open the PR from
   `.github/pull_request_template.md`. Report in the implementer frame. Stop.
3. **Review.** Read the diff and the real acceptance output. Check each criterion against
   the code. Re-run every claim the decision rests on: the tests, the coverage number,
   the dashboard against a real transcript, `dispatch.py --dry-run`. Pasted output is a
   claim, not a verification. Post the review with `gh pr comment`, split into **Blocking**
   and **Minor**, each item with file + line + what + why (`gh pr review --request-changes`
   fails on a PR from the same account). Keep every probe script that reproduced a claim
   under version control in `scripts/review/`; a probe that found a bug becomes a
   regression test in the fixing PR.
4. **Iterate.** Fixes go to the same branch. Reply to each comment with the SHA that addresses it.
5. **Merge.** Only when CI is actually green on the head commit (`gh pr checks <N>`), no
   change request is open, and the review reproduced cleanly:
   `gh pr merge <N> --squash --match-head-commit <sha>`.
6. **Verify on main.** Wait until **every** CI job on the merge commit has a conclusion
   (`gh run view <run-id> --json jobs`): "queued" or "in progress" is not a pass. A job GitHub
   never gave a hosted runner (cancelled, `runner_name` empty, annotation "not acquired by
   Runner") is re-run by `.github/workflows/retry-capacity.yml`, up to attempt 3; wait for that
   attempt and report the final state, with the retry run's link. A job that ran and failed is
   a real red and goes to the owner. Then the smoke test:
   `python run.py` (fake model), `python -m dashboard.server` → the board loads, the
   Sessions tab lists this machine's sessions, a demo run finishes "approved",
   `python scripts/simulate_sessions.py` shows four sessions with one sub-agent.
   Report in the reviewer frame.
7. **Exceptions.** A failed gate (red check, coverage under 80%, a blocking criterion)
   goes to the owner. The owner decides; the decision and its reason are written as a
   PR comment. Never silent.

## Worktrees

```bash
cd ~/Projects/agentflow-lab
git fetch origin
git worktree add .worktrees/<short-name> -b <branch> origin/main
cd .worktrees/<short-name>
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env   # then edit; never commit .env
```

Never run `git stash`, `git checkout` or `git add -A` in the main checkout: another
session may be using it.

When an interactive implementer stops, it deletes only what can be rebuilt (`.venv`, `.mypy_cache`,
`.ruff_cache`, `.pytest_cache`, `__pycache__`) and keeps the sources, which the reviewer
needs. A headless `dispatch.py` job cannot do this (`rm -rf` is on the dispatch deny
list): it skips the step, writes "worktree not slimmed (headless)" in its report, and the
owner's sweep handles the worktree after merge. Implementer sessions never run
`git worktree remove` (also on the deny list). After the merge the owner removes merged worktrees with the sweep from the
foundation (K2): a worktree is removable only when its PR is merged and it has no
uncommitted or untracked files; while the PR is open it stays, because review fixes
happen there.

## Databases and shared data

There is no database, so the foundation's K2 rule of one scratch database per issue
does not apply. State on disk:

- `runs/<run-id>/` — one folder per lab run (events + report). Safe to delete.
- `flow.json` — the edited lab flow. `AGENTFLOW_FLOW` moves it.
- Transcripts the dashboard reads: `~/.claude/projects/` and `~/.codex/sessions/`.
  **Read-only, always.** No code in this repo writes, moves or deletes them, and tests
  never read the real folders: `tests/conftest.py` points every path at a temp dir.
- `~/.claude/settings*.json` — only `scripts/install_hooks.py` writes it, after a
  timestamped backup, and only the entry it owns.

## Shared, scarce resources

- **Local Ollama (qwen3:8b on a 16 GB Mac mini): one LLM job at a time.** Other repos
  on this machine (GasComply evals, Qiki) use the same model, so the rule is one
  machine-wide lock per resource, shared by all three repositories and taken and
  released in the same command as the work:
  ```bash
  mkdir /tmp/macmini-ollama.lock && echo "agentflow-lab #<N> $(date)" > /tmp/macmini-ollama.lock/owner \
    && { <ollama work>; rc=$?; rm -f /tmp/macmini-ollama.lock/owner; rmdir /tmp/macmini-ollama.lock; exit $rc; }
  ```
  If `mkdir` fails, another session holds the lock: `cat /tmp/macmini-ollama.lock/owner`
  and wait. Never delete another session's lock. The lock is the rule. `BUSY_PATTERN`
  (checked by `run.py` when set) stays as a second check and does not replace it.
  Never pull or remove models: that is the owner's call.
- **The dashboard port 4317.** Stop your server when done (`Ctrl-C`); a second
  instance fails to bind.
- **Claude usage (claude-cli provider, dispatch.py).** Tests use `fake:demo` and a
  fake `claude` binary. Never call the real CLI from tests or CI.
- **Nondeterminism.** A lab result from a real model varies run to run. To claim a
  change helped, run `main` first, then the branch at least twice, same model and task,
  and explain every difference from its own run.

## Production guard

Nothing in this repository is deployed. The `.env` file is never printed, copied into
another worktree or pasted into a PR. Tests and CI never call the real `claude` CLI or
real transcripts (see *Shared, scarce resources* and *Databases and shared data* above).

## Ground rules

- One concern → one branch → one PR. Never mix concerns.
- No silent scope creep: something missing goes to an issue comment first.
- Acceptance output is real terminal output, never expected output. Anything not
  measured is written "not measured".
- Verify CI on the head commit before any merge.
- Parallel branches that touch the same file conflict: branch from the latest `main`.
- One worktree per concurrent session.
- The issue and its comments are the source of truth; a newer comment wins.
- Keep this file current: a rule that lives only in a hand-off is lost.
- **Language:** code, comments, docstrings, commits, issues and PRs in English. UI copy
  ships in Vietnamese and English (`dashboard/static/js/i18n.js`). Reports to the owner
  in Vietnamese.
- Code standards: `BUILD_PLAN_FOUNDATION.md` Part C. Enforced by CI: `ruff format`,
  `ruff check` (complexity ≤10, ≤5 arguments, ≤50 statements), `mypy --strict`,
  coverage ≥80%, no skipped tests, `python scripts/audit.py` (pip-audit; an accepted advisory needs
  an owner decision, an issue and an `until` date in `pyproject.toml`), gitleaks. Files stay ≤400 lines.

## Hand-off prompt

```
Repo: https://github.com/Rhynis/agentflow-lab
Working directory: ~/Projects/agentflow-lab/.worktrees/<short-name>

Read in this order:
1. ~/Projects/agentflow-lab/WORKFLOW.md
2. GitHub issue #N and every comment on it: <url>
3. <the PR or files this issue builds on>

Rule: the issue and its comments are the source of truth (newer comments win where
they differ). Create branch `<branch>` from main (`git log origin/main --oneline -1`
shows <sha> or later), implement, run every acceptance command, and open a PR titled
"[<Area>] <title>" whose body contains `Closes #N` plus verbatim terminal output.

## Worktree setup (REQUIRED: this repository is shared)
<the commands from WORKFLOW.md "Worktrees", filled in; which other worktrees exist and
must not be touched>

## Running in parallel
<the machine-wide Ollama lock command, if the issue calls a real model;
"stop the dashboard when done">

## Database
None. Never read or write the real ~/.claude or ~/.codex folders from tests.

## Traps
<numbered; copied or sharpened from the issue>

## Verify before pushing
ruff format --check . && ruff check . && mypy && pytest -q --cov && python scripts/audit.py
(CI fails on a skipped test.)

## Rules
- Language rule (WORKFLOW.md). Docstrings say what the code does; discarded attempts
  go in the PR body. Real commands, real output; "not measured" for anything unmeasured.

## When done
Push, open the PR. Then, if you are an interactive session, slim the worktree: delete
`.venv` and the caches in it, keep the sources. A headless `dispatch.py` job skips this
step (`rm -rf` is denied) and writes "worktree not slimmed (headless)" in its report.
Report to the owner using exactly the implementer frame, then STOP. Never merge.
```

A fix round uses the same header, with the "Create branch" sentence replaced by:
*"This is a fix round on the existing branch `<branch>` (PR #M, head `<sha>`). Do not
open a new PR. Merge `origin/main` first, implement the review comment `<url>`, re-run
every acceptance command, push, and update the PR body."* Saved as `handoff-<N>-fix.txt`.
Headless: `python scripts/dispatch.py handoff-<N>-fix.txt --cwd .worktrees/<short-name> --detach --resume <session-id>`.
`dispatch.py` refuses a `--cwd` that is the main checkout, so pass the issue's worktree ([docs/DISPATCH.md](docs/DISPATCH.md)).

## Implementer report

Plain text, Vietnamese, exactly this shape:

```
Xong: issue #N.

PR: <url> (OPEN)
Nhánh: <branch>
Commit: <hash> <tiêu đề commit>

Đã làm:
<file: ý chính, mỗi dòng một ý>

Kiểm tra (acceptance):
<từng lệnh đã chạy thật>
Kết quả: <số liệu / output thật>

Ghi chú worktree: <môi trường, model đã dùng, lưu ý>
```

A failing check is labelled *lỗi do PR này* or *lỗi có sẵn trên main*, with evidence.

## Reviewer report

```
Đã review PR #N (issue #M): <đã merge | chưa merge, vì …>

Merge: <hash> trên main, CI trên merge commit: <xanh | đỏ, vì sao>

Đã tự chạy lại:
<từng phép đo đã chạy lại, kết quả thật>

Smoke test trên main:
<từng bước và kết quả>

Còn mở:
<lỗi đã biết; việc chờ chủ repo quyết định>

Tiếp theo: <issue kế tiếp; hand-off nằm ở đâu>
```

## Communication artifacts

- GitHub issue: scope and acceptance (source of truth).
- PR: what changed and the real output.
- Hand-off: environment and traps, in `build-foundation/projects/agentflow-lab/handoffs/`.
- Build plan and lessons: private repo `Rhynis/build-foundation`,
  `projects/agentflow-lab/`, symlinked into the checkout and git-ignored here.
- Decisions that shape the repo: `docs/adr/`.
- This file.
