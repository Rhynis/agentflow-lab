"""A fake Claude Code session socket and small helpers for the socket-bridge tests (fixtures: conftest.py).

No test connects to a real Claude Code socket: every card points into a folder made for the test, and
conftest.py removes the developer's own socket variables.
"""

import importlib.util
import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from agentflow import inbox, session_card

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
ADDRESS = "proj/implementer"


def load(name, alias=None):
    spec = importlib.util.spec_from_file_location(alias or name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeSession:
    """A listening Unix socket laid out like Claude Code's: <base>/cc-socks/<pid>.sock, 0600 in 0700."""

    def __init__(self, base, pid, folder="cc-socks", name=None):
        self.dir = base / folder
        self.dir.mkdir(mode=0o700, exist_ok=True)
        self.dir.chmod(0o700)
        self.path = self.dir / (name or f"{pid}.sock")
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(self.path))
        self.path.chmod(0o600)
        self.server.listen(64)
        self.server.settimeout(0.05)
        self.received = []
        self.idle = 0  # accept() timeouts: two more of them mean every queued connection has been read
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn, _ = self.server.accept()
            except OSError:
                self.idle += 1
                continue
            with conn:
                conn.settimeout(5)
                data = b""
                while chunk := conn.recv(65536):
                    data += chunk
                if data:
                    self.received.append(data)

    def messages(self):
        """Every line received so far, parsed."""
        target = self.idle + 2
        while self.idle < target and self._thread.is_alive():
            time.sleep(0.01)
        return [json.loads(line) for data in self.received for line in data.decode().splitlines()]

    def close(self):
        self._stop.set()
        self._thread.join(timeout=10)
        self.server.close()


def allow(*addresses):
    """Write the local list of claude.ai chat addresses (AGENTFLOW_HOME/claude_ai.json)."""
    inbox.ensure_dir(inbox.home())
    (inbox.home() / "claude_ai.json").write_text(json.dumps({"addresses": list(addresses)}))


def dead_pid():
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def card(sid, path, address=ADDRESS, ago=0.0, **fields):
    session_card.update(sid, socket=str(path), inbox_address=address, now=time.time() - ago, **fields)


def pending(address=ADDRESS):
    return inbox.counts(address)["pending"]


def claims(address=ADDRESS):
    return list(inbox.inbox_dir(address).glob("*.claim.*"))
