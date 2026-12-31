"""Shared role addresses (#92): a dispatch job has its own role, and the bridge never guesses between sessions.

Cards are written by the real card hook and sockets are fakes (tests/bridge_fakes.py); claude is a fake that
records the two variables dispatch.py sets.
"""

import json
import logging
import os
import time
from pathlib import Path

import pytest
from bridge_fakes import ADDRESS, card, load, pending
from helpers import fake_claude

from agentflow import claude_bin, inbox, inbox_bridge, session_card

dispatch = load("dispatch", "dispatch_roles")
cards_hook = load("session_hook", "session_hook_roles")
inbox_hook = load("inbox_hook", "inbox_hook_roles")
sessions = load("agent_sessions", "agent_sessions_roles")

JOB = "proj/job-handoff-89"
JOB_ENV = {"AGENTFLOW_ROLE": "job-handoff-89", "AGENTFLOW_HEADLESS": "1"}


def transcript(folder, entrypoint):
    path = folder / f"{entrypoint}.jsonl"
    path.write_text(json.dumps({"type": "user", "entrypoint": entrypoint}) + "\n")
    return str(path)


def start(repo, sid, socket, env=None, event="SessionStart", **data):
    """Write a session's card the way Claude Code does: through the card hook."""
    data = {"hook_event_name": event, "session_id": sid, "cwd": str(repo), **data}
    cards_hook.run(data, env={"CLAUDE_CODE_MESSAGING_SOCKET": str(socket.path), **(env or {})})


def prompt(repo, sid, event="UserPromptSubmit", **data):
    """Run the inbox hook; return the text it adds to the session, or ''."""
    out = inbox_hook.run({"hook_event_name": event, "session_id": sid, "cwd": str(repo), **data})
    if not out:
        return ""
    return out.get("reason") or out["hookSpecificOutput"]["additionalContext"]


# ------------------------------------------------------------------ dispatch.py names each job
@pytest.fixture
def job(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_BIN", str(fake_claude(tmp_path)))
    claude_bin.find_claude.cache_clear()
    monkeypatch.setenv("FAKE_CLAUDE_ENV_FILE", str(tmp_path / "env.json"))
    monkeypatch.setenv("AGENTFLOW_ROLE", "planner")  # the dispatcher's own role must not reach the job
    monkeypatch.setattr(dispatch, "CONFIG", tmp_path / "cfg.json")
    monkeypatch.setattr(dispatch, "notify", lambda url, payload: None)
    monkeypatch.chdir(tmp_path)

    def run(name, *extra):
        handoff = tmp_path / name
        handoff.write_text("do the thing")
        with pytest.raises(SystemExit) as code:
            dispatch.main([str(handoff), *extra])
        assert code.value.code == 0
        return json.loads((tmp_path / "env.json").read_text())

    yield run
    claude_bin.find_claude.cache_clear()


def test_dispatch_gives_each_job_its_own_role_and_reports_it(job, capsys):
    assert job("handoff-89.txt") == JOB_ENV
    report = json.loads(capsys.readouterr().out)
    assert report["role"] == "job-handoff-89"
    assert json.loads(Path(report["report_path"]).read_text())["role"] == "job-handoff-89"
    assert job("handoff-89-fix.txt", "--resume", "s1")["AGENTFLOW_ROLE"] == "job-handoff-89-fix"


@pytest.mark.parametrize(
    ("name", "role"), [("Việc số 9.txt", "job-Vi-c-s-9"), ("việc.txt", "job-vi-c"), ("ệ.txt", "job-unknown")]
)
def test_any_handoff_name_makes_a_usable_role(job, name, role):
    assert job(name)["AGENTFLOW_ROLE"] == role
    inbox.parse_address(f"proj/{role}")


# ------------------------------------------------------------------ the bridge and headless sessions
def test_a_role_message_skips_a_headless_job_at_the_shared_role(git_repo, af_home, listen, other_pid):
    """A job whose role was overridden (settings env) or never set still must not take the planner's mail."""
    panel, headless = listen(), listen(other_pid)
    start(git_repo, "panel", panel)
    start(git_repo, "headless", headless, env={"AGENTFLOW_HEADLESS": "1"})
    inbox.send(ADDRESS, "for a person", sender="owner")
    assert [sid for _, sid in inbox_bridge.deliver(ADDRESS)] == ["panel"]
    assert headless.messages() == []


@pytest.mark.parametrize("seen_by_the_card", [True, False])
def test_a_hand_run_claude_p_is_recognised_by_its_transcript(git_repo, af_home, listen, tmp_path, seen_by_the_card):
    headless = listen()
    path = transcript(tmp_path, "sdk-cli") if seen_by_the_card else str(tmp_path / "later.jsonl")
    start(git_repo, "headless", headless, transcript_path=path)
    if not seen_by_the_card:  # the transcript had no row yet when the card was written
        (tmp_path / "later.jsonl").write_text(json.dumps({"entrypoint": "sdk-cli"}) + "\n")
    inbox.send(ADDRESS, "for a person", sender="owner")
    assert inbox_bridge.deliver(ADDRESS) == [] and pending() == 1 and headless.messages() == []


def test_a_job_receives_its_own_role_and_its_session_id(git_repo, af_home, listen):
    session = listen()
    start(git_repo, "job-sid", session, env=JOB_ENV)
    inbox.send(JOB, "by role", sender="owner")
    inbox.send("job-sid", "by id", sender="owner")
    assert inbox_bridge.deliver(JOB) and inbox_bridge.deliver("job-sid")
    assert len(session.messages()) == 2


def test_a_session_id_reaches_a_headless_job_at_the_shared_role(git_repo, af_home, listen):
    session = listen()
    start(git_repo, "headless", session, env={"AGENTFLOW_HEADLESS": "1"})
    inbox.send("headless", "by id", sender="owner")
    assert inbox_bridge.deliver("headless") and len(session.messages()) == 1


def test_a_fix_round_is_reached_at_its_new_role(git_repo, af_home, listen):
    """The card still records the first round's address; the job's role is what counts."""
    session = listen()
    start(git_repo, "job-sid", session, env=JOB_ENV)
    inbox.register("job-sid", JOB, via="socket")
    start(git_repo, "job-sid", session, env={**JOB_ENV, "AGENTFLOW_ROLE": "job-handoff-89-fix"})
    inbox.send(f"{JOB}-fix", "round two", sender="owner")
    assert inbox_bridge.deliver(f"{JOB}-fix")


def test_an_interactive_resume_of_a_job_is_interactive_again(git_repo, af_home, listen):
    session = listen()
    start(git_repo, "s1", session, env={"AGENTFLOW_HEADLESS": "1"})
    start(git_repo, "s1", session, source="resume")
    inbox.send(ADDRESS, "for a person", sender="owner")
    assert inbox_bridge.deliver(ADDRESS)


# ------------------------------------------------------------------ the hook and headless sessions
@pytest.mark.parametrize("event", ["UserPromptSubmit", "Stop"])
def test_the_hook_gives_a_headless_job_no_shared_role_mail(git_repo, af_home, monkeypatch, event):
    monkeypatch.setenv("AGENTFLOW_HEADLESS", "1")  # no card yet: the card hook runs in parallel
    inbox.send(ADDRESS, "for a person", sender="owner")
    inbox.send("headless", "for this job", sender="owner")
    text = prompt(git_repo, "headless", event)
    assert "for this job" in text and "for a person" not in text and pending() == 1


def test_the_hook_knows_a_hand_run_claude_p_from_its_transcript(git_repo, af_home, tmp_path):
    inbox.send(ADDRESS, "for a person", sender="owner")
    assert prompt(git_repo, "h1", transcript_path=transcript(tmp_path, "sdk-cli")) == "" and pending() == 1
    assert "for a person" in prompt(git_repo, "p1", transcript_path=transcript(tmp_path, "claude-vscode"))


def test_the_hook_gives_a_job_its_own_role(git_repo, af_home, monkeypatch):
    for name, value in JOB_ENV.items():
        monkeypatch.setenv(name, value)
    inbox.send(JOB, "for this job", sender="owner")
    assert "for this job" in prompt(git_repo, "job-sid")


# ------------------------------------------------------------------ several sessions on one address
def two_interactive(repo, listen, other_pid):
    one, two = listen(), listen(other_pid)
    start(repo, "one", one)
    start(repo, "two", two)
    return one, two


def test_an_ambiguous_role_stays_pending_and_is_logged(git_repo, af_home, listen, other_pid, caplog):
    one, two = two_interactive(git_repo, listen, other_pid)
    inbox.send(ADDRESS, "which of you", sender="owner")
    with caplog.at_level(logging.WARNING):
        assert inbox_bridge.deliver(ADDRESS) == []
    assert pending() == 1 and one.messages() == [] and two.messages() == []
    assert f"{ADDRESS} is shared by 2 live sessions (one, two)" in caplog.text
    assert "which of you" in prompt(git_repo, "two")  # the fallback: whoever prompts next


def test_a_session_id_is_never_ambiguous(git_repo, af_home, listen, other_pid):
    one, two = two_interactive(git_repo, listen, other_pid)
    inbox.send("two", "only you", sender="owner")
    assert [sid for _, sid in inbox_bridge.deliver("two")] == ["two"]
    assert one.messages() == [] and len(two.messages()) == 1


def test_an_ended_or_dead_session_does_not_make_a_role_ambiguous(git_repo, af_home, listen, other_pid):
    one, two = two_interactive(git_repo, listen, other_pid)
    two.close()  # its socket file stays, nobody listens
    inbox.send(ADDRESS, "hi", sender="owner")
    assert [sid for _, sid in inbox_bridge.deliver(ADDRESS)] == ["one"]
    start(git_repo, "two", two, event="SessionEnd")
    inbox.send(ADDRESS, "hi again", sender="owner")
    assert [sid for _, sid in inbox_bridge.deliver(ADDRESS)] == ["one"]


# ------------------------------------------------------------------ scripts/agent_sessions.py
def listing(capsys, *argv):
    assert sessions.main(list(argv)) == 0
    return capsys.readouterr().out


def test_agent_sessions_marks_shared_addresses(git_repo, af_home, listen, other_pid, capsys):
    one, job_socket, two = listen(), listen(folder=f"cc-socks-{os.getuid()}"), listen(other_pid)
    start(git_repo, "one", one)
    start(git_repo, "job-sid", job_socket, env=JOB_ENV)
    assert "(shared)" not in listing(capsys)
    start(git_repo, "two", two)
    assert listing(capsys).count("proj/implementer (shared)") == 2
    marked = {c["session_id"]: c["shared_address"] for c in json.loads(listing(capsys, "--json"))}
    assert marked == {"one": True, "two": True, "job-sid": False}


def test_sessions_without_a_socket_share_an_address_while_open(af_home, capsys):
    """The hook can hand them the same mail, so they are marked although the bridge reaches neither."""
    for sid in ("a", "b"):
        session_card.update(sid, project="proj", role="planner")
    session_card.update("old", project="proj", role="planner", now=time.time() - session_card.STALE_AFTER_S - 60)
    session_card.update("headless", project="proj", role="planner", surface="sdk")
    out = listing(capsys)
    assert out.count("proj/planner (shared)") == 2


def test_sockets_of_a_machine_that_is_not_here_are_judged_by_the_card(af_home, tmp_path, capsys):
    """The claude.ai session's VM reads the cards but has none of the Mac's socket folders."""
    for sid in ("a", "b"):
        card(sid, tmp_path / "gone" / f"{sid}.sock", project="proj")
    assert listing(capsys).count("proj/implementer (shared)") == 2


def test_one_session_is_not_shared_with_an_ended_one(af_home, listen, capsys):
    session = listen()
    card("live", session.path, project="proj")
    card("done", session.path, project="proj", ended="2026-12-31T00:00:00+00:00")
    assert "(shared)" not in listing(capsys)
