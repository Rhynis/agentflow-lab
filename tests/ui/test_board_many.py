"""Browser test of the board with many sessions (#59).

Run with `pytest -m ui`. The server and page fixtures are test_board.py's.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import expect
from test_board import SETTLE_MS, _assert_clear_of_toolbar, _shot, base, page  # noqa: F401 - pytest fixtures

from dashboard import server
from dashboard.sessions import SessionWatcher

pytestmark = pytest.mark.ui

SUBAGENTS, OTHER_ROOTS = 80, 74
TOTAL = 1 + SUBAGENTS + OTHER_ROOTS


@pytest.fixture
def many(page, monkeypatch):  # noqa: F811
    """The page showing only one root session with 80 subagents and 74 other roots, in a watcher of their own."""
    watcher = SessionWatcher(server.bus.publish)  # a new one: no other test sees these sessions
    monkeypatch.setattr(server, "watcher", watcher)
    stamp = (datetime.now(UTC) - timedelta(hours=1)).isoformat().replace("+00:00", "Z")

    def add(path, sid, **extra):
        row = {"type": "user", "sessionId": sid, "cwd": "/Users/you/code/big", "timestamp": stamp, "message": {"content": "go"}}
        watcher.ingest(watcher.parsers[0], path, [json.dumps({**row, **extra}).encode()], quiet=True)

    add("/p/root.jsonl", "root")
    for i in range(SUBAGENTS):
        add(f"/p/root/subagents/agent-a{i}.jsonl", "root", agentId=f"a{i}")
    for i in range(OTHER_ROOTS):
        add(f"/p/solo{i}.jsonl", f"solo{i}")
    page.set_viewport_size({"width": 1280, "height": 900})
    page.reload()
    expect(page.locator("#m-sess")).to_have_text(str(TOTAL), timeout=30_000)
    return page


def _fit_all_sessions(page):  # noqa: F811
    page.select_option("#window", "all")
    page.wait_for_timeout(SETTLE_MS)  # the history request and the fit that follows the replay
    page.click("#fit")


def _cards(page):  # noqa: F811
    """Where the session cards are on screen, in the order they were added, and how many are joined to a parent."""
    return page.evaluate("""() => {
        const stage = document.querySelector('#stage').getBoundingClientRect();
        const cards = [...nodes.values()].filter(n => n.kind === 'session').sort((a, b) => a.order - b.order);
        const rects = cards.map(n => n.g.getBoundingClientRect());
        const inside = r => r.left >= stage.left && r.right <= stage.right && r.top >= stage.top && r.bottom <= stage.bottom;
        const overlap = (p, q) => p.left < q.right && q.left < p.right && p.top < q.bottom && q.top < p.bottom;
        return {
            count: cards.length, zoom: document.querySelector('#zl').textContent, firstInside: inside(rects[0]),
            outside: rects.filter(r => !inside(r)).length,
            overlaps: rects.flatMap((p, i) => rects.slice(i + 1).filter(q => overlap(p, q))).length,
            taskEdges: [...edges.values()].filter(e => e.tag === 'sub' && e.path.style.display !== 'none').length,
        };
    }""")


def test_fit_shows_every_card_of_a_board_with_many_sessions(many):
    _fit_all_sessions(many)
    _shot(many, "fit-many")
    _assert_clear_of_toolbar(many, f"Fit on {TOTAL} sessions")
    seen = _cards(many)
    assert seen["firstInside"] and seen["outside"] == 0 and seen["overlaps"] == 0, seen
    assert seen["count"] == TOTAL and seen["taskEdges"] == SUBAGENTS, seen


def test_fit_starts_at_the_first_card_when_the_board_cannot_fit(many):
    """A card dragged far down stays there; Fit then shows the board from its top-left corner."""
    many.evaluate("localStorage.setItem('agentflow.pos.v2', JSON.stringify({'cc:root:a7': [930, 30000]}))")
    many.reload()
    expect(many.locator("#m-sess")).to_have_text(str(TOTAL), timeout=30_000)
    _fit_all_sessions(many)
    _assert_clear_of_toolbar(many, "Fit at the zoom floor")
    seen = _cards(many)
    assert seen["firstInside"] and seen["zoom"] == "30%" and seen["taskEdges"] == SUBAGENTS, seen
    assert many.evaluate("nodes.get('cc:root:a7').g.getAttribute('transform')") == "translate(930,30000)"
