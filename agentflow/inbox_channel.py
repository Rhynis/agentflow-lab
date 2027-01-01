r"""Agent inbox channel: a stdio MCP server that pushes inbox messages into a running Claude Code session.

Register it once, then opt in per session (docs/INBOX.md):

  claude mcp add --scope user agentflow-inbox -- python3 /path/to/agentflow-lab/agentflow/inbox_channel.py
  AGENTFLOW_ROLE=planner claude --dangerously-load-development-channels server:agentflow-inbox

It listens on inbox/<project>/<role>/ (project = the git repository of the session's folder, a worktree
resolved to its main repository) and on inbox/<session-id>/, polls once a second, and sends every new
message as `notifications/claude/channel` with meta {msg_id, from, reply_to}. The `reply` tool writes
to outbox/<sender>/ and wakes the sender's session when the message recorded one (agentflow/inbox_wake.py).
It never declares `claude/channel/permission`, so nothing that arrives through the
inbox can answer a permission prompt.

Startup gate: Claude Code does not acknowledge channel events, and an event sent right after
`notifications/initialized` was lost on the owner's Mac (a message pending at startup was claimed and
never shown). So the first claim waits until Claude Code has listed this server's tools (its first
`tools/list`) and then GRACE_S more; if no `tools/list` comes within READY_TIMEOUT_S, it starts anyway.
Messages stay pending in the inbox until then.

A session that has this server configured but was not started with the channel flag drops channel
events silently, so the server only claims messages when its parent `claude` process was started with
`server:agentflow-inbox` on a channels flag (or AGENTFLOW_INBOX_ACTIVE=1). Otherwise it stays dormant and
the UserPromptSubmit hook (scripts/inbox_hook.py) delivers instead.

Minimal JSON-RPC 2.0 over newline-delimited stdio, stdlib only: initialize, ping, tools/list, tools/call.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import IO, Any

if __package__ in (None, ""):  # run as a script by Claude Code: make `agentflow` importable
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agentflow import inbox, inbox_wake  # noqa: E402

logger = logging.getLogger("agentflow.inbox_channel")

NAME = "agentflow-inbox"
VERSION = "0.1.0"
POLL_S = 1.0
GRACE_S = 3.0  # after the first tools/list, before the first claim
READY_TIMEOUT_S = 15.0  # start the grace anyway if Claude Code never lists the tools
# Revisions this server speaks. 2026-07-28 is left out on purpose: Claude Code does not register a
# channel server that negotiates it (docs: mcp.md, "Push messages with channels").
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
FALLBACK_PROTOCOL = "2025-06-18"
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602

INSTRUCTIONS = (
    f'Messages from the agent inbox arrive as <channel source="{NAME}" msg_id="..." from="..." reply_to="...">. '
    + inbox.PREAMBLE
    + " To answer one, call the reply tool with its msg_id and your text; the reply goes to the sender's outbox."
)

REPLY_TOOL = {
    "name": "reply",
    "description": "Reply to an agent inbox message. The reply is written to the sender's outbox on this machine.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "msg_id": {"type": "string", "description": "The msg_id attribute of the <channel> tag you answer"},
            "text": {"type": "string", "description": "The reply"},
        },
        "required": ["msg_id", "text"],
    },
}


def loaded_as_channel() -> bool:
    """Tell whether the parent claude process opted this server in as a channel."""
    if os.getenv("AGENTFLOW_INBOX_ACTIVE") == "1":
        return True
    try:
        args = subprocess.run(
            ["ps", "-ww", "-o", "args=", "-p", str(os.getppid())], capture_output=True, text=True, timeout=2, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return f"server:{NAME}" in args and "channels" in args


def channel_event(msg: inbox.Message) -> dict[str, Any]:
    """Build the notification that pushes one message into the session."""
    return {
        "jsonrpc": "2.0",
        "method": "notifications/claude/channel",
        "params": {
            "content": msg["body"],
            "meta": {"msg_id": msg["id"], "from": msg["from"], "reply_to": msg.get("reply_to") or ""},
        },
    }


class InboxChannel:
    """One channel server: answers JSON-RPC requests and pushes inbox messages."""

    def __init__(
        self,
        address: str,
        session_id: str | None,
        out: IO[str],
        active: bool = True,
        gate: tuple[float, float] = (GRACE_S, READY_TIMEOUT_S),
    ) -> None:
        """Serve the inbox of address (and of session_id, if given), writing JSON-RPC to out; gate = (grace, ready timeout)."""
        self.addresses = [address] + ([session_id] if session_id and inbox.is_address(session_id) else [])
        self.address, self.out, self.active = address, out, active
        self.senders: dict[str, str] = {}  # msg_id -> sender, for messages this server delivered
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._listed = threading.Event()  # set by the first tools/list: Claude Code has the server wired up
        self.gate = gate
        self._thread: threading.Thread | None = None

    def write(self, obj: dict[str, Any]) -> None:
        """Send one JSON-RPC message on its own line."""
        with self._lock:
            self.out.write(json.dumps(obj) + "\n")  # ASCII-safe whatever the locale
            self.out.flush()

    def poll(self) -> int:
        """Claim every pending message and push it; return how many were pushed."""
        n = 0
        for address in self.addresses:
            for msg in inbox.claim_pending(address):
                self.senders[msg["id"]] = msg["from"]
                self.write(channel_event(msg))
                n += 1
        return n

    def _watch(self) -> None:
        grace, ready_timeout = self.gate
        self._listed.wait(ready_timeout)
        if self._stop.wait(grace):
            return
        while True:
            try:
                self.poll()
            except OSError:
                logger.exception("inbox poll failed")
            if self._stop.wait(POLL_S):
                return

    def start(self) -> None:
        """Start polling in the background (only when loaded as a channel)."""
        if not self.active:
            logger.warning("%s: not loaded as a channel; leaving messages for the hook", NAME)
            return
        if self._thread is None:
            self._thread = threading.Thread(target=self._watch, name="inbox-poll", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Stop polling."""
        self._stop.set()
        self._listed.set()  # wake a thread still waiting at the startup gate
        if self._thread:
            self._thread.join(timeout=2 * POLL_S)

    def initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        """Answer initialize: declare the channel and the reply tool, never the permission relay."""
        asked = params.get("protocolVersion")
        return {
            "protocolVersion": asked if asked in PROTOCOLS else FALLBACK_PROTOCOL,
            "capabilities": {"experimental": {"claude/channel": {}}, "tools": {}},
            "serverInfo": {"name": NAME, "version": VERSION},
            "instructions": INSTRUCTIONS,
        }

    def list_tools(self, _params: dict[str, Any]) -> dict[str, Any]:
        """Answer tools/list and open the first half of the startup gate."""
        self._listed.set()
        return {"tools": [REPLY_TOOL]}

    def call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        """Run the reply tool."""
        args = params.get("arguments") or {}
        if params.get("name") != "reply":
            return _tool_error(f"unknown tool {params.get('name')!r}")
        msg_id, text = args.get("msg_id"), args.get("text")
        if not isinstance(msg_id, str) or not isinstance(text, str) or not text.strip():
            return _tool_error("reply needs msg_id and non-empty text")
        to = self.senders.get(msg_id)
        if to is None:
            return _tool_error(f"no message {msg_id!r} was delivered to this session")
        path, asked, woken = inbox_wake.reply(to, text, self.address, msg_id, from_session=inbox_wake.sender_session())
        note = inbox_wake.outcome(asked, woken)
        return {"content": [{"type": "text", "text": f"sent to outbox/{to} as {path.stem}" + (f"; {note}" if note else "")}]}

    def handle(self, req: dict[str, Any]) -> dict[str, Any] | None:
        """Answer one JSON-RPC message; notifications get no answer."""
        method, params = req.get("method"), req.get("params") or {}
        if "id" not in req:
            if method == "notifications/initialized":
                self.start()
            return None
        handlers = {
            "initialize": self.initialize,
            "ping": lambda _p: {},
            "tools/list": self.list_tools,
            "tools/call": self.call_tool,
        }
        handler = handlers.get(str(method))
        if handler is None:
            return {"jsonrpc": "2.0", "id": req["id"], "error": {"code": METHOD_NOT_FOUND, "message": f"unknown method {method}"}}
        if not isinstance(params, dict):
            return {"jsonrpc": "2.0", "id": req["id"], "error": {"code": INVALID_PARAMS, "message": "params must be an object"}}
        return {"jsonrpc": "2.0", "id": req["id"], "result": handler(params)}

    def serve(self, stdin: IO[str]) -> None:
        """Read requests until stdin closes."""
        try:
            for line in stdin:
                try:
                    req = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(req, dict):
                    resp = self.handle(req)
                    if resp is not None:
                        self.write(resp)
        finally:
            self.stop()


def _tool_error(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": True}


def main() -> None:
    """Serve the inbox of the session that started this process."""
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(name)s %(message)s")
    address = inbox.session_address(os.getcwd())
    session_id = os.getenv("CLAUDE_CODE_SESSION_ID")
    active = loaded_as_channel()
    if active and inbox.is_address(session_id):
        inbox.register(str(session_id), address, via="channel")
    logger.info("%s: listening on inbox/%s (active=%s)", NAME, address, active)
    InboxChannel(address, session_id, sys.stdout, active).serve(sys.stdin)


if __name__ == "__main__":
    main()
