"""Job selection for the capacity retry, fed with API JSON recorded from real CI runs (issue #42)."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "ci"
ANN = FIX / "annotations"

spec = importlib.util.spec_from_file_location("ci_retry_select", ROOT / "scripts" / "ci_retry_select.py")
sel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sel)


def jobs(name):
    return sel.load_jobs(FIX / f"run-{name}-jobs.json")


def chosen(name, annotations=ANN):
    picked, _ = sel.select(jobs(name), annotations)
    return sorted(j["name"] for j in picked)


def test_both_macos_legs_cancelled_for_capacity_are_retried():  # PR #41, b17a3e1
    assert chosen("51282302811") == ["checks (macos-latest, 3.11)", "checks (macos-latest, 3.13)"]


def test_red_main_after_merge_of_38_is_retried():  # 56bdb96
    assert chosen("51037935658") == ["checks (macos-latest, 3.11)"]


def test_green_run_has_nothing_to_do():  # PR #41, 90ae382
    picked, log = sel.select(jobs("51131343675"), ANN)
    assert picked == [] and log == ["nothing to do: no failed or cancelled job"]


def test_real_step_failure_is_not_retried_even_with_the_capacity_notice():
    # Run 48232156722: tests failed on all four legs; the macOS leg also carries the capacity *notice*.
    picked, log = sel.select(jobs("48232156722"), ANN)
    assert picked == []
    assert log[-1] == "no retry: 4 job(s) ran and failed; a real red stays red"


def test_mixed_run_is_not_retried():
    # Run 48100018103: ubuntu legs and secrets really failed, both macOS legs were never acquired.
    picked, log = sel.select(jobs("48100018103"), ANN)
    assert picked == []
    assert sum("never got a runner" in line for line in log) == 2
    assert log[-1].startswith("no retry: 3 job(s) ran and failed")


def test_null_runner_name_counts_as_never_acquired(tmp_path):
    data = [dict(j, runner_name=None) if j["conclusion"] == "cancelled" else j for j in jobs("51037935658")]
    picked, _ = sel.select(data, tmp_path)  # no annotations saved
    assert [j["name"] for j in picked] == ["checks (macos-latest, 3.11)"]


def test_annotation_alone_marks_a_job_never_acquired(tmp_path):
    data = jobs("51037935658")
    job = next(j for j in data if j["conclusion"] == "cancelled")
    job["runner_name"] = "GitHub Actions 1"
    picked, log = sel.select(data, tmp_path)
    assert picked == [] and "ran and ended cancelled" in log[0]
    (tmp_path / f"{job['id']}.json").write_text((ANN / f"{job['id']}.json").read_text())
    picked, log = sel.select(data, tmp_path)
    assert [j["id"] for j in picked] == [job["id"]]
    assert "not acquired by Runner of type hosted" in log[0]


def test_verify_sees_the_cancelled_job_rerun_in_the_next_attempt():
    # Run 48102332181: attempt 1 lost macOS 3.13 for capacity; attempt 2 re-ran only that job.
    first, second = jobs("48102332181-attempt-1"), jobs("48102332181-attempt-2")
    picked, _ = sel.select(first, ANN)
    assert [j["name"] for j in picked] == ["checks (macos-latest, 3.13)"]
    assert sel.not_rerun(first, second, [j["id"] for j in picked]) == []
    carried = next(j["id"] for j in first if j["name"] == "secrets")
    assert sel.not_rerun(first, second, [carried]) == ["secrets"]
    assert sel.not_rerun(first, [], [picked[0]["id"]]) == ["checks (macos-latest, 3.13)"]


def test_cli(capsys):
    run = str(FIX / "run-51282302811-jobs.json")
    assert sel.main(["failed", run]) == 0
    assert capsys.readouterr().out.split() == ["158412701868", "158412702006"]
    assert sel.main(["select", run, str(ANN)]) == 0
    out = capsys.readouterr()
    assert out.out.split() == ["158412701868", "158412702006"]
    assert "retry: 2 job(s) never got a runner" in out.err
    assert sel.main(["select", str(FIX / "run-48232156722-jobs.json"), str(ANN)]) == 0
    assert capsys.readouterr().out == ""
    first, second = (str(FIX / f"run-48102332181-attempt-{n}-jobs.json") for n in (1, 2))
    assert sel.main(["verify", first, second, "147604709179"]) == 0
    assert "re-run confirmed for 1 job(s)" in capsys.readouterr().err
    assert sel.main(["verify", first, second, "147604708572"]) == 1
    assert "not re-run by the next attempt: secrets" in capsys.readouterr().err


def test_fixtures_are_trimmed_api_json():
    for path in FIX.glob("run-*-jobs.json"):
        data = json.loads(path.read_text())
        assert data["total_count"] == len(data["jobs"]) == 5
