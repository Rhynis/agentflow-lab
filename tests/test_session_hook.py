import importlib.util
import io
import json
import subprocess
import time
from pathlib import Path

from agentflow import session_card

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
T0 = 1_800_000_000.0


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


hook = load("session_hook")
cli = load("agent_sessions")
installer = load("install_hooks")


def transcript(tmp_path, entry="claude-vscode", tokens=50_000):
    path = tmp_path / "sess.jsonl"
    usage = {"input_tokens": tokens, "output_tokens": 5}
    path.write_text(
        json.dumps(
            {"type": "assistant", "entrypoint": entry, "version": "2.1.350", "gitBranch": "main", "message": {"usage": usage}}
        )
        + "\n"
    )
    return path


def event(name, cwd, tpath, **extra):
    """A hook input with the common fields the docs list for every event."""
    return {"hook_event_name": name, "session_id": "sess-c", "transcript_path": str(tpath), "cwd": str(cwd), **extra}


# ------------------------------------------------------------------ scripts/session_hook.py
def test_session_start_records_model_project_and_surface(git_repo, af_home, tmp_path):
    tpath = transcript(tmp_path)
    data = event("SessionStart", git_repo / ".worktrees" / "i37", tpath, source="startup", model="claude-opus-4-8")
    assert hook.run(data, env={"AGENTFLOW_ROLE": "planner"}, now=T0)
    card = session_card.read("sess-c")
    assert card["model"] == "claude-opus-4-8" and card["permission_mode"] is None and card["effort"] is None
    assert (card["project"], card["worktree"], card["branch"], card["role"]) == ("proj", "i37", "feat-x", "planner")
    assert card["surface"] == "vscode" and card["claude_code_version"] == "2.1.350"
    assert card["started"] == session_card.iso(T0) and card["transcript_path"] == str(tpath)
    assert card["context_used_pct"] is None  # no context window known yet


def test_prompt_submit_takes_permission_mode_and_effort_from_env(git_repo, af_home, tmp_path):
    tpath = transcript(tmp_path)
    hook.run(
        event("UserPromptSubmit", git_repo, tpath, permission_mode="plan", prompt="never stored"),
        env={"CLAUDE_EFFORT": "high"},
        now=T0,
    )
    card = session_card.read("sess-c")
    assert card["permission_mode"] == "plan" and card["effort"] == "high"
    assert "never stored" not in (af_home / "sessions" / "sess-c.json").read_text()


def test_pre_tool_use_carries_model_effort_and_window(git_repo, af_home, tmp_path):
    tpath = transcript(tmp_path)
    data = event(
        "PreToolUse",
        git_repo,
        tpath,
        permission_mode="acceptEdits",
        model="claude-opus-4-6[1m]",
        effort={"level": "xhigh"},
        context_window={"context_window_size": 1_000_000},
        tool_name="Bash",
        tool_input={"command": "cat .env"},
    )
    assert hook.run(data, env={"CLAUDE_EFFORT": "low"}, now=T0)
    card = session_card.read("sess-c")
    assert (card["model"], card["effort"], card["permission_mode"]) == ("claude-opus-4-6[1m]", "xhigh", "acceptEdits")
    assert card["context_window_size"] == 1_000_000
    assert "cat .env" not in (af_home / "sessions" / "sess-c.json").read_text()
    assert not hook.run(data, env={}, now=T0 + 1)  # nothing changed: no write


def test_subagent_events_do_not_overwrite_the_session_model(git_repo, af_home, tmp_path):
    tpath = transcript(tmp_path)
    hook.run(event("Stop", git_repo, tpath, model="claude-opus-4-8", effort={"level": "high"}), env={}, now=T0)
    sub = event(
        "PreToolUse", git_repo, tpath, model="claude-haiku-4-5", effort={"level": "low"}, agent_id="a1", agent_type="Explore"
    )
    hook.run(sub, env={"CLAUDE_EFFORT": "low"}, now=T0 + 60)
    card = session_card.read("sess-c")
    assert card["model"] == "claude-opus-4-8" and card["effort"] == "high"


def test_stop_refreshes_context_percent_from_the_transcript(git_repo, af_home, tmp_path):
    tpath = transcript(tmp_path, tokens=50_000)
    data = event("Stop", git_repo, tpath, permission_mode="default", model="m", context_window={"context_window_size": 200_000})
    hook.run(data, env={}, now=T0)
    assert session_card.read("sess-c")["context_used_pct"] == 25.0
    transcript(tmp_path, tokens=100_000)
    hook.run(event("Stop", git_repo, tpath, stop_hook_active=False), env={}, now=T0 + 1)  # window from the card
    assert session_card.read("sess-c")["context_used_pct"] == 50.0


def test_session_end_marks_ended_and_a_new_start_reopens(git_repo, af_home, tmp_path):
    tpath = transcript(tmp_path)
    hook.run(event("SessionStart", git_repo, tpath, source="startup"), env={}, now=T0)
    hook.run(event("SessionEnd", git_repo, tpath, reason="prompt_input_exit"), env={}, now=T0 + 30)
    card = session_card.read("sess-c")
    assert card["ended"] == session_card.iso(T0 + 30) and card["end_reason"] == "prompt_input_exit"
    hook.run(event("SessionEnd", git_repo, tpath), env={}, now=T0 + 31)
    assert session_card.read("sess-c")["end_reason"] == "other"
    hook.run(event("SessionStart", git_repo, tpath, source="resume"), env={}, now=T0 + 90)
    card = session_card.read("sess-c")
    assert card["ended"] is None and card["end_reason"] is None and card["started"] == session_card.iso(T0)


def test_project_and_address_stay_with_the_launch_folder_when_cwd_moves(git_repo, af_home, tmp_path):
    from agentflow import inbox

    inbox_hook = load("inbox_hook")
    scratch = tmp_path / "scratchpad"
    scratch.mkdir()
    tpath = transcript(tmp_path)
    start = git_repo / ".worktrees" / "i37"
    hook.run(event("SessionStart", start, tpath, source="startup"), env={}, now=T0)
    hook.run(event("Stop", scratch, tpath, model="m"), env={}, now=T0 + 1)
    card = session_card.read("sess-c")
    assert (card["project"], card["worktree"], card["project_dir"]) == ("proj", "i37", str(start))
    assert card["cwd"] == str(scratch) and card["branch"] == "main"  # cwd moves; a non-git cwd: transcript gitBranch
    inbox.send("proj/implementer", "still reachable", sender="owner")
    out = inbox_hook.run(event("UserPromptSubmit", scratch, tpath))
    assert "still reachable" in out["hookSpecificOutput"]["additionalContext"]
    assert session_card.read("sess-c")["inbox_address"] == "proj/implementer"


def test_claude_project_dir_wins_over_cwd_and_repairs_old_cards(git_repo, af_home, tmp_path, monkeypatch):
    inbox_hook = load("inbox_hook")
    scratch = tmp_path / "scratchpad"
    scratch.mkdir()
    tpath = transcript(tmp_path)
    # a card written before this fix: named after the scratchpad, no project_dir
    session_card.update("sess-c", project="scratchpad", inbox_address="scratchpad/implementer", cwd=str(scratch), now=T0)
    hook.run(event("Stop", scratch, tpath), env={"CLAUDE_PROJECT_DIR": str(git_repo)}, now=T0 + 1)
    card = session_card.read("sess-c")
    assert (card["project"], card["worktree"], card["project_dir"]) == ("proj", None, str(git_repo))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(git_repo))
    inbox_hook.run(event("UserPromptSubmit", scratch, tpath))
    assert session_card.read("sess-c")["inbox_address"] == "proj/implementer"


def test_without_the_env_the_transcript_names_the_launch_folder(git_repo, af_home, tmp_path):
    scratch = tmp_path / "scratchpad"
    scratch.mkdir()
    tpath = tmp_path / "t.jsonl"
    rows = [{"type": "user", "cwd": str(git_repo), "message": {}}, {"type": "assistant", "cwd": str(scratch), "message": {}}]
    tpath.write_text("".join(json.dumps(r) + "\n" for r in rows))
    session_card.update("sess-c", project="scratchpad", cwd=str(scratch), now=T0)
    hook.run(event("Stop", scratch, tpath), env={}, now=T0 + 1)
    assert session_card.read("sess-c")["project"] == "proj"
    assert session_card.project_dir({"cwd": "/x"}, {}, {}) == "/x" and session_card.project_dir({}, {}, {}) is None


def test_other_events_and_bad_ids_are_ignored(git_repo, af_home, tmp_path):
    tpath = transcript(tmp_path)
    assert not hook.run(event("Notification", git_repo, tpath), env={})
    assert not hook.run({**event("Stop", git_repo, tpath), "session_id": "../etc"}, env={})
    assert not (af_home / "sessions").exists()


def test_main_prints_nothing_and_never_fails(git_repo, af_home, tmp_path, capsys, monkeypatch):
    tpath = transcript(tmp_path)
    assert hook.main(io.StringIO("{oops")) == 0
    assert hook.main(io.StringIO("[]")) == 0
    assert hook.main(io.StringIO(json.dumps(event("Stop", git_repo, tpath, model="m")))) == 0
    assert session_card.read("sess-c")["model"] == "m"

    def boom(*a, **k):
        raise PermissionError("read-only")

    monkeypatch.setattr(session_card, "update", boom)
    assert hook.main(io.StringIO(json.dumps(event("Stop", git_repo, tpath, model="n")))) == 0
    assert capsys.readouterr().out == ""


def test_installed_command_is_fast_and_silent(git_repo, af_home, tmp_path):
    tpath = transcript(tmp_path)
    data = json.dumps(event("Stop", git_repo, tpath, model="claude-opus-4-8", effort={"level": "high"}))
    t0 = time.monotonic()
    run = subprocess.run(["sh", "-c", installer.card_command()], input=data, capture_output=True, text=True, check=False)
    elapsed = time.monotonic() - t0
    assert run.returncode == 0 and run.stdout == "" and run.stderr == ""
    assert elapsed < 2.0  # the hook timeout is 5 s
    assert session_card.read("sess-c")["effort"] == "high"


# ------------------------------------------------------------------ scripts/install_hooks.py --cards
MINE = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say done"}]}]}}


def test_cards_flag_installs_four_events_and_is_idempotent():
    once = installer.apply(MINE, 4317, uninstall=False, cards=installer.CARD_EVENTS)
    assert installer.apply(once, 4317, uninstall=False, cards=installer.CARD_EVENTS) == once
    for ev in installer.CARD_EVENTS:
        (group,) = [g for g in once["hooks"][ev] if installer.CARDS_MARK in g["hooks"][0]["command"]]
        (cmd,) = group["hooks"]
        assert "session_hook.py" in cmd["command"] and cmd["command"].count("|| true") == 1 and ">/dev/null" in cmd["command"]
        assert ("timeout" in cmd) == (ev != "SessionEnd")  # SessionEnd keeps the 1.5 s budget
    assert "PreToolUse" not in once["hooks"]
    assert once["hooks"]["Stop"][0] == MINE["hooks"]["Stop"][0]  # the owner's hook is untouched
    assert installer.apply(once, 4317, uninstall=False)["hooks"]["SessionEnd"] == once["hooks"]["SessionEnd"]
    assert installer.apply(once, 4317, uninstall=True) == MINE


def test_cards_tools_adds_an_async_pre_tool_use_hook_and_combines_with_inbox():
    both = installer.apply(MINE, 4317, uninstall=False, inbox=True, cards=installer.CARD_TOOL_EVENTS)
    (group,) = both["hooks"]["PreToolUse"]
    assert group["matcher"] == "*" and group["hooks"][0]["async"] is True
    marks = [h["command"].rsplit("# ", 1)[-1] for g in both["hooks"]["UserPromptSubmit"] for h in g["hooks"]]
    assert sorted(marks) == [installer.CARDS_MARK, installer.INBOX_MARK]
    back = installer.apply(both, 4317, uninstall=False, cards=installer.CARD_EVENTS)
    assert "PreToolUse" not in back["hooks"] and installer.INBOX_MARK in json.dumps(back)


def test_cli_cards_dry_run_then_install(tmp_path, capsys):
    installer.main(["--project", str(tmp_path), "--cards", "--inbox", "--dry-run"])
    assert "Would write" in capsys.readouterr().out and not (tmp_path / ".claude").exists()
    installer.main(["--project", str(tmp_path), "--cards-tools"])
    written = json.loads((tmp_path / ".claude" / "settings.local.json").read_text())
    assert {"SessionStart", "UserPromptSubmit", "PreToolUse", "Stop", "SessionEnd", "Notification"} <= set(written["hooks"])


# ------------------------------------------------------------------ scripts/agent_sessions.py
def cards(af_home):
    session_card.update(
        "aaaaaaaa-1111",
        surface="vscode",
        project="Gasbot",
        role="planner",
        model="claude-opus-4-8",
        effort="high",
        permission_mode="plan",
        context_used_pct=42.5,
        now=T0 - 300,
    )
    session_card.update(
        "bbbbbbbb-2222", surface="cli", project="Gasbot", ended=session_card.iso(T0), end_reason="other", now=T0 - 7200
    )
    session_card.update("cccccccc-3333", project="agentflow-lab", now=T0 - 3 * 86400)


def test_cli_prints_one_line_per_session(af_home, capsys):
    cards(af_home)
    assert cli.main([], now=T0) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines == [
        "aaaaaaaa  vscode  Gasbot/planner  claude-opus-4-8  high  plan  42.5%  5m ago  open",
        "bbbbbbbb  cli  Gasbot/-  -  -  -  -  2h ago  ended(other)",
        "cccccccc  -  agentflow-lab/-  -  -  -  -  3d ago  stale",  # not ended, quiet for > STALE_AFTER_S
    ]


def test_cli_filters_and_json(af_home, capsys):
    cards(af_home)
    cli.main(["--project", "gasbot", "--open"], now=T0)
    assert [ln.split()[0] for ln in capsys.readouterr().out.splitlines()] == ["aaaaaaaa"]
    cli.main(["--json", "--project", "Gasbot"], now=T0)
    out = json.loads(capsys.readouterr().out)
    assert [c["session_id"] for c in out] == ["aaaaaaaa-1111", "bbbbbbbb-2222"] and out[0]["effort"] == "high"
    cli.main(["--project", "nope"], now=T0)
    assert "No session cards" in capsys.readouterr().out
    assert cli.age({"updated": session_card.iso(T0 - 5)}, T0) == "5s ago" and cli.age({}, T0) == "-"


def test_open_excludes_stale_and_legacy_cards_get_project_and_role(af_home, capsys):
    cards(af_home)
    folder = af_home / "sessions"
    legacy = {
        "session_id": "d05761e3-old",
        "address": "Gasbot/implementer",
        "via": "hook",
        "pid": 9,
        "updated": session_card.iso(T0 - 86400),
    }
    (folder / "d05761e3-old.json").write_text(json.dumps(legacy))
    fresh = {**legacy, "session_id": "f7621e58-new", "updated": session_card.iso(T0 - 60)}
    (folder / "f7621e58-new.json").write_text(json.dumps(fresh))
    cli.main([], now=T0)
    lines = capsys.readouterr().out.splitlines()
    assert "d05761e3  -  Gasbot/implementer  -  -  -  -  1d ago  stale" in lines
    assert "f7621e58  -  Gasbot/implementer  -  -  -  -  1m ago  open" in lines
    cli.main(["--open", "--project", "gasbot"], now=T0)
    assert [ln.split()[0] for ln in capsys.readouterr().out.splitlines()] == ["f7621e58", "aaaaaaaa"]
    cli.main(["--json"], now=T0)
    states = {c["session_id"][:8]: c["state"] for c in json.loads(capsys.readouterr().out)}
    assert states == {"f7621e58": "open", "aaaaaaaa": "open", "bbbbbbbb": "ended", "d05761e3": "stale", "cccccccc": "stale"}


def test_cli_runs_as_a_plain_script(af_home):
    cards(af_home)
    run = subprocess.run(["python3", str(SCRIPTS / "agent_sessions.py"), "--open"], capture_output=True, text=True, check=True)
    assert "aaaaaaaa  vscode  Gasbot/planner" in run.stdout and "bbbbbbbb" not in run.stdout


# ------------------------------------------------------------------ the messaging socket (for agentflow/inbox_bridge.py)
SOCKET_ENV = {"CLAUDE_CODE_MESSAGING_SOCKET": "/tmp/fake/cc-socks/42.sock"}


def test_the_card_records_the_messaging_socket_and_never_the_token(git_repo, af_home, tmp_path):
    env = {**SOCKET_ENV, "CLAUDE_CODE_MESSAGING_TOKEN": "fake-token-0123456789"}
    hook.run(event("SessionStart", git_repo, transcript(tmp_path), source="startup"), env=env, now=T0)
    assert session_card.read("sess-c")["socket"] == "/tmp/fake/cc-socks/42.sock"
    text = (af_home / "sessions" / "sess-c.json").read_text()
    assert "fake-token" not in text and "TOKEN" not in text


def test_the_socket_is_cleared_by_a_session_start_without_one_and_kept_otherwise(git_repo, af_home, tmp_path):
    tpath = transcript(tmp_path)
    hook.run(event("SessionStart", git_repo, tpath, source="startup"), env=SOCKET_ENV, now=T0)
    hook.run(event("Stop", git_repo, tpath), env={}, now=T0 + 60)
    assert session_card.read("sess-c")["socket"] == "/tmp/fake/cc-socks/42.sock"
    hook.run(event("SessionStart", git_repo, tpath, source="resume"), env={}, now=T0 + 120)
    assert session_card.read("sess-c")["socket"] is None
