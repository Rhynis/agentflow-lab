# Session cards: what every Claude Code session is and how it is set

[Tiếng Việt](SESSIONS.vi.md)

Each Claude Code session on the Mac (VS Code panel or terminal) gets one small JSON file,
`~/.agentflow/sessions/<session-id>.json` (`AGENTFLOW_HOME` moves it). Hooks write it; the
dashboard and `scripts/agent_sessions.py` read it. Anything that can read that folder, including
the claude.ai session through a connected folder, sees the same picture without `~/.claude`
(protected) or `localhost:4317` (unreachable). Why a file and not an API: [ADR 7](adr/0007-session-cards.md).

## Set up

```bash
python3 scripts/install_hooks.py --cards --inbox --dry-run   # preview (--inbox is optional)
python3 scripts/install_hooks.py --cards --inbox             # backs up ~/.claude/settings.json first
```

Then open new sessions (running sessions do not reload hooks). `--cards` installs
`scripts/session_hook.py` on `SessionStart`, `UserPromptSubmit`, `Stop` and `SessionEnd`.
`--cards-tools` adds a `PreToolUse` hook too (see *Cost* below). `--uninstall` removes every
agentflow hook; running the installer without `--cards` leaves installed card hooks alone.

## Read

```bash
python3 scripts/agent_sessions.py                  # every card, most recently active first
python3 scripts/agent_sessions.py --project Gasbot --open
python3 scripts/agent_sessions.py --json
```

```
id8  surface  project/role  model  effort  mode  ctx%  last-active  open|stale|ended
1f0c2a9b  vscode  Gasbot/planner  claude-opus-4-8  high  plan  42.5%  5m ago  open
```

`-` means the card does not know the field yet. The dashboard shows the same fields in the session
list (effort, mode, context %, version, open/stale/ended) and in the follow pane (permission mode,
role / inbox address, context of window, Claude Code version, state and last active).

**Shared addresses.** `agent_sessions.py` writes `project/role (shared)` when several live sessions take
mail at one address, and `"shared_address": true` in `--json`: send to a session id instead
([INBOX.md](INBOX.md#addresses)). Live means the socket passes the bridge's checks; a session with no
socket, or read on a machine without its socket folder, counts while its card is `open`.

**State.** `ended`: the card got `SessionEnd`. `stale`: not ended, but no update for 12 hours
(`STALE_AFTER_S` in `agentflow/session_card.py`); the session most likely closed without
`SessionEnd`, or is an old inbox-only card. `open`: everything else. `--open` lists only `open`.
12 hours is the dashboard's default lookback (`CC_LOOKBACK_HOURS`), so a stale session is off the
board too. The cost: a session left idle for more than 12 hours (no prompt, so no hook) reads `stale`
until its next prompt; the dashboard counts the transcript's last row as activity as well.

## Status: what waits for you, what runs, what is stuck

```bash
python3 scripts/agent_status.py --repo owner/name    # --repo is repeatable
python3 scripts/agent_status.py                      # the repositories in ~/.agentflow/status.json
python3 scripts/agent_status.py --minutes 60 --json
```

`~/.agentflow/status.json` (`AGENTFLOW_HOME` moves it) is yours to write; every key is optional, and
`--repo` replaces `repos`. A file that cannot be used stops the script with an error.

```json
{ "repos": ["owner/name"], "mailboxes": ["project/role"] }
```

It reads only and uses no model. GitHub data comes from the `gh` CLI with your sign-in, through
`gh pr list`, `gh pr checks`, `gh issue list` and `gh api --method GET`.

| Group | What it lists |
|---|---|
| Waiting for the owner | Open pull requests that are not drafts, whose head commit has at least one passed check and no check failed, cancelled or pending, and no unanswered review comment. Open issues with the label `needs-owner` (the script never sets it) |
| Running | Sessions whose card is `open` (not ended, not stale), one line per session id as `agent_sessions.py` prints it |
| Stuck | Open pull requests (drafts too) with a failed or cancelled check, named; unanswered inline review comments, a count per pull request; inbox messages pending for 30 minutes or more (`--minutes`) |

- **Could not check.** When `gh` is missing, signed out or refused, or a folder cannot be read, the group
  says `could not check …` with the reason, and the rest still prints. A group says `nothing` only when
  everything in it was read. A pull request whose checks or comments cannot be read is not listed as
  waiting.
- **Checks.** A commit with no checks, or with only skipped ones, is not green.
- **Answered** means the review thread has a reply, by anyone, bots included. A reply in the
  conversation tab does not count, and neither does resolving the thread without a reply.
- **Headless jobs** can be told apart only by their role: a session whose role starts with `job-` is
  marked `headless job`. That is the role `dispatch.py` gives its jobs once
  [#92](https://github.com/Rhynis/agentflow-lab/issues/92) is in. A job started before that looks like
  any other session: the script cannot tell.
- **Inbox.** Only the address, age (from the file's time) and `msg_id` are shown: the message files are
  not opened. Mailboxes of claude.ai chats are read without being claimed, so they are left out: the
  addresses of `~/.agentflow/claude_ai.json` (default `claude-ai`, the same list the mailbox tools use,
  [INBOX.md](INBOX.md)) plus `mailboxes` in `status.json`.
- **Cost.** Two `gh` calls per repository and two more per open pull request, one after another.

## History: sessions beyond the live lookback

The dashboard also keeps an archive, `~/.agentflow/history.sqlite3` (`AGENTFLOW_HOME` moves it), of
every Claude Code and Codex session, so a session stays visible after a restart and after its
transcript is deleted. It holds numbers, names and ids, **never prompt, reply or tool text**
([ADR 8](adr/0008-session-history.md) lists every field).

- **Filled by the dashboard.** The watcher writes each session as it reads it; after startup a
  background thread reads every other transcript on disk, so the board does not wait. Nothing is
  written while the dashboard is not running; the next start reads what is still on disk.
- **Board.** Windows of 1 h, 6 h, 24 h, 7 d, 30 d and all, or a from/to date range. A session that is
  not followed live is marked **archived**. Its follow pane shows the summary, and the full activity
  and title only while the transcript still exists ("transcript deleted by Claude Code" otherwise).
- **Large families.** A root session with more than 8 child sessions (subagents and dispatched
  implementers, nested ones included) shows its first 7 and a `+K subagents` card, so a folded family
  is never taller than one of 8 drawn whole. Click the card (or press Enter) to open the family and
  again to fold it; the choice is kept in this browser. The card counts hidden sessions that wait for
  permission, failed or work. Totals, costs, the Sessions tab and notifications are not affected.
- **History tab.** Sessions, tokens or cost per local day, by project and model. For windows shorter
  than 7 days it shows the last 30 days.
- **Command line.**

  ```bash
  python3 scripts/agent_sessions.py --since 2026-12-01                        # from the archive
  python3 scripts/agent_sessions.py --since 2026-12-01 --until 2026-12-07 --project Gasbot --json
  ```

  ```
  id8  surface  project/role  model  effort  tokens in/out/read  cost  turns  last-active
  ```

  A session's subagents are added into its line. `--open` reads the cards and cannot be combined.

### What is counted, and where

- **Once per message and tool call.** A resumed session's transcript can repeat another's messages.
  Tokens and cost count once per message id, a tool call once per `tool_use` id, and a failed one once
  per `tool_result` `tool_use_id`. A call counts with the message that made it.
- **Which session gets a copied message:** the one whose transcript has the earliest first timestamp;
  when two start at the same time, the one whose path sorts first. The dashboard and
  `scripts/agent_cost.py` read in that order, so they split alike. Before reading anything, the
  dashboard reads every Claude Code transcript once to settle this.
- **Live board** (session list and follow pane): the rule above. A copied tool call still shows in the
  activity, but raises no count, the tool boxes included.
- **Archive** (`history.sqlite3`, `agent_sessions.py --since`): the same rule; the `claims` table keeps
  who counts each message and tool call, also after the transcript is deleted.
- **Session card:** holds cost only, no tool calls or errors. Its cost is read from that session's own
  transcript and subagents, so a resumed session's card still includes the copied messages.
- **Subagents.** A session's cost and tokens include its subagents, on the live board also those only
  the archive still has (transcript deleted). `total_tools` in the API adds their tool calls; `tools`
  and `errors` stay the session's own.
- **Rows archived before this rule** are recounted at each start while their transcript exists. A row
  whose transcript is gone is left as it was, and its copies are not counted again. Nothing is deleted.
- **Not de-duplicated:** API errors copied into a resumed transcript (they have no `tool_use` id), and
  Codex sessions.

### Keeping the transcripts: `cleanupPeriodDays`

Claude Code deletes transcripts older than `cleanupPeriodDays` in a background sweep after a session
starts; the default is 30 days and the minimum 1
([settings reference](https://code.claude.com/docs/en/settings-reference.md)). By default it keeps the
transcripts of sessions started or most recently continued in Claude Desktop or Cowork past that limit
(v2.1.248 or later; not when managed settings set the value:
[the `.claude` directory](https://code.claude.com/docs/en/claude-directory.md)).

The dashboard reads that one key, in Claude Code's [precedence](https://code.claude.com/docs/en/settings.md),
and never writes a settings file:

| Level | Files read |
|---|---|
| Managed (wins) | `~/.claude/remote-settings.json` (cache of server-managed settings); else `managed-settings.json` and `managed-settings.d/*.json` in `/Library/Application Support/ClaudeCode/` (macOS), `/etc/claude-code/` (Linux) or `C:\Program Files\ClaudeCode\` (Windows) |
| Project local | `.claude/settings.local.json` at the repository root (a worktree: the main checkout's), else in the folder the session started in |
| Project | `.claude/settings.json` in the folder the session started in |
| User | `~/.claude/settings.json` (`CLAUDE_SETTINGS_FILE` moves it) |

The projects are those of the live sessions and of the transcripts the history backfill read. The note
shows the managed value, or the user's value with "a project or managed setting may override this" and
the projects whose files set another value. It appears, and can be dismissed, when a value that applies
is unset or 30 or less.

Not seen: a macOS configuration profile, the Windows registry, `--settings` on the command line, a
folder a session moved to with `/cd`, and `CLAUDE_CONFIG_DIR`.

To keep transcripts longer, add to the user settings file:

```json
{ "cleanupPeriodDays": 3650 }
```

## Where each field comes from

Hook input fields are from the [hooks reference](https://code.claude.com/docs/en/hooks.md)
(common input fields and each event's section, read 2026-12-23). A field is taken only when the
event carries it; a missing field never erases what the card already knows.

| Card field | Source | Events that carry it |
|---|---|---|
| `session_id`, `transcript_path`, `cwd` | hook input | every event |
| `permission_mode` | hook input `permission_mode` (`default` is the mode labelled Manual) | `UserPromptSubmit`, `Stop` (shown in their examples); "not all events receive this field" |
| `model` | hook input `model` | `SessionStart` (may be omitted, e.g. after `/clear`), `PreToolUse`, `Stop` (v2.1.345+) |
| `effort` | hook input `effort.level`, else `$CLAUDE_EFFORT` ("holds the same level") | `PreToolUse`, `Stop`, on models with effort |
| `context_window_size` | hook input `context_window.context_window_size` | `PreToolUse`, `Stop` (v2.1.345+) |
| `context_used_pct` | last main-chain assistant `message.usage` in the transcript (input + cache creation + cache read) ÷ window | every `Stop` |
| `surface` | transcript `entrypoint`: `claude-vscode` → `vscode`, `cli` → `cli`, `sdk-*` → `sdk` | `SessionStart`, `UserPromptSubmit` while unknown; `Stop` |
| `headless` | `$AGENTFLOW_HEADLESS`, set by `scripts/dispatch.py` for its jobs; a `SessionStart` without it clears it ([INBOX.md](INBOX.md#addresses)) | every event |
| `claude_code_version` | transcript `version` | as `surface` |
| `branch` | git in the current `cwd` when it changes (kept when that folder is not a repo); transcript `gitBranch` on `Stop` | |
| `project_dir` | the folder the session started in: `$CLAUDE_PROJECT_DIR` (docs: "the directory the session started in", set for command hooks, unchanged by `cd`), else the stored value, else the first `cwd` in the transcript, else `cwd` | every event |
| `project`, `worktree` | git in `project_dir`, when it changes (project = checkout folder name, as the inbox names it); a later `cd` (a scratchpad, `/tmp`) never renames the session | |
| `role` | `AGENTFLOW_ROLE` ([INBOX.md](INBOX.md)); the inbox also sets it from its address | every event |
| `inbox_address`, `inbox_via` | the inbox (`register()`), `channel`, `hook` or `socket` | |
| `socket` | `$CLAUDE_CODE_MESSAGING_SOCKET`, the path only, never the token ([INBOX.md](INBOX.md#socket-delivery)); a `SessionStart` without it clears it | every event |
| `started`, `updated` | set on the first write; refreshed on every write | |
| `cost_usd`, `cost_checked`, `cost_unpriced_tokens` | API-equivalent estimate for the session and its subagents from the transcript token counts, the date of the prices, and tokens with no price ([COSTS.md](COSTS.md)) | every `Stop` |
| `ended`, `end_reason` | `SessionEnd` and its `reason` (`clear`, `resume`, `logout`, `prompt_input_exit`, `other`); a later `SessionStart` (resume) clears them | |
| `name` | not filled: the session name is only in the status-line JSON (`session_name`), which this repo does not read yet ([ADR 7](adr/0007-session-cards.md)) | |

## What can be missing, and why

- **Effort and model right after start.** `SessionStart` has no effort and may omit the model;
  `UserPromptSubmit` has neither (effort comes from `$CLAUDE_EFFORT` when set). Both arrive with
  the first `Stop`, or the first tool call with `--cards-tools`. Models without effort never report it.
- **A `/model` or `/effort` change shows at the end of the next turn** (`Stop`), or at the next tool
  call with `--cards-tools`.
- **Context % lags by up to one turn**: the transcript "is written asynchronously and may lag",
  so the `Stop` hook can read the usage of the previous reply. The dashboard computes it live from
  the transcript it tails, using the card's window size.
- **Context % is of the full window.** It is `input + cache` tokens ÷ `context_window_size`. The
  status line's `used_percentage` is relative to the auto-compact window (v2.1.336+), so it can read higher.
- **Subagents** share the session id. Inside a subagent (`agent_id` in the input) model, effort and
  window are the subagent's, so the hook skips them and the card keeps the main session's.
- **Ended without `SessionEnd`.** A crash, a killed terminal or a closed VS Code window may not run
  `SessionEnd`; the card has no `ended`, and after 12 hours without an update it reads `stale`.
- **Surface outside the transcript.** `CLAUDE_CODE_ENTRYPOINT` is not documented, so it is not read.
- **Old cards.** Cards written by the inbox before #40 have only `address` and `via`; they are read
  as `inbox_address` and `inbox_via`, and their missing `project` and `role` come from the
  `project/role` address (`Gasbot/implementer`). The inbox still writes the old names for one release.
- **Rate limits** are only in the status-line JSON: out of scope. Cost is estimated from the transcript
  instead ([COSTS.md](COSTS.md)).

## Cost

A hook is a `python3` start plus one small file write (73–95 ms per event, measured in a Linux
container with Python 3.13; not measured on the Mac), under a lock because Claude
Code runs the hooks of one event in parallel. A write that changes nothing is skipped unless the
card is older than 15 s. `Stop` also reads the last 256 KiB of the transcript, and for the cost the part appended since the last
`Stop` ([COSTS.md](COSTS.md) has the timings). `PreToolUse` would
run on every tool call, so it is off by default: `Stop` already carries model, effort, window and
permission mode once per turn. `--cards-tools` installs it as an `async` hook (it never delays a
tool call) for owners who want changes to show mid-turn. The `SessionEnd` entry has no `timeout`,
so the 1.5 s exit budget is not raised.

## Privacy and safety

- A card holds only the fields above: never prompt text, message bodies, tool input, file contents
  or secrets. The cost state next to it (`sessions/.cost/`) holds message ids, model ids, timestamps and
  token counts. The transcript is read for `entrypoint`, `version`, `gitBranch` and `message.usage` only.
- Files are 0600 in a 0700 folder; symlinks, files over 64 KiB and non-objects read as "no card".
- The hook prints nothing, redirects all output, ends in `|| true` and catches every error: it never
  fails a prompt or a tool call. Nothing listens on a network port.
