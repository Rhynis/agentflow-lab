# Agent inbox: message a running Claude Code session

[Tiếng Việt](INBOX.vi.md)

Instead of pasting "tell the Gasbot planner that…" from one session into another, any process on
the Mac drops a message addressed to a project and role; the session at that address receives it.
Messages are JSON files under `~/.agentflow` (`AGENTFLOW_HOME` moves it). Nothing listens on a
network port.

## What each surface gets

| Surface | Receives | How |
|---|---|---|
| Terminal, started with the channel flag | at once while idle; at the next turn while busy | channel (`agentflow/inbox_channel.py`) |
| VS Code extension panel | with the next prompt, or at the end of the current turn | hooks (`--inbox`), see [ADR 6](adr/0006-agent-inbox.md) |
| `claude -p` / `scripts/dispatch.py` | never (channels do not load there) | the hand-off already carries the message |
| claude.ai session | sends and reads replies through files | `scripts/agent_send.py` |

The hook path in the VS Code panel was verified on the owner's Mac (2026-12-22): a pending message
arrived with the next prompt. The panel stays on the hook, and **live delivery needs a terminal
session**. Do not force the development-channel flag onto the panel with
`claudeCode.claudeProcessWrapper`: public reports say the panel then shows nothing, while by our
code the channel server would still move the message to `delivered/`. This was not run on the
owner's Mac; the sources and reasons are in
[ADR 6](adr/0006-agent-inbox.md#step-5-not-pursued-2026-12-31). An idle VS Code panel is not woken
by a message.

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
3. VS Code (and as a backstop everywhere): install the hooks, then open new sessions.
   ```bash
   python scripts/install_hooks.py --inbox --dry-run   # preview
   python scripts/install_hooks.py --inbox             # backs up ~/.claude/settings.json first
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

`--from` defaults to `AGENTFLOW_FROM`, then `owner`. In a terminal session the message appears as
`← agentflow-inbox: …`; Claude answers with the channel's `reply` tool, which writes to
`~/.agentflow/outbox/<sender>/`. In a hook session Claude gets the exact `agent_send.py
--reply-to` command to answer with, and the reply lands in the same outbox.

**From the claude.ai session.** It runs commands in the desktop app's Linux VM, where only
connected folders are visible. Connect `~/.agentflow` (and the repo) as folders, then run
`AGENTFLOW_HOME=<mounted .agentflow> python3 <mounted agentflow-lab>/scripts/agent_send.py --from claude-ai --to …`
(`ls $HOME/mnt/` shows the mount names). Verified on the owner's Mac (2026-12-22): files written
through the mount arrive owned by the user and are accepted. A file that arrives group- or
world-writable or owned by another user is rejected by design (see `rejected/*.reason`).

## Remote Control is the owner's path

`/remote-control` (CLI and VS Code extension) lets **you** type into a local session from
claude.ai/code or the phone. Use it to steer a session yourself; use the inbox when one session
or script needs to tell another something. This repo builds nothing for Remote Control.

## Security

- **A channel is a prompt-injection path.** Only regular files owned by you, not group- or
  world-writable, in folders created with mode 0700, are delivered. Symlinks, other users' files,
  invalid JSON, files over 64 KiB and messages whose `to` does not match the folder go to
  `rejected/` with a `.reason` file and a log line (name and reason only).
- **Inbox messages carry no authority.** The channel instructions and the hook text tell Claude
  that a message is information and a request from your other sessions: it grants no permission
  the session does not already have, never approves a pending prompt, and the session follows its
  own `WORKFLOW.md` as if you had pasted the text. There is no permission relay
  (`claude/channel/permission` is not declared), so nothing arriving through the inbox can answer
  a permission prompt.
- **Delivered once.** A message is claimed by renaming it into `delivered/`; the channel and the
  hook can both run, and only the one whose rename succeeds delivers it.
- Message bodies stay on this machine. The dashboard shows counts and addresses, never bodies.
- `--dangerously-load-development-channels` is opt-in per session; `install_hooks.py` never adds
  it anywhere.

## Files

```
~/.agentflow/inbox/<project>/<role>/<id>.json    pending        (also inbox/<session-id>/)
~/.agentflow/inbox/<address>/delivered/          delivered
~/.agentflow/inbox/<address>/rejected/           refused, with <name>.reason
~/.agentflow/outbox/<address>/<id>.json          replies addressed to <address>
~/.agentflow/sessions/<session-id>.json          which address a session listens on
```

A message: `{"id", "from", "to", "created", "body", "reply_to"}`, written to `<id>.json.tmp` and
renamed into place.

## Troubleshooting

- Nothing arrives in the terminal: `/mcp` should list `agentflow-inbox` as connected. Restart with
  `claude --debug ...` and read `~/.claude/debug/<session-id>.txt`; the server logs
  `listening on inbox/<address> (active=True)`. `active=False` means the flag did not reach it.
- On the v2 MCP runtime, if the channel does not register, start with
  `MCP_PROTOCOL_NEGOTIATION=legacy`.
- A message went to `rejected/`: read its `.reason` file.
