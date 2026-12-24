import json

from agentflow import inbox
from dashboard.sessions import SessionWatcher, project_of, to_markdown
from dashboard.sessions.model import Session


def lines(*rows):
    return [json.dumps(r).encode() for r in rows]


def watcher():
    events = []
    return SessionWatcher(events.append), events


def test_project_of():
    assert project_of("/home/me/code/acme/.worktrees/i42/backend") == ("acme", "i42")
    assert project_of("/home/me/code/acme/backend") == ("acme", None)


def test_claude_transcript():
    w, events = watcher()
    base = {
        "sessionId": "s1",
        "cwd": "/x/acme",
        "gitBranch": "main",
        "entrypoint": "claude-vscode",
        "timestamp": "2026-12-01T10:00:00Z",
    }
    use = {
        "type": "assistant",
        **base,
        "message": {
            "id": "m1",
            "model": "claude-sonnet-5-5",
            "stop_reason": "tool_use",
            "content": [{"type": "tool_use", "name": "Bash", "input": {"command": "pytest -q"}}],
            "usage": {"input_tokens": 100, "output_tokens": 10, "cache_read_input_tokens": 1000},
        },
    }
    rows = lines(
        {"type": "user", **base, "message": {"content": "Add rate limiting"}},
        use,
        use,  # Claude repeats a message id once per content block: must not double count
        {"type": "user", **base, "message": {"content": [{"type": "tool_result", "content": "1 failed", "is_error": True}]}},
        {
            "type": "assistant",
            **base,
            "message": {
                "id": "m2",
                "model": "claude-sonnet-5-5",
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "Done"}],
                "usage": {"input_tokens": 50, "output_tokens": 5},
            },
        },
    )
    w.ingest(w.parsers[0], "/p/s1.jsonl", rows, quiet=False)
    s = w.snapshot()[0]
    assert s["agent"] == "claude" and s["model"] == "claude-sonnet-5-5" and s["project"] == "acme"
    assert s["usage"] == {"in": 150, "out": 15, "cache_read": 1000, "turns": 2}
    assert s["tools"] == {"Bash": 2} and s["errors"] == 1 and s["status"] == "idle"
    assert s["title"] == "Add rate limiting"
    kinds = [e["activity"]["type"] for e in events if e["activity"]]
    assert kinds[0] == "prompt" and "turn_end" in kinds


def test_claude_subagent_links_to_parent():
    w, _ = watcher()
    row = {
        "type": "user",
        "sessionId": "s1",
        "isSidechain": True,
        "agentId": "a1",
        "cwd": "/x/acme",
        "message": {"content": "find callers"},
    }
    w.ingest(w.parsers[0], "/p/s1/subagents/agent-a1.jsonl", lines(row), quiet=False)
    s = w.snapshot()[0]
    assert s["id"] == "s1:a1" and s["parent"] == "s1"


def test_codex_rollout():
    w, events = watcher()
    rows = lines(
        {
            "timestamp": "2026-12-01T10:00:00Z",
            "type": "session_meta",
            "payload": {"id": "c1", "cwd": "/x/acme", "originator": "codex_vscode", "git": {"branch": "main"}},
        },
        {"timestamp": "2026-12-01T10:00:01Z", "type": "turn_context", "payload": {"model": "gpt-5.6", "effort": "high"}},
        {
            "timestamp": "2026-12-01T10:00:02Z",
            "type": "event_msg",
            "payload": {"type": "user_message", "message": "Review PR 43"},
        },
        {
            "timestamp": "2026-12-01T10:00:03Z",
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "shell",
                "arguments": json.dumps({"command": ["gh", "pr", "diff", "43"]}),
            },
        },
        {
            "timestamp": "2026-12-01T10:00:04Z",
            "type": "response_item",
            "payload": {"type": "custom_tool_call", "name": "exec", "input": "rg redis"},
        },
        {
            "timestamp": "2026-12-01T10:00:05Z",
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {"total_token_usage": {"input_tokens": 9000, "cached_input_tokens": 6000, "output_tokens": 400}},
            },
        },
        {
            "timestamp": "2026-12-01T10:00:06Z",
            "type": "event_msg",
            "payload": {"type": "exec_approval_request", "command": ["rm", "x"]},
        },
        {"timestamp": "2026-12-01T10:00:07Z", "type": "event_msg", "payload": {"type": "agent_message", "message": "LGTM"}},
        {"timestamp": "2026-12-01T10:00:08Z", "type": "event_msg", "payload": {"type": "task_complete"}},
    )
    w.ingest(w.parsers[1], "/c/rollout-1.jsonl", rows, quiet=False)
    s = w.snapshot()[0]
    assert s["agent"] == "codex" and s["model"] == "gpt-5.6" and s["effort"] == "high" and s["entry"] == "codex_vscode"
    assert s["usage"]["in"] == 3000 and s["usage"]["cache_read"] == 6000 and s["usage"]["out"] == 400
    assert s["tools"] == {"shell": 1, "exec": 1}
    acts = [e["activity"] for e in events if e["activity"]]
    assert acts[1]["text"] == "gh pr diff 43"
    assert any(a["type"] == "waiting" for a in acts)
    info, acts = w.session("c1")
    md = to_markdown(info, acts)
    assert "Review PR 43" in md and "gpt-5.6 (high)" in md


def test_bad_lines_are_ignored():
    w, _ = watcher()
    w.ingest(w.parsers[0], "/p/x.jsonl", [b"not json", b"{}", b'{"type": "user"}'], quiet=False)
    assert all(s["usage"]["turns"] == 0 for s in w.snapshot())


def test_session_card_shows_its_inbox_status(af_home):
    inbox.register("sess-1", "qiki/planner", via="channel")
    inbox.send("qiki/planner", "a", sender="owner")
    s = Session("sess-1", "claude")
    assert s.public()["inbox"]["address"] == "qiki/planner"
    assert s.public()["inbox"]["pending"] == 1
    assert Session("sess-9", "claude").public()["inbox"] is None
