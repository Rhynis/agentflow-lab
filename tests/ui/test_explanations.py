"""Browser test of the explanations (#47): the tooltips and the "?" legend.

Run with `pytest -m ui`. The server and page fixtures, and the sessions in them, are test_board.py's.
"""

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from playwright.sync_api import expect
from test_board import PROMPT, base, page  # noqa: F401 - pytest fixtures

from dashboard import server

pytestmark = pytest.mark.ui

METERS = {  # the start of each header meter's explanation, (English, Vietnamese)
    "head.in": ("Tokens sent to the models", "Token gửi lên model"),
    "head.out": ("Tokens the models generated", "Token model sinh ra"),
    "head.cache": ("Tokens the models read back", "Token model đọc lại"),
    "head.cost": ("API-equivalent estimate at list price, not your bill", "không phải hoá đơn của bạn"),
    "head.sess": ("Number of sessions shown", "Số phiên đang hiện"),
}


def test_header_meters_explain_themselves_on_hover_and_focus_in_both_languages(page):  # noqa: F811
    tip = page.locator("#tip")
    for index, language in enumerate(("en", "vi")):
        page.click(f'.lang button[data-lang="{language}"]')
        for key, text in METERS.items():
            meter = page.locator(f'header [data-help="{key}"]')
            meter.hover()
            expect(tip).to_contain_text(text[index])
            expect(tip).to_have_attribute("role", "tooltip")
            expect(meter).to_have_attribute("aria-describedby", "tip")
            page.keyboard.press("Escape")
            expect(tip).to_be_hidden()
            assert meter.get_attribute("aria-describedby") is None
        page.mouse.move(150, 20)  # the title: nothing to explain
        page.locator("#lamp").focus()
        for key, text in METERS.items():
            page.keyboard.press("Tab")
            meter = page.locator(f'header [data-help="{key}"]')
            expect(meter).to_be_focused()
            expect(tip).to_contain_text(text[index])
            expect(meter).to_have_attribute("aria-describedby", "tip")
            page.keyboard.press("Escape")
            expect(tip).to_be_hidden()


def test_a_tooltip_stays_inside_the_viewport_in_the_narrow_layout(page):  # noqa: F811
    page.set_viewport_size({"width": 420, "height": 640})
    page.click('.tabs button[data-pane="sessions"]')
    # The page is still starting when the fixture returns. A target that moves from under the pointer hides
    # its tooltip (#78), so wait for what moves them: the retention note (asked for after the texts are
    # filled in) and the sessions, which fill the header meters.
    expect(page.locator("#retention")).to_be_visible()
    expect(page.locator('.row2[data-id="cc:ui-s1"]')).to_be_visible()
    tip = page.locator("#tip")
    for selector in ("#lamp", "#window", '.keys [data-help="list.status"]'):
        page.locator(selector).hover()
        expect(tip).to_be_visible()
        shown = tip.bounding_box()
        assert shown
        assert shown["x"] >= 0 and shown["x"] + shown["width"] <= 420, (selector, shown)
        assert shown["y"] >= 0 and shown["y"] + shown["height"] <= 640, (selector, shown)
        page.keyboard.press("Escape")
        expect(tip).to_be_hidden()
    expect(page.locator("#help-btn")).to_be_in_viewport(ratio=1)
    page.click("#help-btn")
    legend = page.locator("#legend").bounding_box()
    assert legend and legend["x"] >= 0 and legend["x"] + legend["width"] <= 420 and legend["height"] <= 640, legend
    page.keyboard.press("Escape")
    page.select_option("#window", "range")
    page.locator("#window").focus()
    page.keyboard.press("Tab")  # the From date
    expect(page.locator("#from")).to_be_focused()
    expect(tip).to_contain_text("Date range")


def test_a_tooltip_over_the_board_lets_the_click_through(page):  # noqa: F811
    session = page.locator('g.box[data-help="node.session"]', has_text="acme-api").first
    tip = page.locator("#tip")
    session.locator("text.tok, text.meta").first.hover()  # a line of the box has its own explanation
    expect(tip).to_contain_text("Model line")
    session.locator("text.name").hover()
    expect(tip).to_contain_text("Session box")
    expect(tip).to_have_css("pointer-events", "none")
    session.click()
    expect(page.locator("#pane-follow")).to_contain_text(PROMPT)
    expect(tip).to_be_hidden()
    page.locator('#pane-follow [data-help="follow.mode"]').hover()
    expect(tip).to_contain_text("What Claude Code may do without asking")
    page.locator('g.box[data-help="lab.coder"]').focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")  # keyboard focus on a lab box
    expect(tip).to_contain_text("writes a script")
    page.locator('text.tlabel[data-help="edge.pass"]').hover()
    expect(tip).to_contain_text("Taken when the tests pass")
    page.locator('g.handle[aria-label="change gate.pass"]').hover()
    expect(tip).to_contain_text("Drag the diamond")


def test_a_redrawn_pane_keeps_keyboard_focus_and_its_tooltip(page):  # noqa: F811
    def reply(message_id):
        row = {
            "type": "assistant",
            "sessionId": "ui-redraw",
            "cwd": "/Users/you/code/redraw",
            "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "message": {"id": message_id, "model": "claude-opus-5-6", "content": [], "usage": {"input_tokens": 1000}},
        }
        server.watcher.ingest(server.watcher.parsers[0], "/p/ui-redraw.jsonl", [json.dumps(row).encode()], quiet=False)

    reply("ui-r1")
    page.click('.tabs button[data-pane="sessions"]')
    page.locator('.row2[data-id="cc:ui-redraw"]').click()
    total = page.locator('#stats [data-help="cost.total"]')
    expect(total).to_be_visible()
    page.locator('#stats [data-help="cost.title"]').focus()
    page.keyboard.press("Tab")
    tip = page.locator("#tip")
    expect(tip).to_contain_text("Main conversation + subagents")
    reply("ui-r2")  # the pane is drawn again with new elements
    expect(page.locator("#stats")).to_contain_text("$0.008")
    expect(total).to_be_focused()
    expect(total).to_have_attribute("aria-describedby", "tip")
    expect(tip).to_contain_text("Main conversation + subagents")


def test_the_legend_lists_every_explanation_and_every_anchor_has_one(page):  # noqa: F811
    page.click('.tabs button[data-pane="sessions"]')
    page.locator('.row2[data-id="cc:ui-s1"]').click()
    unknown = page.evaluate(
        "[...document.querySelectorAll('[data-help]')].flatMap(e => e.dataset.help.split(' ')).filter(k => !HELP.en[k])"
    )
    assert unknown == []
    legend = page.locator("#legend")
    page.click("#help-btn")
    expect(legend.locator(".help-entry")).to_have_count(page.evaluate("Object.keys(HELP.en).length"))
    expect(legend).to_contain_text("What every metric and field means")
    page.keyboard.press("Escape")
    expect(legend).to_be_hidden()
    page.click('.lang button[data-lang="vi"]')
    page.click("#help-btn")
    expect(legend).to_contain_text("Giải thích các chỉ số và trường")
    page.click("#legend-close")
    expect(legend).to_be_hidden()


def test_screenshots_of_a_tooltip_and_the_legend(page):  # noqa: F811
    folder = os.environ.get("AGENTFLOW_SCREENSHOT_DIR")  # set only to refresh docs/screenshots/
    page.locator('header [data-help="head.cost"]').hover()
    expect(page.locator("#tip")).to_contain_text("not your bill")
    if folder:
        page.screenshot(path=Path(folder) / "tooltip.png")
    page.click("#help-btn")
    expect(page.locator("#legend .help-entry").first).to_be_visible()
    if folder:
        page.screenshot(path=Path(folder) / "legend.png")
