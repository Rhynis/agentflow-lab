import json

import pytest
from helpers import fake_claude

from agentflow import claude_bin, llm, trace


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_BIN", str(fake_claude(tmp_path)))
    claude_bin.find_claude.cache_clear()
    monkeypatch.setenv("PLANNER_MODEL", "claude-cli:opus")
    monkeypatch.setenv("REVIEWER_MODEL", "claude-cli:opus")
    monkeypatch.setenv("SESSIONS", "planner+reviewer,coder")
    monkeypatch.setenv("STATELESS", "")
    llm.reset()
    trace.start_run("t", base_dir=str(tmp_path / "runs"))
    yield
    claude_bin.find_claude.cache_clear()


def test_claude_cli_shares_a_real_session(cli, tmp_path):
    assert llm.call("planner", "plan it") == "echo: plan it"
    assert llm.call("reviewer", "review it").endswith("resumed")  # same session -> --resume
    u = llm.usage_by_role["planner"]
    assert (u["in"], u["out"], u["cache_read"]) == (15, 7, 100)
    (log,) = (tmp_path / "runs").glob("*/trace.jsonl")
    calls = [e for e in map(json.loads, log.read_text().splitlines()) if e["kind"] == "llm_call"]
    assert len(calls) == 2 and calls[0]["cli_session"] == calls[1]["cli_session"]  # the dashboard matches it to a transcript


def test_claude_cli_errors_are_explained(cli, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")
    with pytest.raises(RuntimeError, match="Invalid API key"):
        llm.call("planner", "x")
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "is_error")
    with pytest.raises(RuntimeError, match="quota"):
        llm.call("planner", "x")


def test_unknown_provider(tmp_path, monkeypatch):
    monkeypatch.setenv("CODER_MODEL", "nope:x")
    trace.start_run("t", base_dir=str(tmp_path))
    with pytest.raises(ValueError, match="Unsupported provider"):
        llm.call("coder", "x")


def test_find_claude_order(tmp_path, monkeypatch):
    claude_bin.find_claude.cache_clear()
    monkeypatch.delenv("CLAUDE_BIN", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    candidate = fake_claude(tmp_path)
    monkeypatch.setattr(claude_bin, "CANDIDATES", [candidate])
    assert claude_bin.find_claude() == str(candidate)
    claude_bin.find_claude.cache_clear()
    monkeypatch.setattr(claude_bin, "CANDIDATES", [])
    monkeypatch.setattr(claude_bin, "HOME", tmp_path)
    with pytest.raises(FileNotFoundError, match="CLAUDE_BIN"):
        claude_bin.find_claude()
    bundled = tmp_path / ".vscode/extensions/anthropic.claude-code-2.1.0-darwin-arm64/resources/native-binary"
    bundled.mkdir(parents=True)
    fake_claude(bundled)
    claude_bin.find_claude.cache_clear()
    assert claude_bin.find_claude().endswith("native-binary/claude")
    claude_bin.find_claude.cache_clear()
