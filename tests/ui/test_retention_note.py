"""Browser test of the retention note's texts (#68).

Run with `pytest -m ui`. The server and page fixtures are test_board.py's.
"""

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from playwright.sync_api import expect
from test_board import _shot, base, page  # noqa: F401 - pytest fixtures

from dashboard import server
from dashboard.sessions import SessionWatcher

pytestmark = pytest.mark.ui


def _put(path, days):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"cleanupPeriodDays": days}))


def _reload(page):  # noqa: F811
    with page.expect_response("**/api/retention"):
        page.reload()


def test_the_note_names_the_timing_the_exemption_and_the_projects_with_another_value(page, tmp_path, monkeypatch):  # noqa: F811
    watcher = SessionWatcher(server.bus.publish)
    monkeypatch.setattr(server, "watcher", watcher)
    monkeypatch.setenv("AGENTFLOW_MANAGED_SETTINGS_DIR", str(tmp_path / "managed"))
    user, project = Path(os.environ["CLAUDE_SETTINGS_FILE"]), tmp_path / "acme"
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    row = {"type": "user", "sessionId": "ret", "cwd": str(project), "timestamp": now, "message": {"content": "go"}}
    note = page.locator("#retention span")
    try:
        _reload(page)
        expect(note).to_contain_text("in the background after a session starts")
        expect(note).to_contain_text("Claude Desktop or Cowork past this limit")
        expect(note).to_contain_text("A project or managed setting may override this.")
        _put(user, 3650)
        _put(project / ".claude/settings.json", 7)
        watcher.ingest(watcher.claude, "/p/ret.jsonl", [json.dumps(row).encode()], quiet=True)
        _reload(page)
        expect(note).to_contain_text("acme (7)")
        _shot(page, "retention-project")
        page.click('.lang button[data-lang="vi"]')
        expect(note).to_contain_text("Cài đặt dự án hoặc managed có thể ghi đè")
        expect(note).to_contain_text("acme (7)")
        page.click('.lang button[data-lang="en"]')
        _put(tmp_path / "managed/managed-settings.json", 14)
        _reload(page)
        expect(note).to_contain_text("from managed settings")
        expect(note).to_contain_text("This includes Claude Desktop and Cowork sessions.")
        expect(note).not_to_contain_text("acme")
    finally:
        user.unlink(missing_ok=True)
