"""Tail every recent Claude Code and Codex transcript and publish session updates.

No hooks needed: sessions from VS Code, the terminal, Claude Squad, `claude -p` and `codex exec`
all write transcripts. The watcher reads the new part of each recent file once a second.
"""

import json
import logging
import os
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .claude import ClaudeParser, Hit, Row, Store
from .codex import CodexParser
from .model import Activity, Session

logger = logging.getLogger("agentflow.sessions")
Publish = Callable[[dict[str, Any]], None]

POLL_S = 1.0
RESCAN_S = 4.0
SECONDS_PER_HOUR = 3600


class Parser(Protocol):
    """Common interface of ClaudeParser and CodexParser."""

    last: Session | None

    def files(self, cutoff: float) -> Iterator[Path]:
        """Yield transcript files modified after the cutoff."""
        ...

    def rows(self, store: Store, path: str, row: Row) -> Iterator[Hit]:
        """Apply one row and yield the activities it produced."""
        ...


@dataclass
class Tail:
    """Read position in one transcript file."""

    parser: Parser
    quiet: bool  # files present at startup are read silently; files that appear later stream every event
    offset: int = 0
    buf: bytes = b""


def sim_root() -> Path:
    """Folder scripts/simulate_sessions.py writes to (AGENTFLOW_SIM_DIR overrides)."""
    return Path(os.getenv("AGENTFLOW_SIM_DIR") or Path(tempfile.gettempdir()) / "agentflow-sim")


def _dirs(var: str, default: Path, sim: str) -> list[Path]:
    paths = [Path(p).expanduser() for p in os.getenv(var, str(default)).split(os.pathsep)]
    return [*paths, sim_root() / sim]


class SessionWatcher:
    """Keeps every recent session in memory and publishes each change."""

    def __init__(self, publish: Publish) -> None:
        """Create a watcher that sends {"kind": "cc_update", ...} events to publish()."""
        self.publish = publish
        self.lookback_h = float(os.getenv("CC_LOOKBACK_HOURS", "12"))
        home = Path.home()
        self.parsers: list[Parser] = [
            ClaudeParser(_dirs("CLAUDE_PROJECTS_DIR", home / ".claude/projects", "projects")),
            CodexParser(_dirs("CODEX_SESSIONS_DIR", home / ".codex/sessions", "codex"), self.lookback_h),
        ]
        self.sessions: dict[str, Session] = {}
        self.tails: dict[str, Tail] = {}
        self.lock = threading.Lock()
        self._last_scan = 0.0

    # ------------------------------------------------------------ store
    def get(self, sid: str, agent: str, parent: str | None = None) -> Session:
        """Return the session with this id, creating it if needed."""
        s = self.sessions.get(sid)
        if not s:
            s = self.sessions[sid] = Session(sid, agent, parent)
        elif parent and not s.parent:
            s.parent = parent
        return s

    def snapshot(self) -> list[dict[str, Any]]:
        """Return every session's public view."""
        with self.lock:
            return [s.public() for s in self.sessions.values()]

    def session(self, sid: str) -> tuple[dict[str, Any] | None, list[Activity]]:
        """Return one session's public view and its recent activity."""
        with self.lock:
            s = self.sessions.get(sid)
            return (s.public(), list(s.recent)) if s else (None, [])

    def mark_waiting(self, sid: str, msg: str) -> None:
        """Flag a session as waiting for the user's permission (from the optional hook)."""
        with self.lock:
            s = self.sessions.get(sid)
            if not s:
                return
            s.waiting = True
            act = self._stamp(s, {"type": "waiting", "ts": time.time(), "text": msg})
        self._emit(s, act)

    def link_dispatch(self, parent_cwd: str, child_sid: str, label: str) -> str | None:
        """Link the planner (the most recent top-level session in that folder) to a headless implementer."""
        with self.lock:
            child = self.get(child_sid, "claude")
            real = os.path.realpath(parent_cwd)
            cands = [
                s
                for s in self.sessions.values()
                if s.id != child_sid and s.cwd and s.parent is None and os.path.realpath(s.cwd) == real
            ]
            parent = max(cands, key=lambda s: s.last_ts, default=None)
            child.dispatch_from = parent.id if parent else None
            child.dispatch_label = label
        self._emit(child, None)
        return child.dispatch_from

    # ------------------------------------------------------------ loop
    def start(self) -> None:
        """Start polling in a daemon thread."""
        threading.Thread(target=self._loop, daemon=True, name="session-watcher").start()

    def _loop(self) -> None:
        first = True
        while True:
            try:
                self.tick(initial=first)
            except Exception:  # noqa: BLE001 - one unreadable file must never stop the watcher
                logger.exception("session watcher tick failed")
            first = False
            time.sleep(POLL_S)

    def tick(self, initial: bool = False) -> None:
        """Discover new files (every few seconds) and read what was appended to each."""
        now = time.time()
        if initial or now - self._last_scan > RESCAN_S:
            cutoff = now - self.lookback_h * SECONDS_PER_HOUR
            for parser in self.parsers:
                for f in parser.files(cutoff):
                    self.tails.setdefault(str(f), Tail(parser=parser, quiet=initial))
            self._last_scan = now
        for path, tail in list(self.tails.items()):
            self._read(path, tail)

    def _read(self, path: str, tail: Tail) -> None:
        try:
            size = os.path.getsize(path)
        except OSError:
            self.tails.pop(path, None)
            return
        if size < tail.offset:  # the file was rewritten
            tail.offset, tail.buf = 0, b""
        if size == tail.offset:
            return
        with open(path, "rb") as fh:
            fh.seek(tail.offset)
            chunk = fh.read(size - tail.offset)
        tail.offset = size
        lines = (tail.buf + chunk).split(b"\n")
        tail.buf = lines.pop()  # the last line may still be half-written
        self.ingest(tail.parser, path, lines, quiet=tail.quiet)
        tail.quiet = False

    def ingest(self, parser: Parser, path: str, lines: list[bytes], quiet: bool) -> None:
        """Parse lines of one file and publish what changed."""
        touched: dict[str, Session] = {}
        hits: list[tuple[Session, Activity]] = []
        with self.lock:
            for raw in lines:
                row = _json(raw)
                if row is None:
                    continue
                for s, act in parser.rows(self, path, row):
                    hits.append((s, self._stamp(s, act)))
                if parser.last is not None:
                    touched.setdefault(parser.last.id, parser.last)
                    parser.last = None
        if not quiet:
            for s, act in hits:
                self._emit(s, act)
            touched = {k: v for k, v in touched.items() if k not in {s.id for s, _ in hits}}
        for s in touched.values():
            self._emit(s, None)

    @staticmethod
    def _stamp(s: Session, act: Activity) -> Activity:
        act["tok"] = s.tok["in"] + s.tok["out"]  # running total, for the per-session token chart
        s.recent.append(act)
        return act

    def _emit(self, s: Session, act: Activity | None) -> None:
        self.publish(
            {
                "source": "claude-code",
                "kind": "cc_update",
                "session": s.public(),
                "activity": act,
                "ts": act["ts"] if act else time.time(),
            }
        )


def _json(raw: bytes) -> Row | None:
    if not raw.strip():
        return None
    try:
        row = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return row if isinstance(row, dict) else None
