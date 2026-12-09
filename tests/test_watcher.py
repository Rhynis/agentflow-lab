import json
import time
from datetime import datetime

from dashboard.sessions import SessionWatcher


def write(path, *rows, partial=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
        if partial:
            f.write(partial)


def claude_row(text, **kw):
    return {
        "type": "user",
        "sessionId": "s1",
        "cwd": "/x/acme",
        "timestamp": "2026-12-01T10:00:00Z",
        "message": {"content": text},
        **kw,
    }


def test_tails_files_quietly_then_streams(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECTS_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_SESSIONS_DIR", str(tmp_path / "codex"))
    claude = tmp_path / "claude" / "-x-acme" / "s1.jsonl"
    write(claude, claude_row("first prompt"))
    day = datetime.now()
    codex = tmp_path / "codex" / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}" / "rollout-1.jsonl"
    write(
        codex,
        {"type": "session_meta", "payload": {"id": "c1", "cwd": "/x/acme"}},
        {"type": "session_meta", "payload": {"id": "c1-resumed"}},
    )
    events = []
    w = SessionWatcher(events.append)
    w.tick(initial=True)
    assert {s["id"] for s in w.snapshot()} == {"s1", "c1"}
    assert all(e["activity"] is None for e in events)  # startup is quiet

    events.clear()
    write(claude, claude_row("second prompt"), partial='{"type": "user", "sessionId": "s1", "message": {"content": "thi')
    w.tick()
    assert [e["activity"]["text"] for e in events if e["activity"]] == ["second prompt"]
    with claude.open("a") as f:
        f.write('rd prompt"}}\n')
    events.clear()
    w.tick()
    assert [e["activity"]["text"] for e in events if e["activity"]] == ["third prompt"]

    claude.write_text(json.dumps(claude_row("rewritten")) + "\n")  # file shrank: read again from the start
    events.clear()
    w.tick()
    assert any(e["activity"] and e["activity"]["text"] == "rewritten" for e in events)
    claude.unlink()
    w.tick()
    assert str(claude) not in w.tails


def test_waiting_and_dispatch_links(tmp_path):
    events = []
    w = SessionWatcher(events.append)
    w.ingest(w.parsers[0], "/p/s1.jsonl", [json.dumps(claude_row("plan")).encode()], quiet=False)
    w.mark_waiting("s1", "Claude needs your permission to use Bash")
    assert w.snapshot()[0]["status"] == "waiting"
    w.mark_waiting("missing", "ignored")
    assert w.link_dispatch("/x/acme", "child", "handoff-1.txt") == "s1"
    child = [s for s in w.snapshot() if s["id"] == "child"][0]
    assert child["dispatch_from"] == "s1" and child["dispatch_label"] == "handoff-1.txt"
    assert w.session("nope") == (None, [])


def test_watcher_thread_survives_bad_files(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECTS_DIR", str(tmp_path / "claude"))
    write(tmp_path / "claude" / "p" / "s.jsonl", claude_row("hello"))
    w = SessionWatcher(lambda e: None)
    w.start()
    for _ in range(50):
        if w.snapshot():
            break
        time.sleep(0.1)
    assert w.snapshot()[0]["title"] == "hello"
