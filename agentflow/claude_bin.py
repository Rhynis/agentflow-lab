"""Find the `claude` executable even when ~/.local/bin is not on the process PATH.

Order: $CLAUDE_BIN, PATH, common install locations, the binary bundled with the VS Code extension.
"""

import glob
import os
import shutil
from functools import lru_cache
from pathlib import Path

HOME = Path.home()
CANDIDATES = [
    HOME / ".local/bin/claude",
    HOME / ".claude/local/claude",
    Path("/opt/homebrew/bin/claude"),
    Path("/usr/local/bin/claude"),
]


@lru_cache(maxsize=1)
def find_claude() -> str:
    """Return the path of the `claude` executable, or raise FileNotFoundError with a fix."""
    env = os.getenv("CLAUDE_BIN")
    if env and os.access(env, os.X_OK):
        return env
    found = shutil.which("claude")
    if found:
        return found
    for c in CANDIDATES:
        if c.exists() and os.access(c, os.X_OK):
            return str(c)
    bundled = sorted(glob.glob(str(HOME / ".vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude")))
    if bundled:
        return bundled[-1]
    raise FileNotFoundError("Could not find `claude`. Run `which claude` in a terminal and set CLAUDE_BIN=<path> in .env")
