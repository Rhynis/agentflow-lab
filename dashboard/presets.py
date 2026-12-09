"""Lab presets offered in the dashboard: a label per UI language and the environment they set."""

PRESETS: dict[str, dict[str, dict[str, str]]] = {
    "demo": {
        "label": {"vi": "Demo (model giả, không tốn gì)", "en": "Demo (scripted model, free)"},
        "env": {"DEFAULT_MODEL": "fake:demo", "SESSIONS": "planner+reviewer,coder", "STATELESS": ""},
    },
    "local": {
        "label": {"vi": "Local qwen3:8b (Ollama)", "en": "Local qwen3:8b (Ollama)"},
        "env": {
            "DEFAULT_MODEL": "ollama:qwen3:8b",
            "THINK": "false",
            "SESSIONS": "planner,coder,reviewer",
            "STATELESS": "coder,reviewer",
        },
    },
    "shared": {
        "label": {
            "vi": "Opus xhigh, planner + reviewer chung phiên, coder Sonnet",
            "en": "Opus xhigh, shared planner + reviewer session, Sonnet coder",
        },
        "env": {
            "PLANNER_MODEL": "claude-cli:opus",
            "PLANNER_EFFORT": "xhigh",
            "REVIEWER_MODEL": "claude-cli:opus",
            "REVIEWER_EFFORT": "xhigh",
            "CODER_MODEL": "claude-cli:sonnet",
            "CODER_EFFORT": "high",
            "SESSIONS": "planner+reviewer,coder",
            "STATELESS": "",
        },
    },
    "lean": {
        "label": {
            "vi": "Opus high planner, Sonnet reviewer, tách phiên",
            "en": "Opus high planner, Sonnet reviewer, split sessions",
        },
        "env": {
            "PLANNER_MODEL": "claude-cli:opus",
            "PLANNER_EFFORT": "high",
            "REVIEWER_MODEL": "claude-cli:sonnet",
            "REVIEWER_EFFORT": "high",
            "CODER_MODEL": "claude-cli:sonnet",
            "CODER_EFFORT": "high",
            "SESSIONS": "planner,coder,reviewer",
            "STATELESS": "coder,reviewer",
        },
    },
}
ROLE_KEYS = [f"{r}_{k}" for r in ("PLANNER", "CODER", "REVIEWER") for k in ("MODEL", "EFFORT")]
