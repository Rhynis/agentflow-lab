import importlib.util
import io
import json
import subprocess
import sys
import time
from pathlib import Path

from agentflow import inbox

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


send = load("agent_send")
hook = load("inbox_hook")


# ------------------------------------------------------------------ scripts/agent_send.py
def test_send_from_argument_and_stdin(af_home, capsys):
    assert send.main(["--to", "qiki/planner", "first"]) == 0
    assert "Sent: inbox/qiki/planner/" in capsys.readouterr().out
    assert send.main(["--to", "qiki/planner", "--from", "claude-ai"], stdin=io.StringIO("second\n")) == 0
    msgs = inbox.claim_pending("qiki/planner")
    assert [(m["from"], m["body"]) for m in msgs] == [("owner", "first"), ("claude-ai", "second\n")]


def test_send_refuses_bad_input(af_home, capsys):
    assert send.main(["first"]) == 2
    assert send.main(["--to", "qiki/planner"], stdin=io.StringIO("  ")) == 2
    assert send.main(["--to", "../etc", "x"]) == 2
    assert send.main(["--to", "qiki/planner", "--from", "a/b/c", "x"]) == 2
    err = capsys.readouterr().err
    assert "--to or --read-outbox is required" in err and "empty message" in err and "bad address" in err


def test_reply_goes_to_the_outbox_and_read_outbox_prints_it(af_home, capsys):
    assert send.main(["--read-outbox", "owner"]) == 0
    assert "No replies for owner." in capsys.readouterr().out
    assert send.main(["--to", "owner", "--from", "agentflow-lab/planner", "--reply-to", "m1", "pong"]) == 0
    assert "Replied: outbox/owner/" in capsys.readouterr().out
    assert send.main(["--read-outbox", "agentflow-lab/planner"]) == 0
    assert capsys.readouterr().out.rstrip().endswith("pong")


def test_cli_runs_as_a_plain_script(af_home):
    run = subprocess.run(
        [sys.executable, str(SCRIPTS / "agent_send.py"), "--to", "agentflow-lab/planner", "hi"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    assert inbox.counts("agentflow-lab/planner")["pending"] == 1


# ------------------------------------------------------------------ scripts/inbox_hook.py
def hook_input(event, cwd, **extra):
    return {"hook_event_name": event, "session_id": "sess-h", "cwd": str(cwd), **extra}


def test_prompt_hook_adds_pending_messages_as_context(git_repo, af_home):
    inbox.send("proj/implementer", "rebase on main", sender="proj/planner")
    inbox.send("sess-h", "and this", sender="owner")
    out = hook.run(hook_input("UserPromptSubmit", git_repo / ".worktrees" / "i37", prompt="go"))
    ctx = out["hookSpecificOutput"]
    assert ctx["hookEventName"] == "UserPromptSubmit"
    assert "rebase on main" in ctx["additionalContext"] and "and this" in ctx["additionalContext"]
    assert inbox.PREAMBLE in ctx["additionalContext"] and "--reply-to <msg_id>" in ctx["additionalContext"]
    assert inbox.counts("proj/implementer") == {"pending": 0, "delivered": 1, "rejected": 0}
    assert hook.run(hook_input("UserPromptSubmit", git_repo)) is None  # delivered once
    assert json.loads((af_home / "sessions/sess-h.json").read_text())["via"] == "hook"


def test_stop_hook_blocks_once_and_never_loops(git_repo, af_home):
    assert hook.run(hook_input("Stop", git_repo)) is None
    inbox.send("proj/implementer", "one more thing", sender="owner")
    assert hook.run(hook_input("Stop", git_repo, stop_hook_active=True)) is None
    assert inbox.counts("proj/implementer")["pending"] == 1
    out = hook.run(hook_input("Stop", git_repo))
    assert out["decision"] == "block" and "one more thing" in out["reason"]
    assert hook.run(hook_input("Notification", git_repo)) is None


def test_hook_main_prints_json_only_when_needed(git_repo, af_home):
    out = io.StringIO()
    assert hook.main(io.StringIO("{oops"), out) == 0
    assert hook.main(io.StringIO("[]"), out) == 0
    assert hook.main(io.StringIO(json.dumps(hook_input("UserPromptSubmit", git_repo))), out) == 0
    assert out.getvalue() == ""
    inbox.send("proj/implementer", "x", sender="owner")
    assert hook.main(io.StringIO(json.dumps(hook_input("UserPromptSubmit", git_repo))), out) == 0
    assert json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"]


def test_installed_hook_command_is_fast_and_silent_on_an_empty_inbox(git_repo, af_home):
    hooks = load("install_hooks")
    data = json.dumps(hook_input("UserPromptSubmit", git_repo))
    t0 = time.monotonic()
    run = subprocess.run(["sh", "-c", hooks.inbox_command()], input=data, capture_output=True, text=True, check=False)
    elapsed = time.monotonic() - t0
    assert run.returncode == 0 and run.stdout == ""
    assert elapsed < 2.0  # the hook timeout is 5 s
    inbox.send("proj/implementer", "ping", sender="owner")
    run = subprocess.run(["sh", "-c", hooks.inbox_command()], input=data, capture_output=True, text=True, check=False)
    assert json.loads(run.stdout)["hookSpecificOutput"]["additionalContext"].endswith("ping\n</inbox-message>")
