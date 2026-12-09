import pytest

from agentflow import flow


def test_defaults_and_roundtrip():
    flow.reset()
    assert flow.load() == flow.DEFAULT_FLOW
    saved = flow.save({"gate.fail": "planner"})
    assert saved["gate.fail"] == "planner"
    assert flow.load()["gate.fail"] == "planner"
    flow.reset()


@pytest.mark.parametrize("change", [{"gate.pass": "planner"}, {"coder.next": "reviewer"}, {"nope": "coder"}])
def test_rejects_invalid_branches(change):
    with pytest.raises(ValueError):
        flow.validate(change)
