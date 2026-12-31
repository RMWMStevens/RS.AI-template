"""Tests of which builds and changes take one of the places (docs/autopilot.md → Builds at once), which wait for a place or
for a merge, and of loading a module once. Every name is synthetic."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import os
import tempfile
import threading
import unittest
import unittest.mock
from datetime import timedelta
from pathlib import Path

import test_autopilot as base
from git_fixture import remove_tree

ap = base.ap
tearDownModule = base.tearDownModule
URL = "https://github.com/o/r/pull/3"


class Places(unittest.TestCase):
    def setUp(self):
        ap._small.clear()
        for folder in (ap.HOME, ap.ITEMS, ap.NOTES):  # test_autopilot's tearDownModule removes them when its tests ended first
            os.makedirs(folder, exist_ok=True)
        self.big, self.small = self.repo(), self.repo("Test memory: 0.6 GB (peak of the checks, build included)")
        self.spawned, self.started, self.prs = [], [], {}
        patch = unittest.mock.patch.multiple(
            ap, own_repo=lambda repo: True, notes_readme=lambda repo: os.path.join(repo, "README.md"), gh_pr=self.gh_pr,
            spawn_detached=self.spawn, prechecks=lambda state, repo, acct=ap.PRIMARY: (None, repo),
            build_order=lambda: ([], ""), start_stage=self.start_stage, build_env=dict)
        patch.start()
        self.addCleanup(patch.stop)

    def repo(self, *lines):
        folder = tempfile.mkdtemp(prefix="repo-")
        self.addCleanup(remove_tree, folder)
        Path(folder, "README.md").write_text("\n".join(("# Notes", "", *lines, "")), encoding="utf-8")
        return folder

    def gh_pr(self, url, fields=None):
        return self.prs[url]

    def spawn(self, args, log_file, stdout=None, env=None, cwd=None):
        self.spawned.append(args)
        return "0:0", False

    def start_stage(self, state, item, stage):
        self.started.append((item["key"], stage))
        state["items"][item["key"]] = item
        item["stage"] = stage
        return True

    def state(self, *items, **extra):
        s = {"items": {}, "pending": [], "reported": {}, "inbox": [], **extra}
        for item in items:
            s["items"][item["key"]] = item
        return s

    def item(self, key, repo=None, stage="build", **extra):
        return {"key": key, "title": key, "repo": repo or self.big, "stage": stage, "history": [], **extra}

    def working(self, count, repo=None):
        return [self.item(f"w{n}", repo, "change") for n in range(count)]  # changes: the limit of 3 Claude builds stays out

    def vibe(self, key, phase, repo=None, **v):
        """A Vibe build at `phase`, with what `vibe_launch` reads."""
        self.addCleanup(remove_tree, ap.item_file(key, ""))
        os.makedirs(ap.item_file(key, ""), exist_ok=True)
        repo = repo or self.big
        return self.item(key, repo, chat={"id": f"vibe-{key}", "vibe": True, "stage": "build"},
                         vibe={"phase": phase, "runs": 1, "worktree": repo, "branch": "b", "checks": "exit 0", "firstSession": None, **v})

    def phases(self):
        return [args[3] for args in self.spawned]


class MeasureTests(Places):
    """The `Test memory:` line the loop writes from the memory peak of the checks."""

    def keep(self, state, repo, gb):
        ap.keep_peak(state, self.vibe("m", "checks", repo), {"checks": {"ran": True, "ok": bool(gb), **({"peakGb": gb} if gb else {})}})

    def readme(self, repo):
        return Path(repo, "README.md").read_bytes().decode("utf-8")

    def line(self, gb):
        return f"Test memory: {gb} GB (measured {ap.local_now().date().isoformat()})"

    def notes(self, state):
        return [e["text"] for e in state["inbox"] if e["kind"] == "NOTE"]

    def test_a_repo_with_no_line_gets_one_and_a_note(self):
        repo, s = self.repo("## Builder checks", "", "Builder checks: exit 0", "", "## Other"), self.state()
        self.assertFalse(ap.small_repo(repo))
        self.keep(s, repo, 0.6)
        self.assertIn(f"Builder checks: exit 0\r\n{self.line(0.6)}\r\n\r\n## Other",
                      self.readme(repo).replace("\r\n", "\n").replace("\n", "\r\n"))
        self.assertTrue(ap.small_repo(repo))
        self.assertEqual(len(self.notes(s)), 1)
        self.assertIn("is small", self.notes(s)[0])
        self.keep(s, repo, 0.7)  # the same side of 1 GB: no second note
        self.assertIn(self.line(0.7), self.readme(repo))
        self.assertEqual(len(self.notes(s)), 1)

    def test_a_note_comes_only_across_1_gb_and_the_line_endings_stay(self):
        repo, s = self.repo(), self.state()
        Path(repo, "README.md").write_bytes(b"# Notes\r\n\r\nTest memory: 1 GB (by hand)\r\nAfter.\r\n")
        self.keep(s, repo, 1.0)
        self.assertEqual((self.readme(repo), self.notes(s)), (f"# Notes\r\n\r\n{self.line(1.0)}\r\nAfter.\r\n", []))
        self.keep(s, repo, 1.1)
        self.assertEqual(self.readme(repo), f"# Notes\r\n\r\n{self.line(1.1)}\r\nAfter.\r\n")
        self.assertIn("is big", self.notes(s)[0])

    def test_the_line_goes_right_after_the_checks_command(self):
        repo, s = self.repo(), self.state()
        Path(repo, "README.md").write_bytes(b"# Notes\r\n\r\nBuilder checks: exit 0\r\nMore.\r\n\r\n## Other\r\n")
        self.keep(s, repo, 2.6)
        self.assertEqual(self.readme(repo), f"# Notes\r\n\r\nBuilder checks: exit 0\r\n{self.line(2.6)}\r\nMore.\r\n\r\n## Other\r\n")

    def test_a_measure_that_failed_is_logged(self):
        repo, s, logged = self.repo(), self.state(), []
        with unittest.mock.patch.object(ap, "log", logged.append):
            ap.keep_peak(s, self.vibe("m", "checks", repo), {"checks": {"ran": True, "ok": True, "peakError": "synthetic"}})
        self.assertEqual(logged, ["m: the memory of the checks is not measured: synthetic"])
        self.assertEqual(self.notes(s), [])

    def test_a_measure_runs_with_no_date_or_one_of_30_days_ago_and_once_per_stage(self):
        def flag(line, **v):
            return ap.measure_flag(self.vibe("m", "checks", self.repo(line), **v))

        def ago(days):
            return f"Test memory: 0.6 GB (measured {(ap.local_now() - timedelta(days=days)).date().isoformat()})"

        for line, due in (("", True), ("Test memory: 0.6 GB", True), (ago(0), False), (ago(29), False), (ago(30), True),
                          ("Test memory: 0.6 GB (measured 2026-13-01)", False)):
            with self.subTest(line):
                self.assertEqual(flag(line), ["--measure"] if due else [])
        self.assertEqual(flag("", measureTried=True), [])
        for patched in ({"own_repo": lambda r: False}, {"is_rs": lambda r: True}):
            with unittest.mock.patch.multiple(ap, **patched):
                self.assertEqual(flag(""), [])

    def test_a_measure_that_worked_or_failed_is_not_tried_again_in_the_stage(self):
        for checks, tried in (({"peakGb": 0.5}, True), ({"peakError": "synthetic"}, True), ({"ok": True}, None)):
            item = self.vibe("m", "checks", self.repo())
            ap.keep_peak(self.state(), item, {"checks": checks})
            self.assertEqual(item["vibe"].get("measureTried"), tried)

    def test_a_run_with_no_measure_writes_nothing(self):
        repo, s = self.repo(), self.state()
        before = self.readme(repo)
        self.keep(s, repo, None)  # a failed run or a failed measure: no peak
        ap.keep_peak(s, self.vibe("m", "checks", repo), {})
        self.assertEqual(self.readme(repo), before)
        self.assertEqual(self.notes(s), [])

    def test_a_readme_that_cannot_be_written_stops_nothing(self):
        for make in (lambda p: p.write_bytes(b"\xff\xfe not utf-8"), lambda p: p.unlink()):
            repo, s = self.repo(), self.state()
            make(Path(repo, "README.md"))
            self.keep(s, repo, 0.5)
            self.assertEqual(self.notes(s), [])
            self.assertIn("did not get", base.MEMORY.read(ap.LOG).splitlines()[-1])

    def test_a_checks_run_of_the_loop_is_measured_once(self):
        repo = self.repo()
        item = self.vibe("v", "checks", repo)
        item["vibe"]["run"] = os.path.join(ap.item_file("v", ""), "run")
        ap.write(os.path.join(ap.item_file("v", ""), "item.json"), "{}")
        os.makedirs(item["vibe"]["run"], exist_ok=True)
        ap.write(os.path.join(item["vibe"]["run"], "exit.json"), '{"checks": {"ran": true, "ok": true, "peakGb": 0.4}}')
        s = self.state(item)
        with unittest.mock.patch.multiple(ap, head_of=lambda i: "abc", vibe_finalize=lambda state, i: None):
            ap.vibe_checked(s, item)
            ap.vibe_checked(s, item)  # the publish failed: the step runs again
        self.assertEqual(len(self.notes(s)), 1)
        self.assertIn(self.line(0.4), self.readme(repo))


class PlaceTests(Places):
    def test_a_repo_is_small_only_with_a_test_memory_line_of_1_gb_or_less(self):
        for line, small in (("Test memory: 0.6 GB", True), ("Test memory: 1 GB", True), ("test memory: 0.9 gb, measured", True),
                            ("Test memory: 3.1 GB", False), ("Test memory: unknown", False), ("", False),
                            ("Its Test memory: 0.5 GB", False)):
            with self.subTest(line):
                self.assertEqual(ap.small_repo(self.repo(line)), small)
        with unittest.mock.patch.object(ap, "own_repo", lambda repo: False):
            self.assertFalse(ap.small_repo(self.small), "a repo that is not mine is big")

    def test_a_repos_notes_are_read_once_per_tick(self):
        with unittest.mock.patch.object(ap, "read_small", return_value=True) as read:
            self.assertTrue(ap.small_repo(self.small) and ap.small_repo(self.small))
        self.assertEqual(read.call_count, 1)

    def test_a_small_repo_takes_no_place_and_never_waits_for_one(self):
        s = self.state(*self.working(3))
        self.assertEqual(ap.build_blocked(s, self.item("new")), "3 builds and changes of big repos work or wait for a place")
        self.assertEqual(ap.build_blocked(s, self.item("new", self.small)), "")
        self.assertEqual(ap.build_blocked(self.state(*self.working(3, self.small)), self.item("new")), "")
        self.assertEqual(ap.runs_open(self.state(*self.working(3, self.small))), 0)

    def test_the_limit_of_3_claude_builds_neither_counts_nor_holds_a_small_repo(self):
        builds = [self.item(f"c{n}", held=True) for n in range(3)]  # held: they take no place, but they are open
        with unittest.mock.patch.object(ap, "stage_acct", lambda state, item, stage: ap.PRIMARY):
            s = self.state(*builds)
            self.assertEqual(ap.build_blocked(s, self.item("new")), "3 Claude builds of big repos are open")
            self.assertEqual(ap.build_blocked(s, self.item("new", self.small)), "")
            small = self.state(*(self.item(f"c{n}", self.small) for n in range(3)))
            self.assertEqual(ap.build_blocked(small, self.item("new")), "")
            s["pending"] = [{"key": key, "title": key, "repo": repo, "from": "build"} for key, repo in (("b", self.big), ("s", self.small))]
            ap.start_next(s)
            ap.start_next(s)
            self.assertEqual((self.started, [e["key"] for e in s["pending"]]), ([("s", "build")], ["b"]))

    def test_a_vibe_item_in_a_review_takes_no_place(self):
        for phase, extra, holds in (("review1", {}, False), ("review2", {}, False), ("build", {"reviewWait": "usage"}, False),
                                    ("fix1", {}, True), ("build", {}, True), ("checks", {}, True)):
            with self.subTest(phase=phase, **extra):
                self.assertEqual(ap.runs_open(self.state(self.vibe("v", phase, **extra))), 1 if holds else 0)

    def test_while_memory_is_low_small_repos_take_places_too_and_reviews_do_not(self):
        s = self.state(*self.working(1, self.small), memory={"low": True})
        self.assertEqual(ap.build_blocked(s, self.item("new", self.small)), "memory is low: 1 build or change works at a time")
        s = self.state(self.vibe("v", "review1"), memory={"low": True})
        self.assertEqual(ap.build_blocked(s, self.item("new", self.small)), "")

    def test_a_fix_run_waits_while_3_big_builds_work(self):
        item = self.vibe("v", "review1")
        s = self.state(*self.working(3), item)
        ap.vibe_next(s, item, {"phase": "fix1", "prompt": "fix it"})
        self.assertEqual((self.spawned, item["vibe"]["queued"]["phase"]), ([], "fix1"))
        self.assertEqual(ap.runs_open(s), 3, "it takes none while it waits")

    def test_a_fix_run_of_a_small_repo_never_waits(self):
        item = self.vibe("v", "review1", self.small)
        ap.vibe_next(self.state(*self.working(3), item), item, {"phase": "fix1", "prompt": "fix it"})
        self.assertEqual((len(self.spawned), item["vibe"].get("queued")), (1, None))

    def test_a_waiting_fix_run_starts_before_a_new_build_and_survives_a_restart_of_the_loop(self):
        item = self.vibe("v", "review1")
        s = self.state(*self.working(3), item)
        ap.vibe_next(s, item, {"phase": "fix1", "prompt": "fix it"})
        del s["items"]["w0"]  # a place comes free
        s["pending"] = [{"key": "new", "title": "new", "repo": self.big, "from": "build"}]
        ap.start_next(s)
        self.assertEqual(self.started, [], "the place is the waiting run's")
        ap.save(s)
        self.addCleanup(base.forget, ap.STATE)
        s = ap.load()
        item = s["items"]["v"]
        ap.vibe_check(s, item, True)
        self.assertEqual((item["vibe"]["phase"], item["vibe"].get("queued")), ("fix1", None))
        self.assertEqual(Path(item["vibe"]["last"]["prompt"] and item["vibe"]["run"], "prompt.md").read_text(encoding="utf-8"), "fix it")
        ap.start_next(s)
        self.assertEqual(self.started, [], "3 work again")

    def test_the_run_that_waited_longest_goes_first(self):
        first, second = self.vibe("z", "review1"), self.vibe("a", "review1")
        s = self.state(*self.working(3), first, second)
        for item, ago in ((first, 2), (second, 1)):
            with unittest.mock.patch.object(ap, "now_iso", lambda: ap.iso(ap.utcnow() - timedelta(minutes=ago))):
                ap.vibe_next(s, item, {"phase": "fix1", "prompt": "p"})
        del s["items"]["w0"]
        ap.vibe_check(s, second, False)
        self.assertEqual(self.spawned, [])
        ap.vibe_check(s, first, False)
        self.assertEqual(len(self.spawned), 1)

    def test_the_checks_after_a_review_wait_for_a_place_too(self):
        item = self.vibe("v", "review1")
        s = self.state(*self.working(3), item)
        ap.vibe_next(s, item, {})
        self.assertEqual(self.spawned, [])
        del s["items"]["w0"]
        ap.vibe_check(s, item, False)
        self.assertEqual((self.phases(), item["vibe"]["phase"]), (["checks"], "checks"))

    def test_a_waiting_run_whose_start_fails_keeps_waiting(self):
        item = self.vibe("v", "review1")
        s = self.state(*self.working(3), item)
        ap.vibe_next(s, item, {"phase": "fix1", "prompt": "p"})
        del s["items"]["w0"]
        with unittest.mock.patch.object(ap, "spawn_detached", side_effect=OSError("no memory")):
            ap.vibe_check(s, item, False)
        self.assertEqual(item["vibe"]["queued"]["phase"], "fix1")
        ap.vibe_check(s, item, False)
        self.assertEqual((len(self.spawned), item["vibe"].get("queued")), (1, None))

    def test_a_held_item_with_a_waiting_run_holds_no_new_build_back(self):
        item = self.vibe("v", "review1")
        s = self.state(*self.working(3), item)
        ap.vibe_next(s, item, {"phase": "fix1", "prompt": "p"})
        item["held"] = "needs you"
        del s["items"]["w0"]
        self.assertEqual(ap.build_blocked(s, self.item("new")), "")


class WaitsForTests(Places):
    def note(self, *lines):
        fd, path = tempfile.mkstemp(suffix=".md", dir=ap.NOTES)
        os.close(fd)
        self.addCleanup(os.remove, path)
        Path(path).write_text("\n".join(("# Note", "", "## Feature", *lines, "", "## Plan", "- Waits for: not read here", "")),
                              encoding="utf-8")
        return path

    def line(self, state, key, *lines, repo=None):
        state["pending"].append({"key": key, "title": key, "repo": repo or self.big, "from": "build", "note": self.note(*lines)})
        return state["pending"][-1]

    def notes(self, state):
        return [e["text"] for e in state["inbox"] if e["kind"] == "NOTE"]

    def test_the_waits_for_lines_under_feature_name_a_url_or_a_feature(self):
        path = self.note(f"- Waits for: {URL} (the schema)", "Waits for: `Other feature`.", "**Waits for:** k-2",
                         "- Waits for: nothing")
        self.assertEqual(ap.waits_named(path), [URL, "Other feature", "k-2"])
        self.assertEqual(ap.waits_named(""), [])

    def test_a_build_waits_in_line_without_a_place_until_the_pr_has_merged(self):
        s = self.state()
        e = self.line(s, "new", f"- Waits for: {URL}")
        self.prs[URL] = {"state": "OPEN"}
        ap.start_next(s)
        self.assertEqual((self.started, e["waitsOn"], self.notes(s)), ([], [URL], []))
        self.prs[URL] = {"state": "MERGED"}
        s["waits"][URL]["at"] = ap.iso(ap.utcnow() - timedelta(seconds=ap.PR_CHECK + 1))
        ap.start_next(s)
        self.assertEqual(self.started, [("new", "build")])

    def test_status_names_what_a_build_waits_for(self):
        s = self.state()
        self.line(s, "new", f"- Waits for: {URL}")
        self.prs[URL] = {"state": "OPEN"}
        ap.start_next(s)
        ap.save(s)
        self.addCleanup(base.forget, ap.STATE)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ap.cmd_status()
        self.assertIn(f"waits for {URL}", out.getvalue())

    def test_a_build_waits_for_a_feature_named_by_its_title_until_that_one_merged(self):
        other = self.item("other-key", stage="ready", title="Sign in", pr=URL)
        s = self.state(other)
        self.line(s, "new", "- Waits for: sign IN")
        ap.start_next(s)
        self.assertEqual(self.started, [])
        other["stage"] = "merged"
        ap.start_next(s)
        self.assertEqual(self.started, [("new", "build")])

    def test_a_wait_that_cannot_end_by_itself_is_told_once_and_holds_the_build(self):
        s = self.state(self.item("gone", stage="dropped"))
        self.line(s, "a", "- Waits for: Nothing of that name")
        self.line(s, "b", "- Waits for: gone")
        self.line(s, "c", f"- Waits for: {URL}")
        self.prs[URL] = {"state": "CLOSED"}
        ap.start_next(s)
        ap.start_next(s)
        self.assertEqual(self.started, [])
        texts = " | ".join(self.notes(s))
        self.assertEqual(len(self.notes(s)), 3, texts)
        for part in ("knows no feature `Nothing of that name`", "`gone` is dropped", f"{URL} was closed without a merge"):
            self.assertIn(part, texts)

    def test_a_wait_on_a_reverted_pr_is_told_and_ends_once_its_fix_merged(self):
        reverted = self.item("sign-in", stage="merged", title="Sign in", pr=URL, revert={"sha": "abc", "fix": "fix"})
        for name in (URL, "Sign in"):
            with self.subTest(name):
                fix = self.item("fix", stage="build")
                s = self.state(reverted, fix)
                self.line(s, "new", f"- Waits for: {name}")
                ap.start_next(s)
                self.assertEqual(self.started, [])
                self.assertIn("was reverted, and its fix has not merged", self.notes(s)[0])
                fix["stage"] = "merged"
                ap.start_next(s)
                self.assertEqual(self.started, [("new", "build")])
                self.started.clear()

    def test_a_revert_without_a_kept_fix_key_ends_the_wait_once_the_fix_merged(self):
        reverted = self.item("sign-in", stage="merged", title="Sign in", pr=URL, mergeCommit="abc1234def",
                             revert={"sha": "abc"})
        fix = self.item(ap.fix_key_of(reverted), stage="merged")
        s = self.state(reverted, fix)
        self.line(s, "new", f"- Waits for: {URL}")
        ap.start_next(s)
        self.assertEqual(self.started, [("new", "build")])

    def test_a_finished_design_that_waits_takes_no_feature_place(self):
        design = self.item("d", stage="design", buildWait="x", note=self.note(f"- Waits for: {URL}"),
                           chat={"id": "c1", "stage": "design"})
        s = self.state(design)
        self.prs[URL] = {"state": "OPEN"}
        ap.start_next(s)
        self.assertEqual((self.started, design["waitsOn"]), ([], [URL]))
        with unittest.mock.patch.object(ap, "limits", lambda acct=ap.PRIMARY: {"maxWorking": 1, "maxOpen": 1, "maxUpdates": None}):
            self.assertTrue(ap.feature_room(s))

    def test_a_feature_that_waited_for_a_merge_goes_to_the_front_of_its_repos_part_of_the_line(self):
        item = self.item("stopped", stage="stopped", stoppedStage="build", note="n")
        s = self.state(item, pending=[{"key": "x", "title": "x", "repo": self.small}, {"key": "y", "title": "y", "repo": self.big}])
        with unittest.mock.patch.object(ap, "end_process", lambda chat: (0, "", "")):
            ap.hand_over_again(s, item, after=URL)
        self.assertEqual([p["key"] for p in s["pending"]], ["x", "stopped", "y"])


class LoadModuleTests(unittest.TestCase):
    def test_a_second_thread_never_gets_a_half_loaded_module(self):
        folder = tempfile.mkdtemp(prefix="module-")
        self.addCleanup(remove_tree, folder)
        path = os.path.join(folder, "slow.py")
        Path(path).write_text("import time\ntime.sleep(0.3)\nREADY = True\n", encoding="utf-8")
        self.addCleanup(ap._modules.pop, "slow_synthetic", None)
        got = []
        threads = [threading.Thread(target=lambda: got.append(getattr(ap.load_module("slow_synthetic", path), "READY", False)))
                   for _ in range(2)]
        threads[0].start()
        threading.Event().wait(0.1)
        threads[1].start()
        for t in threads:
            t.join()
        self.assertEqual(got, [True, True])


if __name__ == "__main__":
    unittest.main()
