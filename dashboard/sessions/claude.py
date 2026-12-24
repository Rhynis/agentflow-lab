"""Parser for Claude Code transcripts: ~/.claude/projects/<project>/<session>.jsonl.

Rows used: type user|assistant, sessionId, cwd, gitBranch, entrypoint, version, isSidechain, agentId,
isMeta, isApiErrorMessage, message.content (a string or text / tool_use / tool_result blocks),
message.usage, message.model, message.id, message.stop_reason.
Subagents live in <session>/subagents/*.jsonl (newer) or as isSidechain rows (older).
"""

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Protocol

from .model import Activity, Session, parse_ts, short, text_of

Row = dict[str, Any]
Hit = tuple[Session, Activity]


class Store(Protocol):
    """What a parser needs from the watcher."""

    def get(self, sid: str, agent: str, parent: str | None = None) -> Session:
        """Return the session with this id, creating it if needed."""
        ...


def fresh(f: Path, cutoff: float) -> bool:
    """Return True when a file was modified after the cutoff."""
    try:
        return f.stat().st_mtime >= cutoff
    except OSError:
        return False


class ClaudeParser:
    """Turns Claude Code transcript rows into session updates and activities."""

    agent = "claude"

    def __init__(self, roots: list[Path]) -> None:
        """Watch these ~/.claude/projects-like folders."""
        self.roots = roots
        self.last: Session | None = None  # session touched by the most recent row

    def files(self, cutoff: float) -> Iterator[Path]:
        """Yield transcripts modified after the cutoff."""
        for root in self.roots:
            if not root.is_dir():
                continue
            for proj in root.iterdir():
                if proj.is_dir():
                    yield from (f for f in proj.glob("*.jsonl") if fresh(f, cutoff))
                    yield from (f for f in proj.glob("*/subagents/*.jsonl") if fresh(f, cutoff))

    def rows(self, store: Store, path: str, row: Row) -> Iterator[Hit]:
        """Apply one transcript row and yield the activities it produced."""
        if row.get("type") not in ("user", "assistant"):
            return
        s = self.last = self._session(store, path, row)
        ts = parse_ts(row.get("timestamp"))
        s.touch(ts)
        if row["type"] == "user":
            yield from ((s, a) for a in self._user(s, row, ts))
        else:
            yield from ((s, a) for a in self._assistant(s, row, ts))

    @staticmethod
    def _session(store: Store, path: str, row: Row) -> Session:
        sid = row.get("sessionId") or Path(path).stem
        parent = None
        if f"{os.sep}subagents{os.sep}" in path or row.get("isSidechain"):
            parent, sid = sid, f"{sid}:{row.get('agentId') or Path(path).stem}"
        s = store.get(sid, "claude", parent)
        s.set_cwd(row.get("cwd"))
        s.branch = row.get("gitBranch") or s.branch
        s.entry = row.get("entrypoint") or s.entry
        s.version = row.get("version") or s.version
        return s

    @staticmethod
    def _user(s: Session, row: Row, ts: float) -> Iterator[Activity]:
        content = (row.get("message") or {}).get("content")
        blocks = content if isinstance(content, list) else []
        results = [c for c in blocks if isinstance(c, dict) and c.get("type") == "tool_result"]
        if not results:
            text = text_of(content)
            if not row.get("isMeta") and text.strip() and not text.lstrip().startswith("<"):
                yield s.start_turn(text, ts)
            return
        s.waiting = False
        for c in results:
            if c.get("is_error"):
                yield s.fail(text_of(c.get("content")), ts)
            else:
                yield {"type": "result", "ts": ts, "error": False, "text": short(text_of(c.get("content")), 600)}

    @staticmethod
    def _assistant(s: Session, row: Row, ts: float) -> Iterator[Activity]:
        msg = row.get("message") or {}
        content = msg.get("content")
        if row.get("isApiErrorMessage"):
            s.status, s.last = "error", short(text_of(content), 120)
            yield s.fail(text_of(content), ts)
            return
        if msg.get("model") and not str(msg["model"]).startswith("<"):
            s.model = msg["model"]
        if msg.get("usage"):
            s.add_claude_usage(msg.get("id") or row.get("uuid") or str(ts), msg["usage"])
        s.waiting = False
        for c in content if isinstance(content, list) else []:
            if not isinstance(c, dict):
                continue
            if c.get("type") == "tool_use":
                yield s.use_tool(c.get("name", "?"), c.get("input"), ts)
            elif c.get("type") == "text" and str(c.get("text", "")).strip():
                yield {"type": "text", "ts": ts, "text": short(c["text"], 4000)}
        if msg.get("stop_reason") == "end_turn":
            s.status = "idle"
            yield {"type": "turn_end", "ts": ts, "text": ""}
