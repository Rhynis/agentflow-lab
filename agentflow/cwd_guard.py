"""Decide whether a headless implementer may start in a folder (scripts/dispatch.py --cwd).

An implementer belongs in its own linked worktree, on its own branch, at a path without whitespace.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

# Git's wording for a folder outside any repository. A broken `.git` file gets a different message.
NOT_A_REPOSITORY = "not a git repository (or any"
# Set (by git hooks, for one), these make git answer about another repository than the folder's.
REPOSITORY_ENV = ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE")
ORIGIN = "refs/remotes/origin/"
HINT = "Use a linked worktree (git worktree add), or pass --allow-main-checkout for a repo that has none."


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in REPOSITORY_ENV}
    env["LC_ALL"] = "C"  # NOT_A_REPOSITORY is matched in English
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False, env=env)


def refusal(cwd: Path, allow_main_checkout: bool = False) -> str | None:
    """Return why no implementer may start in `cwd`, or None when it may.

    Refused: a path with whitespace (no override); the main worktree of a repository; branch `main`
    or the branch origin/HEAD points to; a folder git cannot inspect. A folder outside any repository
    passes, having no main checkout to protect.
    """
    if any(c.isspace() for c in str(cwd)):
        return f"--cwd {str(cwd)!r} contains whitespace."
    if allow_main_checkout:
        return None
    dirs = _git(cwd, "rev-parse", "--git-dir", "--git-common-dir")
    if dirs.returncode:
        return None if NOT_A_REPOSITORY in dirs.stderr else f"git cannot inspect --cwd {cwd}: {dirs.stderr.strip()}"
    git_dir, common_dir = (cwd / line for line in dirs.stdout.splitlines())  # git prints relative or absolute
    if os.path.samefile(git_dir, common_dir):
        return f"--cwd {cwd} is the main checkout of its repository. {HINT}"
    branch = _git(cwd, "branch", "--show-current").stdout.strip()  # empty when HEAD is detached
    default = _git(cwd, "symbolic-ref", "--quiet", ORIGIN + "HEAD").stdout.strip()[len(ORIGIN) :]
    if branch and branch in ("main", default):
        return f"--cwd {cwd} is on branch {branch!r}. {HINT}"
    return None
