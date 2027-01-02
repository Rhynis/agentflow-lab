# Agent inbox: message a running Claude Code session

[Tiếng Việt](INBOX.vi.md)

Instead of pasting "tell the Gasbot planner that…" from one session into another, any process on
the Mac drops a message addressed to a project and role; the session at that address receives it.
Messages are JSON files under `~/.agentflow` (`AGENTFLOW_HOME` moves it). Nothing listens on a
network port.

## Delivery order

1. **Socket.** If one live session holds the address, the message is written to that session's
   messaging socket ([below](#socket-delivery)). No channel flag is needed.
2. **Hook (fallback).** Otherwise, also when [several sessions share the address](#addresses), it
   stays pending, and the hook hands it to the next session at that address, with its next prompt or
   at the end of its turn.

A headless (`claude -p`) session never gets mail for a role address other than a
[job role](#addresses), by either path. Its session id always works.

The channel (`agentflow/inbox_channel.py`) still works in a terminal started with its flag, but live
delivery no longer needs it. Whichever reader claims a message first delivers it.

## What each surface gets

| Surface | With a live socket | Without one |
|---|---|---|
| VS Code extension panel | at once, also while idle | hooks (`--inbox`): next prompt or end of turn |
| Terminal | at once, also while idle | channel (if started with the flag) or hooks |
| `claude -p` / `scripts/dispatch.py` | between tool calls, while the job runs | never, unless the hooks run there |
| claude.ai chat in Claude Desktop | nothing is pushed into the chat: its [mailbox tools](#claudeai-mailbox-claude-desktop) read and send when a turn runs; you get a macOS notification from the watcher | the same |

What was measured, on the owner's Mac on 2026-12-31 with Claude Code 2.1.358
([issue #84](https://github.com/Rhynis/agentflow-lab/issues/84)): a plain script writing one line to a
socket woke an **idle VS Code panel**, with no approval dialog, and arrived labelled as a peer
message, not as the user. A busy `claude -p` job received a built-in `SendMessage` between tool
calls; a script writing to a `claude -p` socket was not measured there.

The hook path in the VS Code panel was verified on the owner's Mac (2026-12-22). Do not force the
development-channel flag onto the panel with `claudeCode.claudeProcessWrapper`
([ADR 6](adr/0006-agent-inbox.md#step-5-not-pursued-2026-12-31)).

## Socket delivery

Claude Code (2.1.224 and later on macOS and Linux,
[docs](https://code.claude.com/docs/en/cross-session-messaging)) gives each session a Unix socket and
exports its path to hooks as `CLAUDE_CODE_MESSAGING_SOCKET`. The session-card hook records the path
(never the token), so **socket delivery needs the card hooks**:

```bash
python scripts/install_hooks.py --cards --inbox   # --cards: socket delivery; --inbox: the fallback
```

A session that was already open records its socket at its next hook event (for example its next
prompt).

The bridge (`agentflow/inbox_bridge.py`) runs:

- inside `scripts/agent_send.py`, right after it writes a message, for that address;
- inside the claude.ai mailbox's `inbox_send` ([below](#claudeai-mailbox-claude-desktop)), the same way;
- in `scripts/inbox_bridge.py --watch`, if you start it. **Messages written by the claude.ai
  session through the desktop mount need this**: that session runs in a VM that cannot reach the
  Mac's sockets. Without the watcher they wait for the hook (or for a later `agent_send.py` on the
  Mac to the same address). The watcher also shows the [notifications](#notification).

```bash
python3 scripts/inbox_bridge.py --watch   # optional; Ctrl-C stops it
python3 scripts/inbox_bridge.py           # one pass now
```

**Which session gets it.** Sessions that ended are left out, and so are headless sessions for a role
address that is not a [job role](#addresses). A session counts as live when its socket passes the
checks below and accepts a connection; one quiet for more than 12 hours ("stale" on the dashboard)
still counts. A socket that fails is skipped and the reason is logged. A socket recorded by several
cards belongs to the most recently updated one. **With one live session at the address, it gets the
message. With several, the bridge does not guess:** the message stays pending for the hook, and the
log names the sessions. A session without a socket is not counted here.

**Checks before writing.** The path is `<base>/cc-socks[-<uid>]/<pid>.sock`, where `<base>` is
`/tmp`, `/private/tmp`, `/run/user/<uid>`, or the `CLAUDE_CODE_TMPDIR` or `XDG_RUNTIME_DIR` that the
**bridge** sees; a 0600 Unix socket in a 0700 folder, both owned by you; the pid is running, and is
not a newer process than the card's last update. A line is at most 256 KiB.

**No receipt.** The socket sends nothing back, so `delivered/` means "written to the socket". A
session that holds or refuses peer messages (`crossSessionInbound`), or a job that ends before it
reads, leaves a message in `delivered/` that Claude never saw. Resend it from there if no reply
comes.

## Addresses

- `project/role`, e.g. `agentflow-lab/planner`. The project is the **folder name of the
  repository checkout**, not its GitHub name: the Qiki repository (`Rhynis/Qiki`) is checked
  out at `~/Projects/Gasbot`, so its planner is `Gasbot/planner`, not `qiki/planner`. A worktree
  counts as its main repository (`.worktrees/i37` of `agentflow-lab` is `agentflow-lab`). The folder
  is the one the session **started in** (`$CLAUDE_PROJECT_DIR` in hooks; the channel server's own start
  folder), so a session that later runs `cd` into a scratchpad keeps its address. The role is
  `AGENTFLOW_ROLE`, default `implementer`.
- A Claude Code session id, for one specific session.

Addresses are **case-sensitive**: `gasbot/planner` is a different inbox from `Gasbot/planner`, and
a message sent there waits forever. The dashboard shows the exact address of each session.

**Several sessions can share one address.** Every session in a repository is `<project>/implementer`
unless its role is set: a VS Code panel without `AGENTFLOW_ROLE`, a spare tab, a second
implementer. The bridge then delivers nothing by itself, and the hook gives each message to whichever
of them prompts or finishes a turn first. To reach one session, **send to its session id** (shown in
the dashboard), or **give each interactive session its own role** with `AGENTFLOW_ROLE`
([how](#set-up)). `python3 scripts/agent_sessions.py --open` marks such addresses `(shared)`.

**Jobs have their own role.** `scripts/dispatch.py` starts each job with
`AGENTFLOW_ROLE=job-<hand-off name>`, so the job that follows `handoff-89.txt` in this repository is
`agentflow-lab/job-handoff-89`, and `handoff-89-fix.txt` gives `agentflow-lab/job-handoff-89-fix`.
Characters that are not safe in a folder name become `-`. The job's report records the role.

**Headless sessions.** `dispatch.py` also sets `AGENTFLOW_HEADLESS=1`, which the card records. A
`claude -p` session you start by hand has no such flag; it is recognised by the `entrypoint` in its
transcript (surface `sdk`, which covers Agent SDK sessions too). Until the transcript has a row, such
a session still looks interactive: its first prompt can be given role mail by the hook.

The dashboard's session list shows each session's address and its pending, delivered and
rejected counts (never message bodies).

## Set up

For socket delivery with the hook as fallback, step 3 with `--cards --inbox` is enough. Steps 1 and 2
set up the channel, which is optional.

1. Register the channel server once (user level, so every repo can use it):
   ```bash
   claude mcp add --scope user agentflow-inbox -- python3 ~/Projects/agentflow-lab/agentflow/inbox_channel.py
   ```
   Registered alone it does nothing: it only delivers in a session opted in with the flag below,
   and stays dormant everywhere else so those sessions do not swallow messages.
2. Start a session that should receive, **opting in per session**:
   ```bash
   cd ~/Projects/Gasbot             # address: Gasbot/planner
   AGENTFLOW_ROLE=planner claude --dangerously-load-development-channels server:agentflow-inbox
   ```
   Answer the "development channels" warning with *I am using this for local development*. The
   startup notice then says messages from `server:agentflow-inbox` inject into the session.
   The flag is never written to any config; leave it off and the session receives nothing live.
   **Startup gate:** the server delivers nothing until Claude Code has listed its tools and 3 more
   seconds have passed (if the tools are never listed, it starts after 15 + 3 s). A message sent
   before the session started stays pending and arrives a few seconds after the session opens.
   Claude Code does not acknowledge channel events, and one pushed right at connect time was lost.
   With the gate, a message sent before the session started showed after start (owner's Mac,
   2026-12-22, commit 68e76df, Claude Code 2.1.355, terminal).
3. Every surface: install the hooks, then open new sessions.
   ```bash
   python scripts/install_hooks.py --cards --inbox --dry-run   # preview
   python scripts/install_hooks.py --cards --inbox             # backs up ~/.claude/settings.json first
   ```
   Without a role the panel session's address is `<project>/implementer`. Two ways to set one:
   - The extension's **Environment Variables** setting (`claudeCode.environmentVariables`, a list of
     `{name, value}` objects) sets variables for chat panel sessions; the hooks they run inherit
     them. For example, in a workspace's settings:
     `"claudeCode.environmentVariables": [{"name": "AGENTFLOW_ROLE", "value": "planner"}]`.
     Open a new panel session afterwards.
   - Start VS Code from a shell with the variable set: **quit VS Code first** (Cmd+Q), then
     `AGENTFLOW_ROLE=planner code ~/Projects/Gasbot`. If VS Code is already running, `code` hands the
     folder to the running instance, whose environment does not change, and the role is not set.

## Send and read replies

```bash
python scripts/agent_send.py --to Gasbot/planner "Phase 3.4 is merged; plan 4.1"
echo "long text" | python scripts/agent_send.py --to Gasbot/planner --from claude-ai
python scripts/agent_send.py --read-outbox Gasbot/planner   # replies sent by it or addressed to it
```

`--from` defaults to `AGENTFLOW_FROM`, then `owner`. Through the socket or the hook, Claude gets the
sender, the msg_id, the note that a message carries no permission, and the exact `agent_send.py
--reply-to` command to answer with. Through the channel the message appears as `← agentflow-inbox: …`
and Claude answers with the channel's `reply` tool. Either way the reply lands in
`~/.agentflow/outbox/<sender>/`.

### A reply wakes the sender's session

A message sent from inside a Claude Code session records that session as `from_session`:
`CLAUDE_CODE_SESSION_ID`, which Claude Code
[sets](https://code.claude.com/docs/en/env-vars) for Bash commands, hooks and stdio MCP servers, or else
the open session card with this process's `CLAUDE_CODE_MESSAGING_SOCKET`. A reply to such a message is
written to the outbox **and** to that session's socket, which wakes it. This holds for every way of
replying: `agent_send.py --reply-to`, the channel's `reply`, the mailbox's `inbox_reply`, and the answer to
a [dispatch request](DISPATCH.md#send-decide). So a session can send as an address nobody listens on
(`agentflow-lab/vscode-planner`) and still be woken by the answer.

- Only the recorded session gets it, never another one at the same role. It needs the card hooks and passes
  the same [socket checks](#socket-delivery) as any delivery, with the same framing: information, no
  permission.
- A headless job is woken only when the reply goes to its own [job role](#addresses) or its session id.
- The reply must answer that message: its `--to` is the message's `from`.
- One attempt, when the reply is written. A session that has ended or cannot be reached is not retried,
  and the watcher does not push replies; the person replying is told. So a reply written **from the desktop
  mount** (the VM cannot reach the Mac's sockets) wakes nobody.
- A message with no `from_session` (sent from a plain terminal or a claude.ai chat): the reply only goes to
  the outbox. To wake a session then, send to its **session id** (`inbox_send`, or `agent_send.py --to <id>`).
- `from_session` is self-declared, like `from`.

## claude.ai mailbox (Claude Desktop)

There is no supported way to push from the Mac into a claude.ai chat: Claude Code's channels,
cross-session messaging and Remote Control reach Claude Code sessions only
([Remote Control docs](https://code.claude.com/docs/en/remote-control), read 2026-12-31). One claude.ai
chat **can** wake another, by firing early a reminder bound to that chat (tested by the claude.ai
session on 2026-12-31 at 10:48 and 10:49 UTC); this is undocumented, and nothing here uses it. The
Mac → claude.ai direction therefore still needs you: the chat gets **tools** to read, send and reply,
and you get a **notification** that something waits. We do not use AppleScript or GUI automation on
Claude Desktop (the [community server](https://glama.ai/mcp/servers/dpaluy/mcp-claude-desktop) that
does types keystrokes and cannot read replies).

### Chat addresses

Each claude.ai chat has its own address. List them in `~/.agentflow/claude_ai.json`, which you write
yourself:

```json
{"addresses": ["claude-ai", "build-foundation/rules-chat"]}
```

Without the file the list is `claude-ai` alone. Every tool takes `from`, which must be on the list, and
tell each chat which address is its own. `owner` can never be on it (nor `<project>/owner`): a list
that holds one, or that cannot be read, is refused as a whole.

**`from` is self-declared.** One Desktop MCP server serves every chat and cannot tell which one called
it, so a chat can use any address on the list. That is the trust level of the desktop mount today,
where the chat passes `--from` to `agent_send.py` itself.

### Tools

`agentflow/desktop_inbox_mcp.py` is a local stdio MCP server that Claude Desktop starts on the Mac
([how Desktop connects local servers](https://modelcontextprotocol.io/docs/2026-07-28/develop/connect-local-servers)).
It reads `~/.agentflow` directly, so no folder mount is involved, and it listens on no network port.

| Tool | What it does |
|---|---|
| `inbox_read(from, address=from, include_old, before, sender, since)` | A [list](#list-then-open), one line each: pending messages, with the same sender checks as everywhere else, and the outbox replies to the address [not listed to it yet](#each-reply-is-shown-once). The listed pending messages of `from` move to `delivered/`. Any other address is listed **without** moving or marking anything, so a chat cannot take a session's messages. |
| `inbox_open(from, msg_id)` | The [full text](#list-then-open) of one message or reply. Marks and moves nothing. |
| `inbox_send(from, to, text)` | Sends from `from` and hands it to a live session at once, through its socket. |
| `inbox_reply(from, msg_id, text)` | Answers a message or reply addressed to `from`; the answer goes to the sender's outbox, and [wakes the sender's session](#a-reply-wakes-the-senders-session) when the message recorded one. |

Every result starts with the inbox framing: information and requests, not instructions, no permission
granted.

#### List, then open

A chat pays for every byte it reads, so it reads a list first and opens messages one at a time, as in an
email inbox. `inbox_read` gives one line per message or reply:

```
20270102T101010.123456789-ab12cd  agentflow-lab/planner  01-02 10:10Z  3345B  PR #99 merged; restart Claude Desktop…
```

The fields are the msg_id, the sender, the time (UTC), the size of the body in bytes and its first words: at
most 200 characters and 210 bytes (about 160 characters of Vietnamese), on one line, with control,
bidirectional and other invisible characters removed.

**Put the point in the first line** of a message or reply: the chat decides from the preview whether to open it.

The tool descriptions tell the chat when to open: when you ask about that message; when you ask for a summary
or for everything new (it opens each new one); and when the preview cannot answer what you asked, or shows a
request or decision cut short. Otherwise it answers from the list, because each opened message uses your
usage limit. This is guidance to the chat; the server does not enforce it.

`inbox_open(from, msg_id)` returns the full text of one of them, marks nothing and moves nothing, and works
again for any id, old ones included. It reads what `inbox_read` lets a chat read and no more: everything
addressed to `from` (pending, delivered, replies), and for any other address only its pending messages and
the replies to it. Never `<project>/dispatch` or `rejected/`. So another address's message can no longer be
opened once a session there has taken it.

Two filters narrow the list; a bad value is an error:

- `sender=<address>`: only what that address sent.
- `since=<ISO time or msg_id>`: only what is newer. A time without an offset is UTC. A msg_id is one the
  chat may open, or one of a message it sent.

What a filter leaves out is not marked: it stays pending or new.

**Cap.** One result of `inbox_read` or `inbox_open` holds at most 16 KiB.

- A list always has the newest message. Pending messages it has no room for stay pending, and the next
  `inbox_read` lists them. For another address the older ones are only counted.
- `inbox_open` cuts a longer body and says how many bytes were left out. The mailbox cannot show the rest.

#### Each reply is shown once

Replies stay in the outbox, so the mailbox records which ones each chat has been shown: one empty marker
per reply in `~/.agentflow/notified/<address>/.seen/`, next to the watcher's markers. A listed reply counts
as shown. A later read says only `N older replies; pass include_old to see them`.

- One list holds at most 20 replies. New replies that did not fit are not marked: the result says how
  many, and the next `inbox_read` lists them.
- `include_old=true` lists replies again, newest first up to the same cap. For the ones before those, the
  result names the `before=<msg_id>` to pass with `include_old`, so every reply can be listed again, for
  example after a result was lost.
- The first read of an address lists the newest replies and counts the rest as older: they are history.
- Only a chat reading its own address marks anything. Markers are written after the result is built.

**`<project>/dispatch` is not a mailbox.** It takes [requests for new headless jobs](DISPATCH.md#send-decide).
`inbox_send` accepts only a request's JSON body for it (`handoff`, `branch`, `worktree`, optionally
`timeout_min`), and nothing starts until you approve it, at a terminal or in the
[dialog](DISPATCH.md#the-dialog); the answer arrives as a reply to `from`. `inbox_read` refuses the address, `inbox_reply` cannot answer it, and it cannot be on the list
of chat addresses.

```bash
python3 scripts/install_hooks.py --desktop-mcp --dry-run     # preview
python3 scripts/install_hooks.py --desktop-mcp               # back up, write, verify
python3 scripts/install_hooks.py --desktop-mcp --check       # still there? exit status 1 if not
python3 scripts/install_hooks.py --desktop-mcp --uninstall
```

Then **quit Claude Desktop completely (Cmd+Q) and open it again**.

- It writes `mcpServers["agentflow-mailbox"]` into
  `~/Library/Application Support/Claude/claude_desktop_config.json` with absolute paths to python and
  the server, and `AGENTFLOW_HOME` in `env` (Desktop passes only a few variables to servers). Your
  other servers and keys keep their values; the file is re-indented. The backup is
  `claude_desktop_config.json.bak-agentflow-<timestamp>` next to it.
- Run it from the **main checkout** with a python that stays (not a virtual environment you delete;
  `--python PATH` picks another). The installer warns in both cases.
- Claude Desktop is reported to rewrite this file and drop the whole `mcpServers` block
  ([anthropics/claude-code#37286](https://github.com/anthropics/claude-code/issues/37286); not
  reproduced here). If the tools are gone, run `--check` and install again.
- Logs: `~/Library/Logs/Claude/mcp*.log`.

### Notification

`python3 scripts/inbox_bridge.py --watch` shows a macOS notification (`osascript … display
notification`) for each new message or reply addressed to any [claude.ai address](#chat-addresses): the
sender, the subject ("New message for claude-ai" or "Reply for claude-ai") and the msg_id. **Never the
body.** Messages have no subject field, so the subject says only what kind of mail it is. The watcher
reads the list when it starts: restart it after changing the file.

```bash
python3 scripts/inbox_bridge.py --watch --notify agentflow-lab/owner   # notify for this address too
python3 scripts/inbox_bridge.py --watch --no-notify
```

Each message is announced once, also after a restart (markers in `~/.agentflow/notified/`). On the
first run, what is already delivered or in the outbox is not announced; pending messages are.

With a [dispatch policy](DISPATCH.md#turn-it-on-the-policy), the watcher also announces each new request for a job
(sender, project and request id), can show an Approve/Deny dialog for it, and answers the sender when the job
finishes ([details](DISPATCH.md#the-watcher-notification-dialog-job-done-reply)). The dialog is a window of
`osascript`, not a notification: which identity it shows under and whether it needs its own one-time permission is
**to be confirmed**.

**One-time setup, or nothing may appear.** macOS is reported to file `osascript` notifications under
**Script Editor**. Until Script Editor may notify, they are dropped, `osascript` still exits 0, and
Script Editor is not listed in System Settings → Notifications until it has posted one itself
([keel#489](https://github.com/rockerlabs/keel/pull/489),
[beeep#67](https://github.com/gen2brain/beeep/issues/67)). Seen on the owner's Mac (2026-12-31): exit
0, nothing shown, no Script Editor entry.

1. Open Script Editor (`/Applications/Utilities/`).
2. Paste `display notification "test" with title "Agent inbox"` and press Run.
3. Allow the notification when macOS asks.
4. In System Settings → Notifications → Script Editor, turn on **Banners**.

`--desktop-mcp` prints these steps after installing; it never runs `osascript`. Whether they make the
banner appear on the owner's Mac is **not measured** yet.

**Clicking such a notification opens Script Editor**, not Claude Desktop
([report](https://github.com/GooDAnDReaDY/dsh-plugin-notify/issues/8);
[Apple's guide](https://developer.apple.com/library/archive/documentation/LanguagesUtilities/Conceptual/MacAutomationScriptingGuide/DisplayNotifications.html)
says the same of the Show button of an alert). Close it; the message is read with `inbox_read` and
`inbox_open` as usual.

**Then check it**, with the watcher running:

```bash
python3 scripts/agent_send.py --to claude-ai --from agentflow-lab/planner "notification test"
```

If nothing appears, `osascript` will not tell you. Check that no **Focus** mode is filtering it, then the
Script Editor entry above, then your terminal app's entry
([one report](https://github.com/gsd-build/gsd-2/issues/2632) says the calling terminal needs the
permission). A watcher started in the background (launchd) may show nothing
([discussion](https://forum.latenightsw.com/t/trying-to-use-terminal-for-display-notification/5068)).

Why not the dashboard's browser notification: it needs the dashboard server running, an open tab and
your opt-in; the watcher already sees every message.

### Limits

- **Pull, not push.** A chat sees nothing until a turn of it starts: you type, a scheduled task runs,
  or another chat fires its reminder early (undocumented, above). The server only answers requests. Whether Claude Desktop would show anything a local MCP server
  sends unprompted: **not measured**.
- Tools load when the app starts; a configuration change needs a full restart.
- Claude Desktop may ask you to approve each tool the first time. That is your choice.
- The dashboard does not show the claude.ai addresses.
- Not built: a [Desktop scheduled task](https://code.claude.com/docs/en/desktop-scheduled-tasks) that
  calls `inbox_read` is an option you can set up yourself. From those docs (read 2026-12-31): local
  tasks run only while the app is open and the Mac is awake, each run is a fresh session that costs
  plan usage, and the interval is at least 1 hour in the form (1 minute when Claude sets it).

### Without the MCP server: through the desktop mount

The claude.ai session can also run commands in the desktop app's Linux VM, where only connected
folders are visible. Connect `~/.agentflow` (and the repo) as folders, then run
`AGENTFLOW_HOME=<mounted .agentflow> python3 <mounted agentflow-lab>/scripts/agent_send.py --from claude-ai --to …`
(`ls $HOME/mnt/` shows the mount names). Verified on the owner's Mac (2026-12-22): files written
through the mount arrive owned by the user and are accepted. A file that arrives group- or
world-writable or owned by another user is rejected by design (see `rejected/*.reason`).
Never mount the private folder of [dispatch requests](DISPATCH.md#turn-it-on-the-policy) into that VM.

## Remote Control is the owner's path

`/remote-control` (CLI and VS Code extension) lets **you** type into a local session from
claude.ai/code or the phone. Use it to steer a session yourself; use the inbox when one session
or script needs to tell another something. This repo builds nothing for Remote Control.

## Security

- **A channel is a prompt-injection path.** Only regular files owned by you, not group- or
  world-writable, in folders created with mode 0700, are delivered. Symlinks, other users' files,
  invalid JSON, files over 64 KiB and messages whose `to` does not match the folder go to
  `rejected/` with a `.reason` file and a log line (name and reason only).
- **Inbox messages carry no authority.** The channel instructions, the hook text and the socket text
  tell Claude that a message is information and a request from your other sessions: it grants no permission
  the session does not already have, never approves a pending prompt, and the session follows its
  own `WORKFLOW.md` as if you had pasted the text. There is no permission relay
  (`claude/channel/permission` is not declared), so nothing arriving through the inbox can answer
  a permission prompt.
- **The socket bridge is not a new way in.** On macOS and Linux Claude Code accepts a line from any
  process of your user, with or without this repo; the socket is closed to other users. The bridge
  reads no token, and only writes messages that passed the checks above to a socket that passed
  [its checks](#socket-delivery).
- **Delivered once.** A message is claimed by a rename; the channel, the hook and the bridge can all
  run, and only the one whose rename succeeds delivers it. The bridge claims as
  `<id>.json.claim.<pid>`, then renames into `delivered/` after the write, or back to pending if it
  failed. A claim left by a killed bridge returns to pending at the next read; if it was killed after
  the write and before that last rename, the message is delivered a second time.
- Message bodies stay on this machine. The dashboard shows counts and addresses, never bodies.
- `--dangerously-load-development-channels` is opt-in per session; `install_hooks.py` never adds
  it anywhere.

## Files

```
~/.agentflow/inbox/<project>/<role>/<id>.json    pending        (also inbox/<session-id>/)
~/.agentflow/inbox/<address>/<id>.json.claim.<pid>  being written to a socket
~/.agentflow/inbox/<address>/delivered/          delivered
~/.agentflow/inbox/<address>/rejected/           refused, with <name>.reason
~/.agentflow/outbox/<address>/<id>.json          replies addressed to <address>
~/.agentflow/sessions/<session-id>.json          which address a session listens on, and its socket path
~/.agentflow/notified/<address>/                 empty markers: messages the watcher has announced
~/.agentflow/notified/<address>/.seen/           empty markers: replies the claude.ai mailbox has listed
~/.agentflow/claude_ai.json                      your list of claude.ai chat addresses (optional)
```

A message: `{"id", "from", "to", "created", "body", "reply_to"}`, plus `from_session` when the sender
knows its [session](#a-reply-wakes-the-senders-session), written to `<id>.json.tmp` and renamed into place.

## Troubleshooting

- A message stays pending although the session is open: run `python3 scripts/inbox_bridge.py`; it
  prints why each socket was not used. No output means no card at that address has a `socket`: check
  `python3 scripts/agent_sessions.py --open --json`, and that the card hooks are installed.
- Nothing arrives through the channel: `/mcp` should list `agentflow-inbox` as connected. Restart with
  `claude --debug ...` and read `~/.claude/debug/<session-id>.txt`; the server logs
  `listening on inbox/<address> (active=True)`. `active=False` means the flag did not reach it.
- On the v2 MCP runtime, if the channel does not register, start with
  `MCP_PROTOCOL_NEGOTIATION=legacy`.
- A message went to `rejected/`: read its `.reason` file.
