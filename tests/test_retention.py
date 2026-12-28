"""The retention note: which `cleanupPeriodDays` applies, by Claude Code's settings precedence.

Managed > project local > project > user (https://code.claude.com/docs/en/settings). Every file
here is in a temp folder.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from agentflow import history
from dashboard import server
from dashboard.sessions import SessionWatcher

SHARED = ".claude/settings.json"
LOCAL = ".claude/settings.local.json"


def put(path, days):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"cleanupPeriodDays": days}))
    return path


def row(cwd, sid="s1", age=timedelta(), **extra):
    when = (datetime.now(UTC) - age).isoformat().replace("+00:00", "Z")
    line = {"type": "user", "sessionId": sid, "cwd": str(cwd), "timestamp": when, "message": {"content": "hi"}}
    return json.dumps({**line, **extra}).encode()


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A user settings file, a managed settings folder and a watcher of this test's own."""
    monkeypatch.setenv("CLAUDE_SETTINGS_FILE", str(tmp_path / "home/.claude/settings.json"))
    monkeypatch.setenv("AGENTFLOW_MANAGED_SETTINGS_DIR", str(tmp_path / "managed"))
    watcher = SessionWatcher(lambda e: None)
    monkeypatch.setattr(server, "watcher", watcher)

    class Box:
        user = tmp_path / "home/.claude/settings.json"
        managed = tmp_path / "managed"
        acme = tmp_path / "code/acme"

        def session(self, cwd, sid="s1", path="/p/s1.jsonl", **extra):
            cwd.mkdir(parents=True, exist_ok=True)
            watcher.ingest(watcher.claude, path, [row(cwd, sid, **extra)], quiet=True)

        def get(self):
            return TestClient(server.app).get("/api/retention").json()

        def others(self):
            return [(p["project"], p["days"]) for p in self.get().get("projects", [])]

    Box.watcher = watcher
    return Box()


def test_a_project_setting_with_another_value_is_listed_and_warns(box):
    put(box.user, 3650)
    put(box.acme / SHARED, 7)
    box.session(box.acme)
    out = box.get()
    assert (out["days"], out["warn"]) == (3650, True)
    assert box.others() == [("acme", 7)]


def test_project_local_wins_over_the_shared_project_file(box):
    put(box.user, 3650)
    put(box.acme / SHARED, 7)
    put(box.acme / LOCAL, 90)
    box.session(box.acme)
    assert box.others() == [("acme", 90)]
    assert box.get()["warn"] is False


def test_a_project_with_the_same_value_as_the_user_is_not_listed(box):
    put(box.acme / SHARED, 30)  # the default, and the user file sets nothing
    box.session(box.acme)
    assert box.get().get("projects") == []


def test_managed_settings_win_over_every_other_file(box):
    put(box.user, 3650)
    put(box.acme / LOCAL, 90)
    put(box.managed / "managed-settings.json", 14)
    box.session(box.acme)
    out = box.get()
    assert (out["days"], out["warn"], out.get("managed"), out.get("projects")) == (14, True, True, [])


def test_managed_drop_ins_apply_in_order_and_hidden_files_are_ignored(box):
    put(box.managed / "managed-settings.json", 14)
    put(box.managed / "managed-settings.d/20-team.json", 60)
    put(box.managed / "managed-settings.d/10-base.json", 45)
    put(box.managed / "managed-settings.d/.hidden.json", 5)
    put(box.managed / "managed-settings.d/30-notes.txt", 6)
    assert box.get()["days"] == 60


def test_server_managed_settings_win_over_the_managed_files(box):
    put(box.managed / "managed-settings.json", 14)
    put(box.user.with_name("remote-settings.json"), 120)
    assert box.get()["days"] == 120
    box.user.with_name("remote-settings.json").write_text("{}")  # none configured: the files apply
    assert box.get()["days"] == 14


def test_local_settings_are_read_at_the_repository_root_and_shared_ones_where_the_session_started(box):
    put(box.user, 3650)
    (box.acme / ".git").mkdir(parents=True)
    put(box.acme / SHARED, 5)  # not read: the session starts below the root
    put(box.acme / LOCAL, 8)
    put(box.acme / "tools" / LOCAL, 9)  # an older file in the starting folder: the root one wins
    box.session(box.acme / "tools")
    assert box.others() == [("tools", 8)]
    (box.acme / LOCAL).unlink()
    assert box.others() == [("tools", 9)]


def test_a_worktree_uses_the_local_file_of_the_main_checkout(box, git_repo):
    put(box.user, 3650)
    put(git_repo / LOCAL, 8)
    box.session(git_repo / ".worktrees/i37")
    assert box.others() == [("proj", 8)]


def test_only_the_folder_a_session_started_in_counts_and_not_a_subagents(box):
    put(box.user, 3650)
    put(box.acme / "vendor" / SHARED, 2)
    put(box.acme / "copy" / SHARED, 3)
    box.session(box.acme)
    box.session(box.acme / "vendor")  # the same session after `cd vendor`
    box.session(box.acme / "copy", path="/p/s1/subagents/a1.jsonl", agentId="a1", isSidechain=True)
    assert box.get().get("projects") == []


def test_projects_of_old_sessions_read_by_the_backfill_are_seen(box, tmp_path):
    put(box.user, 3650)
    put(box.acme / SHARED, 7)
    transcript = tmp_path / "projects/-code-acme/old.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_bytes(row(box.acme, sid="old", age=timedelta(days=3)) + b"\n")
    box.watcher.claude.roots, box.watcher.codex.roots = [tmp_path / "projects"], []
    box.watcher.attach(history.Archive(tmp_path / "history.sqlite3"))
    box.watcher.backfill()
    box.watcher.archive.close()
    assert box.others() == [("acme", 7)]


@pytest.mark.parametrize("bad", [0, -1])
def test_a_value_under_the_minimum_of_one_is_not_used(box, bad):
    put(box.user, bad)
    put(box.acme / SHARED, bad)
    box.session(box.acme)
    out = box.get()
    assert (out["days"], out.get("projects")) == (None, [])


def test_no_settings_file_is_written(box, tmp_path):
    files = [put(box.user, 3650), put(box.acme / SHARED, 7), put(box.managed / "managed-settings.json", 14)]
    before = {f: (f.read_bytes(), f.stat().st_mtime_ns) for f in files}
    seen = sorted(tmp_path.rglob("*.json"))
    box.session(box.acme)
    box.get()
    assert {f: (f.read_bytes(), f.stat().st_mtime_ns) for f in files} == before
    assert sorted(tmp_path.rglob("*.json")) == seen
