"""Tests for the Windows test's part of the autopilot (addons/windows-test/autopilot.py): what holds a merge, its lines, and
the drafts that wait for another PR. gh is faked; git runs for real on a throwaway repo that stands in for RS.AI.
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
from git_fixture import copy_repos, remove_tree  # noqa: E402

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

    @classmethod
    def setUpClass(cls):
        """The origin and the checkout, built once: each test gets a copy."""
        cls.template = tempfile.mkdtemp(prefix="windows-test-template-")
        cls.addClassCleanup(remove_tree, cls.template)
        cls("commit").build(cls.template)  # any method name: the instance only lends its `git` and `commit`

    def build(self, top):
        """`origin.git` and its checkout `repo` on `feature`, in `top`."""
        origin, self.repo = os.path.join(top, "origin.git"), os.path.join(top, "repo")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", self.repo], check=True)
        self.commit("code.py")
        self.git("remote", "add", "origin", Path(origin).as_posix())
        self.git("push", "-q", "origin", "main")
        self.git("fetch", "-q", "origin")
        self.git("checkout", "-qb", "feature")

    def setUp(self):
        base.MergeAloneTests.setUp(self)
        top = tempfile.mkdtemp(prefix="origin-")
        self.addCleanup(remove_tree, top)
        copy_repos(self.template, top)
        self.origin = os.path.join(top, "origin.git")
        os.rmdir(self.repo)  # the checkout takes the place of this empty folder, whose name is this test's own
        os.rename(os.path.join(top, "repo"), self.repo)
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
        # Reruns of only the failed files, also of another head
        for ref in (f"1800000100-{head[:12]}-main", f"1800000200-{head[:12]}-again-main", "1900000000-000000000000-main"):
            self.git("push", "-q", "origin", f"HEAD:refs/windows-test/pr-7/{ref}")
        self.status(head, "failure", "failed: 1 of 2 runs")
        line = self.lines(*self.candidate(head, "FAILURE"))[0]
        self.assertIn("hand the failure over as a change of this PR", line)
        self.assertIn(f"fetch origin refs/windows-test/pr-7/1800000000-{head[:12]}`", line)
        newest = f"fetch origin refs/windows-test/pr-7/1800000200-{head[:12]}-again-main`"
        self.assertLess(line.index(f"1800000000-{head[:12]}`"), line.index(newest), "the PR's own output first")
        self.assertNotIn("1800000100", line)
        self.assertNotIn("1900000000", line)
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


LINES = [f"line {n}" for n in range(20)]


class TurnTests(unittest.TestCase):
    """A PR that would conflict once another one merges waits for it as a draft."""

    PATCHED = WindowsTestTests.PATCHED
    gh_pr = base.MergeAloneTests.gh_pr
    state = base.MergeAloneTests.state
    open_pr = base.MergeAloneTests.open_pr
    ready_item = base.MergeAloneTests.ready
    git = WindowsTestTests.git
    commit = WindowsTestTests.commit
    status = WindowsTestTests.status
    tearDown = base.MergeAloneTests.tearDown

    @classmethod
    def setUpClass(cls):
        """The repos of WindowsTestTests with three files on main, built once: each test gets a copy."""
        cls.template = tempfile.mkdtemp(prefix="windows-turn-template-")
        cls.addClassCleanup(remove_tree, cls.template)
        one = cls("commit")
        WindowsTestTests.build(one, cls.template)
        for name in ("code.py", "other.py", "notes.md"):
            Path(one.repo, name).write_text("\n".join(LINES) + "\n", encoding="utf-8")
        one.git("checkout", "-q", "main")
        one.git("add", "-A")
        one.git("commit", "-qm", "files")
        one.git("push", "-q", "origin", "main")

    def setUp(self):
        WindowsTestTests.setUp(self)
        ap.ready_pr = lambda repo, url: self.run_fake(["gh", "pr", "ready", url])
        self.s, self.items, self.gh_down, self.ready_down, self.number = self.state(), {}, False, False, 0

    def run_fake(self, args, *rest, **kwargs):
        if args[0] != "gh":
            return self.real_run(args, *rest, **kwargs)
        self.gh_calls.append(args)
        if args[1] == "api":
            found = [s for sha, s in self.statuses.items() if args[2].startswith(f"repos/o/r/commits/{sha}/")]
            return 0, json.dumps(found), ""
        if self.gh_down:
            return 1, "", "HTTP 502"
        if args[1:3] == ["pr", "list"]:
            return 0, json.dumps([pr for pr in self.prs.values() if pr["state"] == "OPEN"]), ""
        if args[1:3] == ["pr", "ready"]:
            if self.ready_down:
                return 1, "", "HTTP 502"
            self.prs[args[3]]["isDraft"] = "--undo" in args
        return 0, "", ""

    def push(self, branch, edits, start="main"):
        """A commit on `branch` that changes line `n` of each file in `edits` ({file: n}), pushed."""
        self.git("checkout", "-qB", branch, start)
        for name, n in edits.items():
            path = Path(self.repo, name)
            lines = path.read_text(encoding="utf-8").splitlines()
            lines[n] += f" by {branch}"
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.git("commit", "-qam", branch)
        self.git("push", "-qf", "origin", branch)
        return self.git("rev-parse", "HEAD")

    def pr(self, name, edits, ours=True, **extra):
        """An open published PR with these edits; `ours`: the autopilot holds it, its chat done. Returns its URL."""
        number = self.number = self.number + 1  # never reused: an item of an earlier case keeps its URL
        url = f"https://github.com/o/r/pull/{number}"
        head = self.push(name, edits)
        self.prs[url] = self.open_pr(url, name, headRefOid=head, number=number, title=name, statusCheckRollup=[], **extra)
        if ours:
            key = self.ready_item(self.s, name, url, name, review=head)
            self.items[url] = self.s["items"][key]
            self.items[url]["chat"] = {"id": name, "stage": "build"}
        return url

    def end_stage(self, url):
        ap.ready(self.s, self.items[url], dict(self.prs[url]))
        return self.items[url].get("turnAfter")

    def look(self, url):
        self.items[url].pop("prChecked", None)
        ap.check_pr(self.s, self.items[url])

    def texts(self, kind):
        return [e["text"] for e in self.s["inbox"] if e["kind"] == kind]

    def merge(self, url):
        """The PR merges into main."""
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "merge", self.prs[url]["headRefName"])
        self.git("push", "-q", "origin", "main")
        self.prs[url].update(state="MERGED", mergeCommit={"oid": self.git("rev-parse", "HEAD")})
        ap.forget_fetch(self.repo)

    def two(self, first=None, second=None):
        """A and B that conflict, B held."""
        a = self.pr("a", first or {"code.py": 1})
        b = self.pr("b", second or {"code.py": 1})
        self.assertEqual(self.end_stage(b), a)
        return a, b

    def test_end_of_stage_a_conflict_drafts_the_pr_and_its_ready_line_names_the_other(self):
        a, b = self.two()
        self.assertTrue(self.prs[b]["isDraft"])
        self.assertFalse(self.prs[a]["isDraft"])
        self.assertEqual(self.texts("READY"), [f"{self.items[b]['key']} {b} waits {ap.label(self.items[b])}: after {a}"])

    def test_end_of_stage_a_pr_of_another_chat_is_waited_for_too(self):
        a = self.pr("a", {"code.py": 1}, ours=False)
        self.assertEqual(self.end_stage(self.pr("b", {"code.py": 1})), a)

    def test_end_of_stage_nothing_holds_the_pr(self):
        cases = {
            "a shared file without a conflict": ({"code.py": 1}, {"code.py": 15}, {}),
            "no shared file": ({"other.py": 1}, {"code.py": 1}, {}),
            "the other is a draft": ({"code.py": 1}, {"code.py": 1}, {"isDraft": True}),
            "the other is from a fork": ({"code.py": 1}, {"code.py": 1}, {"isCrossRepository": True}),
            "the other is not on main": ({"code.py": 1}, {"code.py": 1}, {"baseRefName": "a-base"}),
            "both change docs alone": ({"notes.md": 1}, {"notes.md": 1}, {}),
        }
        for n, (name, (first, second, extra)) in enumerate(cases.items()):
            with self.subTest(name):
                self.prs.clear()
                self.pr(f"a{n}", first, **extra)
                b = self.pr(f"b{n}", second)
                self.assertIsNone(self.end_stage(b))
                self.assertFalse(self.prs[b]["isDraft"])

    def test_end_of_stage_a_pr_that_conflicts_with_main_holds_nobody(self):
        self.pr("a", {"code.py": 1})
        self.push("main", {"code.py": 1})
        b = self.pr("b", {"code.py": 1})
        self.assertIsNone(self.end_stage(b))

    def test_end_of_stage_a_pr_whose_test_passed_is_not_held(self):
        self.pr("a", {"code.py": 1})
        b = self.pr("b", {"code.py": 1})
        self.status(self.prs[b]["headRefOid"], "success")
        self.assertIsNone(self.end_stage(b))

    def test_stuck_a_failed_test_or_an_error_holds_nobody(self):
        for state in ("failure", "error"):
            with self.subTest(state):
                self.prs.clear()
                a = self.pr(f"a-{state}", {"code.py": 1})
                self.status(self.prs[a]["headRefOid"], state)
                self.assertIsNone(self.end_stage(self.pr(f"b-{state}", {"code.py": 1})))

    def test_stuck_a_pass_the_merge_rule_refuses_holds_nobody(self):
        a = self.pr("a", {"code.py": 1})
        self.status(self.prs[a]["headRefOid"], "success", at=ap.now_iso())
        ap.write(ap.item_file(self.items[a]["key"], "result.json"), json.dumps(
            {"stage": "build", "published": True, "reviewClean": self.prs[a]["headRefOid"], "reviewedTo": self.prs[a]["headRefOid"],
             "watchOut": ["Before the merge: set the secret"]}))
        self.assertIsNone(self.end_stage(self.pr("b", {"code.py": 1})))

    def test_stuck_a_pass_is_waited_for_ten_minutes(self):
        for ours in (True, False):
            with self.subTest(ours=ours):
                self.prs.clear()
                a = self.pr(f"a{ours}", {"code.py": 1}, ours=ours)
                self.status(self.prs[a]["headRefOid"], "success", at=ap.now_iso())
                b = self.pr(f"b{ours}", {"code.py": 1})
                self.assertEqual(self.end_stage(b), a)
                self.clock.t += timedelta(minutes=9)
                self.look(b)
                self.assertTrue(self.prs[b]["isDraft"])
                self.clock.t += timedelta(minutes=2)
                self.look(b)
                self.assertFalse(self.prs[b]["isDraft"])
                self.assertNotIn("turnAfter", self.items[b])

    def test_stuck_a_docs_only_pr_is_waited_for_ten_minutes_from_the_start_of_the_wait(self):
        a, b = self.two(first={"notes.md": 1}, second={"notes.md": 1, "code.py": 1})
        self.clock.t += timedelta(minutes=9)
        self.look(b)
        self.assertTrue(self.prs[b]["isDraft"])
        self.clock.t += timedelta(minutes=2)
        self.look(b)
        self.assertFalse(self.prs[b]["isDraft"])

    def test_stuck_a_test_that_is_pending_or_not_begun_is_waited_for(self):
        a, b = self.two()
        for state in (None, "pending"):
            if state:
                self.status(self.prs[a]["headRefOid"], state)
            self.clock.t += timedelta(hours=5)
            self.look(b)
            self.assertTrue(self.prs[b]["isDraft"], state)
            self.assertEqual(self.items[b]["turnAfter"], a)

    def test_stuck_two_docs_only_prs_ahead_are_waited_for_ten_minutes_together(self):
        a1 = self.pr("a1", {"notes.md": 1})
        self.pr("a2", {"notes.md": 1})
        b = self.pr("b", {"notes.md": 1, "code.py": 1})
        self.assertEqual(self.end_stage(b), a1)
        self.clock.t += timedelta(minutes=11)
        self.look(b)
        self.assertFalse(self.prs[b]["isDraft"])

    def test_end_of_stage_when_the_draft_cannot_be_set_the_pr_stays_published(self):
        self.pr("a", {"code.py": 1})
        b = self.pr("b", {"code.py": 1})
        self.ready_down = True
        self.assertIsNone(self.end_stage(b))
        self.assertFalse(self.prs[b]["isDraft"])
        self.assertIn(" published ", self.texts("READY")[0])

    def test_waiting_when_it_cannot_be_published_it_waits_and_one_note_says_so(self):
        a, b = self.two()
        self.prs[a]["state"] = "CLOSED"
        self.ready_down = True
        self.look(b)
        self.look(b)
        self.assertTrue(self.prs[b]["isDraft"])
        self.assertEqual(self.items[b]["turnAfter"], a)
        self.assertEqual(len(self.texts("NOTE")), 1)
        self.assertIn("gh pr ready failed: HTTP 502", self.texts("NOTE")[0])

    def test_waiting_a_pr_that_merges_while_it_waits_forgets_the_wait(self):
        a, b = self.two()
        self.prs[b]["isDraft"] = False  # your yes published it
        self.merge(b)
        self.look(b)
        self.assertNotIn("turnAfter", self.items[b])
        self.assertNotIn("turnSince", self.items[b])

    def test_waiting_the_other_merged_and_the_pr_still_merges_cleanly_it_is_published(self):
        a, b = self.two()
        self.prs[a]["headRefOid"] = self.push("a", {"other.py": 9})  # A starts again: it no longer touches B's line
        self.merge(a)
        self.look(b)
        self.assertFalse(self.prs[b]["isDraft"])
        self.assertEqual(self.s["pending"], [])

    def test_waiting_the_other_was_closed_the_pr_is_published_and_says_so(self):
        a, b = self.two(second={"code.py": 1, "other.py": 1})
        self.push("b", {"other.py": 5}, start="b")  # any head; B still conflicts only through A's line
        self.prs[b]["headRefOid"] = self.git("rev-parse", "HEAD")
        self.prs[a]["state"] = "CLOSED"
        self.look(b)
        self.assertFalse(self.prs[b]["isDraft"])
        self.assertNotIn("turnAfter", self.items[b])
        self.assertEqual(self.texts("READY")[-1], f"{self.items[b]['key']} {b} published {ap.label(self.items[b])}")
        self.assertEqual(self.s["pending"], [])

    def test_waiting_a_merge_reads_the_waiting_pr_at_the_next_tick(self):
        a, b = self.two()
        self.items[b]["prChecked"] = ap.now_iso()
        self.merge(a)
        ap.check_pr(self.s, self.items[a])
        self.assertNotIn("prChecked", self.items[b])

    def test_waiting_a_conflict_with_main_goes_to_the_update_on_the_draft(self):
        a, b = self.two()
        key = self.items[b]["key"]
        self.merge(a)
        self.prs[b]["mergeable"] = "CONFLICTING"
        self.gh_calls.clear()
        self.look(b)
        self.assertEqual([(p["key"], p["from"]) for p in self.s["pending"]], [(key, "change")])
        self.assertNotIn("turnAfter", self.s["pending"][0])
        self.assertTrue(self.prs[b]["isDraft"])
        self.assertFalse([c for c in self.gh_calls if c[1:3] == ["pr", "ready"]])

    def test_waiting_while_github_does_not_know_yet_it_waits(self):
        a, b = self.two()
        self.merge(a)
        for mergeable in ("UNKNOWN", "MERGEABLE"):  # MERGEABLE: stale, git sees the conflict
            self.prs[b]["mergeable"] = mergeable
            self.look(b)
            self.assertTrue(self.prs[b]["isDraft"], mergeable)
            self.assertEqual(self.s["pending"], [])

    def test_waiting_two_for_one_the_second_waits_for_the_first(self):
        a = self.pr("a", {"code.py": 1, "other.py": 1})
        b = self.pr("b", {"code.py": 1, "other.py": 10})
        c = self.pr("c", {"other.py": 1, "code.py": 10})
        self.push("b", {"code.py": 12}, start="b")
        self.prs[b]["headRefOid"] = self.git("rev-parse", "HEAD")
        self.push("c", {"code.py": 12}, start="c")
        self.prs[c]["headRefOid"] = self.git("rev-parse", "HEAD")
        self.prs[b]["isDraft"] = self.prs[c]["isDraft"] = True
        for url in (b, c):
            self.items[url].update(turnAfter=a, turnSince=ap.now_iso())
        self.prs[a]["state"] = "CLOSED"
        self.look(b)
        self.look(c)
        self.assertFalse(self.prs[b]["isDraft"])
        self.assertTrue(self.prs[c]["isDraft"])
        self.assertEqual(self.items[c]["turnAfter"], b)

    def test_round_the_stuck_one_is_updated_as_a_draft_and_then_waits_itself(self):
        a = self.pr("a", {"code.py": 1})
        self.status(self.prs[a]["headRefOid"], "failure")
        b = self.pr("b", {"code.py": 1})
        self.assertIsNone(self.end_stage(b))  # B goes first
        self.merge(b)
        self.prs[a]["mergeable"] = "CONFLICTING"
        self.gh_calls.clear()
        self.look(a)
        self.assertIn(["gh", "pr", "ready", a, "--undo"], self.gh_calls)
        self.assertEqual([p["key"] for p in self.s["pending"]], [self.items[a]["key"]])
        # its update chat takes main in and publishes; meanwhile another PR came that it conflicts with
        c = self.pr("c", {"code.py": 5})
        self.git("checkout", "-q", "a")
        self.git("merge", "-q", "-X", "ours", "-m", "main", "main")
        head = self.push("a", {"code.py": 5}, start="a")
        self.prs[a].update(headRefOid=head, isDraft=False, mergeable="MERGEABLE")
        self.assertEqual(self.end_stage(a), c)
        self.assertTrue(self.prs[a]["isDraft"])

    def test_update_when_the_draft_cannot_be_set_no_update_starts_and_one_note_says_so(self):
        a = self.pr("a", {"code.py": 1})
        self.push("main", {"code.py": 1})
        self.prs[a]["mergeable"] = "CONFLICTING"
        self.ready_down = True
        self.look(a)
        self.look(a)
        self.assertEqual(self.s["pending"], [])
        self.assertNotIn("updatedMain", self.items[a])
        self.assertEqual(len(self.texts("NOTE")), 1)
        self.assertIn("to draft failed (HTTP 502)", self.texts("NOTE")[0])
        self.ready_down = False
        self.look(a)
        self.assertEqual([p["key"] for p in self.s["pending"]], [self.items[a]["key"]])
        self.assertTrue(self.prs[a]["isDraft"])

    def test_update_another_repo_stays_published(self):
        a = self.pr("a", {"code.py": 1})
        self.push("main", {"code.py": 1})
        self.prs[a]["mergeable"] = "CONFLICTING"
        ap.RS = self.origin
        self.look(a)
        self.assertEqual(len(self.s["pending"]), 1)
        self.assertFalse(self.prs[a]["isDraft"])

    def test_lines_prs_and_status_say_what_the_draft_waits_for(self):
        a, b = self.two()
        ap.save(dict(self.s, loop="1"))
        for command, args in ((ap.cmd_prs, (self.repo,)), (ap.cmd_status, ())):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                command(*args)
            self.assertIn(f"waits for {a} to merge first", out.getvalue(), command.__name__)

    def test_merge_refuses_a_waiting_pr_without_your_yes_also_before_its_test(self):
        a, b = self.two()
        item, pr = self.items[b], dict(self.prs[b], mergeStateStatus="BLOCKED")
        why = ap.merge_check(self.s, item, pr, allowed=True)
        self.assertIn(f"it is a draft that waits for {a} to merge first", why)
        self.assertEqual(ap.merge_check(self.s, item, pr, allowed=True, said_yes=True), [])

    def test_waiting_published_by_somebody_else_the_wait_is_over(self):
        a, b = self.two()
        self.prs[b]["isDraft"] = False
        self.gh_calls.clear()
        self.look(b)
        self.assertNotIn("turnAfter", self.items[b])
        self.assertFalse(self.prs[b]["isDraft"])

    def test_switched_off_nothing_is_held_and_a_waiting_draft_is_published(self):
        a, b = self.two()
        os.makedirs(os.path.join(self.repo, "settings"), exist_ok=True)
        Path(self.repo, "settings", "windows-test.off").write_bytes(b"")
        self.assertIsNone(self.end_stage(a))
        self.look(b)
        self.assertFalse(self.prs[b]["isDraft"])

    def test_unreadable_github_nothing_is_drafted_and_a_waiting_draft_stays_with_one_note(self):
        a, b = self.two()
        self.gh_down = True
        self.assertIsNone(self.end_stage(a))
        self.assertFalse(self.prs[a]["isDraft"])
        self.look(b)
        self.look(b)
        self.assertEqual(self.items[b]["turnAfter"], a)
        self.assertEqual(len(self.texts("NOTE")), 1)
        self.gh_down = False
        self.look(b)
        self.assertNotIn(f"turn:{self.items[b]['key']}", self.s["reported"])

    def test_unreadable_git_nothing_is_drafted(self):
        self.pr("a", {"code.py": 1})
        b = self.pr("b", {"code.py": 1})
        self.git("remote", "set-url", "origin", Path(self.origin, "gone").as_posix())
        self.assertIsNone(self.end_stage(b))
        self.assertFalse(self.prs[b]["isDraft"])


if __name__ == "__main__":
    unittest.main()
