"""Install the optional permission hook for Claude Code.

The dashboard already reads transcripts and sees every session without hooks.
This hook adds one thing: knowing which Claude Code session is WAITING FOR YOUR PERMISSION (the box turns amber).

  python scripts/install_hooks.py              # user level: ~/.claude/settings.json (recommended,
                                               # it also covers implementers in worktrees)
  python scripts/install_hooks.py --project ~/code/acme-api   # one repo only (.claude/settings.local.json)
  python scripts/install_hooks.py --dry-run    # preview, write nothing
  python scripts/install_hooks.py --uninstall  # remove

Safety:
- The existing file is always backed up to settings.json.bak-agentflow-<timestamp> before writing.
- Only hooks marked "agentflow-dashboard" are added or removed; your other hooks are untouched.
- The hook is `curl --max-time 1 ... || true`: with the dashboard off, Claude Code carries on normally.
- Data only goes to 127.0.0.1; the server keeps it in memory.
Open a NEW Claude Code session afterwards (running sessions do not reload hooks).
"""

import argparse
import json
import shutil
import time
from pathlib import Path
from typing import Any

MARK = "agentflow-dashboard"
EVENTS_WITH_MATCHER: list[str] = []
EVENTS = ["Notification"]


def hook_command(port: int) -> str:
    """Return the shell command the hook runs: POST the payload to the dashboard, never fail."""
    return (
        "curl -s --max-time 1 -X POST -H 'Content-Type: application/json' --data-binary @- "
        f"http://127.0.0.1:{port}/api/hook >/dev/null 2>&1 || true # {MARK}"
    )


def strip_ours(hooks: dict[str, Any]) -> dict[str, Any]:
    """Remove every hook this script added, keep everything else."""
    out = {}
    for event, groups in hooks.items():
        kept = []
        for g in groups:
            inner = [h for h in g.get("hooks", []) if MARK not in h.get("command", "")]
            if inner:
                kept.append({**g, "hooks": inner})
        if kept:
            out[event] = kept
    return out


def apply(settings: dict[str, Any], port: int, uninstall: bool) -> dict[str, Any]:
    """Return settings with this script's hooks installed (or removed)."""
    hooks = strip_ours(settings.get("hooks", {}))
    if not uninstall:
        cmd = {"type": "command", "command": hook_command(port), "timeout": 3}
        for ev in EVENTS_WITH_MATCHER:
            hooks.setdefault(ev, []).append({"matcher": "*", "hooks": [cmd]})
        for ev in EVENTS:
            hooks.setdefault(ev, []).append({"hooks": [cmd]})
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
    args = ap.parse_args(argv)

    path = (
        (Path(args.project).expanduser() / ".claude" / "settings.local.json")
        if args.project
        else Path.home() / ".claude" / "settings.json"
    )
    settings = json.loads(path.read_text()) if path.exists() else {}
    text = json.dumps(apply(settings, args.port, args.uninstall), indent=2, ensure_ascii=False) + "\n"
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
