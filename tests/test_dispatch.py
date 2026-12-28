import importlib.util
import json
import subprocess
import time
from pathlib import Path

import pytest
from helpers import fake_claude

from agentflow import claude_bin

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("dispatch", ROOT / "scripts/dispatch.py")
dispatch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dispatch)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_BIN", str(fake_claude(tmp_path)))
    claude_bin.find_claude.cache_clear()
    monkeypatch.setattr(dispatch, "CONFIG", tmp_path / "cfg.json")
    monkeypatch.setenv("DISPATCH_CONFIG", str(tmp_path / "cfg.json"))  # the --detach child re-reads it
    monkeypatch.setattr(dispatch, "notify", lambda url, payload: None)
    handoff = tmp_path / "handoff-1.txt"
    handoff.write_text("do the thing")
    monkeypatch.chdir(tmp_path)
    yield handoff
    claude_bin.find_claude.cache_clear()


def out(capsys):
    return json.loads(capsys.readouterr().out)


def test_dry_run_has_guardrails(setup, capsys):
    dispatch.main([str(setup), "--dry-run"])
    cmd = out(capsys)["cmd"]
    deny = cmd[cmd.index("--disallowedTools") + 1 :]
    assert "Bash(gh pr merge:*)" in deny and "Bash(git push --force:*)" in deny
    assert cmd[cmd.index("--permission-prompts") + 1] == "none"


def test_run_resume_and_status(setup, capsys):
    with pytest.raises(SystemExit) as code:
        dispatch.main([str(setup)])
    assert code.value.code == 0
    first = out(capsys)
    assert first["result"].startswith("done: Read ") and first["tool_calls"] == 1
    assert first["permission_denials"][0]["tool_input"]["command"] == "gh pr merge 1"
    with pytest.raises(SystemExit):
        dispatch.main([str(setup), "--resume", first["session_id"], "--message", "fix it", "--allow", "Bash(make eval:*)"])
    again = out(capsys)
    assert again["session_id"] == first["session_id"] and again["result"] == "done: fix it"
    dispatch.main(["--status", first["report_path"]])
    assert out(capsys)["status"] == "done"


def test_detach_then_status(setup, capsys):
    dispatch.main([str(setup), "--detach"])
    started = out(capsys)
    assert started["status"] == "started"
    for _ in range(100):
        dispatch.main(["--status", started["report_path"]])
        st = out(capsys)
        if st["status"] == "done":
            break
        time.sleep(0.1)
    assert st["status"] == "done"


def test_missing_handoff_and_lock(setup, tmp_path):
    with pytest.raises(SystemExit, match="Handoff not found"):
        dispatch.main([str(tmp_path / "nope.txt")])
    (tmp_path / ".dispatch.lock").write_text("1")
    with pytest.raises(SystemExit, match="Another dispatch"):
        dispatch.main([str(setup)])
    with pytest.raises(SystemExit):
        dispatch.main([])


def test_status_while_running(tmp_path):
    report = tmp_path / "h.txt.report-1.json"
    stream = report.with_suffix(".stream.jsonl")
    stream.write_text(
        json.dumps({"type": "system", "subtype": "init", "session_id": "s1"})
        + "\nnot json\n"
        + json.dumps(
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Edit", "input": {"file_path": "a.py"}}]}}
        )
        + "\n"
    )
    st = dispatch.status(report)
    assert st == {"status": "running", "session_id": "s1", "recent_tools": ["Edit: a.py"], "log_tail": ""}


def git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args], cwd=cwd, check=True, capture_output=True
    )


def refused(capsys, argv):
    """Run main, expect a refusal that started nothing, and return the printed JSON."""
    with pytest.raises(SystemExit) as code:
        dispatch.main(argv)
    assert code.value.code == 1
    got = out(capsys)
    assert got["status"] == "refused" and got["is_error"] is True
    handoff = Path(argv[0])
    assert not list(handoff.parent.glob("*.stream.jsonl")) and not list(handoff.parent.glob("*.log"))  # nothing started
    assert not (Path(got["cwd"]) / ".dispatch.lock").exists()
    return got


@pytest.mark.parametrize("mode", [[], ["--detach"], ["--dry-run"], ["--resume", "s1"]])
def test_refuses_the_main_checkout(setup, git_repo, capsys, mode):
    got = refused(capsys, [str(setup), "--cwd", str(git_repo), *mode])
    assert "is the main checkout" in got["result"] and "--allow-main-checkout" in got["result"]
    reports = list(setup.parent.glob("*.report-*.json"))
    if mode == ["--dry-run"]:
        assert not reports and "report_path" not in got  # a dry run writes nothing
    else:
        assert json.loads(Path(got["report_path"]).read_text())["result"] == got["result"]
        dispatch.main(["--status", got["report_path"]])
        assert out(capsys)["result"] == got["result"]


def test_refusal_comes_before_the_lock(setup, git_repo, capsys):
    (git_repo / ".dispatch.lock").write_text("1")  # a running job must not hide the reason
    with pytest.raises(SystemExit):
        dispatch.main([str(setup), "--cwd", str(git_repo)])
    assert "is the main checkout" in out(capsys)["result"]
    assert (git_repo / ".dispatch.lock").read_text() == "1"


def test_refuses_a_folder_inside_the_main_checkout(setup, git_repo, capsys):
    (git_repo / "docs").mkdir()
    for cwd in (git_repo / "docs", git_repo / ".git"):
        assert "is the main checkout" in refused(capsys, [str(setup), "--cwd", str(cwd)])["result"]


def test_accepts_a_linked_worktree_even_through_a_symlink(setup, git_repo, tmp_path, capsys):
    linked = git_repo / ".worktrees/i37"
    (tmp_path / "link").symlink_to(linked)
    (tmp_path / "mainlink").symlink_to(git_repo)
    (linked / "docs").mkdir()
    # first: the accepted runs below leave stream files behind
    assert "is the main checkout" in refused(capsys, [str(setup), "--cwd", str(tmp_path / "mainlink"), "--dry-run"])["result"]
    for cwd in (linked, linked / "docs", tmp_path / "link"):
        with pytest.raises(SystemExit) as code:
            dispatch.main([str(setup), "--cwd", str(cwd)])
        got = out(capsys)
        assert code.value.code == 0 and got["cwd"] == str(cwd.resolve())
        assert "allow_main_checkout" not in got


def test_refuses_the_main_branch_and_the_default_branch(setup, git_repo, capsys):
    git(git_repo, "switch", "-q", "-c", "other")
    git(git_repo, "worktree", "add", "-q", ".worktrees/on-main", "main")
    got = refused(capsys, [str(setup), "--cwd", str(git_repo / ".worktrees/on-main")])
    assert "on branch 'main'" in got["result"]
    git(git_repo, "update-ref", "refs/remotes/origin/trunk", "HEAD")
    git(git_repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    git(git_repo, "worktree", "add", "-q", ".worktrees/on-trunk", "-b", "trunk")
    got = refused(capsys, [str(setup), "--cwd", str(git_repo / ".worktrees/on-trunk")])
    assert "on branch 'trunk'" in got["result"]


def test_refuses_whitespace_even_with_the_override(setup, git_repo, capsys):
    git(git_repo, "worktree", "add", "-q", ".worktrees/has space", "-b", "feat-space")
    cwd = str(git_repo / ".worktrees/has space")
    for extra in ([], ["--allow-main-checkout"]):
        assert "contains whitespace" in refused(capsys, [str(setup), "--cwd", cwd, *extra])["result"]


def test_git_environment_does_not_change_the_answer(setup, git_repo, monkeypatch, capsys):
    monkeypatch.setenv("GIT_DIR", str(git_repo / ".git/worktrees/i37"))
    monkeypatch.setenv("GIT_COMMON_DIR", str(git_repo / ".git"))
    assert "is the main checkout" in refused(capsys, [str(setup), "--cwd", str(git_repo), "--dry-run"])["result"]


def test_refuses_what_git_cannot_inspect(setup, tmp_path, capsys):
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / ".git").write_text(f"gitdir: {tmp_path / 'gone'}\n")  # a worktree whose repository moved
    for cwd in (broken, tmp_path / "missing"):
        assert "git cannot inspect" in refused(capsys, [str(setup), "--cwd", str(cwd)])["result"]


@pytest.mark.parametrize("mode", [[], ["--detach"]])
def test_allow_main_checkout_is_reported(setup, git_repo, capsys, mode):
    argv = [str(setup), "--cwd", str(git_repo), "--allow-main-checkout", *mode]
    if not mode:
        with pytest.raises(SystemExit) as code:
            dispatch.main(argv)
        assert code.value.code == 0
        assert out(capsys)["allow_main_checkout"] is True
        return
    dispatch.main(argv)
    report_path = out(capsys)["report_path"]
    for _ in range(100):
        dispatch.main(["--status", report_path])
        st = out(capsys)
        if st["status"] == "done":
            break
        time.sleep(0.1)
    assert st["is_error"] is False and st["allow_main_checkout"] is True
