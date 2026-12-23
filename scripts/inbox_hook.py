"""Claude Code hook: hand pending agent-inbox messages to the session (the fallback where channels do not load).

Installed by `python scripts/install_hooks.py --inbox`. Claude Code runs it with the hook input on stdin:
  UserPromptSubmit -> prints {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": ...}}
  Stop             -> prints {"decision": "block", "reason": ...} once, when a message is pending
                      (never when stop_hook_active is true, so it cannot loop)
Each delivered message is moved to delivered/ first: the rename is the claim, so the channel server and
this hook never deliver the same message twice. Stdlib only; with an empty inbox it prints nothing.
The address is named after the folder the session started in ($CLAUDE_PROJECT_DIR, see
agentflow.session_card.project_dir), never the current cwd, so a `cd` does not move the inbox.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import IO, Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from agentflow import inbox, session_card  # noqa: E402

SEND = HERE / "agent_send.py"


def context_text(msgs: list[inbox.Message], address: str) -> str:
    """Render delivered messages for Claude, with the command that answers them."""
    blocks = "\n\n".join(
        f'<inbox-message msg_id="{m["id"]}" from="{m["from"]}" reply_to="{m.get("reply_to") or ""}">\n{m["body"]}\n</inbox-message>'
        for m in msgs
    )
    how = f'To answer one: python3 {SEND} --from {address} --to <from> --reply-to <msg_id> "<text>"'
    return f"Agent inbox ({address}): {len(msgs)} new message(s). {inbox.PREAMBLE}\n{how}\n\n{blocks}"


def run(data: dict[str, Any]) -> dict[str, Any] | None:
    """Claim this session's pending messages and return the hook output, or None when there is nothing."""
    event = data.get("hook_event_name")
    if event not in ("UserPromptSubmit", "Stop") or (event == "Stop" and data.get("stop_hook_active")):
        return None
    sid = data.get("session_id")
    card = session_card.read(str(sid)) or {} if inbox.is_address(sid) else {}
    address = inbox.session_address(session_card.project_dir(data, os.environ, card) or os.getcwd())
    msgs = inbox.claim_pending(address)
    if inbox.is_address(sid):
        inbox.register(str(sid), address, via="hook")
        msgs += inbox.claim_pending(str(sid))
    if not msgs:
        return None
    text = context_text(msgs, address)
    if event == "Stop":
        return {"decision": "block", "reason": text}
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}


def main(stdin: IO[str] = sys.stdin, stdout: IO[str] = sys.stdout) -> int:
    """Hook entry point: never fails the prompt; prints JSON only when there is something to deliver."""
    try:
        data = json.loads(stdin.read() or "{}")
    except json.JSONDecodeError:
        return 0
    out = run(data) if isinstance(data, dict) else None
    if out:
        stdout.write(json.dumps(out) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
