"""Hand-computed costs. Prices are USD per million tokens from agentflow/pricing.json, so tokens * price = micro-dollars."""

from datetime import date

import pytest

from agentflow import pricing


def usage(inp=0, out=0, read=0, w5=None, w1=None, creation=None, **extra):
    u = {"input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": read, **extra}
    if w5 is not None or w1 is not None:
        u["cache_creation"] = {"ephemeral_5m_input_tokens": w5 or 0, "ephemeral_1h_input_tokens": w1 or 0}
    u["cache_creation_input_tokens"] = (w5 or 0) + (w1 or 0) if creation is None else creation
    return u


def total(model, u, subagent=False):
    cost = pricing.request_cost(pricing.request_from_usage(model, u, subagent))
    return None if cost is None else sum(cost.values())


def test_5m_and_1h_cache_writes_are_priced_separately():
    # Opus 5.6: input 4, 5m write 5, 1h write 8, read 0.20, output 20
    # 1000*4 + 2000*5 + 3000*8 + 10000*0.20 + 500*20 = 4000 + 10000 + 24000 + 2000 + 10000 = 50000 micro-dollars
    u = usage(inp=1000, out=500, read=10_000, w5=2000, w1=3000)
    assert total("claude-opus-5-6", u) == pytest.approx(0.05)
    cost = pricing.request_cost(pricing.request_from_usage("claude-opus-5-6", u, False))
    assert cost["cache_write_5m"] == pytest.approx(0.01) and cost["cache_write_1h"] == pytest.approx(0.024)


@pytest.mark.parametrize(
    ("inp", "expected"),
    [
        # prompt 1000 + 90000 + 9000 = 100000: low band 0.10 / read 0.01 / 1h 0.20 / out 0.50
        # 1000*0.10 + 90000*0.01 + 9000*0.20 + 1000*0.50 = 100 + 900 + 1800 + 500 = 3300
        (1000, 0.0033),
        # prompt 100001: high band 0.50 / read 0.05 / 1h 1.00 / out 2.50
        # 1001*0.50 + 90000*0.05 + 9000*1 + 1000*2.50 = 500.5 + 4500 + 9000 + 2500 = 16500.5
        (1001, 0.0165005),
    ],
)
def test_haiku_band_counts_input_reads_and_writes(inp, expected):
    assert total("claude-haiku-5-5", usage(inp=inp, out=1000, read=90_000, w1=9000)) == pytest.approx(expected)


def test_missing_ttl_split_is_1h_for_main_and_5m_for_subagents():
    # Sonnet 5.6: 5m write 2.50, 1h write 4. 1M tokens written.
    u = usage(creation=1_000_000)
    assert total("claude-sonnet-5-6", u) == pytest.approx(4.0)
    assert total("claude-sonnet-5-6", u, subagent=True) == pytest.approx(2.5)
    assert pricing.request_from_usage("claude-sonnet-5-6", u, False).assumed_ttl
    assert not pricing.request_from_usage("claude-sonnet-5-6", usage(w5=5), False).assumed_ttl


def test_date_suffix_and_context_suffix_match_the_model():
    assert pricing.model_key("claude-haiku-4-5-20251001") == "claude-haiku-4-5"
    assert pricing.model_key("claude-opus-4-6[1m]") == "claude-opus-4-6"
    assert pricing.model_key("claude-opus-9") is None
    assert total("claude-haiku-4-5-20251001", usage(inp=1_000_000)) == pytest.approx(1.0)


def test_web_search_fast_mode_and_us_geo():
    # 3 searches at $10 per 1000 = $0.03
    assert total("claude-opus-5-6", usage(server_tool_use={"web_search_requests": 3})) == pytest.approx(0.03)
    # fast Opus 5.6: input 8, output 40; cache multipliers on top of 8: 1h write 16, read 0.40
    # 1000*8 + 1000*16 + 1000*0.40 + 1000*40 = 64400
    u = usage(inp=1000, out=1000, read=1000, w1=1000, speed="fast")
    assert total("claude-opus-5-6", u) == pytest.approx(0.0644)
    assert total("claude-sonnet-5-6", u) is None  # no fast price listed: unpriced, not the standard price
    # US-only inference is 1.1x on every token kind: 1M input on Opus 5.6 = 4 * 1.1
    assert total("claude-opus-5-6", usage(inp=1_000_000, inference_geo="us")) == pytest.approx(4.4)
    assert total("claude-haiku-4-5", usage(inp=1_000_000, inference_geo="us")) == pytest.approx(1.0)


def test_model_switch_unknown_model_and_taking_a_request_back():
    tally = pricing.Tally()
    first = pricing.request_from_usage("claude-opus-5-6", usage(inp=1_000_000), False)  # $4
    second = pricing.request_from_usage("claude-sonnet-5-6", usage(inp=1_000_000), False)  # $2
    unknown = pricing.request_from_usage("claude-next-1", usage(inp=10, out=5, read=7), False)
    tally.add(unknown)
    assert tally.cost_usd is None and tally.unpriced_tokens == 22  # never $0
    tally.add(first)
    tally.add(second)
    assert tally.cost_usd == pytest.approx(6.0)
    models = tally.by_model()
    assert models["claude-opus-5-6"]["cost_usd"] == pytest.approx(4.0)
    assert models["claude-sonnet-5-6"]["cost_usd"] == pytest.approx(2.0)
    assert models["claude-next-1"]["cost_usd"] is None
    tally.add(second, -1)
    tally.add(unknown, -1)
    assert set(tally.models) == {"claude-opus-5-6"} and tally.unpriced_tokens == 0
    tally.add(pricing.request_from_usage("<synthetic>", usage(), False))  # nothing billable: ignored
    assert set(tally.models) == {"claude-opus-5-6"}


def test_prices_go_stale_after_60_days():
    checked = date.fromisoformat(pricing.table()["checked"])
    assert not pricing.price_info(date.fromordinal(checked.toordinal() + 60))["stale"]
    assert pricing.price_info(date.fromordinal(checked.toordinal() + 61))["stale"]


def test_table_follows_the_documented_cache_multipliers():
    for name, row in pricing.table()["models"].items():
        for band in (row, row.get("long_prompt")):
            if not band:
                continue
            assert band["cache_write_5m"] == pytest.approx(1.25 * band["input"]), name
            assert band["cache_write_1h"] == pytest.approx(2 * band["input"]), name
            assert band["cache_read"] / band["input"] == pytest.approx(0.1) or band["cache_read"] / band["input"] < 0.1, name
