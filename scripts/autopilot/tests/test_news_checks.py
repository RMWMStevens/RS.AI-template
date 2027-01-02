"""Tests of `news`, and of the checks of a PR whose token may not read them (docs/autopilot.md → Checks in a private
repo). `gh` is a stand-in; every name is synthetic."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import json
import unittest
import unittest.mock
from datetime import datetime, timedelta

import test_autopilot as base

ap = base.ap
tearDownModule = base.tearDownModule

URL = "https://github.com/o/r/pull/9"
SHA = "c" * 40
HIDDEN = ("GraphQL: Resource not accessible by personal access token (repository.pullRequest.statusCheckRollup.nodes.0"
          ".commit.statusCheckRollup.contexts.nodes.0)")


def printed(command):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        command()
    return out.getvalue()


class News(unittest.TestCase):
    def setUp(self):
        for path in (ap.STATE, ap.FINISHED, ap.TICKS, ap.LOG):
            base.MEMORY.files.pop(path, None)  # no mark and no log: a first run

    def logged(self, hours_ago, text):
        at = datetime.now() - timedelta(hours=hours_ago)
        ap.DISK.append(ap.LOG, f"{at:%Y-%m-%d %H:%M:%S} {text}\n")

    def test_first_run_covers_a_day_and_the_next_only_what_came_since(self):
        self.logged(30, "REPORT NOTE too old")
        self.logged(2, "REPORT NOTE first")
        self.logged(1, "claude agents failed")
        for kind in ("SONNET BUILD", "OPUS BUILD", "FAILOVER"):
            self.logged(1, f"REPORT {kind} for the log only")
        self.logged(1, "REPORT STOPPED second\nits reason")

        text = printed(ap.cmd_news)

        self.assertNotIn("too old", text)
        self.assertNotIn("claude agents", text)
        self.assertNotIn("for the log only", text)
        self.assertLess(text.index("NOTE first"), text.index("STOPPED second\nits reason"))
        self.assertRegex(text, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d NOTE first")
        self.assertEqual(printed(ap.cmd_news), "No news: no report since the last run.\n")
        self.logged(0, "REPORT ANSWER third")
        self.assertIn("ANSWER third", printed(ap.cmd_news))

    def test_nothing_in_a_day_says_so(self):
        self.assertEqual(printed(ap.cmd_news), "No news: no report in the last 24 hours.\n")

    def test_a_merged_line_shows_its_watch_outs_and_an_item_without_result_shows_none(self):
        ap.write(ap.item_file("news-a", "result.json"),
                 json.dumps({"watchOut": ["Set the secret"], "afterMerge": ["Run Y"], "draftBecause": ""}))
        self.logged(1, f"REPORT MERGED news-a {URL} App · A")
        self.logged(1, f"REPORT READY news-b {URL} published App · B")

        lines = printed(ap.cmd_news).splitlines()

        self.assertEqual(lines[1:3], ["  watch out: Set the secret", "  after the merge: Run Y"])
        self.assertEqual(len(lines), 4)


def run_of(number, conclusion="success", status="completed", workflow="checks", at="2026-12-29T11:00:00Z"):
    return {"databaseId": number, "workflowName": workflow, "status": status, "conclusion": conclusion,
            "startedAt": at, "createdAt": at}


def job(conclusion="success", status="completed", name="build", at="2026-12-29T11:00:00Z"):
    return {"name": name, "status": status, "conclusion": conclusion, "startedAt": at}


class Gh:
    """`gh` with a token that may not read checks: the runs, their jobs and the commit statuses it may read."""

    def __init__(self, runs=(), jobs=None, statuses=(), merge_state="CLEAN", error=HIDDEN):
        self.runs, self.jobs, self.statuses = list(runs), jobs or {}, list(statuses)
        self.merge_state, self.error, self.calls = merge_state, error, []

    def __call__(self, args, timeout=120, cwd=None, env=None, flags=0):
        self.calls.append(args)
        if args[1] == "pr":
            if "statusCheckRollup" in args[-1]:
                return 1, "", self.error
            pr = {"url": URL, "headRefOid": SHA, "mergeStateStatus": self.merge_state}
            return 0, json.dumps(pr if args[2] == "view" else [pr]), ""
        if args[1:3] == ["run", "list"]:
            return 0, json.dumps(self.runs), ""
        if args[1:3] == ["run", "view"]:
            return 0, json.dumps({"jobs": self.jobs.get(int(args[3]), [])}), ""
        return 0, json.dumps({"statuses": self.statuses}), ""


class Checks(unittest.TestCase):
    def read(self, gh):
        with unittest.mock.patch.object(ap, "run", gh):
            return ap.gh_pr(URL, ap.PR_STATE)

    def not_green(self, **gh):
        return ap.not_green(self.read(Gh(**gh)))

    def test_passed_checks_are_green(self):
        self.assertEqual(self.not_green(runs=[run_of(1)], jobs={1: [job()]},
                                        statuses=[{"context": "ci", "state": "success"}]), "")

    def test_a_failed_or_running_check_is_not_green(self):
        cases = {"build failure": dict(runs=[run_of(1, "failure")], jobs={1: [job("failure")]}),
                 "build in_progress": dict(runs=[run_of(1, "", "in_progress")], jobs={1: [job("", "in_progress")]}),
                 "ci pending": dict(statuses=[{"context": "ci", "state": "pending"}]),
                 # the jobs listed so far passed, and the run still goes on: a job that needs them is not listed yet
                 "checks in_progress": dict(runs=[run_of(1, "", "in_progress")], jobs={1: [job()]}),
                 "checks failure": dict(runs=[run_of(1, "failure")]),  # a run without jobs counts as one check
                 "checks queued": dict(runs=[run_of(1, "", "queued")])}
        for expected, gh in cases.items():
            with self.subTest(expected):
                self.assertEqual(self.not_green(**gh), expected)

    def test_a_cancelled_run_counts_until_a_later_one_replaces_it(self):
        old = run_of(1, "cancelled", at="2026-12-29T11:00:00Z")
        new = run_of(2, at="2026-12-29T12:00:00Z")
        passed = job(at="2026-12-29T12:00:00Z")
        for name, jobs in (("with jobs", [job("cancelled")]), ("without jobs", [])):
            with self.subTest(name):
                self.assertNotEqual(self.not_green(runs=[old], jobs={1: jobs}), "")
                self.assertEqual(self.not_green(runs=[new, old], jobs={1: jobs, 2: [passed]}), "")

    def test_no_run_at_all_is_no_check(self):
        self.assertEqual(self.not_green(), "")

    def test_unstable_with_only_green_checks_holds_the_merge(self):
        for name, runs in (("green", [run_of(1)]), ("none", [])):
            with self.subTest(name):
                self.assertEqual(self.not_green(runs=runs, jobs={1: [job()]}, merge_state="UNSTABLE"),
                                 "a check this token cannot read unknown")

    def test_another_error_still_fails(self):
        gh = Gh(error="GraphQL: Resource not accessible by personal access token (repository.pullRequest.files)")

        with self.assertRaisesRegex(RuntimeError, "Resource not accessible"):
            self.read(gh)
        self.assertEqual(len(gh.calls), 1)

    def test_open_prs_fills_the_checks_and_prs_says_where_from(self):
        gh = Gh(runs=[run_of(1, "failure")], jobs={1: [job("failure")]})

        with unittest.mock.patch.object(ap, "run", gh):
            prs = ap.open_prs("repo")

        self.assertEqual(ap.not_green(prs[0]), "build failure")
        self.assertTrue(prs[0]["checksFromActions"])
        pr = dict(prs[0], number=9, title="t", headRefName="b", baseRefName="main", files=[])
        with unittest.mock.patch.object(ap, "open_prs", lambda repo: [pr]), \
                unittest.mock.patch.object(ap, "own_repo", lambda repo: False):
            text = printed(lambda: ap.cmd_prs("repo"))
        self.assertIn("checks: 1 failure (from GitHub Actions: this token cannot read checks)", text)


if __name__ == "__main__":
    unittest.main()
