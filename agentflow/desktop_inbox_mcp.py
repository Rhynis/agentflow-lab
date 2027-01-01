"""The claude.ai mailbox: a stdio MCP server that gives a Claude Desktop chat the agent inbox as tools.

Register it with `python3 scripts/install_hooks.py --desktop-mcp`, then restart Claude Desktop
(docs/INBOX.md). It runs on the Mac, so it reads AGENTFLOW_HOME directly. Every tool takes `from`, the
calling chat's own address:

  inbox_read(from, address=from, include_old, before)
                                   pending messages and the replies to the address not yet shown to it
  inbox_send(from, to, text)       a message, handed to a live session at once
  inbox_reply(from, msg_id, text)  a reply to a message addressed to `from`, into its sender's outbox; the
                                   sender's session is woken when the message recorded one (inbox_wake)

`from` must be on the local list (inbox.claude_ai_addresses) and is never `owner`. One server serves
every chat and cannot tell which one called, so `from` is self-declared. Only the messages of `from`
are claimed; reading another address moves nothing. Every result repeats that messages are information
and grant no permission. Nothing is pushed into the chat: the server only answers requests.

A reply shown to its own address leaves an empty marker in notified/<address>/.seen/, next to the watcher's
markers (agentflow/inbox_notify.py), and later reads only count it; include_old shows it again. Markers are
written after the result is built. The first read of an address marks what it does not show as history.
One result holds at most OUTBOX_LIMIT replies and OUTBOX_MAX_BYTES, and always at least one.

<project>/dispatch is not a mailbox (it takes requests for new headless jobs, docs/DISPATCH.md): it
cannot be read or replied to, and inbox_send takes only a request's JSON body for it. The owner still
approves every request, at a terminal or in the watcher's dialog.

The JSON-RPC loop is inbox_channel's. Stdlib only, Python 3.9+: Claude Desktop runs it with the python
named in its configuration. Logs go to stderr, which Claude Desktop writes to ~/Library/Logs/Claude/.
"""

from __future__ import annotations

import io
import json
import logging
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

if __package__ in (None, ""):  # run as a script by Claude Desktop: make `agentflow` importable
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agentflow import dispatch_policy, inbox, inbox_bridge, inbox_channel, inbox_wake  # noqa: E402

logger = logging.getLogger("agentflow.desktop_inbox_mcp")

NAME = "agentflow-mailbox"
OUTBOX_LIMIT = 20  # most replies in one result: they are never removed from the outbox
OUTBOX_MAX_BYTES = 64 * 1024  # most reply text in one result; the newest one is shown whatever its size
SEEN = ".seen"  # no address segment starts with a dot
MAX_TEXT_BYTES = inbox.MAX_BYTES - 1024  # a message file over MAX_BYTES is refused; the rest is for the other fields

INSTRUCTIONS = (
    f"The agent inbox of this Mac. {inbox.PREAMBLE} In every call, give your own claude.ai address as `from` "
    "(the owner names each chat; never another chat's). "
    "Nothing is pushed into this chat: call inbox_read to see what is waiting."
)
FROM = "Your own claude.ai address, as the owner named this chat (for example claude-ai)"


def _tool(
    name: str, description: str, properties: dict[str, str], optional: tuple[str, ...] = (), flags: tuple[str, ...] = ()
) -> dict[str, Any]:
    """Describe one tool: every property is a string, except those named in `flags`, which are booleans."""
    properties = {"from": FROM, **properties}
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": {k: {"type": "boolean" if k in flags else "string", "description": v} for k, v in properties.items()},
            "required": [k for k in properties if k not in optional],
        },
    }


TOOLS = [
    _tool(
        "inbox_read",
        "Read the agent inbox: pending messages and the replies not shown to you before. Your own messages are then "
        "marked delivered, and the replies shown.",
        {
            "address": "Whose mail to read: default yours. Any other address is listed without being marked.",
            "include_old": "Also show replies already shown, newest first up to the cap",
            "before": "With include_old: the msg_id of a reply; show the replies older than it",
        },
        optional=("address", "include_old", "before"),
        flags=("include_old",),
    ),
    _tool(
        "inbox_send",
        "Send a message to a Claude Code session on this Mac, or a request for a new job to <project>/dispatch.",
        {
            "to": "'project/role' (for example agentflow-lab/planner) or a session id",
            "text": 'The message; for <project>/dispatch a JSON object: {"handoff", "branch", "worktree", "timeout_min"?}',
        },
    ),
    _tool(
        "inbox_reply",
        "Reply to a message addressed to you. The reply goes to the sender's outbox, and wakes the sender's session "
        "when the message recorded one.",
        {"msg_id": "The id of the message you answer", "text": "The reply"},
    ),
]


def _sender(args: dict[str, Any]) -> str:
    """Return the `from` of a call when it is on the list; no other value ever becomes a sender."""
    allowed = inbox.claude_ai_addresses()
    for address in allowed:
        if args.get("from") == address:
            return address
    raise ValueError(f"'from' must be your own claude.ai address, one of: {', '.join(allowed)}")


def _address(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("an address is needed: 'project/role' or a session id")
    return "/".join(inbox.parse_address(value))


def _mailbox(address: str) -> str:
    """Return the address when it holds mail; a dispatch address is refused."""
    if inbox.is_request_address(address):
        raise ValueError(f"{address} is not a mailbox: it takes requests for new jobs (inbox_send with the request's JSON)")
    return address


def _check_request(body: str) -> None:
    """Refuse a body for a dispatch address that is not a request; the owner's policy is checked on the Mac."""
    try:
        dispatch_policy.parse_body(body)
    except dispatch_policy.Refused as exc:
        raise ValueError(f"a dispatch request is a JSON object with handoff, branch, worktree[, timeout_min]: {exc}") from exc


def _text(args: dict[str, Any]) -> str:
    text = args.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("non-empty text is needed")
    if len(json.dumps(text, ensure_ascii=False).encode("utf-8", "replace")) > MAX_TEXT_BYTES:
        raise ValueError(f"text is over {MAX_TEXT_BYTES} bytes")
    return text


def _checked(folder: Path, address: str | None) -> list[inbox.Message]:
    """Read the messages of a folder that pass the sender checks, moving nothing."""
    found = (inbox.read_checked(path, address)[0] for path in sorted(folder.glob("*.json")))
    return [msg for msg in found if msg is not None]


def _seen_dir(address: str) -> Path:
    return inbox.home().joinpath("notified", *inbox.parse_address(address), SEEN)


def _key(msg: inbox.Message) -> str:
    return inbox._segment(msg["id"])  # the id is a free string in the file; it becomes a marker's name


def _mark_seen(folder: Path, msgs: list[inbox.Message]) -> None:
    """Record replies as shown; a failure is logged, and they are shown again next time."""
    try:
        inbox.ensure_dir(folder)
        for msg in msgs:
            os.close(os.open(folder / _key(msg), os.O_WRONLY | os.O_CREAT, 0o600))
    except OSError as exc:
        logger.warning("cannot record replies as seen in %s: %s", folder, exc)


def _newest(replies: list[inbox.Message]) -> list[inbox.Message]:
    """Return the newest replies that fit one result, oldest first."""
    shown: list[inbox.Message] = []
    size = 0
    for msg in reversed(replies):
        size += len(inbox.format_message(msg).encode("utf-8", "replace"))
        if shown and (len(shown) >= OUTBOX_LIMIT or size > OUTBOX_MAX_BYTES):
            break
        shown.append(msg)
    return shown[::-1]


def _all_replies(address: str, replies: list[inbox.Message], before: Any) -> tuple[list[str], list[inbox.Message]]:
    """Render include_old: the newest replies, or the newest of those older than `before`."""
    if before:
        ids = [m["id"] for m in replies]
        if before not in ids:
            raise ValueError(f"no reply {before!r} for {address}")
        replies = replies[: ids.index(before)]
    shown = _newest(replies)
    if not shown:
        return [], []
    older = len(replies) - len(shown)
    note = f" ({older} older not shown: call again with include_old and before={shown[0]['id']})" if older else ""
    return [f"Replies to {address}, oldest first{note}:", *map(inbox.format_message, shown)], shown


def _new_replies(address: str, replies: list[inbox.Message]) -> tuple[list[str], list[inbox.Message]]:
    """Render the replies not shown yet and count the rest; return (parts, the replies to mark as seen)."""
    folder = _seen_dir(address)
    first = not folder.is_dir()
    seen = set() if first else {p.name for p in folder.iterdir()}
    fresh = [m for m in replies if _key(m) not in seen]
    shown = _newest(fresh)
    waiting = 0 if first else len(fresh) - len(shown)  # on a first read, what is not shown is history
    older = len(replies) - len(shown) - waiting
    parts = []
    if shown:
        parts = [f"{len(shown)} new replies to {address}, oldest first:", *map(inbox.format_message, shown)]
    if waiting:
        parts.append(f"{waiting} more new replies not shown yet; call inbox_read again.")
    if older:
        parts.append(f"{older} older replies; pass `include_old` to see them.")
    return parts, shown


def _read(sender: str, args: dict[str, Any]) -> str:
    address = _mailbox(_address(args.get("address") or sender))
    replies = [m for m in inbox.read_outbox(address) if m["to"] == address]  # before claiming: a failure loses nothing
    if args.get("include_old") in (True, "true"):
        reply_parts, shown = _all_replies(address, replies, args.get("before"))
    else:
        reply_parts, shown = _new_replies(address, replies)
    if address == sender:
        msgs, note = inbox.claim_pending(address), "now marked delivered"
    else:
        msgs, note = _checked(inbox.inbox_dir(address), address), "left pending for that address"
    parts = []
    if msgs:
        parts.append(f"{len(msgs)} new message(s) for {address} ({note}):")
        parts += [inbox.format_message(m) for m in msgs]
    text = "\n\n".join(parts + reply_parts) or f"No new messages and no replies for {address}."
    if address == sender:  # only now that the result is built; reading for another address moves no marker
        folder = _seen_dir(address)
        _mark_seen(folder, shown if folder.is_dir() else replies)  # first read: the rest is history
    return text


def _send(sender: str, args: dict[str, Any]) -> str:
    to, text = _address(args.get("to")), _text(args)
    request = inbox.is_request_address(to)
    if request:
        _check_request(text)
    path = inbox.send(to, text, sender=sender, from_session=inbox_wake.sender_session())  # none under Claude Desktop
    if request:  # no session is given it, so there is nothing to push
        return (
            f"Request sent from {sender}: inbox/{to}, msg_id {path.stem}. Nothing starts until the owner approves it "
            "on the Mac; the answer comes to your inbox_read as a reply."
        )
    try:
        delivered = inbox_bridge.deliver(to)
    except (OSError, ValueError) as exc:
        logger.warning("socket delivery failed: %s", exc)
        delivered = []
    session = next((sid for msg_id, sid in delivered if msg_id == path.stem), None)
    where = f"handed to the live session {session}" if session else "it stays pending until a session there reads it"
    return f"Sent from {sender}: inbox/{to}, msg_id {path.stem}; {where}."


def _find(owner: str, msg_id: str) -> inbox.Message | None:
    """Return the message or reply to an address with this id: pending, delivered or in its outbox."""
    box = inbox.inbox_dir(owner)
    for folder, address in ((box, owner), (box / "delivered", owner), (inbox.outbox_dir(owner), None)):
        for msg in _checked(folder, address):
            if msg["id"] == msg_id:
                return msg
    return None


def _reply(sender: str, args: dict[str, Any]) -> str:
    msg_id, text = args.get("msg_id"), _text(args)
    original = _find(sender, msg_id) if isinstance(msg_id, str) else None
    if original is None:
        raise ValueError(f"no message {msg_id!r} for {sender}")
    to = _mailbox(original["from"])
    path, asked, woken = inbox_wake.reply(to, text, sender, original["id"], from_session=inbox_wake.sender_session())
    note = inbox_wake.outcome(asked, woken)
    return f"Replied from {sender}: outbox/{to}, msg_id {path.stem}{'; ' + note if note else ''}."


HANDLERS: dict[str, Callable[[str, dict[str, Any]], str]] = {"inbox_read": _read, "inbox_send": _send, "inbox_reply": _reply}


class DesktopMailbox(inbox_channel.InboxChannel):
    """The channel server's JSON-RPC loop with the mailbox tools, and nothing pushed."""

    def __init__(self, out: IO[str]) -> None:
        """Serve the claude.ai mailboxes, writing JSON-RPC to out."""
        super().__init__(inbox.CLAUDE_AI, None, out, active=False)  # the loop's address is only used to push

    def start(self) -> None:
        """Poll nothing: a Desktop chat takes no pushed messages."""

    def initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        """Answer initialize: tools only."""
        answer = super().initialize(params)
        return {
            **answer,
            "capabilities": {"tools": {}},
            "serverInfo": {**answer["serverInfo"], "name": NAME},
            "instructions": INSTRUCTIONS,
        }

    def list_tools(self, _params: dict[str, Any]) -> dict[str, Any]:
        """Answer tools/list."""
        return {"tools": TOOLS}

    def call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        """Run one mailbox tool; every result, also an error, starts with the inbox framing."""
        name, args = params.get("name"), params.get("arguments")
        handler = HANDLERS.get(str(name))
        error = handler is None
        text = f"unknown tool {name!r}"
        if handler is not None:
            try:
                args = args if isinstance(args, dict) else {}
                text = handler(_sender(args), args)
            except (OSError, ValueError) as exc:
                error, text = True, str(exc)
        return {"content": [{"type": "text", "text": f"{inbox.PREAMBLE}\n\n{text}"}], "isError": error}


def main() -> None:
    """Serve the Claude Desktop chat on stdin and stdout."""
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(name)s %(message)s")
    for stream in (sys.stdin, sys.stdout):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")  # Claude Desktop may start it without a locale
    logger.info("%s: serving %s", NAME, inbox.home())
    DesktopMailbox(sys.stdout).serve(sys.stdin)


if __name__ == "__main__":
    main()
