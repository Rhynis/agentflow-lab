"""The LangGraph graph, built from flow.json (see agentflow/flow.py). Default flow.

        ┌─────────┐   ┌───────┐   ┌──────────────┐   ┌──────────┐
 task ─►│ planner │──►│ coder │──►│ gate (code)  │──►│ reviewer │──► approve ─► END
        └─────────┘   └───▲───┘   └──────┬───────┘   └────┬─────┘
                          │   test fail  │                │ revise
                          └──────────────┴────────────────┘

`gate` is a plain-code rule, not a model: code that does not pass its own tests goes
straight back without spending reviewer tokens. "Nobody reports done until it actually
runs", enforced by code instead of by another LLM.
"""

import json
import re
from collections.abc import Callable
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from . import config, llm, trace
from . import flow as flowcfg
from .prompts import PASS_MARKER, coder_prompt, planner_prompt, reviewer_prompt
from .sandbox import run_python

STDERR_FEEDBACK_CHARS = 1500
STDOUT_FEEDBACK_CHARS = 500
VERDICTS = ("approve", "revise")


class State(TypedDict, total=False):
    """The state passed between nodes."""

    task: str
    plan: str
    code: str
    exec_result: dict[str, Any]
    gate: str
    feedback: str
    verdict: str
    iteration: int
    outcome: str


# ---------------------------------------------------------------- parsing model output
def strip_think(text: str) -> str:
    """Remove <think>…</think> blocks some local models put in their answer."""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


def extract_code(text: str) -> str:
    """Return the longest fenced Python block, or the whole text when there is none."""
    text = strip_think(text)
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", text, flags=re.S)
    return max(blocks, key=len).strip() if blocks else text.strip()


def parse_verdict(text: str) -> tuple[str, str]:
    """Read the reviewer's JSON verdict; fall back to looking for the word "approve"."""
    text = strip_think(text)
    match = re.search(r"\{.*\}", text, flags=re.S)
    if match:
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            data = {}
        verdict = str(data.get("verdict", "")).lower()
        if verdict in VERDICTS:
            return verdict, str(data.get("feedback", ""))
    verdict = "approve" if re.search(r"\bapprove\b", text, re.I) else "revise"
    return verdict, text[:STDERR_FEEDBACK_CHARS]


# ---------------------------------------------------------------- nodes
@trace.traced_node("planner")
def planner(state: State) -> dict[str, Any]:
    """Write (or rewrite) the plan and acceptance checks."""
    prompt = planner_prompt(state["task"], state.get("plan"), state.get("feedback"))
    return {"plan": strip_think(llm.call("planner", prompt)), "iteration": state.get("iteration", 0)}


@trace.traced_node("coder")
def coder(state: State) -> dict[str, Any]:
    """Write the script, then run it for real."""
    attempt = state.get("iteration", 0) + 1
    code = extract_code(llm.call("coder", coder_prompt(dict(state), attempt, config.max_iter())))
    result = run_python(code)
    result["ok"] = result["ok"] and PASS_MARKER in result["stdout"]
    trace.emit("tool_call", tool="run_python", code=code, result=result)
    return {"code": code, "exec_result": result, "iteration": attempt}


@trace.traced_node("gate")
def gate(state: State) -> dict[str, Any]:
    """Plain-code rule, no model: on failure, the error output becomes the next step's feedback."""
    r = state["exec_result"]
    if r["ok"]:
        return {"gate": "pass"}
    feedback = (
        f"The script failed when run.\nstderr:\n{r['stderr'][-STDERR_FEEDBACK_CHARS:]}\n"
        f"stdout:\n{r['stdout'][-STDOUT_FEEDBACK_CHARS:]}"
    )
    return {"gate": "fail", "feedback": feedback}


@trace.traced_node("reviewer")
def reviewer(state: State) -> dict[str, Any]:
    """Review code that already passed its own tests."""
    verdict, feedback = parse_verdict(llm.call("reviewer", reviewer_prompt(dict(state))))
    return {"verdict": verdict, "feedback": feedback}


def finish(outcome: str) -> Callable[[State], dict[str, Any]]:
    """Build a terminal node that records the outcome."""

    def _node(state: State) -> dict[str, Any]:
        return {"outcome": outcome}

    _node.__name__ = f"finish_{outcome}"
    return _node


# ---------------------------------------------------------------- routers
def _decide(next_node: str, key: str, reason: str, **params: Any) -> str:
    """Trace a routing decision. key: reason code the dashboard translates; reason: English text."""
    token = trace.set_node("router")
    trace.emit("decision", next=next_node, reason=reason, reason_key=key, params=params)
    trace.reset_node(token)
    return next_node


def _target(name: str) -> str:
    return "done" if name == "end" else name


def _out_of_attempts(state: State, target: str) -> bool:
    return target in ("coder", "planner") and state.get("iteration", 0) >= config.max_iter()


def make_routers(flow: dict[str, str]) -> tuple[Callable[[State], str], Callable[[State], str]]:
    """Build the two conditional routers for a given flow."""
    limit = config.max_iter()

    def after_gate(state: State) -> str:
        if state["gate"] == "pass":
            tgt = _target(flow["gate.pass"])
            if tgt == "done":
                return _decide("done", "pass_skip_review", "tests passed → finish without review (per flow)")
            return _decide(tgt, "pass_to_review", "tests passed → send to reviewer")
        tgt = _target(flow["gate.fail"])
        if _out_of_attempts(state, tgt):
            return _decide("give_up", "fail_max", f"still failing after {limit} attempts", n=limit)
        return _decide(tgt, "fail_retry", f"tests failed → back to {tgt}, reviewer not called (saves tokens)", to=tgt)

    def after_reviewer(state: State) -> str:
        if state["verdict"] == "approve":
            return _decide("done", "approved", "reviewer approved")
        tgt = _target(flow["reviewer.revise"])
        if _out_of_attempts(state, tgt):
            return _decide("give_up", "revise_max", f"reviewer still wants changes after {limit} attempts", n=limit)
        return _decide(tgt, "revise", f"reviewer asked for changes → back to {tgt}", to=tgt)

    return after_gate, after_reviewer


# ---------------------------------------------------------------- build
def build(flow: dict[str, str] | None = None) -> Any:
    """Compile the graph for a flow (defaults to flow.json)."""
    flow = flow or flowcfg.load()
    after_gate, after_reviewer = make_routers(flow)

    g: Any = StateGraph(State)  # LangGraph's node generics do not accept decorated callables; checked by tests
    g.add_node("planner", planner)
    g.add_node("coder", coder)
    g.add_node("gate", gate)
    g.add_node("reviewer", reviewer)
    g.add_node("done", finish("approved"))
    g.add_node("give_up", finish("gave_up"))

    g.add_edge(START, flow["start"])
    g.add_edge("planner", "coder")
    g.add_edge("coder", "gate")
    targets = {"reviewer": "reviewer", "done": "done", "coder": "coder", "planner": "planner", "give_up": "give_up"}
    g.add_conditional_edges("gate", after_gate, targets)
    g.add_conditional_edges("reviewer", after_reviewer, targets)
    g.add_edge("done", END)
    g.add_edge("give_up", END)
    return g.compile()
