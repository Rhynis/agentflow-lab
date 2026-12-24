"""Cost of one session for its session card, read incrementally so the Stop hook stays fast.

State is kept next to the card (sessions/.cost/<session-id>.json): the read position in each transcript
file and, per message id, its token counts. It holds no prompt text, reply or tool data. Each call reads
only what was appended since the last one and stops after a time budget; while it has not caught up it
reports nothing, so a card never shows a partial total.

Stdlib only, Python 3.9+.
"""

from __future__ import annotations

import time
from dataclasses import astuple
from pathlib import Path
from typing import Any

from agentflow import inbox, pricing, session_card, transcripts

VERSION = 1
BUDGET_S = 1.5  # the Stop hook's timeout is 5 s


def state_path(session_id: str) -> Path:
    """Return the state file of a session (the id is validated by card_path)."""
    return session_card.sessions_dir() / ".cost" / session_card.card_path(session_id).name


def _load(path: Path) -> tuple[transcripts.Ledger, dict[str, int]]:
    """Return the ledger and file offsets stored in a state file (empty when unusable)."""
    raw = session_card._read_raw(path, max_bytes=None)
    ledger = transcripts.Ledger()
    if raw.get("v") != VERSION:
        return ledger, {}
    try:
        for key, (sid, agent, ts, req) in raw["records"].items():
            ledger.records[key] = transcripts.Record(pricing.Request(*req), sid, agent, ts)
            ledger.claims[key] = f"{sid}:{agent}" if agent else sid
        return ledger, {str(k): int(v) for k, v in raw["offsets"].items()}
    except (KeyError, TypeError, ValueError, AttributeError):
        return transcripts.Ledger(), {}


def _save(path: Path, ledger: transcripts.Ledger, offsets: dict[str, int]) -> None:
    records = {k: [r.session, r.agent, r.ts, list(astuple(r.request))] for k, r in ledger.records.items()}
    inbox.ensure_dir(path.parent)
    session_card._write(path, {"v": VERSION, "offsets": offsets, "records": records})


def session_cost(transcript_path: str, session_id: str, budget_s: float = BUDGET_S) -> pricing.Tally | None:
    """Return the tally of a session and its subagents, or None when it could not all be read in time."""
    main = Path(transcript_path)
    if not main.is_file():
        return None
    deadline = time.monotonic() + budget_s
    path = state_path(session_id)
    ledger, offsets = _load(path)
    files = [main, *transcripts.subagent_files(main)]
    if any(f.is_file() and f.stat().st_size < offsets.get(str(f), 0) for f in files):
        ledger, offsets = transcripts.Ledger(), {}  # a file was rewritten: start again
    done = True
    for f in files:
        offsets[str(f)], done = ledger.read(f, offsets.get(str(f), 0), deadline)
        if not done:
            break
    _save(path, ledger, offsets)
    if not done:
        return None
    tally = pricing.Tally()
    for record in ledger.records.values():
        tally.add(record.request)
    return tally


def card_fields(tally: pricing.Tally) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Return the card fields to write and the ones to erase for a tally."""
    cost = tally.cost_usd
    fields: dict[str, Any] = {
        "cost_usd": None if cost is None else round(cost, 6),
        "cost_checked": pricing.price_info()["checked"],
        "cost_unpriced_tokens": tally.unpriced_tokens,
    }
    return fields, ("cost_usd",) if cost is None else ()
