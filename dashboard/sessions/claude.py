"""Parser for Claude Code transcripts: ~/.claude/projects/<project>/<session>.jsonl.

Rows used: type user|assistant, sessionId, cwd, gitBranch, entrypoint, version, isSidechain, agentId,
isMeta, isApiErrorMessage, message.content (a string or text / tool_use / tool_result blocks),
message.usage, message.model, message.id, message.stop_reason.
Tokens, tool calls and tool errors of a message copied from another transcript are not counted again.
Subagents live in <session>/subagents/*.jsonl (newer) or as isSidechain rows (older).
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any, Protocol

from agentflow import pricing, transcripts

from .model import Activity, Session, parse_ts, short, text_of

Row = dict[str, Any]
Hit = tuple[Session, Activity]


class Store(Protocol):
    """What a parser needs from the watcher."""

    def get(self, sid: str, agent: str, parent: str | None = None) -> Session:
        """Return the session with this id, creating it if needed."""
        ...


class ClaudeParser:
    """Turns Claude Code transcript rows into session updates and activities."""

    agent = "claude"

    def __init__(self, roots: list[Path]) -> None:
        """Watch these ~/.claude/projects-like folders."""
        self.roots = roots
        self.last: Session | None = None  # session touched by the most recent row
        self.claims: dict[str, str] = {}  # message id or tool call -> the session that counts it

    def files(self, cutoff: float) -> Iterator[Path]:
        """Yield the transcripts of every session active after the cutoff."""
        return transcripts.claude_files(self.roots, cutoff)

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
        sid, agent = transcripts.identify(path, row)
        parent = None
        if agent:
            parent, sid = sid, f"{sid}:{agent}"
        s = store.get(sid, "claude", parent)
        s.set_cwd(row.get("cwd"))
        s.branch = row.get("gitBranch") or s.branch
        s.entry = row.get("entrypoint") or s.entry
        s.version = row.get("version") or s.version
        return s

    def _user(self, s: Session, row: Row, ts: float) -> Iterator[Activity]:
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
                tid = c.get("tool_use_id")
                mine = not tid or (self.claims.get(transcripts.tool_key(tid), s.id) == s.id and s.once(f"error:{tid}"))
                yield s.fail(text_of(c.get("content")), ts, mine)
            else:
                yield {"type": "result", "ts": ts, "error": False, "text": short(text_of(c.get("content")), 600)}

    def _usage(self, s: Session, row: Row, ts: float) -> None:
        found = transcripts.usage_of(row)
        if found and transcripts.claim(self.claims, found[0], s.id):
            key, model, usage = found
            s.add_claude_usage(key, dict(usage))
            s.add_request(key, pricing.request_from_usage(model, usage, s.parent is not None), ts)

    def _count_tool(self, s: Session, row: Row, tid: Any) -> bool:
        """Claim a tool call; True when this session counts it now."""
        if not tid:
            return True
        if not transcripts.claim_tool(self.claims, tid, transcripts.message_key(row), s.id) or not s.once(f"call:{tid}"):
            return False
        s.new_claims.append(transcripts.tool_key(tid))
        return True

    def _assistant(self, s: Session, row: Row, ts: float) -> Iterator[Activity]:
        msg = row.get("message") or {}
        content = msg.get("content")
        if row.get("isApiErrorMessage"):
            s.status, s.last = "error", short(text_of(content), 120)
            yield s.fail(text_of(content), ts)
            return
        if msg.get("model") and not str(msg["model"]).startswith("<"):
            s.model = msg["model"]
        self._usage(s, row, ts)
        s.waiting = False
        for c in content if isinstance(content, list) else []:
            if not isinstance(c, dict):
                continue
            if c.get("type") == "tool_use":
                yield s.use_tool(c.get("name", "?"), c.get("input"), ts, self._count_tool(s, row, c.get("id")))
            elif c.get("type") == "text" and str(c.get("text", "")).strip():
                yield {"type": "text", "ts": ts, "text": short(c["text"], 4000)}
        if msg.get("stop_reason") == "end_turn":
            s.status = "idle"
            yield {"type": "turn_end", "ts": ts, "text": ""}
