"""The watcher's part of dispatch requests (docs/DISPATCH.md): run by scripts/inbox_bridge.py --watch.

Each pass, while a usable policy exists: read new requests in, tell the sender of a finished job, notify the
owner of each new pending request, and, when the policy says "approve_dialog": true, show one Approve/Deny
dialog. Each of these happens once per request, also across restarts (dispatch_store.mark).

A finished job is observed here, not in the job: the watcher runs on the Mac, where the sender's session can
be woken, and reads whatever report dispatch.py wrote, so the job itself needs no inbox and no new argument.

The dialog is waited for in a thread, so a pass never blocks. Its answer is what the osascript process this
watcher started printed, and nothing else.

Stdlib only, Python 3.9+; approving needs what scripts/dispatch.py and the new worktree need, 3.11.
"""

from __future__ import annotations

import logging
import sys
import threading

from agentflow import dispatch_dialog, dispatch_policy, dispatch_requests, inbox_notify
from agentflow import dispatch_store as store
from agentflow.dispatch_policy import Policy, PolicyError

logger = logging.getLogger("agentflow.dispatch_watch")

JOB_PYTHON = (3, 11)


def _can_start_jobs() -> bool:
    """Tell whether a job approved here would run: it uses this python."""
    return sys.version_info >= JOB_PYTHON


class Watcher:
    """The state of one watcher between passes: the dialog that is up, and what was already logged."""

    def __init__(
        self,
        notify: bool = True,
        notifier: inbox_notify.Runner | None = None,
        dialog: dispatch_dialog.Runner | None = None,
    ) -> None:
        """Set up; notifier and dialog replace the osascript runners."""
        self.notify = notify
        self._notifier = notifier
        self._dialog = dialog
        self._waiting: threading.Thread | None = None
        self._noted: set[str] = set()

    def _note_once(self, text: str) -> None:
        if text not in self._noted:
            self._noted.add(text)
            logger.warning("dispatch: %s", text)

    def _policy(self) -> Policy | None:
        if not dispatch_policy.policy_path().exists():  # F4 is off: touch nothing
            return None
        try:
            return dispatch_policy.load()
        except PolicyError as exc:
            self._note_once(f"F4 is off: {exc}")
            return None

    def step(self) -> None:
        """Run one pass. Starts no job by itself and does not wait for the dialog."""
        policy = self._policy()
        if policy is None:
            return
        dispatch_requests.ingest(policy)
        for record in store.records("started"):
            dispatch_requests.report_finished(record)
        pending = store.records("pending")
        if self.notify:
            self._announce(pending)
        if policy.approve_dialog:
            self._offer(policy, pending)

    def wait(self) -> None:
        """Wait for the dialog that is up, if any, and for what its answer starts."""
        if self._waiting:
            self._waiting.join()

    def _announce(self, pending: list[store.Record]) -> None:
        for record in pending:
            if store.mark("notified", record["id"]):
                inbox_notify.notify_request(str(record.get("sender")), str(record.get("project")), record["id"], self._notifier)

    def _offer(self, policy: Policy, pending: list[store.Record]) -> None:
        """Start a thread for the oldest request that has had no dialog, unless one is still at work."""
        if self._waiting and self._waiting.is_alive():
            return
        record = next((r for r in pending if not store.marked("dialog", r["id"])), None)
        if record is None:
            return
        if not _can_start_jobs():
            self._note_once("no approve dialog: run the watcher with Python 3.11 or newer; approve at a terminal")
            return
        self._waiting = threading.Thread(target=self._decide, args=(record, policy.approve_dialog_timeout_min))
        self._waiting.start()

    def _decide(self, record: store.Record, minutes: float) -> None:
        try:
            with store.dialog_lock() as free:
                if not free or not store.mark("dialog", record["id"]):
                    return
                store.audit("dialog_shown", record["id"])
                answer, why = dispatch_dialog.ask(record, minutes, self._dialog)
            _apply(record, answer, why)
        except Exception:  # noqa: BLE001 - the thread's last line of defence: the request stays as it is
            logger.exception("dispatch: dialog for %s failed", record["id"])


def _apply(shown: store.Record, answer: str | None, why: str) -> None:
    """Do what the person clicked, through approve() and deny(), for the request as it was shown."""
    request_id = shown["id"]
    if answer is None:
        store.audit("dialog_unanswered", request_id, reason=why)
        logger.warning("dispatch: %s stays pending: %s. Decide with scripts/dispatch_requests.py", request_id, why)
        return

    def unchanged(record: store.Record) -> bool:
        return record == shown

    decide = dispatch_requests.approve if answer == dispatch_dialog.APPROVE else dispatch_requests.deny
    result = decide(request_id, unchanged, via=dispatch_requests.DIALOG)
    logger.info("dispatch: %s %s in the dialog: %s", request_id, result["status"], result.get("reason", ""))
