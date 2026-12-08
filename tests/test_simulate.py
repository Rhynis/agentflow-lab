import importlib.util
from pathlib import Path

from dashboard.sessions import SessionWatcher

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("simulate", ROOT / "scripts/simulate_sessions.py")
simulate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(simulate)


def test_simulator_writes_sessions_the_watcher_reads(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(simulate, "SIM", tmp_path / "sim")
    monkeypatch.setattr(simulate, "PAUSE", 0)
    monkeypatch.setattr(simulate, "DASH", "http://127.0.0.1:9")
    simulate.main([])
    assert "Is the dashboard running?" in capsys.readouterr().out
    monkeypatch.setenv("AGENTFLOW_SIM_DIR", str(tmp_path / "sim"))
    w = SessionWatcher(lambda e: None)
    w.tick(initial=True)
    agents = sorted((s["agent"], bool(s["parent"])) for s in w.snapshot())
    assert agents == [("claude", False), ("claude", False), ("claude", True), ("codex", False)]
    simulate.main(["--clean"])
    assert not (tmp_path / "sim").exists()
