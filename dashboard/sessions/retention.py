"""How long Claude Code keeps transcripts: `cleanupPeriodDays` in the user's settings, only ever read."""

import json
import os
from pathlib import Path
from typing import Any

DEFAULT_DAYS = 30  # https://code.claude.com/docs/en/data-usage.md


def settings_file() -> Path:
    """Return the user's Claude Code settings (CLAUDE_SETTINGS_FILE overrides)."""
    return Path(os.getenv("CLAUDE_SETTINGS_FILE") or Path.home() / ".claude/settings.json").expanduser()


def status() -> dict[str, Any]:
    """Return the configured days (None when unset or unreadable) and whether to warn: unset, or 30 days or less."""
    try:
        data = json.loads(settings_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    days = data.get("cleanupPeriodDays") if isinstance(data, dict) else None
    if not isinstance(days, int) or isinstance(days, bool):
        days = None
    return {"days": days, "default": DEFAULT_DAYS, "warn": days is None or days <= DEFAULT_DAYS}
