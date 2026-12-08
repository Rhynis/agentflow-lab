import pytest

import run
from agentflow import sandbox


def test_run_main_compare(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    run.main(["--compare"])
    text = capsys.readouterr().out
    assert "A: shared session" in text and "B: split, stateless" in text and "approved" in text


def test_preflight_checks(monkeypatch):
    monkeypatch.setenv("DEFAULT_MODEL", "ollama:qwen3:8b")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:9")
    with pytest.raises(SystemExit, match="Cannot reach Ollama"):
        run.check_ollama()
    monkeypatch.setenv("BUSY_PATTERN", "pytest")
    with pytest.raises(SystemExit, match="Another LLM job"):
        run.check_busy()
    monkeypatch.setenv("IGNORE_BUSY", "1")
    run.check_busy()


def test_sandbox_timeout(monkeypatch):
    monkeypatch.setattr(sandbox, "TIMEOUT_S", 1)
    r = sandbox.run_python("import time; time.sleep(5)")
    assert r["ok"] is False and "Timed out" in r["stderr"]
