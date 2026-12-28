"""How long Claude Code keeps transcripts: `cleanupPeriodDays` in its settings files, only ever read.

Precedence, highest first: managed, project local, project, user. File locations and rules:
https://code.claude.com/docs/en/settings and https://code.claude.com/docs/en/managed-settings.
Not read: a macOS configuration profile, the Windows registry, `--settings` on the command line.
"""

import json
import os
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from agentflow.transcripts import project_of

DEFAULT_DAYS = 30  # https://code.claude.com/docs/en/data-usage.md
MANAGED_DIRS = {"darwin": "/Library/Application Support/ClaudeCode", "win32": r"C:\Program Files\ClaudeCode"}
LINUX_MANAGED_DIR = "/etc/claude-code"


def settings_file() -> Path:
    """Return the user's Claude Code settings (CLAUDE_SETTINGS_FILE overrides)."""
    return Path(os.getenv("CLAUDE_SETTINGS_FILE") or Path.home() / ".claude/settings.json").expanduser()


def _managed_dir() -> Path:
    """Return the folder of the managed settings files (AGENTFLOW_MANAGED_SETTINGS_DIR overrides)."""
    return Path(os.getenv("AGENTFLOW_MANAGED_SETTINGS_DIR") or MANAGED_DIRS.get(sys.platform, LINUX_MANAGED_DIR))


def _read(path: Path) -> dict[str, Any]:
    """Return a settings file's content; empty when it is missing, unreadable or not an object."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _days(data: dict[str, Any]) -> int | None:
    """Return the cleanupPeriodDays of a settings object; a whole number of at least 1, else None."""
    days = data.get("cleanupPeriodDays")
    return days if isinstance(days, int) and not isinstance(days, bool) and days >= 1 else None


def _managed_days() -> int | None:
    """Return the value managed settings set.

    The server-managed settings cached next to the user file come first; when there are none, the
    managed files: managed-settings.json, then managed-settings.d/*.json by name, later ones winning.
    """
    remote = _read(settings_file().with_name("remote-settings.json"))
    if remote:
        return _days(remote)
    folder = _managed_dir()
    merged: dict[str, Any] = {}
    for path in (folder / "managed-settings.json", *sorted(folder.glob("managed-settings.d/*.json"))):
        if not path.name.startswith("."):
            merged.update(_read(path))
    return _days(merged)


def _repository_root(folder: Path) -> Path | None:
    """Return the root of the git repository holding a folder; for a worktree, the main checkout's."""
    for candidate in (folder, *folder.parents):
        git = candidate / ".git"
        if os.path.isdir(git):
            return candidate
        if os.path.isfile(git):
            return _main_checkout(candidate, git)
    return None


def _main_checkout(folder: Path, git_file: Path) -> Path:
    """Follow a worktree's `.git` file ("gitdir: <main>/.git/worktrees/<name>") to the main checkout."""
    try:
        text = git_file.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return folder
    gitdir = Path(os.path.normpath(folder / text.removeprefix("gitdir:").strip()))
    if gitdir.parent.name == "worktrees" and gitdir.parent.parent.name == ".git":
        return gitdir.parent.parent.parent
    return folder  # a submodule, or a repository with its git directory elsewhere


def _project_days(start: str) -> int | None:
    """Return the value the project files set for a session started in this folder.

    Local settings win over shared ones. The local file is at the repository root (not when that is
    the home folder); one left in the starting folder still counts where the root file sets nothing.
    The shared file is read from the starting folder only.
    """
    folder = Path(start)
    root = _repository_root(folder)
    paths = [folder / ".claude/settings.local.json", folder / ".claude/settings.json"]
    if root and root != Path.home():
        paths.insert(0, root / ".claude/settings.local.json")
    for path in paths:
        if path != settings_file() and (days := _days(_read(path))) is not None:
            return days
    return None


def status(starts: Iterable[str] = ()) -> dict[str, Any]:
    """Return what applies, given the folders Claude Code sessions started in.

    days: the managed value, else the user's (None when unset or unreadable). managed: whether
    managed settings set it. projects: those whose own files set another value (none when managed).
    warn: some value that applies is unset, or 30 days or less.
    """
    managed = _managed_days()
    days = _days(_read(settings_file())) if managed is None else managed
    base = days or DEFAULT_DAYS
    others: set[tuple[str, int]] = set()
    if managed is None:
        found = ((project_of(start)[0], _project_days(start)) for start in starts)
        others = {(name, value) for name, value in found if value is not None and value != base}
    return {
        "days": days,
        "default": DEFAULT_DAYS,
        "warn": min([base, *(value for _, value in others)]) <= DEFAULT_DAYS,
        "managed": managed is not None,
        "projects": [{"project": name, "days": value} for name, value in sorted(others)],
    }
