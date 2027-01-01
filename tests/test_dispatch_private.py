"""Dispatch requests (#90): the policy, the requests and the audit log stay out of folders others are given."""

import json
import stat
import sys
from pathlib import Path

import pytest
from f4_fakes import ROOT, decide, git, load_cli, make_world
from fastapi.testclient import TestClient

from agentflow import dispatch_job, dispatch_policy
from dashboard import server


@pytest.fixture
def world(tmp_path, monkeypatch):
    made = make_world(tmp_path, monkeypatch)
    monkeypatch.setattr(dispatch_job, "DISPATCH", made.fake)
    monkeypatch.setattr(dispatch_job, "setup_venv", lambda worktree: None)
    return made


@pytest.fixture
def cli():
    return load_cli()


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.parametrize(
    ("platform", "xdg", "wanted"),
    [
        ("darwin", None, "Library/Application Support/agentflow-private"),
        ("darwin", "xdg", "Library/Application Support/agentflow-private"),
        ("linux", None, ".config/agentflow-private"),
        ("linux", "xdg", "xdg/agentflow-private"),
        ("linux", "relative", ".config/agentflow-private"),
    ],
)
def test_the_default_private_folder(tmp_path, monkeypatch, platform, xdg, wanted):
    monkeypatch.delenv("AGENTFLOW_PRIVATE_HOME")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sys, "platform", platform)
    if xdg:
        monkeypatch.setenv("XDG_CONFIG_HOME", xdg if xdg == "relative" else str(tmp_path / xdg))
    assert dispatch_policy.private_home() == tmp_path / wanted
    assert dispatch_policy.policy_path() == tmp_path / wanted / "dispatch-policy.json"


def test_only_messages_are_kept_under_agentflow_home(world, cli, capsys):
    world.policy()
    msg_id = world.send()
    assert cli.main(["list"]) == 0
    assert decide(cli, capsys, "approve", msg_id)["status"] == "started"
    assert sorted(p.name for p in world.home.iterdir()) == ["inbox", "outbox"]
    store = world.private / "dispatch-requests"
    assert mode(store) == 0o700 and (store / "audit.jsonl").is_file() and (store / "handoffs" / msg_id).is_dir()
    [argv] = world.calls()
    assert Path(argv[0]).is_relative_to(store) and " " in argv[0]  # one argument, space and all


def test_list_creates_the_private_folder_for_the_policy(world, cli, capsys):
    assert cli.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "F4 is off" in out and str(world.private / "dispatch-policy.json") in out
    assert mode(world.private) == 0o700 and list(world.private.iterdir()) == []


def test_a_policy_under_agentflow_home_is_not_read(world, cli, capsys):
    path = world.policy()
    world.home.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.rename(world.home / path.name)  # where a connected folder could write it
    msg_id = world.send()
    assert cli.main(["list"]) == 0
    assert "F4 is off" in capsys.readouterr().out
    assert "F4 is off" in decide(cli, capsys, "approve", msg_id, code=1)["reason"]
    assert world.calls() == []


def refused_everywhere(world, cli, capsys, why):
    with pytest.raises(dispatch_policy.PolicyError, match=why):
        dispatch_policy.load()
    assert cli.main(["list"]) == 1
    assert "F4 is off" in capsys.readouterr().out
    for verb in ("approve", "deny"):
        got = decide(cli, capsys, verb, "some-id", code=1)
        assert got["status"] == "refused" and why in got["reason"]
    with TestClient(server.app) as client:
        got = client.get("/api/dispatch-requests").json()
    assert not got["enabled"] and why in got["error"]


@pytest.mark.parametrize("where", ["home", "below-home", "link", "default-home"])
def test_a_private_folder_inside_the_inbox_folder_is_refused(world, cli, capsys, monkeypatch, tmp_path, where):
    world.home.mkdir(mode=0o700)
    if where == "link":
        (tmp_path / "elsewhere").symlink_to(world.home)
    private = {
        "home": world.home,
        "below-home": world.home / "private",
        "link": tmp_path / "elsewhere" / "private",
        "default-home": tmp_path / "user-home" / ".agentflow" / "private",  # even with AGENTFLOW_HOME moved
    }[where]
    monkeypatch.setenv("AGENTFLOW_PRIVATE_HOME", str(private))
    refused_everywhere(world, cli, capsys, "is inside")
    assert not (private / "dispatch-requests").exists()


def test_a_private_folder_spelled_in_another_case_is_still_inside(world, monkeypatch):
    world.home.mkdir(mode=0o700)
    other = world.home.with_name(world.home.name.upper())
    monkeypatch.setenv("AGENTFLOW_PRIVATE_HOME", str(other / "private"))
    if other.exists():  # a case-insensitive disk, as on macOS: the same folder
        with pytest.raises(dispatch_policy.PolicyError, match="is inside"):
            dispatch_policy.load()
    else:
        assert dispatch_policy.load() is None


def test_a_private_folder_inside_this_checkout_is_refused(world, monkeypatch):
    monkeypatch.setenv("AGENTFLOW_PRIVATE_HOME", str(ROOT / "private-state"))
    with pytest.raises(dispatch_policy.PolicyError, match="is inside"):
        dispatch_policy.load()
    assert not (ROOT / "private-state").exists()


@pytest.mark.parametrize("where", ["main", "worktree"])
def test_from_a_worktree_the_main_checkout_is_refused_too(world, monkeypatch, tmp_path, where):
    main = tmp_path / "checkout"
    main.mkdir()
    git(main, "init", "-q")
    git(main, "commit", "-q", "--allow-empty", "-m", "one")
    git(main, "worktree", "add", "-q", ".worktrees/w", "-b", "feat-w")
    monkeypatch.setattr(dispatch_policy, "REPO", main / ".worktrees/w")  # the code runs from the worktree
    inside = main if where == "main" else main / ".worktrees/w"
    monkeypatch.setenv("AGENTFLOW_PRIVATE_HOME", str(inside / "private-state"))
    with pytest.raises(dispatch_policy.PolicyError, match="is inside"):
        dispatch_policy.load()


@pytest.mark.parametrize("folder", ["handoffs", "repo"])
def test_a_private_folder_inside_a_folder_the_policy_names_is_refused(world, cli, capsys, monkeypatch, folder):
    world.private = getattr(world, folder) / "private"
    monkeypatch.setenv("AGENTFLOW_PRIVATE_HOME", str(world.private))
    world.policy()
    refused_everywhere(world, cli, capsys, "is inside")


def test_a_relative_private_folder_is_refused(world, cli, capsys, monkeypatch):
    monkeypatch.setenv("AGENTFLOW_PRIVATE_HOME", "private")
    refused_everywhere(world, cli, capsys, "absolute")


@pytest.mark.parametrize("bits", [0o755, 0o770, 0o702])
def test_a_private_folder_open_to_others_is_refused(world, cli, capsys, bits):
    world.policy()
    world.private.chmod(bits)
    refused_everywhere(world, cli, capsys, "chmod 700")


def test_the_reason_of_a_rejection_is_all_the_inbox_folder_learns(world, cli, capsys):
    world.policy()
    world.send(world.body(branch="main"))
    assert cli.main(["list"]) == 0
    kept = [p for p in world.home.rglob("*") if p.is_file()]
    assert all(p.is_relative_to(world.home / "inbox") or p.is_relative_to(world.home / "outbox") for p in kept)
    assert not any("max_concurrent" in p.read_text() for p in kept)  # nothing of the policy is copied there
    assert json.loads((world.private / "dispatch-requests" / "audit.jsonl").read_text())["event"] == "rejected"
