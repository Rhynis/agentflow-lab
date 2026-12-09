import importlib.util
import json
import time
from pathlib import Path

import pytest
from helpers import fake_claude

from agentflow import claude_bin

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("dispatch", ROOT / "scripts/dispatch.py")
dispatch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dispatch)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_BIN", str(fake_claude(tmp_path)))
    claude_bin.find_claude.cache_clear()
    monkeypatch.setattr(dispatch, "CONFIG", tmp_path / "cfg.json")
    monkeypatch.setenv("DISPATCH_CONFIG", str(tmp_path / "cfg.json"))  # the --detach child re-reads it
    monkeypatch.setattr(dispatch, "notify", lambda url, payload: None)
    handoff = tmp_path / "handoff-1.txt"
    handoff.write_text("do the thing")
    monkeypatch.chdir(tmp_path)
    yield handoff
    claude_bin.find_claude.cache_clear()


def out(capsys):
    return json.loads(capsys.readouterr().out)


def test_dry_run_has_guardrails(setup, capsys):
    dispatch.main([str(setup), "--dry-run"])
    cmd = out(capsys)["cmd"]
    deny = cmd[cmd.index("--disallowedTools") + 1 :]
    assert "Bash(gh pr merge:*)" in deny and "Bash(git push --force:*)" in deny
    assert cmd[cmd.index("--permission-prompts") + 1] == "none"


def test_run_resume_and_status(setup, capsys):
    with pytest.raises(SystemExit) as code:
        dispatch.main([str(setup)])
    assert code.value.code == 0
    first = out(capsys)
    assert first["result"].startswith("done: Read ") and first["tool_calls"] == 1
    assert first["permission_denials"][0]["tool_input"]["command"] == "gh pr merge 1"
    with pytest.raises(SystemExit):
        dispatch.main([str(setup), "--resume", first["session_id"], "--message", "fix it", "--allow", "Bash(make eval:*)"])
    again = out(capsys)
    assert again["session_id"] == first["session_id"] and again["result"] == "done: fix it"
    dispatch.main(["--status", first["report_path"]])
    assert out(capsys)["status"] == "done"


def test_detach_then_status(setup, capsys):
    dispatch.main([str(setup), "--detach"])
    started = out(capsys)
    assert started["status"] == "started"
    for _ in range(100):
        dispatch.main(["--status", started["report_path"]])
        st = out(capsys)
        if st["status"] == "done":
            break
        time.sleep(0.1)
    assert st["status"] == "done"


def test_missing_handoff_and_lock(setup, tmp_path):
    with pytest.raises(SystemExit, match="Handoff not found"):
        dispatch.main([str(tmp_path / "nope.txt")])
    (tmp_path / ".dispatch.lock").write_text("1")
    with pytest.raises(SystemExit, match="Another dispatch"):
        dispatch.main([str(setup)])
    with pytest.raises(SystemExit):
        dispatch.main([])


def test_status_while_running(tmp_path):
    report = tmp_path / "h.txt.report-1.json"
    stream = report.with_suffix(".stream.jsonl")
    stream.write_text(
        json.dumps({"type": "system", "subtype": "init", "session_id": "s1"})
        + "\nnot json\n"
        + json.dumps(
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Edit", "input": {"file_path": "a.py"}}]}}
        )
        + "\n"
    )
    st = dispatch.status(report)
    assert st == {"status": "running", "session_id": "s1", "recent_tools": ["Edit: a.py"], "log_tail": ""}
