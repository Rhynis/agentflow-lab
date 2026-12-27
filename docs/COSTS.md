# Cost: what a session would cost at API list price

[Tiếng Việt](COSTS.vi.md)

The dashboard, `scripts/agent_cost.py` and the session card show an **API-equivalent estimate** for
Claude Code sessions, computed on your machine from the token counts in their transcripts.
**It is not your bill.** On Pro and Max the plan is charged by usage limits, not per token.

## Formula

For each request (one message id; the transcript repeats it once per content block and it counts once):

```
cost = ( input          * input price
       + cache_write_5m * 5-minute write price
       + cache_write_1h * 1-hour write price
       + cache_read     * cache read price
       + output         * output price ) / 1,000,000
     + web searches * $10 / 1,000
```

- Prices are USD per million tokens, in [`agentflow/pricing.json`](../agentflow/pricing.json), copied
  from the [pricing page](https://platform.claude.com/docs/en/about-claude/pricing.md) on the date in
  `checked`. Nothing is fetched at run time; after 60 days the dashboard and the CLI warn.
- **Haiku 5.5** has two bands, chosen per request on the whole prompt (input + cache writes + cache
  reads): up to 100,000 tokens the low one, from 100,001 the high one.
- **Model switches** need no special case: every request is priced with its own model.
- **Cache writes** are split by `usage.cache_creation.ephemeral_5m_input_tokens` and
  `ephemeral_1h_input_tokens`. Without the split they are priced as 1 hour in the main conversation and
  5 minutes in subagents, the
  [subscription defaults](https://code.claude.com/docs/en/prompt-caching.md), and the figure is marked
  as assumed. With an API key or usage credits the main conversation's default is 5 minutes, so an
  assumed figure would read high there.
- **Fast mode** (`usage.speed` = `fast`): the model's fast input and output prices, cache multipliers on
  top. **US-only inference** (`usage.inference_geo` = `us`): 1.1x on the token prices.
- **Unknown model** (or a fast request with no listed fast price): its tokens are shown as unpriced,
  never as $0.

## Worked example

One Opus 5.6 request: 1,000 input, 2,000 written for 5 minutes, 3,000 written for 1 hour, 10,000 read
from cache, 500 output. Prices per million: 4, 5, 8, 0.20, 20.

```
1,000*4 + 2,000*5 + 3,000*8 + 10,000*0.20 + 500*20
= 4,000 + 10,000 + 24,000 + 2,000 + 10,000 = 50,000  ->  $0.05
```

## Where it shows

- **Dashboard.** Each session: total, main conversation, subagents, by model and by token kind. The
  header adds up the visible sessions (each one whole, not only the chosen time window) plus lab calls
  that are not already in one of them. `+ ?` means some tokens have no price. Codex sessions show tokens
  only.
- **Command line.** It reads every transcript still on disk, not only recent ones:

  ```bash
  python3 scripts/agent_cost.py                                   # per session
  python3 scripts/agent_cost.py --project Gasbot --by day
  python3 scripts/agent_cost.py --since 2026-12-01 --until 2026-12-24 --by model --json
  python3 scripts/agent_cost.py --session 1f0c2a9b                # id or its start
  ```

  Dates are local time; a bare `--until` date includes that day.
- **Session card** (`install_hooks.py --cards`): `cost_usd` (main and subagents), `cost_checked` and
  `cost_unpriced_tokens`, updated on `Stop`. The hook reads only what was appended since the last time
  (positions and token counts are kept in `~/.agentflow/sessions/.cost/`) and stops after 1.5 s; until
  it has caught up it writes no cost, so a card never shows a partial total. The transcript "is written
  asynchronously and may lag", so the card can be one turn behind. `cost_usd` is empty when nothing
  could be priced.

  Measured with a synthetic transcript, Python 3.9 in a Linux container (not measured on the Mac):
  first `Stop` 0.29 s at 20 MiB and 1.01 s at 100 MiB; at 300 MiB two `Stop`s of about 2 s each to catch
  up; a later `Stop` with nothing new 0.11 s, 0.33 s and 1.28 s.

All three use the same functions (`agentflow/transcripts.py`, `agentflow/pricing.py`).

## Not covered, or not verified

- **Not checked against real transcripts.** The API documents `usage.speed`, `usage.inference_geo` and
  `usage.server_tool_use.web_search_requests`; that Claude Code writes them to its transcripts is not
  documented. Absent fields are priced as standard speed, global routing and no searches.
- **Requests a transcript may not record**, such as session titles, compaction summaries, prompt
  suggestions or helper calls behind web search and web fetch. They would make this lower than `/usage`.
- **Subagents** are read from `<session-id>/subagents/`, the
  [documented place](https://code.claude.com/docs/en/sub-agents.md), and from older `isSidechain` rows.
  Where workflow agents and agent-team teammates write is not documented.
- Advisor usage, code execution time, batch discounts, managed `modelPricing` rates, cloud-provider
  model ids and prices, and models missing from the table.
- Codex sessions: tokens only.
- Claude Code deletes old transcripts (`cleanupPeriodDays`, 30 days by default), so older days disappear
  from `agent_cost.py`. The dashboard's history archive keeps them ([SESSIONS.md](SESSIONS.md)).
