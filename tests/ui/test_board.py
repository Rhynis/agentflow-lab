"""Browser smoke test of the dashboard: a real server and headless Chromium.

Run with `pytest -m ui` (excluded from the default run). Needs `python -m playwright install chromium`.
"""

import json
import socket
import threading
import time
import urllib.request
from datetime import UTC, datetime

import pytest
import uvicorn
from playwright.sync_api import Page, expect, sync_playwright

from agentflow import inbox, session_card
from dashboard import server

pytestmark = pytest.mark.ui

PROMPT = "Plan issue #42: add rate limiting"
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
