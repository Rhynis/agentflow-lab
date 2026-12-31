"""Shared test helpers."""

import stat
from pathlib import Path

FAKE_CLAUDE = """#!/usr/bin/env python3
import json, os, sys, uuid
a = sys.argv[1:]
if os.environ.get("FAKE_CLAUDE_ENV_FILE"):  # only these two names: an environment can hold tokens
    with open(os.environ["FAKE_CLAUDE_ENV_FILE"], "w") as f:
        json.dump({k: os.environ.get(k) for k in ("AGENTFLOW_ROLE", "AGENTFLOW_HEADLESS")}, f)
mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
sid = a[a.index("--resume") + 1] if "--resume" in a else str(uuid.uuid4())
if "stream-json" in a:
    prompt = a[a.index("-p") + 1]
    for o in [{"type": "system", "subtype": "init", "session_id": sid},
              {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "pytest"}}]}},
              {"type": "result", "is_error": False, "session_id": sid, "num_turns": 3, "result": "done: " + prompt,
               "permission_denials": [{"tool_name": "Bash", "tool_input": {"command": "gh pr merge 1"}}]}]:
        print(json.dumps(o), flush=True)
    sys.exit(0)
prompt = sys.stdin.read()
if mode == "fail":
    print(json.dumps({"type": "result", "is_error": True, "result": "Invalid API key"})); sys.exit(1)
if mode == "is_error":
    print(json.dumps({"type": "result", "is_error": True, "result": "quota"})); sys.exit(0)
print(json.dumps({"type": "result", "is_error": False, "session_id": sid, "result": "echo: " + prompt[:20] + (" resumed" if "--resume" in a else ""),
                  "usage": {"input_tokens": 10, "cache_creation_input_tokens": 5, "output_tokens": 7, "cache_read_input_tokens": 100,
                            "output_tokens_details": {"thinking_tokens": 42}}, "total_cost_usd": 0.01}))
"""


def fake_claude(tmp_path: Path) -> Path:
    path = tmp_path / "claude"
    path.write_text(FAKE_CLAUDE)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path
