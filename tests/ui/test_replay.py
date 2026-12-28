"""Browser test of what a replay of a past run leaves alone (#63).

Run with `pytest -m ui`. The server and page fixtures are test_board.py's.
"""

import json
import time
import urllib.request

import pytest
from playwright.sync_api import expect
from test_board import SETTLE_MS, _api, base, page  # noqa: F401 - pytest fixtures

from dashboard import server

pytestmark = pytest.mark.ui

NOTIFICATION_STUB = """
localStorage.setItem('agentflow.notify', '1');
window.notices = [];
window.Notification = class {
    static permission = 'granted';
    constructor(title, options) { window.notices.push(options.body); }
};
"""
# every state the lamp and the Run button pass through, not only the last one
RECORD = """() => {
    const lamp = document.querySelector('#lamp'), run = document.querySelector('#run');
    const now = () => lamp.className + (run.disabled ? ' locked' : ' open');
    window.seen = [now()];
    const observer = new MutationObserver(() => window.seen.push(now()));
    observer.observe(lamp, {attributeFilter: ['class']});
    observer.observe(run, {attributeFilter: ['disabled']});
}"""


@pytest.fixture(scope="module")
def stored_run(base):  # noqa: F811
    """The id of a finished demo run."""
    before = {r["run_id"] for r in _api(base, "/api/runs")}
    body = json.dumps({"task": "", "preset": "demo"}).encode()
    request = urllib.request.Request(base + "/api/run", data=body, headers={"Content-Type": "application/json"})
    urllib.request.urlopen(request, timeout=5).close()
    for _ in range(200):
        done = [r["run_id"] for r in _api(base, "/api/runs") if r["outcome"] and r["run_id"] not in before]
        if done:
            return done[0]
        time.sleep(0.1)
    raise AssertionError("the demo run never finished")


def _open(page):  # noqa: F811
    """Reload with notifications on and stubbed, and wait until the stream's backlog has been handled."""
    page.add_init_script(NOTIFICATION_STUB)
    page.reload()
    expect(page.locator("#notify")).to_be_checked()
    page.wait_for_timeout(SETTLE_MS)


def _publish(kind, **data):
    server.bus.publish({"source": "lab", "kind": kind, "node": "-", "ts": time.time(), **data})


def _replay(page, run_id, last_toast):  # noqa: F811
    """Replay a stored run to its end and return the URLs the page asked for meanwhile."""
    expect(page.locator(f'#runs option[value="{run_id}"]')).to_have_count(1)
    page.evaluate("document.querySelector('#toast').textContent = ''")  # the backlog may have left one
    page.evaluate(RECORD)
    urls: list[str] = []
    page.on("request", lambda r: urls.append(r.url))
    page.select_option("#runs", run_id)
    page.click("#replay")
    expect(page.locator("#toast")).to_contain_text(last_toast, timeout=30_000)
    page.wait_for_timeout(SETTLE_MS)  # whatever the last event started has happened
    return urls


def test_a_real_run_drives_the_lamp_the_run_button_and_a_notification(page):  # noqa: F811
    _open(page)
    expect(page.locator("#lamp")).to_have_class("lamp go")
    page.evaluate(RECORD)
    page.select_option("#preset", "demo")
    with page.expect_request(lambda r: r.url.endswith("/api/runs"), timeout=20_000):
        page.click("#run")
    expect(page.locator("#toast")).to_contain_text("Run finished: approved")
    seen = page.evaluate("window.seen")
    assert "lamp run locked" in seen and seen[-1] == "lamp go open", seen
    assert page.evaluate("window.notices") == ["Lab run finished: approved"]


@pytest.mark.parametrize("real_run_going", [False, True], ids=["idle", "during-a-real-run"])
def test_a_replay_leaves_the_lamp_the_run_button_the_run_list_and_notifications_alone(page, stored_run, real_run_going):  # noqa: F811
    if real_run_going:
        _publish("run_start", task="a run that is still going")
    try:
        _open(page)  # a page opened during a run learns about it from the stream's backlog
        state = "lamp run locked" if real_run_going else "lamp go open"
        page.evaluate(RECORD)
        assert page.evaluate("window.seen") == [state]
        urls = _replay(page, stored_run, "finished: approved after")
        assert set(page.evaluate("window.seen")) == {state}
        assert page.evaluate("window.notices") == []
        assert [u for u in urls if u.endswith("/api/runs")] == []
        expect(page.locator("#toast")).to_contain_text("Replay finished: approved after")
    finally:
        if real_run_going:
            _publish("run_end", outcome="approved", iterations=1)


def test_a_replayed_error_leaves_the_lamp_and_the_run_button_alone(page):  # noqa: F811
    # the server does not write run_error to a trace today; the page must not act on one all the same
    run_id = "20260101-000000-error1"
    trace_file = server.RUNS / run_id / "trace.jsonl"
    trace_file.parent.mkdir()
    events = [{"kind": "run_start", "node": "-", "task": "failed"}, {"kind": "run_error", "node": "-", "error": "old boom"}]
    trace_file.write_text("".join(json.dumps(e) + "\n" for e in events))
    _open(page)
    _replay(page, run_id, "old boom")
    assert set(page.evaluate("window.seen")) == {"lamp go open"}
