"""Turn watched sessions into history rows (agentflow/history.py), and read old transcripts into it.

The watcher calls record() for what it ingests. backfill() reads every transcript the watcher does
not follow. replay() reads one archived session's activity again, while its transcript still exists.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentflow import history, pricing, transcripts

from .claude import ClaudeParser
from .codex import CodexParser
from .model import Activity, Session, stamp

if TYPE_CHECKING:
    from .watcher import Parser, SessionWatcher

logger = logging.getLogger("agentflow.sessions")


class Scratch:
    """A session store for reading transcripts without showing them as live sessions."""

    def __init__(self) -> None:
        """Start empty."""
        self.sessions: dict[str, Session] = {}

    def get(self, sid: str, agent: str, parent: str | None = None) -> Session:
        """Return the session with this id, creating it if needed."""
        s = self.sessions.get(sid)
        if not s:
            s = self.sessions[sid] = Session(sid, agent, parent)
        elif parent and not s.parent:
            s.parent = parent
        return s


def start_dirs(sessions: Iterable[Session]) -> set[str]:
    """Return the folders the top-level Claude Code sessions among these started in."""
    return {s.start_dir for s in sessions if s.agent == "claude" and not s.parent and s.start_dir}


def _by_model(s: Session) -> dict[str, dict[str, Any]]:
    """Token counts and cost per model. Codex reports totals only, so they go to its latest model, unpriced."""
    if s.agent != "codex":
        return s.tally.by_model()
    if not s.model:
        return {}
    counts = {"input": s.tok["in"], "cache_read": s.tok["cache_read"], "output": s.tok["out"]}
    return {s.model: {**dict.fromkeys(history.TOKEN_KINDS, 0), **counts, "cost_usd": None}}


def _day_rows(s: Session) -> list[tuple[Any, ...]]:
    """Rows of the daily table. A conversation with no priced or counted request still counts on its first day."""
    days = s.days if s.agent != "codex" else {}
    rows = [
        (
            s.id,
            day,
            model,
            m["input"],
            m["cache_write_5m"] + m["cache_write_1h"],
            m["cache_read"],
            m["output"],
            m["cost_usd"],
        )
        for day, tally in days.items()
        for model, m in tally.by_model().items()
    ]
    if rows:
        return rows
    day = history.local_day(s.first_ts)
    if s.agent == "codex":
        return [(s.id, day, s.model or "", s.tok["in"], 0, s.tok["cache_read"], s.tok["out"], None)]
    return [(s.id, day, s.model or "", 0, 0, 0, 0, None)]


def record(s: Session, transcript: str) -> dict[str, Any]:
    """Return a session's history row. Takes the message ids claimed since the last call."""
    card = s.card_view()
    models = _by_model(s)
    tokens = {kind: sum(m[kind] for m in models.values()) for kind in history.TOKEN_KINDS}
    claimed, s.new_claims = s.new_claims, []
    return {
        "id": s.id,
        "agent": s.agent,
        "surface": card["surface"],
        "project": s.project,
        "worktree": s.worktree,
        "role": card["role"],
        "parent_id": s.parent,
        "model": card["model"],
        "models": json.dumps(models),
        "effort": card["effort"],
        "first_ts": s.first_ts,
        "last_ts": s.last_ts,
        "status": "ended" if card["ended"] else "waiting" if s.waiting else s.status,
        "turns": s.tok["turns"],
        "tools": json.dumps(s.tools),
        "errors": s.errors,
        **{f"{kind}_tokens": tokens[kind] for kind in history.TOKEN_KINDS},
        "cost_usd": s.tally.cost_usd,
        "cost_by_kind": json.dumps(s.tally.by_kind()),
        "unpriced_tokens": s.tally.unpriced_tokens,
        "assumed_ttl": int(s.tally.assumed_ttl),
        "cost_checked": pricing.price_info()["checked"] if s.agent != "codex" else None,
        "transcript": transcript,
        "daily": _day_rows(s),
        "claims": claimed,
    }


def save(archive: history.Archive, records: list[dict[str, Any]]) -> None:
    """Write rows; a failing disk or database is logged and never stops the watcher."""
    try:
        archive.write(records)
    except (sqlite3.Error, OSError):
        logger.exception("could not write %d session(s) to the history archive", len(records))


def _parse(parser: Parser, store: Scratch, path: str) -> Iterator[tuple[Session, Activity | None]]:
    """Apply every row of a file; yield each touched session, once with None and once per activity."""
    with open(path, "rb") as fh:
        for raw in fh:
            row = transcripts.parse_line(raw)
            if row is None:
                continue
            yield from parser.rows(store, path, row)
            if parser.last is not None:
                yield parser.last, None
                parser.last = None


def _files(claude_roots: list[Path], codex_roots: list[Path]) -> Iterator[tuple[str, str]]:
    """Yield (agent, path) for every transcript on disk, in the order agent_cost.py reads them."""
    for path in transcripts.claude_files(claude_roots):
        yield "claude", str(path)
    for root in codex_roots:
        for path in sorted(root.glob("**/rollout-*.jsonl")):
            yield "codex", str(path)


def backfill(watcher: SessionWatcher, archive: history.Archive) -> int:
    """Archive every transcript the watcher does not follow; return how many files were read.

    Sessions the watcher holds are left to it: it has their newest state.
    """
    claude = ClaudeParser(watcher.claude.roots)
    claude.claims = watcher.claude.claims  # one message id counts once across live and old transcripts
    codex = CodexParser(watcher.codex.roots, 0)
    parsers: dict[str, Parser] = {"claude": claude, "codex": codex}
    store, count = Scratch(), 0
    for agent, path in _files(claude.roots, codex.roots):
        if path in watcher.tails:
            continue
        try:
            touched = {s.id: s for s, _ in _parse(parsers[agent], store, path)}
            records = [record(s, path) for s in touched.values()]
        except Exception:  # noqa: BLE001 - one unreadable transcript must never stop the backfill
            logger.exception("history backfill could not read %s", path)
            continue
        with watcher.lock:
            save(archive, [r for r in records if r["id"] not in watcher.sessions])
        count += 1
    with watcher.lock:
        watcher.past_dirs |= start_dirs(store.sessions.values())
    return count


def replay(entry: history.Entry) -> tuple[str | None, list[Activity]]:
    """Return an archived session's title and recent activity from its transcript; nothing when it is gone."""
    path = entry["transcript"]
    if not path or not os.path.isfile(path):
        return None, []
    parser: Parser = CodexParser([], 0) if entry["agent"] == "codex" else ClaudeParser([])
    store = Scratch()
    try:
        for s, act in _parse(parser, store, path):
            if act is not None and s.id == entry["id"]:
                stamp(s, act)
    except OSError:
        return None, []
    found = store.sessions.get(entry["id"])
    return (found.title, list(found.recent)) if found else (None, [])


def public(entry: history.Entry) -> dict[str, Any]:
    """Return the browser's view of an archived session: the transcript path becomes "does it still exist"."""
    return {**entry, "transcript": bool(entry["transcript"]) and os.path.isfile(entry["transcript"])}
