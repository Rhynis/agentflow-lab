"""Request bodies, validated server-side with length limits (build foundation C3)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_TASK = 4000
MAX_PATH = 4096
MAX_ID = 200
MAX_MESSAGE = 2000
MAX_UNIX_TIME = 1e11  # year 5138: beyond it (and "inf") a time cannot be turned into a date


class RunRequest(BaseModel):
    """Start a lab run."""

    task: str = Field(default="", max_length=MAX_TASK)
    preset: Literal["demo", "local", "shared", "lean"] = "demo"


class FlowRequest(BaseModel):
    """Replace the lab flow; values are checked against agentflow.flow.CHOICES."""

    flow: dict[str, str] = Field(default_factory=dict, max_length=20)


class DispatchEvent(BaseModel):
    """Sent by scripts/dispatch.py when a headless implementer starts or ends."""

    phase: Literal["start", "end"]
    parent_cwd: str = Field(max_length=MAX_PATH)
    child_session_id: str = Field(min_length=1, max_length=MAX_ID)
    label: str = Field(default="handoff", max_length=MAX_ID)
    is_error: bool | None = None


class HookEvent(BaseModel):
    """A Claude Code hook payload; only the fields the dashboard reads are declared."""

    model_config = ConfigDict(extra="ignore")
    hook_event_name: str = Field(max_length=MAX_ID)
    session_id: str = Field(default="", max_length=MAX_ID)
    message: str = Field(default="", max_length=MAX_MESSAGE)
