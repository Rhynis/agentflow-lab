"""Run pip-audit on the dev lock, ignoring only advisories the owner accepted until a date.

Accepted advisories live in pyproject.toml as `[[tool.agentflow.audit-ignore]]` entries with
`id`, `package`, `until` (YYYY-MM-DD), `reason` and `issue`. After `until` an entry stops being
ignored, so the audit fails again and the decision has to be made again.

Usage: python scripts/audit.py
"""

import subprocess
import sys
import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Ignore:
    """One accepted advisory."""

    id: str
    package: str
    until: date
    issue: str


def load_ignores(pyproject: Path) -> list[Ignore]:
    """Read the accepted advisories from pyproject.toml."""
    data = tomllib.loads(pyproject.read_text())
    entries = data.get("tool", {}).get("agentflow", {}).get("audit-ignore", [])
    return [Ignore(e["id"], e["package"], date.fromisoformat(e["until"]), str(e["issue"])) for e in entries]


def split(ignores: list[Ignore], today: date) -> tuple[list[Ignore], list[Ignore]]:
    """Return (still accepted, expired)."""
    active = [i for i in ignores if i.until >= today]
    return active, [i for i in ignores if i.until < today]


def command(active: list[Ignore], requirements: Path) -> list[str]:
    """Build the pip-audit command line."""
    flags = [flag for i in active for flag in ("--ignore-vuln", i.id)]
    return [sys.executable, "-m", "pip_audit", "-r", str(requirements), "--strict", *flags]


def main(argv: list[str] | None = None, today: date | None = None, pyproject: Path = ROOT / "pyproject.toml") -> int:
    """Run the audit with the advisories accepted in `pyproject` and return pip-audit's exit code."""
    del argv  # no options yet
    active, expired = split(load_ignores(pyproject), today or date.today())
    for i in active:
        print(f"audit: ignoring {i.id} ({i.package}) until {i.until}, see {i.issue}", file=sys.stderr)
    for i in expired:
        print(
            f"audit: the accepted risk for {i.id} ({i.package}) expired on {i.until}; decide again ({i.issue})", file=sys.stderr
        )
    return subprocess.run(command(active, ROOT / "requirements-dev.txt"), check=False).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
