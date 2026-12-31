"""Live dashboard for the agentflow lab and every Claude Code / Codex session on this machine.

Run:  python -m dashboard.server        → http://127.0.0.1:4317

Event sources:
  1. The lab (planner / coder / gate / reviewer): trace.emit() pushes straight here.
  2. Claude Code and Codex sessions: transcripts are tailed (dashboard/sessions). Nothing to install.
  3. Optional hook: tells which Claude Code session is waiting for your permission.
  4. scripts/dispatch.py reports which planner handed a handoff to which headless implementer.
The browser receives everything over Server-Sent Events (/api/stream).
Binds to 127.0.0.1 only: transcripts contain your prompts and code.
"""

import asyncio
import json
import logging
import os
import re
import sqlite3
import threading
import traceback
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from agentflow import dispatch_requests, history, pricing, trace
from agentflow import flow as flowcfg

from .bus import EventBus
from .presets import PRESETS, ROLE_KEYS
from .schemas import MAX_ID, MAX_UNIX_TIME, DispatchEvent, FlowRequest, HookEvent, RunRequest
from .security import guard
from .sessions import SessionWatcher, retention, to_markdown

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"
RUNS = ROOT / "runs"
PING_S = 15
RECENT_RUNS = 30
ERROR_TRACE_CHARS = 2000
RUN_ID_RE = re.compile(r"[\w-]+")

load_dotenv(ROOT / ".env")
logger = logging.getLogger("agentflow.dashboard")
bus = EventBus()
watcher = SessionWatcher(bus.publish)
trace.add_listener(lambda e: bus.publish({"source": "lab", **e}))


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    bus.bind(asyncio.get_running_loop())
    if os.getenv("AGENTFLOW_NO_WATCH") != "1":
        _open_archive()
        watcher.start()
    yield


def _open_archive() -> None:
    """Attach the history archive; if it cannot be opened (or a newer version wrote it), the board still runs."""
    try:
        watcher.attach(history.Archive(history.db_path()))
    except (sqlite3.Error, OSError):
        logger.exception("history archive unavailable: sessions are not archived")


app = FastAPI(title="agentflow dashboard", lifespan=_lifespan, docs_url=None, redoc_url=None)
app.middleware("http")(guard)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _sse(obj: Any) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False, default=str)}\n\n"


@app.get("/api/stream")
async def stream(request: Request) -> StreamingResponse:
    """Send the current state, then every new event, as Server-Sent Events."""
    q = bus.subscribe()

    async def gen() -> AsyncIterator[str]:
        try:
            snap, lab = watcher.snapshot(), list(bus.lab_history)
            yield _sse(
                {
                    "kind": "hello",
                    "source": "server",
                    "replay": len(snap) + len(lab),
                    "flow": flowcfg.load(),
                    "pricing": pricing.price_info(),
                }
            )
            for s in snap:
                yield _sse({"source": "claude-code", "kind": "cc_update", "session": s, "activity": None})
            for e in lab:
                yield _sse(e)
            while not await request.is_disconnected():
                try:
                    yield _sse(await asyncio.wait_for(q.get(), timeout=PING_S))
                except TimeoutError:
                    yield ": ping\n\n"
        finally:
            bus.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


# ------------------------------------------------------------------ lab runs
_run_lock = threading.Lock()


def _run_in_thread(task: str, preset: str) -> None:
    import run as runner  # run.py in the project folder

    try:
        for k in ROLE_KEYS:  # clear role settings left by the previous preset
            os.environ.pop(k, None)
        os.environ.update(PRESETS[preset]["env"])
        runner.run_once(task, base_dir=str(RUNS))
    except BaseException as exc:  # noqa: BLE001 - includes sys.exit() from the pre-flight checks; reported to the UI
        msg = str(exc) if isinstance(exc, SystemExit) else f"{type(exc).__name__}: {exc}"
        logger.warning("lab run failed: %s", msg)
        bus.publish(
            {
                "source": "lab",
                "kind": "run_error",
                "node": "-",
                "error": msg,
                "trace": traceback.format_exc()[-ERROR_TRACE_CHARS:],
            }
        )
    finally:
        _run_lock.release()


@app.get("/api/presets")
def presets() -> dict[str, dict[str, str]]:
    """List lab presets with their labels."""
    return {k: v["label"] for k, v in PRESETS.items()}


@app.post("/api/run")
def start_run(body: RunRequest) -> dict[str, bool]:
    """Start a lab run in the background; one at a time."""
    import run as runner

    if not _run_lock.acquire(blocking=False):
        raise HTTPException(409, "A run is already in progress.")
    task = body.task.strip() or runner.DEFAULT_TASK
    threading.Thread(target=_run_in_thread, args=(task, body.preset), daemon=True).start()
    return {"ok": True}


_logged_bad_lines: set[tuple[Path, int]] = set()


def _read_trace(path: Path) -> list[dict[str, Any]]:
    """Parse a trace file, leaving out a last line that has no newline yet (still being written).

    Any other line that does not parse is skipped and logged the first time it is seen.
    """
    events = []
    # split on b"\n" only: the text of an event may contain other Unicode line separators
    for number, line in enumerate(path.read_bytes().split(b"\n")[:-1], start=1):
        try:
            events.append(json.loads(line.decode("utf-8")))
        except ValueError:
            if (path, number) not in _logged_bad_lines:
                _logged_bad_lines.add((path, number))
                logger.warning("skipped unparsable line %d of %s", number, path)
    return events


@app.get("/api/runs")
def list_runs() -> list[dict[str, Any]]:
    """List recent runs, newest first."""
    out = []
    for d in sorted(RUNS.glob("*/trace.jsonl"), reverse=True)[:RECENT_RUNS]:
        events = _read_trace(d)
        first = events[0] if events else {}
        last = events[-1] if events else {}
        out.append({"run_id": d.parent.name, "task": first.get("task", ""), "outcome": last.get("outcome")})
    return out


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> list[dict[str, Any]]:
    """Return every event of one run, for replay."""
    if not RUN_ID_RE.fullmatch(run_id):
        raise HTTPException(400, "Bad run id")
    p = RUNS / run_id / "trace.jsonl"
    if not p.exists():
        raise HTTPException(404, "No such run")
    return [{"source": "lab", **event} for event in _read_trace(p)]


# ------------------------------------------------------------------ flow
@app.get("/api/flow")
def get_flow() -> dict[str, Any]:
    """Return the current flow, the allowed targets per branch and the defaults."""
    return {"flow": flowcfg.load(), "choices": flowcfg.CHOICES, "default": flowcfg.DEFAULT_FLOW}


@app.put("/api/flow")
def put_flow(body: FlowRequest) -> dict[str, Any]:
    """Validate and save a new flow."""
    try:
        flow = flowcfg.save(body.flow)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    bus.publish({"source": "server", "kind": "flow", "flow": flow})
    return {"flow": flow}


@app.post("/api/flow/reset")
def reset_flow() -> dict[str, Any]:
    """Restore the default flow."""
    flow = flowcfg.reset()
    bus.publish({"source": "server", "kind": "flow", "flow": flow})
    return {"flow": flow}


# ------------------------------------------------------------------ sessions
@app.get("/api/sessions")
def sessions() -> list[dict[str, Any]]:
    """List every known session."""
    return watcher.snapshot()


@app.get("/api/sessions/{sid}")
def session_detail(sid: str) -> dict[str, Any]:
    """Return one session and its recent activity; for an archived one, what its transcript still has."""
    info, acts = watcher.detail(sid)
    if not info:
        raise HTTPException(404, "No such session")
    return {"session": info, "activity": acts}


@app.get("/api/sessions/{sid}/export.md")
def session_export(sid: str) -> PlainTextResponse:
    """Download one session's recent activity as Markdown."""
    info, acts = watcher.detail(sid)
    if not info:
        raise HTTPException(404, "No such session")
    name = re.sub(r"[^\w.-]+", "-", sid)[:60]
    return PlainTextResponse(
        to_markdown(info, acts),
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="session-{name}.md"'},
    )


# ------------------------------------------------------------------ history (docs/SESSIONS.md)
@app.get("/api/history")
def archived_sessions(
    since: float = Query(0, ge=0, le=MAX_UNIX_TIME), until: float | None = Query(None, ge=0, le=MAX_UNIX_TIME)
) -> list[dict[str, Any]]:
    """List the archived sessions that were active between two Unix times and are not live."""
    return watcher.archived(since, until)


@app.get("/api/history/daily")
def history_daily(
    since: float = Query(0, ge=0, le=MAX_UNIX_TIME),
    until: float | None = Query(None, ge=0, le=MAX_UNIX_TIME),
    project: str | None = Query(None, max_length=MAX_ID),
    model: str | None = Query(None, max_length=MAX_ID),
) -> dict[str, Any]:
    """Sessions, tokens and cost per day, from the archive."""
    return history.per_day(watcher.archive_path, since, until, project, model)


@app.get("/api/retention")
def claude_retention() -> dict[str, Any]:
    """How long Claude Code keeps transcripts, from the managed, project and user settings (read only)."""
    return retention.status(watcher.start_dirs())


@app.post("/api/hook")
def hook(body: HookEvent) -> dict[str, bool]:
    """Optional Claude Code hook: only Notification (waiting for permission) is used."""
    if body.hook_event_name == "Notification":
        watcher.mark_waiting(body.session_id, body.message)
    return {"ok": True}


@app.post("/api/dispatch")
def dispatch(body: DispatchEvent) -> dict[str, Any]:
    """scripts/dispatch.py: the planner in parent_cwd just handed a handoff to a headless session."""
    parent = watcher.link_dispatch(body.parent_cwd, body.child_session_id, body.label)
    bus.publish({"source": "server", "kind": "dispatch", **body.model_dump(), "parent_session_id": parent})
    return {"ok": True, "parent_session_id": parent}


@app.get("/api/dispatch-requests")
def dispatch_request_list() -> dict[str, Any]:
    """Pending requests for new headless jobs, read only: approving is scripts/dispatch_requests.py."""
    return dispatch_requests.overview()


@app.get("/")
def index() -> FileResponse:
    """Serve the single-page UI."""
    return FileResponse(STATIC / "index.html")


def main() -> None:
    """Run the dashboard on 127.0.0.1."""
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    port = int(os.getenv("DASHBOARD_PORT", "4317"))
    logger.info("Dashboard: http://127.0.0.1:%d", port)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", server_header=False)


if __name__ == "__main__":
    main()
