"""The session history archive: one SQLite file that outlives the transcripts (docs/SESSIONS.md, ADR 8).

AGENTFLOW_HOME/history.sqlite3. It holds numbers, names and ids, never prompt, reply or tool text.
One row of `sessions` is one conversation: a session, or a subagent (its parent_id names the
session). A session's total is its own row plus its subagents' rows.

`daily` splits each conversation's tokens and cost by local day and model. `claims` records which
conversation counts each message id and tool call, so a copy in another transcript stays uncounted
after the first transcript is deleted.

One Archive object writes, behind a lock; every read opens its own read-only connection.
Stdlib only, Python 3.9+: scripts/agent_sessions.py imports it without the venv.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
from collections.abc import Iterator, Mapping, Sequence, Set
from datetime import datetime
from pathlib import Path
from typing import Any

from agentflow import inbox, pricing

SCHEMA_VERSION = 1
BUSY_TIMEOUT_S = 5.0
TOKEN_KINDS = ("input", "cache_write_5m", "cache_write_1h", "cache_read", "output")
COLUMNS = (
    "id",
    "agent",
    "surface",
    "project",
    "worktree",
    "role",
    "parent_id",
    "model",
    "models",
    "effort",
    "first_ts",
    "last_ts",
    "status",
    "turns",
    "tools",
    "errors",
    "input_tokens",
    "cache_write_5m_tokens",
    "cache_write_1h_tokens",
    "cache_read_tokens",
    "output_tokens",
    "cost_usd",
    "cost_by_kind",
    "unpriced_tokens",
    "assumed_ttl",
    "cost_checked",
    "transcript",
)
DAILY_COLUMNS = (
    "session_id",
    "day",
    "model",
    "input_tokens",
    "cache_write_tokens",
    "cache_read_tokens",
    "output_tokens",
    "cost_usd",
)
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions ({", ".join(COLUMNS)}, PRIMARY KEY (id));
CREATE INDEX IF NOT EXISTS sessions_last ON sessions (last_ts);
CREATE INDEX IF NOT EXISTS sessions_parent ON sessions (parent_id);
CREATE TABLE IF NOT EXISTS daily ({", ".join(DAILY_COLUMNS)}, PRIMARY KEY (session_id, day, model));
CREATE TABLE IF NOT EXISTS claims (message_id TEXT PRIMARY KEY, session_id TEXT NOT NULL);
"""

Record = Mapping[str, Any]
Entry = dict[str, Any]


def db_path() -> Path:
    """Return the archive's default location (AGENTFLOW_HOME moves it)."""
    return inbox.home() / "history.sqlite3"


def local_day(ts: float) -> str:
    """Return the local date of a Unix time, as agent_cost.py --by day groups requests."""
    return datetime.fromtimestamp(ts).date().isoformat()


class Archive:
    """The one writing connection to the archive."""

    def __init__(self, path: Path) -> None:
        """Open or create the archive; raise sqlite3.Error for a file written by a newer version."""
        self.path = path
        inbox.ensure_dir(path.parent)
        os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))  # SQLite gives -wal and -shm the same mode
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_S, check_same_thread=False)
        try:
            self._prepare()
        except sqlite3.Error:
            self._conn.close()
            raise

    def _prepare(self) -> None:
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        with self._conn:
            self._conn.executescript(SCHEMA)
            row = self._conn.execute("SELECT version FROM schema_version").fetchone()
            if row is None:
                self._conn.execute("INSERT INTO schema_version VALUES (?)", (SCHEMA_VERSION,))
            elif row[0] != SCHEMA_VERSION:
                raise sqlite3.DatabaseError(f"archive schema {row[0]}, this code writes {SCHEMA_VERSION}")

    def claims(self) -> dict[str, str]:
        """Return every message id already counted, with the conversation that counts it."""
        with self._lock:
            return dict(self._conn.execute("SELECT message_id, session_id FROM claims"))

    def claims_of_deleted(self, transcripts: Set[str]) -> dict[str, str]:
        """Return the claims of conversations whose transcript is not among these paths.

        Their rows cannot be recounted, so what they counted stays theirs.
        """
        with self._lock:
            found = self._conn.execute(
                "SELECT c.message_id, c.session_id, s.transcript FROM claims c JOIN sessions s ON s.id = c.session_id"
            )
            return {key: sid for key, sid, path in found if path not in transcripts}

    def reclaim(self, claims: Mapping[str, str]) -> None:
        """Move the claims already held to the conversations given here."""
        with self._lock, self._conn:
            self._conn.executemany(
                "UPDATE claims SET session_id = ? WHERE message_id = ? AND session_id != ?",
                [(sid, key, sid) for key, sid in claims.items()],
            )

    def write(self, records: Sequence[Record]) -> None:
        """Insert or replace conversations in one transaction.

        A record has every name in COLUMNS, plus "daily" (rows of DAILY_COLUMNS) and "claims" (message ids).
        """
        if not records:
            return
        with self._lock, self._conn:
            for r in records:
                self._conn.execute(_insert("sessions", COLUMNS, "REPLACE"), [r[c] for c in COLUMNS])
                self._conn.execute("DELETE FROM daily WHERE session_id = ?", (r["id"],))
                self._conn.executemany(_insert("daily", DAILY_COLUMNS, "REPLACE"), r["daily"])
                self._conn.executemany(
                    "INSERT OR IGNORE INTO claims VALUES (?, ?)", [(message, r["id"]) for message in r["claims"]]
                )

    def close(self) -> None:
        """Close the connection."""
        with self._lock:
            self._conn.close()


def _insert(table: str, columns: tuple[str, ...], on_conflict: str) -> str:
    return f"INSERT OR {on_conflict} INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})"


@contextlib.contextmanager
def reader(path: Path) -> Iterator[sqlite3.Connection | None]:
    """Open a read-only connection; yield None when there is no archive yet."""
    if not path.is_file():
        yield None
        return
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=BUSY_TIMEOUT_S)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _add(values: Sequence[float | None]) -> float | None:
    """Sum the known costs; None when none is known (unknown is not $0)."""
    known = [v for v in values if v is not None]
    return float(sum(known)) if known else None


def _merge(dicts: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Add up per-model or per-kind dictionaries."""
    out: dict[str, Any] = {}
    for d in dicts:
        for key, value in d.items():
            if isinstance(value, dict):
                out[key] = _merge([out.get(key, {}), value])
            elif value is not None:
                out[key] = (out.get(key) or 0) + value
            else:
                out.setdefault(key, None)
    return out


def _tokens(rows: Sequence[sqlite3.Row]) -> dict[str, int]:
    return {kind: sum(r[f"{kind}_tokens"] for r in rows) for kind in TOKEN_KINDS}


def add_subagents(cost: Mapping[str, Any], rows: Sequence[sqlite3.Row]) -> dict[str, Any]:
    """Add archived subagent rows to a cost split (main conversation, subagents, total)."""
    subagents = _add([cost["subagents"], *[r["cost_usd"] for r in rows]])
    unpriced = sum(r["unpriced_tokens"] for r in rows)
    return {
        "main": cost["main"],
        "subagents": subagents,
        "total": _add([cost["main"], subagents]),
        "by_model": _merge([cost["by_model"], *[json.loads(r["models"]) for r in rows]]),
        "by_kind": _merge([cost["by_kind"], *[json.loads(r["cost_by_kind"]) for r in rows]]),
        "unpriced_tokens": cost["unpriced_tokens"] + unpriced,
        "subagent_tokens_unpriced": cost["subagent_tokens_unpriced"] + unpriced,
        "assumed_ttl": cost["assumed_ttl"] or any(r["assumed_ttl"] for r in rows),
    }


def add_tools(own: Mapping[str, int], subagents: Sequence[Mapping[str, int]]) -> dict[str, int]:
    """Tool calls by name of a conversation and its subagents."""
    return _merge([dict(own), *[dict(tools) for tools in subagents]])


def _cost(row: sqlite3.Row, children: Sequence[sqlite3.Row]) -> dict[str, Any]:
    """Return the cost split the board shows: main conversation, subagents, total."""
    by_kind = dict.fromkeys((*pricing.KINDS, pricing.WEB_SEARCH), 0.0)
    by_kind.update(json.loads(row["cost_by_kind"]))
    own = {
        "main": row["cost_usd"],
        "subagents": None,
        "by_model": json.loads(row["models"]),
        "by_kind": by_kind,
        "unpriced_tokens": row["unpriced_tokens"],
        "subagent_tokens_unpriced": 0,
        "assumed_ttl": bool(row["assumed_ttl"]),
    }
    return add_subagents(own, children)


def _entry(row: sqlite3.Row, children: Sequence[sqlite3.Row]) -> Entry:
    """Shape a row like Session.public(), plus token counts by kind (own and with subagents)."""
    tokens = _tokens([row])
    return {
        "id": row["id"],
        "agent": row["agent"],
        "parent": row["parent_id"],
        "surface": row["surface"],
        "cwd": None,  # not archived, like the title (message text) and the branch
        "branch": None,
        "title": None,
        "last": "",
        "project": row["project"],
        "worktree": row["worktree"],
        "role": row["role"],
        "model": row["model"],
        "effort": row["effort"],
        "first_ts": row["first_ts"],
        "last_ts": row["last_ts"],
        "status": row["status"],
        "usage": {
            "in": tokens["input"] + tokens["cache_write_5m"] + tokens["cache_write_1h"],
            "out": tokens["output"],
            "cache_read": tokens["cache_read"],
            "turns": row["turns"],
        },
        "tools": json.loads(row["tools"]),
        "total_tools": add_tools(json.loads(row["tools"]), [json.loads(c["tools"]) for c in children]),
        "errors": row["errors"],
        "cost_usd": row["cost_usd"],
        "cost_by_model": json.loads(row["models"]),
        "unpriced_tokens": row["unpriced_tokens"],
        "cost_checked": row["cost_checked"],
        "cost": _cost(row, children),
        "tokens": tokens,
        "total_tokens": _tokens([row, *children]),
        "transcript": row["transcript"],
        "archived": True,
    }


def _entries(conn: sqlite3.Connection, where: str, args: Sequence[Any]) -> list[Entry]:
    """Return the matching conversations, newest first, each with its subagents added up."""
    rows = conn.execute(f"SELECT * FROM sessions WHERE {where} ORDER BY last_ts DESC", args).fetchall()
    children: dict[str, list[sqlite3.Row]] = {}
    for child in conn.execute(
        f"SELECT * FROM sessions WHERE parent_id IN (SELECT id FROM sessions WHERE {where})", args
    ).fetchall():
        children.setdefault(child["parent_id"], []).append(child)
    return [_entry(r, children.get(r["id"], [])) for r in rows]


def subagents(path: Path, session_id: str) -> list[sqlite3.Row]:
    """Return the archived rows of a session's subagents."""
    with reader(path) as conn:
        return [] if conn is None else conn.execute("SELECT * FROM sessions WHERE parent_id = ?", (session_id,)).fetchall()


def entries(path: Path, since: float = 0.0, until: float | None = None) -> list[Entry]:
    """Return the conversations active at some moment between since and until, newest first."""
    with reader(path) as conn:
        if conn is None:
            return []
        end = float("inf") if until is None else until
        return _entries(conn, "last_ts >= ? AND first_ts <= ?", (since, end))


def entry(path: Path, session_id: str) -> Entry | None:
    """Return one conversation, or None when the archive does not have it."""
    with reader(path) as conn:
        found = [] if conn is None else _entries(conn, "id = ?", (session_id,))
        return found[0] if found else None


def per_day(
    path: Path, since: float = 0.0, until: float | None = None, project: str | None = None, model: str | None = None
) -> dict[str, Any]:
    """Return sessions, tokens and cost per local day, and the projects and models that can be chosen.

    A subagent counts as its session. A day's cost is None when nothing that day could be priced.
    """
    out: dict[str, Any] = {"days": [], "projects": [], "models": []}
    where, args = ["d.day >= ?"], [local_day(since)]
    for clause, value in (
        ("d.day <= ?", None if until is None else local_day(until)),
        ("s.project = ?", project),
        ("d.model = ?", model),
    ):
        if value:
            where.append(clause)
            args.append(value)
    with reader(path) as conn:
        if conn is None:
            return out
        rows = conn.execute(
            "SELECT d.day AS day, COUNT(DISTINCT COALESCE(s.parent_id, s.id)) AS sessions, "
            "SUM(d.input_tokens + d.cache_write_tokens + d.cache_read_tokens + d.output_tokens) AS tokens, "
            "SUM(d.cost_usd) AS cost_usd FROM daily d JOIN sessions s ON s.id = d.session_id "
            f"WHERE {' AND '.join(where)} GROUP BY d.day ORDER BY d.day DESC",
            args,
        )
        out["days"] = [dict(r) for r in rows]
        out["projects"] = [r[0] for r in conn.execute("SELECT DISTINCT project FROM sessions ORDER BY project")]
        out["models"] = [r[0] for r in conn.execute("SELECT DISTINCT model FROM daily WHERE model != '' ORDER BY model")]
    return out
