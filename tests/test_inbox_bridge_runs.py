"""The socket bridge: claiming a message once, and when it runs (agent_send.py, scripts/inbox_bridge.py)."""

import io
import subprocess
import sys
import threading
import time

from bridge_fakes import ADDRESS, SCRIPTS, card, claims, dead_pid, load, pending

from agentflow import inbox, inbox_bridge

send = load("agent_send")
cli = load("inbox_bridge", "inbox_bridge_cli")


# ------------------------------------------------------------------ claiming
def test_two_bridge_runs_never_deliver_one_message_twice(af_home, listen):
    session = listen()
    card("s1", session.path)
    sent = {inbox.send(ADDRESS, f"m{i}", sender="owner").stem for i in range(20)}
    start = threading.Barrier(4)
    done, hooked = [], []

    def bridge():
        start.wait()
        done.extend(msg_id for msg_id, _ in inbox_bridge.deliver(ADDRESS))

    def hook():
        start.wait()
        hooked.extend(m["id"] for m in inbox.claim_pending(ADDRESS))

    threads = [threading.Thread(target=f) for f in (bridge, bridge, bridge, hook)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert sorted(done + hooked) == sorted(sent)  # each once, by exactly one reader
    assert len(session.messages()) == len(done)
    assert inbox.counts(ADDRESS)["delivered"] == 20 and not claims()


def test_a_claimed_message_is_hidden_from_other_readers(af_home):
    path = inbox.send(ADDRESS, "in flight", sender="owner")
    taken = inbox.claim(path)
    assert taken is not None and inbox.claim(path) is None
    assert inbox.claim_pending(ADDRESS) == [] and pending() == 0


def test_a_claim_left_by_a_dead_process_returns_to_pending(af_home, listen):
    path = inbox.send(ADDRESS, "stranded", sender="owner")
    path.rename(path.with_name(f"{path.name}.claim.{dead_pid()}"))
    assert [m["body"] for m in inbox.claim_pending(ADDRESS)] == ["stranded"]
    path = inbox.send(ADDRESS, "stranded again", sender="owner")
    path.rename(path.with_name(f"{path.name}.claim.{dead_pid()}"))
    session = listen()
    card("s1", session.path)
    assert inbox_bridge.pending_addresses() == [ADDRESS]
    assert inbox_bridge.deliver(ADDRESS) and not claims()


def test_a_file_taken_by_another_reader_is_never_rejected(af_home):
    path = inbox.inbox_dir(ADDRESS) / "moved.json"
    assert inbox.read_checked(path, ADDRESS) == (None, inbox.GONE)
    inbox.reject(path, inbox.GONE)
    assert not (path.parent / "rejected").exists()


# ------------------------------------------------------------------ when it runs
def test_agent_send_delivers_in_the_same_command(af_home, listen, capsys):
    session = listen()
    card("s1", session.path)
    assert send.main(["--to", ADDRESS, "now"]) == 0
    assert "through the socket of session s1" in capsys.readouterr().out
    assert len(session.messages()) == 1 and pending() == 0


def test_agent_send_keeps_the_message_when_the_bridge_fails(af_home, capsys, monkeypatch):
    def fail(_address):
        raise OSError("disk trouble")

    monkeypatch.setattr(inbox_bridge, "deliver", fail)
    assert send.main(["--to", ADDRESS, "kept"]) == 0
    assert "stays pending: disk trouble" in capsys.readouterr().err and pending() == 1


def test_agent_send_without_a_live_session_behaves_as_before(af_home, socket_base, capsys):
    assert send.main(["--to", ADDRESS], stdin=io.StringIO("x\n")) == 0
    out, err = capsys.readouterr()
    assert out.startswith("Sent: inbox/proj/implementer/") and "socket" not in out and err == ""
    assert pending() == 1


def test_one_pass_serves_every_address_including_a_hand_written_file(af_home, listen, other_pid):
    """A file written through the claude.ai desktop mount is just a file: a later bridge run picks it up."""
    one, two = listen(), listen(other_pid)
    card("s1", one.path)
    card("s2", two.path, address="s2")
    inbox.send(ADDRESS, "a", sender="claude-ai")
    inbox.send("s2", "b", sender="claude-ai")
    assert inbox_bridge.pending_addresses() == [ADDRESS, "s2"]
    assert cli.main([]) == 0
    assert len(one.messages()) == 1 and len(two.messages()) == 1
    assert inbox_bridge.pending_addresses() == []


def test_watch_delivers_what_appears_and_logs_each_refusal_once(af_home, listen, caplog, other_pid):
    stop = threading.Event()
    bad, good = listen(), listen(other_pid)
    bad.path.chmod(0o666)
    card("good", good.path, ago=1)
    card("bad", bad.path)
    thread = threading.Thread(target=inbox_bridge.watch, args=(stop, 0.05))
    thread.start()
    try:
        for body in ("first", "second"):
            inbox.send(ADDRESS, body, sender="claude-ai")
            deadline = time.monotonic() + 10
            while pending() and time.monotonic() < deadline:
                time.sleep(0.05)
    finally:
        stop.set()
        thread.join(timeout=10)
    assert len(good.messages()) == 2 and not thread.is_alive()
    assert caplog.text.count("socket mode 0666") == 1


def test_watch_survives_a_failing_pass(af_home, monkeypatch, caplog):
    stop = threading.Event()

    def fail(_note):
        stop.set()
        raise OSError("boom")

    monkeypatch.setattr(inbox_bridge, "deliver_all", fail)
    inbox_bridge.watch(stop, 0.01)
    assert "inbox bridge pass failed" in caplog.text


def test_cli_watch_stops_on_ctrl_c(af_home, monkeypatch):
    seen = []

    def interrupted(stop, interval, each_pass=None):
        seen.append(interval)
        raise KeyboardInterrupt

    monkeypatch.setattr(inbox_bridge, "watch", interrupted)
    assert cli.main(["--watch", "--interval", "7"]) == 0 and seen == [7.0]


def test_cli_runs_as_a_plain_script(af_home):
    run = subprocess.run(
        [sys.executable, str(SCRIPTS / "inbox_bridge.py")], capture_output=True, text=True, check=False, timeout=30
    )
    assert run.returncode == 0, run.stderr
