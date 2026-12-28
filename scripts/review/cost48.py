"""Check that archived session cost equals agent_cost.py --by session (reviewer probe, PR #48).

Compares two JSON files that cover the whole history, made like this:

  curl -s http://127.0.0.1:4317/api/history > history.json
  python scripts/agent_cost.py --by session --json > cost.json
  python scripts/review/cost48.py history.json cost.json

/api/history leaves out live sessions. Only top-level Claude sessions found in both files are
compared, with a tolerance of $0.000001. Prints counts, the two sums and, for up to 10 differing
sessions, the first 8 characters of the id, both costs and the archived flag. Never message text.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

TOLERANCE = 1e-6
SHOWN = 10


def load(path: Path) -> Any:
    """Read one JSON file."""
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> None:
    """Command-line entry point."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("history", type=Path, help="saved answer of /api/history")
    ap.add_argument("cost", type=Path, help="saved output of agent_cost.py --by session --json")
    args = ap.parse_args(argv)
    history = load(args.history)
    cli = {r["key"]: r for r in load(args.cost)["rows"]}
    rows = history if isinstance(history, list) else history.get("sessions", history.get("rows", []))
    top = [r for r in rows if not r.get("parent") and r.get("agent") == "claude"]
    diff = []
    archive_sum = cli_sum = 0.0
    for r in top:
        cost = r.get("cost") or {}
        archived = cost.get("total") if isinstance(cost, dict) else r.get("cost_usd")
        match = cli.get(r["id"])
        if match is None or archived is None:
            continue
        computed = match["cost_usd"] or 0
        archive_sum += archived
        cli_sum += computed
        if abs(archived - computed) > TOLERANCE:
            diff.append((r["id"][:8], round(archived, 4), round(computed, 4), r.get("archived")))
    print(
        f"archive top-level claude sessions {len(top)}, CLI sessions {len(cli)}; "
        f"compared sum archive ${archive_sum:.4f} CLI ${cli_sum:.4f}"
    )
    print("differing:", len(diff))
    for row in diff[:SHOWN]:
        print(" ", row)


if __name__ == "__main__":
    main()
