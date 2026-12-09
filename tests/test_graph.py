import os

import pytest

from agentflow import flow, llm, trace
from agentflow.graph import build


def run(tmp_path, flow_override=None, stateless=""):
    os.environ["STATELESS"] = stateless
    llm.reset()
    trace.start_run("roman", base_dir=str(tmp_path))
    out = build(flow.validate(flow_override or {})).invoke({"task": "roman"}, {"recursion_limit": 60})
    return out, {k: dict(v) for k, v in llm.usage_by_role.items()}


def test_default_flow_walks_every_branch(tmp_path):
    out, usage = run(tmp_path)
    assert out["outcome"] == "approved"
    assert out["iteration"] == 3  # fail -> fixed -> reviewer asks for a test -> approved
    assert usage["reviewer"]["calls"] == 2  # the failing attempt never reached the reviewer
    events = [line for line in (next(tmp_path.iterdir()) / "trace.jsonl").read_text().splitlines()]
    assert any('"reason_key": "fail_retry"' in e for e in events)


@pytest.mark.parametrize(
    "override,outcome",
    [
        ({"gate.fail": "planner", "reviewer.revise": "planner"}, "approved"),
        ({"gate.pass": "end"}, "approved"),
        ({"start": "coder"}, "approved"),
    ],
)
def test_alternative_flows_terminate(tmp_path, override, outcome):
    out, _ = run(tmp_path, override)
    assert out["outcome"] == outcome


def test_stateless_sessions_send_fewer_tokens(tmp_path):
    _, shared = run(tmp_path / "a")
    _, lean = run(tmp_path / "b", stateless="coder,reviewer")
    assert lean["coder"]["in"] < shared["coder"]["in"]
    assert lean["reviewer"]["in"] < shared["reviewer"]["in"]
