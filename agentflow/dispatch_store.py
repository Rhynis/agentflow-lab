"""Dispatch requests on disk, and the append-only audit log.

  <private folder>/dispatch-requests/             see dispatch_policy.private_home()
    pending/ started/ denied/ rejected/ failed/   one <id>.json per request, in the folder of its state
    handoffs/<id>/<name>                          the approved hand-off, as it was hashed; the job's report lands here
    audit.jsonl                                   one line per event, only ever appended to
    .lock                                         held while a request changes state
    marks/<kind>/<id>                             empty: notified, dialog or finished was done once for a request
    .dialog.lock                                  held while an Approve/Deny dialog is up

Callers hold lock() around a check and the change that depends on it.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from agentflow import dispatch_policy, inbox

Record = dict[str, Any]

STATES = ("pending", "started", "denied", "rejected", "failed")
# Beyond its timeout, how long a job without a report still counts as running: the venv and the start take time.
GRACE_S = 300


def root() -> Path:
    """Return the folder of the requests."""
    return dispatch_policy.private_home() / "dispatch-requests"


@contextlib.contextmanager
def lock() -> Iterator[None]:
    """Hold the one lock of the store, across processes."""
    inbox.ensure_dir(root())
    fd = os.open(root() / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing releases it


def _path(state: str, request_id: str) -> Path:
    return root() / state / f"{request_id}.json"


def load(state: str, request_id: str) -> Record | None:
    """Return one request in a state, or None; an id that is not a plain file name is never looked up."""
    if not inbox.SEGMENT_RE.fullmatch(request_id):
        return None
    try:
        record = json.loads(_path(state, request_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {**record, "id": request_id, "state": state} if isinstance(record, dict) else None


def records(state: str) -> list[Record]:
    """Return the requests in a state, oldest first."""
    found = [load(state, p.stem) for p in sorted((root() / state).glob("*.json"))]
    return [r for r in found if r is not None]


def exists(request_id: str) -> bool:
    """Tell whether an id has been used by a request, in any state."""
    return any(_path(state, request_id).exists() for state in STATES)


def save(state: str, record: Record) -> None:
    """Write a request into the folder of a state."""
    inbox.write_atomic(root() / state, f"{record['id']}.json", {**record, "state": state})


def move(request_id: str, source: str, target: str, **changes: Any) -> Record | None:
    """Move a request to another state; None when it is no longer there. The rename is the claim."""
    inbox.ensure_dir(root() / target)
    try:
        _path(source, request_id).rename(_path(target, request_id))
    except FileNotFoundError:
        return None
    record = load(target, request_id)
    if record is None:
        return None
    record.update(changes)
    save(target, record)
    return record


def snapshot(request_id: str, name: str, content: bytes) -> Path:
    """Keep the checked content of a hand-off where only an approval writes; the job reads this copy."""
    path = inbox.ensure_dir(root() / "handoffs" / request_id) / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(content)
    return path


def _mark_path(kind: str, request_id: str) -> Path:
    return root() / "marks" / kind / request_id


def marked(kind: str, request_id: str) -> bool:
    """Tell whether something was already done once for a request (see mark())."""
    return _mark_path(kind, request_id).exists()


def mark(kind: str, request_id: str) -> bool:
    """Record that something is done once for a request; False when it was recorded before, by any watcher."""
    path = _mark_path(kind, request_id)
    inbox.ensure_dir(path.parent)
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except FileExistsError:
        return False
    return True


@contextlib.contextmanager
def dialog_lock() -> Iterator[bool]:
    """Hold the right to show a dialog, across processes; yields False when another one is up."""
    inbox.ensure_dir(root())
    fd = os.open(root() / ".dialog.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def audit(event: str, request_id: str, **fields: Any) -> None:
    """Append one event to the audit log."""
    inbox.ensure_dir(root())
    line = {"at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()), "event": event, "id": request_id, **fields}
    fd = os.open(root() / "audit.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")


def is_running(record: Record, max_timeout_min: float) -> bool:
    """Tell whether an approved job may still be running: no report yet, and within its timeout."""
    report = record.get("report_path")
    if report and Path(report).exists():
        return False
    limit_s = float(record.get("timeout_min") or max_timeout_min) * 60 + GRACE_S
    return time.time() - float(record.get("started_ts") or 0) < limit_s


def running(max_timeout_min: float) -> list[Record]:
    """Return the approved jobs that may still be running."""
    return [r for r in records("started") if is_running(r, max_timeout_min)]


def approved_today() -> int:
    """Count the approvals of this local day, including the jobs that then failed to start."""
    today = time.localtime(time.time())[:3]
    done = records("started") + records("failed")
    return sum(1 for r in done if time.localtime(float(r.get("started_ts") or 0))[:3] == today)
