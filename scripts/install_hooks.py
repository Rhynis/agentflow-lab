"""Install the optional Claude Code hooks: the dashboard's permission hook and, opt-in, the inbox and session-card hooks.

The dashboard already reads transcripts and sees every session without hooks.
This hook adds one thing: knowing which Claude Code session is WAITING FOR YOUR PERMISSION (the box turns amber).

  python scripts/install_hooks.py              # user level: ~/.claude/settings.json (recommended,
                                               # it also covers implementers in worktrees)
  python scripts/install_hooks.py --project ~/code/acme-api   # one repo only (.claude/settings.local.json)
  python scripts/install_hooks.py --dry-run    # preview, write nothing
  python scripts/install_hooks.py --uninstall  # remove both
  python scripts/install_hooks.py --inbox      # also deliver agent-inbox messages (docs/INBOX.md):
                                               # UserPromptSubmit + Stop hooks running scripts/inbox_hook.py
  python scripts/install_hooks.py --cards      # also keep a session card per session (docs/SESSIONS.md):
                                               # SessionStart, UserPromptSubmit, Stop, SessionEnd hooks
                                               # running scripts/session_hook.py (combine with --inbox freely)
  python scripts/install_hooks.py --cards-tools  # --cards plus an async PreToolUse hook (fresher, costs a
                                               # python start per tool call; off by default)

Safety:
- The existing file is always backed up to settings.json.bak-agentflow-<timestamp> before writing.
- Only hooks marked "agentflow-dashboard" (and, with --inbox, "agentflow-inbox"; with --cards,
  "agentflow-cards") are added or removed; your other hooks are untouched.
- The hook is `curl --max-time 1 ... || true`: with the dashboard off, Claude Code carries on normally.
  The inbox hook is `python3 scripts/inbox_hook.py ... || true` and only reads and moves files under
  ~/.agentflow. Nothing here adds a channel flag to any config: channels stay opt-in per session.
  The card hook is `python3 scripts/session_hook.py >/dev/null 2>&1 || true`: it prints nothing and only
  writes ~/.agentflow/sessions/<session-id>.json. Its SessionEnd entry has no `timeout`, so the
  1.5 s SessionEnd budget is not raised and exiting is never slowed.
- Data only goes to 127.0.0.1; the server keeps it in memory.
Open a NEW Claude Code session afterwards (running sessions do not reload hooks).
"""

from __future__ import annotations  # Python 3.9: the CI 3.9 leg imports this to test the hook command it installs

import argparse
import json
import shlex
import shutil
import time
from pathlib import Path
from typing import Any

MARK = "agentflow-dashboard"
INBOX_MARK = "agentflow-inbox"
EVENTS_WITH_MATCHER: list[str] = []
EVENTS = ["Notification"]
INBOX_EVENTS = ["UserPromptSubmit", "Stop"]
INBOX_HOOK = Path(__file__).resolve().parent / "inbox_hook.py"
CARDS_MARK = "agentflow-cards"
CARD_EVENTS = ("SessionStart", "UserPromptSubmit", "Stop", "SessionEnd")
CARD_TOOL_EVENTS = (*CARD_EVENTS, "PreToolUse")
CARD_HOOK = Path(__file__).resolve().parent / "session_hook.py"


def hook_command(port: int) -> str:
    """Return the shell command the hook runs: POST the payload to the dashboard, never fail."""
    return (
        "curl -s --max-time 1 -X POST -H 'Content-Type: application/json' --data-binary @- "
        f"http://127.0.0.1:{port}/api/hook >/dev/null 2>&1 || true # {MARK}"
    )


def inbox_command() -> str:
    """Return the shell command of the inbox hook: print pending messages as JSON, never fail."""
    return f"python3 {shlex.quote(str(INBOX_HOOK))} 2>/dev/null || true # {INBOX_MARK}"


def card_command() -> str:
    """Return the shell command of the session-card hook: silent, never fails."""
    return f"python3 {shlex.quote(str(CARD_HOOK))} >/dev/null 2>&1 || true # {CARDS_MARK}"


def card_hook(event: str) -> dict[str, Any]:
    """Return the hook group of one card event: PreToolUse runs async, SessionEnd keeps the default budget."""
    cmd: dict[str, Any] = {"type": "command", "command": card_command()}
    if event == "PreToolUse":
        cmd["async"] = True
        return {"matcher": "*", "hooks": [cmd]}
    if event != "SessionEnd":
        cmd["timeout"] = 5
    return {"hooks": [cmd]}


def strip_ours(hooks: dict[str, Any], marks: tuple[str, ...] = (MARK,)) -> dict[str, Any]:
    """Remove every hook carrying one of the marks, keep everything else."""
    out = {}
    for event, groups in hooks.items():
        kept = []
        for g in groups:
            inner = [h for h in g.get("hooks", []) if not any(m in h.get("command", "") for m in marks)]
            if inner:
                kept.append({**g, "hooks": inner})
        if kept:
            out[event] = kept
    return out


def apply(
    settings: dict[str, Any], port: int, uninstall: bool, inbox: bool = False, cards: tuple[str, ...] = ()
) -> dict[str, Any]:
    """Return settings with this script's hooks installed (or, with uninstall, all of them removed).

    `cards` lists the events that get the session-card hook; empty leaves existing card hooks alone.
    """
    marks = (MARK,) + ((INBOX_MARK,) if uninstall or inbox else ()) + ((CARDS_MARK,) if uninstall or cards else ())
    hooks = strip_ours(settings.get("hooks", {}), marks)
    if not uninstall:
        cmd = {"type": "command", "command": hook_command(port), "timeout": 3}
        for ev in EVENTS_WITH_MATCHER:
            hooks.setdefault(ev, []).append({"matcher": "*", "hooks": [cmd]})
        for ev in EVENTS:
            hooks.setdefault(ev, []).append({"hooks": [cmd]})
    if inbox and not uninstall:
        icmd = {"type": "command", "command": inbox_command(), "timeout": 5}
        for ev in INBOX_EVENTS:
            hooks.setdefault(ev, []).append({"hooks": [icmd]})
    for ev in () if uninstall else cards:
        hooks.setdefault(ev, []).append(card_hook(ev))
    out = dict(settings)
    if hooks:
        out["hooks"] = hooks
    else:
        out.pop("hooks", None)
    return out


def main(argv: list[str] | None = None) -> None:
    """Command-line entry point."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", help="repo path; omit to install at user level")
    ap.add_argument("--port", type=int, default=4317)
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--inbox", action="store_true", help="also install the agent inbox hooks (docs/INBOX.md)")
    ap.add_argument("--cards", action="store_true", help="also install the session-card hooks (docs/SESSIONS.md)")
    ap.add_argument("--cards-tools", action="store_true", help="--cards plus an async PreToolUse card hook")
    args = ap.parse_args(argv)
    cards = CARD_TOOL_EVENTS if args.cards_tools else CARD_EVENTS if args.cards else ()

    path = (
        (Path(args.project).expanduser() / ".claude" / "settings.local.json")
        if args.project
        else Path.home() / ".claude" / "settings.json"
    )
    settings = json.loads(path.read_text()) if path.exists() else {}
    text = json.dumps(apply(settings, args.port, args.uninstall, args.inbox, cards), indent=2, ensure_ascii=False) + "\n"
    if args.dry_run:
        print(f"# Would write {path}\n{text}")
        return

    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup = path.with_name(f"{path.name}.bak-agentflow-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(path, backup)
        print(f"Backed up: {backup}")
    path.write_text(text)
    print(("Removed the hook from " if args.uninstall else "Installed the hook in ") + str(path))
    if not args.uninstall:
        print("Open a new Claude Code session for the hook to take effect.")


if __name__ == "__main__":
    main()
