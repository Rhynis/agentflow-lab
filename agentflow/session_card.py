"""Session cards: one JSON file per Claude Code session, under AGENTFLOW_HOME/sessions/<session-id>.json.

A card says what a session is and how it is set: model, effort, permission mode, surface, project,
role and inbox address, branch or worktree, context used, Claude Code version, open or ended, last
active. Hooks write it (scripts/session_hook.py, and the inbox through agentflow.inbox.register);
the dashboard and scripts/agent_sessions.py read it. A card never holds prompt text, message
bodies, file contents or secrets: only the FIELDS below.

Merge rule: update() never replaces a known field with a missing one (None or ""); only the
names passed in `clear` are erased. An update that changes nothing is skipped unless the card's
`updated` is older than REFRESH_S, so a hook that fires often costs at most one small write.
Files are 0600 in a 0700 folder; writes go through a uniquely named temp file and a rename, under
an exclusive lock, because Claude Code runs the hooks of one event in parallel.

Stdlib only, Python 3.9+: hooks import it under macOS's /usr/bin/python3.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import subprocess
import time
from collections.abc import Iterator, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from agentflow import inbox

Card = dict[str, Any]

FIELDS = (
    "session_id",
    "name",
    "project",
    "cwd",
    "worktree",
    "branch",
    "surface",
    "headless",  # True for a job dispatch.py started (agentflow/headless.py)
    "role",
    "inbox_address",
    "inbox_via",
    "socket",  # the path of the session's messaging socket (never its token), for agentflow/inbox_bridge.py
    "model",
    "effort",
    "permission_mode",
    "context_window_size",
    "context_used_pct",
    "claude_code_version",
    "started",
    "updated",
    "ended",
    "end_reason",
    "transcript_path",
    "project_dir",
    "cost_usd",
    "cost_checked",
    "cost_unpriced_tokens",
)
# Written by the inbox before cards existed (#38). Still written and read for one release.
LEGACY = {"address": "inbox_address", "via": "inbox_via"}
REFRESH_S = 15.0
# A card that has not ended and has not been updated for this long reads as "stale", not "open": the session
# may have died without SessionEnd (crash, killed terminal, closed window) or predate the card hooks. 12 h is
# the dashboard's default lookback (CC_LOOKBACK_HOURS): a session quiet for longer is off the board as well.
STALE_AFTER_S = 12 * 3600.0
MAX_BYTES = 64 * 1024
TAIL_BYTES = 256 * 1024
GIT_TIMEOUT_S = 2


def sessions_dir() -> Path:
    """Return the folder that holds the cards."""
    return inbox.home() / "sessions"


def valid_id(session_id: Any) -> bool:
    """Tell whether a string is a usable session id (one safe path segment)."""
    return isinstance(session_id, str) and bool(inbox.SEGMENT_RE.fullmatch(session_id)) and session_id not in inbox.RESERVED


def card_path(session_id: str) -> Path:
    """Return the card file of a session; raise ValueError for an unsafe id."""
    if not valid_id(session_id):
        raise ValueError(f"bad session id {session_id!r}")
    return sessions_dir() / f"{session_id}.json"


def iso(ts: float) -> str:
    """Format a Unix time as ISO-8601 UTC, the format every card timestamp uses."""
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(ts))


def parse_iso(value: Any) -> float | None:
    """Parse a card timestamp; None when missing or malformed."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _read_raw(path: Path, max_bytes: int | None = MAX_BYTES) -> Card:
    """Read a card file as stored: {} when missing, unreadable, a symlink, too large or not an object."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return {}
    with os.fdopen(fd, "rb") as f:
        raw = f.read(-1 if max_bytes is None else max_bytes + 1)
    if max_bytes is not None and len(raw) > max_bytes:
        return {}
    try:
        obj = json.loads(raw)
    except (UnicodeDecodeError, ValueError):
        return {}
    return obj if isinstance(obj, dict) else {}


def normalize(raw: Card) -> Card:
    """Return every card field (None when unknown), with the legacy inbox fields mapped to the new names.

    A card written only by the inbox (before #40, or without the card hooks) has no project or role;
    both are taken from its 'project/role' inbox address when missing.
    """
    card: Card = {k: raw.get(k) for k in FIELDS}
    for old, new in LEGACY.items():
        if card[new] is None and isinstance(raw.get(old), str):
            card[new] = raw[old]
    address = card["inbox_address"]
    if isinstance(address, str) and inbox.is_address(address) and "/" in address:
        project, role = address.split("/")
        card["project"] = card["project"] or project
        card["role"] = card["role"] or role
    return card


def state(card: Card, now: float | None = None, last_active: float | None = None) -> str:
    """Return 'ended', 'stale' (no update for STALE_AFTER_S, or never updated) or 'open'.

    last_active, when given, counts as activity too (the dashboard passes the transcript's last row time).
    """
    if card.get("ended"):
        return "ended"
    seen = max(parse_iso(card.get("updated")) or 0.0, last_active or 0.0)
    ts = time.time() if now is None else now
    return "stale" if not seen or ts - seen > STALE_AFTER_S else "open"


def read(session_id: str) -> Card | None:
    """Return a session's card, or None when it has none (or the id is unsafe)."""
    if not valid_id(session_id):
        return None
    raw = _read_raw(card_path(session_id))
    return normalize(raw) if raw else None


def list_cards() -> list[Card]:
    """Return every readable card, most recently updated first."""
    folder = sessions_dir()
    cards = []
    for path in folder.glob("*.json") if folder.is_dir() else []:
        raw = _read_raw(path)
        if raw and valid_id(raw.get("session_id")):
            cards.append(normalize(raw))
    return sorted(cards, key=lambda c: parse_iso(c["updated"]) or 0.0, reverse=True)


@contextlib.contextmanager
def _locked(folder: Path) -> Iterator[None]:
    """Hold an exclusive lock on folder/.lock (POSIX); without fcntl, run unlocked."""
    try:
        import fcntl
    except ImportError:  # pragma: no cover - Windows: hooks run on macOS and Linux
        yield
        return
    fd = os.open(folder / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _write(path: Path, data: Card) -> None:
    """Write JSON to a uniquely named 0600 temp file, then rename it over path."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, sort_keys=True)
    os.replace(tmp, path)


def _merge(current: Card, fields: dict[str, Any], clear: tuple[str, ...]) -> tuple[Card, bool]:
    """Apply fields and clear to a stored card; return (merged, whether anything changed)."""
    merged, changed = dict(current), False
    for key, value in fields.items():
        if key not in FIELDS and key not in LEGACY:
            raise ValueError(f"unknown card field {key!r}")
        if value is None or value == "" or merged.get(key) == value:
            continue
        merged[key], changed = value, True
    for key in clear:
        if merged.pop(key, None) is not None:
            changed = True
    return merged, changed


def update(session_id: str, clear: tuple[str, ...] = (), now: float | None = None, **fields: Any) -> bool:
    """Merge fields into a session's card; return True when the file was written.

    A None or "" value never erases what the card knows; a name in `clear` is erased. Every write
    refreshes `updated` and sets `started` once. Nothing is written when nothing changed and the
    card was updated less than REFRESH_S ago.
    """
    path = card_path(session_id)
    ts = time.time() if now is None else now
    folder = inbox.ensure_dir(path.parent)
    with _locked(folder):
        current = _read_raw(path)
        merged, changed = _merge(current, fields, clear)
        last = parse_iso(current.get("updated"))
        if not changed and last is not None and ts - last < REFRESH_S:
            return False
        merged["session_id"] = session_id
        merged["updated"] = iso(ts)
        merged.setdefault("started", iso(ts))
        _write(path, merged)
    return True


def surface_of(entrypoint: Any) -> str | None:
    """Map a transcript `entrypoint` to a surface: vscode, cli, sdk, or the entrypoint itself."""
    if not isinstance(entrypoint, str) or not entrypoint:
        return None
    if "vscode" in entrypoint:
        return "vscode"
    if "sdk" in entrypoint:
        return "sdk"
    if entrypoint == "cli":
        return "cli"
    return entrypoint[:40]


def git_facts(cwd: str) -> Card:
    """Return project, worktree and branch for a folder, with one git call (project as agentflow.inbox names it)."""
    folder = Path(cwd)
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--git-common-dir", "--show-toplevel", "--abbrev-ref", "HEAD"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_S,
            check=True,
        ).stdout.split("\n")
    except (OSError, subprocess.SubprocessError):
        return {"project": inbox._segment(folder.resolve().name), "worktree": None, "branch": None}
    common, top, head = (folder / out[0]).resolve(), Path(out[1]).resolve(), out[2].strip()
    main_root = common.parent if common.name == ".git" else common
    project = common.parent.name if common.name == ".git" else common.name.removesuffix(".git")
    return {
        "project": inbox._segment(project),
        "worktree": top.name if top != main_root else None,
        "branch": head if head and head != "HEAD" else None,
    }


def _tail_rows(path: Path, max_bytes: int) -> list[dict[str, Any]]:
    """Return the JSON objects of the last max_bytes of a JSONL file, newest first."""
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            chunk = f.read()
    except OSError:
        return []
    rows = []
    for line in reversed(chunk.split(b"\n")[1 if size > max_bytes else 0 :]):
        try:
            row = json.loads(line)
        except (UnicodeDecodeError, ValueError):
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _context_tokens(usage: Any) -> int | None:
    """Tokens in the context of one assistant message: input + cache creation + cache read."""
    if not isinstance(usage, dict):
        return None
    keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    return sum(v for v in (usage.get(k) for k in keys) if isinstance(v, int)) or None


def _first_cwd(transcript_path: Any, max_bytes: int = MAX_BYTES) -> str | None:
    """Return the `cwd` of the first transcript row that has one: the folder the session started in."""
    if not isinstance(transcript_path, str) or not transcript_path:
        return None
    try:
        with open(transcript_path, "rb") as f:
            head = f.read(max_bytes)
    except OSError:
        return None
    for line in head.split(b"\n"):
        try:
            row = json.loads(line)
        except (UnicodeDecodeError, ValueError):
            continue
        if isinstance(row, dict) and isinstance(row.get("cwd"), str) and row["cwd"]:
            return str(row["cwd"])
    return None


def project_dir(data: Mapping[str, Any], env: Mapping[str, str], card: Mapping[str, Any]) -> str | None:
    """Return the folder a session started in; project, worktree and inbox address are named after it.

    Order: $CLAUDE_PROJECT_DIR (set for command hooks: "the directory the session started in", unchanged
    when Claude runs `cd`), the card's stored project_dir, the first `cwd` in the transcript, then the
    input's `cwd`. The current `cwd` follows Claude (`cd`, a scratchpad), so it is only the last resort.
    """
    for candidate in (
        env.get("CLAUDE_PROJECT_DIR"),
        card.get("project_dir"),
        _first_cwd(data.get("transcript_path")),
        data.get("cwd"),
    ):
        if isinstance(candidate, str) and candidate:
            return candidate
    return None


def transcript_facts(path: str, max_bytes: int = TAIL_BYTES) -> Card:
    """Read surface, version, branch and context tokens from the end of a Claude Code transcript.

    Uses only the rows' entrypoint, version, gitBranch and the last main-chain assistant
    message.usage; never message content.
    """
    want = {"surface": "entrypoint", "claude_code_version": "version", "branch": "gitBranch"}
    facts: Card = {}
    for row in _tail_rows(Path(path), max_bytes):
        for name, key in want.items():
            if name not in facts and isinstance(row.get(key), str) and row[key]:
                facts[name] = surface_of(row[key]) if name == "surface" else row[key]
        if "context_tokens" not in facts and row.get("type") == "assistant" and not row.get("isSidechain"):
            tokens = _context_tokens((row.get("message") or {}).get("usage"))
            if tokens:
                facts["context_tokens"] = tokens
        if len(facts) == len(want) + 1:
            break
    return facts


def context_pct(tokens: Any, window: Any) -> float | None:
    """Percent of the context window in use, one decimal; None when either side is unknown."""
    if not isinstance(tokens, int) or not isinstance(window, int) or window <= 0:
        return None
    return round(100.0 * tokens / window, 1)
