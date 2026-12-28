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
    """The big family opened (#72), so that every one of the sessions has a card."""
    page.evaluate("localStorage.setItem('agentflow.open.v1', JSON.stringify(['cc:root']))")
    return _only(page, monkeypatch, SUBAGENTS, OTHER_ROOTS)


@pytest.fixture
def few(page, monkeypatch):  # noqa: F811
    return _only(page, monkeypatch, 2, 2)


@pytest.fixture
def family(page, monkeypatch):  # noqa: F811
    """The same sessions as `many`, as a browser that never opened the family shows them."""
    return _only(page, monkeypatch, SUBAGENTS, OTHER_ROOTS)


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


# ------------------------------------------------------------------ large families fold into a count card (#72)
CARDS = 9  # the root, its first 7 subagents and the count card
HIDDEN = SUBAGENTS - 7


def _family(page):  # noqa: F811
    """The cards of the big family on screen, and every drawn edge that ends at a card which is not."""
    return page.evaluate("""() => {
        const drawn = e => e.getClientRects().length > 0;
        const cards = [...nodes.values()].filter(n => (n.kind === 'session' || n.kind === 'fold') && drawn(n.g));
        const rects = cards.map(n => n.g.getBoundingClientRect());
        const overlap = (p, q) => p.left < q.right && q.left < p.right && p.top < q.bottom && q.top < p.bottom;
        const stage = document.querySelector('#stage').getBoundingClientRect();
        const inside = r => r.left >= stage.left && r.right <= stage.right && r.top >= stage.top && r.bottom <= stage.bottom;
        const lines = [...edges.values()].filter(e => e.path.style.display !== 'none');
        return {
            family: cards.filter(n => n.id === 'cc:root' || n.id.startsWith('cc:root:') || n.kind === 'fold').length,
            zoom: parseInt(document.querySelector('#zl').textContent, 10),
            outside: rects.filter(r => !inside(r)).length,
            overlaps: rects.flatMap((p, i) => rects.slice(i + 1).filter(q => overlap(p, q))).length,
            dangling: lines.filter(e => [e.a, e.b].some(id => !drawn(nodes.get(id).g))).map(e => e.k),
            toCount: lines.filter(e => nodes.get(e.b).kind === 'fold').length,
        };
    }""")


def _count_card(page):  # noqa: F811
    return page.locator("#graph g.box.fold")


def test_a_big_family_is_folded_and_fit_is_readable(family):
    _fit_all_sessions(family)
    _shot(family, "fold-many")
    _assert_clear_of_toolbar(family, "Fit on a folded family")
    seen = _family(family)
    assert seen["family"] <= CARDS and seen["zoom"] >= 60, seen
    assert seen["outside"] == 0 and seen["overlaps"] == 0 and seen["dangling"] == [] and seen["toCount"] == 1, seen
    expect(_count_card(family).locator("text.name")).to_have_text(f"+{HIDDEN} subagents")
    expect(family.locator("#m-sess")).to_have_text(str(TOTAL))


def test_the_count_card_opens_and_folds_the_family_and_the_choice_survives_a_reload(family):
    _fit_all_sessions(family)
    _count_card(family).click()
    family.click("#fit")
    seen = _family(family)
    assert seen["family"] == SUBAGENTS + 2 and seen["overlaps"] == 0 and seen["dangling"] == [], seen  # + root and "collapse"
    expect(_count_card(family)).to_have_attribute("aria-expanded", "true")
    family.reload()
    expect(family.locator("#m-sess")).to_have_text(str(TOTAL), timeout=30_000)
    _fit_all_sessions(family)
    assert _family(family)["family"] == SUBAGENTS + 2
    _count_card(family).press("Enter")  # the same card folds it again, from the keyboard too
    assert _family(family)["family"] == CARDS
    family.reload()
    expect(family.locator("#m-sess")).to_have_text(str(TOTAL), timeout=30_000)
    expect(_count_card(family)).to_have_attribute("aria-expanded", "false")
    assert _family(family)["family"] == CARDS


def _spend(path, sid, **extra):
    reply = {"id": path, "model": "claude-opus-5-6", "content": [], "usage": {"input_tokens": 1_000_000}}  # $4
    row = {"type": "assistant", "sessionId": sid, "cwd": "/Users/you/code/big", "message": reply, **extra}
    row["timestamp"] = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    server.watcher.ingest(server.watcher.parsers[0], path, [json.dumps(row).encode()], quiet=False)


def _numbers(page):  # noqa: F811
    """Everything that counts the family: the parent card, the header and the parent's row in the session list."""
    return {
        "parent": page.evaluate("[...nodes.get('cc:root').g.querySelectorAll('text')].map(e => e.textContent)"),
        "header": [page.locator(f"#m-{m}").text_content() for m in ("in", "out", "cache", "cost", "sess")],
        "cost": page.locator('.row2[data-id="cc:root"] [data-help="list.cost"]').text_content(),
        "rows": page.locator("#slist .row2").count(),
    }


def test_folding_changes_no_number(family):
    _spend("/p/root.jsonl", "root")
    _spend("/p/root/subagents/agent-a0.jsonl", "root", agentId="a0")  # a card that stays
    _spend("/p/root/subagents/agent-a79.jsonl", "root", agentId="a79")  # a card that is folded away
    family.click('.tabs button[data-pane="sessions"]')
    expect(family.locator('.row2[data-id="cc:root"]')).to_contain_text("$12.000")  # its own $4 and both subagents'
    folded = _numbers(family)
    assert folded["rows"] == TOTAL and "1.0M / 0" in folded["parent"], folded
    _fit_all_sessions(family)
    _count_card(family).click()
    expect(_count_card(family)).to_have_attribute("aria-expanded", "true")
    assert _numbers(family) == folded


def test_a_hidden_subagent_that_waits_shows_on_the_count_card_and_notifies(family):
    card = _count_card(family)
    expect(card.locator("text.meta")).not_to_contain_text("permission")
    family.evaluate("""() => {
        window.told = [];
        window.Notification = class { static permission = 'granted'; constructor(title, o) { told.push(o.body); } };
        notifyOn = true; animate = true;
        const session = {...nodes.get('cc:root:a79').data, status: 'waiting', last_ts: Date.now() / 1000};
        onCC({session, activity: {type: 'waiting', text: 'Bash: make deploy'}});
    }""")
    expect(card.locator("text.meta")).to_have_text("1 waiting for permission")
    assert "s-waiting" in card.get_attribute("class")
    told = family.evaluate("told")
    assert len(told) == 1 and "big" in told[0], told
    assert _family(family)["family"] == CARDS


def test_picking_a_hidden_subagent_in_the_session_list_opens_its_family(family):
    family.click('.tabs button[data-pane="sessions"]')
    family.locator('.row2[data-id="cc:root:a79"]').click()
    expect(_count_card(family)).to_have_attribute("aria-expanded", "true")
    expect(family.locator("#graph g.box.selected")).to_be_visible()


@pytest.mark.parametrize(("subagents", "counts"), [(8, 0), (9, 1)])
def test_only_a_family_of_more_than_eight_is_folded(page, monkeypatch, subagents, counts):  # noqa: F811
    _only(page, monkeypatch, subagents, 2)
    expect(_count_card(page)).to_have_count(counts)
    assert _family(page)["family"] == CARDS
