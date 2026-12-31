"""scripts/agent_status.py with a fake `gh` and a temp AGENTFLOW_HOME. Stdlib only: also runs on Python 3.9."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agentflow import inbox, session_card

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "agent_status.py"
T0 = 1_800_000_000.0
ALPHA, BETA = "octo-test/alpha", "octo-test/beta"
SECRET = "SECRET-BODY-never-printed"


def load():
    spec = importlib.util.spec_from_file_location("agent_status", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def done(cmd, code=0, out="", err=""):
    return subprocess.CompletedProcess(cmd, code, out, err)


def pr(number, draft=False, checks=("pass",), comments=(), title=None):
    """One open pull request: checks are gh's buckets, comments are (id, in_reply_to_id) pairs."""
    return {
        "number": number,
        "title": title or f"Change {number}",
        "url": f"https://example.test/pull/{number}",
        "isDraft": draft,
        "checks": list(checks),
        "comments": list(comments),
    }


class FakeGH:
    """Answers the read commands from a dict of repositories; records every command."""

    def __init__(self, repos, refuse=(), fail=()):
        self.repos, self.refuse, self.fail, self.calls = repos, refuse, fail, []

    def __call__(self, cmd):
        self.calls.append(cmd)
        repo = cmd[cmd.index("--repo") + 1] if "--repo" in cmd else "/".join(cmd[-1].split("/")[1:3])
        if repo in self.refuse:
            return done(cmd, 1, err=f"GraphQL: Could not resolve to a Repository with the name '{repo}'. (repository)\n")
        if cmd[1:3] == ["pr", "list"]:
            keys = ("number", "title", "url", "isDraft")
            return done(cmd, out=json.dumps([{k: p[k] for k in keys} for p in self.repos[repo].get("prs", [])]))
        if cmd[1:3] == ["issue", "list"]:
            return done(cmd, out=json.dumps(self.repos[repo].get("issues", [])))
        if cmd[1:3] == ["pr", "checks"]:
            return self._checks(cmd, repo, int(cmd[3]))
        return self._comments(cmd, repo, int(cmd[-1].split("/")[4]))

    def _pr(self, repo, number):
        return next(p for p in self.repos[repo]["prs"] if p["number"] == number)

    def _checks(self, cmd, repo, number):
        if f"checks:{number}" in self.fail:
            return done(cmd, 1, err="HTTP 502: Bad Gateway\n")
        buckets = self._pr(repo, number)["checks"]
        if not buckets:
            return done(cmd, 1, err="no checks reported on the 'feat-x' branch\n")
        rows = [{"name": f"job-{b}-{i}", "bucket": b, "workflow": "CI"} for i, b in enumerate(buckets)]
        code = 1 if "fail" in buckets else 8 if "pending" in buckets else 0
        return done(cmd, code, out=json.dumps(rows))

    def _comments(self, cmd, repo, number):
        if f"comments:{number}" in self.fail:
            return done(cmd, 1, err="gh: Not Found (HTTP 404)\n")
        rows = [
            {"id": i, "body": SECRET, **({"in_reply_to_id": to} if to else {})} for i, to in self._pr(repo, number)["comments"]
        ]
        # gh api --paginate can print one JSON array per page, back to back.
        return done(cmd, out=json.dumps(rows[:1]) + json.dumps(rows[1:]))


def run(capsys, gh, *args, now=T0):
    assert load().main(list(args), now=now, gh=gh) == 0
    return capsys.readouterr().out


def report(capsys, gh, *args, now=T0):
    return json.loads(run(capsys, gh, "--json", *args, now=now))


def numbers(items):
    return [(i["repo"], i["number"]) for i in items]


def groups(text):
    """Split the text output into its three groups."""
    head, rest = text.split("Running\n")
    running, stuck = rest.split("Stuck\n")
    assert head.startswith("Waiting for the owner\n")
    return head, running, stuck


def message(address, age_min, sender="proj/planner"):
    path = inbox.send(address, SECRET, sender=sender)
    os.utime(path, (T0 - age_min * 60, T0 - age_min * 60))
    return path.stem


def put(home, name, content):
    """Write a file into the temp AGENTFLOW_HOME, which the fixture does not create."""
    home.mkdir(exist_ok=True)
    (home / name).write_text(content)


# ------------------------------------------------------------------ GitHub
def test_waiting_lists_green_ready_prs_and_needs_owner_issues(af_home, capsys):
    issue = {"number": 7, "title": "Pick a name", "url": "https://example.test/issues/7"}
    gh = FakeGH({ALPHA: {"prs": [pr(1, checks=("pass", "skipping")), pr(2, draft=True)], "issues": [issue]}})
    got = report(capsys, gh, "--repo", ALPHA)
    assert numbers(got["waiting"]["pull_requests"]) == [(ALPHA, 1)]
    assert numbers(got["waiting"]["issues"]) == [(ALPHA, 7)]
    listing = next(c for c in gh.calls if c[1:3] == ["issue", "list"])
    assert listing[listing.index("--label") + 1] == "needs-owner"
    text = run(capsys, gh, "--repo", ALPHA)
    waiting = groups(text)[0]
    assert f"{ALPHA}#1  Change 1" in waiting and f"{ALPHA}#7  Pick a name" in waiting and f"{ALPHA}#2" not in waiting


@pytest.mark.parametrize(
    ("checks", "stuck"),
    [(("pass", "pending"), False), (("pass", "fail"), True), (("cancel",), True), ((), False), (("skipping",), False)],
)
def test_a_pr_that_is_not_green_does_not_wait(af_home, capsys, checks, stuck):
    got = report(capsys, FakeGH({ALPHA: {"prs": [pr(3, checks=checks)]}}), "--repo", ALPHA)
    assert got["waiting"]["pull_requests"] == [] and got["waiting"]["could_not_check"] == []
    assert numbers(got["stuck"]["failed_checks"]) == ([(ALPHA, 3)] if stuck else [])


def test_a_stuck_pr_names_its_failed_and_cancelled_checks(af_home, capsys):
    gh = FakeGH({ALPHA: {"prs": [pr(3, draft=True, checks=("pass", "fail", "cancel"))]}})
    stuck = groups(run(capsys, gh, "--repo", ALPHA))[2]
    assert "CI / job-fail-1 (fail)" in stuck and "CI / job-cancel-2 (cancel)" in stuck and "job-pass-0" not in stuck


def test_a_thread_with_a_reply_is_answered_and_others_are_counted(af_home, capsys):
    answered = pr(1, comments=[(10, None), (11, 10)])
    unanswered = pr(2, comments=[(20, None), (21, 20), (22, None), (23, None)])
    draft = pr(3, draft=True, comments=[(30, None)])
    gh = FakeGH({ALPHA: {"prs": [answered, unanswered, draft]}})
    got = report(capsys, gh, "--repo", ALPHA)
    assert numbers(got["waiting"]["pull_requests"]) == [(ALPHA, 1)]
    assert [(i["number"], i["count"]) for i in got["stuck"]["unanswered_comments"]] == [(2, 2), (3, 1)]
    text = run(capsys, gh, "--repo", ALPHA)
    assert f"{ALPHA}#2" in groups(text)[2] and SECRET not in text


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (FileNotFoundError("gh"), "gh is not installed"),
        (subprocess.TimeoutExpired("gh", 60), "gh did not answer"),
        (done([], 4, err="To get started with GitHub CLI, please run:  gh auth login\nmore\n"), "gh auth login"),
    ],
)
def test_without_gh_every_repository_could_not_be_checked_and_the_rest_prints(af_home, capsys, error, reason):
    def gh(cmd):
        if isinstance(error, Exception):
            raise error
        return error

    msg_id = message("proj/implementer", 45)
    session_card.update("sess-run", now=T0 - 60, project="proj", role="planner")
    waiting, running, stuck = groups(run(capsys, gh, "--repo", ALPHA, "--repo", BETA))
    for group in (waiting, stuck):
        assert f"could not check {ALPHA}" in group and f"could not check {BETA}" in group
        assert reason in group and "nothing" not in group
    assert "proj/planner" in running and msg_id in stuck


def test_one_refused_repository_does_not_hide_the_other(af_home, capsys):
    gh = FakeGH({ALPHA: {"prs": [pr(1)]}}, refuse=(BETA,))
    got = report(capsys, gh, "--repo", BETA, "--repo", ALPHA)
    assert numbers(got["waiting"]["pull_requests"]) == [(ALPHA, 1)]
    assert {c["repo"] for c in got["waiting"]["could_not_check"]} == {BETA}
    assert {c["what"] for c in got["waiting"]["could_not_check"]} == {"pull requests", "issues"}
    assert "Could not resolve" in got["stuck"]["could_not_check"][0]["reason"]


def test_a_pr_whose_checks_or_comments_cannot_be_read_is_not_called_green(af_home, capsys):
    gh = FakeGH({ALPHA: {"prs": [pr(1), pr(2, checks=("fail",))]}}, fail=("comments:1", "checks:2"))
    got = report(capsys, gh, "--repo", ALPHA)
    assert got["waiting"]["pull_requests"] == [] and got["stuck"]["failed_checks"] == []
    assert [c["what"] for c in got["waiting"]["could_not_check"]] == ["comments of #1", "checks of #2"]
    assert got["stuck"]["could_not_check"] == got["waiting"]["could_not_check"]


def test_output_that_is_not_json_is_could_not_check(af_home, capsys):
    got = report(capsys, lambda cmd: done(cmd, out="<html>oops"), "--repo", ALPHA)
    assert [c["what"] for c in got["waiting"]["could_not_check"]] == ["pull requests", "issues"]


def test_only_read_commands_of_gh_are_run(af_home, capsys):
    gh = FakeGH({ALPHA: {"prs": [pr(1, comments=[(1, None)]), pr(2, checks=("fail",))]}, BETA: {}})
    run(capsys, gh, "--repo", ALPHA, "--repo", BETA)
    assert gh.calls
    for cmd in gh.calls:
        assert cmd[0] == "gh"
        if cmd[1] == "api":
            assert cmd[2:5] == ["--method", "GET", "--paginate"] and len(cmd) == 6
            assert cmd[5].startswith("repos/") and cmd[5].endswith("/comments?per_page=100")
        else:
            assert tuple(cmd[1:3]) in {("pr", "list"), ("pr", "checks"), ("issue", "list")}
        assert not {"-f", "-F", "--field", "--raw-field", "--input", "--watch", "--web"} & set(cmd)


def test_titles_lose_terminal_control_characters(af_home, capsys):
    text = run(capsys, FakeGH({ALPHA: {"prs": [pr(1, title="bad\x1b[2Jtitle")]}}), "--repo", ALPHA)
    assert "\x1b" not in text and "bad[2Jtitle" in text


# ------------------------------------------------------------------ inbox
def test_old_pending_messages_show_address_age_and_id_only(af_home, capsys):
    old = message("proj/implementer", 45)
    by_session = message("sess-1", 180)
    request = message("proj/dispatch", 31)
    fresh = message("proj/planner", 5)
    message("proj/reviewer", 90)
    inbox.claim_pending("proj/reviewer")  # delivered: not pending
    gh = FakeGH({ALPHA: {}})
    got = report(capsys, gh, "--repo", ALPHA)
    assert [(i["address"], i["msg_id"], i["age_seconds"]) for i in got["stuck"]["inbox"]] == [
        ("sess-1", by_session, 180 * 60),
        ("proj/implementer", old, 45 * 60),
        ("proj/dispatch", request, 31 * 60),
    ]
    text = run(capsys, gh, "--repo", ALPHA)
    assert f"proj/implementer  45m ago  msg_id {old}" in text
    assert SECRET not in text and SECRET not in json.dumps(got) and fresh not in text
    assert fresh in run(capsys, gh, "--repo", ALPHA, "--minutes", "4")


def test_claude_ai_mailboxes_are_not_stuck(af_home, capsys):
    default = message("claude-ai", 90)
    assert default not in run(capsys, FakeGH({ALPHA: {}}), "--repo", ALPHA)
    put(af_home, "claude_ai.json", json.dumps({"addresses": ["chat-one"]}))
    put(af_home, "status.json", json.dumps({"repos": [ALPHA], "mailboxes": ["proj/chat-two"]}))
    message("chat-one", 90)
    message("proj/chat-two", 90)
    got = report(capsys, FakeGH({ALPHA: {}}))
    assert [i["address"] for i in got["stuck"]["inbox"]] == ["claude-ai"]  # no longer on the owner's list


def test_a_mailbox_list_that_cannot_be_used_is_could_not_check(af_home, capsys):
    message("proj/implementer", 45)
    put(af_home, "claude_ai.json", "{nope")
    got = report(capsys, FakeGH({ALPHA: {}}), "--repo", ALPHA)
    assert got["stuck"]["inbox"] == []
    assert [c["what"] for c in got["stuck"]["could_not_check"]] == ["inbox"]


@pytest.mark.parametrize(("name", "group", "what"), [("inbox", "stuck", "inbox"), ("sessions", "running", "session cards")])
def test_an_unreadable_folder_is_could_not_check(af_home, capsys, name, group, what):
    put(af_home, name, "not a folder")
    got = report(capsys, FakeGH({ALPHA: {}}), "--repo", ALPHA)
    assert [c["what"] for c in got[group]["could_not_check"]] == [what]


# ------------------------------------------------------------------ sessions
def test_running_lists_open_sessions_separately_and_marks_jobs(af_home, capsys):
    for sid in ("aaaaaaaa-1", "bbbbbbbb-2"):
        session_card.update(sid, now=T0 - 300, project="proj", role="implementer", model="claude-test")
    session_card.update("cccccccc-3", now=T0 - 30, project="proj", role="job-handoff-9")
    session_card.update("dddddddd-4", now=T0 - 30, project="proj", role="planner", ended=session_card.iso(T0 - 20))
    session_card.update("eeeeeeee-5", now=T0 - 13 * 3600, project="proj", role="reviewer")
    got = report(capsys, FakeGH({ALPHA: {}}), "--repo", ALPHA)
    assert [(s["session_id"], s["headless_job"]) for s in got["running"]["sessions"]] == [
        ("cccccccc-3", True),
        ("aaaaaaaa-1", False),
        ("bbbbbbbb-2", False),
    ]
    running = groups(run(capsys, FakeGH({ALPHA: {}}), "--repo", ALPHA))[1]
    assert "aaaaaaaa" in running and "bbbbbbbb" in running and "claude-test" in running and "5m ago" in running
    assert running.count("headless job") == 1 and "dddddddd" not in running and "eeeeeeee" not in running


# ------------------------------------------------------------------ configuration
def test_repositories_come_from_status_json_unless_given(af_home, capsys):
    put(af_home, "status.json", json.dumps({"repos": [BETA]}))
    gh = FakeGH({ALPHA: {}, BETA: {}})
    run(capsys, gh)
    assert {c[c.index("--repo") + 1] for c in gh.calls} == {BETA}
    gh.calls.clear()
    run(capsys, gh, "--repo", ALPHA)
    assert {c[c.index("--repo") + 1] for c in gh.calls} == {ALPHA}


def test_with_no_repository_github_is_not_shown_as_empty(af_home, capsys):
    waiting, running, stuck = groups(run(capsys, FakeGH({})))
    assert "could not check GitHub" in waiting and "nothing" not in waiting
    assert "could not check GitHub" in stuck and "nothing" in running


@pytest.mark.parametrize(
    "content", ["{nope", "[]", '{"repos": "a/b"}', '{"repos": ["--web"]}', '{"mailboxes": [1]}', '{"mailboxes": ["../x"]}']
)
def test_a_bad_status_json_is_an_error(af_home, capsys, content):
    put(af_home, "status.json", content)
    with pytest.raises(SystemExit) as exit_info:
        load().main([], now=T0, gh=FakeGH({}))
    assert exit_info.value.code == 2 and "status.json" in capsys.readouterr().err


@pytest.mark.parametrize("repo", ["alpha", "a/b/c", "-x/y", "a/.."])
def test_a_bad_repo_argument_is_refused(af_home, capsys, repo):
    with pytest.raises(SystemExit):
        load().main([f"--repo={repo}"], now=T0, gh=FakeGH({}))
    assert "owner/name" in capsys.readouterr().err


# ------------------------------------------------------------------ the real runner, never the real gh
def script(tmp_path, *args):
    """Run the script with a PATH that holds only tmp_path/bin."""
    env = {**os.environ, "PATH": str(tmp_path / "bin")}
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=env, check=True).stdout


def test_the_script_runs_without_gh(af_home, tmp_path):
    (tmp_path / "bin").mkdir()
    out = script(tmp_path, "--repo", ALPHA)
    assert f"could not check {ALPHA}" in out and "gh is not installed" in out


def test_the_script_runs_the_gh_on_path(af_home, tmp_path):
    fake = tmp_path / "bin" / "gh"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\necho '[]'\n")
    fake.chmod(0o700)
    out = script(tmp_path, "--repo", ALPHA)
    assert "could not check" not in out and out.count("nothing") == 3
