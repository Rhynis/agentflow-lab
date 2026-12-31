"""Browser test of the read-only dispatch-request panel (#90).

Run with `pytest -m ui`. The server and page fixtures are test_board.py's.
"""

import json
import shutil

import pytest
from playwright.sync_api import expect
from test_board import _shot, base, page  # noqa: F401 - pytest fixtures

from agentflow import dispatch_policy, dispatch_requests, dispatch_store, inbox

pytestmark = pytest.mark.ui


def test_pending_requests_are_listed_without_any_button(page, tmp_path):  # noqa: F811
    section = page.locator("#requests")
    expect(section).to_be_hidden()  # no policy: F4 is off
    handoff = tmp_path / "handoff-9.txt"
    handoff.write_text("docs only")
    policy = dispatch_policy.policy_path()
    policy.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    policy.write_text(
        json.dumps(
            {
                "senders": ["claude-ai"],
                "projects": {"acme-api": str(tmp_path)},
                "handoff_dirs": [str(tmp_path)],
                "branch_pattern": "docs-[a-z]+",
                "max_concurrent": 1,
                "daily_cap": 3,
            }
        )
    )
    policy.chmod(0o600)
    try:
        body = {"handoff": str(handoff), "branch": "docs-typo", "worktree": "typo"}
        inbox.send("acme-api/dispatch", json.dumps(body), sender="claude-ai")
        dispatch_requests.ingest(dispatch_policy.load())
        page.reload()
        for text in ("docs-typo", "claude-ai", "handoff-9.txt", "dispatch_requests.py"):
            expect(section).to_contain_text(text)
        expect(section.locator("button")).to_have_count(0)
        _shot(page, "dispatch-requests")
        page.click('.lang button[data-lang="vi"]')
        expect(section).to_contain_text("Yêu cầu dispatch")
    finally:
        policy.unlink(missing_ok=True)
        shutil.rmtree(dispatch_store.root(), ignore_errors=True)
        shutil.rmtree(inbox.home() / "inbox" / "acme-api" / "dispatch", ignore_errors=True)
