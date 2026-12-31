"""Say what waits for the owner, what is running and what is stuck (docs/SESSIONS.md). Reads only; uses no model.

  python3 scripts/agent_status.py --repo owner/name --repo owner/other
  python3 scripts/agent_status.py                  # the repositories in ~/.agentflow/status.json
  python3 scripts/agent_status.py --minutes 60     # an inbox message is stuck after 60 minutes, not 30
  python3 scripts/agent_status.py --json

~/.agentflow/status.json (AGENTFLOW_HOME moves it), every key optional:
  {"repos": ["owner/name"], "mailboxes": ["address"]}

`mailboxes` are addresses whose messages stay pending by design. They are added to the claude.ai addresses of
claude_ai.json (agentflow/inbox.py; default "claude-ai"). Of an inbox message only the address, age and
msg_id are shown: the files are not opened. GitHub data comes from the `gh` CLI (agentflow/status_github.py).
Stdlib only, Python 3.9+.
"""

from __future__ import annotations

import argparse
import json
import re
import stat
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import agent_sessions  # noqa: E402

from agentflow import inbox, session_card, status_github  # noqa: E402

CONFIG = "status.json"
DEFAULT_MINUTES = 30
JOB_PREFIX = "job-"  # the role dispatch.py gives its jobs from #92 on
REPO_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+")

Item = dict[str, Any]


def repo_name(value: Any) -> str:
    """Return value when it is 'owner/name', so it cannot pass for an option or another API path."""
    if not isinstance(value, str) or not REPO_RE.fullmatch(value) or value.split("/")[1] in (".", ".."):
        raise argparse.ArgumentTypeError(f"{value!r} is not owner/name")
    return value


def load_config() -> tuple[list[str], list[str]]:
    """Return (repositories, mailboxes) from status.json; raise ValueError when the file cannot be used."""
    path = inbox.home() / CONFIG
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
        repos, mailboxes = data.get("repos", []), data.get("mailboxes", [])
        if not isinstance(repos, list) or not isinstance(mailboxes, list) or not all(isinstance(a, str) for a in mailboxes):
            raise ValueError('"repos" and "mailboxes" are lists of strings')
        return [repo_name(r) for r in repos], ["/".join(inbox.parse_address(a)) for a in mailboxes]
    except FileNotFoundError:
        return [], []
    except (OSError, ValueError, argparse.ArgumentTypeError) as exc:
        raise ValueError(f"{path}: {exc}") from exc


def _entries(folder: Path) -> list[Path]:
    """List a folder, [] when there is none. Unlike glob(), it raises when the folder cannot be read."""
    try:
        return sorted(folder.iterdir())
    except FileNotFoundError:
        return []


def running_sessions(now: float) -> tuple[list[Item], list[Item]]:
    """Return (open sessions, problems): the cards that are neither ended nor stale."""
    try:
        _entries(session_card.sessions_dir())
        cards = agent_sessions.select(session_card.list_cards(), None, True, now)
    except OSError as exc:
        return [], [status_github.problem("this machine", "session cards", str(exc))]
    cards.sort(key=lambda c: (-(session_card.parse_iso(c["updated"]) or 0.0), c["session_id"]))
    return [{**c, "headless_job": str(c.get("role") or "").startswith(JOB_PREFIX)} for c in cards], []


def _boxes() -> list[tuple[str, Path]]:
    """Return every (address, folder) of the inbox: inbox/<session-id> and inbox/<project>/<role>."""
    found = []
    for top in _entries(inbox.home() / "inbox"):
        if not top.is_dir():
            continue
        found.append((top.name, top))
        found += [(f"{top.name}/{sub.name}", sub) for sub in _entries(top) if sub.is_dir() and sub.name not in inbox.RESERVED]
    return [(address, folder) for address, folder in found if inbox.is_address(address)]


def _waiting_messages(address: str, folder: Path, now: float, min_age_s: float) -> list[Item]:
    """Return the pending messages of one folder that are old enough, from their file names and times alone."""
    found = []
    for path in _entries(folder):
        if path.suffix != ".json":
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:  # delivered while we were listing
            continue
        age = int(now - info.st_mtime)
        if stat.S_ISREG(info.st_mode) and age >= min_age_s:
            found.append({"address": address, "msg_id": inbox._segment(path.stem), "age_seconds": age})
    return found


def stuck_messages(now: float, minutes: int, mailboxes: list[str]) -> tuple[list[Item], list[Item]]:
    """Return (messages pending for `minutes` or more, problems), the claude.ai and listed mailboxes left out."""
    try:
        skip = {*inbox.claude_ai_addresses(), *mailboxes}
        found = [
            m
            for address, folder in _boxes()
            if address not in skip
            for m in _waiting_messages(address, folder, now, minutes * 60)
        ]
    except (OSError, ValueError) as exc:
        return [], [status_github.problem("this machine", "inbox", str(exc))]
    return sorted(found, key=lambda m: (-m["age_seconds"], m["address"], m["msg_id"])), []


def collect(github: status_github.Found, mailboxes: list[str], now: float, minutes: int) -> dict[str, Item]:
    """Put everything into the three groups; each says what it could not check."""
    sessions, session_problems = running_sessions(now)
    messages, inbox_problems = stuck_messages(now, minutes, mailboxes)
    return {
        "waiting": {
            "pull_requests": github["pull_requests"],
            "issues": github["issues"],
            "could_not_check": github["waiting_errors"],
        },
        "running": {"sessions": sessions, "could_not_check": session_problems},
        "stuck": {
            "failed_checks": github["failed_checks"],
            "unanswered_comments": github["unanswered_comments"],
            "inbox": messages,
            "could_not_check": github["stuck_errors"] + inbox_problems,
        },
    }


def _ref(item: Item) -> str:
    return f"{item['repo']}#{item['number']}"


def _group(title: str, lines: list[str], problems: list[Item]) -> list[str]:
    """One group: its lines, then what could not be read. "nothing" only when everything was read."""
    for p in problems:
        what = f" ({p['what']})" if p["what"] else ""
        lines.append(f"could not check {p['repo']}{what}: {p['reason']}")
    return [title, *(f"  {line}" for line in lines or ["nothing"]), ""]


def render(report: dict[str, Item], now: float) -> str:
    """Render the report as text."""
    waiting, running, stuck = report["waiting"], report["running"], report["stuck"]
    ready = [f"PR     {_ref(i)}  {i['title']}  {i['url']}" for i in waiting["pull_requests"]]
    ready += [f"issue  {_ref(i)}  {i['title']}  {i['url']}" for i in waiting["issues"]]
    sessions = [agent_sessions.line(s, now) + ("  headless job" if s["headless_job"] else "") for s in running["sessions"]]
    bad = [f"failed check  {_ref(i)}  {i['title']}: {', '.join(i['checks'])}  {i['url']}" for i in stuck["failed_checks"]]
    bad += [f"unanswered comments  {_ref(i)}: {i['count']}  {i['url']}" for i in stuck["unanswered_comments"]]
    for m in stuck["inbox"]:
        age = agent_sessions.age({"updated": session_card.iso(now - m["age_seconds"])}, now)
        bad.append(f"pending message  {m['address']}  {age}  msg_id {m['msg_id']}")
    out = _group("Waiting for the owner", ready, waiting["could_not_check"])
    out += _group("Running", sessions, running["could_not_check"])
    out += _group("Stuck", bad, stuck["could_not_check"])
    return "\n".join(out).rstrip()


def main(argv: list[str] | None = None, now: float | None = None, gh: status_github.Runner | None = None) -> int:
    """Command-line entry point."""
    ap = argparse.ArgumentParser(description="What waits for the owner, what is running, what is stuck. Reads only.")
    ap.add_argument("--repo", action="append", type=repo_name, help="owner/name, repeatable; replaces status.json's list")
    ap.add_argument("--minutes", type=int, default=DEFAULT_MINUTES, help="an inbox message is stuck after this long (30)")
    ap.add_argument("--json", action="store_true", help="print the same data as JSON")
    args = ap.parse_args(argv)
    try:
        repos, mailboxes = load_config()
    except ValueError as exc:
        ap.error(str(exc))
    ts = time.time() if now is None else now
    github = status_github.read(gh or status_github.run_gh, list(dict.fromkeys(args.repo or repos)))
    report = collect(github, mailboxes, ts, args.minutes)
    print(json.dumps(report, indent=2, ensure_ascii=False) if args.json else render(report, ts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
