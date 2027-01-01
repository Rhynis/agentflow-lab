"""The claude.ai mailbox shows each reply once (#98): the seen-marker of an address, and include_old."""

import io
import re

from bridge_fakes import allow

from agentflow import desktop_inbox_mcp, inbox, inbox_notify

RULES = "build-foundation/rules-chat"
OLDER = "older replies; pass `include_old` to see them"


def read(sender="claude-ai", **arguments):
    server = desktop_inbox_mcp.DesktopMailbox(io.StringIO())
    res = server.call_tool({"name": "inbox_read", "arguments": {"from": sender, **arguments}})
    assert not res.get("isError", False), res["content"][0]["text"]
    return res["content"][0]["text"]


def replies(*bodies, to="claude-ai"):
    """Write replies to an address; return their ids."""
    return [inbox.reply(to, body, sender="proj/planner", reply_to="m").stem for body in bodies]


def bodies(text):
    """The numbered reply bodies a result shows, in order."""
    return re.findall(r"^reply-(\d+)", text, re.MULTILINE)


def numbered(first, last, pad=""):
    return [f"reply-{i:03d}{pad}" for i in range(first, last)]


def test_a_reply_is_shown_once_and_then_only_counted(af_home):
    replies("first", "second")
    first = read()
    assert "first" in first and "second" in first and OLDER not in first
    second = read()
    assert "first" not in second and "second" not in second and f"2 {OLDER}" in second
    replies("third")
    third = read()
    assert "third" in third and "second" not in third and f"2 {OLDER}" in third
    assert f"3 {OLDER}" in read()


def test_include_old_brings_every_reply_back(af_home):
    replies("first", "second")
    read()
    replies("third")
    for value in (True, "true"):
        text = read(include_old=value)
        assert "first" in text and "second" in text and "third" in text
    assert "first" not in read(include_old=False)


def test_include_old_is_capped_by_count_and_pages_back(af_home):
    replies(*numbered(0, 45))
    read()
    seen, text = [], read(include_old=True)
    while True:
        page = bodies(text)
        assert len(page) <= desktop_inbox_mcp.OUTBOX_LIMIT
        seen = page + seen
        found = re.search(r"include_old and before=(\S+?)\)", text)
        if not found:
            break
        text = read(include_old=True, before=found[1])
    assert seen == [f"{i:03d}" for i in range(45)]


def test_a_result_is_capped_by_size_but_always_shows_one_reply(af_home):
    big = "x" * 30_000
    ids = replies(*numbered(0, 4, pad=f" {big}"))
    for text in (read(), read(include_old=True)):
        assert bodies(text) == ["002", "003"] and len(text) < 80_000
    huge = replies("reply-004 " + "y" * 65_000)
    assert bodies(read()) == ["004"]
    assert bodies(read(include_old=True, before=huge[0])) == ["002", "003"] and ids


def test_an_unknown_before_is_an_error(af_home):
    replies("one")
    server = desktop_inbox_mcp.DesktopMailbox(io.StringIO())
    res = server.call_tool({"name": "inbox_read", "arguments": {"from": "claude-ai", "include_old": True, "before": "nope"}})
    assert res["isError"] and "no reply" in res["content"][0]["text"]


def test_more_new_replies_than_the_cap_are_all_shown_over_several_reads(af_home):
    read()  # the address has read before, so what comes next is new, not history
    replies(*numbered(0, 25))
    first, second = read(), read()
    assert bodies(first) == [f"{i:03d}" for i in range(5, 25)] and "5 more new replies" in first
    assert bodies(second) == [f"{i:03d}" for i in range(5)] and f"20 {OLDER}" in second
    assert bodies(read()) == []


def test_the_first_read_of_an_address_takes_what_it_does_not_show_as_history(af_home):
    replies(*numbered(0, 25))
    first = read()
    assert bodies(first) == [f"{i:03d}" for i in range(5, 25)] and f"5 {OLDER}" in first
    assert bodies(read()) == []


def test_a_first_read_with_include_old_leaves_no_history_to_come_back_as_new(af_home):
    replies(*numbered(0, 25))
    assert len(bodies(read(include_old=True))) == 20
    assert bodies(read()) == []


def test_reading_another_address_does_not_move_its_marker(af_home):
    allow("claude-ai", RULES)
    read(RULES)
    replies("for the rules chat", to=RULES)
    for _ in range(2):
        assert "for the rules chat" in read(address=RULES)
    assert "for the rules chat" in read(RULES)
    assert "for the rules chat" not in read(RULES)


def test_peeking_at_an_address_that_never_read_records_nothing(af_home):
    replies("unread", to="proj/planner")
    assert "unread" in read(address="proj/planner") and "unread" in read(address="proj/planner")
    assert not (af_home / "notified" / "proj").exists()


def test_the_marker_lies_next_to_the_watchers_and_changes_nothing_for_it(af_home):
    shown = []
    assert inbox_notify.notify_new(runner=lambda cmd: shown.append(cmd) or 0) == []
    (msg_id,) = replies("announced")
    read()
    assert (af_home / "notified" / "claude-ai" / ".seen" / msg_id).is_file()
    assert inbox_notify.notify_new(runner=lambda cmd: shown.append(cmd) or 0) == [msg_id]


def test_a_marker_that_cannot_be_written_does_not_lose_the_result(af_home, caplog):
    message = inbox.send("claude-ai", "pending one", sender="owner")
    replies("a reply")
    inbox.ensure_dir(af_home / "notified")
    (af_home / "notified" / "claude-ai").write_text("in the way")
    text = read()
    assert "pending one" in text and "a reply" in text and message.stem in text
    assert "a reply" in read() and "seen" in caplog.text


def test_the_tool_lists_include_old_as_a_boolean(af_home):
    server = desktop_inbox_mcp.DesktopMailbox(io.StringIO())
    tools = {t["name"]: t["inputSchema"] for t in server.list_tools({})["tools"]}
    schema = tools["inbox_read"]
    assert schema["properties"]["include_old"]["type"] == "boolean"
    assert schema["properties"]["before"]["type"] == "string"
    assert schema["required"] == ["from"]
