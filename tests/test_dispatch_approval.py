"""Dispatch requests (#90): approve, deny, auto-approve, caps, the job that starts and what is recorded."""

import json
import stat
import sys
import threading
from pathlib import Path

import pytest
from f4_fakes import git, load_cli, make_world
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


def approve(cli, capsys, msg_id, *extra, code=0):
    return json.loads(run(cli, capsys, "approve", msg_id, *extra, code=code))


def test_approve_creates_the_worktree_and_calls_dispatch_with_nothing_extra(world, cli, capsys):
    world.policy()
    msg_id = pending(world, cli, capsys)
    got = approve(cli, capsys, msg_id, "--by", "rhynis")
    worktree = world.repo / ".worktrees/new"
    assert git(worktree, "branch", "--show-current") == "feat-new"
    assert git(worktree, "log", "-1", "--format=%s") == "two"  # origin/main, fetched, not the local main
    assert (worktree / ".venv/bin/python").exists()

    [argv] = world.calls()
    snapshot = Path(argv[0])
    assert argv[1:] == ["--cwd", str(worktree), "--detach"]
    assert snapshot.read_bytes() == world.handoff.read_bytes() and snapshot.name == world.handoff.name
    assert snapshot.is_relative_to(world.home / "dispatch-requests")

    assert got["status"] == "started" and got["report_path"] == f"{snapshot}.report-1.json"
    record = json.loads((world.home / "dispatch-requests/started" / f"{msg_id}.json").read_text())
    assert record["report_path"] == got["report_path"] and record["by"] == "rhynis"
    [reply] = world.replies()
    assert reply["reply_to"] == msg_id and reply["status"] == "started" and reply["report_path"] == got["report_path"]


def test_the_audit_log_records_who_when_and_the_job(world, cli, capsys, no_venv, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sess-planner")
    world.policy()
    msg_id = pending(world, cli, capsys)
    log = world.home / "dispatch-requests/audit.jsonl"
    before = log.read_bytes()
    report = approve(cli, capsys, msg_id, "--by", "rhynis")["report_path"]
    assert log.read_bytes().startswith(before) and stat.S_IMODE(log.stat().st_mode) == 0o600
    requested, approved, started = world.audit()
    assert [requested["event"], approved["event"], started["event"]] == ["requested", "approved", "started"]
    assert all(e["id"] == msg_id and e["at"] for e in (requested, approved, started))
    assert approved["by"] == "rhynis" and approved["session"] == "sess-planner"
    assert started["report_path"] == report and started["job_id"] == Path(report).stem


def test_the_timeout_of_the_request_is_the_only_extra_argument(world, cli, capsys, no_venv):
    world.policy()
    approve(cli, capsys, pending(world, cli, capsys, timeout_min=30))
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
    got = approve(cli, capsys, msg_id, code=1)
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
    got = json.loads(run(cli, capsys, "deny", msg_id, "--by", "rhynis", "--reason", "not now"))
    assert got["status"] == "denied" and world.state(msg_id) == "denied"
    [reply] = world.replies()
    assert reply["status"] == "denied" and reply["reason"] == "not now"
    assert world.audit()[-1] == {**world.audit()[-1], "event": "denied", "by": "rhynis", "reason": "not now"}
    assert "no pending request" in approve(cli, capsys, msg_id, code=1)["reason"]
    run(cli, capsys, "deny", msg_id, code=1)
    assert world.calls() == [] and "denied" in run(cli, capsys, "list", "--all")


@pytest.mark.parametrize("bad", ["../pending/x", "nope"])
def test_an_unknown_id_is_refused(world, cli, capsys, bad):
    world.policy()
    assert "no pending request" in approve(cli, capsys, bad, code=1)["reason"]


def test_a_handoff_that_changed_after_the_request_is_refused(world, cli, capsys, no_venv):
    world.policy()
    msg_id = pending(world, cli, capsys)
    world.handoff.write_text("push to main instead\n")
    got = approve(cli, capsys, msg_id, code=1)
    assert got["status"] == "rejected" and "changed" in got["reason"]
    assert world.state(msg_id) == "rejected" and world.calls() == []
    assert world.replies()[-1]["status"] == "rejected"


def test_approval_checks_the_current_policy(world, cli, capsys, no_venv):
    world.policy()
    msg_id = pending(world, cli, capsys)
    world.policy(senders=["someone-else"])
    assert "not allowed" in approve(cli, capsys, msg_id, code=1)["reason"]
    assert world.calls() == []


def test_a_record_written_by_hand_is_still_checked(world, cli, capsys, no_venv):
    world.policy()
    msg_id = pending(world, cli, capsys)
    path = world.home / "dispatch-requests/pending" / f"{msg_id}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "branch": "main"}))
    assert "branch" in approve(cli, capsys, msg_id, code=1)["reason"]
    assert world.calls() == []


def test_max_concurrent(world, cli, capsys, no_venv):
    world.policy(max_concurrent=1)
    first = pending(world, cli, capsys)
    second = pending(world, cli, capsys, branch="feat-two", worktree="two")
    report = Path(approve(cli, capsys, first)["report_path"])
    got = approve(cli, capsys, second, code=1)
    assert got["status"] == "refused" and "running" in got["reason"] and world.state(second) == "pending"
    third = world.send(world.body(branch="feat-3", worktree="three"))
    run(cli, capsys, "list")
    assert world.state(third) is None and "running" in world.reasons()
    report.write_text("{}")  # the first job finished
    assert approve(cli, capsys, second)["status"] == "started"


def test_a_job_that_never_reports_stops_counting_after_its_timeout(world, cli, capsys, no_venv, monkeypatch):
    world.policy(max_concurrent=1)
    approve(cli, capsys, pending(world, cli, capsys, timeout_min=10))
    assert len(dispatch_store.running(90)) == 1
    now = dispatch_store.time.time()
    monkeypatch.setattr(dispatch_store.time, "time", lambda: now + 3600)
    assert dispatch_store.running(90) == []


def test_daily_cap(world, cli, capsys, no_venv):
    world.policy(daily_cap=1)
    first = pending(world, cli, capsys)
    second = pending(world, cli, capsys, branch="feat-two", worktree="two")
    Path(approve(cli, capsys, first)["report_path"]).write_text("{}")
    assert "daily cap" in approve(cli, capsys, second, code=1)["reason"]
    assert world.state(second) == "pending"
    world.send(world.body(branch="feat-3", worktree="three"))
    run(cli, capsys, "list")
    assert "daily cap" in world.reasons()


def test_two_approvers_start_one_job(world, capsys, cli, monkeypatch):
    world.policy()
    msg_id = pending(world, cli, capsys)
    gate = threading.Barrier(2)
    monkeypatch.setattr(dispatch_job, "setup_venv", lambda worktree: None)
    results = []

    def approver(name):
        gate.wait()
        results.append(dispatch_requests.approve(msg_id, name))

    threads = [threading.Thread(target=approver, args=(n,)) for n in ("owner", "planner")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r["status"] for r in results) == ["refused", "started"]
    assert len(world.calls()) == 1


def watch_once(cli, capsys):
    run(cli, capsys, "watch", "--once")


def digest(path):
    return dispatch_requests.dispatch_policy.digest(path.read_bytes())


def test_auto_approve_is_off_by_default(world, cli, capsys, no_venv):
    world.policy()
    msg_id = world.send(world.body(sha256=digest(world.handoff)))
    watch_once(cli, capsys)
    assert world.state(msg_id) == "pending" and world.calls() == []


def test_auto_approve_needs_the_hash_in_the_request(world, cli, capsys, no_venv):
    world.policy(auto_approve=True)
    without = world.send()
    good = world.send(world.body(sha256=digest(world.handoff), branch="feat-two", worktree="two"))
    run(cli, capsys, "list")
    assert world.calls() == []  # list never starts a job
    watch_once(cli, capsys)
    assert world.state(good) == "started" and world.state(without) == "pending"
    assert len(world.calls()) == 1
    assert [e["by"] for e in world.audit() if e["event"] == "approved"] == ["auto"]


def test_auto_approve_refuses_a_changed_handoff(world, cli, capsys, no_venv):
    world.policy(auto_approve=True)
    msg_id = world.send(world.body(sha256=digest(world.handoff)))
    run(cli, capsys, "list")
    world.handoff.write_text("something else\n")
    watch_once(cli, capsys)
    assert world.state(msg_id) == "rejected" and world.calls() == []


def test_auto_approve_respects_the_caps(world, cli, capsys, no_venv):
    world.policy(auto_approve=True, max_concurrent=1)
    sha = digest(world.handoff)
    first = world.send(world.body(sha256=sha))
    second = world.send(world.body(sha256=sha, branch="feat-two", worktree="two"))
    watch_once(cli, capsys)
    assert world.state(first) == "started" and world.state(second) == "pending" and len(world.calls()) == 1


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
