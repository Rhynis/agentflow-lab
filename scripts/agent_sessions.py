"""List the Claude Code sessions on this machine from their session cards (docs/SESSIONS.md).

  python3 scripts/agent_sessions.py                    # every card, most recently active first
  python3 scripts/agent_sessions.py --project Gasbot   # one project (folder name, case-insensitive)
  python3 scripts/agent_sessions.py --open             # sessions that have not ended
  python3 scripts/agent_sessions.py --json             # the cards as JSON

One line per session:  id8  surface  project/role  model  effort  mode  ctx%  last-active  open|stale|ended
"-" marks a field the card does not know yet. "stale": not ended, but no update for 12 h
(session_card.STALE_AFTER_S), so the session most likely closed without SessionEnd. Cards live in ~/.agentflow/sessions (AGENTFLOW_HOME moves
it), so anything that can read that folder sees the same picture, without ~/.claude or a network port.
Stdlib only, Python 3.9+.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agentflow import session_card  # noqa: E402

MINUTE, HOUR, DAY = 60, 3600, 86400


def age(card: dict[str, Any], now: float) -> str:
    """Time since the card was last updated, as '42s', '5m', '3h' or '2d' ago."""
    ts = session_card.parse_iso(card.get("updated"))
    if ts is None:
        return "-"
    secs = max(0, int(now - ts))
    for size, unit in ((DAY, "d"), (HOUR, "h"), (MINUTE, "m")):
        if secs >= size:
            return f"{secs // size}{unit} ago"
    return f"{secs}s ago"


def line(card: dict[str, Any], now: float) -> str:
    """Render one card as a single line."""
    who = f"{card.get('project') or '?'}/{card.get('role') or '-'}"
    pct = card.get("context_used_pct")
    state = session_card.state(card, now)
    if state == "ended":
        state = f"ended({card.get('end_reason') or 'other'})"
    cols = [
        str(card.get("session_id") or "?")[:8],
        card.get("surface") or "-",
        who,
        card.get("model") or "-",
        card.get("effort") or "-",
        card.get("permission_mode") or "-",
        f"{pct}%" if pct is not None else "-",
        age(card, now),
        state,
    ]
    return "  ".join(str(c) for c in cols)


def select(cards: list[dict[str, Any]], project: str | None, open_only: bool, now: float) -> list[dict[str, Any]]:
    """Filter cards by project (case-insensitive) and, with open_only, keep only open ones (not ended, not stale)."""
    want = project.lower() if project else None
    return [
        c
        for c in cards
        if (want is None or str(c.get("project") or "").lower() == want)
        and not (open_only and session_card.state(c, now) != "open")
    ]


def main(argv: list[str] | None = None, now: float | None = None) -> int:
    """Command-line entry point."""
    ap = argparse.ArgumentParser(description="List Claude Code sessions from their session cards.")
    ap.add_argument("--project", help="only this project (checkout folder name, case-insensitive)")
    ap.add_argument("--open", action="store_true", help="only open sessions (not ended, updated in the last 12 h)")
    ap.add_argument("--json", action="store_true", help="print the cards as JSON")
    args = ap.parse_args(argv)
    ts = time.time() if now is None else now
    cards = select(session_card.list_cards(), args.project, args.open, ts)
    if args.json:
        print(json.dumps([{**c, "state": session_card.state(c, ts)} for c in cards], indent=2, ensure_ascii=False))
        return 0
    if not cards:
        print(f"No session cards in {session_card.sessions_dir()} (install them: python3 scripts/install_hooks.py --cards)")
        return 0
    for card in cards:
        print(line(card, ts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
