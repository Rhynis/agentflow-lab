"""Headless (`claude -p`) sessions and job roles: who may receive mail sent to project/role (docs/INBOX.md).

scripts/dispatch.py gives each job AGENTFLOW_ROLE=job-<hand-off name> and AGENTFLOW_HEADLESS=1, and the card
hook records the flag. The flag is there from the job's first hook, and stays true when something else sets the
role. A `claude -p` session started by hand has no flag; it is recognised by the `entrypoint` in its transcript
(surface "sdk"), which is known once the transcript has a row.

Stdlib only, Python 3.9+: hooks import it under macOS's /usr/bin/python3.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentflow import inbox, session_card

ENV = "AGENTFLOW_HEADLESS"
JOB_PREFIX = "job-"


def job_role(handoff_stem: str) -> str:
    """Return the role of the job that follows a hand-off, safe to use as a folder name."""
    return JOB_PREFIX + inbox._segment(handoff_stem)[: 100 - len(JOB_PREFIX)]


def job_env(role: str) -> dict[str, str]:
    """Return the variables dispatch.py sets for a job."""
    return {"AGENTFLOW_ROLE": role, ENV: "1"}


def flagged(env: Mapping[str, str]) -> bool:
    """Tell whether an environment belongs to a session dispatch.py started."""
    return env.get(ENV) == "1"


def is_headless(card: Mapping[str, Any]) -> bool:
    """Tell whether a card's session is headless: flagged, or "sdk" on the card or else in its transcript."""
    if card.get("headless"):
        return True
    surface = card.get("surface")
    if not surface and card.get("transcript_path"):
        surface = session_card.transcript_facts(str(card["transcript_path"])).get("surface")
    return surface == "sdk"


def is_job_role(role: Any) -> bool:
    """Tell whether a role is one dispatch.py gives to a job."""
    return str(role or "").startswith(JOB_PREFIX)


def takes_role_mail(address: str, headless: bool) -> bool:
    """Tell whether a session may receive mail sent to a role address: a headless one only at a job role."""
    return not headless or is_job_role(address.partition("/")[2])
