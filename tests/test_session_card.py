import json
import os
import stat
import threading
import time

import pytest

from agentflow import inbox, session_card
from dashboard.sessions.claude import ClaudeParser
from dashboard.sessions.model import Session

T0 = 1_800_000_000.0


def mode(p):
    return stat.S_IMODE(p.stat().st_mode)


# ------------------------------------------------------------------ merge rules
def test_update_writes_0600_card_in_0700_folder(af_home):
    assert session_card.update("s1", model="claude-opus-4-8", now=T0)
    path = af_home / "sessions" / "s1.json"
    assert mode(path) == 0o600 and mode(path.parent) == 0o700 and mode(af_home) == 0o700
    assert not [p for p in path.parent.iterdir() if p.name.endswith(".tmp")]
    card = session_card.read("s1")
    assert card["session_id"] == "s1" and card["model"] == "claude-opus-4-8"
    assert card["started"] == card["updated"] == session_card.iso(T0)
    assert set(card) == set(session_card.FIELDS)


def test_missing_fields_never_erase_known_ones(af_home):
    session_card.update("s1", model="m1", effort="high", permission_mode="plan", now=T0)
    session_card.update("s1", model=None, effort="", permission_mode="default", now=T0 + 1)
    card = session_card.read("s1")
    assert (card["model"], card["effort"], card["permission_mode"]) == ("m1", "high", "default")
    assert card["started"] == session_card.iso(T0) and card["updated"] == session_card.iso(T0 + 1)


def test_clear_erases_only_the_named_fields(af_home):
    session_card.update("s1", ended="x", end_reason="other", model="m1", now=T0)
    assert session_card.update("s1", clear=("ended", "end_reason"), now=T0 + 1)
    card = session_card.read("s1")
    assert card["ended"] is None and card["end_reason"] is None and card["model"] == "m1"
    assert not session_card.update("s1", clear=("ended",), now=T0 + 2)  # nothing left to clear


def test_unchanged_update_is_skipped_until_refresh(af_home):
    session_card.update("s1", model="m1", now=T0)
    path = af_home / "sessions" / "s1.json"
    before = path.stat().st_mtime_ns
    assert not session_card.update("s1", model="m1", now=T0 + session_card.REFRESH_S - 1)
    assert path.stat().st_mtime_ns == before
    assert session_card.update("s1", model="m1", now=T0 + session_card.REFRESH_S)
    assert session_card.read("s1")["updated"] == session_card.iso(T0 + session_card.REFRESH_S)


def test_unknown_field_and_bad_id_are_refused(af_home):
    with pytest.raises(ValueError, match="unknown card field"):
        session_card.update("s1", prompt="secret text")
    for bad in ("../x", "a/b", "", "delivered"):
        with pytest.raises(ValueError):
            session_card.update(bad, model="m")
        assert session_card.read(bad) is None
    assert session_card.read("nobody") is None


def test_parallel_updates_keep_every_field(af_home):
    names = ["model", "effort", "permission_mode", "surface", "role", "branch", "project", "worktree"]
    threads = [threading.Thread(target=session_card.update, args=("s1",), kwargs={n: f"v-{n}"}) for n in names]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    card = session_card.read("s1")
    assert all(card[n] == f"v-{n}" for n in names)


def test_unsafe_or_broken_files_read_as_no_card(af_home, tmp_path):
    folder = inbox.ensure_dir(af_home / "sessions")
    (folder / "bad.json").write_text("{oops")
    (folder / "list.json").write_text("[1]")
    (folder / "big.json").write_text(json.dumps({"session_id": "big", "name": "x" * session_card.MAX_BYTES}))
    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps({"session_id": "link", "model": "m"}))
    os.symlink(target, folder / "link.json")
    for sid in ("bad", "list", "big", "link"):
        assert session_card.read(sid) is None
    assert session_card.list_cards() == []


def test_legacy_inbox_fields_are_readable(af_home):
    folder = inbox.ensure_dir(af_home / "sessions")
    (folder / "old.json").write_text(json.dumps({"session_id": "old", "address": "qiki/planner", "via": "hook", "pid": 1}))
    card = session_card.read("old")
    assert card["inbox_address"] == "qiki/planner" and card["inbox_via"] == "hook" and "pid" not in card
    assert inbox.status("old")["address"] == "qiki/planner"


def test_legacy_address_fills_missing_project_and_role(af_home):
    folder = inbox.ensure_dir(af_home / "sessions")
    (folder / "old.json").write_text(json.dumps({"session_id": "old", "address": "Gasbot/implementer", "via": "hook"}))
    card = session_card.read("old")
    assert (card["project"], card["role"]) == ("Gasbot", "implementer")
    session_card.update("new", project="agentflow-lab", role="planner", inbox_address="Gasbot/reviewer")
    assert (session_card.read("new")["project"], session_card.read("new")["role"]) == (
        "agentflow-lab",
        "planner",
    )  # hook data wins
    session_card.update("sid", inbox_address="sid")  # a session-id address names no project
    assert session_card.read("sid")["project"] is None and session_card.read("sid")["role"] is None


def test_state_open_stale_ended():
    fresh = {"updated": session_card.iso(T0)}
    limit = session_card.STALE_AFTER_S
    assert session_card.state(fresh, now=T0 + limit) == "open"
    assert session_card.state(fresh, now=T0 + limit + 1) == "stale"
    assert session_card.state(fresh, now=T0 + limit + 1, last_active=T0 + 10) == "open"  # transcript activity counts
    assert session_card.state({}, now=T0) == "stale"  # never updated
    assert session_card.state({**fresh, "ended": session_card.iso(T0)}, now=T0 + 10 * limit) == "ended"


def test_list_cards_newest_first(af_home):
    session_card.update("a", now=T0)
    session_card.update("b", now=T0 + 5)
    (af_home / "sessions" / "c.json").write_text(json.dumps({"model": "no id"}))
    assert [c["session_id"] for c in session_card.list_cards()] == ["b", "a"]


# ------------------------------------------------------------------ inbox writes through the card
def test_register_writes_the_card_with_new_and_old_names(af_home):
    session_card.update("s1", model="m1", now=T0)
    inbox.register("s1", "qiki/planner", via="channel")
    raw = json.loads((af_home / "sessions" / "s1.json").read_text())
    assert raw["inbox_address"] == raw["address"] == "qiki/planner"
    assert raw["inbox_via"] == raw["via"] == "channel"
    assert raw["role"] == "planner" and raw["model"] == "m1" and "pid" not in raw
    inbox.register("s2", "s2", via="hook")
    assert session_card.read("s2")["role"] is None


# ------------------------------------------------------------------ facts from git and the transcript
def test_git_facts(git_repo, tmp_path):
    assert session_card.git_facts(str(git_repo)) == {"project": "proj", "worktree": None, "branch": "main"}
    assert session_card.git_facts(str(git_repo / ".worktrees" / "i37")) == {
        "project": "proj",
        "worktree": "i37",
        "branch": "feat-x",
    }
    plain = tmp_path / "not a repo"
    plain.mkdir()
    assert session_card.git_facts(str(plain)) == {"project": "not-a-repo", "worktree": None, "branch": None}


def _row(**kw):
    return json.dumps({"type": "assistant", "entrypoint": "claude-vscode", "version": "2.1.350", "gitBranch": "main", **kw})


def test_transcript_facts_use_the_newest_main_chain_usage(tmp_path):
    path = tmp_path / "t.jsonl"
    usage_old = {"input_tokens": 1, "cache_read_input_tokens": 1}
    usage_new = {"input_tokens": 100, "cache_creation_input_tokens": 400, "cache_read_input_tokens": 49_500, "output_tokens": 9}
    side = {"input_tokens": 999_999}
    path.write_text(
        "\n".join(
            [
                _row(message={"usage": usage_old}),
                _row(gitBranch="feat-y", message={"usage": usage_new, "content": "never stored"}),
                _row(isSidechain=True, gitBranch="feat-y", message={"usage": side}),
                json.dumps({"type": "user", "message": {"content": "hi"}}),
                "{half a line",
            ]
        )
    )
    facts = session_card.transcript_facts(str(path))
    assert facts == {"surface": "vscode", "claude_code_version": "2.1.350", "branch": "feat-y", "context_tokens": 50_000}
    assert session_card.transcript_facts(str(tmp_path / "missing.jsonl")) == {}


def test_transcript_facts_read_only_the_tail(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text(_row(entrypoint="cli") + "\n" + "x" * 5000 + "\n" + _row(message={}) + "\n")
    facts = session_card.transcript_facts(str(path), max_bytes=300)
    assert facts["surface"] == "vscode" and "context_tokens" not in facts


@pytest.mark.parametrize(
    ("entry", "surface"),
    [
        ("claude-vscode", "vscode"),
        ("cli", "cli"),
        ("sdk-cli", "sdk"),
        ("sdk-py", "sdk"),
        ("desktop", "desktop"),
        ("", None),
        (None, None),
    ],
)
def test_surface_of(entry, surface):
    assert session_card.surface_of(entry) == surface


def test_context_pct():
    assert session_card.context_pct(50_000, 200_000) == 25.0
    assert session_card.context_pct(1, 3) == 33.3
    assert session_card.context_pct(None, 200_000) is None
    assert session_card.context_pct(5, 0) is None
    assert session_card.parse_iso("nope") is None and session_card.parse_iso(None) is None


# ------------------------------------------------------------------ dashboard serialisation
def test_dashboard_merges_card_and_transcript(af_home):
    s = Session("s1", "claude")
    s.model, s.effort, s.entry, s.branch = "claude-opus-4-8", None, "cli", "main"
    s.add_claude_usage("m1", {"input_tokens": 10, "cache_creation_input_tokens": 90, "cache_read_input_tokens": 99_900})
    view = s.public()
    assert view["surface"] == "cli" and view["permission_mode"] is None and view["context_used_pct"] is None
    assert view["ended"] is None and view["card_updated"] is None and view["card_state"] is None
    session_card.update(
        "s1",
        model="claude-sonnet-5",
        effort="xhigh",
        permission_mode="acceptEdits",
        surface="vscode",
        role="planner",
        context_window_size=200_000,
        context_used_pct=12.0,
        claude_code_version="2.1.350",
        ended=session_card.iso(T0),
        end_reason="prompt_input_exit",
    )
    s._card = (float("-inf"), None)  # drop the 2 s cache
    view = s.public()
    assert view["model"] == "claude-opus-4-8"  # the transcript says what actually ran
    assert view["effort"] == "xhigh" and view["permission_mode"] == "acceptEdits"  # the card wins
    assert view["context_used_pct"] == 50.0  # transcript usage over the card's window
    assert view["surface"] == "vscode" and view["role"] == "planner" and view["version"] == "2.1.350"
    assert view["ended"] == session_card.iso(T0) and view["end_reason"] == "prompt_input_exit"
    assert view["card_state"] == "ended"
    json.dumps(view)


def test_dashboard_falls_back_to_the_card(af_home):
    session_card.update("s2", model="claude-sonnet-5", branch="feat-z", context_used_pct=7.5, claude_code_version="2.1.1")
    view = Session("s2", "claude").public()
    assert view["model"] == "claude-sonnet-5" and view["branch"] == "feat-z"
    assert view["context_used_pct"] == 7.5 and view["version"] == "2.1.1" and view["card_state"] == "open"
    folder = af_home / "sessions"
    (folder / "s3.json").write_text(
        json.dumps(
            {
                "session_id": "s3",
                "address": "Gasbot/implementer",
                "updated": session_card.iso(time.time() - 2 * session_card.STALE_AFTER_S),
            }
        )
    )
    old = Session("s3", "claude")
    assert old.public()["card_state"] == "stale" and old.public()["role"] == "implementer"
    old.last_ts, old._card = time.time(), (float("-inf"), None)
    assert old.public()["card_state"] == "open"  # the transcript is active: not stale
    assert Session("s2:agent-1", "claude", parent="s2").public()["model"] is None  # subagents have no card


def test_claude_parser_reads_version():
    store = {}

    class Store:
        def get(self, sid, agent, parent=None):
            return store.setdefault(sid, Session(sid, agent, parent))

    rows = list(
        ClaudeParser([]).rows(Store(), "/p/v1.jsonl", {"type": "user", "sessionId": "v1", "version": "2.1.350", "message": {}})
    )
    assert rows == [] and store["v1"].version == "2.1.350"
