"""Probe for PR #48: no message text from real transcripts in the archive. Prints counts only."""
import glob, json, os, random, sqlite3, sys
db = sys.argv[1]
dump = "\n".join(sqlite3.connect(db).iterdump())
snips = []
for f in glob.glob(os.path.expanduser("~/.claude/projects/**/*.jsonl"), recursive=True):
    for line in open(f, errors="ignore"):
        try:
            m = json.loads(line).get("message") or {}
        except Exception:
            continue
        c = m.get("content")
        parts = [c] if isinstance(c, str) else [p.get("text") or "" for p in c or [] if isinstance(p, dict)]
        for t in parts:
            t = (t or "").strip()
            if len(t) >= 24:
                snips.append(t[:24])
random.seed(1)
sample = random.sample(snips, min(5000, len(snips)))
hits = sum(1 for s in sample if s in dump)
print(f"message snippets checked: {len(sample)} of {len(snips)}; found in archive dump: {hits}; dump size {len(dump)} chars")
