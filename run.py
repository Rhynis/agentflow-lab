"""Run the lab from the terminal.

  python run.py "describe a task"
  python run.py --compare "describe a task"   # shared planner+reviewer session vs split sessions

Each run writes runs/<id>/trace.jsonl and runs/<id>/report.html.
"""

import argparse
import logging
import os
import subprocess
import sys
import urllib.request
from typing import Any

from dotenv import load_dotenv

from agentflow import config, llm, trace
from agentflow.graph import build
from agentflow.report import build_report

DEFAULT_TASK = (
    "Write a Python function roman_to_int(s) that converts a Roman numeral string to an integer. "
    "Handle subtractive pairs (IV, IX, XL, XC, CD, CM) and return 0 for an empty string."
)
RECURSION_LIMIT = 60
OLLAMA_PROBE_TIMEOUT_S = 3
COMPARE_SETUPS = [
    ("A: shared session", "planner+reviewer,coder", ""),
    ("B: split, stateless", "planner,coder,reviewer", "coder,reviewer"),
]


def maybe_enable_phoenix() -> None:
    """Optional: also send traces to Arize Phoenix when PHOENIX=1."""
    if not config.env_bool("PHOENIX", False):
        return
    from phoenix.otel import register

    register(project_name="agentflow-lab", auto_instrument=True, verbose=False)
    print("Phoenix tracing on → http://localhost:6006")


def check_busy() -> None:
    """Refuse to start while another heavy LLM job runs (one-job-at-a-time rule for small machines).

    BUSY_PATTERN is a regex matched with `pgrep -f` against processes that already load a local model,
    e.g. an eval harness or an API server. IGNORE_BUSY=1 skips the check.
    """
    pattern = config.env("BUSY_PATTERN", "")
    if not pattern or config.env_bool("IGNORE_BUSY", False):
        return
    busy = subprocess.run(["pgrep", "-fl", pattern], capture_output=True, text=True, check=False).stdout.strip()
    if busy:
        sys.exit(f"Another LLM job is running (BUSY_PATTERN matched):\n{busy}\nWait for it, or set IGNORE_BUSY=1.")


def check_ollama() -> None:
    """Exit with a clear message when a role needs Ollama and it is unreachable or busy."""
    if not any(config.model_spec(r).startswith("ollama:") for r in config.ROLES):
        return
    check_busy()
    url = config.env("OLLAMA_BASE_URL", "http://localhost:11434")
    try:
        urllib.request.urlopen(f"{url}/api/tags", timeout=OLLAMA_PROBE_TIMEOUT_S).close()
    except OSError:
        sys.exit(f"Cannot reach Ollama at {url}. Open the Ollama app or run `ollama serve`, then try again.")


def _roles() -> dict[str, dict[str, Any]]:
    return {
        r: {
            "model": config.model_spec(r),
            "effort": config.effort(r) if config.model_spec(r).startswith("claude-cli:") else None,
            "session": config.session_of(r),
            "stateless": config.is_stateless(r),
        }
        for r in config.ROLES
    }


def run_once(task: str, base_dir: str = "runs") -> dict[str, Any]:
    """Run the graph once on a task and return token usage, outcome and the report path."""
    check_ollama()
    llm.reset()
    tr = trace.start_run(task, base_dir=base_dir, roles=_roles(), max_iter=config.max_iter())
    app = build()
    final = app.invoke({"task": task}, {"recursion_limit": RECURSION_LIMIT})
    trace.emit("run_end", outcome=final.get("outcome"), iterations=final.get("iteration"), usage=llm.usage_by_role)
    report = build_report(tr.dir, app.get_graph().draw_mermaid(), dict(llm.usage_by_role))
    return {"usage": dict(llm.usage_by_role), "outcome": final.get("outcome"), "report": report}


def _print_run(result: dict[str, Any]) -> None:
    print("\nTokens per role:")
    for role, u in result["usage"].items():
        print(f"  {role:<9} calls {u['calls']}  in {u['in']:>7,}  out {u['out']:>6,}  cache {u['cache_read']:>7,}")
    print(f"\nOutcome: {result['outcome']}   Report: {result['report'].resolve()}")


def _print_comparison(results: dict[str, dict[str, Any]]) -> None:
    print("\n=== Token comparison (in / out) ===")
    print(f"  {'':<20} {'planner':>16} {'coder':>16} {'reviewer':>16} {'TOTAL':>16}  outcome")
    for label, r in results.items():
        cells, ti, to = [], 0, 0
        for role in config.ROLES:
            u = r["usage"].get(role, {"in": 0, "out": 0})
            cells.append(f"{u['in']:>8,}/{u['out']:<7,}")
            ti, to = ti + u["in"], to + u["out"]
        print(f"  {label:<20} {' '.join(cells)} {ti:>8,}/{to:<7,}  {r['outcome']}")


def main(argv: list[str] | None = None) -> None:
    """Command-line entry point."""
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("task", nargs="?", default=DEFAULT_TASK)
    ap.add_argument("--compare", action="store_true", help="compare a shared planner+reviewer session with split sessions")
    args = ap.parse_args(argv)
    maybe_enable_phoenix()
    if not args.compare:
        _print_run(run_once(args.task))
        return
    results = {}
    for label, sessions, stateless in COMPARE_SETUPS:
        os.environ["SESSIONS"] = sessions
        os.environ["STATELESS"] = stateless
        results[label] = run_once(args.task)
    _print_comparison(results)


if __name__ == "__main__":
    main()
