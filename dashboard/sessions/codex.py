"""Parser for Codex rollouts: ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl.

Every row is {timestamp, type, payload}. Rows used:
  session_meta   id, cwd, originator, git.branch, parent_thread_id (subagents)
  turn_context   model, effort, cwd
  event_msg      user_message, agent_message, task_started, task_complete, token_count,
                 *_approval_request, patch_apply_end (success), exec_command_end (exit_code)
  response_item  function_call (name, arguments as JSON text), custom_tool_call (name, input),
                 local_shell_call, web_search_call
"""

import contextlib
import json
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from agentflow.transcripts import fresh

from .claude import Hit, Row, Store
from .model import Activity, Session, parse_ts, short, tool_arg

HOURS_PER_DAY = 24
TOOL_ITEMS = ("function_call", "custom_tool_call", "local_shell_call", "web_search_call")


class CodexParser:
    """Turns Codex rollout rows into session updates and activities."""

    agent = "codex"

    def __init__(self, roots: list[Path], lookback_h: float) -> None:
        """Watch these ~/.codex/sessions-like folders."""
        self.roots = roots
        self.days = int(lookback_h // HOURS_PER_DAY) + 2
        self.file_sid: dict[str, str] = {}
        self.last: Session | None = None

    def files(self, cutoff: float) -> Iterator[Path]:
        """Yield rollouts in the dated folders of the lookback window (and flat folders, for tests)."""
        for root in self.roots:
            if not root.is_dir():
                continue
            for d in range(self.days):
                day = datetime.now() - timedelta(days=d)
                folder = root / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}"
                if folder.is_dir():
                    yield from (f for f in folder.glob("rollout-*.jsonl") if fresh(f, cutoff))
            yield from (f for f in root.glob("rollout-*.jsonl") if fresh(f, cutoff))

    def rows(self, store: Store, path: str, row: Row) -> Iterator[Hit]:
        """Apply one rollout row and yield the activities it produced."""
        kind, p = row.get("type"), row.get("payload") or {}
        ts = parse_ts(row.get("timestamp"))
        if kind == "session_meta":
            self._meta(store, path, p, ts)
            return
        sid = self.file_sid.get(path)
        if sid is None:
            return
        s = self.last = store.get(sid, "codex")
        s.touch(ts)
        if kind == "turn_context":
            s.model = p.get("model") or s.model
            s.effort = p.get("effort") or s.effort
            s.set_cwd(p.get("cwd"))
        elif kind == "event_msg":
            yield from ((s, a) for a in self._event(s, p, ts))
        elif kind == "response_item" and p.get("type") in TOOL_ITEMS:
            yield s, self._tool(s, p, ts)

    def _meta(self, store: Store, path: str, p: dict[str, Any], ts: float) -> None:
        if path in self.file_sid:  # resumed sessions repeat session_meta; the first one names the file
            return
        sid = self.file_sid[path] = p.get("id") or p.get("session_id") or Path(path).stem
        parent = p.get("parent_thread_id") or None
        s = self.last = store.get(sid, "codex", parent if parent != sid else None)
        s.set_cwd(p.get("cwd"))
        s.branch = (p.get("git") or {}).get("branch") or s.branch
        s.entry = p.get("originator") or s.entry
        s.touch(ts)

    @staticmethod
    def _event(s: Session, p: dict[str, Any], ts: float) -> Iterator[Activity]:  # noqa: C901 - one branch per event type
        ptype = p.get("type") or ""
        if ptype == "user_message" and str(p.get("message") or "").strip():
            s.tok["turns"] += 1
            yield s.start_turn(p["message"], ts)
        elif ptype == "agent_message" and str(p.get("message") or "").strip():
            yield {"type": "text", "ts": ts, "text": short(p["message"], 4000)}
        elif ptype == "task_started":
            s.status, s.waiting = "working", False
        elif ptype == "task_complete":
            s.status, s.waiting = "idle", False
            yield {"type": "turn_end", "ts": ts, "text": ""}
        elif ptype == "token_count":
            CodexParser._tokens(s, p)
        elif ptype.endswith("approval_request"):
            s.waiting = True
            yield {"type": "waiting", "ts": ts, "text": tool_arg(p.get("command") or p.get("changes") or ptype)}
        elif ptype == "patch_apply_end" and p.get("success") is False:
            yield s.fail(p.get("stderr") or "patch failed", ts)
        elif ptype == "exec_command_end" and p.get("exit_code") not in (0, None):
            yield s.fail(p.get("stderr") or p.get("aggregated_output") or f"exit {p.get('exit_code')}", ts)

    @staticmethod
    def _tokens(s: Session, p: dict[str, Any]) -> None:
        """Codex reports running totals; its input count includes cached tokens."""
        total = (p.get("info") or {}).get("total_token_usage") or {}
        if total:
            cached = total.get("cached_input_tokens") or 0
            s.tok["in"] = max(0, (total.get("input_tokens") or 0) - cached)
            s.tok["cache_read"] = cached
            s.tok["out"] = total.get("output_tokens") or 0

    @staticmethod
    def _tool(s: Session, p: dict[str, Any], ts: float) -> Activity:
        ptype = p["type"]
        raw = p.get("arguments") if ptype == "function_call" else p.get("input") or p.get("action")
        if isinstance(raw, str) and ptype == "function_call":
            with contextlib.suppress(json.JSONDecodeError):
                raw = json.loads(raw)
        return s.use_tool(p.get("name") or ptype.replace("_call", ""), raw, ts)
