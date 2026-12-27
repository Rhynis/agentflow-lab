"""API-equivalent cost of Claude Code sessions, computed from their transcripts (docs/COSTS.md).

  python3 scripts/agent_cost.py                              # every session, main and subagents
  python3 scripts/agent_cost.py --session 1f0c2a9b           # one session (id or its start)
  python3 scripts/agent_cost.py --project Gasbot --by day    # one project, per local day
  python3 scripts/agent_cost.py --since 2026-12-01 --until 2026-12-24 --by model
  python3 scripts/agent_cost.py --json

An estimate at list price from token counts, not a bill. It uses the same functions as the dashboard
(agentflow/transcripts.py, agentflow/pricing.py), reads the same folders and only reads. Codex
sessions are not priced. Stdlib only, Python 3.9+.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agentflow import pricing, transcripts  # noqa: E402

NOTE = "API-equivalent estimate at list price, not your bill"
Record = transcripts.Record


def load() -> transcripts.Ledger:
    """Read every Claude Code transcript."""
    ledger = transcripts.Ledger()
    for path in transcripts.claude_files(transcripts.claude_roots()):
        ledger.read(path)
    return ledger


def when(text: str, end: bool = False) -> float:
    """Parse --since/--until (local time). A bare date as the end includes that whole day."""
    moment = datetime.fromisoformat(text)
    if end and len(text) == 10:
        moment += timedelta(days=1)
    return moment.timestamp()


def select(ledger: transcripts.Ledger, args: argparse.Namespace) -> list[Record]:
    """Keep the requests that match --project, --session, --since and --until."""
    since = when(args.since) if args.since else None
    until = when(args.until, end=True) if args.until else None
    project = args.project.lower() if args.project else None
    return [
        r
        for r in ledger.records.values()
        if (not args.session or r.session.startswith(args.session))
        and (project is None or transcripts.project_of(ledger.cwds.get(r.session))[0].lower() == project)
        and (since is None or r.ts >= since)
        and (until is None or r.ts < until)
    ]


def day_of(record: Record) -> str:
    """The local date of a request."""
    return datetime.fromtimestamp(record.ts).date().isoformat() if record.ts else "unknown"


KEYS: dict[str, Callable[[Record], str]] = {
    "session": lambda r: r.session,
    "model": lambda r: r.request.model,
    "day": day_of,
}


def summarize(key: str, records: list[Record]) -> dict[str, Any]:
    """Add up one group: main, subagents and total, plus token counts by kind."""
    main, subagents, total = pricing.Tally(), pricing.Tally(), pricing.Tally()
    for r in records:
        (subagents if r.agent else main).add(r.request)
        total.add(r.request)
    models = total.by_model()
    return {
        "key": key,
        "main_usd": main.cost_usd,
        "subagents_usd": subagents.cost_usd,
        "cost_usd": total.cost_usd,
        "unpriced_tokens": total.unpriced_tokens,
        "assumed_ttl": total.assumed_ttl,
        "requests": sum(m["requests"] for m in models.values()),
        "tokens": {kind: sum(m[kind] for m in models.values()) for kind in (*pricing.KINDS, "web_searches")},
        "usd_by_kind": total.by_kind(),
        "by_model": models,
    }


def report(ledger: transcripts.Ledger, records: list[Record], by: str) -> dict[str, Any]:
    """Group the requests and add the total."""
    groups: dict[str, list[Record]] = {}
    for r in records:
        groups.setdefault(KEYS[by](r), []).append(r)
    rows = [summarize(k, v) for k, v in groups.items()]
    if by == "session":
        for row in rows:
            row["project"] = transcripts.project_of(ledger.cwds.get(row["key"]))[0]
        rows.sort(key=lambda row: max(r.ts for r in groups[row["key"]]), reverse=True)
    elif by == "model":
        rows.sort(key=lambda row: row["cost_usd"] or 0.0, reverse=True)
    else:
        rows.sort(key=lambda row: row["key"])
    info = pricing.price_info()
    return {
        "note": NOTE,
        "prices_checked": info["checked"],
        "prices_stale": info["stale"],
        "by": by,
        "rows": rows,
        "total": summarize("total", records),
    }


def money(usd: float | None) -> str:
    """Format a cost; a group with nothing priced is not $0."""
    return "not priced" if usd is None else f"${usd:.4f}"


def line(row: dict[str, Any]) -> str:
    """Render one group as a single line."""
    tok = row["tokens"]
    cols = [
        row["key"][:8] if "project" in row else row["key"],
        row.get("project"),
        money(row["cost_usd"]),
        f"main {money(row['main_usd'])}" if row["subagents_usd"] is not None else None,
        f"subagents {money(row['subagents_usd'])}" if row["subagents_usd"] is not None else None,
        f"in {tok['input']:,}",
        f"write5m {tok['cache_write_5m']:,}",
        f"write1h {tok['cache_write_1h']:,}",
        f"read {tok['cache_read']:,}",
        f"out {tok['output']:,}",
        f"web {tok['web_searches']}" if tok["web_searches"] else None,
        f"+ {row['unpriced_tokens']:,} unpriced tokens" if row["unpriced_tokens"] else None,
        "(TTL assumed)" if row["assumed_ttl"] else None,
    ]
    return "  ".join(c for c in cols if c)


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    ap = argparse.ArgumentParser(description="API-equivalent cost of Claude Code sessions.")
    ap.add_argument("--project", help="only this project (folder name, case-insensitive)")
    ap.add_argument("--session", help="only this session (id, or the start of it)")
    ap.add_argument("--since", help="from this local date or time (2026-12-01 or 2026-12-01T09:00)")
    ap.add_argument("--until", help="up to this local date (included) or time")
    ap.add_argument("--by", choices=sorted(KEYS), default="session")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    args = ap.parse_args(argv)
    ledger = load()
    try:
        records = select(ledger, args)
    except ValueError as exc:
        ap.error(f"bad date: {exc}")
    out = report(ledger, records, args.by)
    if out["prices_stale"]:
        print(f"warning: prices were checked on {out['prices_checked']}; check agentflow/pricing.json", file=sys.stderr)
    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0
    for row in out["rows"]:
        print(line(row))
    if not out["rows"]:
        print("No requests found.")
    else:
        print(line(out["total"]))
    print(f"{NOTE}. Prices checked {out['prices_checked']}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
