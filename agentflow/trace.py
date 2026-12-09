"""A small, dependency-free tracer.

Every run writes runs/<run_id>/trace.jsonl, one event per line:
  run_start   task and per-role configuration
  node_start  a role starts working (with its input state)
  llm_call    prompt, reply, reasoning (if any), tokens, duration
  tool_call   code that was actually executed, stdout/stderr
  decision    which branch the router took, and why
  node_end    the role finished, and what it changed in the state
  run_end     outcome and token totals
Listeners (the dashboard) receive every event as it happens.
"""

import functools
import json
import logging
import time
import uuid
from collections.abc import Callable
from contextvars import ContextVar, Token
from pathlib import Path
from typing import Any

Event = dict[str, Any]
Listener = Callable[[Event], None]
NodeFn = Callable[[Any], dict[str, Any]]

logger = logging.getLogger("agentflow.trace")
_current: ContextVar["RunTrace | None"] = ContextVar("current_trace", default=None)
_current_node: ContextVar[str] = ContextVar("current_node", default="-")
_state: dict[str, "RunTrace | None"] = {"last": None}  # fallback when a context is not propagated to a thread
_listeners: list[Listener] = []

PREVIEW_CHARS = 100
STATE_PREVIEW_CHARS = 300


def add_listener(fn: Listener) -> None:
    """Register a callback that receives every event of every run."""
    _listeners.append(fn)


def _short(value: Any, n: int = 160) -> str:
    s = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    s = s.replace("\n", " ⏎ ")
    return s if len(s) <= n else s[:n] + "…"


def describe(e: Event) -> str:
    """Return a one-line, human-readable summary of an event (used for the terminal log)."""
    kind = e["kind"]
    if kind == "llm_call":
        return (
            f"{e['model']}  {e['duration_s']}s  tokens in/out={e.get('tokens_in')}/{e.get('tokens_out')}"
            f"  → {_short(e['response'], PREVIEW_CHARS)}"
        )
    if kind == "tool_call":
        out = e["result"]["stdout"] or e["result"]["stderr"]
        return f"{e['tool']} ok={e['result']['ok']}  → {_short(out, PREVIEW_CHARS)}"
    if kind == "decision":
        return f"→ {e['next']}  ({e['reason']})"
    if kind == "node_end":
        return f"{e['duration_s']}s  changed: {list(e['changes'].keys())}"
    if kind in ("run_start", "run_end"):
        return _short({k: v for k, v in e.items() if k not in ("seq", "t", "kind", "node")})
    return ""


class RunTrace:
    """One run's event log on disk."""

    def __init__(self, task: str, base_dir: str = "runs", **meta: Any) -> None:
        """Create runs/<run_id>/ and write the run_start event."""
        self.run_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        self.dir = Path(base_dir) / self.run_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "trace.jsonl"
        self.t0 = time.perf_counter()
        self.seq = 0
        self.emit("run_start", task=task, **meta)

    def emit(self, kind: str, **data: Any) -> Event:
        """Append an event to the trace file and hand it to every listener."""
        self.seq += 1
        event: Event = {
            "seq": self.seq,
            "t": round(time.perf_counter() - self.t0, 3),
            "kind": kind,
            "node": _current_node.get(),
            "run_id": self.run_id,
            **data,
        }
        line = json.dumps(event, ensure_ascii=False, default=str)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        logger.info("[%7.2fs #%-3d] %-9s %-10s %s", event["t"], event["seq"], event["node"], kind, describe(event))
        for fn in _listeners:
            try:
                fn(json.loads(line))
            except Exception:  # noqa: BLE001 - a broken listener (the dashboard) must never break a run
                logger.exception("trace listener failed")
        return event


def start_run(task: str, base_dir: str = "runs", **meta: Any) -> RunTrace:
    """Start a new run; later emit() calls in this context write to it."""
    tr = RunTrace(task, base_dir, **meta)
    _current.set(tr)
    _state["last"] = tr
    return tr


def emit(kind: str, **data: Any) -> None:
    """Emit an event to the current run, if there is one."""
    tr = _current.get() or _state["last"]
    if tr:
        tr.emit(kind, **data)


def traced_node(name: str) -> Callable[[NodeFn], NodeFn]:
    """Wrap a LangGraph node so its input, output and duration are traced."""

    def deco(fn: NodeFn) -> NodeFn:
        @functools.wraps(fn)
        def wrapper(state: Any) -> dict[str, Any]:
            token = _current_node.set(name)
            start = time.perf_counter()
            emit("node_start", state_in={k: _short(v, STATE_PREVIEW_CHARS) for k, v in state.items()})
            try:
                changes = fn(state)
                emit("node_end", duration_s=round(time.perf_counter() - start, 2), changes=changes)
                return changes
            finally:
                _current_node.reset(token)

        return wrapper

    return deco


def set_node(name: str) -> Token[str]:
    """Attribute the following events to a node name; returns a token for reset_node()."""
    return _current_node.set(name)


def reset_node(token: Token[str]) -> None:
    """Undo set_node()."""
    _current_node.reset(token)
