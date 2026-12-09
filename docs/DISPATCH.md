# Let the planner dispatch the implementer (headless)

A common setup: a planner session writes a handoff, you open an implementer session and paste
`Read <handoff> and follow it exactly.`, wait, then paste the report back to the planner.
`scripts/dispatch.py` does the relaying. Merging stays with you.

```
planner (long-running session) ──dispatch.py──► implementer (claude -p, fresh session)
        ▲                                                  │
        └──────────── JSON report (+ permission_denials) ──┘
```

## 1. Try it by hand first

```bash
cd ~/code/acme-api
D=~/agentflow-lab/scripts/dispatch.py
python $D ../handoffs/handoff-42.txt --dry-run     # print the claude command
python $D ../handoffs/handoff-42.txt --detach      # start it; prints report_path immediately
python $D --status <report_path>                   # progress, then the final report
```

The first run copies `scripts/dispatch.defaults.json` to `scripts/dispatch.config.json` (git-ignored): model, effort, timeout, and the allow / deny lists. Edit the copy
for your repo, e.g. add `"Bash(make eval:*)"` if your handoffs ask the implementer to run an eval.

## 2. Tell the planner about it

Paste into the planner section of your workflow doc (WORKFLOW.md, CLAUDE.md, AGENTS.md…):

```markdown
### Dispatching the implementer (headless)
- After writing a handoff, start the implementer yourself instead of asking the owner to relay:
  `python ~/agentflow-lab/scripts/dispatch.py <handoff> --detach`
  It prints `report_path`. Poll with `python ~/agentflow-lab/scripts/dispatch.py --status <report_path>`
  every few minutes; never start a second dispatch in the same repo while one is running.
- When `status` is `done`, read `result` (the implementer's report) and `permission_denials`.
  A denial means the implementer tried something outside its allow list: change the handoff or ask the owner.
  Never widen permissions yourself.
- Fix round: write the review file, then
  `python ~/agentflow-lab/scripts/dispatch.py <handoff> --detach --resume <session_id> --message "Read <review file> and address every point."`
- The implementer can open PRs but cannot merge. Merging stays with the owner.
```

And let the planner run the script without asking each time, in the repo's `.claude/settings.local.json`:

```json
{ "permissions": { "allow": ["Bash(python ~/agentflow-lab/scripts/dispatch.py:*)"] } }
```

`--detach` matters: Claude Code's Bash tool has a per-command time limit, and an implementer can run for much longer.

## 3. What the implementer may do

`dispatch.py` runs `claude -p` with:

- `--permission-mode acceptEdits`: file edits in the repo need no approval.
- `--permission-prompts none`: anything that would prompt is **denied automatically** instead of hanging.
- `--allowedTools …`: the `allow` list, plus whatever the repo's `.claude/settings*.json` already allows.
- `--disallowedTools …`: `gh pr merge`, force pushes, `reset --hard`, `git clean`, `rm -rf`, `sudo`, deleting
  worktrees or branches. This list wins over everything else.

Every denial is listed in the report's `permission_denials`, so the planner sees it instead of it failing silently.

## 4. On the dashboard

Headless sessions write transcripts too, so they appear on the board under the planner that dispatched them, joined
by an arrow labelled with the handoff file. Click to follow every command.

## Limits

- Each dispatch is a new session on your plan's quota, like any other session.
- `--status` only reads files: the planner has to poll; it is not woken up when the implementer finishes.
- A report is only as trustworthy as the implementer that wrote it. Keep your planner's verification step.
