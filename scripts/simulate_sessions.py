"""Simulate a planner, a headless implementer, a subagent and a Codex reviewer, to try the dashboard.

Writes fake transcripts under <tmp>/agentflow-sim/, never touching ~/.claude or ~/.codex.
The dashboard reads that folder automatically.

  python scripts/simulate_sessions.py            # the dashboard must be running
  python scripts/simulate_sessions.py --clean    # delete the fake data
"""

import json
import os
import shutil
import sys
import tempfile
import time
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SIM = Path(os.getenv("AGENTFLOW_SIM_DIR") or Path(tempfile.gettempdir()) / "agentflow-sim")
DASH = os.getenv("DASHBOARD_URL", "http://127.0.0.1:4317")
REPO = "/Users/you/code/acme-api"
PAUSE = float(os.getenv("SIM_PAUSE", "0.6"))
POST_TIMEOUT_S = 2


def now() -> str:
    """Return the current UTC time in the transcripts' format."""
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@dataclass
class Usage:
    """Token counts reported for one simulated model call."""

    tin: int = 4000
    tout: int = 300
    cache: int = 30000


@dataclass
class FakeClaude:
    """Writes a Claude Code transcript (optionally a subagent transcript)."""

    cwd: str
    model: str
    branch: str
    entry: str = "claude-vscode"
    sid: str = ""
    sub_of: str | None = None
    agent: str | None = None

    def __post_init__(self) -> None:
        """Pick the transcript path."""
        self.sid = self.sid or str(uuid.uuid4())
        proj = SIM / "projects" / self.cwd.replace("/", "-")
        self.path = proj / self.sub_of / "subagents" / f"agent-{self.agent}.jsonl" if self.sub_of else proj / f"{self.sid}.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _w(self, row: dict[str, Any]) -> None:
        row.update(
            {
                "sessionId": self.sid,
                "cwd": self.cwd,
                "gitBranch": self.branch,
                "uuid": uuid.uuid4().hex,
                "timestamp": now(),
                "entrypoint": self.entry,
            }
        )
        if self.agent:
            row.update({"isSidechain": True, "agentId": self.agent})
        with self.path.open("a") as f:
            f.write(json.dumps(row) + "\n")
        time.sleep(PAUSE)

    def prompt(self, text: str) -> None:
        """Write a user prompt."""
        self._w({"type": "user", "message": {"role": "user", "content": text}})

    def tool(self, name: str, inp: dict[str, Any], result: str = "ok", error: bool = False, usage: Usage | None = None) -> None:
        """Write a tool call and its result."""
        u, tid = usage or Usage(), "toolu_" + uuid.uuid4().hex[:8]
        self._w(
            {
                "type": "assistant",
                "message": {
                    "id": "msg_" + uuid.uuid4().hex[:8],
                    "model": self.model,
                    "role": "assistant",
                    "stop_reason": "tool_use",
                    "content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}],
                    "usage": {
                        "input_tokens": u.tin,
                        "output_tokens": u.tout,
                        "cache_read_input_tokens": u.cache,
                        "cache_creation_input_tokens": 0,
                    },
                },
            }
        )
        self._w(
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": tid, "content": result, "is_error": error}],
                },
            }
        )

    def say(self, text: str, tout: int = 500) -> None:
        """Write a final reply that ends the turn."""
        self._w(
            {
                "type": "assistant",
                "message": {
                    "id": "msg_" + uuid.uuid4().hex[:8],
                    "model": self.model,
                    "role": "assistant",
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": text}],
                    "usage": {
                        "input_tokens": 1200,
                        "output_tokens": tout,
                        "cache_read_input_tokens": 40000,
                        "cache_creation_input_tokens": 0,
                    },
                },
            }
        )


class FakeCodex:
    """Writes a Codex rollout."""

    def __init__(self, cwd: str, model: str, effort: str, branch: str) -> None:
        """Start a rollout with its session_meta and turn_context rows."""
        self.sid = str(uuid.uuid4())
        self.path = SIM / "codex" / f"rollout-{datetime.now():%Y-%m-%dT%H-%M-%S}-{self.sid}.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.used = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}
        self._w("session_meta", {"id": self.sid, "cwd": cwd, "originator": "codex_vscode", "git": {"branch": branch}})
        self._w("turn_context", {"model": model, "effort": effort, "cwd": cwd})

    def _w(self, kind: str, payload: dict[str, Any]) -> None:
        with self.path.open("a") as f:
            f.write(json.dumps({"timestamp": now(), "type": kind, "payload": payload}) + "\n")
        time.sleep(PAUSE)

    def prompt(self, text: str) -> None:
        """Write a user message."""
        self._w("event_msg", {"type": "task_started"})
        self._w("event_msg", {"type": "user_message", "message": text})

    def tool(self, cmd: str, tin: int = 9000, tout: int = 400) -> None:
        """Write a tool call and the updated token totals."""
        self._w("response_item", {"type": "custom_tool_call", "name": "exec", "call_id": uuid.uuid4().hex[:8], "input": cmd})
        for k, v in (("input_tokens", tin), ("cached_input_tokens", tin * 3 // 4), ("output_tokens", tout)):
            self.used[k] += v
        self._w("event_msg", {"type": "token_count", "info": {"total_token_usage": dict(self.used)}})

    def say(self, text: str) -> None:
        """Write a reply that completes the turn."""
        self._w("event_msg", {"type": "agent_message", "message": text})
        self._w("event_msg", {"type": "task_complete"})


def post(path: str, payload: dict[str, Any]) -> None:
    """POST to the dashboard; report (do not fail) when it is not running."""
    try:
        req = urllib.request.Request(DASH + path, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=POST_TIMEOUT_S).close()
    except OSError as exc:
        print("Is the dashboard running?", exc)


def implementer(planner: FakeClaude) -> None:
    """Simulate a headless implementer (with a subagent) dispatched by the planner."""
    impl = FakeClaude(f"{REPO}/.worktrees/i42/backend", "claude-sonnet-5-5", "i42-rate-limit", entry="sdk-cli")
    post("/api/dispatch", {"phase": "start", "parent_cwd": planner.cwd, "child_session_id": impl.sid, "label": "handoff-42.txt"})
    impl.prompt(f"Read {REPO}/../handoffs/handoff-42.txt and follow it exactly.")
    impl.tool("Read", {"file_path": "app/middleware.py"})
    impl.tool("Task", {"description": "Find every route that needs rate limiting", "subagent_type": "Explore"})
    sub = FakeClaude(impl.cwd, "claude-haiku-5-5", impl.branch, entry="sdk-cli", sid=impl.sid, sub_of=impl.sid, agent="a1b2c3")
    sub.prompt("Find every route that needs rate limiting in app/")
    sub.tool("Grep", {"pattern": "@router\\.(post|put)"})
    sub.say("Found 5 write routes: users, orders, payments, uploads, webhooks.")
    impl.tool("Edit", {"file_path": "app/middleware.py"})
    impl.tool("Bash", {"command": "pytest -q tests/test_rate_limit.py"}, result="1 failed", error=True)
    impl.tool("Edit", {"file_path": "app/middleware.py"})
    impl.tool("Bash", {"command": "pytest -q tests/test_rate_limit.py"}, result="14 passed")
    impl.tool("Bash", {"command": "gh pr merge 43 --squash"}, result="Permission to use Bash has been denied.", error=True)
    impl.tool("Bash", {"command": "gh pr create --fill"}, result="https://github.com/acme/acme-api/pull/43")
    impl.say("Done. PR #43 opened, 14 tests pass. Merging is left to the owner.", tout=900)
    post("/api/dispatch", {"phase": "end", "parent_cwd": planner.cwd, "child_session_id": impl.sid, "label": "handoff-42.txt"})


def main(argv: list[str] | None = None) -> None:
    """Write the simulated sessions (or delete them with --clean)."""
    if "--clean" in (argv if argv is not None else sys.argv[1:]):
        shutil.rmtree(SIM, ignore_errors=True)
        print("Simulated data deleted.")
        return
    planner = FakeClaude(REPO, "claude-opus-5-5", "main")
    planner.prompt("Plan issue #42 (rate limiting) per WORKFLOW.md, then dispatch the implementer")
    planner.tool("Read", {"file_path": f"{REPO}/WORKFLOW.md"})
    planner.tool("Write", {"file_path": f"{REPO}/../handoffs/handoff-42.txt"})
    planner.tool(
        "Bash",
        {"command": "python ~/agentflow-lab/scripts/dispatch.py ../handoffs/handoff-42.txt --detach"},
        result='{"status": "started"}',
    )
    implementer(planner)
    codex = FakeCodex(REPO, "gpt-5.6", "high", "main")
    codex.prompt("Second-opinion review of PR #43, focus on race conditions")
    codex.tool("gh pr diff 43")
    codex.tool("rg -n 'redis' app/")
    codex.say("Looks good. One note: the counter key should include the route, not only the user id.")
    planner.say("PR #43 is ready for your review. Codex flagged one key-naming issue.")
    print("Done. Delete the fake data with: python scripts/simulate_sessions.py --clean")


if __name__ == "__main__":
    main()
