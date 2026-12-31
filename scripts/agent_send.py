"""Send a message to a running Claude Code session through the agent inbox, or read the replies.

  python scripts/agent_send.py --to qiki/planner "Phase 3 is merged, plan 3.4"
  echo "long text" | python scripts/agent_send.py --to qiki/planner --from claude-ai
  python scripts/agent_send.py --to qiki/owner --from qiki/planner --reply-to <msg_id> "done"   # a reply: to the outbox
  python scripts/agent_send.py --read-outbox agentflow-lab/planner   # replies addressed to it or sent by it

An address is 'project/role' (project = the git repository name, e.g. agentflow-lab/planner) or a Claude
Code session id. --from defaults to AGENTFLOW_FROM, then 'owner'. Messages land in AGENTFLOW_HOME
(default ~/.agentflow). A message to an address a live session holds is also handed to it at once through
its socket (agentflow/inbox_bridge.py); otherwise it waits.
Stdlib only: any terminal, or the claude.ai session through its desktop link, can run it.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import IO

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agentflow import inbox, inbox_bridge  # noqa: E402


def push(address: str) -> None:
    """Hand the message to a live session at the address now; a failure leaves it pending, not unsent."""
    try:
        for msg_id, session_id in inbox_bridge.deliver(address):
            print(f"Delivered {msg_id} through the socket of session {session_id}")
    except (OSError, ValueError) as exc:
        print(f"agent_send: socket delivery failed, the message stays pending: {exc}", file=sys.stderr)


def parse(argv: list[str] | None) -> argparse.Namespace:
    """Parse the command line."""
    ap = argparse.ArgumentParser(description="Agent inbox: send a message or read replies.")
    ap.add_argument("text", nargs="?", help="message body; read from stdin when omitted")
    ap.add_argument("--to", help="address: project/role or a session id")
    ap.add_argument("--from", dest="sender", default=os.getenv("AGENTFLOW_FROM") or "owner", help="your own address")
    ap.add_argument("--reply-to", help="msg_id this answers; the reply goes to the outbox of --to")
    ap.add_argument("--read-outbox", metavar="ADDRESS", help="print the replies addressed to or sent by ADDRESS")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None, stdin: IO[str] = sys.stdin) -> int:
    """Command-line entry point; returns the exit code."""
    args = parse(argv)
    try:
        if args.read_outbox:
            msgs = inbox.read_outbox(args.read_outbox)
            print("\n\n".join(inbox.format_message(m) for m in msgs) if msgs else f"No replies for {args.read_outbox}.")
            return 0
        if not args.to:
            print("agent_send: --to or --read-outbox is required", file=sys.stderr)
            return 2
        body = args.text if args.text is not None else stdin.read()
        if not body.strip():
            print("agent_send: empty message", file=sys.stderr)
            return 2
        if args.reply_to:
            path = inbox.reply(args.to, body, sender=args.sender, reply_to=args.reply_to)
            print(f"Replied: outbox/{args.to}/{path.name}")
        else:
            path = inbox.send(args.to, body, sender=args.sender)
            print(f"Sent: inbox/{args.to}/{path.name}  ({inbox.counts(args.to)['pending']} pending)")
            push(args.to)
    except ValueError as exc:
        print(f"agent_send: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
