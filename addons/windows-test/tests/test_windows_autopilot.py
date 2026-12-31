"""Tests for the Windows test's part of the autopilot (addons/windows-test/autopilot.py): R5, R6, R7, R12 and R13. gh is
faked; git runs for real on a throwaway repo that stands in for RS.AI.
Run from the RS.AI folder: python hooks/tests/run_parallel.py
"""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts" / "autopilot" / "tests"))
import test_autopilot as base  # noqa: E402
from git_fixture import remove_tree  # noqa: E402

ap = base.ap
os.environ.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
                  GIT_COMMITTER_EMAIL="t@example.invalid")
URL = "https://github.com/o/r/pull/7"


class WindowsTestTests(unittest.TestCase):
    PATCHED = base.MergeAloneTests.PATCHED + ("RS",)
    gh_pr = base.MergeAloneTests.gh_pr
    state = base.MergeAloneTests.state
    open_pr = base.MergeAloneTests.open_pr
    ready = base.MergeAloneTests.ready

    def setUp(self):
        base.MergeAloneTests.setUp(self)
        self.origin = tempfile.mkdtemp(prefix="origin-")
        self.addCleanup(remove_tree, self.origin)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.origin], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", self.repo], check=True)
        self.commit("code.py")
        self.git("remote", "add", "origin", Path(self.origin).as_posix())
        self.git("push", "-q", "origin", "main")
        self.git("fetch", "-q", "origin")
        self.git("checkout", "-qb", "feature")
        self.statuses, self.gh_calls, self.real_run = {}, [], self.saved["run"]
        ap.run = self.run_fake
        ap.RS = self.repo

    tearDown = base.MergeAloneTests.tearDown

    def git(self, *args):
        return subprocess.run(["git", "-C", self.repo, *args], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, name):
        path = Path(self.repo, name)
        path.write_text((path.read_text(encoding="utf-8") if path.exists() else "") + "x\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", name)
        return self.git("rev-parse", "HEAD")

    def run_fake(self, args, *rest, **kwargs):
        if args[0] != "gh":
            return self.real_run(args, *rest, **kwargs)
        self.gh_calls.append(args)
        found = [s for sha, s in self.statuses.items() if args[2].startswith(f"repos/o/r/commits/{sha}/")]
        return 0, json.dumps(found), ""

    def status(self, sha, state, text="", at="2026-12-08T03:00:00Z"):
        self.statuses[sha] = {"context": "Windows test", "state": state, "description": text, "created_at": at}

    def candidate(self, head, rollup=None, **extra):
        """The state, the item and the PR at `head`, ready to merge but for the Windows test."""
        s = self.state()
        s["awaySince"] = ap.now_iso()
        key = self.ready(s, "Feature", URL, "feature", review=head)
        checks = [] if rollup is None else [{"context": "Windows test", "state": rollup}]
        pr = self.open_pr(URL, "feature", headRefOid=head, statusCheckRollup=checks, **extra)
        return s, s["items"][key], pr

    def why(self, head, rollup=None, said_yes=False, **extra):
        s, item, pr = self.candidate(head, rollup, **extra)
        return ap.merge_check(s, item, pr, allowed=True, said_yes=said_yes)

    def test_a_pass_merges(self):
        head = self.commit("code.py")
        self.status(head, "success", "passed")
        self.assertEqual(self.why(head, "SUCCESS"), [])

    def test_every_other_state_is_refused_and_named_and_your_yes_passes(self):
        head = self.commit("code.py")
        for state in (None, "pending", "failure", "error"):
            self.statuses.clear()
            if state:
                self.status(head, state, "some words")
            extra = {"mergeStateStatus": "UNSTABLE"} if state else {}
            why = self.why(head, state and state.upper(), **extra)
            self.assertEqual(len(why), 1, why)
            self.assertIn(f"has not passed ({state or 'none'}", why[0])
            self.assertEqual(self.why(head, state and state.upper(), said_yes=True, **extra), [], state)

    def test_another_check_that_failed_still_holds(self):
        head = self.commit("code.py")
        self.status(head, "success")
        s, item, pr = self.candidate(head, "SUCCESS", mergeStateStatus="UNSTABLE")
        pr["statusCheckRollup"].append({"name": "build", "status": "COMPLETED", "conclusion": "FAILURE"})
        why = "; ".join(ap.merge_check(s, item, pr, allowed=True))
        self.assertIn("UNSTABLE", why)
        self.assertIn("build failure", why)

    def test_docs_alone_need_no_test(self):
        head = self.commit("README.md")
        self.assertEqual(self.why(head), [])
        self.assertEqual(self.gh_calls, [])

    def test_a_pass_holds_over_docs_only(self):
        tested = self.commit("code.py")
        self.status(tested, "success")
        head = self.commit("README.md")
        self.assertEqual(self.why(head), [])
        self.status(head, "pending", "testing on Windows")
        self.assertEqual(self.why(head, "PENDING", mergeStateStatus="UNSTABLE"), [])
        self.status(head, "failure", "failed: 1 of 2 runs")  # the runner tests the docs commit again
        self.assertEqual(self.why(head, "FAILURE", mergeStateStatus="UNSTABLE"), [])
        later = self.commit("code.py")
        self.assertIn("has not passed (none)", self.why(later)[0])

    def test_another_repo_is_as_before(self):
        head = self.commit("code.py")
        ap.RS = self.origin
        self.assertEqual(self.why(head), [])

    def lines(self, s, item, pr, kind="WINDOWS"):
        ap.offer_merge(s, item, pr)
        return [e["text"] for e in s["inbox"] if e["kind"] == kind]

    def test_a_pass_gives_one_line(self):
        head = self.commit("code.py")
        self.status(head, "success")
        s, item, pr = self.candidate(head, "SUCCESS")
        self.lines(s, item, pr)
        lines = self.lines(s, item, pr)
        self.assertEqual(len(lines), 1)
        self.assertIn(f"passed at {head[:7]}", lines[0])
        self.assertIn(f"`merge {item['key']} --allowed`", lines[0])

    def test_a_failure_says_how_to_read_the_output(self):
        head = self.commit("code.py")
        self.git("push", "-q", "origin", f"HEAD:refs/windows-test/pr-7/1700000000-{head[:12]}")
        self.git("push", "-q", "origin", f"HEAD:refs/windows-test/pr-7/1800000000-{head[:12]}")
        self.status(head, "failure", "failed: 1 of 2 runs")
        line = self.lines(*self.candidate(head, "FAILURE"))[0]
        self.assertIn("hand the failure over as a change of this PR", line)
        self.assertIn(f"fetch origin refs/windows-test/pr-7/1800000000-{head[:12]}`", line)
        self.status(head, "failure", "failed: 1 of 2 runs; main fails too")
        self.assertIn("hand over a fix for main", self.lines(*self.candidate(head, "FAILURE"))[0])

    def test_one_note_after_two_hours_without_a_result(self):
        head = self.commit("code.py")
        s, item, pr = self.candidate(head)
        self.assertEqual(self.lines(s, item, pr, "NOTE"), [])
        self.clock.t += timedelta(hours=1)
        self.assertEqual(self.lines(s, item, pr, "NOTE"), [])
        self.clock.t += timedelta(hours=1, minutes=1)
        self.lines(s, item, pr, "NOTE")
        notes = self.lines(s, item, pr, "NOTE")
        self.assertEqual(len(notes), 1)
        self.assertIn("the PC set no status", notes[0])

    def test_a_new_test_is_asked_with_the_label_and_the_old_result_no_longer_counts(self):
        head = self.commit("code.py")
        self.git("remote", "set-url", "origin", "https://github.com/o/r.git")
        self.git("update-ref", "refs/remotes/origin/main", "main")
        ap._fetched[ap.fetch_key(self.repo)] = ap.time.monotonic()  # no real fetch from github.com
        self.addCleanup(ap.forget_fetch, self.repo)
        self.status(head, "failure", "failed: 1 of 2 runs")
        s, item, pr = self.candidate(head, "FAILURE")
        self.assertEqual(len(self.lines(s, item, pr)), 1)
        ap.save(s)
        for what in (item["key"], item["pr"]):
            ap.save(s)
            with contextlib.redirect_stdout(io.StringIO()):
                ap.cmd_windows_test(what)
            self.assertEqual(self.gh_calls[-1], ["gh", "api", "-X", "POST", "repos/o/r/issues/7/labels", "-f",
                                                 "labels[]=windows-test-again"])
            asked = ap.load()
            found = asked["items"][item["key"]]
            self.assertEqual(ap.windows_result(found, head), ("pending", "a new test was asked for"), what)
            self.assertFalse([key for key in asked["reported"] if key.startswith("windows:")], what)

    def test_switched_off_no_merge_waits_no_line_comes_and_the_command_says_how_to_turn_it_on(self):
        head = self.commit("feature.py")
        s, item, pr = self.candidate(head)
        os.makedirs(os.path.join(self.repo, "settings"), exist_ok=True)
        switch = Path(self.repo, "settings", "windows-test.off")
        self.assertTrue([why for why in ap.merge_check(s, item, pr) if "Windows test" in why])

        switch.write_bytes(b"")
        self.assertFalse([why for why in ap.merge_check(s, item, pr) if "Windows test" in why])
        ap.windows_report(s, item, pr)
        self.assertFalse([key for key in s["reported"] if key.startswith("windows:")])
        self.assertNotIn("windowsWait", item)
        ap.save(s)
        with self.assertRaises(SystemExit) as stopped:
            ap.cmd_windows_test(item["key"])
        self.assertIn("addons/windows-test/README.md → Set it up", str(stopped.exception))

    def test_the_label_goes_on_no_other_repo(self):
        self.git("remote", "set-url", "origin", "https://github.com/o/r.git")
        ap.save(self.state())
        for what in ("https://github.com/o/other/pull/1", "nothing"):
            self.assertRaises(SystemExit, ap.cmd_windows_test, what)
        self.assertEqual(self.gh_calls, [])


if __name__ == "__main__":
    unittest.main()
