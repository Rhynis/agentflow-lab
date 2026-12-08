# 1. A local-only Python stack: LangGraph, FastAPI, Server-Sent Events

- Status: accepted
- Date: 2026-12-08

## Context
The tool watches AI coding agents on one developer machine (a 16 GB Mac mini running
Ollama and other repos). It must show a live flow, read local transcript files, and
start local processes. It holds no user accounts and no data worth a server.

## Decision
- Python 3.11+ for everything that runs, because the agent libraries and the owner's
  other projects are Python.
- LangGraph for the lab loop: the planner → coder → gate → reviewer graph with
  conditional edges is exactly its model, and an edge can be rewired from data (`flow.json`).
- FastAPI + Server-Sent Events for the dashboard: one-way live updates need no
  WebSocket protocol, reconnect for free in the browser, and are plain HTTP.
- Bind to 127.0.0.1 only. No database: each run is a `trace.jsonl` plus an HTML report under `runs/`; sessions live in memory.

## Consequences
- No deployment story, on purpose. Anything multi-user needs a new ADR (auth first).
- The server must defend against a malicious web page in the same browser (DNS
  rebinding, cross-site POST): see 0004.
