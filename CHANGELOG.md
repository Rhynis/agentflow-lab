# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/). The version lives only in `pyproject.toml`.

## [Unreleased]

### Added
- Repository bootstrap: workflow, issue and PR templates, CI gates (format, lint, strict
  type-check, tests with an 80% coverage floor and a no-skip guard, dependency audit,
  secret scan), Dependabot, ADR 0001.
- Agent lab: a LangGraph planner → coder → test gate → reviewer loop with per-role models
  (Ollama, Claude Code CLI, Anthropic API, a scripted fake), shared or separate sessions per
  role, token accounting, an editable flow (`flow.json`), and `run.py` with `--compare`.
- Session board backend: tails Claude Code and Codex transcripts (sub-agents nested, usage
  de-duplicated), keeps per-session activity, exports a session as Markdown. ADR 0003.
- Dashboard on 127.0.0.1:4317: the lab flow and every session live over Server-Sent Events,
  follow mode, flow editing by dragging edges, Vietnamese and English UI, Host/Origin checks
  and security headers. ADRs 0002 and 0004.
- `scripts/dispatch.py` (headless implementer with allow and deny lists, background mode,
  status, resume), `scripts/install_hooks.py` (optional permission notifications),
  `scripts/simulate_sessions.py` (demo sessions), full README. ADR 0005.
