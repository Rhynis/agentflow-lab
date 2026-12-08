"""Per-role configuration, read from environment variables (see .env.example).

Model:   <ROLE>_MODEL = "<provider>:<model>"
  ollama:qwen3:8b            local model through Ollama, free
  claude-cli:sonnet          runs `claude -p`; uses your Claude Pro/Max plan, no API key needed
  anthropic:<model-id>       Anthropic API through LangChain, needs ANTHROPIC_API_KEY
  fake:demo                  scripted answers, to watch the flow without spending tokens
Effort:  <ROLE>_EFFORT = low | medium | high | xhigh | max   (claude-cli only)

Sessions: SESSIONS lists which roles share one conversation history.
  "planner+reviewer,coder"   planner and reviewer share a session
  "planner,coder,reviewer"   every role has its own session
STATELESS: roles that start a brand-new session on every call, e.g. "coder,reviewer".
"""

import os

ROLES = ("planner", "coder", "reviewer")
DEFAULT_MODEL = "ollama:qwen3:8b"
DEFAULT_SESSIONS = "planner+reviewer,coder"
DEFAULT_EFFORT = "high"
DEFAULT_MAX_ITER = 3


def env(name: str, default: str) -> str:
    """Return an environment variable, stripped, or a default."""
    return os.getenv(name, default).strip()


def env_bool(name: str, default: bool) -> bool:
    """Return an environment variable read as a boolean (1/true/yes/on)."""
    return env(name, str(default)).lower() in ("1", "true", "yes", "on")


def model_spec(role: str) -> str:
    """Return the "<provider>:<model>" string configured for a role."""
    return env(f"{role.upper()}_MODEL", env("DEFAULT_MODEL", DEFAULT_MODEL))


def effort(role: str) -> str:
    """Return the reasoning effort configured for a role (claude-cli only)."""
    return env(f"{role.upper()}_EFFORT", DEFAULT_EFFORT)


def session_of(role: str) -> str:
    """Return the name of the session a role belongs to; the same name means a shared history."""
    for group in env("SESSIONS", DEFAULT_SESSIONS).split(","):
        members = [m.strip() for m in group.split("+")]
        if role in members:
            return "+".join(members)
    return role


def is_stateless(role: str) -> bool:
    """Return True when a role sends only the current prompt, never earlier turns."""
    return role in [r.strip() for r in env("STATELESS", "").split(",") if r.strip()]


def max_iter() -> int:
    """Return how many coder attempts a run may take before giving up."""
    return int(env("MAX_ITER", str(DEFAULT_MAX_ITER)))
