---
name: Task
about: One concern, one branch, one PR (see WORKFLOW.md)
title: "<observed behaviour, not the fix>"
---

## What this is
<The problem AS MEASURED: the real command + output that shows it, and the commit
it was measured on. For a build-plan phase: what it accomplishes, 1–2 sentences.>

## Scope
1. <file/module: what changes>
2. <tests that prove it>

## Out of scope
- <explicit exclusions, including the tempting fix next door>

## Endpoints (if any)
| Method | Path | Auth | Rate limit |
|---|---|---|---|

## Traps
- <how this has already gone wrong or is likely to>

## Blocking
<What the PR must show to merge. Anything marked "reported" informs review but does not block.>

## Acceptance criteria
- [ ] <runnable command + what its real output must show>
- [ ] `ruff format --check .` ; `ruff check .` ; `mypy` ; `pytest -q --cov` (≥ 80%, no skips) ; `pip-audit -r requirements-dev.txt --strict`
- [ ] CI green: paste `gh pr checks <PR>`

Branch: `<feat|fix|chore|docs>-<slug>`. Start from `main` at or after `<sha>`.
