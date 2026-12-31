"""List the Claude Code sessions on this machine from their session cards (docs/SESSIONS.md).

  python3 scripts/agent_sessions.py                    # every card, most recently active first
  python3 scripts/agent_sessions.py --project Gasbot   # one project (folder name, case-insensitive)
  python3 scripts/agent_sessions.py --open             # sessions that have not ended
  python3 scripts/agent_sessions.py --json             # the cards as JSON
  python3 scripts/agent_sessions.py --since 2026-12-01 --until 2026-12-07   # from the history archive

One line per session:  id8  surface  project/role  model  effort  mode  ctx%  last-active  open|stale|ended
"-" marks a field the card does not know yet. "stale": not ended, but no update for 12 h
(session_card.STALE_AFTER_S), so the session most likely closed without SessionEnd. Cards live in ~/.agentflow/sessions (AGENTFLOW_HOME moves
it), so anything that can read that folder sees the same picture, without ~/.claude or a network port.
"(shared)" after an address: several live sessions take mail there, so send to a session id instead
(docs/INBOX.md); --json has it as "shared_address".

With --since or --until the list comes from ~/.agentflow/history.sqlite3 (agentflow/history.py), which the
dashboard writes: Claude Code and Codex sessions, also those whose transcripts are gone. One line per
session, its subagents added in:  id8  surface  project/role  model  effort  tokens  cost  turns  last-active
Stdlib only, Python 3.9+.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agentflow import history, inbox_bridge, session_card, transcripts  # noqa: E402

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


def line(card: dict[str, Any], now: float, shared: str | None = None) -> str:
    """Render one card as a single line; shared is the role address it shares with another live session."""
    who = f"{shared} (shared)" if shared else f"{card.get('project') or '?'}/{card.get('role') or '-'}"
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


def history_line(entry: history.Entry) -> str:
    """Render one archived session, with its subagents, as a single line."""
    tok, cost = entry["total_tokens"], entry["cost"]
    total = cost["total"]
    cols = [
        entry["id"][:8],
        entry["surface"] or "-",
        f"{entry['project']}/{entry['role'] or '-'}",
        entry["model"] or "-",
        entry["effort"] or "-",
        f"in {tok['input'] + tok['cache_write_5m'] + tok['cache_write_1h']:,}",
        f"out {tok['output']:,}",
        f"read {tok['cache_read']:,}",
        "not priced" if total is None else f"${total:.4f}",
        f"+ {cost['unpriced_tokens']:,} unpriced tokens" if total is not None and cost["unpriced_tokens"] else None,
        f"{entry['usage']['turns']} turns",
        datetime.fromtimestamp(entry["last_ts"]).strftime("%Y-%m-%d %H:%M"),
    ]
    return "  ".join(c for c in cols if c)


def archived(since: float, until: float | None, project: str | None) -> list[history.Entry]:
    """Return the archived sessions of a period; a subagent is counted inside its session, not listed."""
    found = history.entries(history.db_path(), since, until)
    ids = {e["id"] for e in found}
    want = project.lower() if project else None
    return [e for e in found if e["parent"] not in ids and (want is None or e["project"].lower() == want)]


def print_history(args: argparse.Namespace) -> int:
    """List sessions from the archive for --since/--until; raise ValueError for a bad date."""
    since = transcripts.local_time(args.since) if args.since else 0.0
    until = transcripts.local_time(args.until, end=True) if args.until else None
    if not history.db_path().is_file():
        print(f"No history archive at {history.db_path()} (the dashboard writes it: python -m dashboard.server)")
        return 0
    found = archived(since, until, args.project)
    if args.json:
        print(json.dumps(found, indent=2, ensure_ascii=False))
        return 0
    if not found:
        print("No archived sessions in that period.")
    for entry in found:
        print(history_line(entry))
    return 0


def main(argv: list[str] | None = None, now: float | None = None) -> int:
    """Command-line entry point."""
    ap = argparse.ArgumentParser(description="List Claude Code sessions from their session cards.")
    ap.add_argument("--project", help="only this project (checkout folder name, case-insensitive)")
    ap.add_argument("--open", action="store_true", help="only open sessions (not ended, updated in the last 12 h)")
    ap.add_argument("--json", action="store_true", help="print the cards as JSON")
    ap.add_argument("--since", help="list the history archive from this local date or time (2026-12-01 or 2026-12-01T09:00)")
    ap.add_argument("--until", help="list the history archive up to this local date (included) or time")
    args = ap.parse_args(argv)
    if args.since or args.until:
        if args.open:
            ap.error("--open reads the session cards: it cannot be combined with --since/--until")
        try:
            return print_history(args)
        except ValueError as exc:
            ap.error(f"bad date: {exc}")
        except sqlite3.Error as exc:
            ap.error(f"cannot read {history.db_path()}: {exc}")
    ts = time.time() if now is None else now
    cards = select(session_card.list_cards(), args.project, args.open, ts)
    shared = inbox_bridge.shared_sessions(ts)  # from every card, whatever the filters show
    if args.json:
        rows = [{**c, "state": session_card.state(c, ts), "shared_address": c["session_id"] in shared} for c in cards]
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return 0
    if not cards:
        print(f"No session cards in {session_card.sessions_dir()} (install them: python3 scripts/install_hooks.py --cards)")
        return 0
    for card in cards:
        print(line(card, ts, shared.get(card["session_id"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
