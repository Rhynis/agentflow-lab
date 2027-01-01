"""The owner notification (agentflow/inbox_notify.py), always with a fake runner: nothing is ever shown."""

import json
import logging
import threading

import pytest
from bridge_fakes import allow, load

from agentflow import inbox, inbox_bridge, inbox_notify

cli = load("inbox_bridge", "inbox_bridge_notify_cli")
BODY = "SECRET-BODY the database password is hunter2"


class Runner:
    def __init__(self, code=0):
        self.calls, self.code = [], code

    def __call__(self, cmd):
        self.calls.append(cmd)
        return self.code


@pytest.fixture
def run(af_home, monkeypatch):
    """A fake runner that is also the default one, so no test can reach the real osascript."""
    fake = Runner()
    monkeypatch.setattr(inbox_notify, "run_osascript", fake)
    return fake


def test_notifies_once_per_message_and_never_with_the_body(run):
    msg = inbox.send("claude-ai", BODY, sender="proj/planner")
    reply = inbox.reply("claude-ai", "in the outbox later", sender="proj/reviewer", reply_to="m")
    assert inbox_notify.notify_new(runner=run) == [msg.stem]  # an outbox reply from before the first run is history
    later = inbox.reply("claude-ai", BODY, sender="proj/reviewer", reply_to="m")
    assert inbox_notify.notify_new(runner=run) == [later.stem]
    assert inbox_notify.notify_new(runner=run) == []
    assert len(run.calls) == 2 and reply.exists()
    shown = json.dumps(run.calls)
    assert "SECRET-BODY" not in shown and "hunter2" not in shown
    first, second = run.calls
    assert first[0] == "osascript" and "proj/planner" in " ".join(first) and msg.stem in " ".join(first)
    assert "New message for claude-ai" in first and "Reply for claude-ai" in second


def test_the_message_is_passed_as_an_argument_not_as_script_text(run):
    inbox_notify.notify_new(runner=run)
    path = inbox.send("claude-ai", "x", sender="owner")
    data = json.loads(path.read_text())
    data["id"] = 'x" & (do shell script "id") & "' + "y" * 500
    path.write_text(json.dumps(data))
    inbox_notify.notify_new(runner=run)
    (cmd,) = run.calls
    script = [cmd[i + 1] for i, part in enumerate(cmd) if part == "-e"]
    assert script == list(inbox_notify.SCRIPT)
    assert '"' not in cmd[len(script) * 2 + 1] and len(cmd[len(script) * 2 + 1]) < 200


def test_history_is_silent_on_the_first_run_and_pending_is_not(run):
    inbox.send("claude-ai", "read long ago", sender="owner")
    inbox.claim_pending("claude-ai")
    inbox.reply("claude-ai", "old reply", sender="proj/planner", reply_to="m")
    waiting = inbox.send("claude-ai", "still unread", sender="owner")
    assert inbox_notify.notify_new(runner=run) == [waiting.stem]


def test_a_message_claimed_before_the_pass_still_notifies_and_a_moved_one_does_not_twice(run):
    assert inbox_notify.notify_new(runner=run) == []
    fast = inbox.send("claude-ai", "claimed at once", sender="owner")
    inbox.claim_pending("claude-ai")
    seen = inbox.send("claude-ai", "seen pending", sender="owner")
    assert inbox_notify.notify_new(runner=run) == [seen.stem, fast.stem]
    inbox.claim_pending("claude-ai")
    assert inbox_notify.notify_new(runner=run) == []  # also after a restart of the watcher: the state is on disk


def test_every_claude_ai_address_on_the_list_is_watched(run):
    allow("claude-ai", "build-foundation/rules-chat")
    inbox.send("claude-ai", "a", sender="owner")
    inbox.send("build-foundation/rules-chat", "b", sender="owner")
    assert len(inbox_notify.notify_new(runner=run)) == 2
    assert [c[-1] for c in run.calls] == ["New message for claude-ai", "New message for build-foundation/rules-chat"]


def test_only_the_listed_addresses(run):
    inbox.send("proj/planner", "not listed", sender="owner")
    assert inbox_notify.notify_new(runner=run) == []
    assert len(inbox_notify.notify_new(("claude-ai", "proj/planner"), runner=run)) == 1
    assert "New message for proj/planner" in run.calls[0]


def test_a_refused_file_is_not_announced_and_not_moved(run):
    path = inbox.send("claude-ai", BODY, sender="owner")
    path.chmod(0o666)
    assert inbox_notify.notify_new(runner=run) == [] and run.calls == []
    assert path.exists() and not (path.parent / "rejected").exists()  # the readers judge it, not the notifier


@pytest.mark.parametrize("runner", [Runner(code=1), None])
def test_a_failing_runner_is_logged_and_not_retried(af_home, caplog, runner):
    def missing(_cmd):
        raise FileNotFoundError("osascript")

    path = inbox.send("claude-ai", BODY, sender="owner")
    with caplog.at_level(logging.WARNING):
        inbox_notify.notify_new(runner=runner or missing)
    assert path.stem in caplog.text and "SECRET-BODY" not in caplog.text
    assert inbox_notify.notify_new(runner=runner or missing) == []


def test_run_osascript_returns_the_exit_status(monkeypatch):
    class Done:
        returncode = 3

    seen = []
    monkeypatch.setattr(inbox_notify.subprocess, "run", lambda cmd, **kw: seen.append((cmd, kw)) or Done())
    assert inbox_notify.run_osascript(["osascript", "-e", "x"]) == 3
    assert seen[0][1]["timeout"] == inbox_notify.TIMEOUT_S


# ------------------------------------------------------------------ scripts/inbox_bridge.py --watch
def test_watch_runs_the_extra_step_and_survives_its_failure(af_home, caplog):
    stop = threading.Event()
    calls = []

    def step():
        calls.append(1)
        if len(calls) == 2:
            stop.set()
        raise OSError("boom")

    inbox_bridge.watch(stop, 0.01, step)
    assert len(calls) == 2 and "inbox notify pass failed" in caplog.text


@pytest.mark.parametrize(
    ("flags", "expected"),
    [([], 2), (["--notify", "proj/planner"], 3), (["--notify", "claude-ai", "--notify", "proj/planner"], 3)],
)
def test_cli_watch_notifies_the_list_and_the_extra_addresses(run, monkeypatch, flags, expected):
    allow("claude-ai", "build-foundation/rules-chat")
    inbox.send("claude-ai", "a", sender="owner")
    inbox.send("build-foundation/rules-chat", "b", sender="owner")
    inbox.send("proj/planner", "c", sender="owner")
    monkeypatch.setattr(inbox_bridge, "watch", lambda _stop, _interval, each_pass=None: each_pass())
    assert cli.main(["--watch", *flags]) == 0
    assert len(run.calls) == expected


def test_cli_no_notify_and_bad_address(run, monkeypatch):
    inbox.send("claude-ai", "a", sender="owner")
    monkeypatch.setattr(inbox_bridge, "watch", lambda _stop, _interval, each_pass=None: each_pass())
    assert cli.main(["--watch", "--no-notify"]) == 0 and run.calls == []
    with pytest.raises(SystemExit):
        cli.main(["--watch", "--notify", "../etc"])


def test_cli_refuses_an_unusable_list_unless_notifications_are_off(run, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(inbox_bridge, "watch", lambda _stop, _interval, each_pass=None: seen.append(each_pass))
    allow("owner")
    assert cli.main(["--watch"]) == 2 and seen == []
    assert "claude_ai.json" in capsys.readouterr().err
    assert cli.main(["--watch", "--no-notify"]) == 0 and len(seen) == 1
