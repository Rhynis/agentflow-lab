"""The history archive and scripts/agent_sessions.py --since/--until. Stdlib only: also runs on Python 3.9."""

import importlib.util
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from agentflow import history

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "agent_sessions.py"
spec = importlib.util.spec_from_file_location("agent_sessions_history", SCRIPT)
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


def at(day, hour=12):
    return datetime.fromisoformat(f"{day}T{hour:02d}:00:00").timestamp()


def record(sid, day="2026-12-20", parent=None, cost=1.0, project="acme", model="claude-opus-5-6", tokens=100, claims=()):
    values = {
        "id": sid,
        "agent": "claude",
        "surface": "vscode",
        "project": project,
        "worktree": None,
        "role": None,
        "parent_id": parent,
        "model": model,
        "models": json.dumps({model: {"input": tokens, "cost_usd": cost}}),
        "effort": "high",
        "first_ts": at(day, 9),
        "last_ts": at(day, 10),
        "status": "idle",
        "turns": 2,
        "tools": json.dumps({"Bash": 3}),
        "errors": 0,
        "input_tokens": tokens,
        "cache_write_5m_tokens": 0,
        "cache_write_1h_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": 0,
        "cost_usd": cost,
        "cost_by_kind": json.dumps({} if cost is None else {"input": cost}),
        "unpriced_tokens": tokens if cost is None else 0,
        "assumed_ttl": 0,
        "cost_checked": "2026-12-24",
        "transcript": "/nowhere.jsonl",
    }
    assert set(values) == set(history.COLUMNS)
    return {**values, "daily": [(sid, day, model, tokens, 0, 0, 0, cost)], "claims": list(claims)}


@pytest.fixture
def archive(af_home):
    store = history.Archive(history.db_path())
    yield store
    store.close()


def test_a_session_adds_its_subagents(archive):
    archive.write([record("s1", claims=["m1"]), record("s1:a1", parent="s1", cost=0.5, claims=["m2"])])
    entry = history.entry(archive.path, "s1")
    assert (entry["cost"]["main"], entry["cost"]["subagents"], entry["cost"]["total"]) == (1.0, 0.5, 1.5)
    assert entry["cost"]["by_model"]["claude-opus-5-6"] == {"input": 200, "cost_usd": 1.5}
    assert entry["total_tokens"]["input"] == 200 and entry["usage"]["in"] == 100
    assert archive.claims() == {"m1": "s1", "m2": "s1:a1"}
    assert history.entry(archive.path, "none") is None


def test_an_unknown_cost_stays_unknown(archive):
    archive.write([record("s1", cost=None)])
    entry = history.entry(archive.path, "s1")
    assert entry["cost"]["total"] is None and entry["cost"]["unpriced_tokens"] == 100
    assert history.per_day(archive.path)["days"][0]["cost_usd"] is None


def test_writing_again_replaces_and_keeps_the_first_claim(archive):
    archive.write([record("s1", claims=["m1"])])
    archive.write([record("s1", tokens=300, claims=[]), record("s2", claims=["m1"])])
    assert history.entry(archive.path, "s1")["usage"]["in"] == 300
    assert archive.claims() == {"m1": "s1"}
    assert history.per_day(archive.path)["days"][0]["tokens"] == 400


def test_periods_and_per_day_filters(archive):
    archive.write(
        [
            record("s1", day="2026-12-20"),
            record("s1:a1", day="2026-12-20", parent="s1"),
            record("s2", day="2026-12-22", project="other", model="claude-sonnet-5-6", cost=2.0),
        ]
    )
    assert [e["id"] for e in history.entries(archive.path, at("2026-12-21"))] == ["s2"]
    assert {e["id"] for e in history.entries(archive.path, 0, at("2026-12-21"))} == {"s1", "s1:a1"}
    out = history.per_day(archive.path)
    assert [(d["day"], d["sessions"], d["tokens"], d["cost_usd"]) for d in out["days"]] == [
        ("2026-12-22", 1, 100, 2.0),
        ("2026-12-20", 1, 200, 2.0),  # the subagent counts as its session
    ]
    assert out["projects"] == ["acme", "other"] and out["models"] == ["claude-opus-5-6", "claude-sonnet-5-6"]
    assert [d["day"] for d in history.per_day(archive.path, project="other")["days"]] == ["2026-12-22"]
    assert [d["day"] for d in history.per_day(archive.path, model="claude-opus-5-6")["days"]] == ["2026-12-20"]
    assert [d["day"] for d in history.per_day(archive.path, until=at("2026-12-21"))["days"]] == ["2026-12-20"]


def test_no_archive_reads_as_empty(af_home):
    assert history.entries(history.db_path()) == [] and history.entry(history.db_path(), "s1") is None
    assert history.per_day(history.db_path()) == {"days": [], "projects": [], "models": []}
    assert not history.db_path().exists()  # reading never creates it


def test_the_file_is_private_and_in_wal_mode(archive):
    assert os.stat(archive.path).st_mode & 0o777 == 0o600
    with sqlite3.connect(archive.path) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("SELECT version FROM schema_version").fetchall() == [(history.SCHEMA_VERSION,)]
    conn.close()
    archive.write([])


def test_a_newer_schema_is_refused(af_home):
    history.Archive(history.db_path()).close()
    conn = sqlite3.connect(history.db_path())
    with conn:
        conn.execute("UPDATE schema_version SET version = 99")
    conn.close()
    with pytest.raises(sqlite3.DatabaseError, match="schema 99"):
        history.Archive(history.db_path())


# ------------------------------------------------------------------ scripts/agent_sessions.py
def test_cli_lists_the_archive_by_period_and_project(archive, capsys):
    archive.write(
        [
            record("s1-abcdefgh", day="2026-12-20"),
            record("s1:a1", day="2026-12-20", parent="s1-abcdefgh", cost=0.5),
            record("s2", day="2026-12-22", project="other", cost=None),
        ]
    )
    assert cli.main(["--since", "2026-12-01"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 2  # the subagent is inside its session
    assert lines[0].startswith("s2  vscode  other/-") and "not priced" in lines[0]
    assert "s1-abcde  vscode  acme/-" in lines[1] and "$1.5000" in lines[1] and "in 200" in lines[1]

    assert cli.main(["--until", "2026-12-20", "--json"]) == 0
    assert [e["id"] for e in json.loads(capsys.readouterr().out)] == ["s1-abcdefgh"]
    assert cli.main(["--since", "2026-12-01", "--project", "OTHER"]) == 0
    assert capsys.readouterr().out.startswith("s2")
    assert cli.main(["--since", "2027-01-01"]) == 0
    assert "No archived sessions" in capsys.readouterr().out


def test_cli_without_an_archive_or_with_bad_arguments(af_home, capsys):
    assert cli.main(["--since", "2026-12-01"]) == 0
    assert "No history archive" in capsys.readouterr().out
    for args in (["--since", "yesterday"], ["--since", "2026-12-01", "--open"]):
        with pytest.raises(SystemExit):
            cli.main(args)
    history.db_path().parent.mkdir(parents=True, exist_ok=True)
    history.db_path().write_text("not a database, only text that is long enough to be read as a header " * 4)
    with pytest.raises(SystemExit):
        cli.main(["--since", "2026-12-01"])
    assert "cannot read" in capsys.readouterr().err
