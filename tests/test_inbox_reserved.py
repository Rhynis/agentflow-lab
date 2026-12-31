"""<project>/dispatch takes requests for new jobs (#90): the hook, the channel and the bridge never hand it to a session."""

import io

import pytest
from bridge_fakes import card, load, pending

from agentflow import inbox, inbox_bridge, inbox_channel

REQUESTS = "proj/dispatch"
hook = load("inbox_hook", "inbox_hook_reserved")


def untouched():
    return inbox.counts(REQUESTS) == {"pending": 1, "delivered": 0, "rejected": 0}


@pytest.mark.parametrize("role", ["dispatch", "Dispatch", "DISPATCH"])
def test_the_hook_does_not_deliver_requests(git_repo, af_home, monkeypatch, role):
    monkeypatch.setenv("AGENTFLOW_ROLE", role)  # on a disk that ignores case, these name one folder
    inbox.send(REQUESTS, "start a job", sender="claude-ai")
    event = {"hook_event_name": "UserPromptSubmit", "session_id": "sess-h", "cwd": str(git_repo)}
    assert hook.run(event) is None and untouched()
    inbox.send("sess-h", "for you", sender="owner")  # the session still gets its own mail
    assert "for you" in hook.run(event)["hookSpecificOutput"]["additionalContext"] and untouched()


def test_the_channel_does_not_deliver_requests(af_home):
    inbox.send(REQUESTS, "start a job", sender="claude-ai")
    out = io.StringIO()
    channel = inbox_channel.InboxChannel(REQUESTS, "sess-c", out)
    assert channel.poll() == 0 and out.getvalue() == "" and untouched()
    inbox.send("sess-c", "for you", sender="owner")
    assert channel.poll() == 1 and "for you" in out.getvalue() and untouched()


def test_the_bridge_does_not_deliver_requests(af_home, listen):
    session = listen()
    card("sess-b", session.path, address=REQUESTS)
    inbox.send(REQUESTS, "start a job", sender="claude-ai")
    assert inbox_bridge.deliver(REQUESTS) == [] and inbox_bridge.deliver_all() == []
    assert session.messages() == [] and pending(REQUESTS) == 1 and untouched()


def test_only_the_dispatch_role_is_reserved(af_home):
    for address in ("proj/dispatcher", "dispatch/planner", "dispatch"):
        inbox.send(address, "hi", sender="owner")
        assert [m["body"] for m in inbox.claim_pending(address)] == ["hi"]
    inbox.send(REQUESTS, "start a job", sender="claude-ai")
    assert inbox.claim_pending(REQUESTS) == [] and untouched()
