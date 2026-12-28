"""Startup with 500 transcripts: time to the first page and to the end of the backfill.

Run with `pytest -m perf -s -q` (excluded from the default run). It starts the real dashboard
(`python -m dashboard.server`) on a free port, with every folder it reads or writes under a temp dir.
"""

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agentflow import history

pytestmark = pytest.mark.perf

ROOT = Path(__file__).resolve().parent.parent
SESSIONS, RECENT, REQUESTS = 500, 20, 40
TIMEOUT_S = 120


def _fixture(projects: Path) -> int:
    """Write SESSIONS transcripts, RECENT of them inside the live lookback; return their size in bytes."""
    size = 0
    filler = "lorem ipsum dolor sit amet " * 40  # about 1 KiB of text per row
    for i in range(SESSIONS):
        age = timedelta(minutes=i) if i < RECENT else timedelta(days=1 + i % 365, minutes=i)
        stamp = (datetime.now(UTC) - age).isoformat().replace("+00:00", "Z")
        base = {"sessionId": f"perf-{i}", "cwd": f"/x/project-{i % 12}", "timestamp": stamp}
        rows = []
        for n in range(REQUESTS):
            usage = {"input_tokens": 100, "output_tokens": 200, "cache_read_input_tokens": 30_000}
            tool = {"type": "tool_use", "name": "Bash", "input": {"command": filler}}
            message = {"id": f"perf-{i}-{n}", "model": "claude-opus-5-6", "content": [tool], "usage": usage}
            rows.append({**base, "type": "user", "message": {"content": filler}})
            rows.append({**base, "type": "assistant", "message": message})
        path = projects / f"-x-project-{i % 12}" / f"perf-{i}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        when = time.time() - age.total_seconds()
        os.utime(path, (when, when))
        size += path.stat().st_size
    return size


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _timed_get(url: str) -> tuple[float, bytes]:
    started = time.monotonic()
    with urllib.request.urlopen(url, timeout=30) as response:
        body = response.readline() if url.endswith("/api/stream") else response.read()
    return time.monotonic() - started, body


def _first_page(url: str, started: float) -> float:
    while time.monotonic() - started < TIMEOUT_S:
        try:
            _timed_get(url)
            return time.monotonic() - started
        except (urllib.error.URLError, ConnectionError):
            time.sleep(0.02)
    raise AssertionError("the dashboard never answered")


def test_startup_with_500_transcripts(tmp_path):
    size = _fixture(tmp_path / "claude")
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "AGENTFLOW_HOME": str(tmp_path / "af"),
        "AGENTFLOW_NO_WATCH": "0",
        "AGENTFLOW_SIM_DIR": str(tmp_path / "sim"),
        "CLAUDE_PROJECTS_DIR": str(tmp_path / "claude"),
        "CODEX_SESSIONS_DIR": str(tmp_path / "codex"),
        "CLAUDE_SETTINGS_FILE": str(tmp_path / "settings.json"),
        "CC_LOOKBACK_HOURS": "12",
        "DASHBOARD_PORT": str(port),
    }
    log = tmp_path / "server.log"
    with log.open("w") as out:
        started = time.monotonic()
        server = subprocess.Popen([sys.executable, "-m", "dashboard.server"], cwd=ROOT, env=env, stdout=out, stderr=out)
    try:
        page = _first_page(base + "/", started)
        stream_s, hello = _timed_get(base + "/api/stream")
        stream = time.monotonic() - started
        done_at_first_page = "history backfill:" in log.read_text()
        slowest = {"/": 0.0, "/api/history?since=0": 0.0}
        found = None
        while not found and time.monotonic() - started < TIMEOUT_S:
            for path in slowest:
                slowest[path] = max(slowest[path], _timed_get(base + path)[0])
            found = re.search(r"history backfill: (\d+) transcripts in ([\d.]+) s", log.read_text())
        done = time.monotonic() - started
        archived = len(json.loads(_timed_get(base + "/api/history?since=0")[1]))
        history_s = _timed_get(base + "/api/history?since=0")[0]
    finally:
        server.terminate()
        server.wait(timeout=10)

    assert found, log.read_text()
    with history.reader(tmp_path / "af" / "history.sqlite3") as conn:
        rows = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    print(f"\nfixture: {SESSIONS} transcripts, {REQUESTS} requests each, {size / 1e6:.1f} MB, {RECENT} within the lookback")
    print(f"time to first page (GET / answers 200, from process start): {page:.2f} s")
    print(f"first SSE message (from process start): {stream:.2f} s (the request itself {stream_s:.3f} s)")
    print(f"time to backfill done (from process start): {done:.2f} s")
    print(f"backfill itself (server log): {found[1]} transcripts in {found[2]} s")
    settled = re.search(r"copied messages settled: (\d+) transcripts in ([\d.]+) s", log.read_text())
    assert settled, log.read_text()
    print(f"before the first tick, copied messages settled (server log): {settled[1]} transcripts in {settled[2]} s")
    print(
        f"slowest response while backfilling: GET / {slowest['/']:.3f} s, GET /api/history {slowest['/api/history?since=0']:.3f} s"
    )
    print(f"after backfill: GET /api/history?since=0 returns {archived} archived sessions in {history_s:.3f} s")
    print(f"archive: {rows} rows, {(tmp_path / 'af' / 'history.sqlite3').stat().st_size / 1e6:.2f} MB")
    assert b'"hello"' in hello
    assert not done_at_first_page, "the backfill finished before the first page: the fixture is too small to tell"
    assert int(found[1]) == SESSIONS - RECENT and rows == SESSIONS and archived == SESSIONS - RECENT
