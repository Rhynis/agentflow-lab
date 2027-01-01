"""Start the job of an approved dispatch request: a new worktree from origin/main, its venv, scripts/dispatch.py.

Every command is an argv list; nothing from a request goes through a shell. dispatch.py is given the
hand-off, --cwd, --detach and the request's timeout, never a permission: its allow and deny lists apply as they are.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from agentflow.cwd_guard import REPOSITORY_ENV

DISPATCH = Path(__file__).resolve().parent.parent / "scripts" / "dispatch.py"
GIT_TIMEOUT_S = 120
SETUP_TIMEOUT_S = 900
START_TIMEOUT_S = 120
ERROR_CHARS = 600
BASE = "origin/main"
REQUIREMENTS = ("requirements-dev.txt", "requirements.txt")  # the first one the new worktree has
MAX_REPORT_BYTES = 4 * 1024 * 1024
PR_URL = r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/\d+"


class JobError(Exception):
    """A step failed; the message says which, with the end of its output."""


def _run(cmd: list[str], cwd: Path, what: str, timeout: float, ok: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in REPOSITORY_ENV}
    try:
        done = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise JobError(f"{what}: {exc}"[:ERROR_CHARS]) from exc
    if done.returncode not in ok:
        raise JobError(f"{what} failed ({done.returncode}): {(done.stderr or done.stdout).strip()[-ERROR_CHARS:]}")
    return done


def create_worktree(repo: Path, branch: str, name: str) -> Path:
    """Fetch, then add repo/.worktrees/<name> on a new branch from origin/main; refuse if either exists."""
    _run(["git", "fetch", "origin"], repo, "git fetch", GIT_TIMEOUT_S)
    path = repo / ".worktrees" / name
    if path.exists() or path.is_symlink():
        raise JobError(f"worktree {path} already exists")
    for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"):
        found = _run(["git", "show-ref", "--verify", "--quiet", ref], repo, "git show-ref", GIT_TIMEOUT_S, ok=(0, 1))
        if found.returncode == 0:
            raise JobError(f"branch {branch} already exists ({ref})")
    add = ["git", "worktree", "add", "--no-track", "-b", branch, str(path), BASE]
    _run(add, repo, "git worktree add", GIT_TIMEOUT_S)
    return path


def venv_commands(worktree: Path) -> list[list[str]]:
    """Return the commands that set up the worktree's .venv, with its requirements when it has some."""
    venv = worktree / ".venv"
    commands = [[sys.executable, "-m", "venv", str(venv)]]
    for name in REQUIREMENTS:
        if (worktree / name).is_file():
            commands.append([str(venv / "bin" / "python"), "-m", "pip", "install", "-r", str(worktree / name)])
            break
    return commands


def setup_venv(worktree: Path) -> None:
    """Run venv_commands()."""
    for cmd in venv_commands(worktree):
        _run(cmd, worktree, "venv setup", SETUP_TIMEOUT_S)


def _pr_url(result: str) -> str | None:
    """Return the PR a report names: on its "PR:" line, else the only PR address in it. Nothing else is taken."""
    stated = re.search(rf"^PR:[ \t]*({PR_URL})", result, re.MULTILINE)
    if stated:
        return stated[1]
    found = set(re.findall(PR_URL, result))
    return found.pop() if len(found) == 1 else None


def outcome(report: Path) -> dict[str, Any] | None:
    """Return how a finished job ended, from its report; None while there is no complete report.

    exit_status is dispatch.py's own: 1 when the report says is_error, else 0.
    """
    try:
        with report.open("rb") as f:
            data = json.loads(f.read(MAX_REPORT_BYTES))
    except (OSError, ValueError, RecursionError):  # not there yet, or dispatch.py is still writing it
        return None
    if not isinstance(data, dict):
        return None
    ended: dict[str, Any] = {"exit_status": 1 if data.get("is_error") else 0, "report_path": str(report)}
    url = _pr_url(str(data.get("result") or ""))
    return {**ended, "pr_url": url} if url else ended


def start(handoff: Path, repo: Path, worktree: Path, timeout_min: float | None) -> str:
    """Start a detached dispatch.py job and return the path its report will be written to."""
    cmd = [sys.executable, str(DISPATCH), str(handoff), "--cwd", str(worktree), "--detach"]
    if timeout_min is not None:
        cmd += ["--timeout-min", f"{timeout_min:g}"]
    done = _run(cmd, repo, "dispatch.py", START_TIMEOUT_S, ok=(0, 1))  # 1: refused, with the reason on stdout
    try:
        said = json.loads(done.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError) as exc:
        raise JobError(f"dispatch.py printed no result: {done.stderr.strip()[-ERROR_CHARS:]}") from exc
    if said.get("status") != "started":
        raise JobError(f"dispatch.py did not start the job: {said.get('result')}"[:ERROR_CHARS])
    return str(said["report_path"])
