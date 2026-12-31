"""The GitHub half of scripts/agent_status.py: open pull requests and `needs-owner` issues, read with `gh`.

Only read commands run: `gh pr list`, `gh pr checks`, `gh issue list` and `gh api --method GET`. What cannot
be read is recorded as "could not check" with the reason, never as an empty answer: a pull request whose
checks or comments are unknown is not called green, answered or failed.

Stdlib only, Python 3.9+.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from typing import Any

Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]
Item = dict[str, Any]
Found = dict[str, list[Item]]

TIMEOUT_S = 60
LIMIT = "1000"  # gh lists 30 unless told otherwise
NEEDS_OWNER = "needs-owner"
REASON_CHARS = 200
PASSED = {"pass", "skipping"}  # the `bucket` values of `gh pr checks --json`
FAILED = {"fail", "cancel"}
CHECK_CODES = (0, 1, 8)  # gh pr checks: 1 a check failed, 8 checks are pending
KEYS = ("pull_requests", "issues", "failed_checks", "unanswered_comments", "waiting_errors", "stuck_errors")


class Unreadable(Exception):
    """gh could not give the data; the message says why."""


def run_gh(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    """Run one gh command with the owner's sign-in; it never gets a terminal to prompt on."""
    return subprocess.run(
        cmd, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=TIMEOUT_S, check=False
    )


def printable(text: Any) -> str:
    """Drop control characters from a text that someone else wrote, before it reaches a terminal."""
    return "".join(c for c in str(text) if c.isprintable())


def problem(repo: str, what: str, reason: str) -> Item:
    """Build one "could not check" entry."""
    return {"repo": repo, "what": what, "reason": reason}


def _call(run: Runner, args: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return run(["gh", *args])
    except FileNotFoundError as exc:
        raise Unreadable("gh is not installed (not on PATH)") from exc
    except subprocess.TimeoutExpired as exc:
        raise Unreadable(f"gh did not answer within {TIMEOUT_S} s") from exc
    except OSError as exc:
        raise Unreadable(f"gh could not be run: {exc}") from exc


def _reason(done: subprocess.CompletedProcess[str]) -> str:
    """Return the first line gh wrote to stderr."""
    lines = [line.strip() for line in done.stderr.splitlines() if line.strip()]
    return printable(lines[0])[:REASON_CHARS] if lines else f"gh exit status {done.returncode}"


def _rows(text: str) -> list[Item]:
    """Parse the JSON list gh printed; `gh api --paginate` can print one list per page, back to back."""
    decoder, rows, rest = json.JSONDecoder(), [], text.strip()
    try:
        while True:
            page, end = decoder.raw_decode(rest)
            if not isinstance(page, list) or not all(isinstance(row, dict) for row in page):
                raise ValueError("not a list of objects")
            rows += page
            rest = rest[end:].lstrip()
            if not rest:
                return rows
    except ValueError as exc:
        raise Unreadable("gh did not print a JSON list") from exc


def _listed(run: Runner, args: list[str]) -> list[Item]:
    done = _call(run, args)
    if done.returncode:
        raise Unreadable(_reason(done))
    return _rows(done.stdout)


def checks(run: Runner, repo: str, number: int) -> list[Item]:
    """Return the checks of a pull request's head commit, as `gh pr checks` sees them; [] when it has none."""
    done = _call(run, ["pr", "checks", str(number), "--repo", repo, "--json", "name,bucket,workflow"])
    if done.returncode and "no checks reported" in done.stderr:
        return []
    if done.returncode not in CHECK_CODES or not done.stdout.strip():
        raise Unreadable(_reason(done))
    return _rows(done.stdout)


def unanswered(run: Runner, repo: str, number: int) -> int:
    """Count the inline review threads of a pull request that have no reply."""
    rows = _listed(run, ["api", "--method", "GET", "--paginate", f"repos/{repo}/pulls/{number}/comments?per_page=100"])
    replied = {row.get("in_reply_to_id") for row in rows}
    return sum(1 for row in rows if not row.get("in_reply_to_id") and row.get("id") not in replied)


def is_green(rows: list[Item]) -> bool:
    """Tell whether at least one check passed and every other one passed or was skipped."""
    buckets = {row.get("bucket") for row in rows}
    return "pass" in buckets and buckets <= PASSED


def failed_names(rows: list[Item]) -> list[str]:
    """Name the failed and cancelled checks."""
    return [
        printable(" / ".join(p for p in (row.get("workflow"), row.get("name")) if p) + f" ({row['bucket']})")
        for row in rows
        if row.get("bucket") in FAILED
    ]


def _item(repo: str, row: Item) -> Item:
    return {"repo": repo, "number": row["number"], "title": printable(row["title"]), "url": row["url"]}


def _pull_request(run: Runner, repo: str, row: Item, found: Found) -> None:
    """File one open pull request under what it waits for; a draft never waits for the owner."""
    item, number, draft = _item(repo, row), row["number"], bool(row["isDraft"])
    results: dict[str, Any] = {}
    for what, read in (("checks", checks), ("comments", unanswered)):
        try:
            results[what] = read(run, repo, number)
        except Unreadable as exc:
            entry = problem(repo, f"{what} of #{number}", str(exc))
            found["stuck_errors"].append(entry)
            if not draft:
                found["waiting_errors"].append(entry)
    rows, count = results.get("checks"), results.get("comments")
    if rows is not None and failed_names(rows):
        found["failed_checks"].append({**item, "checks": failed_names(rows)})
    if count:
        found["unanswered_comments"].append({**item, "count": count})
    if not draft and rows is not None and is_green(rows) and count == 0:
        found["pull_requests"].append(item)


def read_repo(run: Runner, repo: str, found: Found) -> None:
    """Add what one repository has to `found`."""
    common = ["--repo", repo, "--state", "open", "--limit", LIMIT, "--json"]
    try:
        for row in _listed(run, ["pr", "list", *common, "number,title,url,isDraft"]):
            _pull_request(run, repo, row, found)
    except Unreadable as exc:
        entry = problem(repo, "pull requests", str(exc))
        found["waiting_errors"].append(entry)
        found["stuck_errors"].append(entry)
    try:
        issues = _listed(run, ["issue", "list", *common, "number,title,url", "--label", NEEDS_OWNER])
        found["issues"] += [_item(repo, row) for row in issues]
    except Unreadable as exc:
        found["waiting_errors"].append(problem(repo, "issues", str(exc)))


def read(run: Runner, repos: list[str]) -> Found:
    """Read every repository; with none, say that GitHub was not checked."""
    found: Found = {key: [] for key in KEYS}
    if not repos:
        entry = problem("GitHub", "", 'no repository given (--repo, or "repos" in status.json)')
        found["waiting_errors"].append(entry)
        found["stuck_errors"].append(entry)
    for repo in repos:
        read_repo(run, repo, found)
    return found
