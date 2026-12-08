"""Run model-written Python in a separate process with a timeout.

This is NOT a security sandbox: the code runs with your user's permissions.
Use it for small, self-contained tasks, or run the lab inside a container.
"""

import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

TIMEOUT_S = 15
MAX_OUTPUT = 4000


def run_python(code: str) -> dict[str, Any]:
    """Run a script and return ok, returncode, stdout and stderr (tails only)."""
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "solution.py"
        script.write_text(code, encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(script)], cwd=tmp, capture_output=True, text=True, timeout=TIMEOUT_S, check=False
            )
            return {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "stdout": proc.stdout[-MAX_OUTPUT:],
                "stderr": proc.stderr[-MAX_OUTPUT:],
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "returncode": None, "stdout": "", "stderr": f"Timed out after {TIMEOUT_S}s"}
