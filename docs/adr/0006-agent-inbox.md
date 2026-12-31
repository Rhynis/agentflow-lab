# 6. Agent inbox: a channel in the terminal, a hook in VS Code

- Status: accepted (2026-12-31): the hook is the VS Code path, and live delivery needs a terminal
  session. Terminal channel and VS Code panel hook verified on the owner's Mac on 2026-12-22; live
  push in the panel (step 5 below) is not pursued. Revisit if channels support reaches the extension.
- Date: 2026-12-17

## Context
The owner runs several Claude Code sessions (planner/reviewer and implementers, in the VS Code
extension and in terminals) and a Claude session in the claude.ai app. A message from one to
another goes through the owner by hand. The claude.ai session reaches the Mac only by writing
files into folders connected through the desktop app; it cannot reach a `localhost` port. So
the transport is files, and the question is how a file becomes text in a running session.

What the Claude Code docs say (read 2026-12-17: `channels.md`, `channels-reference.md`,
`mcp.md`, `env-vars.md`, `hooks-guide.md`):

- **Channels** are the only documented way to push text into a running session: a stdio MCP
  server declares `capabilities.experimental['claude/channel']` and sends
  `notifications/claude/channel` with `{content, meta}`. Events that arrive while Claude is busy
  are delivered together at its next turn. Research preview.
- Custom channels are not on the allowlist and need
  `claude --dangerously-load-development-channels server:<name>` in an **interactive** session.
  "If you pass it in non-interactive mode with `-p` or through the Agent SDK, Claude Code
  ignores the flag and the channel doesn't register."
- The docs show the channel flags **only for the CLI**. Nothing says whether the VS Code
  extension can load a development channel. The hooks guide groups "Claude Desktop, the VS Code
  extension, and other hosts that answer permission requests through the Agent SDK", which hints
  that the flag may be ignored there too. A hint, not a result.
- A server that is configured but not opted in as a channel still starts, and Claude Code
  "drops the events silently". A naive server registered at user level would therefore claim
  messages in every VS Code session and lose them.
- On the v2 MCP client runtime, a channel server that negotiates protocol revision 2026-07-28
  is not registered as a channel. `MCP_PROTOCOL_NEGOTIATION=legacy` keeps every server on the
  earlier handshake.
- `CLAUDE_CODE_SESSION_ID` is set for stdio MCP servers and hooks, so both can serve a
  per-session inbox.
- Hooks run in every surface. `UserPromptSubmit` can add `hookSpecificOutput.additionalContext`;
  a `Stop` hook can return `{"decision": "block", "reason": ...}` and the session keeps working
  on the reason (`stop_hook_active` tells the hook it already did; there is a block cap of 8).
  Neither wakes an idle session.

## Decision
- **Terminal = channel.** `agentflow/inbox_channel.py` is a stdio MCP server, stdlib only, with a
  hand-written JSON-RPC loop (initialize, ping, tools/list, tools/call): five methods do not
  justify the `mcp` package and its dependency tree. It declares `claude/channel` and a `reply`
  tool, never `claude/channel/permission`, and never negotiates 2026-07-28.
- The server claims messages **only when its parent `claude` process was started with
  `server:agentflow-inbox` on a channels flag** (read from `ps`), or with
  `AGENTFLOW_INBOX_ACTIVE=1`. Otherwise it stays dormant, so a session that cannot show the
  events never swallows them.
- **Startup gate.** The first claim waits for Claude Code's first `tools/list` on this server, then
  3 s more (`GRACE_S`); if no `tools/list` arrives within 15 s (`READY_TIMEOUT_S`), the grace starts
  anyway. Until then messages stay pending. Reason: on the owner's Mac (Claude Code 2.1.158, head
  09505c8) a message pending at startup was claimed in the same second as `notifications/initialized`
  and never shown; channel events have no acknowledgement, so a claim before the session can show
  the event loses the message. An MCP client lists a server's tools after `initialized`,
  once it has wired the server into the session, so the first `tools/list` comes later than
  `initialized` and is a better readiness signal; the grace
  covers the rest of session startup, and the timeout keeps delivery going if a client never lists
  tools. This is a heuristic, not a documented readiness signal: the Mac re-run (start a session
  with one message already pending) passed once, on 68e76df (below).
- **VS Code panel = hook.** `python scripts/install_hooks.py --inbox` adds a
  `UserPromptSubmit` hook (messages arrive with the owner's next prompt) and a `Stop` hook that
  blocks the stop once when a message is pending (messages that arrived during a turn are handled
  before the session goes idle). Both run `scripts/inbox_hook.py`.
- Both paths claim a message by renaming it into `delivered/`; only the process whose rename
  succeeds delivers it, so a message is never delivered twice.

## Verification on the owner's Mac
Run 2026-12-22 on head 09505c8 (Claude Code 2.1.158, terminal): startup notice
`Listening for channel messages from: server:agentflow-inbox`; live round trip passed (claimed
within 5 s, reply in `outbox/claude-ai/` 8 s after sending, message written by the claude.ai session
through the desktop mount accepted); the 0666 file was rejected with
`group- or world-writable (mode 0666)`. A message pending at startup was lost, which led to the
startup gate above.

Run 2026-12-22 on head 68e76df, reported in the owner's
[comment on PR #38](https://github.com/Rhynis/agentflow-lab/pull/38#issuecomment-7947760972),
which says all four acceptance steps of #37 pass:

- **Startup gate** (Claude Code 2.1.355, terminal): `pong3`, sent before the session started,
  showed in the session after start, and the reply reached `outbox/owner` (10:40:57Z). The
  earlier loss is fixed.
- **Live round trip**: `pong2`, sent from the claude.ai session through the desktop mount, was
  answered in 8 s.
- **0666 rejection**: the file landed in `rejected/` with `group- or world-writable (mode 0666)`.
- **VS Code panel, hook fallback** (VS Code, extension and Claude Code versions not recorded):
  after `install_hooks.py --inbox`, a message to `agentflow-lab/implementer` stayed pending while
  no panel prompt ran. In a new panel session the first prompt `hi` got "Hi! pong4", the file
  moved to `delivered/`, and the session registered `via: hook`. This is steps 6 and 7 below.

The comment gives a Claude Code version for the startup gate only. Its round-trip and 0666
results match those of the 09505c8 run above (2.1.158), and it does not say they were repeated
on 68e76df.

**Step 5 (live push in the VS Code panel) was not run on this Mac** and is not pursued (see
[below](#step-5-not-pursued-2026-12-31)). No result is recorded for step 4 (VS Code integrated
terminal), or for delivery by the `Stop` hook at the end of a turn.

The implementer of #37 ran none of these steps: it worked in a Linux container where `claude`
(2.1.348) could not reach `platform.claude.com` ("Unable to connect to Anthropic services ...
ERR_PROXY_TUNNEL"), and there is no VS Code there. The steps it wrote for the Mac, in order, kept
as written (step 5 was later dropped):

1. Register once: `claude mcp add --scope user agentflow-inbox -- python3 ~/Projects/agentflow-lab/agentflow/inbox_channel.py`
2. Terminal: `cd ~/Projects/agentflow-lab && AGENTFLOW_ROLE=planner claude --dangerously-load-development-channels server:agentflow-inbox`.
   Expect the dim notice "Channels (experimental) messages from server:agentflow-inbox inject
   directly in this session"; `/mcp` lists `agentflow-inbox` as connected.
3. Another terminal: `python scripts/agent_send.py --to agentflow-lab/planner "reply with the word pong"`.
   Expect `← agentflow-inbox: reply with the word pong` within 2 s while idle, then
   `python scripts/agent_send.py --read-outbox agentflow-lab/planner` prints `pong`.
   If nothing arrives: restart with `MCP_PROTOCOL_NEGOTIATION=legacy` and with `--debug`, and
   read `~/.claude/debug/<session-id>.txt`.
4. VS Code integrated terminal: repeat step 2 there. It is the same CLI, so it should behave as
   step 2; record it anyway.
5. VS Code extension panel. The extension settings page (`vs-code-settings.md`, read 2026-12-22)
   lists no setting for extra command-line arguments. The only launch hook is
   `claudeCode.claudeProcessWrapper`, an executable that receives the bundled binary path as its
   first argument. To try it: point it at a small script that runs
   `exec "$@" --dangerously-load-development-channels server:agentflow-inbox`, open a new panel
   session, repeat step 3, and record what happened (notice, `/mcp`, event, or an error because
   the development-channel confirmation dialog cannot be shown in the panel). Remove the setting
   afterwards.
6. Fallback check in the panel: `python scripts/install_hooks.py --inbox`, open a new panel
   session, send a message as in step 3, then type any prompt: the message must appear as context
   and move to `~/.agentflow/inbox/agentflow-lab/<role>/delivered/`.
7. Dormancy: in a panel session without the flag, `ls ~/.agentflow/inbox/agentflow-lab/<role>/`
   must still show the message until the hook delivers it (the channel server left it alone).

## Step 5: not pursued (2026-12-31)
The `claudeCode.claudeProcessWrapper` route is not tried. **It was not run on this Mac**: the reasons
come from public reports and docs read on 2026-12-31
([issue #39](https://github.com/Rhynis/agentflow-lab/issues/39)) and from our own code.

- [anthropics/claude-code#79311](https://github.com/anthropics/claude-code/issues/79311) (VS Code
  extension 2.1.215, Windows): a wrapper put the flag on the panel's `claude` process. The channel
  server consumed the message and emitted the notification, but nothing appeared in the panel and
  the agent did not respond. Closed as not planned (by a bot, for inactivity).
- [anthropics/claude-code#90048](https://github.com/anthropics/claude-code/issues/90048) (Claude
  Code and extension 2.1.247, macOS): the flag reached the process and the MCP server connected,
  but inbound notifications never surfaced. The author gives as the likely cause that registration
  needs a full-screen confirmation dialog, which `--output-format stream-json` has nowhere to draw.
  Closed as not planned (by a bot, for inactivity).
- [Channels reference](https://code.claude.com/docs/en/channels-reference): "Run the development
  flag in an interactive session, where Claude Code can show the confirmation prompt. If you pass
  it in non-interactive mode with `-p` or through the Agent SDK, Claude Code ignores the flag and
  the channel doesn't register." It also describes the "Development channels warning" dialog at
  startup. Neither it nor the [channels page](https://code.claude.com/docs/en/channels) mentions
  VS Code or `claudeProcessWrapper`, so applying this to the panel is our inference.
- Our own risk, from reading the code (not run): `inbox_channel.py` claims messages when the
  arguments of its parent `claude` process carry `server:agentflow-inbox` on a channels flag. A
  wrapper puts it there, so the server would move to `delivered/` a message that the panel never
  shows, and the hook would no longer find it pending.
- A third-party project claims that a wrapper bridge works in VS Code. That is unverified, and it
  contradicts #90048.

The hook is therefore the VS Code path, and live delivery needs a terminal session. Revisit if
channels support reaches the extension.

## Consequences
- In a terminal opted in with the flag, a message arrives at once (or at the next turn if busy).
  In the VS Code panel it arrives with the next prompt or at the end of the current turn; an idle
  panel is not woken.
- `claude -p` runs (dispatch) never receive inbox messages; dispatch already passes the hand-off.
- The project part of an address is the **checkout folder name**, not the GitHub repository name
  (Qiki, `Rhynis/Qiki`, lives in `~/Projects/Gasbot`, so its planner is `Gasbot/planner`),
  and addresses are case-sensitive. A message to a wrong address waits in an inbox nobody reads.
- Several sessions can share an address (every implementer of a repo is `<project>/implementer`
  by default). The first to claim a message gets it; the session-id address reaches one session.
- A panel session's role comes from its environment: the extension's `claudeCode.environmentVariables`
  setting, or VS Code started from a shell with `AGENTFLOW_ROLE` set. `AGENTFLOW_ROLE=planner code .`
  does nothing while VS Code is already running, because `code` hands the folder to the running
  instance.
- Inbox messages are a prompt-injection path: only regular files owned by the user, not group-
  or world-writable, in 0700 folders are delivered; the rest go to `rejected/` with a reason. No
  network port is opened.

## Addendum (2026-12-31): delivery through the session socket
Claude Code now gives each session a messaging socket, and on the owner's Mac a line written to it
woke an idle VS Code panel (issue #84). The inbox keeps its files, addresses, checks and audit trail,
and delivers through that socket when a live session holds the address (issue #85,
`agentflow/inbox_bridge.py`); the hook is the fallback, and live delivery no longer needs the channel
flag. This changes the two consequences above about idle panels and `claude -p` runs. The comparison
with the built-in feature and the reasons are in ADR 9 (`0009-cross-session-messaging.md`, written
separately). Removing the channel server and the hook is not decided here.
