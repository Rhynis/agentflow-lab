"""The claude.ai mailbox lists previews and opens one message at a time (#101): inbox_read, inbox_open, filters."""

import io
import json
import re
import unicodedata

import pytest
from bridge_fakes import allow

from agentflow import desktop_inbox_mcp, inbox

CAP = 16 * 1024


def call(name, **arguments):
    server = desktop_inbox_mcp.DesktopMailbox(io.StringIO())
    res = server.call_tool({"name": name, "arguments": {"from": "claude-ai", **arguments}})
    return res.get("isError", False), res["content"][0]["text"]


def read(**arguments):
    error, text = call("inbox_read", **arguments)
    assert not error, text
    return text


def opened(msg_id, **arguments):
    error, text = call("inbox_open", msg_id=msg_id, **arguments)
    assert not error, text
    return text


def refused(msg_id):
    error, text = call("inbox_open", msg_id=msg_id)
    return error and "no message" in text


def put(to, body, sender="proj/planner", folder=None, **fields):
    """Write one message file, into the inbox of `to` unless another folder is given; return its id."""
    msg = {**inbox.new_message(sender, to, body), **fields}
    path = inbox.ensure_dir(folder or inbox.inbox_dir(to)) / f"{msg['id'].split()[0].replace('/', '-')}.json"
    path.write_text(json.dumps(msg, ensure_ascii=False), encoding="utf-8", errors="surrogatepass")  # as json reads it
    path.chmod(0o600)
    return msg["id"]


def reply(body, to="claude-ai", **fields):
    return put(to, body, folder=inbox.outbox_dir(to), **fields)


def at(hour):
    return f"2027-01-01T{hour:02d}:00:00+00:00"


def line_of(text, msg_id):
    (line,) = [x for x in text.splitlines() if x.startswith(msg_id)]
    return line


def listed(text, ids):
    """Which of the ids have a line of their own in a list."""
    starts = {line.split("  ")[0] for line in text.splitlines()}
    return [i for i in ids if i in starts]


def seen(address="claude-ai"):
    folder = inbox.home() / "notified" / address / ".seen"
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else None


# ------------------------------------------------------------------ the list
def test_inbox_read_lists_one_line_each_and_no_full_body(af_home):
    body = "The point comes first\nand a second line\n" + "x" * 3000 + " THE-TAIL"
    pending = put("claude-ai", body)
    answer = reply(body, reply_to="m")
    text = read()
    assert "THE-TAIL" not in text
    for msg_id in (pending, answer):
        line = line_of(text, msg_id)
        assert "proj/planner" in line and f"  {len(body.encode())}B  " in line
        assert "The point comes first and a second line xxx" in line and re.search(r"\d\d-\d\d \d\d:\d\dZ", line)
    assert "inbox_open" in text and text.count(inbox.PREAMBLE) == 1
    assert inbox.counts("claude-ai") == {"pending": 0, "delivered": 1, "rejected": 0}  # listed counts as shown
    assert seen() == [answer]


def test_a_preview_is_one_clean_line(af_home):
    hidden = "\x00\x1b\x7f\u202e\u2066\u200b\u200e\u061c\ufeff\U000e0041\ud800"
    body = f"one\r\ntwo\u2028three\u2029four\x0bfive{hidden}\n" + "é" * 500
    pending = put("claude-ai", body)
    line = line_of(read(), pending)
    preview = line.split("  ", 4)[4]
    assert preview.startswith("one two three four five é") and preview.endswith("…")
    assert len(preview) <= 201 and len(preview.encode()) <= 220
    assert not [c for c in line if unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp")]


def test_a_hostile_header_field_cannot_add_a_line(af_home):
    put("claude-ai", "body", id="evil\nFAKE-ID \u202e", created="now\nFAKE-TIME")
    text = read()
    assert not [x for x in text.splitlines() if x.startswith("FAKE")] and "\u202e" not in text


def test_a_hostile_id_cannot_add_a_line_through_the_paging_hint(af_home):
    reply("the oldest", created=at(8))
    for _ in range(20):
        reply("x", id=f"evil-{_}\nFAKE-HINT \u202e", created=at(9))
    text = read(include_old=True)
    assert "before=evil-" in text and "\u202e" not in text
    assert not [x for x in text.splitlines() if x.startswith("FAKE")]


@pytest.mark.parametrize("sentence", ["x", "Đã chạy lại mọi kiểm tra, kết quả đều xanh. "])
def test_fifteen_long_replies_list_under_5_kb(af_home, sentence):
    body = sentence * (3072 // len(sentence.encode()))
    ids = [reply(body, sender="agentflow-lab/vscode-planner", reply_to="m") for _ in range(15)]
    text = read()
    assert listed(text, ids) == ids and len(text.encode()) < 5 * 1024


def test_the_cap_is_16_kib_and_pending_messages_over_it_wait(af_home):
    assert desktop_inbox_mcp.OUTBOX_MAX_BYTES == CAP
    ids = [put("claude-ai", "x" * 300) for _ in range(120)]
    text = read()
    first = listed(text, ids)
    assert len(text.encode()) <= CAP and first == ids[-len(first) :] and "more pending" in text
    assert inbox.counts("claude-ai")["pending"] == len(ids) - len(first)  # only what was listed is delivered
    shown = list(first)
    while inbox.counts("claude-ai")["pending"]:
        text = read()
        assert len(text.encode()) <= CAP
        shown += listed(text, ids)
    assert sorted(shown) == ids


def test_a_capped_list_of_another_address_takes_nothing(af_home):
    ids = [put("proj/reviewer", "x" * 300) for _ in range(120)]
    replies = [reply("y" * 300, to="proj/reviewer") for _ in range(25)]
    text = read(address="proj/reviewer")
    assert len(text.encode()) <= CAP and ids[-1] in listed(text, ids) and replies[-1] in listed(text, replies)
    assert "older pending" in text and inbox.counts("proj/reviewer")["pending"] == 120


# ------------------------------------------------------------------ inbox_open
def test_inbox_open_returns_own_mail_and_marks_nothing(af_home):
    body = "line one\nline two\n" + "x" * 3000 + " THE-TAIL"
    pending = put("claude-ai", body, reply_to="earlier")
    answer = reply("reply " + body)
    for _ in range(2):
        assert body in opened(pending) and "reply to earlier" in opened(pending)
        assert "reply " + body in opened(answer)
    assert inbox.counts("claude-ai") == {"pending": 1, "delivered": 0, "rejected": 0} and seen() is None
    read()
    before = seen()
    assert body in opened(pending) and "reply " + body in opened(answer)  # delivered, and shown already
    assert seen() == before


def test_inbox_open_reaches_replies_older_than_the_first_list(af_home):
    ids = [reply(f"body of {i}") for i in range(25)]
    read()
    assert "body of 0" in opened(ids[0])


def test_inbox_open_of_another_address_reads_only_what_inbox_read_lists(af_home):
    waiting = put("proj/reviewer", "waiting for the reviewer")
    session_mail = put("a-session-id", "for one session")
    answer = reply("a reply to the reviewer", to="proj/reviewer")
    taken = put("proj/reviewer", "already delivered", folder=inbox.inbox_dir("proj/reviewer") / "delivered")
    refused_file = put("proj/reviewer", "refused", folder=inbox.inbox_dir("proj/reviewer") / "rejected")
    assert "waiting for the reviewer" in opened(waiting) and "for one session" in opened(session_mail)
    assert "a reply to the reviewer" in opened(answer)
    assert refused(taken) and refused(refused_file)
    assert inbox.counts("proj/reviewer") == {"pending": 1, "delivered": 1, "rejected": 1} and seen("proj/reviewer") is None


def test_inbox_open_never_reads_a_dispatch_address(af_home):
    allow("claude-ai", "build/rules-chat")
    request = put("proj/dispatch", "JOB-REQUEST", sender="claude-ai")
    upper = put("other/Dispatch", "JOB-REQUEST", sender="claude-ai")
    answered = reply("JOB-REQUEST", to="proj/dispatch")
    assert refused(request) and refused(upper) and refused(answered)


def test_inbox_open_applies_the_sender_checks_and_moves_nothing(af_home):
    msg_id = put("claude-ai", "injected", sender="owner")
    path = inbox.inbox_dir("claude-ai") / f"{msg_id}.json"
    path.chmod(0o666)
    assert refused(msg_id) and path.exists()


@pytest.mark.parametrize("msg_id", ["nope", "", ".", "..", "*", "a/b", "../x", "../../secret", "/etc/passwd", 7, None])
def test_inbox_open_of_an_unknown_or_path_like_id_is_refused(af_home, msg_id):
    put("claude-ai", "private")
    put("claude-ai", "outside", folder=inbox.home(), id="../../secret")
    assert refused(msg_id)


def test_inbox_open_cuts_at_the_cap_and_counts_what_is_left_out(af_home):
    msg_id = put("claude-ai", "é" * 20_000)
    text = opened(msg_id)
    left = int(re.search(r"(\d+) bytes left out", text)[1])
    assert len(text.encode()) <= CAP and text.count("é") * 2 + left == 40_000 and text.count("é") > 7_000
    assert "left out" not in opened(put("claude-ai", "short"))


def test_the_new_tool_and_filters_are_listed(af_home):
    server = desktop_inbox_mcp.DesktopMailbox(io.StringIO())
    tools = {t["name"]: t["inputSchema"] for t in server.list_tools({})["tools"]}
    assert tools["inbox_open"]["required"] == ["from", "msg_id"]
    assert {"sender", "since"} <= set(tools["inbox_read"]["properties"])
    assert tools["inbox_read"]["required"] == ["from"]


def test_the_tool_texts_say_when_to_open_a_message():
    server = desktop_inbox_mcp.DesktopMailbox(io.StringIO())
    texts = {t["name"]: t["description"] for t in server.list_tools({})["tools"]}
    for phrase in (
        "Open when the user asks about that message",
        "asks for a summary or everything new (open each new one)",
        "the preview cannot answer",
        "shows a request or decision cut short",
        "Otherwise answer from inbox_read's list",
        "usage limit",
    ):
        assert phrase in texts["inbox_open"]
    assert "Answer from this list unless a case in inbox_open's description applies" in texts["inbox_read"]
    assert "as inbox_open's description says" in server.initialize({})["instructions"]


# ------------------------------------------------------------------ filters
def test_since_a_time_lists_only_newer_items(af_home):
    old, new = put("claude-ai", "old", created=at(10)), put("claude-ai", "new", created=at(12))
    old_reply, new_reply = reply("old", created=at(10)), reply("new", created=at(12))
    everything = [old, new, old_reply, new_reply]
    assert listed(read(since="2027-01-01T11:00Z"), everything) == [new, new_reply]
    assert inbox.counts("claude-ai")["pending"] == 1 and seen() == [new_reply]  # what was not listed stays new
    for since in ("2027-01-01T18:00:00+07:00", "2027-01-01 11:00:00.5"):
        assert listed(read(since=since, include_old=True), everything) == [new_reply]
    assert listed(read(), everything) == [old, old_reply]
    assert "No new messages" in read(since="2027-01-02")


def test_since_a_msg_id_lists_only_newer_items(af_home):
    first, second, third = (reply(f"r{h}", created=at(h)) for h in (9, 10, 11))
    assert listed(read(since=first, include_old=True), [first, second, third]) == [second, third]
    error, text = call("inbox_send", to="proj/planner", text="question")
    (sent,) = inbox.claim_pending("proj/planner")  # delivered to a session: still a known id
    answer = reply("the answer")
    assert not error and listed(read(since=sent["id"], include_old=True), [third, answer]) == [answer]


def test_sender_lists_only_that_address_and_leaves_the_rest_new(af_home):
    wanted, other = put("claude-ai", "a", sender="proj/planner"), put("claude-ai", "b", sender="proj/reviewer")
    mine, theirs = reply("a", sender="proj/planner"), reply("b", sender="proj/reviewer")
    text = read(sender=" proj/planner ")
    assert listed(text, [wanted, other, mine, theirs]) == [wanted, mine]
    text = read()
    assert listed(text, [wanted, other, mine, theirs]) == [other, theirs]
    assert listed(read(sender="proj/reviewer", include_old=True), [mine, theirs]) == [theirs]
    assert "No new messages" in read(sender="proj/nobody")


def test_a_filtered_first_read_keeps_history_as_history(af_home):
    old = [reply(f"r{i}") for i in range(25)]
    two = [reply("x", sender="proj/reviewer") for _ in range(2)]
    assert listed(read(sender="proj/reviewer"), two) == two
    text = read()
    assert listed(text, old) == old[-18:] and listed(text, two) == []  # the 20 newest, minus the two shown


@pytest.mark.parametrize(
    "bad",
    [
        {"sender": "../x"},
        {"sender": "a/b/c"},
        {"sender": ""},
        {"sender": 7},
        {"since": "yesterday"},
        {"since": ""},
        {"since": "2027-13-01"},
        {"since": "2027-01-01T25:00Z"},
        {"since": 7},
        {"since": "20270101T000000.000000000-abcdef"},
        {"since": "../x"},
    ],
)
def test_a_bad_filter_value_is_an_error_and_moves_nothing(af_home, bad):
    put("claude-ai", "waiting")
    reply("unread")
    error, text = call("inbox_read", **bad)
    assert error and "waiting" not in text and next(iter(bad)) in text.removeprefix(inbox.PREAMBLE)
    assert inbox.counts("claude-ai")["pending"] == 1 and seen() is None
