"""List, approve and deny requests for new headless jobs (docs/DISPATCH.md, "Requests from another session").

  python scripts/dispatch_requests.py list          # read new requests, show the pending ones (starts nothing)
  python scripts/dispatch_requests.py list --all    # every request, with its state
  python scripts/dispatch_requests.py approve <id>  # create the worktree and start the headless job
  python scripts/dispatch_requests.py deny <id> --reason "not now"

approve and deny are the owner's: they need an interactive terminal and ask you to type the request id.
That stops accidents and casual misuse by another session, not a determined process running as you.
The watcher can also ask in a dialog (docs/DISPATCH.md, "The dialog").
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agentflow import dispatch_policy, dispatch_requests, dispatch_store, inbox  # noqa: E402


def parse(argv: list[str] | None) -> argparse.Namespace:
    """Parse the command line."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="read new requests and show them").add_argument("--all", action="store_true")
    for name in ("approve", "deny"):
        sub.add_parser(name, help=f"{name} a pending request, at a terminal").add_argument("id")
    sub.choices["deny"].add_argument("--reason", default="", help="sent to the sender")
    return ap.parse_args(argv)


def _safe(value: object) -> str:
    """Keep a stored value from writing terminal control codes."""
    return "".join(c if c.isprintable() else "?" for c in str(value))


def describe(record: dispatch_store.Record, max_timeout_min: float) -> str:
    """Render one request for a terminal."""
    timeout = f"{record['timeout_min']} min" if record.get("timeout_min") else "dispatch default"
    lines = [
        f"{record['id']}  [{record['state']}]  {record.get('project')}  from {record.get('sender')}  {record.get('created')}",
        f"    branch {record.get('branch')}  worktree {record.get('worktree')}  timeout {timeout}",
        f"    handoff {record.get('handoff')}",
        f"    sha256 {record.get('sha256')}",
    ]
    if record.get("os_user"):
        lines.append(f"    decided by OS user {record['os_user']}")
    if record.get("reason"):
        lines.append(f"    reason: {record['reason']}")
    if record.get("report_path"):
        state = "may be running" if dispatch_store.is_running(record, max_timeout_min) else "finished or timed out"
        lines.append(f"    report {record['report_path']}  ({state})")
    return "\n".join(_safe(line) for line in lines)


def confirmation(verb: str) -> dispatch_requests.Confirm:
    """Ask at the terminal: show the request, its id and hand-off path, and want the id typed back.

    The prompt goes to stderr, so stdout stays one JSON result.
    """

    def ask(record: dispatch_store.Record) -> bool:
        request_id, handoff = _safe(record["id"]), _safe(record.get("handoff"))
        prompt = f"{describe(record, 0)}\n\nTo {verb} request {request_id}\n  with hand-off {handoff}\ntype the request id: "
        print(prompt, end="", file=sys.stderr, flush=True)
        return sys.stdin.readline().strip() == str(record["id"])

    return ask


def show(everything: bool) -> int:
    """Read new requests, then print the pending ones, or all of them."""
    try:
        policy = dispatch_policy.load()
    except dispatch_policy.PolicyError as exc:
        print(f"F4 is off: {exc}")
        return 1
    if policy is None:
        inbox.ensure_dir(dispatch_policy.private_home())  # mode 0700, ready for the policy
        print(dispatch_requests.off_reason())
        return 0
    dispatch_requests.ingest(policy)
    states = dispatch_store.STATES if everything else ("pending",)
    found = [r for state in states for r in dispatch_store.records(state)]
    print("\n".join(describe(r, policy.max_timeout_min) for r in found) if found else "No requests to show.")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point; returns the exit code."""
    args = parse(argv)
    if args.command == "list":
        return show(args.all)
    if args.command == "approve":
        result, wanted = dispatch_requests.approve(args.id, confirmation("approve")), "started"
    else:
        result, wanted = dispatch_requests.deny(args.id, confirmation("deny"), args.reason), "denied"
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == wanted else 1


if __name__ == "__main__":
    sys.exit(main())
