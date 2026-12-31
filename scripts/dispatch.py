r"""Hand a handoff file to a headless implementer, so nobody relays messages by hand.

Your planner (a Claude Code session) runs this inside the repo:

  D=~/agentflow-lab/scripts/dispatch.py
  W=.worktrees/issue-42                       # the implementer's linked worktree (see --cwd below)
  python $D HANDOFF.txt --cwd $W --detach     # runs in the background, prints {"status":"started","report_path":...}
  python $D --status <report_path>            # progress while running; the full report once done
  python $D HANDOFF.txt --cwd $W --detach --resume <session-id> \\
         --message "Read review-43.txt and address every point."      # fix round
  python $D HANDOFF.txt --cwd $W              # run and wait (short jobs only: Claude Code's Bash tool times out)

Under the hood:  claude -p "Read HANDOFF.txt and follow it exactly." --model sonnet --effort high
                 --output-format stream-json --permission-mode acceptEdits --permission-prompts none
                 --allowedTools ... --disallowedTools ...
and it prints ONE JSON line for the planner:
  {"session_id", "is_error", "result", "turns", "usage", "cost_usd", "permission_denials", "report_path"}

Permissions (--permission-prompts none): anything that is neither in the allow list nor in the repo's
.claude/settings*.json permissions.allow is DENIED automatically instead of hanging on a prompt.
Denials are listed in "permission_denials" so the planner knows. Edit scripts/dispatch.config.json
(created on first run). Never allowed: merging PRs, force-pushing, reset --hard, rm -rf. You keep merge rights.

Each job has its own inbox role, job-<handoff name>, and is marked headless (agentflow/headless.py).

--cwd must be a linked worktree on its own branch (agentflow/cwd_guard.py); anything else prints
{"status": "refused", ...} and exits 1. --allow-main-checkout is for repos without worktrees.
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, NoReturn

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from agentflow import headless  # noqa: E402
from agentflow.claude_bin import find_claude  # noqa: E402
from agentflow.cwd_guard import refusal  # noqa: E402

CONFIG = Path(os.getenv("DISPATCH_CONFIG", str(HERE / "dispatch.config.json")))
NOTIFY_TIMEOUT_S = 1
WAIT_AFTER_KILL_S = 30
RESULT_CHARS = 6000
STDERR_CHARS = 2000
LOG_TAIL_CHARS = 600
RECENT_TOOLS = 8
SECONDS_PER_MINUTE = 60
DEFAULTS = HERE / "dispatch.defaults.json"  # versioned; your edits go to dispatch.config.json


@dataclass
class Job:
    """Everything one dispatch needs."""

    handoff: Path
    cwd: Path
    model: str
    effort: str
    prompt: str
    report_path: Path
    timeout_min: float
    dashboard: str
    resume: str | None = None
    message: str | None = None
    allow: list[str] = field(default_factory=list)
    deny: list[str] = field(default_factory=list)
    extra_allow: list[str] = field(default_factory=list)
    allow_main_checkout: bool = False

    @property
    def stream_path(self) -> Path:
        """Raw stream-json output of the implementer."""
        return self.report_path.with_suffix(".stream.jsonl")

    @property
    def role(self) -> str:
        """Inbox role of this job alone, so mail meant for another session does not reach it."""
        return headless.job_role(self.handoff.stem)

    def command(self) -> list[str]:
        """Return the `claude -p` command line."""
        cmd = [
            find_claude(),
            "-p",
            self.prompt,
            "--model",
            self.model,
            "--effort",
            self.effort,
            "--output-format",
            "stream-json",
            "--verbose",
            "--permission-mode",
            "acceptEdits",
            "--permission-prompts",
            "none",
            "--allowedTools",
            *self.allow,
            *self.extra_allow,
            "--disallowedTools",
            *self.deny,
        ]
        return [*cmd, "--resume", self.resume] if self.resume else cmd


def load_config() -> dict[str, Any]:
    """Read scripts/dispatch.config.json, creating it from the defaults on first use."""
    defaults: dict[str, Any] = json.loads(DEFAULTS.read_text())
    if not CONFIG.exists():
        CONFIG.write_text(json.dumps(defaults, indent=2) + "\n")
    cfg = dict(defaults)
    cfg.update(json.loads(CONFIG.read_text()))
    return cfg


def notify(url: str, payload: dict[str, Any]) -> None:
    """Tell the dashboard about a dispatch; silently skipped when it is not running."""
    try:
        req = urllib.request.Request(
            url + "/api/dispatch", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
        )
        urllib.request.urlopen(req, timeout=NOTIFY_TIMEOUT_S).close()
    except OSError:
        pass


def log(msg: str) -> None:
    """Progress goes to stderr; stdout is reserved for the JSON result."""
    print(f"[dispatch {time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    """Parse the command line."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("handoff", nargs="?", help="path to the handoff file")
    ap.add_argument("--detach", action="store_true", help="run in the background and return the report path at once")
    ap.add_argument("--status", metavar="REPORT", help="progress or result of a detached run")
    ap.add_argument("--report-path", help=argparse.SUPPRESS)
    ap.add_argument("--cwd", default=os.getcwd(), help="where the implementer works (default: current directory)")
    ap.add_argument("--allow-main-checkout", action="store_true", help="accept a main checkout or main/default branch as --cwd")
    ap.add_argument("--resume", help="implementer session id, for a fix round")
    ap.add_argument("--message", help="custom prompt (default: Read <handoff> and follow it exactly.)")
    ap.add_argument("--model")
    ap.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--allow", action="append", default=[], help="extra permission, e.g. 'Bash(make eval:*)'")
    ap.add_argument("--timeout-min", type=float)
    ap.add_argument("--dry-run", action="store_true", help="print the command and exit")
    args = ap.parse_args(argv)
    if not args.status and not args.handoff:
        ap.error("a handoff path is required")
    return args


def make_job(args: argparse.Namespace, cfg: dict[str, Any]) -> Job:
    """Combine the command line and the config file into a Job."""
    handoff = Path(args.handoff).expanduser().resolve()
    if not handoff.exists():
        sys.exit(f"Handoff not found: {handoff}")
    default_prompt = (
        f"Read {handoff} again and address the new review feedback in it."
        if args.resume
        else f"Read {handoff} and follow it exactly."
    )
    report = (
        Path(args.report_path)
        if args.report_path
        else handoff.with_suffix(handoff.suffix + f".report-{time.strftime('%Y%m%d-%H%M%S')}.json")
    )
    return Job(
        handoff=handoff,
        cwd=Path(args.cwd).expanduser().resolve(),
        model=args.model or cfg["model"],
        effort=args.effort or cfg["effort"],
        prompt=args.message or default_prompt,
        report_path=report,
        timeout_min=args.timeout_min or cfg["timeout_min"],
        dashboard=cfg["dashboard"],
        resume=args.resume,
        message=args.message,
        allow=list(cfg["allow"]),
        deny=list(cfg["deny"]),
        extra_allow=list(args.allow),
        allow_main_checkout=args.allow_main_checkout,
    )


DETACHED: list[subprocess.Popen[bytes]] = []


def detach(job: Job) -> dict[str, Any]:
    """Re-run this script in the background for the same job and return where to look."""
    child = [
        sys.executable,
        str(Path(__file__).resolve()),
        str(job.handoff),
        "--cwd",
        str(job.cwd),
        "--report-path",
        str(job.report_path),
        "--model",
        job.model,
        "--effort",
        job.effort,
        "--timeout-min",
        str(job.timeout_min),
    ]
    child += ["--resume", job.resume] if job.resume else []
    child += ["--message", job.message] if job.message else []
    child += ["--allow-main-checkout"] if job.allow_main_checkout else []
    for a in job.extra_allow:
        child += ["--allow", a]
    log_path = job.report_path.with_suffix(".log")
    with open(log_path, "w") as lf:
        proc = subprocess.Popen(child, cwd=os.getcwd(), stdout=lf, stderr=lf, stdin=subprocess.DEVNULL, start_new_session=True)
    DETACHED.append(proc)  # keep a reference: the child outlives this call on purpose
    return {
        "status": "started",
        "report_path": str(job.report_path),
        "log": str(log_path),
        "check": f"python {Path(__file__).resolve()} --status {job.report_path}",
    }


def _tool_line(c: dict[str, Any]) -> str:
    inp = c.get("input") or {}
    return f"{c.get('name')}: {str(inp.get('command') or inp.get('file_path') or '')[:100]}"


def _tool_uses(ev: dict[str, Any]) -> list[dict[str, Any]]:
    content = (ev.get("message") or {}).get("content") or []
    return [c for c in content if isinstance(c, dict) and c.get("type") == "tool_use"]


@dataclass
class Outcome:
    """What the implementer's output stream told us."""

    session_id: str | None
    final: dict[str, Any] = field(default_factory=dict)
    tools: int = 0
    noise: list[str] = field(default_factory=list)  # non-JSON lines (stderr is merged into stdout)


def _consume(job: Job, out: Iterable[str], raw: IO[str], proc: subprocess.Popen[str]) -> Outcome:
    """Copy the stream to disk, follow progress, enforce the timeout."""
    got = Outcome(job.resume)
    deadline = time.time() + job.timeout_min * SECONDS_PER_MINUTE
    for line in out:
        raw.write(line)
        raw.flush()
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            got.noise.append(line)
            continue
        if ev.get("type") == "system" and ev.get("subtype") == "init":
            got.session_id = ev.get("session_id") or got.session_id
            log(f"session {got.session_id}")
            notify(
                job.dashboard,
                {"phase": "start", "parent_cwd": os.getcwd(), "child_session_id": got.session_id, "label": job.handoff.name},
            )
        elif ev.get("type") == "assistant":
            for c in _tool_uses(ev):
                got.tools += 1
                log(f"→ {_tool_line(c)}")
        elif ev.get("type") == "result":
            got.final = ev
        if time.time() > deadline:
            log("timed out, stopping the implementer")
            os.killpg(proc.pid, signal.SIGTERM)
            break
    return got


def run(job: Job) -> dict[str, Any]:
    """Run the implementer to completion and write the report."""
    lock = job.cwd / ".dispatch.lock"
    if lock.exists() and time.time() - lock.stat().st_mtime < job.timeout_min * SECONDS_PER_MINUTE:
        sys.exit(f"Another dispatch is running in {job.cwd} (delete {lock} if you are sure it stopped).")
    lock.write_text(str(os.getpid()))
    t0 = time.time()
    log(f"{job.role}  {job.model}/{job.effort}  {job.cwd}" + (f"  resume {job.resume[:8]}" if job.resume else ""))
    env = {**os.environ, **headless.job_env(job.role)}
    pipes: dict[str, Any] = {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "text": True}
    try:
        with (
            subprocess.Popen(job.command(), cwd=job.cwd, env=env, start_new_session=True, **pipes) as proc,
            job.stream_path.open("w") as raw,
        ):
            got = _consume(job, proc.stdout or iter(()), raw, proc)
            proc.wait(timeout=WAIT_AFTER_KILL_S)
    finally:
        lock.unlink(missing_ok=True)
    final = got.final
    report = {
        "session_id": final.get("session_id") or got.session_id,
        "is_error": bool(final.get("is_error")) or proc.returncode not in (0, None) or not final,
        "result": final.get("result") or "".join(got.noise)[-STDERR_CHARS:],
        "turns": final.get("num_turns"),
        "usage": final.get("usage"),
        "cost_usd": final.get("total_cost_usd"),
        "permission_denials": final.get("permission_denials") or [],
        "tool_calls": got.tools,
        "duration_s": round(time.time() - t0, 1),
        "handoff": str(job.handoff),
        "cwd": str(job.cwd),
        "role": job.role,
        "stream_log": str(job.stream_path),
        "report_path": str(job.report_path),
        **({"allow_main_checkout": True} if job.allow_main_checkout else {}),
    }
    job.report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    notify(
        job.dashboard,
        {
            "phase": "end",
            "parent_cwd": os.getcwd(),
            "child_session_id": report["session_id"],
            "label": job.handoff.name,
            "is_error": report["is_error"],
        },
    )
    return report


def refuse(job: Job, why: str, dry_run: bool) -> NoReturn:
    """Say why no implementer was started, keep that in the report for --status, and exit 1."""
    log(f"refused: {why}")
    report = {"status": "refused", "is_error": True, "result": why, "cwd": str(job.cwd), "handoff": str(job.handoff)}
    if not dry_run:
        report["report_path"] = str(job.report_path)
        job.report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(report, ensure_ascii=False))
    sys.exit(1)


def status(report_path: Path) -> dict[str, Any]:
    """Return the report once done; otherwise the session id and the latest tool calls."""
    if report_path.exists():
        rep: dict[str, Any] = json.loads(report_path.read_text())
        return {**rep, "status": "done", "result": (rep.get("result") or "")[:RESULT_CHARS]}
    stream = report_path.with_suffix(".stream.jsonl")
    sid, recent = None, []
    if stream.exists():
        for line in stream.read_text().splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("type") == "system" and ev.get("subtype") == "init":
                sid = ev.get("session_id")
            recent += [_tool_line(c) for c in _tool_uses(ev)] if ev.get("type") == "assistant" else []
    log_file = report_path.with_suffix(".log")
    tail = log_file.read_text()[-LOG_TAIL_CHARS:] if log_file.exists() else ""
    return {
        "status": "running" if stream.exists() else "starting",
        "session_id": sid,
        "recent_tools": recent[-RECENT_TOOLS:],
        "log_tail": tail,
    }


def main(argv: list[str] | None = None) -> None:
    """Command-line entry point. Prints one JSON object on stdout."""
    args = parse_args(argv)
    if args.status:
        print(json.dumps(status(Path(args.status).expanduser()), ensure_ascii=False))
        return
    job = make_job(args, load_config())
    why = refusal(job.cwd, job.allow_main_checkout)  # before the lock file and any child process
    if why:
        refuse(job, why, args.dry_run)
    if args.dry_run:
        used = {"allow_main_checkout": True} if job.allow_main_checkout else {}
        print(json.dumps({"cwd": str(job.cwd), **used, "role": job.role, "cmd": job.command()}, indent=2))
        return
    if args.detach:
        print(json.dumps(detach(job), ensure_ascii=False))
        return
    report = run(job)
    print(json.dumps({**report, "result": (report["result"] or "")[:RESULT_CHARS]}, ensure_ascii=False))
    sys.exit(1 if report["is_error"] else 0)


if __name__ == "__main__":
    main()
