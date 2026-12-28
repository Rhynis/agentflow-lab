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
TOOLS = [
    "Bash",
    "Read",
    "Edit",
    "Write",
    "Grep",
    "Glob",
    "Agent",
    "Skill",
    "Monitor",
    "TaskStop",
    "WebFetch",
    "WebSearch",
    "ToolSearch",
    "TodoWrite",
]  # 3 rows


def _only(page, monkeypatch, subagents, others):  # noqa: F811
    """The page showing only one root session with its subagents and some other roots, in a watcher of their own."""
    watcher = SessionWatcher(server.bus.publish)  # a new one: no other test sees these sessions
    monkeypatch.setattr(server, "watcher", watcher)
    stamp = (datetime.now(UTC) - timedelta(hours=1)).isoformat().replace("+00:00", "Z")

    def add(path, sid, **extra):
        row = {"type": "user", "sessionId": sid, "cwd": "/Users/you/code/big", "timestamp": stamp, "message": {"content": "go"}}
        watcher.ingest(watcher.parsers[0], path, [json.dumps({**row, **extra}).encode()], quiet=True)

    add("/p/root.jsonl", "root")
    for i in range(subagents):
        add(f"/p/root/subagents/agent-a{i}.jsonl", "root", agentId=f"a{i}")
    for i in range(others):
        add(f"/p/solo{i}.jsonl", f"solo{i}")
    page.set_viewport_size({"width": 1280, "height": 900})
    page.reload()
    expect(page.locator("#m-sess")).to_have_text(str(1 + subagents + others), timeout=30_000)
    return page


@pytest.fixture
def many(page, monkeypatch):  # noqa: F811
    return _only(page, monkeypatch, SUBAGENTS, OTHER_ROOTS)


@pytest.fixture
def few(page, monkeypatch):  # noqa: F811
    return _only(page, monkeypatch, 2, 2)


def _region_size(page):  # noqa: F811
    """Width and height of the sessions region, in board units."""
    return page.evaluate(
        "() => { const r = document.querySelectorAll('#graph rect.region')[1]; return [r.width.baseVal.value, r.height.baseVal.value]; }"
    )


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


def test_the_sessions_region_holds_every_card_and_the_tool_pills_stay_below_them(many):
    many.evaluate("names => names.forEach(toolNode)", TOOLS)
    _fit_all_sessions(many)
    _shot(many, "region-many")
    seen = many.evaluate("""() => {
        const box = e => e.getBoundingClientRect();
        const region = box(document.querySelectorAll('#graph rect.region')[1]);
        const inside = r => r.left >= region.left && r.right <= region.right && r.top >= region.top && r.bottom <= region.bottom;
        const overlap = (p, q) => p.left < q.right && q.left < p.right && p.top < q.bottom && q.top < p.bottom;
        const of = kind => [...nodes.values()].filter(n => n.kind === kind);
        const cards = of('session'), pills = of('tool');
        return {
            cards: cards.length, pills: pills.length,
            cardsOutside: cards.filter(n => !inside(box(n.frame))).length,
            pillsOutside: pills.filter(n => !inside(box(n.frame))).length,
            pillsOnCards: pills.filter(p => cards.some(c => overlap(box(p.frame), box(c.frame)))).length,
            // an edge is drawn before every card, so it can only reach a card's text through a see-through card
            edgesUnderCards: cards.every(n => !!(gTrack.compareDocumentPosition(n.g) & Node.DOCUMENT_POSITION_FOLLOWING)),
            seeThrough: cards.filter(n => +getComputedStyle(n.g).opacity < 1 || +getComputedStyle(n.frame).opacity < 1).length,
        };
    }""")
    assert seen == {
        "cards": TOTAL,
        "pills": len(TOOLS),
        "cardsOutside": 0,
        "pillsOutside": 0,
        "pillsOnCards": 0,
        "edgesUnderCards": True,
        "seeThrough": 0,
    }
    many.select_option("#window", "1")  # every session is an hour old: none is shown, and the region shrinks back
    expect(many.locator("#m-sess")).to_have_text("0")
    assert _region_size(many) == [670, 700]  # no card left: only the third row of pills reaches past the smallest size


def test_a_few_sessions_keep_their_places(few):
    few.evaluate("toolNode('Bash')")
    seen = few.evaluate("""() => ({
        cards: [...nodes.values()].filter(n => n.kind === 'session').map(n => n.g.getAttribute('transform')).sort(),
        pill: nodes.get('tool:Bash').g.getAttribute('transform'),
    })""")
    assert seen == {
        "cards": [f"translate({x},{y})" for x, y in ((1145, 295), (1360, 295), (930, 295), (930, 395), (930, 495))],
        "pill": "translate(885,770)",
    }
    assert _region_size(few) == [670, 660]


def test_a_pinned_card_does_not_grow_the_sessions_region(few):
    few.evaluate("localStorage.setItem('agentflow.pos.v2', JSON.stringify({'cc:root:a0': [930, 30000]}))")
    few.reload()
    expect(few.locator("#m-sess")).to_have_text("5")
    assert few.evaluate("nodes.get('cc:root:a0').g.getAttribute('transform')") == "translate(930,30000)"
    assert _region_size(few) == [670, 660]
