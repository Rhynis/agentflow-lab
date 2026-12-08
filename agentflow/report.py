"""Turn a run's trace.jsonl into a standalone report.html.

Contains the graph, a token table per role, and a step-by-step timeline
(click a step to see the prompt, reasoning, reply, code, stdout/stderr).
"""

import html
import json
from pathlib import Path
from typing import Any

ROLE_COLOR = {
    "planner": "#0e7490",
    "coder": "#b45309",
    "reviewer": "#7e22ce",
    "router": "#15803d",
    "gate": "#b91c1c",
    "-": "#475569",
}


def _pre(label: str, text: Any) -> str:
    if not text:
        return ""
    if not isinstance(text, str):
        text = json.dumps(text, ensure_ascii=False, indent=2, default=str)
    return f"<div class='lbl'>{label}</div><pre>{html.escape(text)}</pre>"


def _event_html(e: dict[str, Any]) -> str:
    color = ROLE_COLOR.get(e["node"], "#475569")
    kind = e["kind"]
    if kind == "llm_call":
        summary = (
            f"<b>LLM</b> {html.escape(e['model'])}"
            + (f", effort {e['effort']}" if e.get("effort") else "")
            + f", session <code>{html.escape(e['session'])}</code>, {e['history_messages']} earlier messages"
            + f", {e['duration_s']}s, in {e.get('tokens_in')} / out {e.get('tokens_out')}"
            + (f", cache {e['cache_read']}" if e.get("cache_read") else "")
        )
        body = _pre("Prompt", e["prompt"]) + _pre("Reasoning", e.get("reasoning")) + _pre("Reply", e["response"])
    elif kind == "tool_call":
        ok = e["result"]["ok"]
        summary = f"<b>Ran the code</b>: {'tests passed' if ok else 'tests failed'}"
        body = _pre("Code", e["code"]) + _pre("stdout", e["result"]["stdout"]) + _pre("stderr", e["result"]["stderr"])
    elif kind == "decision":
        summary = f"<b>Next:</b> {html.escape(e['next'])} <span class='muted'>({html.escape(e['reason'])})</span>"
        body = ""
    elif kind == "node_start":
        summary = "<b>started</b>"
        body = _pre("Input state", e["state_in"])
    elif kind == "node_end":
        summary = f"<b>finished</b> in {e['duration_s']}s, changed: {', '.join(e['changes'].keys())}"
        body = _pre("State changes", e["changes"])
    else:
        summary = f"<b>{kind}</b>"
        body = _pre("", {k: v for k, v in e.items() if k not in ("seq", "t", "kind", "node")})
    open_attr = " open" if kind == "decision" else ""
    return (
        f"<details class='ev'{open_attr} style='border-left-color:{color}'>"
        f"<summary><span class='t'>{e['t']:.2f}s</span>"
        f"<span class='role' style='background:{color}'>{e['node']}</span>{summary}</summary>{body}</details>"
    )


def build_report(run_dir: Path, mermaid: str, usage: dict[str, dict[str, int]]) -> Path:
    """Write runs/<id>/report.html from the run's trace and return its path."""
    events = [json.loads(line) for line in (run_dir / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    start, end = events[0], events[-1]
    rows = "".join(
        f"<tr><td>{r}</td><td>{u['calls']}</td><td>{u['in']:,}</td><td>{u['out']:,}</td><td>{u['cache_read']:,}</td></tr>"
        for r, u in usage.items()
    )
    tot_in = sum(u["in"] for u in usage.values())
    tot_out = sum(u["out"] for u in usage.values())

    doc = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Agent run {run_dir.name}</title>
<script type="module">import m from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";m.initialize({{startOnLoad:true,theme:"neutral"}});</script>
<style>
body{{font:14px/1.5 -apple-system,system-ui,sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#0f172a}}
h1{{font-size:20px;margin:0 0 4px}} h2{{font-size:16px;margin:28px 0 8px}}
.muted{{color:#64748b}} code{{background:#f1f5f9;padding:1px 4px;border-radius:4px}}
table{{border-collapse:collapse}} td,th{{border:1px solid #e2e8f0;padding:4px 10px;text-align:right}} th:first-child,td:first-child{{text-align:left}}
.ev{{border-left:4px solid;margin:4px 0;padding:4px 10px;background:#f8fafc;border-radius:4px}}
.ev summary{{cursor:pointer}} .t{{display:inline-block;width:64px;color:#64748b;font-variant-numeric:tabular-nums}}
.role{{color:#fff;border-radius:4px;padding:0 6px;margin-right:8px;font-size:12px}}
pre{{white-space:pre-wrap;background:#fff;border:1px solid #e2e8f0;padding:8px;border-radius:4px;max-height:420px;overflow:auto;font-size:12.5px}}
.lbl{{font-weight:600;margin-top:8px;font-size:12px;color:#334155}}
.mermaid{{background:#fff;border:1px solid #e2e8f0;border-radius:6px;padding:8px}}
</style></head><body>
<h1>Agent run <code>{run_dir.name}</code></h1>
<div class="muted">Task: {html.escape(start.get("task", ""))}</div>
<div>Outcome: <b>{html.escape(str(end.get("outcome")))}</b>, {end["t"]:.1f}s, {end.get("iterations")} coder attempts,
tokens in {tot_in:,} / out {tot_out:,}</div>
<h2>Graph</h2><pre class="mermaid">{html.escape(mermaid)}</pre>
<h2>Tokens per role</h2>
<table><tr><th>role</th><th>calls</th><th>tokens in</th><th>tokens out</th><th>cache read</th></tr>{rows}</table>
<p class="muted">If tokens in keep growing call after call, that session is re-sending its history.</p>
<h2>Timeline</h2>
{"".join(_event_html(e) for e in events)}
</body></html>"""
    out = run_dir / "report.html"
    out.write_text(doc, encoding="utf-8")
    return out
