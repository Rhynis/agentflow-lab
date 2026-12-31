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

A separate mode that touches no Claude Code settings: the claude.ai mailbox for Claude Desktop (docs/INBOX.md).

  python3 scripts/install_hooks.py --desktop-mcp              # register agentflow/desktop_inbox_mcp.py
  python3 scripts/install_hooks.py --desktop-mcp --check      # is it still there? exit status 1 if not
  python3 scripts/install_hooks.py --desktop-mcp --dry-run    # preview, write nothing
  python3 scripts/install_hooks.py --desktop-mcp --uninstall  # remove only that entry
  --python PATH          the python Claude Desktop runs (default: the one running this script)
  --desktop-config PATH  the configuration file (default: AGENTFLOW_DESKTOP_CONFIG, then
                         ~/Library/Application Support/Claude/claude_desktop_config.json)

It backs the file up, changes only mcpServers["agentflow-mailbox"] (every other key keeps its value),
reads the file again to verify, and prints no other server's settings.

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
import os
import shlex
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agentflow import inbox  # noqa: E402

DESKTOP_NAME = "agentflow-mailbox"
DESKTOP_SERVER = Path(__file__).resolve().parent.parent / "agentflow" / "desktop_inbox_mcp.py"
DESKTOP_CONFIG = "Library/Application Support/Claude/claude_desktop_config.json"  # under the home folder
DESKTOP_LOGS = "~/Library/Logs/Claude/mcp*.log"
NOTIFY_STEP = """
One-time step for the mail notifications (this installer does not run osascript):
  1. Open Script Editor, paste this and press Run:  display notification "test" with title "Agent inbox"
  2. Allow it, then in System Settings > Notifications > Script Editor turn on Banners.
  3. Check that no Focus mode is hiding notifications.
Clicking such a notification opens Script Editor. Details: docs/INBOX.md"""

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


def desktop_config_path(arg: str | None) -> Path:
    """Return Claude Desktop's configuration file: --desktop-config, AGENTFLOW_DESKTOP_CONFIG, else its macOS place."""
    named = arg or os.getenv("AGENTFLOW_DESKTOP_CONFIG")
    return Path(named).expanduser() if named else Path.home() / DESKTOP_CONFIG


def desktop_entry(python: str) -> dict[str, Any]:
    """Return the mcpServers entry: absolute paths, and AGENTFLOW_HOME because Desktop passes few variables."""
    return {"command": python, "args": [str(DESKTOP_SERVER)], "env": {"AGENTFLOW_HOME": str(inbox.home().absolute())}}


def read_desktop(path: Path) -> dict[str, Any]:
    """Read the configuration ({} when there is none); raise ValueError when it cannot be merged into."""
    if not path.exists():
        return {}
    config = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or not isinstance(config.get("mcpServers", {}), dict):
        raise ValueError("it is not a JSON object with an mcpServers object")
    return config


def merge_desktop(config: dict[str, Any], entry: dict[str, Any] | None) -> dict[str, Any]:
    """Return the configuration with our entry set, or removed when entry is None."""
    servers = {k: v for k, v in config.get("mcpServers", {}).items() if k != DESKTOP_NAME or entry}
    if entry:
        servers[DESKTOP_NAME] = entry
    out = {**config, "mcpServers": servers}
    if not servers:
        del out["mcpServers"]
    return out


def write_desktop(path: Path, config: dict[str, Any]) -> None:
    """Back the file up, then replace it in one step, keeping its mode (0600 for a new one)."""
    target = path.resolve()  # a symlinked configuration stays a symlink
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = 0o600
    if target.exists():
        mode = target.stat().st_mode & 0o777
        stamp = f"{path.name}.bak-agentflow-{time.strftime('%Y%m%d-%H%M%S')}"
        backup, n = path.with_name(stamp), 1
        while backup.exists():
            backup, n = path.with_name(f"{stamp}-{n}"), n + 1
        shutil.copy2(target, backup)
        print(f"Backed up: {backup}")
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f"{target.name}.")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(config, indent=2, ensure_ascii=False) + "\n")
    os.chmod(tmp, mode)
    os.replace(tmp, target)


def check_desktop(path: Path, config: dict[str, Any]) -> int:
    """Report whether the entry is still there and its two paths exist; return the exit status."""
    entry = config.get("mcpServers", {}).get(DESKTOP_NAME)
    if not entry:
        print(f"{DESKTOP_NAME} is not in {path}. Install it: python3 {Path(__file__).resolve()} --desktop-mcp")
        return 1
    paths = [str(entry.get("command")), *map(str, entry.get("args", []))]
    missing = [p for p in paths if not Path(p).exists()]
    if missing:
        print(f"{DESKTOP_NAME} is in {path}, but these do not exist: {', '.join(missing)}. Install it again.")
        return 1
    print(f"{DESKTOP_NAME} is in {path}: {' '.join(paths)}")
    return 0


def change_desktop(path: Path, config: dict[str, Any], entry: dict[str, Any] | None, dry_run: bool) -> int:
    """Set or remove our entry, verify it by reading the file again, and return the exit status."""
    if config.get("mcpServers", {}).get(DESKTOP_NAME) == entry:
        print(f"Nothing to change: {DESKTOP_NAME} is already {'installed in' if entry else 'absent from'} {path}")
        return 0
    if dry_run:
        others = [k for k in config.get("mcpServers", {}) if k != DESKTOP_NAME]
        action = f"set mcpServers.{DESKTOP_NAME} to\n{json.dumps(entry, indent=2)}" if entry else f"remove {DESKTOP_NAME}"
        print(f"# Would {action}\n# in {path}; other servers kept: {', '.join(others) or 'none'}")
        return 0
    write_desktop(path, merge_desktop(config, entry))
    if read_desktop(path).get("mcpServers", {}).get(DESKTOP_NAME) != entry:
        print(f"{path} does not hold the change after writing it: check the file and its backup.")
        return 1
    print(f"Verified: {DESKTOP_NAME} is {'installed in' if entry else 'removed from'} {path}")
    print("Now restart Claude Desktop: quit it completely (Cmd+Q) and open it again.")
    if entry:
        print(f"Logs: {DESKTOP_LOGS}. Later, check the entry is still there with --desktop-mcp --check.")
    return 0


def desktop(args: argparse.Namespace) -> int:
    """Run --desktop-mcp: install, --check or --uninstall the Claude Desktop entry."""
    path = desktop_config_path(args.desktop_config)
    try:
        config = read_desktop(path)
    except (OSError, ValueError) as exc:
        print(f"Cannot use {path} ({exc}); nothing was written.")
        return 1
    if args.check:
        return check_desktop(path, config)
    if args.uninstall:
        return change_desktop(path, config, None, args.dry_run)
    python = os.path.abspath(shutil.which(args.python or sys.executable) or args.python)
    if not os.path.isfile(python):
        print(f"No python at {python}; nothing was written.")
        return 1
    if not args.python and sys.prefix != sys.base_prefix:
        print(f"Warning: {python} is in a virtual environment; if that is deleted the server stops. See --python.")
    if ".worktrees" in DESKTOP_SERVER.parts:
        print(f"Warning: {DESKTOP_SERVER} is in a worktree; install again from the main checkout before it is removed.")
    status = change_desktop(path, config, desktop_entry(python), args.dry_run)
    if status == 0 and not args.dry_run:
        print(NOTIFY_STEP)
    return status


def parse(argv: list[str] | None) -> argparse.Namespace:
    """Parse the command line; refuse flags that do not go together."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", help="repo path; omit to install at user level")
    ap.add_argument("--port", type=int, default=4317)
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--inbox", action="store_true", help="also install the agent inbox hooks (docs/INBOX.md)")
    ap.add_argument("--cards", action="store_true", help="also install the session-card hooks (docs/SESSIONS.md)")
    ap.add_argument("--cards-tools", action="store_true", help="--cards plus an async PreToolUse card hook")
    ap.add_argument("--desktop-mcp", action="store_true", help="the claude.ai mailbox in Claude Desktop (docs/INBOX.md)")
    ap.add_argument("--check", action="store_true", help="with --desktop-mcp: is the entry still there?")
    ap.add_argument("--python", help="with --desktop-mcp: the python Claude Desktop runs")
    ap.add_argument("--desktop-config", help="with --desktop-mcp: the configuration file")
    args = ap.parse_args(argv)
    if args.desktop_mcp and (args.project or args.inbox or args.cards or args.cards_tools):
        ap.error("--desktop-mcp does not go with --project, --inbox, --cards or --cards-tools")
    if not args.desktop_mcp and (args.check or args.python or args.desktop_config):
        ap.error("--check, --python and --desktop-config go with --desktop-mcp")
    return args


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point; returns the exit code."""
    args = parse(argv)
    if args.desktop_mcp:
        return desktop(args)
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
        return 0

    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup = path.with_name(f"{path.name}.bak-agentflow-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(path, backup)
        print(f"Backed up: {backup}")
    path.write_text(text)
    print(("Removed the hook from " if args.uninstall else "Installed the hook in ") + str(path))
    if not args.uninstall:
        print("Open a new Claude Code session for the hook to take effect.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
