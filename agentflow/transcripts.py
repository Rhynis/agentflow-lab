"""Find Claude Code transcripts and read the requests in them.

The dashboard's parser, the session-card hook and scripts/agent_cost.py all use these functions, so
they read the same files and count a request the same way. Transcripts are only ever read.

Rows used: type assistant, sessionId, agentId, isSidechain, isApiErrorMessage, cwd, timestamp, uuid,
message.id, message.model, message.usage. Subagent transcripts live under <session-id>/subagents/.

Stdlib only, Python 3.9+.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from agentflow import pricing

Row = dict[str, Any]

GENERIC_LEAVES = ("backend", "frontend", "src", "app", "api", "web", "server", "client")
WORKTREE_RE = re.compile(r"/([^/]+)/(?:\.worktrees|\.claude/worktrees|\.codex/worktrees|worktrees)/([^/]+)")
CHUNK_BYTES = 1024 * 1024


def project_of(cwd: str | None) -> tuple[str, str | None]:
    """Name a session by its folder: '/home/me/code/acme/.worktrees/i42/backend' -> ('acme', 'i42')."""
    if not cwd:
        return "?", None
    m = WORKTREE_RE.search(cwd)
    if m:
        return m.group(1), m.group(2)
    parts = [p for p in Path(cwd).parts if p != "/"]
    while len(parts) > 1 and parts[-1] in GENERIC_LEAVES:
        parts.pop()
    return (parts[-1] if parts else "?"), None


def sim_root() -> Path:
    """Folder scripts/simulate_sessions.py writes to (AGENTFLOW_SIM_DIR overrides)."""
    return Path(os.getenv("AGENTFLOW_SIM_DIR") or Path(tempfile.gettempdir()) / "agentflow-sim")


def roots(var: str, default: Path, sim: str) -> list[Path]:
    """Folders to read: the environment variable (or the default) plus the simulator's folder."""
    paths = [Path(p).expanduser() for p in os.getenv(var, str(default)).split(os.pathsep)]
    return [*paths, sim_root() / sim]


def claude_roots() -> list[Path]:
    """The ~/.claude/projects-like folders (CLAUDE_PROJECTS_DIR overrides)."""
    return roots("CLAUDE_PROJECTS_DIR", Path.home() / ".claude/projects", "projects")


def subagent_files(transcript: Path) -> list[Path]:
    """The subagent transcripts of a session's main transcript."""
    return sorted((transcript.with_suffix("") / "subagents").glob("**/*.jsonl"))


def fresh(f: Path, cutoff: float) -> bool:
    """Return True when a file was modified after the cutoff."""
    try:
        return f.stat().st_mtime >= cutoff
    except OSError:
        return False


def claude_files(folders: list[Path], cutoff: float = 0.0) -> Iterator[Path]:
    """Yield the transcripts of every session with a file modified after the cutoff, main transcript first.

    A session is taken whole (main and all subagent files), so that its total does not depend on which
    of its files changed recently.
    """
    for root in folders:
        if not root.is_dir():
            continue
        for proj in sorted(root.iterdir()):
            if not proj.is_dir():
                continue
            mains = {f for f in proj.glob("*.jsonl") if fresh(f, cutoff)}
            for sub in proj.glob("*/subagents/**/*.jsonl"):
                if fresh(sub, cutoff):
                    mains.add(proj / f"{sub.relative_to(proj).parts[0]}.jsonl")
            for main in sorted(mains):
                if main.is_file():
                    yield main
                yield from subagent_files(main)


def identify(path: str, row: Row) -> tuple[str, str | None]:
    """Return (session id, agent id); the agent id is None for the main conversation."""
    parts = Path(path).parts
    stem = Path(path).stem
    nested = "subagents" in parts
    sid = row.get("sessionId") or (parts[parts.index("subagents") - 1] if nested else stem)
    agent = (row.get("agentId") or stem) if nested or row.get("isSidechain") else None
    return str(sid), str(agent) if agent else None


def timestamp(value: Any) -> float | None:
    """Parse an ISO-8601 timestamp; None when missing or malformed."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def local_time(text: str, end: bool = False) -> float:
    """Parse a --since/--until value (local time). A bare date as the end includes that whole day."""
    moment = datetime.fromisoformat(text)
    if end and len(text) == 10:
        moment += timedelta(days=1)
    return moment.timestamp()


def usage_of(row: Row) -> tuple[str, Any, Mapping[str, Any]] | None:
    """Return (message id, model, usage) of an assistant row, or None when the row reports no request."""
    if row.get("type") != "assistant" or row.get("isApiErrorMessage"):
        return None
    msg = row.get("message")
    if not isinstance(msg, dict) or not isinstance(msg.get("usage"), dict):
        return None
    if str(msg.get("model") or "").startswith("<"):  # "<synthetic>": written by Claude Code itself, no API request
        return None
    key = msg.get("id") or row.get("uuid") or str(row.get("timestamp"))
    return str(key), msg.get("model"), msg["usage"]


def claim(claims: dict[str, str], key: str, owner: str) -> bool:
    """One message id counts in one place: the first session (or subagent) that reports it owns it."""
    return claims.setdefault(key, owner) == owner


def parse_line(raw: bytes) -> Row | None:
    """Parse one transcript line; None when blank, half-written or not an object."""
    if not raw.strip():
        return None
    try:
        row = json.loads(raw)
    except (UnicodeDecodeError, ValueError):
        return None
    return row if isinstance(row, dict) else None


@dataclass
class Record:
    """One request and where it came from."""

    request: pricing.Request
    session: str
    agent: str | None
    ts: float


class Ledger:
    """Every request read so far, one per message id (a repeated id updates it, never adds)."""

    def __init__(self) -> None:
        """Start empty."""
        self.records: dict[str, Record] = {}
        self.claims: dict[str, str] = {}
        self.cwds: dict[str, str] = {}  # session id -> the first folder seen

    def add_row(self, path: str, row: Row) -> None:
        """Record the request of one row, if it has one."""
        sid, agent = identify(path, row)
        if isinstance(row.get("cwd"), str) and row["cwd"]:
            self.cwds.setdefault(sid, row["cwd"])
        found = usage_of(row)
        if not found:
            return
        key, model, usage = found
        if not claim(self.claims, key, f"{sid}:{agent}" if agent else sid):
            return
        old = self.records.get(key)
        ts = old.ts if old else timestamp(row.get("timestamp")) or 0.0
        self.records[key] = Record(pricing.request_from_usage(model, usage, agent is not None), sid, agent, ts)

    def read(self, path: Path, offset: int = 0, deadline: float | None = None) -> tuple[int, bool]:
        """Read complete lines from offset; return (new offset, False when the deadline stopped it early).

        A last line without a newline is still being written: it is left for the next read.
        """
        try:
            fh = path.open("rb")
        except OSError:
            return offset, True
        with fh:
            fh.seek(offset)
            rest = b""
            while True:
                if deadline is not None and time.monotonic() > deadline:
                    return offset, False
                chunk = fh.read(CHUNK_BYTES)
                if not chunk:
                    return offset, True
                lines = (rest + chunk).split(b"\n")
                rest = lines.pop()
                for raw in lines:
                    row = parse_line(raw)
                    if row is not None:
                        self.add_row(str(path), row)
                    offset += len(raw) + 1
