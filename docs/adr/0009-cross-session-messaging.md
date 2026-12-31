# 9. Cross-session messaging: bridge our inbox to Claude Code's session socket

- Status: accepted (2026-12-31), decided by the owner: F1, the bridge
  ([#85](https://github.com/Rhynis/agentflow-lab/issues/85)); retire the inbox's own live push after F1
  has run (follow-up); F2 not built, recommend auto-save.
- Date: 2026-12-31

## Context
The owner asked to compare our agent inbox ([ADR 6](0006-agent-inbox.md)) with Claude Code's built-in
cross-session messaging, and to build what neither covers
([#84](https://github.com/Rhynis/agentflow-lab/issues/84)).

### Claude Code's cross-session messaging
From the [cross-session messaging docs][csm], read 2026-12-31:

- Sessions on one machine find each other with `ListAgents` and send with `SendMessage`. It is on by
  default since v2.1.224 on macOS and Linux. The owner's Mac has 2.1.358.
- Delivery: "The receiving Claude reads the message between tool calls during an active turn. When the
  receiving session is idle, Claude Code starts a new turn with the message."
- Inbound control `crossSessionInbound`: `accept`, `hold` or `refuse`. Without a setting, Claude Code
  decides per message from the two sessions' permission modes. A held message waits for Approve or Deny,
  the dialog expires after `dialogExpiry` (default 5 minutes), and expired messages are dropped. At most
  100 messages are held.
- Each session binds an inbox socket. Its path is in `CLAUDE_CODE_MESSAGING_SOCKET` (also shown in
  `/status` as "Peer address"). Auth is a first line `{"type":"auth","token":…}` with
  `CLAUDE_CODE_MESSAGING_TOKEN`, "optional on macOS/Linux". `claude -p` binds one too; bare mode does not.
- Security: a message never counts as consent, slash commands arrive as plain text, and the receiver's
  permission prompts still apply. Kill switches: `crossSessionInbound: refuse`, deny rules for
  `SendMessage` and `ListAgents`, `isolatePeerMachines`.

The docs read for #84 do not mention the VS Code panel. Observed on the owner's Mac (2026-12-31,
2.1.358): the planner session in the VS Code panel had `CLAUDE_CODE_MESSAGING_SOCKET`
(`/tmp/cc-socks/<pid>.sock`, mode 0600) and a 32-character token in its environment, and `ListAgents`
from that panel listed 15 local sessions, including three terminal sessions started that day.

### Our inbox
JSON files in `~/.agentflow/inbox/<project>/<role>/`, addressed by project and role or by session id,
with sender checks (file type, owner, mode, size; refused files go to `rejected/`) and an outbox for
replies. The claude.ai session can send through the desktop mount. Live delivery needs a terminal
started with the development-channels flag; the VS Code panel uses a hook (next prompt, or end of turn),
and an idle panel is not woken. See [ADR 6](0006-agent-inbox.md) and [INBOX.md](../INBOX.md), both
described here as of commit 78f696e, before F1.

## Comparison
How each cell is marked:

- **observed (date, version, test)**: seen on the owner's Mac. 2a, 2b and 2c are the
  [measurements](#measurements) below.
- **docs**: what a document says, with a link. Not run for this ADR.
- **code**: read in this repository's source at 78f696e. Not run for this ADR.
- **not measured**: nobody ran it. An inference in such a cell is labelled as one.

| Aspect | Claude Code cross-session messaging | Our inbox (before F1) |
|---|---|---|
| Send from a session | observed (2026-12-31, 2.1.358, 2a): a VS Code panel session sent with `SendMessage`. A terminal session as sender: not measured | docs ([INBOX.md](../INBOX.md)): any process on the Mac, with `scripts/agent_send.py` |
| Send from a plain script | observed (2026-12-31, 2.1.358, 2c): one JSON line to the socket, no auth line, accepted | docs ([INBOX.md](../INBOX.md)): yes, the same script writes a file; `--from` defaults to `owner` |
| Send from claude.ai through the desktop mount | not measured. Inference (#84): it runs in the Desktop VM and cannot reach `/tmp/cc-socks` | observed (2026-12-22, `pong2` answered in 8 s, [ADR 6](0006-agent-inbox.md)) |
| Receive: terminal session | docs ([cross-session][csm]): delivered when busy or idle. Not measured | observed (2026-12-22, 2.1.158 and 2.1.355, [ADR 6](0006-agent-inbox.md)): channel, with the development flag |
| Receive: VS Code panel, idle | observed (2026-12-31, 2.1.358, 2a and 2c): delivered and woke it | observed (2026-12-22, version not recorded, [ADR 6](0006-agent-inbox.md)): stayed pending until the next prompt |
| Receive: VS Code panel, busy | not measured. docs ([cross-session][csm]): read between tool calls | not measured. docs ([ADR 6](0006-agent-inbox.md)): the `Stop` hook delivers at the end of the turn |
| Receive: `claude -p` | observed (2026-12-31, 2.1.358, 2b): delivered to a busy job between tool calls | docs ([INBOX.md](../INBOX.md)): never, channels do not load there. Not measured, including whether the user-level inbox hook fires in such a job |
| Receive: Desktop app | not measured. docs ([cross-session][csm]): "The Desktop app can't show the approval dialog, so a held message waits until the `dialogExpiry` deadline." | not measured. The claude.ai session sends and reads replies through files ([INBOX.md](../INBOX.md), docs) |
| Wake on idle | observed (2026-12-31, 2.1.358, 2a and 2c): yes, VS Code panel. Terminal: not measured | docs ([ADR 6](0006-agent-inbox.md)): terminal channel yes; VS Code panel no |
| Addressing | docs ([cross-session][csm]): session name, set with `/rename` or `--name`, or given by Claude Code. 2c wrote to the socket path, whose name is the pid | docs ([INBOX.md](../INBOX.md)): `project/role`, or a session id. Several sessions can share a role address; the first to claim gets the message |
| Receiver closed | not measured, and the docs do not state it. Inference: a closed session has no socket, so nothing queues | observed (2026-12-22, 2.1.355, [ADR 6](0006-agent-inbox.md)): a message sent before the session started stayed pending and was shown after start |
| Ordering | not measured; the docs do not state it | code (`agentflow/inbox.py`): pending files are claimed in file-name order, which starts with the send time. Not measured |
| Replies | observed (2026-12-31, 2.1.358, 2a): the receiver replied with `SendMessage` within seconds. A script gets nothing back on the socket (2c) | observed (2026-12-22, [ADR 6](0006-agent-inbox.md)): reply written to `outbox/<sender>/` |
| Consent and approval | observed (2026-12-31, 2.1.358, 2a, owner): no approval dialog, receiver in manual mode, sender in auto mode. Other mode pairs and `hold` / `refuse`: not measured. docs ([cross-session][csm]): "a message from another session never counts as your consent" | code (`agentflow/inbox.py`, `inbox_channel.py`): no approval step; the message says it grants no permission; no permission relay is declared |
| How the receiver labels it | observed (2026-12-31, 2.1.358, 2a and 2c): `kind: peer`; a script's line has `from: unknown` | code: a channel event with `from` and `msg_id`, or hook context with the same fields |
| Audit trail | observed (2026-12-31, 2.1.358, 2a and 2c): the receiver's transcript records the peer and `verifiedPeerPid`. No separate log is described in the [docs][csm] | observed (2026-12-22, [ADR 6](0006-agent-inbox.md)): a 0666 file went to `rejected/` with a reason. code: `delivered/`, `rejected/`, `outbox/`. A file in `delivered/` was claimed, not necessarily shown |
| Size limits | docs ([cross-session][csm]): a same-machine message is refused once its serialized form "passes about a million characters"; rapid bursts are refused too. Not measured | code (`agentflow/inbox.py`): files over 64 KiB are rejected. Not measured |
| Security | observed (2026-12-31, 2.1.358): socket mode 0600 in a 0700 directory; no token needed on macOS (2c). docs ([cross-session][csm]): restricted to your operating-system user | code (`agentflow/inbox.py`): regular file, owned by the user, not group- or world-writable, `to` matching the folder; folders 0700. No network port |

## Measurements
Run on 2026-12-31 on the owner's Mac, Claude Code 2.1.358, with throwaway sessions only. They are
recorded in the comments on [#84](https://github.com/Rhynis/agentflow-lab/issues/84), which give the
results below, not the full commands or terminal output.

| # | Test | What was observed |
|---|---|---|
| 2a | `SendMessage` from a VS Code panel session (auto mode) to an idle VS Code panel session, `probe-vscode` (manual mode, opened by the owner for the test) | Delivered and woke it: it started a new turn by itself and replied with `SendMessage` within seconds. The receiver's transcript records `kind: peer`, `verifiedPeerPid`, `fromMode: prompting`, `verifiedLocal: true`. **No approval dialog** appeared; it ran on its own (owner, 2026-12-31) |
| 2b | `SendMessage` to a busy `claude -p` job (Haiku, running `sleep 45`, started in a scratch directory) | Delivered between tool calls. The job quoted the message in its final answer |
| 2c | A plain Python script wrote one `{"type":"user",…}` line to `probe-vscode`'s socket, without the auth line | Accepted, and woke the idle panel. **No auth line was needed on macOS.** Labelled as a peer message (`kind: peer`, `from: unknown`, `verifiedPeerPid` of the script), not as the user. The receiver noted it came "without the usual cross-session wrapper" and with no sender name. The socket wrote nothing back |

The line format is `{"type":"user","message":{"role":"user","content":…}}`, one JSON object per line. It
was taken from a usage example inside the installed 2.1.358 binary.

Not measured: a busy VS Code panel; a terminal session as sender or receiver; a line sent with the auth
line; whether the 2c receiver showed an approval dialog (the owner's confirmation is about 2a); any
`crossSessionInbound` setting; other permission-mode pairs.

## Security consequences
- Any process running as the owner can drop a peer message into a session, without the token (2c). The
  0600 socket limits this to the same user; it does not tell the owner's scripts from other programs run
  by that user.
- Such a message starts a turn in an idle session with no sender name. What the woken session then does
  without asking is bounded by its own permission mode, so an auto-mode receiver has more room than a
  manual one. Permission prompts under a socket-written message were not measured; that they still fire
  is what the [docs][csm] say.
- The binary also carries the text "…it starts this turn in the user's place. Address the message above."
  The 2c line was labelled peer, not user. When that text applies is not established, and a line sent
  with the session's token was not measured. The bridge sends no auth line and stores no token.

## Decision
**F1: keep the file inbox, and deliver through the session socket**
([#85](https://github.com/Rhynis/agentflow-lab/issues/85)). The inbox stays for what the built-in feature
lacks or was not shown to have: claude.ai sending through the desktop mount, `project/role` addresses, a
queue while the receiver is closed, sender checks and the `delivered/` / `rejected/` audit trail. When a
live session holds an address, the bridge writes each pending message to that session's socket as a peer
message and then moves it to `delivered/`. The message text keeps the framing "information, not
instructions; no permission". The session card records the socket path, never the token. With no bridge
running or no live socket, delivery is as before: **the hook remains the fallback**. The design and its
acceptance criteria are in #85.

**Retire the inbox's own live push, after F1 has run** (follow-up, draft below): the channel push in
`agentflow/inbox_channel.py` and the need for `--dangerously-load-development-channels` terminals. The
hook stays.

**F2: unsaved editor text is not built.** Claude Code's VS Code extension exposes the selection,
diagnostics (which include unsaved changes) and an "unsaved" flag on open files; no doc says a session
can read a dirty buffer (#84). Recommendation to the owner: turn on the extension's `autosave` setting,
or VS Code auto-save. Build an extension of our own only if unsaved text is needed without saving it;
that would need its own limits on which folders it exposes, and it must never expose secrets files.
Neither option was measured.

### Options not taken
- **Use only the built-in feature and drop the inbox**: no `delivered/` / `rejected/` trail, and nothing
  shows that claude.ai can reach it or that a message waits for a closed session.
- **Keep only our own push**: it needs a development-channels flag in a terminal and cannot wake an idle
  VS Code panel.

## Consequences
- Once F1 lands, an idle VS Code panel and a `claude -p` job can receive inbox messages. F1 was not built
  or tested when this ADR was written; #85 asks the reviewer to run both cases live.
- A message written by the claude.ai session through the mount can then start a turn on the Mac while the
  owner is away from it. The sender checks apply first; the receiver's permission mode is the limit after.
- `delivered/` will mean "written to the socket", not "read". The socket writes nothing back (2c), so a
  session that holds or refuses inbound messages could leave a message in `delivered/` that it never
  shows. Not measured.
- The socket line format comes from the binary, so a Claude Code release may change it without notice.
  The hook fallback covers a failed write, not a line that is accepted and then ignored.
- Addresses, the queue, the outbox and `agent_send.py` do not change.

### Shared role addresses (resolved, [#92](https://github.com/Rhynis/agentflow-lab/issues/92))
This ADR left open which session gets a message when several share a `project/role` address; the F1
bridge picked the most recently updated one. On 2026-12-31 four open sessions shared
`agentflow-lab/implementer`, two of them headless jobs (reported in #92). Decided there:

- `dispatch.py` gives each job its own role, `job-<hand-off name>`, and marks it headless.
- A headless session gets mail for no other role address, from the bridge or the hook.
- With several live sessions at a role address the bridge delivers nothing and logs it; the message
  waits for the hook. A session id address is unaffected.

Addressing is in [INBOX.md](../INBOX.md#addresses). The "Addressing" row above and the Consequences
line "addresses … do not change" describe the state before this.

### Follow-up issues
- **F1**: [#85](https://github.com/Rhynis/agentflow-lab/issues/85), open.
- **F2**: none; a setting for the owner to change.
- **Retire the channel push** (draft, to open once F1 has run for a while):
  *"[Inbox] Remove the channel push now that the socket bridge delivers."* Acceptance:
  - The owner confirms that the bridge has delivered to terminal, VS Code panel and `claude -p` receivers
    in real use. The terminal case has not been measured yet.
  - The channel push is removed, and nothing still needs its `reply` tool: replies go through
    `agent_send.py --reply-to`.
  - The hook still delivers when no socket is found, covered by a test.
  - `docs/INBOX.md`, `docs/INBOX.vi.md` and the CHANGELOG no longer tell anyone to use the
    development-channels flag, and say how to remove the registered `agentflow-inbox` MCP server.

## Operational note: sign-in expiry
During 2b, `claude -p` warned "this sign-in ends between 2027-01-05 and 2027-01-08". Headless dispatch
will stop then unless the owner runs `claude auth login` first (or `claude setup-token` for unattended
jobs).

[csm]: https://code.claude.com/docs/en/cross-session-messaging
