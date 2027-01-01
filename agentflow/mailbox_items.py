"""What the claude.ai mailbox lists and opens (agentflow/desktop_inbox_mcp.py).

inbox_read lists one line per message: id, sender, time (UTC), body size and a preview. inbox_open returns
the full text of one. Everything in a line is untrusted text: one line, without control, bidi or other
invisible characters, and cut short.

No path is ever built from a msg_id: a message is found by reading the files and comparing ids. inbox_open
reads what inbox_read lets a chat read and no more: everything addressed to itself, and for any other address
the pending messages and the replies. Never <project>/dispatch.

Stdlib only, Python 3.9+.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterator, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agentflow import inbox, inbox_wake

PREVIEW_CHARS = 200
PREVIEW_BYTES = 210  # UTF-8, about 160 characters of Vietnamese: a list of 15 stays under 5 KiB
HIDDEN = ("Cc", "Cf", "Cs")  # control, format (bidi, zero width, tag characters) and lone surrogates
ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})?)?")
FILTERS = ("sender", "since")

Keep = Callable[[inbox.Message], bool]


def utf8_size(text: str) -> int:
    """Return the size of a text in UTF-8; a lone surrogate counts as its replacement."""
    return len(text.encode("utf-8", "replace"))


def _cut(text: str, max_bytes: int) -> str:
    return text.encode("utf-8", "replace")[:max_bytes].decode("utf-8", "ignore")


def one_line(text: str) -> str:
    """Join a text into one line and drop the characters that hide or reorder text."""
    kept = "".join(c for c in text if c.isspace() or unicodedata.category(c) not in HIDDEN)
    return " ".join(kept.split())  # split() also breaks at U+2028, U+2029 and U+0085


def _preview(body: str) -> str:
    whole = one_line(body)
    shown = _cut(whole[:PREVIEW_CHARS], PREVIEW_BYTES)
    return shown if shown == whole else f"{shown}…"


def _when(text: str) -> datetime | None:
    """Parse an ISO date or time into UTC, without its fraction; no offset means UTC. None when it is not one."""
    if not ISO_RE.fullmatch(text):
        return None
    try:
        moment = datetime.fromisoformat(re.sub(r"\.\d+", "", text).replace("Z", "+00:00"))  # 3.9 reads no "Z"
        utc = timezone.utc  # noqa: UP017 (datetime.UTC needs 3.11; Claude Desktop may run 3.9)
        return (moment if moment.tzinfo else moment.replace(tzinfo=utc)).astimezone(utc)
    except (ValueError, OverflowError):
        return None


def line(msg: inbox.Message) -> str:
    """Render one message as its line in a list."""
    moment = _when(msg["created"])
    when = moment.strftime("%m-%d %H:%MZ") if moment else one_line(msg["created"])[:20]
    size = f"{utf8_size(msg['body'])}B"
    return "  ".join((one_line(msg["id"])[:100], msg["from"], when, size, _preview(msg["body"])))


def size_of(msgs: list[inbox.Message]) -> int:
    """Return the size of the lines of these messages."""
    return sum(utf8_size(line(m)) + 1 for m in msgs)


def newest(msgs: list[inbox.Message], room: int, limit: int | None = None) -> list[inbox.Message]:
    """Return the newest messages whose lines fit in `room` bytes, at most `limit`, oldest first; at least one."""
    shown: list[inbox.Message] = []
    for msg in reversed(msgs):
        room -= size_of([msg])
        if shown and (room < 0 or len(shown) == limit):
            break
        shown.append(msg)
    return shown[::-1]


def full_text(msg: inbox.Message, max_bytes: int) -> str:
    """Render one message in full, cut to max_bytes; the header, before the body, says how much was left out."""
    body = msg["body"]
    size = utf8_size(body)
    answers = f", reply to {one_line(msg['reply_to'])[:100]}" if msg.get("reply_to") else ""
    head = (
        f"From {msg['from']} to {one_line(msg['to'])[:201]}, {one_line(msg['created'])[:40]}{answers}, "
        f"id={one_line(msg['id'])[:100]}, {size} bytes"
    )
    room = max_bytes - utf8_size(head) - 80  # 80: the note about the cut
    if size > room:
        body = _cut(body, room)
        head += f". Cut at the size cap: {size - utf8_size(body)} bytes left out"
    return f"{head}:\n{body}"


def checked(folder: Path, address: str | None) -> list[inbox.Message]:
    """Read the messages of a folder that pass the sender checks, moving nothing."""
    found = (inbox.read_checked(path, address)[0] for path in sorted(folder.glob("*.json")))
    return [msg for msg in found if msg is not None]


def find_own(owner: str, msg_id: str) -> inbox.Message | None:
    """Return the message or reply to an address with this id: pending, delivered or in its outbox."""
    box = inbox.inbox_dir(owner)
    for folder, address in ((box, owner), (box / "delivered", owner), (inbox.outbox_dir(owner), None)):
        for msg in checked(folder, address):
            if msg["id"] == msg_id:
                return msg
    return None


def _listable() -> Iterator[inbox.Message]:
    """Yield what inbox_read lists for some address: its pending messages and the replies to it."""
    for box in ("inbox", "outbox"):
        root = inbox.home() / box
        for path in sorted([*root.glob("*/*.json"), *root.glob("*/*/*.json")]):
            address = "/".join(path.parent.relative_to(root).parts)  # delivered/ and rejected/ are not addresses
            if inbox.is_address(address) and not inbox.is_request_address(address):
                msg = inbox.read_checked(path, address)[0]  # refused unless its `to` is that address
                if msg is not None:
                    yield msg


def find(owner: str, msg_id: str) -> inbox.Message | None:
    """Return the message a chat may open by this id: its own first, then any other that inbox_read lists."""
    return find_own(owner, msg_id) or next((m for m in _listable() if m["id"] == msg_id), None)


def _newer_than(owner: str, since: Any) -> Keep:
    if isinstance(since, str):
        moment = _when(since)
        if moment:
            return lambda m: (at := _when(m["created"])) is None or at > moment  # an unreadable time is not hidden
        # a msg_id: of anything the chat may open, or of a message it sent that a session has taken since
        ref = find(owner, since) or inbox_wake.answered(since, owner)
        if ref:
            mark = (ref["created"], ref["id"])  # the order of a list
            return lambda m: (m["created"], m["id"]) > mark
    raise ValueError(f"since must be an ISO time (2027-01-02T10:00Z) or the msg_id of a message, not {since!r}")


def filtered(args: Mapping[str, Any]) -> bool:
    """Tell whether a call of inbox_read narrows its list."""
    return any(args.get(name) is not None for name in FILTERS)


def filters(owner: str, args: Mapping[str, Any]) -> Keep:
    """Build the test for inbox_read's `sender` and `since`; a bad value raises ValueError."""
    tests: list[Keep] = []
    only, since = args.get("sender"), args.get("since")
    if only is not None:
        if not isinstance(only, str):
            raise ValueError("sender must be an address: 'project/role' or a session id")
        try:
            wanted = "/".join(inbox.parse_address(only))
        except ValueError as exc:
            raise ValueError(f"sender: {exc}") from exc
        tests.append(lambda m: m["from"] == wanted)
    if since is not None:
        tests.append(_newer_than(owner, since))
    return lambda m: all(test(m) for test in tests)
