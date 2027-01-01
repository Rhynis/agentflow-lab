"""Tell the owner that a message is waiting: one macOS notification per new inbox message or outbox reply.

scripts/inbox_bridge.py --watch runs notify_new() on every pass for the claude.ai addresses
(inbox.claude_ai_addresses) and any address given with --notify. The notification shows the sender, a
subject made from the address and the msg_id, never the body. It reads the inbox and moves nothing; a
file the readers would refuse is not announced.

Once per message, also across restarts: each announced file leaves an empty marker in
AGENTFLOW_HOME/notified/<address>/. On the first pass for an address, what is already delivered or in the
outbox is marked without a notification (it is history); what is still pending is announced.

notify_request() announces a pending request for a new job; agentflow/dispatch_watch.py calls it.

osascript reports success whether or not macOS shows anything (docs/INBOX.md).

Stdlib only, Python 3.9+.
"""

from __future__ import annotations

import logging
import os
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

from agentflow import inbox

logger = logging.getLogger("agentflow.inbox_notify")

Runner = Callable[[list[str]], int]  # runs a command, returns its exit status

TITLE = "Agent inbox"
TIMEOUT_S = 10
BASELINE = ".baseline"  # no address segment starts with a dot
# The texts arrive as arguments of the run handler, so nothing from a message is parsed as AppleScript.
SCRIPT = (
    "on run argv",
    "display notification (item 1 of argv) with title (item 2 of argv) subtitle (item 3 of argv)",
    "end run",
)


def run_osascript(cmd: list[str]) -> int:
    """Run the notification command."""
    return subprocess.run(cmd, capture_output=True, timeout=TIMEOUT_S, check=False).returncode


def _display(text: str, subject: str) -> list[str]:
    return ["osascript", *(part for line in SCRIPT for part in ("-e", line)), text, TITLE, subject]


def command(msg: inbox.Message, subject: str) -> list[str]:
    """Build the osascript command for one message: sender and msg_id as text, never the body."""
    # The id is a free string in the file, so it is cut to the characters and length of a name.
    return _display(f"From {msg['from']} · msg_id {inbox._segment(msg['id'])}", subject)


def _send(cmd: list[str], what: str, runner: Runner) -> None:
    try:
        status = runner(cmd)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("inbox notify: %s not announced: %s", what, exc)
        return
    if status:
        logger.warning("inbox notify: %s not announced: osascript exit status %s", what, status)


def notify_request(sender: str, project: str, request_id: str, runner: Runner | None = None) -> None:
    """Announce a pending request for a new job (agentflow/dispatch_watch.py): who, which project, which id."""
    who = "/".join(inbox._segment(part) for part in sender.split("/")[:2])
    text = f"From {who} · project {inbox._segment(project)} · request {inbox._segment(request_id)}"
    _send(_display(text, "New job request"), request_id, runner or run_osascript)


def _mark(marker: Path) -> bool:
    """Create the marker; False when it already exists (announced before, or by another watcher)."""
    try:
        os.close(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except FileExistsError:
        return False
    return True


def _notify_address(address: str, runner: Runner) -> list[str]:
    box = inbox.inbox_dir(address)
    seen = inbox.ensure_dir(inbox.home().joinpath("notified", *inbox.parse_address(address)))
    first = not (seen / BASELINE).exists()
    # Pending before delivered: a message claimed between the two listings is still found.
    files: list[tuple[Path, str | None, str, bool]] = [(p, address, "New message", False) for p in sorted(box.glob("*.json"))]
    files += [(p, address, "New message", True) for p in sorted(box.joinpath("delivered").glob("*.json"))]
    files += [(p, None, "Reply", True) for p in sorted(inbox.outbox_dir(address).glob("*.json"))]
    done = []
    for path, expected, kind, history in files:
        marker = seen / path.name
        if marker.exists():
            continue
        msg, _ = inbox.read_checked(path, expected)
        if msg is None or not _mark(marker) or (first and history):
            continue
        _send(command(msg, f"{kind} for {address}"), str(msg["id"]), runner)
        done.append(str(msg["id"]))
    if first:
        _mark(seen / BASELINE)
    return done


def notify_new(addresses: Sequence[str] | None = None, runner: Runner | None = None) -> list[str]:
    """Announce every message of the addresses (default: the claude.ai ones) not announced yet; return their ids."""
    run = runner or run_osascript
    listed = inbox.claude_ai_addresses() if addresses is None else addresses
    return [msg_id for address in dict.fromkeys(listed) for msg_id in _notify_address(address, run)]
