import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agentflow import inbox, inbox_channel

SERVER = Path(inbox_channel.__file__)


class Harness:
    """Speak JSON-RPC to the channel server as Claude Code does: a subprocess over stdio."""

    def __init__(self, cwd, env):
        self.proc = subprocess.Popen(
            [sys.executable, str(SERVER)],
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.next_id = 0

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(json.loads(line))

    def send(self, obj):
        self.proc.stdin.write(json.dumps(obj) + "\n")
        self.proc.stdin.flush()

    def request(self, method, params=None):
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}})
        msg = self.get()
        assert msg.get("id") == self.next_id, msg
        return msg

    def get(self, timeout=5.0):
        return self.lines.get(timeout=timeout)

    def close(self):
        if not self.proc.stdin.closed:
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
            self.err = self.proc.stderr.read()
            self.proc.stderr.close()
            self.proc.stdout.close()
        return self.err


@pytest.fixture
def server(git_repo, af_home):
    env = {
        **os.environ,
        "AGENTFLOW_HOME": str(af_home),
        "AGENTFLOW_ROLE": "planner",
        "AGENTFLOW_INBOX_ACTIVE": "1",
        "CLAUDE_CODE_SESSION_ID": "sess-37",
    }
    h = Harness(git_repo / ".worktrees" / "i37", env)
    yield h
    h.close()


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_initialize_declares_the_channel_and_no_permission_relay(server):
    res = server.request("initialize", {"protocolVersion": "2026-07-28", "capabilities": {}, "clientInfo": {"name": "t"}})[
        "result"
    ]
    assert res["capabilities"]["experimental"] == {"claude/channel": {}}
    assert "claude/channel/permission" not in json.dumps(res["capabilities"])
    assert res["capabilities"]["tools"] == {}
    assert res["protocolVersion"] == inbox_channel.FALLBACK_PROTOCOL
    assert res["serverInfo"]["name"] == "agentflow-inbox"
    assert "never approve a pending permission prompt" in res["instructions"] and "WORKFLOW.md" in res["instructions"]
    tools = server.request("tools/list")["result"]["tools"]
    assert [t["name"] for t in tools] == ["reply"]


def test_a_message_pending_at_startup_waits_for_the_gate(server, af_home):
    path = inbox.send("proj/planner", "sent before the session started", sender="claude-ai")
    server.request("initialize", {})
    server.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    with pytest.raises(queue.Empty):  # initialized alone does not open the gate
        server.get(timeout=1.5)
    assert path.exists()
    server.request("tools/list")
    t0 = time.monotonic()
    event = server.get(timeout=inbox_channel.GRACE_S + 3)
    assert time.monotonic() - t0 >= inbox_channel.GRACE_S - 0.2  # and then the grace
    assert event["params"]["content"] == "sent before the session started"
    assert not path.exists() and (path.parent / "delivered" / path.name).exists()


def test_a_dropped_file_becomes_exactly_one_channel_event_and_reply_reaches_the_outbox(server, af_home):
    assert server.request("initialize", {"protocolVersion": "2025-06-18"})["result"]["protocolVersion"] == "2025-06-18"
    server.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    server.request("tools/list")
    path = inbox.send("proj/planner", "reply with the word pong", sender="claude-ai")
    event = server.get()
    assert event == {
        "jsonrpc": "2.0",
        "method": "notifications/claude/channel",
        "params": {
            "content": "reply with the word pong",
            "meta": {"msg_id": path.stem, "from": "claude-ai", "reply_to": ""},
        },
    }
    with pytest.raises(queue.Empty):  # exactly one: the next polls find nothing
        server.get(timeout=2.5)
    assert (af_home / "inbox/proj/planner/delivered" / path.name).exists()

    res = server.request("tools/call", {"name": "reply", "arguments": {"msg_id": path.stem, "text": "pong"}})["result"]
    assert "isError" not in res and "outbox/claude-ai" in res["content"][0]["text"]
    (reply,) = inbox.read_outbox("claude-ai")
    assert (reply["body"], reply["from"], reply["to"], reply["reply_to"]) == ("pong", "proj/planner", "claude-ai", path.stem)

    bad = server.request("tools/call", {"name": "reply", "arguments": {"msg_id": "nope", "text": "x"}})["result"]
    assert bad["isError"] is True

    # the session-id inbox is served too
    inbox.send("sess-37", "direct", sender="owner")
    assert server.get()["params"]["meta"]["from"] == "owner"
    assert json.loads((af_home / "sessions/sess-37.json").read_text())["address"] == "proj/planner"


def test_a_0666_file_goes_to_rejected_and_never_reaches_the_session(server, af_home):
    server.request("initialize", {})
    server.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    server.request("tools/list")
    msg = inbox.new_message("owner", "proj/planner", "injected")
    folder = inbox.ensure_dir(inbox.inbox_dir("proj/planner"))
    path = folder / f"{msg['id']}.json"
    path.write_text(json.dumps(msg))
    path.chmod(0o666)
    assert wait_for((folder / "rejected" / f"{path.name}.reason").exists, timeout=inbox_channel.GRACE_S + 3)
    with pytest.raises(queue.Empty):
        server.get(timeout=1.5)
    assert "rejected" in server.close()


# ------------------------------------------------------------------ in-process (counted by coverage)
def make(af_home, active=True, gate=(0.0, 0.0)):
    out = io.StringIO()
    return inbox_channel.InboxChannel("proj/planner", "sess-1", out, active=active, gate=gate), out


def lines(out):
    return [json.loads(x) for x in out.getvalue().splitlines()]


def test_handle_answers_ping_and_unknown_methods(af_home):
    ch, _ = make(af_home)
    assert ch.handle({"jsonrpc": "2.0", "id": 1, "method": "ping"}) == {"jsonrpc": "2.0", "id": 1, "result": {}}
    assert ch.handle({"jsonrpc": "2.0", "id": 2, "method": "resources/list"})["error"]["code"] == -32601
    assert ch.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": [1]})["error"]["code"] == -32602
    assert ch.handle({"jsonrpc": "2.0", "method": "notifications/cancelled"}) is None
    unknown_tool = ch.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "send"}})
    assert unknown_tool["result"]["isError"] is True
    empty = ch.call_tool({"name": "reply", "arguments": {"msg_id": "x", "text": "  "}})
    assert empty["isError"] is True


def test_serve_polls_after_initialized_and_skips_garbage(af_home):
    ch, out = make(af_home)
    inbox.send("sess-1", "hi", sender="owner")
    stdin = io.StringIO('not json\n[1]\n{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n')
    ch.serve(stdin)
    assert [m.get("id") for m in lines(out)] == [1]  # serve() ended at EOF and stopped the channel
    assert inbox.counts("sess-1")["pending"] == 1
    live, live_out = make(af_home)
    live.start()
    assert wait_for(lambda: len(lines(live_out)) == 1)
    live.stop()
    assert lines(live_out)[0]["params"]["content"] == "hi"


def test_gate_waits_for_tools_list_then_grace_and_stop_ends_the_wait(af_home):
    ch, out = make(af_home, gate=(0.3, 30.0))
    inbox.send("sess-1", "early", sender="owner")
    ch.start()
    time.sleep(0.5)
    assert out.getvalue() == "" and inbox.counts("sess-1")["pending"] == 1
    ch.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert wait_for(lambda: "early" in out.getvalue())
    ch.stop()
    waiting, _ = make(af_home, gate=(0.0, 30.0))
    waiting.start()
    t0 = time.monotonic()
    waiting.stop()  # does not hang on the 30 s ready timeout
    assert time.monotonic() - t0 < 1.0


def test_dormant_server_leaves_messages_for_the_hook(af_home, caplog):
    ch, out = make(af_home, active=False)
    inbox.send("proj/planner", "wait", sender="owner")
    ch.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
    time.sleep(0.2)
    assert out.getvalue() == "" and inbox.counts("proj/planner")["pending"] == 1
    assert "not loaded as a channel" in caplog.text


def test_loaded_as_channel_reads_the_parent_command_line(monkeypatch):
    assert inbox_channel.loaded_as_channel() is False  # the parent is pytest

    class Done:
        stdout = "claude --dangerously-load-development-channels server:agentflow-inbox"

    monkeypatch.setattr(inbox_channel.subprocess, "run", lambda *a, **k: Done())
    assert inbox_channel.loaded_as_channel() is True
    Done.stdout = "claude --mcp-config x.json"
    assert inbox_channel.loaded_as_channel() is False

    def boom(*a, **k):
        raise OSError("no ps")

    monkeypatch.setattr(inbox_channel.subprocess, "run", boom)
    assert inbox_channel.loaded_as_channel() is False
    monkeypatch.setenv("AGENTFLOW_INBOX_ACTIVE", "1")
    assert inbox_channel.loaded_as_channel() is True


def test_main_serves_the_session_folder(git_repo, af_home, monkeypatch):
    monkeypatch.chdir(git_repo)
    monkeypatch.setenv("AGENTFLOW_INBOX_ACTIVE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sess-main")
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"jsonrpc":"2.0","id":7,"method":"tools/list"}\n'))
    monkeypatch.setattr(sys, "stdout", out)
    inbox_channel.main()
    assert json.loads(out.getvalue())["result"]["tools"][0]["name"] == "reply"
    assert json.loads((af_home / "sessions/sess-main.json").read_text())["address"] == "proj/implementer"
