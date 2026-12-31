"""A reply wakes the session that sent the message (#98): from_session, and the push through the socket bridge.

Fake sockets only (tests/bridge_fakes.py); the send and reply paths are the real CLI and the two MCP servers.
"""

import io
import json
import logging
import socket

import pytest
from bridge_fakes import ADDRESS, card, load

from agentflow import desktop_inbox_mcp, inbox, inbox_channel, session_card

send = load("agent_send", "agent_send_wake")
CHAT = "claude-ai"


def sent(to=CHAT, sender=ADDRESS, body="question"):
    """Send with agent_send.py; return the message as stored."""
    assert send.main(["--to", to, "--from", sender, body]) == 0
    (path,) = inbox.inbox_dir(to).glob("*.json")
    return json.loads(path.read_text())


def message(from_session, to=CHAT, sender=ADDRESS, body="question"):
    """Drop a message that records a sending session."""
    msg = {**inbox.new_message(sender, to, body), "from_session": from_session}
    inbox.write_atomic(inbox.inbox_dir(to), f"{msg['id']}.json", msg)
    return msg


def tool(name, **arguments):
    server = desktop_inbox_mcp.DesktopMailbox(io.StringIO())
    res = server.call_tool({"name": name, "arguments": {"from": CHAT, **arguments}})
    assert not res.get("isError", False), res["content"][0]["text"]
    return res["content"][0]["text"]


def contents(session):
    return [line["message"]["content"] for line in session.messages()]


def outbox(address=ADDRESS):
    return [m["body"] for m in inbox.read_outbox(address) if m["to"] == address]


# ------------------------------------------------------------------ recording the sender's session
def test_agent_send_records_the_session_id_claude_code_sets(af_home, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sess-planner")
    assert sent()["from_session"] == "sess-planner"


def test_without_the_id_the_card_of_the_messaging_socket_names_the_session(af_home, monkeypatch, listen):
    session = listen()
    card("older", session.path, ago=5)
    card("s1", session.path)
    monkeypatch.setenv("CLAUDE_CODE_MESSAGING_SOCKET", str(session.path))
    assert sent()["from_session"] == "s1"


@pytest.mark.parametrize("value", [None, "", "../x", "a/b"])
def test_an_unknown_session_is_not_recorded(af_home, monkeypatch, value):
    if value is not None:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", value)
    monkeypatch.setenv("CLAUDE_CODE_MESSAGING_SOCKET", "/nowhere/cc-socks/1.sock")
    assert "from_session" not in sent()


def test_inbox_send_records_it_too(af_home, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sess-mcp")
    tool("inbox_send", to="proj/planner", text="hi")
    (msg,) = inbox.claim_pending("proj/planner")
    assert msg["from_session"] == "sess-mcp"


@pytest.mark.parametrize("bad", [7, "a/b", "../x", "rejected"])
def test_a_bad_from_session_is_refused(af_home, bad):
    message(bad)
    assert inbox.claim_pending(CHAT) == [] and inbox.counts(CHAT)["rejected"] == 1


# ------------------------------------------------------------------ the reply wakes that session
def test_a_chat_reply_reaches_the_senders_socket_and_stays_in_the_outbox(af_home, monkeypatch, listen):
    session = listen()
    card("s1", session.path)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
    msg = sent(sender="proj/vscode-planner")  # an address no session listens on
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    result = tool("inbox_reply", msg_id=msg["id"], text="the answer")
    assert "woke session s1" in result
    (content,) = contents(session)
    assert inbox.PREAMBLE in content and "the answer" in content and f'reply_to="{msg["id"]}"' in content
    assert 'from="claude-ai"' in content
    assert outbox("proj/vscode-planner") == ["the answer"]


def test_a_reply_to_a_message_the_chat_already_read_still_wakes(af_home, listen):
    session = listen()
    card("s1", session.path)
    msg = message("s1")
    tool("inbox_read")  # now in delivered/
    tool("inbox_reply", msg_id=msg["id"], text="later")
    assert len(contents(session)) == 1


def test_agent_send_reply_wakes_and_records_the_repliers_session(af_home, monkeypatch, listen, other_pid, capsys):
    asker, answerer = listen(), listen(other_pid)
    card("asker", asker.path, address="proj/planner")
    card("answerer", answerer.path)
    msg = message("asker", to="proj/implementer", sender="proj/planner")
    inbox.claim_pending("proj/implementer")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "answerer")
    assert send.main(["--to", "proj/planner", "--from", ADDRESS, "--reply-to", msg["id"], "done"]) == 0
    assert "Woke session asker" in capsys.readouterr().out
    (content,) = contents(asker)
    assert "done" in content and answerer.messages() == []

    # and the reply to that reply wakes the replier
    (first,) = inbox.read_outbox("proj/planner")
    assert first["from_session"] == "answerer"
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "asker")
    assert send.main(["--to", ADDRESS, "--from", "proj/planner", "--reply-to", first["id"], "thanks"]) == 0
    (content,) = contents(answerer)
    assert "thanks" in content


def test_the_channel_reply_tool_wakes_too(af_home, monkeypatch, listen):
    session = listen()
    card("s1", session.path, address="proj/planner")
    msg = message("s1", to="proj/implementer", sender="proj/planner")
    channel = inbox_channel.InboxChannel("proj/implementer", None, io.StringIO())
    channel.poll()
    res = channel.call_tool({"name": "reply", "arguments": {"msg_id": msg["id"], "text": "from the channel"}})
    assert not res.get("isError") and "woke session s1" in res["content"][0]["text"]
    assert "from the channel" in contents(session)[0]


def test_without_from_session_nothing_is_pushed(af_home, listen, capsys):
    session = listen()
    card("s1", session.path)
    msg = sent()
    result = tool("inbox_reply", msg_id=msg["id"], text="quiet")
    assert result.endswith(".") and "session" not in result.split("\n\n")[-1]
    assert send.main(["--to", ADDRESS, "--from", CHAT, "--reply-to", msg["id"], "quiet too"]) == 0
    assert "Woke" not in capsys.readouterr().out
    assert session.messages() == [] and outbox() == ["quiet", "quiet too"]


def test_the_role_is_never_a_fallback_for_a_session_that_is_gone(af_home, listen):
    session = listen()
    card("other", session.path)  # a live session at the sender's address
    msg = message("gone")
    result = tool("inbox_reply", msg_id=msg["id"], text="for gone only")
    assert "session gone could not be woken" in result
    assert session.messages() == [] and outbox() == ["for gone only"]


def test_an_ended_session_is_not_woken(af_home, listen):
    session = listen()
    card("s1", session.path, ended="2026-12-31T00:00:00+00:00")
    tool("inbox_reply", msg_id=message("s1")["id"], text="too late")
    assert session.messages() == []


def test_a_reply_to_someone_else_does_not_wake(af_home, listen):
    session = listen()
    card("s1", session.path)
    msg = message("s1")
    assert send.main(["--to", "proj/reviewer", "--from", CHAT, "--reply-to", msg["id"], "not the sender"]) == 0
    assert send.main(["--to", ADDRESS, "--from", CHAT, "--reply-to", "../../x", "bad id"]) == 0
    assert session.messages() == []


def test_the_socket_checks_apply(af_home, listen, caplog):
    session = listen()
    session.path.chmod(0o666)
    card("s1", session.path)
    with caplog.at_level(logging.WARNING):
        tool("inbox_reply", msg_id=message("s1")["id"], text="refused socket")
    assert session.messages() == [] and "socket mode 0666" in caplog.text
    assert outbox() == ["refused socket"]


@pytest.mark.parametrize(
    ("sender", "woken"),
    [("proj/job-handoff-98", True), ("job-sid", True), ("proj/implementer", False), ("proj/job-other", False)],
)
def test_a_headless_job_is_woken_only_at_its_own_job_role_or_id(af_home, listen, sender, woken):
    session = listen()
    card("job-sid", session.path, address="proj/job-handoff-98", headless=True)
    tool("inbox_reply", msg_id=message("job-sid", sender=sender)["id"], text="to the job")
    assert len(session.messages()) == int(woken)


def test_a_failed_write_keeps_the_reply(af_home, listen, monkeypatch, caplog):
    session = listen()
    card("s1", session.path)

    def broken(*_args):
        raise BrokenPipeError(32, "Broken pipe")

    monkeypatch.setattr(socket.socket, "sendall", broken)
    result = tool("inbox_reply", msg_id=message("s1")["id"], text="kept")
    assert "could not be woken" in result and "Broken pipe" in caplog.text and outbox() == ["kept"]


def test_waking_records_nothing_on_the_card(af_home, listen):
    session = listen()
    card("s1", session.path)
    tool("inbox_reply", msg_id=message("s1", sender="proj/vscode-planner")["id"], text="hi")
    assert session_card.read("s1")["inbox_address"] == ADDRESS
