"""What a dispatch request (F4, docs/DISPATCH.md) may ask for: the owner's local policy, and the checks against it.

The policy is dispatch-policy.json in a private folder (private_home()), a regular file with mode 0600 owned
by this user. The requests and the audit log are kept there too, so that writing to a shared folder such as
~/.agentflow does not reach them. Without a policy F4 is off; one that fails these checks, or a private
folder that others may write to, turns F4 off with an error.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from agentflow import inbox

POLICY_NAME = "dispatch-policy.json"
POLICY_MODE = 0o600
PRIVATE_NAME = "agentflow-private"
REPO = Path(__file__).resolve().parent.parent  # this checkout: the claude.ai chat may be given it (docs/INBOX.md)
MAX_HANDOFF_BYTES = 256 * 1024
DEFAULT_MAX_TIMEOUT_MIN = 90  # dispatch.defaults.json's timeout_min
DEFAULT_DIALOG_MIN = 10  # how long the Approve/Deny dialog stays up
MAX_DIALOG_MIN = 24 * 60
# Applied whatever the policy's own pattern says. Git reads a leading "-" as an option.
BRANCH_CHARS_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}")
BAD_IN_BRANCH = ("..", "//", "/.", ".lock/")
BAD_BRANCH_ENDS = ("/", ".", ".lock")
PROTECTED_BRANCHES = ("main", "master", "HEAD")
BODY_FIELDS = ("handoff", "branch", "worktree", "timeout_min")
REQUIRED_FIELDS = ("handoff", "branch", "worktree")


class PolicyError(Exception):
    """The policy file exists and cannot be used."""


class Refused(Exception):
    """A request that fails a check; the message says which."""


@dataclass(frozen=True)
class Policy:
    """The owner's limits on dispatch requests."""

    senders: tuple[str, ...]
    projects: dict[str, Path]
    handoff_dirs: tuple[Path, ...]
    branch_pattern: str
    max_concurrent: int
    daily_cap: int
    worktree_pattern: str = inbox.SEGMENT_RE.pattern
    max_timeout_min: float = DEFAULT_MAX_TIMEOUT_MIN
    approve_dialog: bool = False
    approve_dialog_timeout_min: float = DEFAULT_DIALOG_MIN


@dataclass(frozen=True)
class Request:
    """The JSON body of a message to <project>/dispatch."""

    handoff: str
    branch: str
    worktree: str
    timeout_min: float | None = None


def private_home() -> Path:
    """Return the folder of the policy and the requests: AGENTFLOW_PRIVATE_HOME, else one nothing else shares."""
    stated = os.getenv("AGENTFLOW_PRIVATE_HOME")
    if stated:
        return Path(stated).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / PRIVATE_NAME
    xdg = os.getenv("XDG_CONFIG_HOME", "")
    return (Path(xdg) if os.path.isabs(xdg) else Path.home() / ".config") / PRIVATE_NAME


def policy_path() -> Path:
    """Return where the policy is read from."""
    return private_home() / POLICY_NAME


def _inside(path: Path, folder: Path) -> bool:
    """Tell whether path is folder or below it, as written or with links followed, whatever the letters' case."""
    target = folder.resolve()
    for spelled in (path, path.resolve()):
        for part in (spelled, *spelled.parents):
            if part == target or (part.exists() and target.exists() and part.samefile(target)):
                return True
    return False


def _keep_apart(private: Path, shared: Iterable[Path]) -> None:
    for folder in shared:
        if _inside(private, folder):
            raise PolicyError(
                f"the private folder {private} is inside {folder}, which others may write to: "
                "set AGENTFLOW_PRIVATE_HOME elsewhere"
            )


def _checkouts(repo: Path) -> tuple[Path, ...]:
    """Return repo, and the main checkout too when repo is a linked worktree (its .git is then a file)."""
    dot = repo / ".git"
    if not dot.is_file():
        return (repo,)
    gitdir = repo / os.fsdecode(dot.read_bytes()).removeprefix("gitdir:").strip()
    link = gitdir / "commondir"  # only a linked worktree has one, not a submodule
    if not link.is_file():
        return (repo,)
    common = (gitdir / os.fsdecode(link.read_bytes()).strip()).resolve()
    return (repo, common.parent) if common.name == ".git" else (repo,)


def _check_private(private: Path) -> None:
    """Refuse a private folder that a shared folder contains, or that another user can read or write."""
    if not private.is_absolute():
        raise PolicyError("AGENTFLOW_PRIVATE_HOME must be an absolute path")
    _keep_apart(private, (inbox.home(), Path.home() / ".agentflow", *_checkouts(REPO)))
    if not private.exists():
        return
    st = private.stat()
    if st.st_uid != os.getuid():
        raise PolicyError(f"{private} is owned by uid {st.st_uid}, not by this user")
    if st.st_mode & 0o077:
        raise PolicyError(f"{private} is open to others (mode {stat.S_IMODE(st.st_mode):04o}): chmod 700 it")


def digest(content: bytes) -> str:
    """Return the sha256 of a hand-off's content, to tell at approval whether it changed since the request."""
    return hashlib.sha256(content).hexdigest()


def _read_owned(path: Path) -> bytes | None:
    """Read the policy file if it is a regular file of this user with mode 0600; None when there is none."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise PolicyError(f"cannot open {path} ({exc.strerror}; symlinks are refused)") from exc
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise PolicyError(f"{path} is not a regular file")
        if st.st_uid != os.getuid():
            raise PolicyError(f"{path} is owned by uid {st.st_uid}, not by this user")
        if stat.S_IMODE(st.st_mode) != POLICY_MODE:
            raise PolicyError(f"{path} has mode {stat.S_IMODE(st.st_mode):04o}, not 0600: chmod 600 it")
        return f.read(inbox.MAX_BYTES)


def _strings(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(v, str) for v in value)


def _absolute(value: Any) -> bool:
    return isinstance(value, str) and os.path.isabs(value)


def _projects(value: Any) -> bool:
    if not isinstance(value, dict) or not value:
        return False
    return all(
        inbox.SEGMENT_RE.fullmatch(name) and _absolute(path) and not any(c.isspace() for c in path)
        for name, path in value.items()
    )


def _regex(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        re.compile(value)
    except re.error:
        return False
    return True


def _count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _minutes(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < float("inf")


POLICY_CHECKS: dict[str, tuple[Callable[[Any], bool], str]] = {
    "senders": (lambda v: _strings(v) and all(map(inbox.is_address, v)), "a non-empty list of inbox addresses"),
    "projects": (_projects, "an object of project name to absolute repository path without whitespace"),
    "handoff_dirs": (lambda v: _strings(v) and all(map(_absolute, v)), "a non-empty list of absolute folders"),
    "branch_pattern": (_regex, "a regular expression"),
    "worktree_pattern": (_regex, "a regular expression"),
    "max_concurrent": (_count, "a whole number, 1 or more"),
    "daily_cap": (_count, "a whole number, 1 or more"),
    "max_timeout_min": (_minutes, "a number of minutes above 0"),
}
OPTIONAL_KEYS = ("worktree_pattern", "max_timeout_min")


def _dialog_settings(data: dict[str, Any]) -> dict[str, Any]:
    """Read the dialog keys. Anything but true, or minutes that cannot be used, leaves the dialog off, not F4."""
    minutes = data.get("approve_dialog_timeout_min", DEFAULT_DIALOG_MIN)
    usable = _minutes(minutes) and minutes <= MAX_DIALOG_MIN
    return {
        "approve_dialog": usable and data.get("approve_dialog") is True,
        "approve_dialog_timeout_min": minutes if usable else DEFAULT_DIALOG_MIN,
    }


def _parse_policy(raw: bytes) -> Policy:
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise PolicyError("the policy is not valid JSON") from exc
    if not isinstance(data, dict):
        raise PolicyError("the policy is not a JSON object")
    unknown = sorted(set(data) - {f.name for f in fields(Policy)})
    if unknown:
        raise PolicyError(f"unknown key(s): {', '.join(unknown)}")
    for key, (ok, wanted) in POLICY_CHECKS.items():
        if key not in data and key in OPTIONAL_KEYS:
            continue
        if not ok(data.get(key)):
            raise PolicyError(f"{key} must be {wanted}")
    data["senders"] = tuple(data["senders"])
    data["projects"] = {name: Path(path) for name, path in data["projects"].items()}
    data["handoff_dirs"] = tuple(Path(d) for d in data["handoff_dirs"])
    return Policy(**{**data, **_dialog_settings(data)})


def load() -> Policy | None:
    """Return the policy, or None when there is no file; raise PolicyError for one that must not be used."""
    private = private_home()
    try:
        _check_private(private)
        raw = _read_owned(policy_path())
        if raw is None:
            return None
        policy = _parse_policy(raw)
        _keep_apart(private, (*policy.handoff_dirs, *policy.projects.values()))
    except (OSError, RuntimeError) as exc:  # RuntimeError: a symlink loop, before Python 3.13
        raise PolicyError(f"cannot check the private folder {private}: {exc}") from exc
    return policy


def parse_body(body: str) -> Request:
    """Turn a message body into a Request; raise Refused for anything but the known fields and types."""
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):  # also a huge number or deep nesting: one message must not stop the scan
        data = None
    if not isinstance(data, dict):
        raise Refused("the body is not a JSON object")
    unknown = sorted(set(data) - set(BODY_FIELDS))
    if unknown:
        named = ", ".join(k if k.isprintable() else repr(k) for k in unknown)
        raise Refused(f"unknown field(s): {named[:200]}")
    missing = [k for k in REQUIRED_FIELDS if k not in data]
    if missing:
        raise Refused(f"missing field(s): {', '.join(missing)}")
    for key in REQUIRED_FIELDS:
        if not isinstance(data[key], str):
            raise Refused(f"{key} must be a string")
    if data.get("timeout_min") is not None and not _minutes(data["timeout_min"]):
        raise Refused("timeout_min must be a number of minutes above 0")
    return Request(**data)


def _branch_problem(policy: Policy, branch: str) -> str | None:
    if not re.fullmatch(policy.branch_pattern, branch):
        return f"branch {branch!r} does not match the policy pattern"
    unsafe = (
        not BRANCH_CHARS_RE.fullmatch(branch)
        or branch in PROTECTED_BRANCHES
        or branch.endswith(BAD_BRANCH_ENDS)
        or any(part in branch for part in BAD_IN_BRANCH)
    )
    return f"branch {branch!r} is not a safe branch name" if unsafe else None


def _names_problem(policy: Policy, request: Request) -> str | None:
    name = request.worktree
    if not inbox.SEGMENT_RE.fullmatch(name) or not re.fullmatch(policy.worktree_pattern, name):
        return f"worktree {name!r} is not an allowed worktree name"
    if request.timeout_min is not None and request.timeout_min > policy.max_timeout_min:
        return f"timeout_min is over the policy's max_timeout_min of {policy.max_timeout_min:g}"
    return _branch_problem(policy, request.branch)


def _resolve_handoff(policy: Policy, stated: str) -> Path:
    if not stated.isprintable():
        raise Refused("handoff has a control character")
    if not os.path.isabs(stated):
        raise Refused("handoff must be an absolute path")
    try:
        path = Path(stated).resolve(strict=True)
    except (OSError, RuntimeError) as exc:  # RuntimeError: a symlink loop, before Python 3.13
        raise Refused(f"hand-off not found: {stated!r}") from exc
    if not any(path.is_relative_to(folder.resolve()) for folder in policy.handoff_dirs):
        raise Refused(f"{str(path)!r} is not inside an allowed hand-off folder")
    return path


def _read_handoff(path: Path) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise Refused(f"cannot open the hand-off ({exc.strerror})") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Refused("the hand-off is not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as f:
            content = f.read(MAX_HANDOFF_BYTES + 1)
    finally:
        os.close(fd)
    if len(content) > MAX_HANDOFF_BYTES:
        raise Refused(f"the hand-off is larger than {MAX_HANDOFF_BYTES} bytes")
    return content


def check(policy: Policy, project: str, sender: str, request: Request) -> tuple[Path, bytes]:
    """Check a request against the policy; return the resolved hand-off and the content that was checked."""
    if sender not in policy.senders:
        raise Refused(f"sender {sender!r} is not allowed")
    if project not in policy.projects:
        raise Refused(f"project {project!r} is not allowed")
    problem = _names_problem(policy, request)
    if problem:
        raise Refused(problem)
    path = _resolve_handoff(policy, request.handoff)
    return path, _read_handoff(path)
