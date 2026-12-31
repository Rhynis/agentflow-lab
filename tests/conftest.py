import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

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
os.environ["AGENTFLOW_HOME"] = str(_tmp / "agentflow-home")  # agent inbox and history archive: never ~/.agentflow
os.environ["AGENTFLOW_PRIVATE_HOME"] = str(_tmp / "agentflow-private")  # dispatch requests: never the owner's policy
os.environ["CLAUDE_SETTINGS_FILE"] = str(_tmp / "claude-settings.json")  # retention note: never ~/.claude/settings.json
os.environ["AGENTFLOW_MANAGED_SETTINGS_DIR"] = str(_tmp / "managed")  # nor this machine's managed settings
os.environ["AGENTFLOW_DESKTOP_CONFIG"] = str(_tmp / "claude_desktop_config.json")  # never Claude Desktop's own
for k in (
    "PLANNER_MODEL",
    "CODER_MODEL",
    "REVIEWER_MODEL",
    "BUSY_PATTERN",
    "AGENTFLOW_ROLE",
    "AGENTFLOW_HEADLESS",  # set by dispatch.py for its jobs, which run this suite
    "AGENTFLOW_FROM",
    "AGENTFLOW_INBOX_ACTIVE",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_PROJECT_DIR",  # set by Claude Code for hooks; tests must not inherit the developer's
    "CLAUDE_EFFORT",
    "CLAUDE_CODE_MESSAGING_SOCKET",  # the socket bridge: tests only ever see the fake sockets they make
    "CLAUDE_CODE_TMPDIR",
    "XDG_RUNTIME_DIR",
):
    os.environ.pop(k, None)


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """In CI a skipped test is a failure: a skip that shows green tested nothing (foundation Part E)."""
    skipped = terminalreporter.stats.get("skipped", [])
    if os.getenv("CI") and skipped:
        terminalreporter.write_line(f"no-skip guard: {len(skipped)} test(s) skipped in CI", red=True)
        terminalreporter._session.exitstatus = 1


@pytest.fixture
def af_home(tmp_path, monkeypatch):
    """A fresh AGENTFLOW_HOME for one test (agent inbox)."""
    home = tmp_path / "af"
    monkeypatch.setenv("AGENTFLOW_HOME", str(home))
    return home


@pytest.fixture
def socket_base(monkeypatch):
    """A folder that stands for CLAUDE_CODE_TMPDIR, for fake session sockets (tests/bridge_fakes.py).

    From tempfile, not tmp_path: a tmp_path on macOS is longer than the ~104 bytes a Unix socket path may have.
    """
    folder = Path(tempfile.mkdtemp(prefix="afb"))
    monkeypatch.setenv("CLAUDE_CODE_TMPDIR", str(folder))
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture
def listen(socket_base):
    """Start fake session sockets; all are closed after the test."""
    from bridge_fakes import FakeSession

    started = []

    def start(pid=None, **kwargs):
        started.append(FakeSession(socket_base, pid or os.getpid(), **kwargs))
        return started[-1]

    yield start
    for session in started:
        session.close()


@pytest.fixture
def other_pid():
    """A second live process, so two sockets can carry different live pids."""
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    yield proc.pid
    proc.kill()
    proc.wait()


@pytest.fixture
def git_repo(tmp_path):
    """A git repository named 'proj' with one commit and a worktree in proj/.worktrees/i37."""
    repo = tmp_path / "proj"
    repo.mkdir()
    git = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", "-c", "init.defaultBranch=main"]
    subprocess.run([*git, "init", "-q"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "init"], cwd=repo, check=True)
    subprocess.run([*git, "worktree", "add", "-q", ".worktrees/i37", "-b", "feat-x"], cwd=repo, check=True)
    return repo
