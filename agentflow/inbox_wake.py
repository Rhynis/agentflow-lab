"""A reply wakes the session that sent the message (#98, docs/INBOX.md).

A sender that knows its Claude Code session id records it in the message as `from_session`. reply() writes the
reply to the outbox as before and, when the message it answers carries that id, also writes it to that
session's socket, with the socket checks and framing of agentflow/inbox_bridge.py. Only that session: never
another one at the same role. A headless job is woken only at its own job role or its session id. Without
`from_session`, or when the session cannot be reached, the outbox copy is all there is; nothing retries.

`from_session` is self-declared, like `from`: it can name any session, as `inbox_send` to a session id can.

Stdlib only, Python 3.9+: scripts/agent_send.py imports it without the venv.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from pathlib import Path

from agentflow import headless, inbox, inbox_bridge, session_card

logger = logging.getLogger("agentflow.inbox_wake")


def sender_session(env: Mapping[str, str] | None = None) -> str | None:
    """Return the Claude Code session this process runs for, or None.

    CLAUDE_CODE_SESSION_ID, which Claude Code sets for Bash commands, hooks and stdio MCP servers; else the
    most recently updated open session card that records this process's CLAUDE_CODE_MESSAGING_SOCKET.
    """
    env = os.environ if env is None else env
    session_id = env.get("CLAUDE_CODE_SESSION_ID")
    if session_id and inbox.is_session_id(session_id):
        return session_id
    path = env.get("CLAUDE_CODE_MESSAGING_SOCKET")
    if not path:
        return None
    cards = (c for c in session_card.list_cards() if c.get("socket") == path and not c.get("ended"))
    return next((str(c["session_id"]) for c in cards), None)


def answered(msg_id: str, sender: str) -> inbox.Message | None:
    """Return the message or reply with this id that `sender` wrote, wherever it is now; None when there is none."""
    if not inbox.SEGMENT_RE.fullmatch(msg_id):  # it becomes a file name pattern
        return None
    for box in ("inbox", "outbox"):
        root = inbox.home() / box
        for path in root.rglob(f"{msg_id}.json") if root.is_dir() else []:
            parts = path.parent.relative_to(root).parts
            if parts[-1:] in (("delivered",), ("rejected",)):
                parts = parts[:-1]
            address = "/".join(parts)
            if not inbox.is_address(address):
                continue
            msg, _ = inbox.read_checked(path, address if box == "inbox" else None)
            if msg and msg["id"] == msg_id and msg["from"] == sender:
                return msg
    return None


def _may_wake(card: session_card.Card, to: str) -> bool:
    """Tell whether a reply addressed to `to` may go to a card's session: a headless one only at its job role or id."""
    if not headless.is_headless(card) or to == card["session_id"]:
        return True
    return headless.is_job_role(card["role"]) and to == inbox_bridge.card_address(card)


def _push(path: Path, session_id: str) -> bool:
    """Write one reply to the session's socket; False when that session cannot or may not take it."""
    msg, reason = inbox.read_checked(path, None)
    if msg is None:
        logger.warning("inbox wake: %s not pushed: %s", path.name, reason)
        return False
    found = inbox_bridge.open_recipient(session_id, logger.warning)
    if found is None:
        return False
    card, conn = found
    with conn:
        if card["session_id"] != session_id or not _may_wake(card, msg["to"]):
            logger.warning("inbox wake: %s not pushed: session %s takes no mail for %s", path.name, session_id, msg["to"])
            return False
        line = inbox_bridge.line_for(msg, inbox_bridge.card_address(card) or session_id)
        if len(line) > inbox_bridge.MAX_LINE_BYTES:
            logger.warning("inbox wake: %s not pushed: %d bytes, over the cap", path.name, len(line))
            return False
        conn.sendall(line)
    return True


def reply(to: str, body: str, sender: str, reply_to: str, from_session: str | None = None) -> tuple[Path, str | None, bool]:
    """Write a reply to the outbox and wake the session that sent the answered message.

    Return (the outbox file, the recorded session or None, whether it was woken). A failed push never fails
    the reply.
    """
    path = inbox.reply(to, body, sender=sender, reply_to=reply_to, from_session=from_session)
    session_id = None
    try:
        original = answered(reply_to, to)
        session_id = original.get("from_session") if original else None
        if not session_id:
            return path, None, False
        return path, session_id, _push(path, session_id)
    except (OSError, ValueError) as exc:
        logger.warning("inbox wake: %s stays in the outbox: %s", path.name, exc)
        return path, session_id, False


def outcome(session_id: str | None, woken: bool) -> str:
    """Say what happened to the wake, for the one who replied; '' when the message recorded no session."""
    if not session_id:
        return ""
    return f"woke session {session_id}" if woken else f"session {session_id} could not be woken: it stays in the outbox"
