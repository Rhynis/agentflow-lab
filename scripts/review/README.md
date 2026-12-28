# Reviewer probes

Scripts that reproduced a claim in a review (WORKFLOW.md step 3). Run them by hand from the checkout root; `--help` has the details.
They read real local data or need a browser and a server, so pytest does not collect them (`testpaths = ["tests"]`),
coverage omits `scripts/review/*` (`pyproject.toml`) and CI does not run them. ruff and mypy still check them.

- `privacy48.py`, no message text in the history archive (PR #48): `python scripts/review/privacy48.py`
- `cost48.py`, archived cost equals `agent_cost.py --by session` (PR #48): `python scripts/review/cost48.py history.json cost.json`
- `board_overlap.py`, boxes under the toolbar or off the stage after Fit (PR #58, #60): `python scripts/review/board_overlap.py --url http://127.0.0.1:4317`
