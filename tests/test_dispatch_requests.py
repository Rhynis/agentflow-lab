"""Dispatch requests (#90): which messages become pending requests, and why the others are rejected."""

import hashlib
import json
import os
import stat

import pytest
from bridge_fakes import card
from f4_fakes import decide, load_cli, make_world

from agentflow import dispatch_policy, inbox


@pytest.fixture
def world(tmp_path, monkeypatch):
    return make_world(tmp_path, monkeypatch)


@pytest.fixture
def cli():
    return load_cli()


def scan(cli, capsys):
    assert cli.main(["list"]) == 0
    return capsys.readouterr().out


def test_f4_is_off_without_a_policy(world, cli, capsys):
    msg_id = world.send()
    assert "F4 is off" in scan(cli, capsys)
    assert (world.home / "inbox/proj/dispatch" / f"{msg_id}.json").exists()  # left where it was
    assert not (world.private / "dispatch-requests").exists()
    assert "F4 is off" in decide(cli, capsys, "approve", msg_id, code=1)["reason"]
    assert world.calls() == []


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o660, 0o400])
def test_a_policy_that_is_not_mode_0600_is_refused(world, cli, capsys, mode):
    world.policy(mode=mode)
    msg_id = world.send()
    assert cli.main(["list"]) == 1
    assert "mode" in capsys.readouterr().out
    assert (world.home / "inbox/proj/dispatch" / f"{msg_id}.json").exists()


def test_a_symlinked_or_foreign_policy_is_refused(world, monkeypatch, tmp_path):
    path = world.policy()
    real = tmp_path / "elsewhere.json"
    path.rename(real)
    path.symlink_to(real)
    with pytest.raises(dispatch_policy.PolicyError, match="cannot open"):
        dispatch_policy.load()
    path.unlink()
    real.rename(path)
    other = os.getuid() + 1
    monkeypatch.setattr(dispatch_policy.os, "getuid", lambda: other)
    with pytest.raises(dispatch_policy.PolicyError, match="not by this user"):
        dispatch_policy.load()


@pytest.mark.parametrize(
    ("override", "why"),
    [
        ({"senders": "claude-ai"}, "senders"),
        ({"projects": {"proj": "relative/path"}}, "projects"),
        ({"handoff_dirs": []}, "handoff_dirs"),
        ({"branch_pattern": "("}, "branch_pattern"),
        ({"max_concurrent": 0}, "max_concurrent"),
        ({"daily_cap": True}, "daily_cap"),
        ({"auto_approve": True}, "unknown key.*auto_approve"),
        ({"extra_allow": ["Bash"]}, "unknown key"),
    ],
)
def test_a_bad_policy_turns_f4_off(world, override, why):
    world.policy(**override)
    with pytest.raises(dispatch_policy.PolicyError, match=why):
        dispatch_policy.load()


def test_policy_defaults(world):
    assert dispatch_policy.load() is None
    world.policy()
    policy = dispatch_policy.load()
    assert policy and policy.max_timeout_min == 90 and not hasattr(policy, "auto_approve")


def test_a_valid_request_waits_for_approval(world, cli, capsys):
    world.policy()
    msg_id = world.send()
    out = scan(cli, capsys)
    digest = hashlib.sha256(world.handoff.read_bytes()).hexdigest()
    for text in (msg_id, "claude-ai", "feat-new", str(world.handoff), digest):
        assert text in out
    assert world.state(msg_id) == "pending"
    assert inbox.counts("proj/dispatch") == {"pending": 0, "delivered": 1, "rejected": 0}
    record = world.private / "dispatch-requests/pending" / f"{msg_id}.json"
    assert stat.S_IMODE(record.stat().st_mode) == 0o600
    assert [(e["event"], e["id"], e["sender"]) for e in world.audit()] == [("requested", msg_id, "claude-ai")]
    assert world.calls() == [] and not (world.repo / ".worktrees/new").exists()
    assert msg_id in scan(cli, capsys) and len(world.audit()) == 1  # listing again records nothing new


@pytest.mark.parametrize("branch", ["feat-new", "bad branch"])
def test_the_answer_wakes_the_session_that_sent_the_request(world, cli, capsys, listen, branch):
    session = listen()
    card("s1", session.path, address="proj/planner")
    world.policy()
    msg = {**inbox.new_message("claude-ai", "proj/dispatch", world.body(branch=branch)), "from_session": "s1"}
    inbox.write_atomic(inbox.inbox_dir("proj/dispatch"), f"{msg['id']}.json", msg)
    scan(cli, capsys)
    if world.state(msg["id"]) == "pending":
        decide(cli, capsys, "deny", msg["id"])
    (line,) = session.messages()
    assert msg["id"] in line["message"]["content"] and "status" in line["message"]["content"]


def rejected(world, cli, capsys, body=None, **send):
    """Send one request, scan, and return why it was rejected."""
    msg_id = world.send(body, **send)
    scan(cli, capsys)
    assert world.state(msg_id) is None
    assert [e["event"] for e in world.audit() if e["id"] == msg_id] == ["rejected"]
    reason = world.reasons(send.get("to", "proj/dispatch"))
    assert reason and world.audit()[-1]["reason"] in reason
    return reason


def test_a_sender_that_is_not_allowed_is_rejected_without_a_reply(world, cli, capsys):
    world.policy()
    assert "sender 'mallory' is not allowed" in rejected(world, cli, capsys, sender="mallory")
    assert world.replies("mallory") == []


def test_a_project_that_is_not_allowed_is_rejected(world, cli, capsys):
    world.policy()
    assert "project 'nope' is not allowed" in rejected(world, cli, capsys, to="nope/dispatch")


def test_a_rejection_is_answered(world, cli, capsys):
    world.policy()
    msg_id = world.send(world.body(branch="release"))
    scan(cli, capsys)
    [reply] = world.replies()
    assert reply["status"] == "rejected" and reply["reply_to"] == msg_id and "branch" in reply["reason"]


@pytest.mark.parametrize(
    ("body", "why"),
    [
        ("please start a job", "not a JSON object"),
        ('["handoff"]', "not a JSON object"),
        ("[" * 50_000, "not a JSON object"),
        ('{"timeout_min": ' + "9" * 5_000 + "}", "not a JSON object"),
        ('{"handoff": "/x", "worktree": "w"}', "missing field(s): branch"),
    ],
)
def test_a_body_that_is_not_a_request_is_rejected(world, cli, capsys, body, why):
    world.policy()
    assert why in rejected(world, cli, capsys, body)


@pytest.mark.parametrize(
    ("override", "why"),
    [
        ({"allow": ["Bash"]}, "unknown field(s): allow"),
        ({"handoff": 7}, "handoff must be a string"),
        ({"handoff": "handoffs/handoff-7.txt"}, "absolute path"),
        ({"handoff": "/no/such/handoff.txt"}, "hand-off not found"),
        ({"handoff": "/tmp/a\nb"}, "control character"),
        ({"branch": "release-1"}, "does not match the policy pattern"),
        ({"branch": "feat-a; touch pwned"}, "does not match the policy pattern"),
        ({"worktree": "../escape"}, "worktree"),
        ({"worktree": "-f"}, "worktree"),
        ({"worktree": "has space"}, "worktree"),
        ({"timeout_min": 0}, "timeout_min"),
        ({"timeout_min": "10"}, "timeout_min"),
        ({"timeout_min": True}, "timeout_min"),
        ({"timeout_min": 91}, "timeout_min"),
        ({"sha256": "0" * 64}, "unknown field(s): sha256"),
    ],
)
def test_each_bad_field_is_rejected(world, cli, capsys, override, why):
    world.policy()
    assert why in rejected(world, cli, capsys, world.body(**override))
    assert not (world.repo / "pwned").exists()


@pytest.mark.parametrize("branch", ["main", "master", "-b", "feat..x", "feat/", "a b", "x.lock", "@{1}"])
def test_unsafe_branch_names_are_refused_even_when_the_pattern_allows_them(world, cli, capsys, branch):
    world.policy(branch_pattern=".*")
    assert "branch" in rejected(world, cli, capsys, world.body(branch=branch))


def test_the_worktree_pattern_of_the_policy_applies(world, cli, capsys):
    world.policy(worktree_pattern="job-[0-9]+")
    assert "worktree" in rejected(world, cli, capsys, world.body(worktree="new"))


def test_the_handoff_must_resolve_inside_an_allowed_folder(world, cli, capsys, tmp_path):
    world.policy()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    (world.handoffs / "link.txt").symlink_to(outside)
    for path in (outside, world.handoffs / "link.txt", world.handoffs / ".." / "outside.txt"):
        assert "not inside an allowed hand-off folder" in rejected(world, cli, capsys, world.body(handoff=str(path)))


def test_the_handoff_must_be_a_small_regular_file(world, cli, capsys):
    world.policy()
    (world.handoffs / "sub").mkdir()
    assert "not a regular file" in rejected(world, cli, capsys, world.body(handoff=str(world.handoffs / "sub")))
    big = world.handoffs / "big.txt"
    big.write_bytes(b"x" * (dispatch_policy.MAX_HANDOFF_BYTES + 1))
    assert "larger than" in rejected(world, cli, capsys, world.body(handoff=str(big)))


def test_a_message_file_that_fails_the_inbox_checks_is_rejected(world, cli, capsys):
    world.policy()
    path = inbox.send("proj/dispatch", world.body(), sender="claude-ai")
    path.chmod(0o666)
    scan(cli, capsys)
    assert "world-writable" in world.reasons()


@pytest.mark.parametrize("bad_id", ["../../evil", "a b", ""])
def test_a_message_id_that_is_not_a_file_name_is_rejected(world, cli, capsys, bad_id):
    world.policy()
    path = inbox.send("proj/dispatch", world.body(), sender="claude-ai")
    path.write_text(json.dumps({**json.loads(path.read_text()), "id": bad_id}))
    scan(cli, capsys)
    assert "bad message id" in world.reasons()
    assert not list(world.home.parent.rglob("evil*"))


def test_an_odd_created_time_does_not_stop_the_scan(world, cli, capsys):
    world.policy()
    path = inbox.send("proj/dispatch", world.body(), sender="claude-ai")
    msg = {**json.loads(path.read_text()), "created": "\ud800\x1b[2J" + "x" * 500}
    path.write_text(json.dumps(msg))  # a lone surrogate cannot be written back as UTF-8
    assert "\x1b" not in scan(cli, capsys)
    assert world.state(msg["id"]) == "pending"


def test_a_message_id_seen_before_is_rejected(world, cli, capsys):
    world.policy()
    path = inbox.send("proj/dispatch", world.body(), sender="claude-ai")
    copy = path.read_text()
    scan(cli, capsys)
    path.write_text(copy)
    path.chmod(0o600)
    scan(cli, capsys)
    assert "duplicate" in world.reasons()
