"""Requests for new headless jobs (F4, docs/DISPATCH.md): a message asks, the owner decides.

A JSON body sent to <project>/dispatch is checked against the policy (agentflow/dispatch_policy.py) and
becomes a pending request, or goes to that inbox's rejected/ with the reason. Nothing starts until
approve() is confirmed by a person, at an interactive terminal or in the dialog the watcher shows
(agentflow/dispatch_watch.py); there is no automatic approval. Every step is in the audit log
(agentflow/dispatch_store.py) and the sender gets a reply in its outbox.

Requests arrive through the inbox and are copied into the private folder, which is where they are decided.
The terminal requirement stops accidents and casual misuse by another session. It does not stop a
determined process running as the same user, which can fake a terminal or edit the private folder.
"""

from __future__ import annotations

import json
import logging
import os
import pwd
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agentflow import dispatch_job, dispatch_policy, inbox, inbox_wake
from agentflow import dispatch_store as store
from agentflow.dispatch_policy import Policy, PolicyError, Refused

logger = logging.getLogger("agentflow.dispatch_requests")

Record = store.Record
Confirm = Callable[[Record], bool]  # shows a pending request to the person deciding; True when they typed its id

ROLE = inbox.REQUEST_ROLE  # <project>/dispatch: requests arrive here, and no session is given them
NO_TERMINAL = "approve and deny need an interactive terminal: stdin is not a TTY"
NOT_PENDING = "no pending request with this id"
CREATED_CHARS = 40
TERMINAL, DIALOG = "terminal", "dialog"  # where the person decides
SHOWN = ("id", "project", "sender", "branch", "worktree", "handoff", "created", "timeout_min")


def off_reason() -> str:
    """Say why F4 is off when there is no policy file."""
    return f"F4 is off: no policy at {dispatch_policy.policy_path()}"


def address(project: str) -> str:
    """Return the address requests for a project are sent to."""
    return f"{project}/{ROLE}"


def _projects_with_requests() -> list[str]:
    found = (inbox.home() / "inbox").glob(f"*/{ROLE}")
    return sorted(p.parent.name for p in found if p.is_dir() and inbox.is_address(address(p.parent.name)))


def unread() -> int:
    """Count the messages to a dispatch address that no scan has read yet."""
    return sum(len(list(inbox.inbox_dir(address(p)).glob("*.json"))) for p in _projects_with_requests())


def _reply(project: str, sender: str, request_id: str, status: str, **extra: Any) -> None:
    body = json.dumps({"request": request_id, "status": status, **extra}, ensure_ascii=False)
    try:
        inbox_wake.reply(sender, body, address(project), request_id)  # also wakes the session that asked
    except (OSError, ValueError):  # the decision stands; the audit log has it
        logger.warning("dispatch: no reply written to %r for %r", sender, request_id, exc_info=True)


def _cap_problem(policy: Policy) -> str | None:
    jobs = len(store.running(policy.max_timeout_min))
    if jobs >= policy.max_concurrent:
        return f"max_concurrent reached: {jobs} job(s) running"
    if store.approved_today() >= policy.daily_cap:
        return f"daily cap reached: {policy.daily_cap} job(s) approved today"
    return None


def _new_record(policy: Policy, project: str, msg: inbox.Message) -> Record:
    if msg["from"] not in policy.senders:
        raise Refused(f"sender {msg['from']!r} is not allowed")
    if not inbox.SEGMENT_RE.fullmatch(msg["id"]):
        raise Refused(f"bad message id {msg['id'][:100]!r}")
    if store.exists(msg["id"]):
        raise Refused("duplicate: a request with this id is already recorded")
    request = dispatch_policy.parse_body(msg["body"])
    path, content = dispatch_policy.check(policy, project, msg["from"], request)
    problem = _cap_problem(policy)
    if problem:
        raise Refused(problem)
    return {
        "id": msg["id"],
        "project": project,
        "sender": msg["from"],
        "created": "".join(c for c in msg["created"][:CREATED_CHARS] if c.isprintable()),  # free text in the message file
        "handoff": str(path),
        "sha256": dispatch_policy.digest(content),
        "branch": request.branch,
        "worktree": request.worktree,
        "timeout_min": request.timeout_min,
    }


def _reject_message(taken: Path, reason: str) -> None:
    pending = taken.with_name(taken.name.split(inbox.CLAIMED)[0])
    inbox.settle(taken, delivered=False)
    inbox.reject(pending, reason)


def _take(policy: Policy, project: str, path: Path) -> Record | None:
    """Turn one inbox file into a pending request, or reject it."""
    taken = inbox.claim(path)
    if taken is None:
        return None
    msg, reason = inbox.read_checked(taken, address(project))
    record = None
    if msg is not None:
        try:
            record = _new_record(policy, project, msg)
        except Refused as exc:
            reason = str(exc)
    if record is None:
        _reject_message(taken, reason)
        request_id = msg["id"] if msg and inbox.SEGMENT_RE.fullmatch(msg["id"]) else path.stem
        sender = msg["from"] if msg else None
        store.audit("rejected", request_id, project=project, sender=sender, reason=reason)
        if sender in policy.senders:  # nobody else learns what the policy allows
            _reply(project, str(sender), request_id, "rejected", reason=reason)
        return None
    store.save("pending", record)
    store.audit("requested", record["id"], **{k: record[k] for k in ("project", "sender", "branch", "handoff", "sha256")})
    inbox.settle(taken, delivered=True)
    return {**record, "state": "pending"}


def ingest(policy: Policy) -> list[Record]:
    """Read every message waiting at a dispatch address; return the new pending requests. Starts nothing."""
    new = []
    with store.lock():
        for project in _projects_with_requests():
            folder = inbox.inbox_dir(address(project))
            inbox.recover(folder)
            for path in sorted(folder.glob("*.json")):
                record = _take(policy, project, path)
                if record:
                    new.append(record)
    return new


def _who(via: str) -> dict[str, str]:
    """What the audit log says of a decision: the OS user, not a name anyone claimed, and where it was made."""
    try:
        user = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        user = f"uid {os.getuid()}"
    return {"os_user": user, **({"via": DIALOG} if via == DIALOG else {"terminal": "interactive"})}


def _close(record: Record, source: str, target: str, reason: str, **who: str | None) -> dict[str, str]:
    """End a request without a job: move it, audit it and answer the sender."""
    store.move(record["id"], source, target, reason=reason, **who)
    store.audit(target, record["id"], reason=reason, **who)
    _reply(str(record.get("project")), str(record.get("sender")), record["id"], target, reason=reason)
    return {"id": record["id"], "status": target, "reason": reason}


def _recheck(policy: Policy, record: Record) -> bytes:
    """Check a pending request again, against today's policy and the hand-off as it is now."""
    body = {k: record[k] for k in ("handoff", "branch", "worktree", "timeout_min") if record.get(k) is not None}
    request = dispatch_policy.parse_body(json.dumps(body))
    _, content = dispatch_policy.check(policy, str(record.get("project")), str(record.get("sender")), request)
    if dispatch_policy.digest(content) != record.get("sha256"):
        raise Refused("the hand-off changed since the request")
    return content


class NotDecided(Exception):
    """An approve or deny that ends without a job; `result` is what the caller reports."""

    def __init__(self, request_id: str, reason: str, status: str = "refused") -> None:
        """Carry one request's id, the reason, and the state the request is now in ("refused": unchanged)."""
        super().__init__(reason)
        self.result = {"id": request_id, "status": status, "reason": reason}


def _ask(request_id: str, confirm: Confirm, via: str) -> Record:
    """Show one pending request to the person deciding and return it once confirmed. Holds no lock."""
    if via != DIALOG and not sys.stdin.isatty():
        raise NotDecided(request_id, NO_TERMINAL)
    record = store.load("pending", request_id)
    if record is None:
        raise NotDecided(request_id, NOT_PENDING)
    if not confirm(record):
        unmet = (
            "the request changed while the dialog was open" if via == DIALOG else "not confirmed: type the request id to decide"
        )
        raise NotDecided(request_id, f"{unmet}; the request stays pending")
    return record


def _still(shown: Record) -> Record:
    """Under the lock: the pending request, provided it is still what the person saw."""
    record = store.load("pending", shown["id"])
    if record is None:
        raise NotDecided(shown["id"], NOT_PENDING)
    if record != shown:
        raise NotDecided(shown["id"], "the request changed while you were reading it: look again")
    return record


def _claim(policy: Policy, shown: Record, via: str) -> tuple[Record, bytes]:
    """Under the lock: take a confirmed request for one approver."""
    record = _still(shown)
    who = _who(via)
    try:
        content = _recheck(policy, record)
    except Refused as exc:
        _close(record, "pending", "rejected", str(exc), **who)
        raise NotDecided(record["id"], str(exc), "rejected") from exc
    problem = _cap_problem(policy)
    if problem:
        raise NotDecided(record["id"], f"{problem}; the request stays pending")
    claimed = store.move(record["id"], "pending", "started", started_ts=time.time(), **who)
    if claimed is None:
        raise NotDecided(record["id"], NOT_PENDING)
    store.audit("approved", record["id"], **who)
    return claimed, content


def _start(policy: Policy, record: Record, content: bytes) -> dict[str, str]:
    repo = policy.projects[record["project"]]
    try:
        handoff = store.snapshot(record["id"], Path(record["handoff"]).name, content)
        worktree = dispatch_job.create_worktree(repo, record["branch"], record["worktree"])
        dispatch_job.setup_venv(worktree)
        report = dispatch_job.start(handoff, repo, worktree, record.get("timeout_min"))
    except (dispatch_job.JobError, OSError) as exc:
        who = {k: record[k] for k in ("os_user", "terminal", "via") if k in record}
        with store.lock():
            return _close(record, "started", "failed", str(exc), **who)
    with store.lock():
        store.save("started", {**record, "report_path": report})
        store.audit("started", record["id"], job_id=Path(report).stem, report_path=report, worktree=str(worktree))
    _reply(record["project"], record["sender"], record["id"], "started", report_path=report)
    return {"id": record["id"], "status": "started", "report_path": report, "worktree": str(worktree)}


def _policy_for(request_id: str) -> Policy:
    try:
        policy = dispatch_policy.load()
    except PolicyError as exc:
        raise NotDecided(request_id, str(exc)) from exc
    if policy is None:
        raise NotDecided(request_id, off_reason())
    return policy


def approve(request_id: str, confirm: Confirm, via: str = TERMINAL) -> dict[str, str]:
    """Start the job of one pending request a person confirmed; status: started, refused, rejected or failed.

    via=DIALOG is for the watcher, which has the click of a person instead of a terminal.
    """
    try:
        policy = _policy_for(request_id)
        shown = _ask(request_id, confirm, via)
        with store.lock():
            record, content = _claim(policy, shown, via)
    except NotDecided as stop:
        return stop.result
    return _start(policy, record, content)


def deny(request_id: str, confirm: Confirm, reason: str = "", via: str = TERMINAL) -> dict[str, str]:
    """Turn down one pending request a person confirmed."""
    try:
        _policy_for(request_id)  # without a usable policy F4 is off, for this too
        shown = _ask(request_id, confirm, via)
        with store.lock():
            return _close(_still(shown), "pending", "denied", reason, **_who(via))
    except NotDecided as stop:
        return stop.result


def report_finished(record: Record) -> bool:
    """Tell the sender, once, how an approved job ended; False while it has no complete report."""
    report = record.get("report_path")
    if not report or store.marked("finished", record["id"]):
        return False
    ended = dispatch_job.outcome(Path(report))
    if ended is None or not store.mark("finished", record["id"]):
        return False
    store.audit("finished", record["id"], **ended)
    _reply(str(record.get("project")), str(record.get("sender")), record["id"], "finished", **ended)
    return True


def overview() -> dict[str, Any]:
    """Return what the dashboard shows: the pending requests. Reads only; nothing is moved or started."""
    off: dict[str, Any] = {"enabled": False, "error": None, "unread": 0, "pending": []}
    try:
        policy = dispatch_policy.load()
    except PolicyError as exc:
        return {**off, "error": str(exc)}
    if policy is None:
        return off
    pending = [{k: r.get(k) for k in SHOWN} for r in store.records("pending")]
    return {"enabled": True, "error": None, "unread": unread(), "pending": pending}
