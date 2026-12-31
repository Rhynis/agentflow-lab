# Agent inbox: message a running Claude Code session

[Tiếng Việt](INBOX.vi.md)

Instead of pasting "tell the Gasbot planner that…" from one session into another, any process on
the Mac drops a message addressed to a project and role; the session at that address receives it.
Messages are JSON files under `~/.agentflow` (`AGENTFLOW_HOME` moves it). Nothing listens on a
network port.

## Delivery order

1. **Socket.** If a live session holds the address, the message is written to that session's
   messaging socket ([below](#socket-delivery)). No channel flag is needed.
2. **Hook (fallback).** Otherwise it stays pending, and the hook hands it to the next session at
   that address, with its next prompt or at the end of its turn.

The channel (`agentflow/inbox_channel.py`) still works in a terminal started with its flag, but live
delivery no longer needs it. Whichever reader claims a message first delivers it.

## What each surface gets

| Surface | With a live socket | Without one |
|---|---|---|
| VS Code extension panel | at once, also while idle | hooks (`--inbox`): next prompt or end of turn |
| Terminal | at once, also while idle | channel (if started with the flag) or hooks |
| `claude -p` / `scripts/dispatch.py` | between tool calls, while the job runs | never, unless the hooks run there |
| claude.ai session | sends and reads replies through files (`scripts/agent_send.py`) | the same |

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
- in `scripts/inbox_bridge.py --watch`, if you start it. **Messages written by the claude.ai
  session through the desktop mount need this**: that session runs in a VM that cannot reach the
  Mac's sockets. Without the watcher they wait for the hook (or for a later `agent_send.py` on the
  Mac to the same address).

```bash
python3 scripts/inbox_bridge.py --watch   # optional; Ctrl-C stops it
python3 scripts/inbox_bridge.py           # one pass now
```

**Which session gets it.** Sessions that ended are left out. Among the others at the address, the one
whose card was updated most recently wins: it is the last one that did something. A session quiet for
more than 12 hours ("stale" on the dashboard) still counts while its socket is live. If that socket
fails a check or nobody listens on it, the next card is tried, and the reason is logged. A socket
recorded by several cards belongs to the most recently updated one.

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

**Several sessions can share one address.** Every implementer in a repository is
`<project>/implementer` unless its role is set, so two implementers in the same repo listen on the
same inbox. The first session to claim a message gets it and no other session sees it. To reach one
specific session, send to its session id (shown in the dashboard), or give each session its own role.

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
`~/.agentflow/outbox/<sender>/`; a reply is not pushed through a socket.

**From the claude.ai session.** It runs commands in the desktop app's Linux VM, where only
connected folders are visible. Connect `~/.agentflow` (and the repo) as folders, then run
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
```

A message: `{"id", "from", "to", "created", "body", "reply_to"}`, written to `<id>.json.tmp` and
renamed into place.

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
