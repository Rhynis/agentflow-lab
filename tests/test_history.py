"""Transcripts -> history archive: backfill, live upserts, restarts, deleted transcripts, privacy, the API."""

import importlib.util
import json
import os
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agentflow import history, session_card
from dashboard import server
from dashboard.sessions import SessionWatcher, retention

spec = importlib.util.spec_from_file_location(
    "agent_cost_history", Path(__file__).resolve().parent.parent / "scripts/agent_cost.py"
)
cost_cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cost_cli)

M = 1_000_000
AGE = timedelta(days=3)
# Every string a person or a model wrote in the fixtures. None of them may reach the database.
TEXTS = (
    "PROMPT-TEXT add rate limiting to the login route",
    "REPLY-TEXT the limiter is in place",
    "THINKING-TEXT consider a token bucket",
    "COMMAND-TEXT pytest -q tests/test_login.py",
    "OUTPUT-TEXT 3 passed in the login suite",
    "FAILURE-TEXT assertion in the login suite",
    "APIERROR-TEXT overloaded, try again",
    "SUBPROMPT-TEXT find every caller of login",
    "CODEXPROMPT-TEXT review the limiter change",
    "CODEXREPLY-TEXT looks correct to me",
    "CODEXARG-TEXT rg limiter src",
    "CODEXERR-TEXT patch did not apply",
)
PROMPT, REPLY, THINKING, COMMAND, OUTPUT, FAILURE, APIERROR, SUBPROMPT, CPROMPT, CREPLY, CARG, CERR = TEXTS


def stamp(age=AGE, seconds=0):
    return (datetime.now(UTC) - age + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def row(kind, sid="s1", age=AGE, content="", mid=None, agent=None, model="claude-opus-5-6", **usage):
    message = {"content": content}
    if kind == "assistant":
        message.update(id=mid, model=model, usage=usage)
    r = {"type": kind, "sessionId": sid, "cwd": "/x/acme", "timestamp": stamp(age), "entrypoint": "cli", "message": message}
    if agent:
        r.update(isSidechain=True, agentId=agent)
    return r


def main_rows(age=AGE):
    blocks = [
        {"type": "thinking", "thinking": THINKING},
        {"type": "text", "text": REPLY},
        {"type": "tool_use", "name": "Bash", "input": {"command": COMMAND}},
    ]
    results = [
        {"type": "tool_result", "content": OUTPUT},
        {"type": "tool_result", "content": FAILURE, "is_error": True},
    ]
    return [
        row("user", age=age, content=PROMPT),
        row("assistant", age=age, mid="m1", content=blocks, input_tokens=M, output_tokens=0),
        row("assistant", age=age, mid="m1", content=[], input_tokens=M, output_tokens=100_000),  # same id: counted once
        row("user", age=age, content=results),
        row("assistant", age=age, mid="m2", content=[], model="claude-sonnet-5-6", cache_creation_input_tokens=M),
        row("assistant", age=age, mid="m3", content=[], model="claude-next-1", input_tokens=20, output_tokens=10),
        row("assistant", age=age, mid="m4", content=[], model="<synthetic>", input_tokens=7),
        {**row("assistant", age=age, content=[{"type": "text", "text": APIERROR}]), "isApiErrorMessage": True},
    ]


def sub_rows(age=AGE):
    return [
        row("user", age=age, agent="a1", content=SUBPROMPT),
        row("assistant", age=age, agent="a1", mid="m5", model="claude-sonnet-5-6", cache_creation_input_tokens=M),
    ]


def codex_rows(age=AGE):
    def item(kind, payload):
        return {"timestamp": stamp(age), "type": kind, "payload": payload}

    total = {"input_tokens": 9000, "cached_input_tokens": 6000, "output_tokens": 400}
    return [
        item("session_meta", {"id": "c1", "cwd": "/x/widget", "originator": "codex_exec"}),
        item("turn_context", {"model": "gpt-5.6", "effort": "high"}),
        item("event_msg", {"type": "user_message", "message": CPROMPT}),
        item("response_item", {"type": "function_call", "name": "shell", "arguments": json.dumps({"command": CARG})}),
        item("event_msg", {"type": "patch_apply_end", "success": False, "stderr": CERR}),
        item("event_msg", {"type": "agent_message", "message": CREPLY}),
        item("event_msg", {"type": "token_count", "info": {"total_token_usage": total}}),
    ]


def write(path, rows, age=AGE, mode="w"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode) as f:
        f.write("".join(json.dumps(r) + "\n" for r in rows))
    old = time.time() - age.total_seconds()
    os.utime(path, (old, old))
    return path


@pytest.fixture
def env(tmp_path, monkeypatch, af_home):
    monkeypatch.setenv("CLAUDE_PROJECTS_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_SESSIONS_DIR", str(tmp_path / "codex"))
    monkeypatch.setenv("AGENTFLOW_SIM_DIR", str(tmp_path / "sim"))
    return tmp_path


@pytest.fixture
def transcripts_3d(env):
    project = env / "claude" / "-x-acme"
    return [
        write(project / "s1.jsonl", main_rows()),
        write(project / "s1" / "subagents" / "agent-a1.jsonl", sub_rows()),
        write(env / "codex" / "2026" / "12" / "01" / "rollout-1.jsonl", codex_rows()),
    ]


@pytest.fixture
def start():
    """Start a watcher the way the server does; every archive is closed at the end of the test."""
    opened = []

    def run(events=None):
        w = SessionWatcher(events.append if events is not None else lambda e: None)
        w.attach(history.Archive(history.db_path()))
        opened.append(w.archive)
        w.tick(initial=True)
        w.backfill()
        return w

    yield run
    for store in opened:
        store.close()


def week_ago(days=7):
    return time.time() - days * 86400


def by_id(entries):
    return {e["id"]: e for e in entries}


def test_old_sessions_are_listed_after_a_restart_and_after_their_transcript_is_deleted(env, start, transcripts_3d):
    first = start()
    assert first.snapshot() == []  # older than the live lookback: not live
    first.archive.close()

    restarted = start()
    found = by_id(restarted.archived(week_ago()))
    assert set(found) == {"s1", "s1:a1", "c1"} and restarted.archived(week_ago(1)) == []
    s1 = found["s1"]
    assert s1["archived"] and s1["transcript"] and s1["project"] == "acme" and s1["surface"] == "cli"
    assert s1["tools"] == {"Bash": 1} and s1["errors"] == 2
    assert s1["usage"]["turns"] == 3  # m1, m2, m3; a synthetic row is no request
    assert found["c1"]["usage"] == {"in": 3000, "out": 400, "cache_read": 6000, "turns": 1}
    assert found["c1"]["cost"]["total"] is None and found["s1:a1"]["parent"] == "s1"
    title, activity = restarted.detail("s1")[0]["title"], restarted.detail("s1")[1]
    assert title == PROMPT and {a["type"] for a in activity} >= {"prompt", "text", "tool", "result"}
    assert [a["text"] for a in restarted.detail("s1:a1")[1]][0] == SUBPROMPT
    assert [a["text"] for a in restarted.detail("c1")[1]][0] == CPROMPT
    restarted.archive.close()

    for path in transcripts_3d:
        path.unlink()
    after = start()
    gone = by_id(after.archived(week_ago()))
    assert {k: {**v, "transcript": True} for k, v in gone.items()} == found  # the summary is intact
    assert not gone["s1"]["transcript"]
    info, activity = after.detail("s1")
    assert activity == [] and info["title"] is None and info["cost"] == s1["cost"]
    assert after.detail("nope") == (None, [])


def dump(path):
    conn = sqlite3.connect(path)
    try:
        return "\n".join(conn.iterdump())
    finally:
        conn.close()


def test_no_prompt_reply_or_tool_text_reaches_the_database(env, start, transcripts_3d):
    session_card.update("s1", role="planner", effort="high")
    w = start()
    live = write(
        env / "claude" / "-x-acme" / "live.jsonl", [row("user", sid="live", age=timedelta(), content=PROMPT)], timedelta()
    )
    write(
        live,
        [row("assistant", sid="live", age=timedelta(), mid="l1", content=[{"type": "text", "text": REPLY}])],
        timedelta(),
        "a",
    )
    w.tick(initial=True)
    w.mark_waiting("live", "needs permission")
    w.link_dispatch("/x/acme", "s1", "handoff-1.txt")
    text = dump(history.db_path())
    assert "'live'" in text and "'s1'" in text and "'Bash'" not in text and '"Bash"' in text  # the rows are there
    for secret in TEXTS:
        assert secret not in text and secret.split()[0] not in text
    for name in ("history.sqlite3", "history.sqlite3-wal"):  # nor in freed pages or the log
        path = history.db_path().with_name(name)
        assert not path.exists() or not any(secret.split()[0].encode() in path.read_bytes() for secret in TEXTS)


def cli_report(capsys, *args):
    assert cost_cli.main([*args, "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def test_a_row_equals_agent_cost_for_the_same_session(env, start, transcripts_3d, capsys):
    copy = [{**main_rows()[2], "sessionId": "s2"}]  # s2 holds a copy of m1
    write(env / "claude" / "-x-acme" / "s2.jsonl", copy)
    w = start()
    found = by_id(w.archived(0))
    for sid in ("s1", "s2"):
        out = cli_report(capsys, "--session", sid)
        total, cost = out["total"], found[sid]["cost"]
        assert (cost["main"], cost["subagents"], cost["total"]) == (total["main_usd"], total["subagents_usd"], total["cost_usd"])
        assert found[sid]["total_tokens"] == {k: v for k, v in total["tokens"].items() if k != "web_searches"}
        assert cost["unpriced_tokens"] == total["unpriced_tokens"] and cost["assumed_ttl"] == total["assumed_ttl"]
    assert found["s1"]["cost"]["total"] == pytest.approx(12.5) and found["s2"]["cost"]["total"] is None

    days = {d["day"]: d for d in history.per_day(history.db_path(), project="acme")["days"]}
    for by_day in cli_report(capsys, "--by", "day")["rows"]:
        day = days[by_day["key"]]
        assert day["cost_usd"] == pytest.approx(by_day["cost_usd"]) and day["sessions"] == 2
        assert day["tokens"] == sum(v for k, v in by_day["tokens"].items() if k != "web_searches")


def test_a_copy_is_not_counted_after_the_original_is_deleted(env, start):
    project = env / "claude" / "-x-acme"
    original = write(project / "s1.jsonl", main_rows())
    start().archive.close()
    original.unlink()
    write(project / "s2.jsonl", [{**r, "sessionId": "s2"} for r in main_rows()])  # resumed into a new file
    w = start()
    found = by_id(w.archived(0))
    assert found["s1"]["cost"]["total"] == pytest.approx(10.0) and found["s2"]["cost"]["total"] is None


def test_live_sessions_are_written_as_they_are_read_and_not_listed_as_archived(env, start):
    path = env / "claude" / "-x-acme" / "live.jsonl"
    now = timedelta()
    write(path, [row("assistant", sid="live", age=now, mid="l1", content=[], input_tokens=M)], now)
    events = []
    w = start(events)
    assert history.entry(history.db_path(), "live")["usage"]["in"] == M
    assert w.archived(0) == []  # it is live
    assert events[-1]["kind"] == "history" and events[-1]["files"] == 0  # the followed file is not read twice

    write(path, [row("assistant", sid="live", age=now, mid="l2", content=[], input_tokens=M)], now, mode="a")
    w.tick()
    entry = history.entry(history.db_path(), "live")
    assert entry["usage"]["in"] == 2 * M and entry["cost"]["total"] == pytest.approx(8.0)
    assert w.detail("live")[0].get("archived") is None  # the live view wins


def test_backfill_leaves_a_live_session_alone_and_skips_an_unreadable_file(env, start):
    now = timedelta()
    write(env / "claude" / "-x-acme" / "live.jsonl", [row("assistant", sid="live", age=now, mid="l1", input_tokens=M)], now)
    write(
        env / "claude" / "-x-acme" / "copy.jsonl", [row("assistant", sid="live", mid="o1", input_tokens=5)]
    )  # old file, same id
    (env / "codex" / "2020" / "01" / "01" / "rollout-folder.jsonl").mkdir(parents=True)  # opening it fails
    write(env / "claude" / "-x-acme" / "s1.jsonl", main_rows())
    start()
    assert history.entry(history.db_path(), "live")["usage"]["in"] == M  # not replaced by the old file's 5
    assert history.entry(history.db_path(), "s1") is not None


def test_a_database_failure_does_not_stop_the_watcher(env, start, caplog):
    w = start()
    w.archive.close()
    write(env / "claude" / "-x-acme" / "n.jsonl", [row("user", sid="n", age=timedelta(), content=PROMPT)], timedelta())
    w.tick(initial=True)
    assert [s["id"] for s in w.snapshot()] == ["n"] and "history archive" in caplog.text


def test_the_watcher_thread_backfills_after_the_first_tick(env):
    write(env / "claude" / "-x-acme" / "s1.jsonl", main_rows())
    events = []
    w = SessionWatcher(events.append)
    w.attach(history.Archive(history.db_path()))
    w.start()
    for _ in range(100):
        if any(e["kind"] == "history" for e in events):
            break
        time.sleep(0.05)
    assert [e["files"] for e in events if e["kind"] == "history"] == [1]
    assert history.entry(history.db_path(), "s1") is not None


def test_without_an_archive_backfill_does_nothing(env):
    events = []
    SessionWatcher(events.append).backfill()
    assert events == [] and not history.db_path().exists()


# ------------------------------------------------------------------ API
@pytest.fixture
def client(env, start, transcripts_3d, monkeypatch):
    monkeypatch.setattr(server, "watcher", start())
    with TestClient(server.app) as c:
        yield c


def test_api_history_daily_detail_and_export(client):
    found = client.get("/api/history", params={"since": week_ago()}).json()
    assert {e["id"] for e in found} == {"s1", "s1:a1", "c1"} and found[0]["transcript"] is True
    assert client.get("/api/history", params={"since": week_ago(), "until": week_ago(5)}).json() == []
    for bad in (-1, "inf", "nan"):
        assert client.get("/api/history", params={"since": bad}).status_code == 422
        assert client.get("/api/history/daily", params={"until": bad}).status_code == 422
    daily = client.get("/api/history/daily", params={"project": "widget"}).json()
    assert [(d["sessions"], d["tokens"], d["cost_usd"]) for d in daily["days"]] == [(1, 9400, None)]
    assert daily["projects"] == ["acme", "widget"]

    detail = client.get("/api/sessions/s1").json()
    assert detail["session"]["archived"] and detail["session"]["title"] == PROMPT and detail["activity"]
    export = client.get("/api/sessions/s1/export.md").text
    assert PROMPT in export and "Session: `s1`" in export
    assert client.get("/api/sessions/nope").status_code == 404
    assert client.get("/api/sessions/nope/export.md").status_code == 404


def test_server_opens_the_archive_only_when_it_watches(env, monkeypatch, caplog):
    w = SessionWatcher(lambda e: None)
    monkeypatch.setattr(server, "watcher", w)
    with TestClient(server.app):  # AGENTFLOW_NO_WATCH=1 in tests
        assert w.archive is None
    server._open_archive()
    assert w.archive is not None and w.archive.path == history.db_path()
    w.archive.close()
    history.db_path().write_text("not a database, only text that is long enough to be read as a header " * 4)
    w.archive = None
    server._open_archive()
    assert w.archive is None and "history archive unavailable" in caplog.text


@pytest.mark.parametrize(
    ("text", "days", "warn"),
    [
        (None, None, True),
        ("{}", None, True),
        ('{"cleanupPeriodDays": 30}', 30, True),
        ('{"cleanupPeriodDays": 3650}', 3650, False),
        ('{"cleanupPeriodDays": "3650"}', None, True),
        ('{"cleanupPeriodDays": true}', None, True),
        ("[1]", None, True),
        ("{not json", None, True),
    ],
)
def test_retention_reads_the_settings_and_never_writes_them(tmp_path, monkeypatch, text, days, warn):
    settings = tmp_path / "settings.json"
    if text is not None:
        settings.write_text(text)
    monkeypatch.setenv("CLAUDE_SETTINGS_FILE", str(settings))
    out = TestClient(server.app).get("/api/retention").json()
    assert (out["days"], out["warn"], out["default"]) == (days, warn, 30)
    assert (settings.read_text() if settings.exists() else None) == text


def test_retention_defaults_to_the_users_settings_file(monkeypatch, tmp_path):
    monkeypatch.delenv("CLAUDE_SETTINGS_FILE")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert retention.settings_file() == tmp_path / ".claude" / "settings.json"
