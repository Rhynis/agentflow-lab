"""Render a session's recent activity as Markdown, for the "download transcript" button."""

from collections.abc import Callable
from datetime import datetime
from typing import Any

from .model import Activity


def _header(info: dict[str, Any]) -> list[str]:
    u = info["usage"]
    tools = sorted(info["tools"].items(), key=lambda x: -x[1])
    effort = f" ({info['effort']})" if info["effort"] else ""
    worktree = f" / {info['worktree']}" if info["worktree"] else ""
    return [
        f"# {info['project']}{worktree}",
        "",
        f"- Agent: {info['agent']}  ",
        f"- Session: `{info['id']}`  ",
        f"- Directory: `{info['cwd'] or '-'}`  ",
        f"- Branch: {info['branch'] or '-'}  ",
        f"- Model: {info['model'] or '-'}{effort}  ",
        f"- Tokens: in {u['in']:,}, out {u['out']:,}, cache read {u['cache_read']:,}, {u['turns']} turns  ",
        f"- Tools: {', '.join(f'{k} ×{v}' for k, v in tools) or '-'}",
        "",
        "## Timeline (most recent activity kept by the dashboard)",
        "",
    ]


LINES: dict[str, Callable[[str, Activity], list[str]]] = {
    "prompt": lambda t, a: [f"### {t} Prompt", "", a["text"], ""],
    "text": lambda t, a: [f"**{t} Reply**", "", a["text"], ""],
    "tool": lambda t, a: [f"- `{t}` **{a['tool']}** {a['text']}"],
    "error": lambda t, a: [f"- `{t}` ❌ {a['text']}"],
    "waiting": lambda t, a: [f"- `{t}` ⏳ waiting for permission: {a['text']}"],
    "turn_end": lambda t, a: [f"- `{t}` turn finished", ""],
}


def _line(a: Activity) -> list[str]:
    kind = "error" if a["type"] == "result" and a.get("error") else a["type"]
    render = LINES.get(kind)
    return render(datetime.fromtimestamp(a["ts"]).strftime("%H:%M:%S"), a) if render else []


def to_markdown(info: dict[str, Any], acts: list[Activity]) -> str:
    """Return a Markdown document for one session."""
    lines = _header(info)
    for a in acts:
        lines += _line(a)
    return "\n".join(lines) + "\n"
