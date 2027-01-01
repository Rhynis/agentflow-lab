"""The macOS Approve/Deny dialog for a pending dispatch request (docs/DISPATCH.md, "The dialog").

ask() runs one osascript process and reads the answer from that process alone: its exit status and what it
prints. No file and no inbox message is an answer. The script is constant; every value shown is an argument
of its run handler, so nothing from a request is parsed as AppleScript.

Stdlib only, Python 3.9+.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

Runner = Callable[[list[str], float], "subprocess.CompletedProcess[str]"]  # runs a command with a timeout

OSASCRIPT = "/usr/bin/osascript"  # not looked up on PATH: this process's output decides a request
SHOWN_CHARS = 100
HASH_CHARS = 12
CLOSE_GRACE_S = 30  # beyond the dialog's own "giving up after"
ERROR_CHARS = 300
APPROVE, DENY = "approve", "deny"
ANSWERS = {"Approve": APPROVE, "deny": DENY}  # what the script returns when a button is pressed
TIMED_OUT = "timeout"
# item 1 is the number of seconds, so the first argument never starts with "-". The cancel button of
# `display dialog` raises error -128 instead of returning, which is how Deny arrives.
SCRIPT = (
    "on run argv",
    'set theText to "Sender: " & (item 2 of argv) & return & "Project: " & (item 3 of argv)',
    'set theText to theText & return & "Branch: " & (item 4 of argv) & return & "Hand-off: " & (item 5 of argv)',
    'set theText to theText & return & "sha256: " & (item 6 of argv)',
    "try",
    'set theReply to display dialog theText with title "Agent inbox: new job request" buttons {"Deny", "Approve"} '
    'default button "Deny" cancel button "Deny" giving up after ((item 1 of argv) as integer)',
    "on error number -128",
    'return "deny"',
    "end try",
    'if gave up of theReply then return "timeout"',
    "return button returned of theReply",
    "end run",
)


def _shown(value: object) -> str:
    """Make a value one short line: no control or direction characters, no runs of spaces."""
    printable = "".join(c if c.isprintable() else " " for c in str(value))
    text = " ".join(printable.split())
    return text if len(text) <= SHOWN_CHARS else f"{text[: SHOWN_CHARS - 1]}…"


def command(record: Mapping[str, Any], seconds: int) -> list[str]:
    """Build the osascript command that shows one request."""
    values = (record.get("sender"), record.get("project"), record.get("branch"), Path(str(record.get("handoff"))).name)
    return [
        OSASCRIPT,
        *(part for line in SCRIPT for part in ("-e", line)),
        str(seconds),
        *(_shown(v) for v in values),
        _shown(record.get("sha256"))[:HASH_CHARS],
    ]


def run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """Run the dialog's process."""
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


def ask(record: Mapping[str, Any], minutes: float, runner: Runner | None = None) -> tuple[str | None, str]:
    """Show the dialog and wait; return (APPROVE or DENY, '') or (None, why there is no answer)."""
    seconds = max(1, round(minutes * 60))
    try:
        done = (runner or run)(command(record, seconds), seconds + CLOSE_GRACE_S)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:  # ValueError: output that is not text
        return None, f"the dialog did not run: {exc}"[:ERROR_CHARS]
    if done.returncode:
        return None, f"osascript exit status {done.returncode}: {done.stderr.strip()[-ERROR_CHARS:]}"
    said = done.stdout.strip()
    if said == TIMED_OUT:
        return None, f"no answer in {minutes:g} min"
    if said not in ANSWERS:
        return None, "osascript printed no answer it should give"
    return ANSWERS[said], ""
