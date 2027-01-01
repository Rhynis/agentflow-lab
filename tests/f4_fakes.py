"""A throwaway world for the dispatch-request tests (F4): temp HOME, origin, repo, policy and a fake dispatch.py."""

from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from agentflow import inbox

ROOT = Path(__file__).resolve().parent.parent

FAKE_DISPATCH = """import json, sys
from pathlib import Path
here = Path(__file__).parent
with (here / "argv.jsonl").open("a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if (here / "refuse").exists():
    print(json.dumps({"status": "refused", "is_error": True, "result": "not this worktree"}))
    sys.exit(1)
print(json.dumps({"status": "started", "report_path": sys.argv[1] + ".report-1.json"}))
"""


def git(cwd: Path, *args: str) -> str:
    identity = ["-c", "user.email=t@example.com", "-c", "user.name=t", "-c", "init.defaultBranch=main"]
    done = subprocess.run(["git", *identity, *args], cwd=cwd, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def load_cli() -> Any:
    spec = importlib.util.spec_from_file_location("dispatch_requests_cli", ROOT / "scripts/dispatch_requests.py")
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    return cli


def make_repo(tmp: Path) -> Path:
    """A clone named 'proj' with a linked worktree; origin/main is one commit ahead of the local main."""
    origin, repo, other = tmp / "origin.git", tmp / "proj", tmp / "other"
    git(tmp, "init", "-q", "--bare", str(origin))
    git(tmp, "clone", "-q", str(origin), str(repo))
    git(repo, "commit", "-q", "--allow-empty", "-m", "one")
    git(repo, "push", "-q", "origin", "HEAD:main")
    git(repo, "worktree", "add", "-q", ".worktrees/i37", "-b", "feat-x")
    git(tmp, "clone", "-q", str(origin), str(other))
    git(other, "commit", "-q", "--allow-empty", "-m", "two")
    git(other, "push", "-q", "origin", "HEAD:main")
    return repo


class Terminal(io.StringIO):
    """Stands for the owner's terminal: stdin that says it is a TTY, with the lines typed into it."""

    def isatty(self) -> bool:
        return True


def decide(cli: Any, capsys: Any, verb: str, msg_id: str, typed: str | None = None, code: int = 0, args: tuple = ()) -> Any:
    """Run approve or deny as typed at a terminal (by default confirming with the id); return the printed result."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sys, "stdin", Terminal(f"{msg_id if typed is None else typed}\n"))
        got = cli.main([verb, msg_id, *args])
    out = capsys.readouterr()
    assert got == code, out
    return {**json.loads(out.out.strip().splitlines()[-1]), "prompt": out.err}


@dataclass
class World:
    """Paths of one test's world, and shortcuts to drive it."""

    repo: Path
    handoffs: Path
    handoff: Path
    home: Path  # AGENTFLOW_HOME: the inbox and the outbox
    private: Path  # AGENTFLOW_PRIVATE_HOME: the policy and everything that decides a request
    fake: Path

    def policy(self, mode: int = 0o600, **override: Any) -> Path:
        data = {
            "senders": ["claude-ai"],
            "projects": {"proj": str(self.repo)},
            "handoff_dirs": [str(self.handoffs)],
            "branch_pattern": r"(feat|fix)-[a-z0-9-]+",
            "max_concurrent": 5,
            "daily_cap": 10,
            **override,
        }
        self.private.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.private / "dispatch-policy.json"
        path.write_text(json.dumps(data))
        path.chmod(mode)
        return path

    def body(self, **override: Any) -> str:
        data = {"handoff": str(self.handoff), "branch": "feat-new", "worktree": "new", **override}
        return json.dumps({k: v for k, v in data.items() if v is not None})

    def send(self, body: str | None = None, sender: str = "claude-ai", to: str = "proj/dispatch") -> str:
        """Drop a request into the inbox and return its message id."""
        return json.loads(inbox.send(to, body or self.body(), sender=sender).read_text())["id"]

    def calls(self) -> list[list[str]]:
        log = self.fake.with_name("argv.jsonl")
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def replies(self, to: str = "claude-ai") -> list[dict[str, Any]]:
        return [{**json.loads(m["body"]), "reply_to": m["reply_to"]} for m in inbox.read_outbox(to)]

    def audit(self) -> list[dict[str, Any]]:
        path = self.private / "dispatch-requests" / "audit.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def reasons(self, address: str = "proj/dispatch") -> str:
        folder = self.home / "inbox" / address / "rejected"
        return "".join(p.read_text() for p in sorted(folder.glob("*.reason")))

    def state(self, request_id: str) -> str | None:
        found = list((self.private / "dispatch-requests").glob(f"*/{request_id}.json"))
        return found[0].parent.name if found else None


def make_world(tmp_path: Path, monkeypatch: Any) -> World:
    (tmp_path / "user-home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "user-home"))
    monkeypatch.setenv("AGENTFLOW_HOME", str(tmp_path / "af"))
    private = tmp_path / "Application Support" / "agentflow-private"  # with a space, as the macOS default has
    monkeypatch.setenv("AGENTFLOW_PRIVATE_HOME", str(private))
    for name in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "AGENTFLOW_FROM"):
        monkeypatch.delenv(name, raising=False)
    handoffs = tmp_path / "handoffs"
    handoffs.mkdir()
    handoff = handoffs / "handoff-7.txt"
    handoff.write_text("fix a typo in the docs\n")
    (tmp_path / "fake").mkdir()
    fake = tmp_path / "fake" / "dispatch.py"
    fake.write_text(FAKE_DISPATCH)
    return World(make_repo(tmp_path), handoffs, handoff, tmp_path / "af", private, fake)
