"""API-equivalent cost of Claude requests at list price, from the token counts in a transcript.

The numbers live in agentflow/pricing.json (USD per million tokens, with their source page and the date
they were checked). Nothing here opens a network connection. An estimate, never a bill.

A request whose model (or speed) has no price is counted as unpriced tokens, never as $0.

Stdlib only, Python 3.9+: the session-card hook and scripts/agent_cost.py import it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

TABLE_PATH = Path(__file__).with_name("pricing.json")
KINDS = ("input", "cache_write_5m", "cache_write_1h", "cache_read", "output")
WEB_SEARCH = "web_search"
STALE_DAYS = 60
MTOK = 1_000_000
DATE_SUFFIX = re.compile(r"-\d{8}$")


@dataclass(frozen=True)
class Request:
    """The billable counts of one API request (one message id)."""

    model: str
    input: int = 0
    cache_write_5m: int = 0
    cache_write_1h: int = 0
    cache_read: int = 0
    output: int = 0
    web_searches: int = 0
    speed: str = ""
    geo: str = ""
    assumed_ttl: bool = False

    @property
    def prompt_tokens(self) -> int:
        """The whole prompt: input + cache writes + cache reads."""
        return self.input + self.cache_write_5m + self.cache_write_1h + self.cache_read

    @property
    def tokens(self) -> int:
        """Every token of the request."""
        return self.prompt_tokens + self.output


@lru_cache(maxsize=1)
def table() -> dict[str, Any]:
    """Return the price table."""
    data: dict[str, Any] = json.loads(TABLE_PATH.read_text(encoding="utf-8"))
    return data


def model_key(model: str) -> str | None:
    """Return the price-table key of a model id (date suffix and '[1m]' ignored), or None when it has no price."""
    name = DATE_SUFFIX.sub("", model.split("[", 1)[0])
    return name if name in table()["models"] else None


def _count(value: Any) -> int:
    return value if isinstance(value, int) and value > 0 else 0


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def request_from_usage(model: Any, usage: Mapping[str, Any], subagent: bool) -> Request:
    """Read one message's `usage`. Cache writes without a 5m/1h split get the subscription default TTL.

    That default is 1 hour for the main conversation and 5 minutes for subagents; such a request is
    marked `assumed_ttl`.
    """
    split = _mapping(usage.get("cache_creation"))
    w5 = _count(split.get("ephemeral_5m_input_tokens"))
    w1 = _count(split.get("ephemeral_1h_input_tokens"))
    rest = max(0, _count(usage.get("cache_creation_input_tokens")) - w5 - w1)
    if subagent:
        w5 += rest
    else:
        w1 += rest
    name = str(model) if model else "unknown"
    return Request(
        model=model_key(name) or name,
        input=_count(usage.get("input_tokens")),
        cache_write_5m=w5,
        cache_write_1h=w1,
        cache_read=_count(usage.get("cache_read_input_tokens")),
        output=_count(usage.get("output_tokens")),
        web_searches=_count(_mapping(usage.get("server_tool_use")).get("web_search_requests")),
        speed=str(usage.get("speed") or ""),
        geo=str(usage.get("inference_geo") or ""),
        assumed_ttl=rest > 0,
    )


def _rates(req: Request) -> dict[str, float] | None:
    """USD per million tokens for each kind of this request, or None when there is no price for it."""
    key = model_key(req.model)
    if key is None:
        return None
    entry = table()["models"][key]
    band = entry.get("long_prompt")
    row = band if band and req.prompt_tokens > band["over_tokens"] else entry
    rates = {kind: float(row[kind]) for kind in KINDS}
    if req.speed == "fast":
        fast = entry.get("fast")
        if not fast:
            return None
        scale = fast["input"] / rates["input"]  # cache multipliers apply on top of the fast input price
        rates = {kind: rate * scale for kind, rate in rates.items()}
        rates["output"] = float(fast["output"])
    if req.geo == "us" and entry.get("us_geo"):
        rates = {kind: rate * table()["us_geo_multiplier"] for kind, rate in rates.items()}
    return rates


def request_cost(req: Request) -> dict[str, float] | None:
    """USD per kind (token kinds plus web_search) for one request, or None when it cannot be priced."""
    rates = _rates(req)
    if rates is None:
        return None
    cost = {kind: getattr(req, kind) * rates[kind] / MTOK for kind in KINDS}
    cost[WEB_SEARCH] = req.web_searches * table()["web_search_per_1000"] / 1000
    return cost


def _empty_model() -> dict[str, Any]:
    counts = dict.fromkeys((*KINDS, "web_searches", "requests", "priced", "unpriced_tokens", "assumed"), 0)
    return {**counts, "cost": dict.fromkeys((*KINDS, WEB_SEARCH), 0.0)}


class Tally:
    """Token counts and cost per model, summed over requests."""

    def __init__(self) -> None:
        """Start empty."""
        self.models: dict[str, dict[str, Any]] = {}

    def add(self, req: Request, sign: int = 1) -> None:
        """Add a request; sign=-1 takes back one added before. A request with nothing billable is ignored."""
        if not req.tokens and not req.web_searches:
            return
        m = self.models.setdefault(req.model, _empty_model())
        for name in (*KINDS, "web_searches"):
            m[name] += sign * getattr(req, name)
        m["requests"] += sign
        m["assumed"] += sign * int(req.assumed_ttl)
        cost = request_cost(req)
        if cost is None:
            m["unpriced_tokens"] += sign * req.tokens
        else:
            m["priced"] += sign
            for kind, usd in cost.items():
                m["cost"][kind] += sign * usd
        if not m["requests"]:
            del self.models[req.model]

    def merge(self, other: Tally) -> None:
        """Add everything another tally holds."""
        for model, theirs in list(other.models.items()):
            mine = self.models.setdefault(model, _empty_model())
            for name, value in theirs.items():
                if name == "cost":
                    for kind, usd in value.items():
                        mine["cost"][kind] += usd
                else:
                    mine[name] += value

    @property
    def cost_usd(self) -> float | None:
        """Cost of the priced requests; None when no request could be priced (unknown is not $0)."""
        if not any(m["priced"] for m in self.models.values()):
            return None
        return float(sum(sum(m["cost"].values()) for m in self.models.values()))

    @property
    def unpriced_tokens(self) -> int:
        """Tokens of the requests with no price."""
        return int(sum(m["unpriced_tokens"] for m in self.models.values()))

    @property
    def assumed_ttl(self) -> bool:
        """True when any cache write was priced with an assumed TTL."""
        return any(m["assumed"] for m in self.models.values())

    def by_kind(self) -> dict[str, float]:
        """USD per token kind (and web_search) over all models."""
        return {kind: float(sum(m["cost"][kind] for m in self.models.values())) for kind in (*KINDS, WEB_SEARCH)}

    def by_model(self) -> dict[str, dict[str, Any]]:
        """Per model: token counts, requests, cost (None when nothing was priced) and unpriced tokens."""
        return {
            model: {
                **{name: m[name] for name in (*KINDS, "web_searches", "requests", "unpriced_tokens")},
                "cost_usd": float(sum(m["cost"].values())) if m["priced"] else None,
            }
            for model, m in list(self.models.items())
        }


def price_info(today: date | None = None) -> dict[str, Any]:
    """Return when the prices were checked, from where, and whether that is older than STALE_DAYS."""
    checked = table()["checked"]
    age = ((today or date.today()) - date.fromisoformat(checked)).days
    return {"checked": checked, "source": table()["source"], "stale": age > STALE_DAYS}
