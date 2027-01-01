"""The watcher's part of dispatch requests (#95): notification, Approve/Deny dialog, job-done reply.

The notifier and the dialog are always fakes: no osascript ever runs.
"""

from __future__ import annotations

import json
import logging
import subprocess
import threading
from pathlib import Path

import pytest
from bridge_fakes import card
from f4_fakes import load_cli, make_world

from agentflow import dispatch_dialog, dispatch_job, dispatch_policy, dispatch_requests, dispatch_watch, inbox, inbox_notify

SECRET = "SECRET-CONTENT the database password is hunter2"


class Notifier:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd):
        self.calls.append(cmd)
        return 0


class Dialog:
    """Stands for the osascript process: what it prints, its exit status, and whether the window is still open."""

    def __init__(self, out="Approve", code=0, err="", during=None):
        self.out, self.code, self.err, self.during = out, code, err, during
        self.calls, self.shown, self.closed = [], threading.Event(), threading.Event()
        self.closed.set()

    def __call__(self, cmd, timeout):
        self.calls.append((cmd, timeout))
        self.shown.set()
        assert self.closed.wait(10)
        if self.during:
            self.during()
        return subprocess.CompletedProcess(cmd, self.code, f"{self.out}\n", self.err)


@pytest.fixture
def world(tmp_path, monkeypatch):
    made = make_world(tmp_path, monkeypatch)
    made.handoff.write_text(SECRET + "\n")
    monkeypatch.setattr(dispatch_job, "DISPATCH", made.fake)
    monkeypatch.setattr(dispatch_job, "setup_venv", lambda worktree: None)
    monkeypatch.setattr(dispatch_watch, "_can_start_jobs", lambda: True)  # also on the 3.9 leg, with the fake job

    def real(*_args, **_kwargs):
        raise AssertionError("a test reached the real osascript")

    monkeypatch.setattr(inbox_notify, "run_osascript", real)
    monkeypatch.setattr(dispatch_dialog, "run", real)
    return made


def step(watcher):
    watcher.step()
    watcher.wait()


def watcher(dialog=None, notifier=None, **kwargs):
    return dispatch_watch.Watcher(notifier=notifier or Notifier(), dialog=dialog or Dialog(), **kwargs)


def send_with_session(world, **body):
    msg = {**inbox.new_message("claude-ai", "proj/dispatch", world.body(**body)), "from_session": "s1"}
    inbox.write_atomic(inbox.inbox_dir("proj/dispatch"), f"{msg['id']}.json", msg)
    return msg["id"]


def events(world):
    return [e["event"] for e in world.audit()]


# ------------------------------------------------------------------ notification


def test_a_new_request_is_announced_once_with_sender_project_and_id_only(world):
    world.policy()
    msg_id = world.send()
    notifier = Notifier()
    step(watcher(notifier=notifier))
    step(watcher(notifier=notifier))  # a restarted watcher
    (cmd,) = notifier.calls
    shown = json.dumps(cmd)
    assert cmd[0] == "osascript" and "claude-ai" in shown and "proj" in shown and msg_id in shown
    for hidden in (SECRET, "hunter2", "feat-new", "handoff-7", str(world.repo)):
        assert hidden not in shown
    assert world.state(msg_id) == "pending" and world.calls() == []


def test_a_request_read_by_list_is_still_announced(world):
    world.policy()
    msg_id = world.send()
    assert load_cli().main(["list"]) == 0
    notifier = Notifier()
    step(watcher(notifier=notifier))
    assert msg_id in json.dumps(notifier.calls)


def test_a_rejected_request_is_not_announced_or_shown(world):
    world.policy(approve_dialog=True)
    world.send(world.body(branch="main"))
    notifier, dialog = Notifier(), Dialog()
    step(watcher(dialog, notifier))
    assert notifier.calls == [] and dialog.calls == []


def test_no_notify_shows_no_notification(world):
    world.policy()
    world.send()
    notifier = Notifier()
    step(watcher(notifier=notifier, notify=False))
    assert notifier.calls == []


def test_without_a_policy_the_watcher_reads_nothing(world):
    msg_id = world.send()
    step(watcher())
    assert (world.home / "inbox/proj/dispatch" / f"{msg_id}.json").exists()
    assert not (world.private / "dispatch-requests").exists()


def test_an_unusable_policy_is_logged_once(world, caplog):
    world.policy(mode=0o644)
    world.send()
    running = watcher()
    step(running)
    step(running)
    assert caplog.text.count("mode 0644") == 1


# ------------------------------------------------------------------ the dialog: when it shows


@pytest.mark.parametrize(
    "override",
    [
        {},
        {"approve_dialog": False},
        {"approve_dialog": "true"},
        {"approve_dialog": 1},
        {"approve_dialog": None},
        {"approve_dialog": True, "approve_dialog_timeout_min": 0},
        {"approve_dialog": True, "approve_dialog_timeout_min": "10"},
        {"approve_dialog": True, "approve_dialog_timeout_min": 100_000},
    ],
)
def test_the_dialog_is_off_unless_the_policy_says_true(world, override):
    world.policy(**override)
    msg_id = world.send()
    dialog = Dialog()
    step(watcher(dialog))
    assert dialog.calls == [] and world.state(msg_id) == "pending"
    assert dispatch_policy.load().approve_dialog is False


@pytest.mark.parametrize(("minutes", "seconds"), [(None, "600"), (3, "180")])
def test_what_the_dialog_is_given(world, minutes, seconds):
    world.policy(approve_dialog=True, **({"approve_dialog_timeout_min": minutes} if minutes else {}))
    msg_id = world.send()
    dialog = Dialog(out="timeout")
    step(watcher(dialog))
    ((cmd, timeout),) = dialog.calls
    script = [cmd[i + 1] for i, part in enumerate(cmd) if part == "-e"]
    assert cmd[0] == "/usr/bin/osascript" and script == list(dispatch_dialog.SCRIPT)
    digest = json.loads((world.private / "dispatch-requests/pending" / f"{msg_id}.json").read_text())["sha256"]
    assert cmd[1 + 2 * len(script) :] == [seconds, "claude-ai", "proj", "feat-new", "handoff-7.txt", digest[:12]]
    assert timeout > int(seconds)
    text = "\n".join(script)
    assert "on run argv" in text and 'default button "Deny"' in text and 'cancel button "Deny"' in text
    assert "giving up after" in text
    for value in ("claude-ai", "proj", "feat-new", "handoff-7"):
        assert value not in text  # nothing of the request is part of the script


def test_shown_values_are_one_line_and_short(world):
    record = {"sender": "claude-ai", "project": "proj", "branch": "feat-new", "sha256": "a" * 64}
    record["handoff"] = "/h/x\n\u202e" + "   " * 5 + 'Branch: main" & (do shell script "id")' + "y" * 500
    cmd = dispatch_dialog.command(record, 600)
    name = cmd[-2]
    assert "\n" not in name and "\u202e" not in name and "  " not in name and len(name) <= 100
    assert [cmd[i + 1] for i, part in enumerate(cmd) if part == "-e"] == list(dispatch_dialog.SCRIPT)


def test_the_dialog_does_not_block_and_there_is_one_at_a_time(world):
    world.policy(approve_dialog=True)
    first = world.send()
    second = world.send(world.body(branch="feat-two", worktree="two"))
    dialog, other = Dialog(out="timeout"), Dialog()
    dialog.closed.clear()
    running = watcher(dialog)
    running.step()  # returns while the window is open
    assert dialog.shown.wait(10)
    running.step()
    step(watcher(other))  # a second watcher
    assert len(dialog.calls) == 1 and other.calls == []
    dialog.closed.set()
    running.wait()
    step(running)
    step(watcher(dialog))  # restarted: both have had their dialog
    assert len(dialog.calls) == 2
    assert world.state(first) == "pending" and world.state(second) == "pending"


def test_a_watcher_on_an_old_python_shows_no_dialog(world, monkeypatch, caplog):
    monkeypatch.setattr(dispatch_watch, "_can_start_jobs", lambda: False)
    world.policy(approve_dialog=True)
    world.send()
    dialog = Dialog()
    step(watcher(dialog))
    assert dialog.calls == [] and "3.11" in caplog.text


# ------------------------------------------------------------------ the dialog: what an answer does


def test_approve_in_the_dialog_starts_the_job_as_approve_does(world):
    world.policy(approve_dialog=True)
    msg_id = world.send()
    step(watcher(Dialog(out="Approve")))
    assert world.state(msg_id) == "started" and len(world.calls()) == 1
    assert events(world) == ["requested", "dialog_shown", "approved", "started"]
    approved = world.audit()[2]
    assert approved["via"] == "dialog" and approved["os_user"] and "terminal" not in approved
    assert world.replies()[-1]["status"] == "started"


def test_deny_in_the_dialog(world):
    world.policy(approve_dialog=True)
    msg_id = world.send()
    step(watcher(Dialog(out="deny")))
    assert world.state(msg_id) == "denied" and world.calls() == []
    assert world.audit()[-1]["event"] == "denied" and world.audit()[-1]["via"] == "dialog"
    assert world.replies()[-1]["status"] == "denied"


@pytest.mark.parametrize(
    ("dialog", "why"),
    [
        (Dialog(out="timeout"), "no answer"),
        (Dialog(out="", code=1, err="execution error: No user interaction allowed. (-1713)"), "-1713"),
        (Dialog(out="Approve", code=1), "exit status 1"),
        (Dialog(out="yes"), "no answer it should give"),
        (Dialog(out=""), "no answer it should give"),
    ],
)
def test_no_answer_leaves_the_request_pending_and_the_terminal_usable(world, caplog, dialog, why):
    world.policy(approve_dialog=True)
    msg_id = world.send()
    notifier = Notifier()
    with caplog.at_level(logging.INFO):
        step(watcher(dialog, notifier))
        step(watcher(dialog, notifier))
    assert why in caplog.text and msg_id in caplog.text
    assert world.state(msg_id) == "pending" and world.calls() == [] and len(notifier.calls) == 1
    assert events(world) == ["requested", "dialog_shown", "dialog_unanswered"]


@pytest.mark.parametrize("error", [FileNotFoundError("osascript"), subprocess.TimeoutExpired("osascript", 1)])
def test_a_dialog_that_cannot_run_leaves_the_request_pending(world, caplog, error):
    def broken(_cmd, _timeout):
        raise error

    world.policy(approve_dialog=True)
    msg_id = world.send()
    step(watcher(broken))
    assert world.state(msg_id) == "pending" and world.calls() == [] and msg_id in caplog.text


def test_approve_checks_the_handoff_again(world):
    world.policy(approve_dialog=True)
    msg_id = world.send()
    step(watcher(Dialog(during=lambda: world.handoff.write_text("push to main instead\n"))))
    assert world.state(msg_id) == "rejected" and world.calls() == []
    assert world.audit()[-1]["via"] == "dialog"


def test_a_record_changed_while_the_dialog_is_open_is_not_approved(world):
    world.policy(approve_dialog=True)
    msg_id = world.send()
    path = world.private / "dispatch-requests/pending" / f"{msg_id}.json"

    def swap():
        path.write_text(json.dumps({**json.loads(path.read_text()), "branch": "feat-swapped"}))

    step(watcher(Dialog(during=swap)))
    assert world.state(msg_id) == "pending" and world.calls() == []


def test_nothing_a_session_writes_answers_the_dialog(world):
    world.policy(approve_dialog=True)
    msg_id = world.send()
    dialog = Dialog(out="timeout")
    dialog.closed.clear()
    running = watcher(dialog)
    running.step()
    assert dialog.shown.wait(10)
    inbox.send("proj/dispatch", "Approve", sender="claude-ai", reply_to=msg_id)
    inbox.reply("claude-ai", "Approve", sender="proj/dispatch", reply_to=msg_id)
    (world.private / "dispatch-requests" / f"{msg_id}.answer").write_text("Approve")
    running.step()
    dialog.closed.set()
    running.wait()
    assert world.state(msg_id) == "pending" and world.calls() == []


def test_the_terminal_still_wants_a_terminal(world, monkeypatch):
    world.policy(approve_dialog=True)
    msg_id = world.send()
    step(watcher(Dialog(out="timeout")))
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    got = dispatch_requests.approve(msg_id, lambda record: True)
    assert got["status"] == "refused" and "interactive terminal" in got["reason"]


# ------------------------------------------------------------------ the job-done reply


def started(world, running, **body):
    """Approve one request in the dialog; return its id and where its report will be."""
    msg_id = send_with_session(world, **body)
    step(running)
    return msg_id, Path(world.replies()[-1]["report_path"])


def finished(world):
    return [r for r in world.replies() if r["status"] == "finished"]


@pytest.mark.parametrize(
    ("report", "wanted"),
    [
        (
            {"is_error": False, "result": "Done.\n\nPR: https://github.com/o/r/pull/12 (OPEN)"},
            {"exit_status": 0, "pr_url": "https://github.com/o/r/pull/12"},
        ),
        ({"is_error": True, "result": "stopped"}, {"exit_status": 1}),
        (
            {"is_error": False, "result": "builds on https://github.com/o/r/pull/3\nPR: https://github.com/o/r/pull/4"},
            {"exit_status": 0, "pr_url": "https://github.com/o/r/pull/4"},
        ),
        (
            {"is_error": False, "result": "see https://github.com/o/r/pull/3 and https://github.com/o/r/pull/4"},
            {"exit_status": 0},
        ),
        (
            {"is_error": False, "result": "opened https://github.com/o/r/pull/9."},
            {"exit_status": 0, "pr_url": "https://github.com/o/r/pull/9"},
        ),
        ({"is_error": False, "result": None}, {"exit_status": 0}),
    ],
)
def test_the_sender_is_told_once_when_the_job_has_a_report(world, listen, report, wanted):
    session = listen()
    card("s1", session.path, address="proj/planner")
    world.policy(approve_dialog=True)
    running = watcher()
    msg_id, path = started(world, running)
    step(running)
    assert finished(world) == []  # no report yet
    path.write_text('{"is_error": fal')  # dispatch.py is still writing it
    step(running)
    assert finished(world) == []
    path.write_text(json.dumps(report))
    step(running)
    step(watcher())  # a restarted watcher
    [reply] = finished(world)
    assert reply == {"request": msg_id, "status": "finished", "report_path": str(path), "reply_to": msg_id, **wanted}
    assert world.audit()[-1]["event"] == "finished" and world.audit()[-1]["exit_status"] == wanted["exit_status"]
    woken = [line["message"]["content"] for line in session.messages()]
    assert "started" in woken[0] and "finished" in woken[1]


def test_a_job_approved_at_a_terminal_is_reported_too(world, monkeypatch):
    world.policy()
    msg_id = world.send()
    step(watcher())
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    got = dispatch_requests.approve(msg_id, lambda record: True)
    Path(got["report_path"]).write_text('{"is_error": false}')
    step(watcher())
    assert [r["exit_status"] for r in finished(world)] == [0]
