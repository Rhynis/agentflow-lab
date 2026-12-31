"""Deliver pending agent-inbox messages to live sessions through their sockets (docs/INBOX.md).

  python3 scripts/inbox_bridge.py                      # one pass over every address
  python3 scripts/inbox_bridge.py --watch              # keep delivering, until Ctrl-C
  python3 scripts/inbox_bridge.py --watch --interval 5 # seconds between passes (default 2)
  python3 scripts/inbox_bridge.py --watch --notify agentflow-lab/owner   # notify for this address too
  python3 scripts/inbox_bridge.py --watch --no-notify

scripts/agent_send.py already runs a pass for the address it sends to. --watch is for files that
appear without it, such as those the claude.ai session writes through the desktop mount. It is
optional: without it those wait for the inbox hook. --watch also shows a macOS notification for each
new message or reply addressed to a claude.ai chat (AGENTFLOW_HOME/claude_ai.json, read at start; only
claude-ai without it) or to an address given with --notify (agentflow/inbox_notify.py). Stdlib only,
Python 3.9+.
"""

from __future__ import annotations

import argparse
import functools
import logging
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agentflow import inbox, inbox_bridge, inbox_notify  # noqa: E402


def _address(value: str) -> str:
    return "/".join(inbox.parse_address(value))


def parse(argv: list[str] | None) -> argparse.Namespace:
    """Parse the command line."""
    ap = argparse.ArgumentParser(description="Deliver agent-inbox messages through Claude Code's session sockets.")
    ap.add_argument("--watch", action="store_true", help="keep delivering until Ctrl-C")
    ap.add_argument("--interval", type=float, default=inbox_bridge.POLL_S, help="seconds between passes with --watch")
    ap.add_argument("--notify", action="append", type=_address, metavar="ADDRESS", help="notify for this address too")
    ap.add_argument("--no-notify", action="store_true", help="show no notification")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point; returns the exit code."""
    args = parse(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.watch:
        notify = None
        if not args.no_notify:
            try:
                chats = inbox.claude_ai_addresses()
            except ValueError as exc:
                print(f"inbox_bridge: {exc}", file=sys.stderr)
                return 2
            notify = functools.partial(inbox_notify.notify_new, [*chats, *(args.notify or [])])
        try:
            inbox_bridge.watch(threading.Event(), args.interval, notify)
        except KeyboardInterrupt:
            return 0
        return 0
    for msg_id, session_id in inbox_bridge.deliver_all():
        print(f"Delivered {msg_id} to session {session_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
