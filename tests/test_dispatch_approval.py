"""Dispatch requests (#90): approve and deny at a terminal, caps, the job that starts and what is recorded."""

import io
import json
import os
import pwd
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from f4_fakes import ROOT, Terminal, decide, git, load_cli, make_world
from fastapi.testclient import TestClient

from agentflow import dispatch_job, dispatch_requests, dispatch_store
from dashboard import server


@pytest.fixture
def world(tmp_path, monkeypatch):
    made = make_world(tmp_path, monkeypatch)
    monkeypatch.setattr(dispatch_job, "DISPATCH", made.fake)
    return made


@pytest.fixture
def no_venv(monkeypatch):
    """Skip the real venv: it takes seconds, and one test covers it."""
    monkeypatch.setattr(dispatch_job, "setup_venv", lambda worktree: None)


@pytest.fixture
def cli():
    return load_cli()


def run(cli, capsys, *argv, code=0):
    assert cli.main(list(argv)) == code, capsys.readouterr().out
    return capsys.readouterr().out


def pending(world, cli, capsys, **body):
    msg_id = world.send(world.body(**body))
    run(cli, capsys, "list")
    assert world.state(msg_id) == "pending"
    return msg_id


def test_approve_creates_the_worktree_and_calls_dispatch_with_nothing_extra(world, cli, capsys):
    world.policy()
    msg_id = pending(world, cli, capsys)
    got = decide(cli, capsys, "approve", msg_id)
    worktree = world.repo / ".worktrees/new"
    assert git(worktree, "branch", "--show-current") == "feat-new"
    assert git(worktree, "log", "-1", "--format=%s") == "two"  # origin/main, fetched, not the local main
    assert (worktree / ".venv/bin/python").exists()

    [argv] = world.calls()
    snapshot = Path(argv[0])
    assert argv[1:] == ["--cwd", str(worktree), "--detach"]
    assert snapshot.read_bytes() == world.handoff.read_bytes() and snapshot.name == world.handoff.name
    assert snapshot.is_relative_to(world.private / "dispatch-requests")

    assert got["status"] == "started" and got["report_path"] == f"{snapshot}.report-1.json"
    record = json.loads((world.private / "dispatch-requests/started" / f"{msg_id}.json").read_text())
    assert record["report_path"] == got["report_path"]
    [reply] = world.replies()
    assert reply["reply_to"] == msg_id and reply["status"] == "started" and reply["report_path"] == got["report_path"]


@pytest.mark.parametrize("verb", ["approve", "deny"])
def test_a_decision_without_a_terminal_is_refused(world, cli, capsys, no_venv, monkeypatch, verb):
    world.policy()
    msg_id = pending(world, cli, capsys)
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{msg_id}\n"))  # a pipe: the right words, no terminal
    got = json.loads(run(cli, capsys, verb, msg_id, code=1))
    assert got["status"] == "refused" and "interactive terminal" in got["reason"]
    assert world.state(msg_id) == "pending" and world.calls() == [] and world.replies() == []


def test_the_script_run_by_another_program_refuses(world):
    world.policy()
    # an id no request has: even with a broken gate this could start nothing
    done = subprocess.run(
        [sys.executable, str(ROOT / "scripts/dispatch_requests.py"), "approve", "no-such-id"],
        input="no-such-id\n",
        capture_output=True,
        text=True,
        env=dict(os.environ),
        check=False,
    )
    assert done.returncode == 1 and "interactive terminal" in done.stdout


@pytest.mark.parametrize("typed", ["", "y", "yes", "approve", "other-id"])
def test_only_the_request_id_confirms(world, cli, capsys, no_venv, typed):
    world.policy()
    msg_id = pending(world, cli, capsys)
    for verb in ("approve", "deny"):
        got = decide(cli, capsys, verb, msg_id, typed=typed, code=1)
        assert got["status"] == "refused" and "not confirmed" in got["reason"]
    assert world.state(msg_id) == "pending" and world.calls() == []
    assert [e["event"] for e in world.audit()] == ["requested"]


def test_the_confirmation_shows_what_is_being_decided(world, cli, capsys, no_venv):
    world.policy()
    msg_id = pending(world, cli, capsys)
    prompt = decide(cli, capsys, "approve", msg_id)["prompt"]
    for text in (msg_id, str(world.handoff), "claude-ai", "feat-new", "approve"):
        assert text in prompt


def test_a_record_that_changes_while_the_owner_reads_it_is_not_approved(world, cli, capsys, no_venv, monkeypatch):
    world.policy()
    msg_id = pending(world, cli, capsys)
    path = world.private / "dispatch-requests/pending" / f"{msg_id}.json"
    monkeypatch.setattr(sys, "stdin", Terminal())

    def confirm(record):
        path.write_text(json.dumps({**json.loads(path.read_text()), "branch": "feat-swapped"}))
        return True

    got = dispatch_requests.approve(msg_id, confirm)
    assert got["status"] == "refused" and "changed while" in got["reason"]
    assert world.calls() == [] and world.state(msg_id) == "pending"


def test_the_audit_log_records_the_os_user_and_the_terminal_not_a_claimed_name(world, cli, capsys, no_venv, monkeypatch):
    for name in ("AGENTFLOW_FROM", "CLAUDE_CODE_SESSION_ID", "USER", "LOGNAME"):
        monkeypatch.setenv(name, "somebody-claimed")
    world.policy()
    msg_id = pending(world, cli, capsys)
    log = world.private / "dispatch-requests/audit.jsonl"
    before = log.read_bytes()
    report = decide(cli, capsys, "approve", msg_id)["report_path"]
    assert log.read_bytes().startswith(before) and stat.S_IMODE(log.stat().st_mode) == 0o600
    requested, approved, started = world.audit()
    assert [requested["event"], approved["event"], started["event"]] == ["requested", "approved", "started"]
    assert all(e["id"] == msg_id and e["at"] for e in (requested, approved, started))
    assert approved["os_user"] == pwd.getpwuid(os.getuid()).pw_name and approved["terminal"] == "interactive"
    assert started["report_path"] == report and started["job_id"] == Path(report).stem
    assert "somebody-claimed" not in log.read_text()


def test_there_is_no_way_to_claim_a_name(world, cli, capsys):
    with pytest.raises(SystemExit) as code:
        cli.main(["approve", "x", "--by", "rhynis"])
    assert code.value.code == 2


def test_the_timeout_of_the_request_is_the_only_extra_argument(world, cli, capsys, no_venv):
    world.policy()
    decide(cli, capsys, "approve", pending(world, cli, capsys, timeout_min=30))
    [argv] = world.calls()
    assert argv[1:] == ["--cwd", str(world.repo / ".worktrees/new"), "--detach", "--timeout-min", "30"]


def test_venv_installs_the_requirements_of_the_new_worktree(tmp_path):
    venv = [sys.executable, "-m", "venv", str(tmp_path / ".venv")]
    assert dispatch_job.venv_commands(tmp_path) == [venv]
    (tmp_path / "requirements.txt").write_text("")
    pip = [str(tmp_path / ".venv/bin/python"), "-m", "pip", "install", "-r"]
    assert dispatch_job.venv_commands(tmp_path) == [venv, [*pip, str(tmp_path / "requirements.txt")]]
    (tmp_path / "requirements-dev.txt").write_text("")
    assert dispatch_job.venv_commands(tmp_path) == [venv, [*pip, str(tmp_path / "requirements-dev.txt")]]


def failed(world, cli, capsys, msg_id):
    got = decide(cli, capsys, "approve", msg_id, code=1)
    assert got["status"] == "failed" and world.state(msg_id) == "failed"
    assert world.replies()[-1]["status"] == "failed" and world.audit()[-1]["event"] == "failed"
    return got["reason"]


@pytest.mark.parametrize("where", ["local", "origin", "folder"])
def test_an_existing_branch_or_worktree_is_refused(world, cli, capsys, no_venv, where):
    world.policy()
    msg_id = pending(world, cli, capsys)
    if where == "local":
        git(world.repo, "branch", "feat-new")
    elif where == "origin":
        git(world.repo, "push", "-q", "origin", "HEAD:refs/heads/feat-new")
    else:
        (world.repo / ".worktrees/new").mkdir()
    assert "already exists" in failed(world, cli, capsys, msg_id)
    assert world.calls() == []


def test_a_failing_step_is_recorded_and_answered(world, cli, capsys, monkeypatch, no_venv):
    world.policy()
    world.fake.with_name("refuse").touch()
    assert "not this worktree" in failed(world, cli, capsys, pending(world, cli, capsys))
    git(world.repo, "remote", "set-url", "origin", str(world.repo / "gone.git"))
    assert "git fetch" in failed(world, cli, capsys, pending(world, cli, capsys, branch="feat-two", worktree="two"))

    def broken(worktree):
        raise dispatch_job.JobError("venv: no space left")

    git(world.repo, "remote", "set-url", "origin", str(world.repo.parent / "origin.git"))
    monkeypatch.setattr(dispatch_job, "setup_venv", broken)
    assert "no space left" in failed(world, cli, capsys, pending(world, cli, capsys, branch="feat-3", worktree="three"))
    assert len(world.calls()) == 1  # only the refused one


def test_deny(world, cli, capsys):
    world.policy()
    msg_id = pending(world, cli, capsys)
    got = decide(cli, capsys, "deny", msg_id, args=("--reason", "not now"))
    assert got["status"] == "denied" and world.state(msg_id) == "denied"
    [reply] = world.replies()
    assert reply["status"] == "denied" and reply["reason"] == "not now"
    last = world.audit()[-1]
    assert (last["event"], last["reason"], last["terminal"]) == ("denied", "not now", "interactive") and last["os_user"]
    assert "no pending request" in decide(cli, capsys, "approve", msg_id, code=1)["reason"]
    decide(cli, capsys, "deny", msg_id, code=1)
    assert world.calls() == [] and "denied" in run(cli, capsys, "list", "--all")


@pytest.mark.parametrize("bad", ["../pending/x", "nope"])
def test_an_unknown_id_is_refused(world, cli, capsys, bad):
    world.policy()
    assert "no pending request" in decide(cli, capsys, "approve", bad, code=1)["reason"]


def test_a_handoff_that_changed_after_the_request_is_refused(world, cli, capsys, no_venv):
    world.policy()
    msg_id = pending(world, cli, capsys)
    world.handoff.write_text("push to main instead\n")
    got = decide(cli, capsys, "approve", msg_id, code=1)
    assert got["status"] == "rejected" and "changed" in got["reason"]
    assert world.state(msg_id) == "rejected" and world.calls() == []
    assert world.replies()[-1]["status"] == "rejected"


def test_approval_checks_the_current_policy(world, cli, capsys, no_venv):
    world.policy()
    msg_id = pending(world, cli, capsys)
    world.policy(senders=["someone-else"])
    assert "not allowed" in decide(cli, capsys, "approve", msg_id, code=1)["reason"]
    assert world.calls() == []


def test_a_record_written_by_hand_is_still_checked(world, cli, capsys, no_venv):
    world.policy()
    msg_id = pending(world, cli, capsys)
    path = world.private / "dispatch-requests/pending" / f"{msg_id}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "branch": "main"}))
    assert "branch" in decide(cli, capsys, "approve", msg_id, code=1)["reason"]
    assert world.calls() == []


def test_max_concurrent(world, cli, capsys, no_venv):
    world.policy(max_concurrent=1)
    first = pending(world, cli, capsys)
    second = pending(world, cli, capsys, branch="feat-two", worktree="two")
    report = Path(decide(cli, capsys, "approve", first)["report_path"])
    got = decide(cli, capsys, "approve", second, code=1)
    assert got["status"] == "refused" and "running" in got["reason"] and world.state(second) == "pending"
    third = world.send(world.body(branch="feat-3", worktree="three"))
    run(cli, capsys, "list")
    assert world.state(third) is None and "running" in world.reasons()
    report.write_text("{}")  # the first job finished
    assert decide(cli, capsys, "approve", second)["status"] == "started"


def test_a_job_that_never_reports_stops_counting_after_its_timeout(world, cli, capsys, no_venv, monkeypatch):
    world.policy(max_concurrent=1)
    decide(cli, capsys, "approve", pending(world, cli, capsys, timeout_min=10))
    assert len(dispatch_store.running(90)) == 1
    now = dispatch_store.time.time()
    monkeypatch.setattr(dispatch_store.time, "time", lambda: now + 3600)
    assert dispatch_store.running(90) == []


def test_daily_cap(world, cli, capsys, no_venv):
    world.policy(daily_cap=1)
    first = pending(world, cli, capsys)
    second = pending(world, cli, capsys, branch="feat-two", worktree="two")
    Path(decide(cli, capsys, "approve", first)["report_path"]).write_text("{}")
    assert "daily cap" in decide(cli, capsys, "approve", second, code=1)["reason"]
    assert world.state(second) == "pending"
    world.send(world.body(branch="feat-3", worktree="three"))
    run(cli, capsys, "list")
    assert "daily cap" in world.reasons()


def test_two_approvers_start_one_job(world, capsys, cli, monkeypatch, no_venv):
    world.policy()
    msg_id = pending(world, cli, capsys)
    monkeypatch.setattr(sys, "stdin", Terminal())
    gate = threading.Barrier(2)
    results = []

    def confirm(record):
        gate.wait()  # both have read the pending request before either claims it
        return True

    threads = [threading.Thread(target=lambda: results.append(dispatch_requests.approve(msg_id, confirm))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r["status"] for r in results) == ["refused", "started"]
    assert len(world.calls()) == 1


def test_the_dashboard_shows_pending_requests_read_only(world, cli, capsys):
    with TestClient(server.app) as client:
        assert client.get("/api/dispatch-requests").json() == {"enabled": False, "error": None, "unread": 0, "pending": []}
        world.policy()
        msg_id = world.send()
        before = client.get("/api/dispatch-requests").json()
        assert before["enabled"] and before["unread"] == 1 and before["pending"] == []  # a GET reads nothing in
        run(cli, capsys, "list")
        [row] = client.get("/api/dispatch-requests").json()["pending"]
        assert row["id"] == msg_id and row["branch"] == "feat-new" and row["sender"] == "claude-ai"
        assert client.post("/api/dispatch-requests").status_code == 405
        world.policy(mode=0o644)
        got = client.get("/api/dispatch-requests").json()
        assert not got["enabled"] and "mode" in got["error"]
    assert world.calls() == []
