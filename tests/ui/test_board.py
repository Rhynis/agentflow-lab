"""Browser smoke test of the dashboard: a real server and headless Chromium.

Run with `pytest -m ui` (excluded from the default run). Needs `python -m playwright install chromium`.
"""

import json
import os
import socket
import threading
import time
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import uvicorn
from playwright.sync_api import Page, expect, sync_playwright

from agentflow import history, inbox, session_card
from dashboard import server
from dashboard.sessions import SessionWatcher

pytestmark = pytest.mark.ui

PROMPT = "Plan issue #42: add rate limiting"
OLD_PROMPT = "Old task: tune the cache"
OLD = datetime.now(UTC) - timedelta(days=3)
SETTLE_MS = 600


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _api(base, path):
    with urllib.request.urlopen(base + path, timeout=5) as r:
        return json.loads(r.read())


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    server.RUNS = tmp_path_factory.mktemp("runs")
    row = {
        "type": "user",
        "sessionId": "ui-s1",
        "cwd": "/Users/you/code/acme-api",
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "message": {"content": PROMPT},
    }
    inbox.register("ui-s1", "acme-api/planner", via="channel")
    session_card.update("ui-s1", effort="xhigh", permission_mode="acceptEdits", surface="vscode", claude_code_version="2.1.350")
    inbox.send("acme-api/planner", "hello", sender="owner")
    server.watcher.ingest(server.watcher.parsers[0], "/p/ui-s1.jsonl", [json.dumps(row).encode()], quiet=False)
    watched = server.watcher.claude.roots, server.watcher.codex.roots
    folder = tmp_path_factory.mktemp("history")
    server.watcher.claude.roots, server.watcher.codex.roots = [folder], []
    server.watcher.attach(history.Archive(folder / "history.sqlite3"))
    _old_transcript(folder / "-code-reports" / "ui-old.jsonl")
    server.watcher.backfill()
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(timeout=10)
    server.watcher.archive.close()
    server.watcher.archive = None
    server.watcher.claude.roots, server.watcher.codex.roots = watched


def _old_transcript(path: Path) -> Path:
    """A session that ended three days ago: older than the live lookback, so only the archive has it."""
    base = {"sessionId": "ui-old", "cwd": "/Users/you/code/reports", "timestamp": OLD.isoformat().replace("+00:00", "Z")}
    reply = {"id": "ui-old-m1", "model": "claude-opus-5-6", "content": [], "usage": {"input_tokens": 500_000}}  # $2
    rows = [{**base, "type": "user", "message": {"content": OLD_PROMPT}}, {**base, "type": "assistant", "message": reply}]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    os.utime(path, (OLD.timestamp(), OLD.timestamp()))
    return path


@pytest.fixture
def page(base):
    with sync_playwright() as p:
        browser = p.chromium.launch()
        pg = browser.new_page(viewport={"width": 1400, "height": 900})
        errors: list[str] = []
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.add_init_script("localStorage.setItem('agentflow.lang', 'en')")
        pg.goto(base + "/")
        expect(pg.locator("g.box").first).to_be_visible()
        yield pg
        pg.wait_for_timeout(SETTLE_MS)  # let late errors (timers, stream handlers) surface
        assert errors == [], f"browser errors: {errors}"
        browser.close()
    urllib.request.urlopen(urllib.request.Request(base + "/api/flow/reset", method="POST"), timeout=5).close()


def box(page: Page, label: str):
    return page.locator(f'g.box[aria-label^="{label}"]')


def test_lab_renders_and_demo_run_is_approved(page, base):
    for name in ("Planner", "Coder", "Gate", "Reviewer"):
        expect(box(page, name)).to_be_visible()
    page.select_option("#preset", "demo")
    page.click("#run")
    expect(page.locator("#toast")).to_contain_text("approved", timeout=20_000)
    expect(box(page, "result")).to_have_attribute("class", "box pill s-done")
    assert _api(base, "/api/runs")[0]["outcome"] == "approved"


def _wait_flow(base, key, value):
    for _ in range(50):
        if _api(base, "/api/flow")["flow"][key] == value:
            return
        time.sleep(0.1)
    raise AssertionError(f"{key} never became {value}: {_api(base, '/api/flow')['flow']}")


def test_click_handle_cycles_and_drag_rewires(page, base):
    page.locator('g.handle[aria-label="change gate.pass"]').click()
    _wait_flow(base, "gate.pass", "end")
    expect(page.locator("#flowlist b.changed")).to_have_count(1)  # the page redrew the flow

    handle = page.locator('g.handle[aria-label="change reviewer.revise"]')
    expect(handle).to_be_visible()
    start, target = handle.bounding_box(), box(page, "Planner").bounding_box()
    assert start and target
    page.mouse.move(start["x"] + start["width"] / 2, start["y"] + start["height"] / 2)
    page.mouse.down()
    page.mouse.move(target["x"] + target["width"] / 2, target["y"] + target["height"] / 2, steps=12)
    page.mouse.up()
    _wait_flow(base, "reviewer.revise", "planner")
    expect(page.locator("#flowlist b.changed")).to_have_count(2)


def test_session_shows_and_follow_opens(page):
    session = page.locator("g.box", has_text="acme-api")
    expect(session.first).to_be_visible()
    session.first.click()
    expect(page.locator("#pane-follow")).to_contain_text(PROMPT)
    inbox_line = "inbox acme-api/planner: 1 pending · 0 delivered · 0 rejected"
    expect(page.locator("#pane-follow")).to_contain_text(inbox_line)
    expect(page.locator("#pane-follow")).to_contain_text("Permission modeacceptEdits")  # session card (#40)
    expect(page.locator("#pane-follow")).to_contain_text("Role / addressplanner  acme-api/planner")
    page.click('.tabs button[data-pane="sessions"]')
    expect(page.locator("#slist")).to_contain_text(inbox_line)
    expect(page.locator("#slist")).to_contain_text("xhigh  acceptEdits  v2.1.350  open")


def test_language_switch(page):
    expect(page.locator('.tabs button[data-pane="control"]')).to_have_text("Control")
    page.click('.lang button[data-lang="vi"]')
    expect(page.locator('.tabs button[data-pane="control"]')).not_to_have_text("Control")
    expect(page.locator("html")).to_have_attribute("lang", "vi")


def test_cost_is_shown_as_an_estimate_in_header_list_and_detail(page, base):
    reply = {
        "type": "assistant",
        "sessionId": "ui-cost",
        "cwd": "/Users/you/code/billing",
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "message": {"id": "ui-m1", "model": "claude-opus-5-6", "content": [], "usage": {"input_tokens": 1_000_000}},  # $4
    }
    server.watcher.ingest(server.watcher.parsers[0], "/p/ui-cost.jsonl", [json.dumps(reply).encode()], quiet=False)
    expect(page.locator("#m-cost")).to_have_text("$4.000")
    expect(page.locator("#pricenote")).to_contain_text("API-equivalent estimate, not your bill (prices checked")
    page.click('.tabs button[data-pane="sessions"]')
    row = page.locator('.row2[data-id="cc:ui-cost"]')
    expect(row).to_contain_text("$4.000")
    row.click()
    expect(page.locator("#stats")).to_contain_text("API-equivalent cost")
    expect(page.locator("#stats")).to_contain_text("not your bill")
    page.click('.lang button[data-lang="vi"]')
    expect(page.locator("#stats")).to_contain_text("không phải hoá đơn")


def test_a_lab_call_that_is_also_a_watched_session_is_counted_once(page, base):
    reply = {
        "type": "assistant",
        "sessionId": "ui-lab-cli",
        "cwd": "/Users/you/code/lab",
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "message": {"id": "ui-m2", "model": "claude-opus-5-6", "content": [], "usage": {"input_tokens": 1_000_000}},  # $4
    }
    server.watcher.ingest(server.watcher.parsers[0], "/p/ui-lab-cli.jsonl", [json.dumps(reply).encode()], quiet=False)
    expect(page.locator('.row2[data-id="cc:ui-lab-cli"]')).to_have_count(1)
    before = float(page.locator("#m-cost").inner_text().lstrip("$"))

    def lab_call(cli_session, usd):
        call = {"source": "lab", "kind": "llm_call", "node": "coder", "model": "claude-cli:sonnet", "ts": time.time()}
        server.bus.publish({**call, "cost_usd": usd, "cli_session": cli_session, "tokens_in": 1, "tokens_out": 1})

    lab_call("ui-lab-cli", 4.0)  # the watched session above already holds this cost
    lab_call(None, 0.5)  # an API call no transcript knows about
    expect(page.locator("#m-cost")).to_have_text(f"${before + 0.5:.3f}")


def test_lab_tokens_that_are_also_a_watched_session_are_counted_once(page, base):
    reply = {
        "type": "assistant",
        "sessionId": "ui-lab-tok",
        "cwd": "/Users/you/code/lab",
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "message": {
            "id": "ui-m3",
            "model": "claude-opus-5-6",
            "content": [],
            "usage": {"input_tokens": 2000, "output_tokens": 300, "cache_read_input_tokens": 40_000},
        },
    }
    server.watcher.ingest(server.watcher.parsers[0], "/p/ui-lab-tok.jsonl", [json.dumps(reply).encode()], quiet=False)
    expect(page.locator('.row2[data-id="cc:ui-lab-tok"]')).to_have_count(1)
    before = {k: int(page.locator(f"#m-{k}").inner_text().replace(",", "")) for k in ("in", "out", "cache")}

    def lab_call(cli_session, tokens_in, tokens_out, cache_read):
        call = {"source": "lab", "kind": "llm_call", "node": "coder", "model": "claude-cli:sonnet", "ts": time.time()}
        tokens = {"tokens_in": tokens_in, "tokens_out": tokens_out, "cache_read": cache_read}
        server.bus.publish({**call, **tokens, "cli_session": cli_session})

    lab_call("ui-lab-tok", 2000, 300, 40_000)  # the watched session above already holds these tokens
    lab_call(None, 7, 5, 3)  # an API call no transcript knows about
    for key, extra in (("in", 7), ("out", 5), ("cache", 3)):
        expect(page.locator(f"#m-{key}")).to_have_text(f"{before[key] + extra:,}")


def test_replaying_a_finished_run_leaves_the_header_unchanged(page, base):
    run_id = "20260101-000000-replay"
    call = {"kind": "llm_call", "node": "coder", "model": "claude-cli:sonnet", "duration_s": 1, "history_messages": 0}
    events = [
        {"kind": "run_start", "node": "-", "task": "an old run", "ts": time.time()},
        {**call, "tokens_in": 11, "tokens_out": 13, "cache_read": 17, "cost_usd": 0.25, "cli_session": "ui-unwatched"},
        {"kind": "run_end", "node": "-", "outcome": "approved", "iterations": 97, "ts": time.time()},
    ]
    trace_file = server.RUNS / run_id / "trace.jsonl"
    trace_file.parent.mkdir()
    trace_file.write_text("".join(json.dumps(e) + "\n" for e in events))
    page.reload()
    expect(page.locator(f'#runs option[value="{run_id}"]')).to_have_count(1)
    page.wait_for_timeout(SETTLE_MS)  # the stream's backlog of lab events reaches the header first

    def header():
        return {k: page.locator(f"#m-{k}").inner_text() for k in ("in", "out", "cache", "cost", "sess")}

    before = header()
    page.select_option("#runs", run_id)
    page.click("#replay")
    expect(page.locator("#toast")).to_contain_text("after 97 coder attempts")  # the last event was replayed
    assert header() == before


# ------------------------------------------------------------------ history (#46)
def test_the_seven_day_window_lists_an_archived_session(page, base):
    page.click('.tabs button[data-pane="sessions"]')
    row = page.locator('.row2[data-id="cc:ui-old"]')
    expect(page.locator("#window")).to_have_value("6")
    expect(page.locator('.row2[data-id="cc:ui-s1"]')).to_have_count(1)
    expect(row).to_have_count(0)
    page.select_option("#window", "168")
    expect(row).to_contain_text("archived")
    expect(row).to_contain_text("$2.000")
    expect(page.locator('g.box[aria-label="reports archived"]')).to_be_visible()
    page.select_option("#window", "24")
    expect(row).to_have_count(0)
    expect(page.locator('g.box[aria-label="reports archived"]')).to_be_hidden()

    page.select_option("#window", "range")
    day = OLD.astimezone().date().isoformat()
    page.fill("#from", day)
    page.fill("#to", day)
    expect(row).to_contain_text("archived")
    expect(page.locator('.row2[data-id="cc:ui-s1"]')).to_contain_text("acme-api")  # live rows stay listed

    row.click()
    follow = page.locator("#pane-follow")
    expect(follow).to_contain_text("archived")
    expect(follow).to_contain_text(OLD_PROMPT)  # read again from the transcript
    expect(follow).not_to_contain_text("transcript deleted")


def test_a_deleted_transcript_leaves_the_summary(page, base):
    next(server.watcher.claude.roots[0].glob("*/ui-old.jsonl")).unlink()
    page.select_option("#window", "168")
    page.click('.tabs button[data-pane="sessions"]')
    page.locator('.row2[data-id="cc:ui-old"]').click()
    follow = page.locator("#pane-follow")
    expect(follow).to_contain_text("transcript deleted by Claude Code")
    expect(follow).to_contain_text("500,000")
    expect(follow).not_to_contain_text(OLD_PROMPT)


def test_the_per_day_chart_filters_by_project(page, base):
    page.select_option("#window", "all")
    page.click('.tabs button[data-pane="history"]')
    page.select_option("#h-project", "reports")
    days = page.locator("#daily .day")
    expect(days).to_have_count(1)
    expect(days).to_contain_text(OLD.astimezone().date().isoformat())
    expect(days.locator("b")).to_have_text("1")
    page.click('.chip[data-m="tokens"]')
    expect(days.locator("b")).to_have_text("500k")
    page.click('.chip[data-m="cost"]')
    expect(days.locator("b")).to_have_text("$2.000")
    page.click('.lang button[data-lang="vi"]')
    expect(page.locator("#h-range")).to_contain_text("Tất cả phiên")


def test_a_window_saved_before_is_replaced_by_one_that_covers_it(page, base):
    for saved, chosen in (("2", "6"), ("12", "24"), ("junk", "6")):
        page.evaluate(f"localStorage.setItem('agentflow.win', '{saved}')")
        page.reload()
        expect(page.locator("#window")).to_have_value(chosen)


def test_retention_note_follows_the_settings_file(page, base):
    note, settings = page.locator("#retention"), Path(os.environ["CLAUDE_SETTINGS_FILE"])
    expect(note).to_contain_text("cleanupPeriodDays is not set")
    settings.write_text('{"cleanupPeriodDays": 3650}')
    try:
        with page.expect_response("**/api/retention"):
            page.reload()
        expect(note).to_be_hidden()
    finally:
        settings.unlink()
    page.reload()
    note.locator("button").click()
    expect(note).to_be_hidden()
    with page.expect_response("**/api/retention"):
        page.reload()
    expect(note).to_be_hidden()  # stays dismissed


# ------------------------------------------------------------------ board labels (#54)
DATED = "claude-haiku-4-5-20251001"
MODELS = f"""{DATED} claude-haiku-5-5 claude-opus-5-6 claude-opus-5 claude-sonnet-5-6 claude-sonnet-5 claude-fable-5-2
    claude-fable-5 claude-cli:sonnet ollama:qwen3:8b fake:demo gpt-5.1-codex-max gpt-5.1-codex-mini""".split()


def _shot(page, name):
    if folder := os.environ.get("AGENTFLOW_SCREENSHOT_DIR"):  # set only to show a change before and after
        page.screenshot(path=Path(folder) / f"{name}.png")


def test_thirteen_model_labels_do_not_overlap(page):
    page.evaluate("specs => specs.forEach(modelNode)", MODELS)
    page.click("#fit")
    _shot(page, "board-models")
    pills = [(p.text_content(), p.bounding_box()) for p in page.locator('g.box[data-help="node.model"]').all()]
    assert len(pills) >= 13
    overlaps = [
        (a, b)
        for i, (a, p) in enumerate(pills)
        for b, q in pills[i + 1 :]
        if p["x"] < q["x"] + q["width"] and q["x"] < p["x"] + p["width"]
        if p["y"] < q["y"] + q["height"] and q["y"] < p["y"] + p["height"]
    ]
    assert overlaps == []


def test_board_labels_drop_the_date_of_a_model_id(page):
    session = {"id": "ui-dated", "project": "dated", "model": DATED, "status": "working", "last_ts": time.time()}
    run = {"kind": "run_start", "node": "-", "task": "dated", "roles": {"coder": {"model": f"anthropic:{DATED}"}}}
    page.evaluate("([s, run]) => { onCC({session: s}); onLab(run); modelNode('claude-haiku-4-5'); }", [session, run])
    expect(box(page, "haiku-4-5").locator("text.name")).to_have_text("haiku-4-5")  # one pill, dated or not
    expect(box(page, "dated").locator("text.meta")).to_have_text("haiku-4-5")
    expect(box(page, "Coder").locator("text.meta")).to_have_text("haiku-4-5")


def _assert_clear_of_toolbar(page, when):
    """No region title and no node box starts above the bottom of the toolbar."""
    seen = page.evaluate("""() => {
        const bar = document.querySelector('.toolbar').getBoundingClientRect();
        const drawn = [...document.querySelectorAll('#graph .region-title, #graph g.box')].filter(e => e.getClientRects().length);
        const under = drawn.filter(e => e.getBoundingClientRect().top < bar.bottom).map(e => e.textContent);
        return {toolbarHeight: bar.height, drawn: drawn.length, under};
    }""")
    assert seen["drawn"] and seen["under"] == [], f"{when}: {seen}"


@pytest.mark.parametrize("width", [600, 1280])
def test_fit_keeps_the_board_clear_of_the_toolbar(page, width):
    page.set_viewport_size({"width": width, "height": 800})  # a much taller window has room above the drawing
    page.reload()
    expect(page.locator("#pricenote")).to_contain_text("estimate")
    page.wait_for_timeout(SETTLE_MS)  # the initial fit
    _shot(page, f"fit-{width}")
    _assert_clear_of_toolbar(page, f"initial fit at {width}px")
    page.select_option("#window", "range")  # the date fields make the toolbar taller
    page.click('.lang button[data-lang="vi"]')
    page.click("#fit")
    _assert_clear_of_toolbar(page, f"Fit at {width}px, date range shown, Vietnamese")


# ------------------------------------------------------------------ many sessions (#59)
SUBAGENTS, OTHER_ROOTS = 80, 74


@pytest.fixture
def many(page, monkeypatch):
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
    expect(page.locator("#m-sess")).to_have_text(str(1 + SUBAGENTS + OTHER_ROOTS), timeout=30_000)
    return page


def _fit_all_sessions(page):
    page.select_option("#window", "all")
    page.wait_for_timeout(SETTLE_MS)  # the history request and the fit that follows the replay
    page.click("#fit")


def _cards(page):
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
    _assert_clear_of_toolbar(many, "Fit on 155 sessions")
    seen = _cards(many)
    assert seen["firstInside"] and seen["outside"] == 0 and seen["overlaps"] == 0, seen
    assert seen["count"] == 1 + SUBAGENTS + OTHER_ROOTS and seen["taskEdges"] == SUBAGENTS, seen


def test_fit_starts_at_the_first_card_when_the_board_cannot_fit(many):
    """A card dragged far down stays there; Fit then shows the board from its top-left corner."""
    many.evaluate("localStorage.setItem('agentflow.pos.v2', JSON.stringify({'cc:root:a7': [930, 30000]}))")
    many.reload()
    expect(many.locator("#m-sess")).to_have_text(str(1 + SUBAGENTS + OTHER_ROOTS), timeout=30_000)
    _fit_all_sessions(many)
    _assert_clear_of_toolbar(many, "Fit at the zoom floor")
    seen = _cards(many)
    assert seen["firstInside"] and seen["zoom"] == "30%" and seen["taskEdges"] == SUBAGENTS, seen
    assert many.evaluate("nodes.get('cc:root:a7').g.getAttribute('transform')") == "translate(930,30000)"


@pytest.mark.parametrize("width", [900, 600])
def test_a_narrow_window_keeps_the_cost_and_session_meters(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    _shot(page, f"meters-{width}")
    visible = [m.get_attribute("data-help") for m in page.locator("header .meter").all() if m.is_visible()]
    assert {"head.cost", "head.sess"} <= set(visible), f"meters visible at {width}px: {visible}"
    for selector in ('header [data-help="head.cost"]', 'header [data-help="head.sess"]', "#help-btn"):
        expect(page.locator(selector)).to_be_in_viewport(ratio=1)
