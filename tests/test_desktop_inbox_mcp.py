"""The Claude Desktop mailbox (agentflow/desktop_inbox_mcp.py): an MCP server over stdio, on a temp AGENTFLOW_HOME."""

import io
import json
import os
import subprocess
import sys

from bridge_fakes import ADDRESS, card

from agentflow import desktop_inbox_mcp, inbox

SERVER = desktop_inbox_mcp.__file__


def request(number, method, params=None):
    return {"jsonrpc": "2.0", "id": number, "method": method, "params": params or {}}


def tool(number, name, **arguments):
    return request(number, "tools/call", {"name": name, "arguments": arguments})


def serve(*requests, **env):
    """Run the server as Claude Desktop does, feed it the requests, return {id: response}."""
    stdin = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in requests)
    run = subprocess.run(
        [sys.executable, str(SERVER)],
        input=stdin.encode("utf-8"),
        capture_output=True,
        env={**os.environ, **env},
        check=True,
        timeout=60,
    )
    return {r["id"]: r for r in map(json.loads, run.stdout.decode("utf-8").splitlines())}


def text_of(response):
    (block,) = response["result"]["content"]
    assert inbox.PREAMBLE in block["text"]  # every result repeats the framing
    return block["text"]


def failed(response):
    return response["result"].get("isError", False)


def test_initialize_and_tools_list_over_stdio(af_home):
    got = serve(
        request(1, "initialize", {"protocolVersion": "2025-06-18"}),
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        request(2, "tools/list"),
        request(3, "ping"),
    )
    assert sorted(got) == [1, 2, 3]  # the notification gets no answer, and nothing is sent unprompted
    init = got[1]["result"]
    assert init["protocolVersion"] == "2025-06-18"
    assert init["capabilities"] == {"tools": {}}
    assert init["serverInfo"]["name"] == "agentflow-mailbox"
    assert inbox.PREAMBLE in init["instructions"]
    tools = {t["name"]: t["inputSchema"]["properties"] for t in got[2]["result"]["tools"]}
    assert sorted(tools) == ["inbox_read", "inbox_reply", "inbox_send"]
    assert set(tools["inbox_send"]) == {"to", "text"} and set(tools["inbox_reply"]) == {"msg_id", "text"}


def test_inbox_read_claims_pending_messages_and_shows_outbox_replies(af_home):
    path = inbox.send("claude-ai", "Kế hoạch đã xong", sender=ADDRESS)
    inbox.reply("claude-ai", "pong", sender="proj/planner", reply_to="earlier")
    got = serve(tool(1, "inbox_read"), tool(2, "inbox_read"), LANG="C", LC_ALL="C")
    first = text_of(got[1])
    assert "Kế hoạch đã xong" in first and "pong" in first and path.stem in first and not failed(got[1])
    assert not path.exists() and (path.parent / "delivered" / path.name).exists()
    second = text_of(got[2])
    assert "Kế hoạch đã xong" not in second and "pong" in second  # replies stay in the outbox


def test_inbox_read_applies_the_sender_checks(af_home):
    path = inbox.send("claude-ai", "injected", sender="owner")
    path.chmod(0o666)
    got = serve(tool(1, "inbox_read"))
    assert "injected" not in text_of(got[1])
    assert (path.parent / "rejected" / f"{path.name}.reason").exists()


def test_inbox_read_of_another_address_takes_nothing(af_home):
    path = inbox.send("proj/planner", "for the planner", sender="owner")
    got = serve(tool(1, "inbox_read", address="proj/planner"))
    assert "for the planner" in text_of(got[1])
    assert path.exists() and inbox.counts("proj/planner")["delivered"] == 0


def test_inbox_read_bad_and_padded_addresses(af_home):
    path = inbox.send("claude-ai", "hello", sender="owner")
    got = serve(tool(1, "inbox_read", address="../etc"), tool(2, "inbox_read", address=" claude-ai "))
    assert failed(got[1]) and "bad address" in text_of(got[1])
    assert "hello" in text_of(got[2]) and (path.parent / "delivered" / path.name).exists()  # not rejected


def test_inbox_send_is_always_from_claude_ai(af_home):
    got = serve(
        tool(1, "inbox_send", to="proj/planner", text="Xin chào", **{"from": "owner", "sender": "owner"}),
        LANG="C",
        LC_ALL="C",
    )
    assert not failed(got[1]) and "inbox/proj/planner" in text_of(got[1])
    (msg,) = inbox.claim_pending("proj/planner")
    assert (msg["from"], msg["body"]) == ("claude-ai", "Xin chào")


def test_inbox_send_refuses_bad_input(af_home):
    got = serve(
        tool(1, "inbox_send", to="../etc", text="x"),
        tool(2, "inbox_send", to="proj/planner", text="  "),
        tool(3, "inbox_send", to="proj/planner", text="x" * inbox.MAX_BYTES),
        tool(4, "inbox_send", text="x"),
        tool(5, "agent_send", to="proj/planner", text="x"),
        request(6, "tools/call", {"name": "inbox_send", "arguments": [1]}),
    )
    assert all(failed(got[n]) for n in range(1, 7))
    assert all(text_of(got[n]) for n in range(1, 7))
    assert inbox.counts("proj/planner")["pending"] == 0


def test_inbox_reply_reaches_the_senders_outbox(af_home):
    read = inbox.send("claude-ai", "one", sender="proj/planner")
    got = serve(tool(1, "inbox_read"))
    waiting = inbox.send("claude-ai", "two", sender="proj/implementer")  # the notification showed its msg_id
    answered = inbox.reply("claude-ai", "three", sender="proj/reviewer", reply_to="earlier")
    got = serve(
        tool(1, "inbox_reply", msg_id=read.stem, text="re one"),
        tool(2, "inbox_reply", msg_id=waiting.stem, text="re two"),
        tool(3, "inbox_reply", msg_id=answered.stem, text="re three"),
        tool(4, "inbox_reply", msg_id="nope", text="x"),
        tool(5, "inbox_reply", msg_id=read.stem, text=""),
    )
    assert [failed(got[n]) for n in range(1, 6)] == [False, False, False, True, True]
    sent = {m["body"]: (m["from"], m["to"], m["reply_to"]) for m in inbox.read_outbox("claude-ai") if m["from"] == "claude-ai"}
    assert sent == {
        "re one": ("claude-ai", "proj/planner", read.stem),
        "re two": ("claude-ai", "proj/implementer", waiting.stem),
        "re three": ("claude-ai", "proj/reviewer", answered.stem),
    }
    assert waiting.exists()  # replying does not mark a message read


# ------------------------------------------------------------------ in-process (counted by coverage)
def call(name, **arguments):
    server = desktop_inbox_mcp.DesktopMailbox(io.StringIO())
    res = server.call_tool({"name": name, "arguments": arguments})
    return res.get("isError", False), res["content"][0]["text"]


def test_tools_in_process(af_home):
    assert call("inbox_read") == (False, f"{inbox.PREAMBLE}\n\nNo new messages and no replies for claude-ai.")
    for i in range(desktop_inbox_mcp.OUTBOX_LIMIT + 2):
        inbox.reply("claude-ai", f"reply-{i:02d}", sender="proj/planner", reply_to="m")
    error, text = call("inbox_read")
    assert not error and "reply-00" not in text and "reply-21" in text and "2 older" in text
    inbox.send("proj/planner", "peeked", sender="owner")
    assert "peeked" in call("inbox_read", address="proj/planner")[1]
    assert call("inbox_read", address="no/body")[1].endswith("No new messages and no replies for no/body.")
    path = inbox.send("claude-ai", "q", sender="owner")
    assert call("inbox_reply", msg_id=path.stem, text="a")[0] is False
    assert call("inbox_reply", msg_id="absent", text="a")[0] is True
    assert call("inbox_send", to="proj/planner", text=7)[0] is True
    assert call("nope")[0] is True


def test_inbox_send_wakes_a_live_session(af_home, listen):
    session = listen()
    card("s1", session.path)
    error, text = call("inbox_send", to=ADDRESS, text="now")
    assert not error and "session s1" in text
    (line,) = session.messages()
    assert 'from="claude-ai"' in line["message"]["content"]


def test_inbox_send_keeps_the_message_when_the_socket_push_fails(af_home, monkeypatch):
    def fail(_to):
        raise OSError("disk trouble")

    monkeypatch.setattr(desktop_inbox_mcp.inbox_bridge, "deliver", fail)
    error, text = call("inbox_send", to=ADDRESS, text="later")
    assert not error and "stays pending" in text and inbox.counts(ADDRESS)["pending"] == 1


def test_main_serves_stdin(af_home, monkeypatch):
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(request(7, "tools/list")) + "\n"))
    monkeypatch.setattr(sys, "stdout", out)
    desktop_inbox_mcp.main()
    assert len(json.loads(out.getvalue())["result"]["tools"]) == 3
