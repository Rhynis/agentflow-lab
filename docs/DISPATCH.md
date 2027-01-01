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
git worktree add .worktrees/issue-42 -b fix-issue-42 origin/main   # the implementer's own checkout
D=~/agentflow-lab/scripts/dispatch.py
H=../handoffs/handoff-42.txt
python $D $H --cwd .worktrees/issue-42 --dry-run   # print the claude command
python $D $H --cwd .worktrees/issue-42 --detach    # start it; prints report_path immediately
python $D --status <report_path>                   # progress, then the final report
```

### Where an implementer may work

`--cwd` (default: the current directory) is checked before anything starts, on a dry run and a `--resume` too.
It is refused when it:

1. is the **main checkout** of its repository, or any folder inside it;
2. is on the branch `main`, or on the default branch `origin/HEAD` points to;
3. has whitespace in its path;
4. is in a repository git cannot read (for example a worktree whose repository moved).

A refusal exits 1 without starting `claude` or writing the lock file, and prints
`{"status": "refused", "is_error": true, "result": "<why>", …}`. Outside a dry run it also writes that to the report.

For a repo without worktrees, `--allow-main-checkout` lifts 1, 2 and 4, never 3. It is off by default and the report
then says `"allow_main_checkout": true`. A folder outside any git repository is accepted.

The first run copies `scripts/dispatch.defaults.json` to `scripts/dispatch.config.json` (git-ignored): model, effort, timeout, and the allow / deny lists. Edit the copy
for your repo, e.g. add `"Bash(make eval:*)"` if your handoffs ask the implementer to run an eval.

## 2. Tell the planner about it

Paste into the planner section of your workflow doc (WORKFLOW.md, CLAUDE.md, AGENTS.md…):

```markdown
### Dispatching the implementer (headless)
- After writing a handoff, start the implementer yourself instead of asking the owner to relay:
  `python ~/agentflow-lab/scripts/dispatch.py <handoff> --cwd <linked worktree> --detach`
  It refuses the main checkout, the main branch and paths with spaces; create a worktree instead of overriding.
  It prints `report_path`. Poll with `python ~/agentflow-lab/scripts/dispatch.py --status <report_path>`
  every few minutes; never start a second dispatch in the same repo while one is running.
- When `status` is `done`, read `result` (the implementer's report) and `permission_denials`.
  A denial means the implementer tried something outside its allow list: change the handoff or ask the owner.
  Never widen permissions yourself.
- Fix round: write the review file, then
  `python ~/agentflow-lab/scripts/dispatch.py <handoff> --cwd <same worktree> --detach --resume <session_id> --message "Read <review file> and address every point."`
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

### The job's inbox address

Each job gets `AGENTFLOW_ROLE=job-<hand-off name>` and `AGENTFLOW_HEADLESS=1` in its environment, whatever
role the dispatching session has. `handoff-89.txt` in `agentflow-lab` listens at
`agentflow-lab/job-handoff-89`; a fix round with `handoff-89-fix.txt` at `agentflow-lab/job-handoff-89-fix`.
The report has the `role`, and so has `--dry-run`. Mail for `<project>/implementer` or another
interactive role never reaches the job: use its job address or its session id ([INBOX.md](INBOX.md#addresses)).

## 4. On the dashboard

Headless sessions write transcripts too, so they appear on the board under the planner that dispatched them, joined
by an arrow labelled with the handoff file. Click to follow every command.

## 5. Let another session ask for a job

Another session (the claude.ai chat, for one) can ask this Mac to start a headless implementer. **A request never
starts work by itself**: the owner approves it, at a terminal or in the [dialog](#the-dialog) you can turn on, and
there is no automatic approval.

### Why there is a gate

[#90](https://github.com/Rhynis/agentflow-lab/issues/90) summarises research its author read on 2026-12-31 (the
pages were not re-read for this text): text read as data can be acted on as instructions, unattended runs act before
anyone reviews them, hand-offs between agents are a weak point, and filters against injection have been bypassed. The
usual advice is to assume an injection succeeds and limit what it can reach. So a message is information, never
permission ([ADR 6](adr/0006-agent-inbox.md)), and a person says yes to each job.

- [Prompt injection in coding agents](https://www.sonarsource.com/resources/library/prompt-injection-coding-agents/)
- [Cross-agent prompt injection](https://failurefirst.org/research/reports/38-cross-agent-prompt-injection/)
- [Repos, issues and web pages as attack surface](https://dev.to/drew_60e8126e2de2f177050e/prompt-injection-in-coding-agents-repos-issues-and-web-pages-as-attack-surface-44kn)

### Turn it on: the policy

The policy, the requests and the audit log are in a private folder, not in `~/.agentflow`, which a chat may be given:

- macOS: `~/Library/Application Support/agentflow-private`
- elsewhere: `$XDG_CONFIG_HOME/agentflow-private`, or `~/.config/agentflow-private`
- `AGENTFLOW_PRIVATE_HOME` (an absolute path) overrides both. Set it for `dispatch_requests.py` and the dashboard alike.

**Never mount this folder, or a folder above it, into the desktop app's VM or connect it to a chat.** `list` creates it
with mode 0700. Without `dispatch-policy.json` in it the feature is off. The policy must be a regular file, owned by
you, mode 0600. The feature is also off, with an error, when the folder is open to other users, or is inside
`AGENTFLOW_HOME`, `~/.agentflow`, the agentflow-lab checkout the scripts run from (from a linked worktree: the
worktree and its main checkout), or a hand-off folder or project repository named in the policy.

```json
{
  "senders": ["claude-ai"],
  "projects": {"agentflow-lab": "/Users/you/Projects/agentflow-lab"},
  "handoff_dirs": ["/Users/you/Projects/build-foundation/projects/agentflow-lab/handoffs"],
  "branch_pattern": "(feat|fix|chore|docs)-[a-z0-9-]+",
  "max_concurrent": 1,
  "daily_cap": 3
}
```

```bash
python scripts/dispatch_requests.py list   # creates the folder
P="$HOME/Library/Application Support/agentflow-private"
"${EDITOR:-vi}" "$P/dispatch-policy.json"  # the example above, with your paths
chmod 600 "$P/dispatch-policy.json"
```

Optional: `worktree_pattern` (a regular expression for the worktree's name), `max_timeout_min` (default 90), and
`approve_dialog` with `approve_dialog_timeout_min` ([the dialog](#the-dialog)). An unknown key is an error. Whatever `branch_pattern` says, `main`, `master` and names git could read as something
else are refused.

### Send, decide

The request is a message to `<project>/dispatch`, where `<project>` is a key of `projects`. Its body is JSON with
`handoff`, `branch`, `worktree` and optionally `timeout_min`; any other field is refused.

```bash
python3 scripts/agent_send.py --from claude-ai --to agentflow-lab/dispatch \
  '{"handoff": "/Users/you/.../handoffs/handoff-91.txt", "branch": "docs-typo", "worktree": "typo", "timeout_min": 30}'
```

On the Mac:

```bash
python scripts/dispatch_requests.py list          # reads new requests and shows the pending ones; starts nothing
python scripts/dispatch_requests.py approve <id>  # shows the request, asks you to type the id
python scripts/dispatch_requests.py deny <id> --reason "not now"
python scripts/dispatch_requests.py list --all    # every request with its state
```

Requests are read by `list` and by the [watcher](#the-watcher-notification-dialog-job-done-reply). Either copies each
request from the inbox into the private folder, where it is decided. Typing the request id is the whole confirmation:
the hand-off path is shown with it, not typed. The dashboard's Control tab shows the requests already read, without
buttons, and how many messages are still unread.

`<project>/dispatch` is a reserved address: the inbox hook, the channel and the socket bridge never give its messages
to a session, in any case of the letters. Only `list` and the watcher read them.

A request that fails a check (sender, project, hand-off folder, names, timeout, caps) is moved to
`inbox/<project>/dispatch/rejected/` with a `.reason` file. Symlinks in the hand-off path are resolved first, so it
must really be inside an allowed folder. The hand-off's sha256 is recorded; if the file changed by the time you
approve, the request is rejected.

On approval it runs `git fetch origin`, adds `<repo>/.worktrees/<worktree>` on the new branch from `origin/main`
(refused if the branch, here or on origin, or the folder exists), creates `.venv` and installs
`requirements-dev.txt` (or `requirements.txt`) if the worktree has one, then calls
`dispatch.py <hand-off> --cwd <worktree> --detach`, plus `--timeout-min` when the request has a `timeout_min`. It never
adds `--allow` or `--allow-main-checkout`: the allow and deny lists above apply as they are. The job reads a copy of
the hand-off made at approval, in `dispatch-requests/handoffs/<id>/` of the private folder, and its report lands next
to it.

The sender gets a reply in `~/.agentflow/outbox/<sender>/`: `started` with the report path, or `rejected`, `denied`
or `failed` with the reason. A chat cannot open that path, since it is in the private folder. A started job gets a
[second reply](#the-watcher-notification-dialog-job-done-reply) when it finishes.

`dispatch-requests/audit.jsonl` in the private folder records each request, decision and job: the time, and for a decision the
OS user and where it was made (`"terminal": "interactive"` or `"via": "dialog"`), never a name somebody claimed. The job
id is the report's name.

### The watcher: notification, dialog, job-done reply

`python3 scripts/inbox_bridge.py --watch` ([INBOX.md](INBOX.md)) does this too, while a policy exists:

- **Reads new requests**, as `list` does. A request is checked when it arrives, so one that arrives while a cap is
  reached is rejected then.
- **Notifies you** of each new pending request: sender, project and request id, nothing else, once per request. It is
  a macOS notification like the inbox ones, with the same [one-time setup](INBOX.md#notification). `--no-notify` turns
  it off.
- **Shows the [dialog](#the-dialog)**, when the policy asks for it.
- **Answers the sender when a job finishes**: a reply with `status: finished`, `exit_status` (`dispatch.py`'s own: 1
  when the report says `is_error`, else 0), `report_path`, and `pr_url` when the report's `PR:` line, or its only PR
  address, gives one. It [wakes the sender's session](INBOX.md#a-reply-wakes-the-senders-session). Jobs approved at a
  terminal are answered too. If the watcher is not running, the reply is sent when it next runs. A job that dies
  without writing a report gets no second reply: `list --all` shows it.

Restart a watcher that was already running before you updated.

### The dialog

Off by default. In `dispatch-policy.json`:

```json
"approve_dialog": true,
"approve_dialog_timeout_min": 10
```

Only `true` turns it on. The minutes (default 10, at most 1440) are how long it stays up; with an unusable number
the dialog is off. It shows the sender, the project, the branch, the hand-off's file name and the first 12 characters
of its sha256, with the buttons **Deny** (default, also Esc) and **Approve**. It does not show the hand-off's text:
read the file before you approve.

- A click does what `approve` or `deny` does, with the same checks, including the hand-off's hash. A deny sends no
  reason.
- No answer in time, an error, or no GUI session: the request stays pending, the reason is logged, and you decide at a
  terminal. Each request gets one dialog, also across restarts.
- One dialog at a time, and the watcher keeps delivering meanwhile. After **Approve**, the next one waits until the
  job has started. A refusal after the click (a cap, say) is only logged by the watcher.
- If the watcher is stopped while a dialog is up, a click on it does nothing.
- It needs the watcher in your logged-in GUI session (a terminal, `nohup` from one, or a LaunchAgent, not a
  LaunchDaemon), run with **Python 3.11 or newer**: the job you approve is started by that python, and it inherits the
  watcher's environment (`PATH`, `ANTHROPIC_API_KEY`).
- The window comes from `/usr/bin/osascript` (`display dialog`, no other app is scripted). Which name macOS shows it
  under (osascript, Script Editor or System Events), whether it comes to the front, and whether a one-time permission
  is needed: **to be confirmed** on the Mac.
- Any process that passes the sender filter can make dialogs appear, one per valid request.

### What the gate does not do

- The terminal and the typed id stop accidents and casual misuse by another session. They do **not** stop a
  determined process running as your user: it can fake a terminal, call the Python functions, or edit the files.
  A Claude Code session's Bash tool is expected to have no terminal, so a planner session cannot approve; not measured.
- The dialog needs a click, but **a process with Accessibility permission can click the button**. Check which apps
  have it (System Settings → Privacy & Security → Accessibility) before you turn the dialog on. The watcher takes the
  answer only from the `osascript` process it started, never from a file or a message.
- The sender name is self-declared (`agent_send.py --from`). `senders` is a filter, not authentication.
- The private folder keeps out a chat that only has shared folders, not your user account. Any process running as you,
  including a headless job or a session allowed to write outside its own folder, can change the policy, a pending
  request, the hand-off copy before the job reads it, and the audit log, which this code only appends to but nothing
  protects. Read what `approve` shows.
- A chat that can write to a connected agentflow-lab checkout can change the scripts you run to approve, and
  `scripts/dispatch.config.json`, which the job obeys. Once the chat uses the MCP tools of #89 it no longer needs the
  whole `~/.agentflow` mounted: mount at most `inbox/` and `outbox/` ([INBOX.md](INBOX.md)).
- The hand-off's content is what the job will act on. The hash tells you it did not change, not that it is safe:
  read it before you approve.

### Limits

- Local and Mac only. For cloud work there is the
  [routines `/fire` API](https://platform.claude.com/docs/en/api/claude-code/routines-fire): per #90, a new cloud
  session per call, a per-routine token, 30 fires per hour per routine, no access to the Mac's files. Not built here.
- The job uses your Claude sign-in. It ends between 2027-01-05 and 2027-01-08
  ([ADR 9](adr/0009-cross-session-messaging.md)). `claude -p` uses `ANTHROPIC_API_KEY` when it is set
  ([authentication](https://code.claude.com/docs/en/authentication)), and the job inherits the environment of the
  terminal you approve in, or of the watcher for a dialog. `apiKeySource: none` was observed by the planner on 2026-12-31 in the init event of
  `claude -p` runs on the owner's Mac.
- `max_concurrent` counts only jobs started this way. A job counts until its report exists, or 5 minutes past its
  timeout (the request's `timeout_min`, else `max_timeout_min`). `daily_cap` counts approvals per local day, including ones that then failed.
- A failed job keeps whatever it had created (branch, worktree): remove it before asking for the same names again.
- A session with the role `dispatch` receives nothing at `<project>/dispatch`; its session id still works.

## Limits

- Each dispatch is a new session on your plan's quota, like any other session.
- `--status` only reads files: the planner has to poll; it is not woken up when the implementer finishes.
- A report is only as trustworthy as the implementer that wrote it. Keep your planner's verification step.
