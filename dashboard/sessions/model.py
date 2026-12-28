"""Session state and the small text helpers the transcript parsers share."""

import json
import time
from collections import deque
from typing import Any

from agentflow import history, inbox, pricing, session_card, transcripts
from agentflow.transcripts import project_of

Activity = dict[str, Any]

RECENT_ACTIVITY = 600
SUMMARY_CHARS = 120
TITLE_CHARS = 90
INBOX_TTL_S = 2.0  # public() runs on every event; the inbox folders and the card are read at most this often


def short(value: Any, n: int = 160) -> str:
    """Collapse whitespace and truncate to n characters."""
    s = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def parse_ts(value: Any) -> float:
    """Parse an ISO-8601 timestamp; fall back to now."""
    ts = transcripts.timestamp(value)
    return time.time() if ts is None else ts


def text_of(content: Any) -> str:
    """Return the text of a message content (a string or a list of blocks)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(c["text"] for c in content if isinstance(c, dict) and isinstance(c.get("text"), str))
    return ""


def tool_arg(inp: Any) -> str:
    """Pick the most telling argument of a tool call (the command, the file, the pattern...)."""
    if isinstance(inp, str):
        stripped = inp.strip()
        return short(stripped.splitlines()[0] if stripped else "", SUMMARY_CHARS)
    if not isinstance(inp, dict):
        return ""
    for k in ("command", "cmd", "file_path", "path", "pattern", "url", "description", "subagent_type", "prompt", "query"):
        v = inp.get(k)
        if v:
            return short(" ".join(map(str, v)) if isinstance(v, list) else v, SUMMARY_CHARS)
    return short(inp, SUMMARY_CHARS)


def stamp(s: "Session", act: Activity) -> Activity:
    """Add the running token total to an activity and keep it in the session's recent list."""
    act["tok"] = s.tok["in"] + s.tok["out"]  # for the per-session token chart
    s.recent.append(act)
    return act


class Session:
    """Everything the board knows about one Claude Code or Codex session."""

    def __init__(self, sid: str, agent: str, parent: str | None = None) -> None:
        """Create an empty session."""
        self.id, self.agent, self.parent = sid, agent, parent
        self.dispatch_from: str | None = None
        self.dispatch_label: str | None = None
        self.cwd: str | None = None
        self.start_dir: str | None = None  # the first cwd seen: where Claude Code reads project settings
        self.project: str = "?"
        self.worktree: str | None = None
        self.branch: str | None = None
        self.model: str | None = None
        self.effort: str | None = None
        self.entry: str | None = None
        self.version: str | None = None
        self.title: str | None = None
        self.status, self.waiting = "idle", False
        self.first_ts = self.last_ts = 0.0
        self.last = ""
        self.tools: dict[str, int] = {}
        self.errors = 0
        self._seen: set[str] = set()  # tool calls and results already counted here
        self.recent: deque[Activity] = deque(maxlen=RECENT_ACTIVITY)
        self.tok = {"in": 0, "out": 0, "cache_read": 0, "turns": 0}
        self.ctx_tokens = 0  # context of the latest assistant message: input + cache creation + cache read
        self._msg_usage: dict[str, tuple[int, int, int]] = {}
        self.tally = pricing.Tally()  # tokens and cost per model; this conversation only, not its subagents
        self.days: dict[str, pricing.Tally] = {}  # the same tally, split by local day
        self._requests: dict[str, tuple[pricing.Request, str]] = {}  # message id -> (request, its local day)
        self.new_claims: list[str] = []  # message ids counted here and not yet in the history archive
        self._inbox: tuple[float, dict[str, Any] | None] = (float("-inf"), None)
        self._card: tuple[float, dict[str, Any] | None] = (float("-inf"), None)

    def set_cwd(self, cwd: str | None) -> None:
        """Update the working directory and the project/worktree names derived from it."""
        if cwd and cwd != self.cwd:
            self.start_dir = self.start_dir or cwd
            self.cwd = cwd
            self.project, self.worktree = project_of(cwd)

    def touch(self, ts: float) -> None:
        """Record activity at a timestamp."""
        self.first_ts = self.first_ts or ts
        self.last_ts = max(self.last_ts, ts)

    def start_turn(self, text: str, ts: float) -> Activity:
        """Record a user prompt and return its activity."""
        self.title = self.title or short(text, TITLE_CHARS)
        self.status, self.waiting, self.last = "working", False, short(text, SUMMARY_CHARS)
        return {"type": "prompt", "ts": ts, "text": short(text, 4000)}

    def once(self, key: str) -> bool:
        """True the first time this session sees a key: a row read again (a rewritten file) never counts twice."""
        if key in self._seen:
            return False
        self._seen.add(key)
        return True

    def use_tool(self, name: str, inp: Any, ts: float, counted: bool = True) -> Activity:
        """Record a tool call and return its activity; one that is not counted is marked as a copy."""
        arg = tool_arg(inp)
        self.status, self.waiting, self.last = "working", False, f"{name}: {arg}"
        act = {"type": "tool", "ts": ts, "tool": name, "text": arg, "input": inp}
        if counted:
            self.tools[name] = self.tools.get(name, 0) + 1
        else:
            act["copy"] = True
        return act

    def fail(self, text: str, ts: float, counted: bool = True) -> Activity:
        """Record a failed tool call or API error and return its activity."""
        self.errors += int(counted)
        return {"type": "result", "ts": ts, "error": True, "text": short(text, 600)}

    def add_claude_usage(self, key: str, u: dict[str, Any]) -> None:
        """Add a Claude message's usage. The same message id repeats once per content block: update, never re-add."""
        new = (
            (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0),
            u.get("output_tokens") or 0,
            u.get("cache_read_input_tokens") or 0,
        )
        old = self._msg_usage.get(key)
        if old is None:
            self.tok["turns"] += 1
            old = (0, 0, 0)
        self._msg_usage[key] = new
        self.ctx_tokens = new[0] + new[2]
        self.tok["in"] += new[0] - old[0]
        self.tok["out"] += new[1] - old[1]
        self.tok["cache_read"] += new[2] - old[2]

    def add_request(self, key: str, request: pricing.Request, ts: float) -> None:
        """Price one request. The same message id repeats: replace what it added, never add twice."""
        old = self._requests.get(key)
        if old:
            day = old[1]  # a request belongs to the day it was first seen
            self.tally.add(old[0], -1)
            self.days[day].add(old[0], -1)
        else:
            day = history.local_day(ts)
            self.new_claims.append(key)
        self._requests[key] = (request, day)
        self.tally.add(request)
        self.days.setdefault(day, pricing.Tally()).add(request)

    def inbox(self) -> dict[str, Any] | None:
        """Return this session's inbox address and counts (agentflow/inbox.py), cached for INBOX_TTL_S."""
        now = time.monotonic()
        if now - self._inbox[0] >= INBOX_TTL_S:
            self._inbox = (now, inbox.status(self.id))
        return self._inbox[1]

    def card(self) -> dict[str, Any] | None:
        """Return this session's card (agentflow/session_card.py), cached for INBOX_TTL_S."""
        now = time.monotonic()
        if now - self._card[0] >= INBOX_TTL_S:
            self._card = (now, session_card.read(self.id))
        return self._card[1]

    def card_view(self) -> dict[str, Any]:
        """Merge the card with what the transcript says: the card wins for effort and permission mode, the transcript for usage."""
        card = self.card() or {}
        window = card.get("context_window_size")
        pct = session_card.context_pct(self.ctx_tokens or None, window)
        return {
            "model": self.model or card.get("model"),
            "effort": card.get("effort") or self.effort,
            "branch": self.branch or card.get("branch"),
            "permission_mode": card.get("permission_mode"),
            "surface": card.get("surface") or session_card.surface_of(self.entry),
            "role": card.get("role"),
            "version": self.version or card.get("claude_code_version"),
            "context_window_size": window,
            "context_used_pct": pct if pct is not None else card.get("context_used_pct"),
            "ended": card.get("ended"),
            "card_state": session_card.state(card, last_active=self.last_ts or None) if card else None,
            "end_reason": card.get("end_reason"),
            "card_updated": card.get("updated"),
        }

    def public(self) -> dict[str, Any]:
        """Return the JSON-serialisable view sent to the browser."""
        return {
            "id": self.id,
            "agent": self.agent,
            "parent": self.parent,
            "dispatch_from": self.dispatch_from,
            "dispatch_label": self.dispatch_label,
            "cwd": self.cwd,
            "project": self.project,
            "worktree": self.worktree,
            "entry": self.entry,
            "title": self.title,
            "status": "waiting" if self.waiting else self.status,
            "first_ts": self.first_ts,
            "last_ts": self.last_ts,
            "last": self.last,
            "usage": dict(self.tok),
            "tools": dict(self.tools),
            "errors": self.errors,
            "cost_usd": self.tally.cost_usd,
            "cost_by_model": self.tally.by_model(),
            "unpriced_tokens": self.tally.unpriced_tokens,
            "inbox": self.inbox(),
            **self.card_view(),
        }
