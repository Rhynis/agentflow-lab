"""Claude Code hook: keep this session's card (agentflow/session_card.py) up to date. Prints nothing, always exits 0.

Installed by `python scripts/install_hooks.py --cards`. Claude Code runs it with the hook input on stdin.
Fields taken from the input (hooks reference, common input fields; each one only when present):
  session_id, transcript_path, cwd, permission_mode, model, effort.level, context_window.context_window_size
  SessionStart  also `source`: a new start or a resume clears `ended`
  SessionEnd    `reason` -> end_reason, and `ended` is set
and $CLAUDE_CODE_MESSAGING_SOCKET -> socket (the path only, never the token), which agentflow/inbox_bridge.py
writes inbox messages to.
$AGENTFLOW_HEADLESS -> headless (set by scripts/dispatch.py, agentflow/headless.py); a SessionStart without it,
such as an interactive resume of a job, clears it.
Inside a subagent (`agent_id` present) model, effort and context window belong to the subagent and are
skipped. Effort falls back to $CLAUDE_EFFORT, which the docs say holds the same level.
From the transcript tail (SessionStart and UserPromptSubmit while still unknown, every Stop):
entrypoint -> surface, version, gitBranch, and the last assistant usage -> context_used_pct.
Every Stop also records the API-equivalent cost of the session and its subagents (agentflow/card_cost.py).
The role is AGENTFLOW_ROLE (docs/INBOX.md). Project and worktree come from git in the launch folder
($CLAUDE_PROJECT_DIR, see session_card.project_dir), never from a later cwd; the branch follows cwd.
Stdlib only, Python 3.9+.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import IO, Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agentflow import card_cost, headless, session_card  # noqa: E402

EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "Stop", "SessionEnd")
SUBAGENT_SKIPS = ("model", "effort", "context_window_size")


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def input_fields(data: Mapping[str, Any], env: Mapping[str, str]) -> dict[str, Any]:
    """Return the card fields carried by one hook input (missing ones as None)."""
    effort = data.get("effort")
    window = data.get("context_window")
    size = window.get("context_window_size") if isinstance(window, dict) else None
    fields: dict[str, Any] = {
        "transcript_path": _str(data.get("transcript_path")),
        "cwd": _str(data.get("cwd")),
        "permission_mode": _str(data.get("permission_mode")),
        "model": _str(data.get("model")),
        "effort": _str(effort.get("level")) if isinstance(effort, dict) else None,
        "context_window_size": size if isinstance(size, int) and size > 0 else None,
        "role": _str(env.get("AGENTFLOW_ROLE")),
        "headless": True if headless.flagged(env) else None,
        "socket": _str(env.get("CLAUDE_CODE_MESSAGING_SOCKET")),  # the path only: the token is never read
    }
    if data.get("agent_id"):
        for key in SUBAGENT_SKIPS:
            fields[key] = None
    elif fields["effort"] is None:
        fields["effort"] = _str(env.get("CLAUDE_EFFORT"))
    return fields


def _needs_transcript(event: str, card: Mapping[str, Any]) -> bool:
    if event == "Stop":
        return True
    return event in ("SessionStart", "UserPromptSubmit") and not (card.get("surface") and card.get("claude_code_version"))


def cost_fields(data: Mapping[str, Any], session_id: str) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Cost fields for a Stop event; nothing when the transcript cannot be read (or read in time)."""
    path = _str(data.get("transcript_path"))
    if not path or data.get("agent_id"):
        return {}, ()
    try:
        tally = card_cost.session_cost(path, session_id)
    except Exception:  # noqa: BLE001 - a cost problem must not stop the rest of the card
        return {}, ()
    return card_cost.card_fields(tally) if tally else ({}, ())


def run(data: Mapping[str, Any], env: Mapping[str, str] | None = None, now: float | None = None) -> bool:
    """Update the card of the session in a hook input; return True when the file was written."""
    event, sid = data.get("hook_event_name"), data.get("session_id")
    if event not in EVENTS or not session_card.valid_id(sid):
        return False
    env = os.environ if env is None else env
    ts = time.time() if now is None else now
    card = session_card.read(str(sid)) or {}
    fields = input_fields(data, env)
    clear: tuple[str, ...] = ()
    if fields["transcript_path"] and _needs_transcript(str(event), card):
        facts = session_card.transcript_facts(fields["transcript_path"])
        window = fields["context_window_size"] or card.get("context_window_size")
        fields["context_used_pct"] = session_card.context_pct(facts.pop("context_tokens", None), window)
        fields.update({k: v for k, v in facts.items() if v})
    launch = session_card.project_dir(data, env, card)
    if launch and launch != card.get("project_dir"):  # project and worktree never follow a later `cd`
        fields.update(session_card.git_facts(launch), project_dir=launch)
    if fields["cwd"] and fields["cwd"] != card.get("cwd"):  # the branch does; live git beats the transcript
        fields["branch"] = session_card.git_facts(fields["cwd"])["branch"] or fields.get("branch")
    if event == "Stop":
        cost, clear = cost_fields(data, str(sid))
        fields.update(cost)
    elif event == "SessionStart":
        # Claude Code exports the socket before any hook runs, so a start without one has no socket.
        clear = ("ended", "end_reason", *(name for name in ("socket", "headless") if not fields[name]))
    elif event == "SessionEnd":
        fields["ended"] = session_card.iso(ts)
        fields["end_reason"] = _str(data.get("reason")) or "other"
    return session_card.update(str(sid), clear=clear, now=ts, **fields)


def main(stdin: IO[str] = sys.stdin) -> int:
    """Hook entry point: read the input, update the card, never fail the session."""
    try:
        data = json.loads(stdin.read() or "{}")
        if isinstance(data, dict):
            run(data)
    except Exception:  # noqa: BLE001 - a hook must never fail a prompt or a tool call
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
