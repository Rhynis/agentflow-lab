"""Pick the CI jobs to re-run when a run failed only because GitHub never gave them a hosted runner (issue #42).

Inputs are saved GitHub API responses:
  - the job list of one run attempt: GET /repos/{owner}/{repo}/actions/runs/{run_id}/attempts/{n}/jobs
  - for each failed or cancelled job, its check-run annotations, saved as <dir>/<job_id>.json:
    GET /repos/{owner}/{repo}/check-runs/{job_id}/annotations

A job never got a runner when its `runner_name` is empty (the API documents null; real runs return "")
or when one of its annotations says "not acquired by Runner". The run is retried only when every failed
or cancelled job never got a runner: a job that ran and failed is a real red and stays red.

  python scripts/ci_retry_select.py failed JOBS              # ids of failed/cancelled jobs (fetch their annotations)
  python scripts/ci_retry_select.py select JOBS ANNOTATIONS  # ids to re-run on stdout, the reason for each on stderr
  python scripts/ci_retry_select.py verify JOBS NEXT_JOBS ID...
      # exit 0 when the next attempt re-ran every given job (a job it did not re-run keeps its old started_at)

Stdlib only; used by .github/workflows/retry-capacity.yml.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

Job = dict[str, Any]

NOT_ACQUIRED = "not acquired by Runner"
RED = {"failure", "cancelled", "timed_out"}


def load_jobs(path: Path) -> list[Job]:
    """Return the jobs of a saved list-jobs response."""
    jobs: list[Job] = json.loads(path.read_text())["jobs"]
    return jobs


def failed_jobs(jobs: list[Job]) -> list[Job]:
    """Return the jobs that ended failed, cancelled or timed out."""
    return [j for j in jobs if j.get("conclusion") in RED]


def load_annotations(folder: Path, job_id: int) -> list[str]:
    """Return the annotation messages saved for one job, or [] when none were saved."""
    path = folder / f"{job_id}.json"
    if not path.is_file():
        return []
    return [str(a.get("message") or "") for a in json.loads(path.read_text())]


def no_runner_reason(job: Job, messages: list[str]) -> str | None:
    """Return why a job never got a runner, or None when it ran."""
    if not job.get("runner_name"):
        return "no runner was assigned (runner_name empty)"
    hit = next((m for m in messages if NOT_ACQUIRED in m), None)
    return f'annotation: "{hit}"' if hit else None


def select(jobs: list[Job], annotations: Path) -> tuple[list[Job], list[str]]:
    """Return (jobs to re-run, log lines). Nothing is re-run if any red job actually ran."""
    red = failed_jobs(jobs)
    if not red:
        return [], ["nothing to do: no failed or cancelled job"]
    log: list[str] = []
    ran: list[Job] = []
    for job in red:
        reason = no_runner_reason(job, load_annotations(annotations, job["id"]))
        if reason is None:
            ran.append(job)
            log.append(f"ran and ended {job['conclusion']}: {job['name']} ({job['id']}) on {job['runner_name']}")
        else:
            log.append(f"never got a runner, {job['conclusion']}: {job['name']} ({job['id']}): {reason}")
    if ran:
        log.append(f"no retry: {len(ran)} job(s) ran and failed; a real red stays red")
        return [], log
    log.append(f"retry: {len(red)} job(s) never got a runner")
    return red, log


def not_rerun(jobs: list[Job], next_jobs: list[Job], ids: list[int]) -> list[str]:
    """Return the names of the given jobs that the next attempt did not re-run.

    A re-run job is queued or running, or finished with a new start time; a job carried over from the
    previous attempt keeps its old started_at.
    """
    by_name = {j["name"]: j for j in next_jobs}
    missing = []
    for job in (j for j in jobs if j["id"] in ids):
        new = by_name.get(job["name"])
        if new is None or (new.get("status") == "completed" and new.get("started_at") == job.get("started_at")):
            missing.append(job["name"])
    return missing


def main(argv: list[str] | None = None) -> int:
    """Run one subcommand; see the module docstring."""
    ap = argparse.ArgumentParser(description="Select CI jobs that never got a hosted runner.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("failed").add_argument("jobs", type=Path)
    sp = sub.add_parser("select")
    sp.add_argument("jobs", type=Path)
    sp.add_argument("annotations", type=Path)
    vp = sub.add_parser("verify")
    vp.add_argument("jobs", type=Path)
    vp.add_argument("next_jobs", type=Path)
    vp.add_argument("ids", type=int, nargs="+")
    args = ap.parse_args(argv)
    jobs = load_jobs(args.jobs)
    if args.cmd == "failed":
        for job in failed_jobs(jobs):
            print(job["id"])
        return 0
    if args.cmd == "select":
        chosen, log = select(jobs, args.annotations)
        for line in log:
            print(line, file=sys.stderr)
        for job in chosen:
            print(job["id"])
        return 0
    missing = not_rerun(jobs, load_jobs(args.next_jobs), args.ids)
    for name in missing:
        print(f"not re-run by the next attempt: {name}", file=sys.stderr)
    if not missing:
        print(f"re-run confirmed for {len(args.ids)} job(s)", file=sys.stderr)
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
