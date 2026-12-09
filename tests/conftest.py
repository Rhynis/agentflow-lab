import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Isolate every test run from the developer's machine.
_tmp = Path(tempfile.mkdtemp(prefix="agentflow-test-"))
os.environ["AGENTFLOW_FLOW"] = str(_tmp / "flow.json")
os.environ["AGENTFLOW_NO_WATCH"] = "1"
os.environ["DEFAULT_MODEL"] = "fake:demo"
os.environ["CLAUDE_PROJECTS_DIR"] = str(_tmp / "claude")
os.environ["CODEX_SESSIONS_DIR"] = str(_tmp / "codex")
os.environ["AGENTFLOW_SIM_DIR"] = str(_tmp / "sim")
for k in ("PLANNER_MODEL", "CODER_MODEL", "REVIEWER_MODEL", "BUSY_PATTERN"):
    os.environ.pop(k, None)


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """In CI a skipped test is a failure: a skip that shows green tested nothing (foundation Part E)."""
    skipped = terminalreporter.stats.get("skipped", [])
    if os.getenv("CI") and skipped:
        terminalreporter.write_line(f"no-skip guard: {len(skipped)} test(s) skipped in CI", red=True)
        terminalreporter._session.exitstatus = 1
