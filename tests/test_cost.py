"""Transcripts -> cost: the dashboard, scripts/agent_cost.py and the session card on the same fixture."""

import importlib.util
import json
import os
import time
from datetime import datetime
from pathlib import Path

import pytest

from agentflow import card_cost, pricing, session_card, transcripts
from dashboard.sessions import SessionWatcher

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cli = load("agent_cost")
hook = load("session_hook")


def row(mid, model, sid="s1", day="2026-12-20", agent=None, **usage):
    r = {
        "type": "assistant",
        "sessionId": sid,
        "cwd": "/x/acme",
        "timestamp": f"{day}T12:00:00.000Z",
        "message": {"id": mid, "model": model, "content": [{"type": "text", "text": "secret reply"}], "usage": usage},
    }
    if agent:
        r.update(isSidechain=True, agentId=agent)
    return r


def write(path, *rows, mode="w"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode) as f:
        f.write("".join(json.dumps(r) + "\n" for r in rows))


M = 1_000_000
# main: m1 Opus 5.6, 1M input = $4 (written 3 times, output growing 0 -> 100k = +$2, counted once) -> $6
#       m2 Sonnet 5.6, 1M cache write without TTL split -> 1h = $4
# sub:  m3 Sonnet 5.6, the same write in a subagent -> 5m = $2.50
# m4:   unknown model, 30 tokens, unpriced
MAIN = [
    row("m1", "claude-opus-5-6", input_tokens=M, output_tokens=0),
    row("m1", "claude-opus-5-6", input_tokens=M, output_tokens=10),
    row("m1", "claude-opus-5-6", input_tokens=M, output_tokens=100_000),
    row("m2", "claude-sonnet-5-6", day="2026-12-21", cache_creation_input_tokens=M),
    row("m4", "claude-next-1", day="2026-12-21", input_tokens=20, output_tokens=10),
]
SUB = [row("m3", "claude-sonnet-5-6", day="2026-12-21", agent="a1", cache_creation_input_tokens=M)]


@pytest.fixture
def projects(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    monkeypatch.setenv("CLAUDE_PROJECTS_DIR", str(root))
    monkeypatch.setenv("CODEX_SESSIONS_DIR", str(tmp_path / "codex"))
    monkeypatch.setenv("AGENTFLOW_SIM_DIR", str(tmp_path / "sim"))
    write(root / "-x-acme" / "s1.jsonl", *MAIN)
    write(root / "-x-acme" / "s1" / "subagents" / "agent-a1.jsonl", *SUB)
    return root / "-x-acme"


def report(capsys, *args):
    assert cli.main([*args, "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def test_cli_and_dashboard_give_the_same_hand_computed_total(projects, capsys):
    os.utime(projects / "s1" / "subagents" / "agent-a1.jsonl", (1, 1))  # an old subagent file still belongs to the session
    events = []
    w = SessionWatcher(events.append)
    w.tick(initial=True)
    views = {s["id"]: s for s in w.snapshot()}
    cost = views["s1"]["cost"]
    assert (cost["main"], cost["subagents"], cost["total"]) == (pytest.approx(10.0), pytest.approx(2.5), pytest.approx(12.5))
    assert cost["unpriced_tokens"] == 30 and cost["assumed_ttl"]
    assert views["s1"]["cost_usd"] == pytest.approx(10.0) and views["s1:a1"]["cost_usd"] == pytest.approx(2.5)
    assert cost["by_kind"]["cache_write_1h"] == pytest.approx(4.0) and cost["by_kind"]["cache_write_5m"] == pytest.approx(2.5)
    assert w.session("s1")[0]["cost"] == cost

    out = report(capsys)
    (only,) = out["rows"]
    assert only["key"] == "s1" and only["project"] == "acme" and only["requests"] == 4
    assert (only["main_usd"], only["subagents_usd"], only["cost_usd"]) == (cost["main"], cost["subagents"], cost["total"])
    assert out["total"]["cost_usd"] == cost["total"] and out["total"]["unpriced_tokens"] == 30
    assert "not your bill" in out["note"] and out["prices_checked"] == pricing.table()["checked"]


def test_live_subagent_rows_update_the_parent(projects):
    events = []
    w = SessionWatcher(events.append)
    w.tick(initial=True)
    events.clear()
    write(
        projects / "s1" / "subagents" / "agent-a1.jsonl",
        row("m5", "claude-opus-5-6", agent="a1", input_tokens=M),
        mode="a",
    )
    w.tick()
    parent = [e["session"] for e in events if e["session"]["id"] == "s1"]
    assert parent and parent[-1]["cost"]["total"] == pytest.approx(16.5)  # 12.5 + 4


def test_a_copied_message_counts_once_across_sessions(projects, capsys):
    write(projects / "s2.jsonl", {**MAIN[2], "sessionId": "s2"})  # e.g. a forked copy of m1
    w = SessionWatcher(lambda e: None)
    w.tick(initial=True)
    dashboard = sum(s["cost"]["total"] or 0 for s in w.snapshot() if not s["parent"])
    assert dashboard == pytest.approx(12.5)
    assert report(capsys)["total"]["cost_usd"] == pytest.approx(12.5)


def test_cli_filters_and_groups(projects, capsys):
    days = {r["key"]: r["cost_usd"] for r in report(capsys, "--by", "day")["rows"]}
    local = {
        d: datetime.fromisoformat(f"{d}T12:00:00+00:00").astimezone().date().isoformat() for d in ("2026-12-20", "2026-12-21")
    }
    assert days == {local["2026-12-20"]: pytest.approx(6.0), local["2026-12-21"]: pytest.approx(6.5)}
    models = report(capsys, "--by", "model")["rows"]
    assert [m["key"] for m in models] == ["claude-sonnet-5-6", "claude-opus-5-6", "claude-next-1"]
    assert models[-1]["cost_usd"] is None
    assert report(capsys, "--since", "2026-12-21T00:00")["total"]["cost_usd"] == pytest.approx(6.5)
    assert report(capsys, "--until", local["2026-12-20"])["total"]["cost_usd"] == pytest.approx(6.0)
    assert report(capsys, "--project", "ACME", "--session", "s")["total"]["requests"] == 4
    assert report(capsys, "--project", "other")["rows"] == []


def test_cli_text_output(projects, capsys, monkeypatch):
    assert cli.main([]) == 0
    text = capsys.readouterr().out
    assert "$12.5000" in text and "30 unpriced tokens" in text and "not your bill" in text
    assert cli.main(["--session", "nope"]) == 0
    assert "No requests found" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["--since", "yesterday"])
    monkeypatch.setattr(pricing, "price_info", lambda: {"checked": "2020-01-01", "stale": True, "source": ""})
    assert cli.main([]) == 0
    assert "warning: prices were checked on 2020-01-01" in capsys.readouterr().err


# ------------------------------------------------------------------ session card
def stop(projects, **extra):
    data = {
        "hook_event_name": "Stop",
        "session_id": "s1",
        "transcript_path": str(projects / "s1.jsonl"),
        "cwd": "/x/acme",
        **extra,
    }
    hook.run(data, env={})
    return session_card.read("s1")


def test_stop_writes_the_cost_and_reads_only_what_is_new(projects, af_home):
    card = stop(projects)
    assert card["cost_usd"] == pytest.approx(12.5) and card["cost_unpriced_tokens"] == 30
    assert card["cost_checked"] == pricing.table()["checked"]
    state = card_cost.state_path("s1")
    assert "secret reply" not in state.read_text()

    main = projects / "s1.jsonl"
    with main.open("a") as f:
        f.write(json.dumps(row("m5", "claude-opus-5-6", input_tokens=M)))  # still being written: no newline
    assert stop(projects)["cost_usd"] == pytest.approx(12.5)
    with main.open("a") as f:
        f.write("\n")
    assert stop(projects)["cost_usd"] == pytest.approx(16.5)
    assert json.loads(state.read_text())["offsets"][str(main)] == main.stat().st_size

    write(main, row("m9", "claude-opus-5-6", input_tokens=M))  # rewritten shorter: start again
    assert stop(projects)["cost_usd"] == pytest.approx(6.5)  # $4 + subagent $2.50


def test_card_never_shows_a_partial_or_zero_cost(projects, af_home):
    assert card_cost.session_cost(str(projects / "s1.jsonl"), "s1", budget_s=-1) is None  # out of time
    assert card_cost.session_cost(str(projects / "missing.jsonl"), "s1") is None
    assert stop(projects, agent_id="a1")["cost_usd"] is None  # a subagent's Stop leaves the cost alone
    assert stop(projects)["cost_usd"] == pytest.approx(12.5)
    card_cost.state_path("s1").write_text('{"v": 1, "records": {"k": [1]}}')  # unusable state: read again
    assert stop(projects)["cost_usd"] == pytest.approx(12.5)
    (projects / "s1" / "subagents" / "agent-a1.jsonl").unlink()
    card_cost.state_path("s1").unlink()
    write(projects / "s1.jsonl", row("u1", "claude-next-1", input_tokens=5))
    card = stop(projects)
    assert card["cost_usd"] is None and card["cost_unpriced_tokens"] == 5


def test_a_cost_failure_does_not_stop_the_card(projects, af_home, monkeypatch):
    def boom(*_args, **_kwargs):
        raise OSError("disk")

    monkeypatch.setattr(card_cost, "session_cost", boom)
    assert stop(projects, permission_mode="plan")["permission_mode"] == "plan"


def test_ledger_leaves_unreadable_files_and_rows_alone(tmp_path):
    ledger = transcripts.Ledger()
    assert ledger.read(tmp_path / "none.jsonl") == (0, True)
    path = tmp_path / "x.jsonl"
    path.write_bytes(b'\nnot json\n[1]\n{"type":"assistant","isApiErrorMessage":true,"message":{"usage":{}}}\n')
    assert ledger.read(path)[1] and not ledger.records
    assert transcripts.identify("/p/s9/subagents/agent-b.jsonl", {}) == ("s9", "agent-b")
    assert transcripts.timestamp("nope") is None and transcripts.timestamp(5) is None
    assert list(transcripts.claude_files([tmp_path / "absent"], time.time())) == []


def test_rows_claude_code_writes_itself_are_not_a_model(projects, capsys):
    write(projects / "s1.jsonl", row("m9", "<synthetic>", input_tokens=0, output_tokens=0), mode="a")
    assert "<synthetic>" not in [r["key"] for r in report(capsys, "--by", "model")["rows"]]
