"""The explanation tables in i18n.js: complete in both languages, and in step with the code they describe."""

import json
import re
from pathlib import Path

import pytest

from agentflow import config, pricing, prompts, sandbox, session_card
from dashboard.sessions import model

STATIC = Path(__file__).resolve().parent.parent / "dashboard" / "static"
GROUPS = "head|view|list|follow|cost|node|lab|edge|hist"
# a quoted string made of explanation keys only, e.g. "cost.total cost.unpriced"
LITERAL_KEYS = re.compile(rf"""["'`]((?:(?:{GROUPS})\.[a-z0-9_]+ ?)+)["'`]""")
WORDING = "API-equivalent estimate at list price, not your bill"


def _unique(pairs):
    keys = [k for k, _ in pairs]
    assert len(keys) == len(set(keys)), f"duplicate key among {sorted(keys)}"
    return dict(pairs)


def table(name):
    """Parse `const NAME = {...};` (strict JSON) out of i18n.js."""
    source = (STATIC / "js" / "i18n.js").read_text(encoding="utf-8")
    found = re.search(rf"^const {name} = (\{{.*?\n\}});$", source, flags=re.M | re.S)
    assert found, f"{name} not found in i18n.js"
    return json.loads(found[1], object_pairs_hook=_unique)


def problems(both):
    """List the keys missing from a language and the empty or incomplete entries."""
    bad = [f"{key}: in one language only" for key in both["vi"].keys() ^ both["en"].keys()]
    for lang, rows in both.items():
        for key, value in rows.items():
            parts = value if isinstance(value, list) else [value] * 5
            if len(parts) != 5 or not all(isinstance(p, str) and p.strip() for p in parts):
                bad.append(f"{lang} {key}: empty or incomplete")
    return bad


@pytest.mark.parametrize("name", ["HELP", "HELP_UI"])
def test_every_explanation_key_has_vi_and_en(name):
    both = table(name)
    assert set(both) == {"vi", "en"} and both["en"]
    assert problems(both) == []


def test_the_check_reports_a_missing_and_an_empty_key():
    full = ["a", "b", "c", "d", "e"]
    broken = {"vi": {"head.in": full, "head.out": full}, "en": {"head.in": ["a", "b", " ", "d", "e"]}}
    assert problems(broken) == ["head.out: in one language only", "en head.in: empty or incomplete"]


def _used_keys():
    files = [STATIC / "index.html", *sorted((STATIC / "js").glob("*.js"))]
    sources = {f.name: f.read_text(encoding="utf-8") for f in files if f.name != "i18n.js"}
    used = {key for text in sources.values() for match in LITERAL_KEYS.findall(text) for key in match.split()}
    # keys the code builds from a name
    used |= {f"lab.{role}" for role in ("start", "planner", "coder", "gate", "sandbox", "reviewer", "end")}
    used |= {f"node.{kind}" for kind in ("session", "model", "tool", "owner")}
    used |= {f"edge.{label}" for label in re.findall(r'"e_(\w+)"', sources["board.js"])}
    used |= {f"cost.{kind}" for kind in (*pricing.KINDS, pricing.WEB_SEARCH)}
    return used


def test_the_ui_uses_exactly_the_keys_that_exist():
    used, known = _used_keys(), set(table("HELP")["en"])
    assert used - known == set(), "the UI points at explanations that do not exist"
    assert known - used == set(), "explanations nothing on screen shows"
    groups = {f"g_{key.split('.')[0]}" for key in known}
    assert groups <= set(table("HELP_UI")["en"])


def test_cost_explanations_use_the_settled_wording():
    en = table("HELP")["en"]
    for key in ("head.cost", "list.cost", "cost.title", "hist.cost"):
        assert WORDING in en[key][1], key
        assert "{checked}" in en[key][3], key


def test_numbers_quoted_in_the_explanations_match_the_code():
    prices = pricing.table()
    rows = [row for entry in prices["models"].values() for row in (entry, entry.get("long_prompt")) if row]
    reads = [row["cache_read"] / row["input"] for row in rows]
    assert (min(reads), max(reads)) == pytest.approx((0.025, 0.10))  # "2.5% to 10% of the input price"
    for row in rows:
        assert (row["cache_write_5m"] / row["input"], row["cache_write_1h"] / row["input"]) == pytest.approx((1.25, 2))
    assert (prices["web_search_per_1000"], prices["us_geo_multiplier"], pricing.STALE_DAYS) == (10, 1.1, 60)
    assert (config.DEFAULT_MAX_ITER, sandbox.TIMEOUT_S, prompts.PASS_MARKER) == (3, 15, "ALL TESTS PASSED")
    assert (session_card.STALE_AFTER_S, model.TITLE_CHARS, model.RECENT_ACTIVITY) == (12 * 3600, 90, 600)
