"""Check that no message text from real transcripts reaches the history archive (reviewer probe, PR #48).

Takes the first 24 characters of every message text of 24 characters or more in the Claude Code
transcripts, samples up to 5000 of them (seed 1) and searches the values of every row of every table
in the archive for each. Prints counts only, never a snippet. Both inputs are only read.
"""

from __future__ import annotations

import argparse
import contextlib
import glob
import json
import os
import random
import sqlite3
from pathlib import Path

DB = "~/.agentflow/history.sqlite3"
PROJECTS = "~/.claude/projects"
SNIPPET_CHARS = 24
SAMPLE_SIZE = 5000
SEED = 1


def message_texts(line: str) -> list[str]:
    """Return the text parts of one transcript line; none for a line that is not a message."""
    try:
        content = (json.loads(line).get("message") or {}).get("content")
    except (ValueError, AttributeError):
        return []
    if isinstance(content, str):
        return [content]
    return [p.get("text") or "" for p in content or [] if isinstance(p, dict)]


def snippets(projects: Path) -> list[str]:
    """Return the start of every long enough message text under the transcript folder."""
    found: list[str] = []
    for name in glob.glob(os.path.join(projects, "**", "*.jsonl"), recursive=True):
        with open(name, encoding="utf-8", errors="ignore") as lines:
            for line in lines:
                texts = (t.strip() for t in message_texts(line))
                found += [t[:SNIPPET_CHARS] for t in texts if len(t) >= SNIPPET_CHARS]
    return found


def archive_text(db: Path) -> str:
    """Return every non-NULL value of every table as one text, one value per line."""
    values: list[str] = []
    with contextlib.closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for row in conn.execute(f'SELECT * FROM "{table}"'):
                values += [str(v) for v in row if v is not None]
    return "\n".join(values)


def main(argv: list[str] | None = None) -> None:
    """Command-line entry point."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=Path(DB), help=f"history archive (default: {DB})")
    ap.add_argument("--projects", type=Path, default=Path(PROJECTS), help=f"transcript folder (default: {PROJECTS})")
    args = ap.parse_args(argv)
    db = args.db.expanduser()
    if not db.is_file():
        ap.error(f"no archive at {db}")
    text = archive_text(db)
    snips = snippets(args.projects.expanduser())
    sample = random.Random(SEED).sample(snips, min(SAMPLE_SIZE, len(snips)))
    hits = sum(1 for s in sample if s in text)
    quoted = sum(1 for s in sample if "'" in s)
    print(
        f"message snippets checked: {len(sample)} of {len(snips)} ({quoted} with an apostrophe); "
        f"found in archive: {hits}; archive text {len(text)} chars"
    )


if __name__ == "__main__":
    main()
