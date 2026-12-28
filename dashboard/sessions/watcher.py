"""Tail every recent Claude Code and Codex transcript and publish session updates.

No hooks needed: sessions from VS Code, the terminal, Claude Squad, `claude -p` and `codex exec`
all write transcripts. The watcher reads the new part of each recent file once a second.
With a history archive (agentflow/history.py) it also writes each change there, and a second thread
reads the older transcripts into it once.
"""

import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from agentflow import history, pricing, transcripts

from . import archive
from .claude import ClaudeParser, Hit, Row, Store
from .codex import CodexParser
from .model import INBOX_TTL_S, Activity, Session, stamp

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


class SessionWatcher:
    """Keeps every recent session in memory and publishes each change."""

    def __init__(self, publish: Publish) -> None:
        """Create a watcher that sends {"kind": "cc_update", ...} events to publish()."""
        self.publish = publish
        self.lookback_h = float(os.getenv("CC_LOOKBACK_HOURS", "12"))
        home = Path.home()
        self.claude = ClaudeParser(transcripts.claude_roots())
        self.codex = CodexParser(transcripts.roots("CODEX_SESSIONS_DIR", home / ".codex/sessions", "codex"), self.lookback_h)
        self.parsers: list[Parser] = [self.claude, self.codex]
        self.archive: history.Archive | None = None
        self.sessions: dict[str, Session] = {}
        self.past_dirs: set[str] = set()  # where the Claude Code sessions read by the backfill started
        self.tails: dict[str, Tail] = {}
        self.lock = threading.Lock()
        self._last_scan = 0.0
        self._settled = False
        self._archived_subagents: dict[str, tuple[float, list[sqlite3.Row]]] = {}  # parent id -> (read at, rows)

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
            return [self._view(s) for s in self.sessions.values()]

    def session(self, sid: str) -> tuple[dict[str, Any] | None, list[Activity]]:
        """Return one session's public view and its recent activity."""
        with self.lock:
            s = self.sessions.get(sid)
            return (self._view(s), list(s.recent)) if s else (None, [])

    def _view(self, s: Session) -> dict[str, Any]:
        """Return a session's public view plus its totals with subagents: cost split and tool calls.

        A subagent that is not live (its transcript was deleted) counts with its archived row.
        """
        subagents, total = pricing.Tally(), pricing.Tally()
        children = [child for child in list(self.sessions.values()) if child.parent == s.id]
        for child in children:
            subagents.merge(child.tally)
        gone = [row for row in self._archived(s) if row["id"] not in self.sessions]
        total.merge(s.tally)
        total.merge(subagents)
        cost = {
            "main": s.tally.cost_usd,
            "subagents": subagents.cost_usd,
            "total": total.cost_usd,
            "by_model": total.by_model(),
            "by_kind": total.by_kind(),
            "unpriced_tokens": total.unpriced_tokens,
            "subagent_tokens_unpriced": subagents.unpriced_tokens,
            "assumed_ttl": total.assumed_ttl,
        }
        total_tools = history.add_tools(s.tools, [c.tools for c in children] + [json.loads(r["tools"]) for r in gone])
        return {**s.public(), "cost": history.add_subagents(cost, gone) if gone else cost, "total_tools": total_tools}

    def _archived(self, s: Session) -> list[sqlite3.Row]:
        """The archived subagent rows of a session, read at most every INBOX_TTL_S."""
        if not self.archive or s.parent:
            return []
        now = time.monotonic()
        read_at, rows = self._archived_subagents.get(s.id, (float("-inf"), []))
        if now - read_at >= INBOX_TTL_S:
            try:
                rows = history.subagents(self.archive.path, s.id)
            except sqlite3.Error:
                logger.exception("could not read the subagents of %s from the history archive", s.id)
            self._archived_subagents[s.id] = (now, rows)
        return rows

    def start_dirs(self) -> set[str]:
        """Return the folders Claude Code sessions started in: the live ones and those the backfill read."""
        with self.lock:
            return self.past_dirs | archive.start_dirs(self.sessions.values())

    # ------------------------------------------------------------ history
    def attach(self, store: history.Archive) -> None:
        """Write sessions to this archive from now on, and do not recount the messages it already holds."""
        self.archive = store
        self.claude.claims.update(store.claims())

    @property
    def archive_path(self) -> Path:
        """Where history is read from."""
        return self.archive.path if self.archive else history.db_path()

    def archived(self, since: float, until: float | None = None) -> list[dict[str, Any]]:
        """Return the archived sessions of a period that are not live."""
        found = history.entries(self.archive_path, since, until)
        with self.lock:
            live = set(self.sessions)
        return [archive.public(e) for e in found if e["id"] not in live]

    def detail(self, sid: str) -> tuple[dict[str, Any] | None, list[Activity]]:
        """Like session(); for a session that is not live, return its archived summary.

        Its activity is read again from the transcript, so there is none once the transcript is gone.
        """
        info, acts = self.session(sid)
        if info:
            return info, acts
        entry = history.entry(self.archive_path, sid)
        if not entry:
            return None, []
        title, acts = archive.replay(entry)
        return {**archive.public(entry), "title": title}, acts

    def backfill(self) -> None:
        """Read every transcript that is not followed live into the archive, then tell the browsers."""
        if not self.archive:
            return
        started = time.monotonic()
        files = archive.backfill(self, self.archive)
        logger.info("history backfill: %d transcripts in %.1f s", files, time.monotonic() - started)
        self.publish({"source": "server", "kind": "history", "files": files})

    def mark_waiting(self, sid: str, msg: str) -> None:
        """Flag a session as waiting for the user's permission (from the optional hook)."""
        with self.lock:
            s = self.sessions.get(sid)
            if not s:
                return
            s.waiting = True
            act = stamp(s, {"type": "waiting", "ts": time.time(), "text": msg})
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
            if first and self.archive:  # after the first tick: the board is filled before old files are read
                threading.Thread(target=self.backfill, daemon=True, name="history-backfill").start()
            first = False
            time.sleep(POLL_S)

    def settle(self) -> None:
        """Decide, before anything is read, which conversation counts each copied message and tool call.

        Every Claude transcript is read in the order scripts/agent_cost.py reads it, so both split alike,
        however the live files and the backfill are read afterwards. An archive written under another
        order is corrected here, and the backfill rewrites its rows.
        """
        started = time.monotonic()
        paths = list(transcripts.claude_files(self.claude.roots))
        ledger = transcripts.Ledger()
        try:
            if self.archive:
                ledger.claims.update(self.archive.claims_of_deleted({str(p) for p in paths}))
            for path in paths:
                self._settle_file(ledger, path)
            if self.archive:
                self.archive.reclaim(ledger.claims)
        except sqlite3.Error:  # the board must still start: the claims attach() loaded stay
            logger.exception("could not settle which session counts copied messages")
            return
        with self.lock:
            self.claude.claims.update(ledger.claims)
        logger.info("copied messages settled: %d transcripts in %.1f s", len(paths), time.monotonic() - started)

    @staticmethod
    def _settle_file(ledger: transcripts.Ledger, path: Path) -> None:
        try:
            ledger.read(path)
        except Exception:  # noqa: BLE001 - one unreadable transcript must never stop the watcher
            logger.exception("could not read %s", path)

    def tick(self, initial: bool = False) -> None:
        """Discover new files (every few seconds) and read what was appended to each."""
        if initial and not self._settled:
            self.settle()
            self._settled = True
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
                row = transcripts.parse_line(raw)
                if row is None:
                    continue
                for s, act in parser.rows(self, path, row):
                    hits.append((s, stamp(s, act)))
                if parser.last is not None:
                    touched.setdefault(parser.last.id, parser.last)
                    parser.last = None
            # a subagent's requests change its parent's totals
            parents = {s.parent: self.sessions[s.parent] for s in touched.values() if s.parent in self.sessions}
            records = [archive.record(s, path) for s in touched.values()] if self.archive else []
        if self.archive:
            archive.save(self.archive, records)
        if not quiet:
            for s, act in hits:
                self._emit(s, act)
            touched = {k: v for k, v in touched.items() if k not in {s.id for s, _ in hits}}
        for s in {**touched, **parents}.values():
            self._emit(s, None)

    def _emit(self, s: Session, act: Activity | None) -> None:
        with self.lock:
            view = self._view(s)
        self.publish(
            {
                "source": "claude-code",
                "kind": "cc_update",
                "session": view,
                "activity": act,
                "ts": act["ts"] if act else time.time(),
            }
        )
