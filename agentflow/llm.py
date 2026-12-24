"""One function to call a model: call(role, prompt).

It does three things:
1. Picks provider, model and effort for the role.
2. Keeps "sessions": roles that share a session see each other's history.
   This is where tokens grow: every call re-sends the earlier turns.
3. Emits an llm_call trace event (prompt, reply, reasoning, tokens, duration).
"""

import json
import subprocess
import time
from dataclasses import dataclass
from typing import Any

from . import config, trace

SYSTEM = (
    "You are part of a small software team with three roles: planner, coder, reviewer. "
    "Each message tells you which role you are playing right now. Be concise. "
    "Write code and code comments in English."
)
CLI_TIMEOUT_S = 900
ANTHROPIC_MAX_TOKENS = 4096
CHARS_PER_TOKEN = 4  # rough estimate used by the fake provider only
ERROR_TAIL = 800

Message = dict[str, str]
_histories: dict[str, list[Message]] = {}  # session -> turns, for ollama / anthropic / fake
_cli_sessions: dict[str, str] = {}  # session -> Claude Code session id, for claude-cli
_llm_cache: dict[str, Any] = {}
usage_by_role: dict[str, dict[str, int]] = {}  # token totals per role for the current run


@dataclass
class Reply:
    """What a provider returns for one call."""

    text: str
    reasoning: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    cache_read: int = 0
    cost_usd: float | None = None
    cli_session: str | None = None


def reset() -> None:
    """Forget all sessions and token totals (call at the start of a run)."""
    _histories.clear()
    _cli_sessions.clear()
    usage_by_role.clear()


def _add_usage(role: str, r: Reply) -> None:
    u = usage_by_role.setdefault(role, {"calls": 0, "in": 0, "out": 0, "cache_read": 0})
    u["calls"] += 1
    u["in"] += r.tokens_in
    u["out"] += r.tokens_out
    u["cache_read"] += r.cache_read


# ---------------------------------------------------------------- providers
def _langchain_llm(role: str, provider: str, name: str) -> Any:
    key = f"{provider}:{name}:{role}"
    if key in _llm_cache:
        return _llm_cache[key]
    if provider == "ollama":
        from langchain_ollama import ChatOllama

        llm: Any = ChatOllama(
            model=name,
            base_url=config.env("OLLAMA_BASE_URL", "http://localhost:11434"),
            temperature=float(config.env("TEMPERATURE", "0.2")),
            num_ctx=int(config.env("OLLAMA_NUM_CTX", "8192")),
            # True keeps a reasoning model's thinking in the trace; False is much faster on small machines.
            reasoning=config.env_bool("THINK", False),
        )
    else:
        from langchain_anthropic import ChatAnthropic

        llm = ChatAnthropic(model_name=name, temperature=0.2, max_tokens_to_sample=ANTHROPIC_MAX_TOKENS, timeout=None, stop=None)
    _llm_cache[key] = llm
    return llm


def _call_langchain(role: str, provider: str, name: str, history: list[Message]) -> Reply:
    from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

    msgs: list[BaseMessage] = [SystemMessage(SYSTEM)]
    msgs += [HumanMessage(m["content"]) if m["role"] == "user" else AIMessage(m["content"]) for m in history]
    resp = _langchain_llm(role, provider, name).invoke(msgs)
    usage = resp.usage_metadata or {}
    return Reply(
        text=str(resp.content),
        reasoning=resp.additional_kwargs.get("reasoning_content"),
        tokens_in=usage.get("input_tokens") or 0,
        tokens_out=usage.get("output_tokens") or 0,
    )


def _cli_error(proc: subprocess.CompletedProcess[str]) -> str:
    msg = proc.stderr.strip()[-ERROR_TAIL:]
    try:
        return str(json.loads(proc.stdout).get("result") or msg or "unknown error")
    except (json.JSONDecodeError, AttributeError):
        return msg or proc.stdout.strip()[-ERROR_TAIL:] or "unknown error"


def _call_claude_cli(role: str, name: str, session: str, prompt: str) -> Reply:
    """Run Claude Code headless; --resume turns a shared session into a real shared session."""
    from .claude_bin import find_claude

    cmd = [
        find_claude(),
        "-p",
        "--output-format",
        "json",
        "--model",
        name,
        "--effort",
        config.effort(role),
        "--tools",
        "",
    ]  # text answers only: the lab runs the code itself
    cmd += ["--resume", _cli_sessions[session]] if session in _cli_sessions else ["--system-prompt", SYSTEM]
    proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=CLI_TIMEOUT_S, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"claude CLI failed: {_cli_error(proc)} (try `claude login` in a terminal)")
    data = json.loads(proc.stdout)
    if data.get("is_error"):
        raise RuntimeError(f"claude CLI returned an error: {data.get('result')} (try `claude login`)")
    _cli_sessions[session] = data.get("session_id", _cli_sessions.get(session, ""))
    u = data.get("usage", {})
    thinking = (u.get("output_tokens_details") or {}).get("thinking_tokens")
    return Reply(
        text=data.get("result", ""),
        reasoning=f"(the CLI does not return thinking text; thinking tokens: {thinking})" if thinking else None,
        tokens_in=(u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0),
        tokens_out=u.get("output_tokens") or 0,
        cache_read=u.get("cache_read_input_tokens") or 0,
        cost_usd=data.get("total_cost_usd"),
        cli_session=data.get("session_id"),
    )


def _call_fake(role: str, history: list[Message]) -> Reply:
    from .fake import respond

    text = respond(role, history)
    tin = (len(SYSTEM) + sum(len(m["content"]) for m in history)) // CHARS_PER_TOKEN
    return Reply(text=text, tokens_in=tin, tokens_out=len(text) // CHARS_PER_TOKEN)


def _dispatch(role: str, spec: str, session: str, prompt: str, history: list[Message]) -> Reply:
    provider, _, name = spec.partition(":")
    if provider in ("ollama", "anthropic"):
        return _call_langchain(role, provider, name, history)
    if provider == "claude-cli":
        return _call_claude_cli(role, name, session, prompt)
    if provider == "fake":
        return _call_fake(role, history)
    raise ValueError(f"Unsupported provider: {spec!r}")


# ---------------------------------------------------------------- public API
def call(role: str, prompt: str) -> str:
    """Send a prompt as a role, keep the session history, trace the call, and return the reply text."""
    spec = config.model_spec(role)
    session = config.session_of(role)
    if config.is_stateless(role):
        _histories.pop(session, None)
        _cli_sessions.pop(session, None)
    history = _histories.setdefault(session, [])
    history.append({"role": "user", "content": prompt})

    start = time.perf_counter()
    reply = _dispatch(role, spec, session, prompt, history)
    history.append({"role": "assistant", "content": reply.text})

    _add_usage(role, reply)
    trace.emit(
        "llm_call",
        model=spec,
        effort=config.effort(role) if spec.startswith("claude-cli:") else None,
        session=session,
        history_messages=len(history) - 2,  # earlier messages sent along with this call
        duration_s=round(time.perf_counter() - start, 2),
        tokens_in=reply.tokens_in,
        tokens_out=reply.tokens_out,
        cache_read=reply.cache_read,
        cost_usd=reply.cost_usd,
        cli_session=reply.cli_session,  # its transcript is a watched session too: do not add the cost twice
        prompt=prompt,
        reasoning=reply.reasoning,
        response=reply.text,
    )
    return reply.text
