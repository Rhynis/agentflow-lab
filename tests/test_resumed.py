"""Messages copied into a second transcript, and subagents only the archive still has: counted once, everywhere alike."""

import importlib.util
import json
import os
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agentflow import history, transcripts
from dashboard.sessions import SessionWatcher

spec = importlib.util.spec_from_file_location(
    "agent_cost_resumed", Path(__file__).resolve().parent.parent / "scripts/agent_cost.py"
)
cost_cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cost_cli)

M = 1_000_000
OLD = timedelta(days=3)
NOW = timedelta()
# The resumed session's file sorts BEFORE the original's, so path order and time order disagree.
ORIGINAL, RESUMED = "z-original", "a-resumed"


def stamp(age):
    return (datetime.now(UTC) - age).isoformat().replace("+00:00", "Z")


def reply(sid, mid, at, tool=None, name="Bash", agent=None):
    content = [{"type": "tool_use", "id": tool, "name": name, "input": {}}] if tool else []
    message = {"id": mid, "model": "claude-opus-5-6", "content": content, "usage": {"input_tokens": M}}
    r = {"type": "assistant", "sessionId": sid, "cwd": "/x/acme", "timestamp": at, "message": message}
    if agent:
        r.update(isSidechain=True, agentId=agent)
    return r


def failed(sid, tool, at):
    block = {"type": "tool_result", "tool_use_id": tool, "content": "boom", "is_error": True}
    return {"type": "user", "sessionId": sid, "cwd": "/x/acme", "timestamp": at, "message": {"content": [block]}}


def write(path, rows, age=OLD):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    when = time.time() - age.total_seconds()
    os.utime(path, (when, when))
    return path


@pytest.fixture
def project(tmp_path, monkeypatch, af_home):
    monkeypatch.setenv("CLAUDE_PROJECTS_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_SESSIONS_DIR", str(tmp_path / "codex"))
    monkeypatch.setenv("AGENTFLOW_SIM_DIR", str(tmp_path / "sim"))
    return tmp_path / "claude" / "-x-acme"


@pytest.fixture
def start():
    """Start a watcher the way the server does."""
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


def original_and_resumed(project, age=OLD, same_start=False):
    """An original session and a resumed one whose transcript repeats it under its own id, then goes on."""
    first, later = stamp(age + timedelta(hours=2)), stamp(age + timedelta(hours=1))

    def shared(sid):
        return [reply(sid, "m1", first, tool="t1"), failed(sid, "t1", first)]

    own = [reply(RESUMED, "m2", later, tool="t2", name="Read")]
    head = [] if same_start else [{"type": "user", "sessionId": RESUMED, "timestamp": later, "message": {"content": "go on"}}]
    write(project / f"{ORIGINAL}.jsonl", shared(ORIGINAL), age)
    write(project / f"{RESUMED}.jsonl", [*head, *shared(RESUMED), *own], age)


def counted(entry):
    return entry["tools"], entry["errors"], entry["usage"]["in"]


def cli_split(capsys):
    """Input tokens per session according to scripts/agent_cost.py."""
    assert cost_cli.main(["--json"]) == 0
    return {r["key"]: r["tokens"]["input"] for r in json.loads(capsys.readouterr().out)["rows"]}


def archive_split(w):
    return {e["id"]: e["usage"]["in"] for e in w.archived(0) if e["usage"]["in"]}


def test_the_archive_counts_a_copied_tool_call_and_its_error_once(project, start):
    original_and_resumed(project)
    found = {e["id"]: e for e in start().archived(0)}
    assert counted(found[ORIGINAL]) == ({"Bash": 1}, 1, M)
    assert counted(found[RESUMED]) == ({"Read": 1}, 0, M)


def test_the_live_board_counts_a_copied_tool_call_once_and_marks_the_copy(project, start):
    original_and_resumed(project, age=NOW)
    events = []
    w = start(events)
    live = {s["id"]: s for s in w.snapshot()}
    assert counted(live[ORIGINAL]) == ({"Bash": 1}, 1, M)
    assert counted(live[RESUMED]) == ({"Read": 1}, 0, M)
    assert [a.get("copy", False) for a in w.session(RESUMED)[1] if a["type"] == "tool"] == [True, False]
    entry = history.entry(history.db_path(), RESUMED)
    assert counted(entry) == counted(live[RESUMED])


def test_a_transcript_read_again_does_not_count_its_tool_calls_twice(project, start):
    original_and_resumed(project, age=NOW)
    w = start()
    path = project / f"{ORIGINAL}.jsonl"
    w.ingest(w.claude, str(path), path.read_bytes().splitlines(), quiet=True)  # what a rewritten file does
    assert counted(w.session(ORIGINAL)[0]) == ({"Bash": 1}, 1, M)


@pytest.mark.parametrize("age", [OLD, NOW])
def test_the_archive_and_agent_cost_split_copied_messages_alike(project, start, capsys, age):
    original_and_resumed(project, age=age)
    w = start()
    split = archive_split(w) if age == OLD else {s["id"]: s["usage"]["in"] for s in w.snapshot()}
    assert split == cli_split(capsys) == {ORIGINAL: M, RESUMED: M}


def test_a_recent_resumed_session_does_not_take_an_old_originals_messages(project, start, capsys):
    """The resumed transcript is followed live; the original is only read by the backfill."""
    original_and_resumed(project)
    os.utime(project / f"{RESUMED}.jsonl")
    w = start()
    assert counted(w.session(RESUMED)[0]) == ({"Read": 1}, 0, M)
    assert counted(history.entry(history.db_path(), ORIGINAL)) == ({"Bash": 1}, 1, M)
    assert cli_split(capsys) == {ORIGINAL: M, RESUMED: M}


def test_transcripts_that_start_at_the_same_time_are_split_by_path(project, start, capsys):
    original_and_resumed(project, same_start=True)
    w = start()
    assert archive_split(w) == cli_split(capsys) == {RESUMED: 2 * M}


def sql(*statements):
    conn = sqlite3.connect(history.db_path())
    with conn:
        for statement in statements:
            conn.execute(statement)
    conn.close()


# What the code before #69 left behind: the resumed session owns the copied message, both rows hold its tool call.
OLD_WAY = (
    f"UPDATE claims SET session_id = '{RESUMED}' WHERE message_id = 'm1'",
    "DELETE FROM claims WHERE message_id LIKE 'tool:%'",
    f"""UPDATE sessions SET tools = '{{"Bash": 1, "Read": 1}}', errors = 1, input_tokens = {2 * M} WHERE id = '{RESUMED}'""",
    f"UPDATE sessions SET input_tokens = 0 WHERE id = '{ORIGINAL}'",
)


def test_rows_counted_the_old_way_are_recounted_from_their_transcripts(project, start):
    original_and_resumed(project)
    start().archive.close()
    sql(*OLD_WAY)
    found = {e["id"]: e for e in start().archived(0)}
    assert counted(found[ORIGINAL]) == ({"Bash": 1}, 1, M)
    assert counted(found[RESUMED]) == ({"Read": 1}, 0, M)
    conn = sqlite3.connect(history.db_path())
    assert conn.execute("SELECT session_id FROM claims WHERE message_id = 'm1'").fetchone() == (ORIGINAL,)
    conn.close()


def test_a_row_whose_transcript_is_gone_stays_and_its_copy_is_not_counted_again(project, start):
    original_and_resumed(project)
    start().archive.close()
    sql("DELETE FROM claims WHERE message_id LIKE 'tool:%'")  # an archive written before #69 has none
    (project / f"{ORIGINAL}.jsonl").unlink()
    found = {e["id"]: e for e in start().archived(0)}
    assert counted(found[ORIGINAL]) == ({"Bash": 1}, 1, M)
    assert counted(found[RESUMED]) == ({"Read": 1}, 0, M)


def test_one_bad_transcript_or_a_broken_archive_does_not_stop_the_start(project, start, monkeypatch, caplog):
    original_and_resumed(project, age=NOW)
    read = transcripts.Ledger.read

    def flaky(ledger, path, *args):
        if path.stem == ORIGINAL:
            raise RuntimeError("bad file")
        return read(ledger, path, *args)

    monkeypatch.setattr(transcripts.Ledger, "read", flaky)
    assert {s["id"] for s in start().snapshot()} == {ORIGINAL, RESUMED}
    assert "could not read" in caplog.text

    w = SessionWatcher(lambda e: None)
    w.attach(history.Archive(history.db_path()))
    w.archive.close()
    w.tick(initial=True)
    assert len(w.snapshot()) == 2 and "could not settle" in caplog.text


def test_a_live_total_includes_a_subagent_only_the_archive_has(project, start):
    at = stamp(NOW)
    write(project / "s1.jsonl", [reply("s1", "m1", at, tool="t1")], NOW)
    sub = write(project / "s1" / "subagents" / "agent-a1.jsonl", [reply("s1", "m2", at, "t2", "Grep", agent="a1")], NOW)
    first = start()
    before = first.session("s1")[0]
    first.archive.close()
    sub.unlink()

    after = start().session("s1")[0]
    assert after["cost"] == before["cost"]
    assert after["cost"]["total"] == pytest.approx(8.0) and after["cost"]["subagents"] == pytest.approx(4.0)
    assert after["cost"]["by_model"]["claude-opus-5-6"]["input"] == 2 * M
    assert after["total_tools"] == before["total_tools"] == {"Bash": 1, "Grep": 1}
    assert after["tools"] == {"Bash": 1}  # its own calls, as before
    assert history.entry(history.db_path(), "s1")["total_tools"] == after["total_tools"]
