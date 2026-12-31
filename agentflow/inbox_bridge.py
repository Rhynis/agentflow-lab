"""Deliver pending inbox messages through a live Claude Code session's messaging socket.

A session card records the socket its session listens on (scripts/session_hook.py, from
$CLAUDE_CODE_MESSAGING_SOCKET). For each pending message of an address, one JSON line is written to
the socket of the session at that address. When several live sessions share a role address, none gets
it: the message stays pending for the inbox hook. A headless session gets role mail only at a job
role (agentflow/headless.py). The line:

  {"type": "user", "message": {"role": "user", "content": <the same text the inbox hook adds>}}

Claude Code treats it as a peer message and starts a turn when the session is idle. No auth line is
sent (optional on macOS and Linux) and no token is read. The message is claimed first
(inbox.claim), moved to delivered/ only after the write succeeded, and put back otherwise. The socket
sends no answer, so "delivered" means written, not read. Run by scripts/agent_send.py after a send
and by scripts/inbox_bridge.py --watch (docs/INBOX.md). With nobody to deliver to, no file is touched.

Stdlib only, Python 3.9+: scripts/agent_send.py imports it without the venv.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import socket
import stat
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from agentflow import headless, inbox, session_card

logger = logging.getLogger("agentflow.inbox_bridge")

Note = Callable[[str], None]  # receives why a socket or a message was not used

# A message file is at most inbox.MAX_BYTES; JSON escaping in the line can grow it, up to this much.
MAX_LINE_BYTES = 4 * inbox.MAX_BYTES
TIMEOUT_S = 5.0
POLL_S = 2.0
PS_TIMEOUT_S = 2
CLOCK_SLACK_S = 5.0  # card times are whole seconds, and so is ps etime
SOCKET_NAME_RE = re.compile(r"([1-9]\d*)\.sock")
ETIME_RE = re.compile(r"(?:(?:(\d+)-)?(\d+):)?(\d+):(\d+)")  # ps etime: [[days-]hours:]minutes:seconds


def _warn(text: str) -> None:
    logger.warning("%s", text)


def socket_bases() -> set[str]:
    """Return the folders Claude Code may create its cc-socks folder in."""
    bases = ["/tmp", "/private/tmp", f"/run/user/{os.getuid()}"]
    bases += [os.getenv("CLAUDE_CODE_TMPDIR") or "", os.getenv("XDG_RUNTIME_DIR") or ""]
    return {os.path.realpath(b) for b in bases if os.path.isabs(b)}


def socket_pid(path: str) -> int | None:
    """Return the pid in a path shaped <base>/cc-socks[-<uid>]/<pid>.sock, or None for any other path."""
    folder, name = os.path.split(path)
    base, cc = os.path.split(folder)
    match = SOCKET_NAME_RE.fullmatch(name)
    if not match or not os.path.isabs(path) or os.path.normpath(path) != path:
        return None
    if cc not in ("cc-socks", f"cc-socks-{os.getuid()}") or os.path.realpath(base) not in socket_bases():
        return None
    return int(match[1])


def _node_problem(path: str, kind: str, is_kind: Callable[[int], bool], mode: int) -> str | None:
    try:
        st = os.lstat(path)
    except OSError as exc:
        return f"no {kind} ({exc.strerror})"
    if not is_kind(st.st_mode):
        return f"not a {kind}"
    if st.st_uid != os.getuid():
        return f"{kind} owned by uid {st.st_uid}, not by this user"
    if stat.S_IMODE(st.st_mode) != mode:
        return f"{kind} mode {stat.S_IMODE(st.st_mode):04o}, not {mode:04o}"
    return None


def process_age(pid: int) -> float | None:
    """Return the seconds since a process started, or None when it is not running (or ps cannot tell)."""
    try:
        out = subprocess.run(
            ["ps", "-o", "etime=", "-p", str(pid)], capture_output=True, text=True, timeout=PS_TIMEOUT_S, check=False
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    match = ETIME_RE.fullmatch(out)
    if not match:
        return None
    days, hours, minutes, seconds = (int(g or 0) for g in match.groups())
    return float(((days * 24 + hours) * 60 + minutes) * 60 + seconds)


def socket_problem(card: session_card.Card) -> str | None:
    """Return why a card's socket must not be written to, or None when it passes every check.

    The path must match Claude Code's pattern, be a 0600 socket in a 0700 folder, both owned by this
    user, and the pid in its name must be a process old enough to have written the card.
    """
    path = card["socket"]
    pid = socket_pid(path)
    if pid is None:
        return "path outside Claude Code's socket pattern"
    problem = _node_problem(os.path.dirname(path), "directory", stat.S_ISDIR, 0o700) or _node_problem(
        path, "socket", stat.S_ISSOCK, 0o600
    )
    if problem:
        return problem
    age = process_age(pid)
    if age is None:
        return f"pid {pid} is not running"
    if time.time() - age > (session_card.parse_iso(card.get("updated")) or 0.0) + CLOCK_SLACK_S:
        return f"pid {pid} started after the card was last updated (pid reused)"
    return None


def card_address(card: session_card.Card) -> str | None:
    """Return the project/role address of a card: the inbox's record, else its project and role.

    A job's role comes first: after a fix round the recorded address can still be the earlier round's.
    """
    if card["project"] and headless.is_job_role(card["role"]):
        return f"{card['project']}/{card['role']}"
    if card["inbox_address"]:
        return str(card["inbox_address"])
    if card["project"]:
        return f"{card['project']}/{card['role'] or inbox.DEFAULT_ROLE}"
    return None


def _current_cards() -> Iterator[session_card.Card]:
    """Yield the cards that have not ended, newest first; of those that record one socket, only the newest.

    One socket is one process, so it belongs to the most recently updated card that records it: after
    /clear, or a pid reused after a crash, an older card never receives through it.
    """
    taken: set[str] = set()
    for card in session_card.list_cards():
        path = card.get("socket")
        if card.get("ended") or (path and str(path) in taken):
            continue
        if path:
            taken.add(str(path))
        yield card


def _takes(card: session_card.Card, address: str) -> bool:
    """Tell whether a card's session may receive mail sent to an address (its id, or its role address)."""
    if address == card["session_id"]:
        return True
    return address == card_address(card) and headless.takes_role_mail(address, headless.is_headless(card))


def candidates(address: str) -> list[session_card.Card]:
    """Return the sessions with a socket that may receive mail at an address, most recently updated first.

    A card only quiet ("stale") is kept, because waking an idle session is the point and the socket
    checks tell whether it is alive.
    """
    return [c for c in _current_cards() if isinstance(c.get("socket"), str) and c["socket"] and _takes(c, address)]


def _live(card: session_card.Card, now: float) -> bool:
    """Tell whether a session can be reached: by its socket checks, else by its card being open.

    The card decides when there is no socket (the hook can still reach the session), or when this machine
    has no such folder: a reader that only has ~/.agentflow, such as the claude.ai session's VM.
    """
    path = card.get("socket")
    if path and os.path.isdir(os.path.dirname(str(path))):
        return socket_problem(card) is None
    return session_card.state(card, now) == "open"


def shared_sessions(now: float) -> dict[str, str]:
    """Return {session id: address} for the live sessions that share a role address with another one.

    Nothing is connected to, so a socket file that nobody listens on still counts here.
    """
    live: dict[str, list[str]] = {}
    for card in _current_cards():
        address = card_address(card)
        if address and _takes(card, address) and _live(card, now):
            live.setdefault(address, []).append(str(card["session_id"]))
    return {sid: address for address, sids in live.items() if len(sids) > 1 for sid in sids}


def _connect(path: str) -> socket.socket:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(TIMEOUT_S)
        sock.connect(path)
    except OSError:
        sock.close()
        raise
    return sock


def open_recipient(address: str, note: Note = _warn) -> tuple[session_card.Card, socket.socket] | None:
    """Connect to the one live session of an address; None when there is none, or more than one.

    Live: the socket passes the checks and accepts a connection. The bridge does not guess between
    sessions that share a role: the message stays pending for the inbox hook.
    """
    live: list[tuple[session_card.Card, socket.socket]] = []
    for card in candidates(address):
        problem = socket_problem(card)
        if problem is None:
            try:
                live.append((card, _connect(card["socket"])))
                continue
            except OSError as exc:
                problem = f"cannot connect ({exc})"
        note(f"inbox bridge: not using session {card['session_id']} for {address}: {problem}")
    if len(live) < 2:
        return live[0] if live else None
    for _, conn in live:
        conn.close()
    names = ", ".join(sorted(str(card["session_id"]) for card, _ in live))
    note(
        f"inbox bridge: {address} is shared by {len(live)} live sessions ({names}): not guessing, its messages stay "
        "pending for the inbox hook; send to a session id, or give each session its own AGENTFLOW_ROLE"
    )
    return None


def line_for(msg: inbox.Message, address: str) -> bytes:
    """Build the line that hands one message to a session, framed as the inbox hook frames it."""
    text = inbox.context_text([msg], address)
    return (json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n").encode("ascii")


def _write(path: Path, address: str, card: session_card.Card, conn: socket.socket, note: Note) -> str | None:
    """Write one pending message to a connected session; return its id when it was delivered."""
    msg, reason = inbox.read_checked(path, address)
    if msg is None:
        inbox.reject(path, reason)
        return None
    listen = card_address(card) or str(card["session_id"])
    line = line_for(msg, listen)
    if len(line) > MAX_LINE_BYTES:
        note(f"inbox bridge: {path.name} stays pending: {len(line)} bytes, over the {MAX_LINE_BYTES} byte cap")
        return None
    taken = inbox.claim(path)
    if taken is None:
        return None  # another reader has it
    sent = False
    try:
        conn.sendall(line)
        sent = True
    finally:
        inbox.settle(taken, delivered=sent)
    with contextlib.suppress(OSError):  # delivered either way; the card is only the record of how
        inbox.register(str(card["session_id"]), listen, via="socket")
    return str(msg["id"])


def deliver(address: str, note: Note = _warn) -> list[tuple[str, str]]:
    """Deliver the pending messages of an address, oldest first; return (msg_id, session_id) pairs.

    Without a session to deliver to, nothing is read, moved or rejected: the hook stays the fallback.
    A failed write stops the run and leaves the message pending.
    """
    folder = inbox.inbox_dir(address)
    if not folder.is_dir() or not candidates(address):
        return []
    inbox.recover(folder)
    done = []
    for path in inbox.pending_files(address):
        found = open_recipient(address, note)
        if found is None:
            break
        card, conn = found
        try:
            with conn:
                msg_id = _write(path, address, card, conn, note)
        except OSError as exc:
            note(f"inbox bridge: {path.name} stays pending: writing to session {card['session_id']} failed: {exc}")
            break
        if msg_id:
            done.append((msg_id, str(card["session_id"])))
    return done


def pending_addresses() -> list[str]:
    """Return every address whose inbox folder holds a pending (or claimed) message."""
    root = inbox.home() / "inbox"
    found = set()
    for pattern in ("*/*.json*", "*/*/*.json*"):
        for path in root.glob(pattern):
            address = "/".join(path.parent.relative_to(root).parts)
            if inbox.is_address(address):  # delivered/ and rejected/ are not addresses
                found.add(address)
    return sorted(found)


def deliver_all(note: Note = _warn) -> list[tuple[str, str]]:
    """Run deliver() for every address with a message waiting."""
    return [pair for address in pending_addresses() for pair in deliver(address, note)]


def watch(stop: threading.Event, interval: float = POLL_S, each_pass: Callable[[], object] | None = None) -> None:
    """Deliver whatever appears, until stop is set; each distinct refusal is logged once.

    each_pass runs after every delivery pass: scripts/inbox_bridge.py hands it the owner notification.
    """
    seen: set[str] = set()

    def note_once(text: str) -> None:
        if text not in seen:
            seen.add(text)
            _warn(text)

    while True:
        try:
            for msg_id, session_id in deliver_all(note_once):
                logger.info("inbox bridge: %s delivered to session %s", msg_id, session_id)
        except Exception:  # noqa: BLE001 - one bad file or folder must never stop the watcher
            logger.exception("inbox bridge pass failed")
        if each_pass:
            try:
                each_pass()
            except Exception:  # noqa: BLE001 - the same: a failed notification pass must not stop delivery
                logger.exception("inbox notify pass failed")
        if stop.wait(interval):
            return
