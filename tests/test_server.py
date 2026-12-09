import json
import socket
import threading
import time
import urllib.request

import pytest
import uvicorn
from fastapi.testclient import TestClient

from dashboard import server


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "RUNS", tmp_path / "runs")
    with TestClient(server.app) as c:
        yield c


def wait_for_run(c):
    for _ in range(100):
        runs = c.get("/api/runs").json()
        if runs and runs[0]["outcome"]:
            return runs
        time.sleep(0.1)
    raise AssertionError("run did not finish")


def test_flow_api(client):
    assert client.get("/api/flow").json()["flow"]["gate.pass"] == "reviewer"
    assert client.put("/api/flow", json={"flow": {"gate.pass": "planner"}}).status_code == 400
    assert client.put("/api/flow", json={"flow": {"gate.pass": "end"}}).json()["flow"]["gate.pass"] == "end"
    assert client.post("/api/flow/reset").json()["flow"]["gate.pass"] == "reviewer"


def test_demo_run_and_replay(client):
    assert set(client.get("/api/presets").json()) == {"demo", "local", "shared", "lean"}
    assert client.post("/api/run", json={"preset": "demo"}).json() == {"ok": True}
    runs = wait_for_run(client)
    assert runs[0]["outcome"] == "approved"
    events = client.get(f"/api/runs/{runs[0]['run_id']}").json()
    assert events[0]["kind"] == "run_start" and events[-1]["kind"] == "run_end"
    assert client.get("/api/runs/..%2Fx").status_code in (400, 404)
    assert client.get("/api/runs/does-not-exist").status_code == 404


def test_failed_run_is_reported(client, monkeypatch):
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:9")
    assert client.post("/api/run", json={"preset": "local"}).status_code == 200
    for _ in range(100):
        errors = [e for e in server.bus.lab_history if e["kind"] == "run_error"]
        if errors:
            break
        time.sleep(0.05)
    assert "Cannot reach Ollama" in errors[-1]["error"]


def test_sessions_hook_dispatch_and_export(client):
    row = {"type": "user", "sessionId": "s9", "cwd": "/x/acme", "message": {"content": "Plan #42"}}
    server.watcher.ingest(server.watcher.parsers[0], "/p/s9.jsonl", [json.dumps(row).encode()], quiet=False)
    assert any(s["id"] == "s9" for s in client.get("/api/sessions").json())
    assert client.get("/api/sessions/s9").json()["activity"][0]["text"] == "Plan #42"
    assert client.get("/api/sessions/nope").status_code == 404
    assert client.get("/api/sessions/nope/export.md").status_code == 404
    md = client.get("/api/sessions/s9/export.md")
    assert "Plan #42" in md.text and "attachment" in md.headers["content-disposition"]
    assert client.post("/api/hook", json={"hook_event_name": "Notification", "session_id": "s9", "message": "Allow?"}).json()[
        "ok"
    ]
    assert client.get("/api/sessions/s9").json()["session"]["status"] == "waiting"
    r = client.post(
        "/api/dispatch", json={"phase": "start", "parent_cwd": "/x/acme", "child_session_id": "kid", "label": "h.txt"}
    )
    assert r.json()["parent_session_id"] == "s9"
    assert client.post("/api/dispatch", json={"phase": "start", "parent_cwd": "/x", "child_session_id": ""}).status_code == 422


def test_stream_starts_with_hello():
    # TestClient cannot cancel an endless SSE generator, so use a real server on a free port.
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    srv = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if srv.started:
                break
            time.sleep(0.05)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/stream", timeout=5) as r:
            first = r.readline().decode()
        assert json.loads(first.removeprefix("data: "))["kind"] == "hello"
    finally:
        srv.should_exit = True
        thread.join(timeout=10)


def test_ui_and_static(client):
    page = client.get("/")
    assert "Agentflow" in page.text and page.headers["x-frame-options"] == "DENY"
    assert "content-security-policy" in page.headers and "server" not in page.headers
    assert client.get("/static/js/main.js").status_code == 200


def test_guard_blocks_foreign_writes_and_hosts(client):
    assert client.post("/api/run", json={"preset": "demo"}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/sessions", headers={"Host": "evil.example:4317"}).status_code == 400
    assert client.get("/api/sessions", headers={"Host": "[::1]:4317"}).status_code == 200
    same = {"Origin": "http://127.0.0.1:4317", "Host": "127.0.0.1:4317"}
    assert client.post("/api/flow/reset", headers=same).status_code == 200
    assert client.post("/api/run", json={"preset": "rm -rf"}).status_code == 422
    assert client.post("/api/run", json={"task": "x" * 5000}).status_code == 422


def test_one_run_at_a_time(client):
    assert server._run_lock.acquire(blocking=False)
    try:
        assert client.post("/api/run", json={"preset": "demo"}).status_code == 409
    finally:
        server._run_lock.release()
