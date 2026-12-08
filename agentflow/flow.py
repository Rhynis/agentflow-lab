"""The lab's flow, stored in flow.json. The dashboard edits it when you drag an arrow head.

Only branches that make sense can be retargeted, so every flow still runs and still stops:
  start           : planner | coder           (skip planning)
  gate.pass       : reviewer | end            (skip review once tests pass)
  gate.fail       : coder | planner           (on failing tests: fix the code, or re-plan)
  reviewer.revise : coder | planner
Fixed: planner→coder, coder→gate, reviewer.approve→end.
MAX_ITER still caps coder attempts, so no flow can loop forever.
"""

import json
import os
from pathlib import Path

Flow = dict[str, str]

FLOW_PATH = Path(os.getenv("AGENTFLOW_FLOW", Path(__file__).resolve().parent.parent / "flow.json"))

DEFAULT_FLOW = {
    "start": "planner",
    "planner.next": "coder",
    "coder.next": "gate",
    "gate.pass": "reviewer",
    "gate.fail": "coder",
    "reviewer.approve": "end",
    "reviewer.revise": "coder",
}

CHOICES = {
    "start": ["planner", "coder"],
    "planner.next": ["coder"],
    "coder.next": ["gate"],
    "gate.pass": ["reviewer", "end"],
    "gate.fail": ["coder", "planner"],
    "reviewer.approve": ["end"],
    "reviewer.revise": ["coder", "planner"],
}


def load() -> Flow:
    """Return the saved flow, ignoring any invalid entry."""
    flow = dict(DEFAULT_FLOW)
    if FLOW_PATH.exists():
        try:
            for k, v in json.loads(FLOW_PATH.read_text()).items():
                if k in CHOICES and v in CHOICES[k]:
                    flow[k] = v
        except (json.JSONDecodeError, OSError):
            pass
    return flow


def validate(flow: Flow) -> Flow:
    """Merge a partial flow over the defaults; raise ValueError on an unknown branch or target."""
    out = dict(DEFAULT_FLOW)
    for k, v in flow.items():
        if k not in CHOICES:
            raise ValueError(f"unknown branch: {k}")
        if v not in CHOICES[k]:
            raise ValueError(f"{k} cannot point to {v} (allowed: {', '.join(CHOICES[k])})")
        out[k] = v
    return out


def save(flow: Flow) -> Flow:
    """Validate and persist a flow."""
    flow = validate(flow)
    FLOW_PATH.write_text(json.dumps(flow, indent=2) + "\n")
    return flow


def reset() -> Flow:
    """Delete the saved flow and return the default one."""
    FLOW_PATH.unlink(missing_ok=True)
    return dict(DEFAULT_FLOW)
