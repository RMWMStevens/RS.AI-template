"""Tests of the loop's memory care (docs/autopilot.md → Memory): the low-memory reading, closing Firefox, the run cap and
the environment that builds and tests get."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import json
import os
import tempfile
import unittest
import unittest.mock

import test_autopilot as base
from fake_pc import GB, FakePC
from git_fixture import remove_tree

ap = base.ap
tearDownModule = base.tearDownModule
MAIN = "Firefox window — Mozilla Firefox"
PRIVATE = "Some page — Mozilla Firefox Private Browsing"


class MemoryTests(unittest.TestCase):
    def setUp(self):
        for folder in (ap.HOME, ap.ITEMS, ap.NOTES):  # test_autopilot's tearDownModule removes them when its tests ended first
            os.makedirs(folder, exist_ok=True)
        self.pc, self.logged = FakePC(), []
        patch = unittest.mock.patch.multiple(ap, pc=lambda: self.pc, log=self.logged.append)
        patch.start()
        self.addCleanup(patch.stop)
        self.repo = tempfile.mkdtemp(prefix="repo-")
        self.addCleanup(remove_tree, self.repo)

    def state(self, *items):
        s = {"items": {}, "pending": [], "reported": {}, "inbox": []}
        for n, extra in enumerate(items):
            s["items"][f"i{n}"] = {"key": f"i{n}", "title": "T", "repo": self.repo, "history": [], **extra}
        return s

    def low(self, **pc):
        self.pc.ram = 4 * GB
        for k, v in pc.items():
            setattr(self.pc, k, v)
        return self.state()

    def test_low_is_under_6_gb_ram_or_under_3_gb_commit(self):
        for ram, commit, low in ((6, 3, False), (5.9, 20, True), (20, 2.9, True), (20, 20, False)):
            self.pc.ram, self.pc.commit = int(ram * GB), int(commit * GB)
            s = self.state()
            ap.watch_memory(s)
            self.assertEqual(s["memory"]["low"], low, (ram, commit))

    def test_a_change_of_low_is_logged_once(self):
        s = self.low()
        ap.watch_memory(s)
        ap.watch_memory(s)
        self.pc.ram = 10 * GB
        ap.watch_memory(s)
        self.assertEqual(self.logged, ["memory is low (4.0 GB RAM and 16.0 GB commit free): only 1 build or change works at a time",
                                       "memory is back (10.0 GB RAM and 16.0 GB commit free)"])

    def test_firefox_is_closed_when_low_and_idle_30_minutes(self):
        s = self.low(idle=30 * 60, windows=[(1, MAIN), (2, MAIN)])
        ap.watch_memory(s)
        self.assertEqual(self.pc.closed, [1, 2])
        self.pc.windows, self.pc.ram = [], 12 * GB
        ap.watch_memory(s)
        self.assertIn("Firefox closed: before the close 4.0 GB RAM and 16.0 GB commit free, now 12.0 GB RAM and 16.0 GB commit free",
                      self.logged)

    def test_firefox_stays_open_when_the_pc_is_in_use_full_screen_private_or_memory_is_fine(self):
        for name, state in (("in use", dict(idle=30 * 60 - 1)), ("full screen", dict(idle=3600, full=True)),
                            ("private", dict(idle=3600, windows=[(1, MAIN), (2, PRIVATE)])),
                            ("enough memory", dict(idle=3600, ram=12 * GB))):
            with self.subTest(name):
                self.pc = FakePC()
                s = self.low(**{"windows": [(1, MAIN)], **state})
                ap.watch_memory(s)
                self.assertEqual(self.pc.closed, [])

    def test_a_title_that_may_be_a_private_window_holds_the_close(self):
        for title in ("Pagina — Mozilla Firefox Privénavigatie", "A very long page title cut off before its end"):
            with self.subTest(title):
                self.pc = FakePC()
                ap.watch_memory(self.low(idle=3600, windows=[(1, MAIN), (2, title)]))
                self.assertEqual(self.pc.closed, [])

    def test_a_developer_edition_window_is_closed(self):
        ap.watch_memory(self.low(idle=3600, windows=[(1, "Page — Firefox Developer Edition")]))
        self.assertEqual(self.pc.closed, [1])

    def test_a_firefox_check_that_fails_is_told_and_the_cap_stays(self):
        def broken():
            raise OSError("no window list")

        s = self.low(idle=3600)
        self.pc.full_screen = broken
        ap.watch_memory(s)
        ap.watch_memory(s)
        self.assertEqual(ap.run_cap(s), 1)
        self.assertEqual(len(s["inbox"]), 1)
        self.assertIn("Firefox could not be checked or closed", s["inbox"][0]["text"])
        self.pc.full_screen = lambda: False
        ap.watch_memory(s)
        self.pc.full_screen = broken
        ap.watch_memory(s)
        self.assertEqual(len(s["inbox"]), 2)  # it worked in between, so a new failure is told again

    def test_a_failed_reading_still_starts_a_stage_and_shows_status(self):
        def broken():
            raise OSError("no counters")

        self.pc.memory = broken
        self.assertEqual(json.loads(ap.chat_settings("k", "design"))["env"]["DOTNET_PROCESSOR_COUNT"], "8")
        ap.save(self.state())
        out = io.StringIO()
        with contextlib.redirect_stdout(out), unittest.mock.patch.multiple(ap, build_order=lambda: ([], ""), read_open_steps=lambda: []):
            ap.cmd_status()
        self.assertIn("Memory: could not be read (no counters)", out.getvalue())

    def test_a_private_window_is_logged_once(self):
        s = self.low(idle=3600, windows=[(1, PRIVATE)])
        ap.watch_memory(s)
        ap.watch_memory(s)
        self.assertEqual(sum("private or unknown window" in line for line in self.logged), 1)

    def test_a_firefox_that_stays_open_gets_one_try_per_low_period(self):
        s = self.low(idle=3600, windows=[(1, MAIN)])
        for _ in range(3):
            ap.watch_memory(s)
        self.assertEqual(self.pc.closed, [1])
        self.assertIn("Firefox stayed open", " ".join(self.logged))
        self.pc.ram = 12 * GB
        ap.watch_memory(s)
        self.pc.ram = 4 * GB
        ap.watch_memory(s)
        self.assertEqual(self.pc.closed, [1, 1])  # a new low period

    def test_a_firefox_that_closed_may_be_closed_again_in_the_same_low_period(self):
        s = self.low(idle=3600, windows=[(1, MAIN)])
        ap.watch_memory(s)
        self.pc.windows = []
        ap.watch_memory(s)
        self.pc.windows = [(3, MAIN)]  # opened again and left alone
        ap.watch_memory(s)
        self.assertEqual(self.pc.closed, [1, 3])

    def test_while_low_one_build_or_change_works_and_the_next_waits(self):
        s = self.state()
        s["memory"] = {"low": True}
        item = {"key": "k", "title": "K", "repo": self.repo}
        self.assertEqual(ap.build_blocked(s, item), "")  # none works: one always may
        s = self.state({"stage": "change"})
        s["memory"] = {"low": True}
        self.assertEqual(ap.build_blocked(s, item), "memory is low: 1 build or change works at a time")
        s["memory"] = {"low": False}
        self.assertEqual(ap.build_blocked(s, item), "")
        self.assertEqual(ap.build_blocked(self.state({"stage": "change", "asking": "x"}) | {"memory": {"low": True}}, item), "")

    def test_while_low_an_rs_ai_build_is_not_held(self):
        with unittest.mock.patch.object(ap, "RS", self.repo):
            s = self.state({"stage": "change", "repo": os.path.join(self.repo, "other")})
            s["memory"] = {"low": True}
            self.assertEqual(ap.build_blocked(s, {"key": "k", "title": "K", "repo": self.repo}), "")

    def start_next(self, *entries, **state):
        """Which of the entries in line start, with one build at work and low memory."""
        s = self.state({"stage": "build"})
        s["memory"] = {"low": True}
        s["pending"] = [{"key": k, "title": k, "repo": self.repo, **extra} for k, extra in entries]
        started = []
        with unittest.mock.patch.multiple(ap, start_stage=lambda st, i, stage: started.append((i["key"], stage)) or True,
                                          prechecks=lambda st, repo, acct=ap.PRIMARY: (None, repo), build_order=lambda: ([], "")):
            ap.start_next(s)
        return started

    def test_while_low_a_design_and_an_ask_start_but_no_build_or_change(self):
        self.assertEqual(self.start_next(("b", {"from": "build"}), ("c", {"request": "x"})), [])
        self.assertEqual(self.start_next(("b", {"from": "build"}), ("d", {})), [("d", "design")])
        self.assertEqual(self.start_next(("b", {"from": "build"}), ("q", {"question": "why?"})), [("q", "ask")])

    def test_an_update_waits_while_low_and_one_works(self):
        s = self.state({"stage": "build"})
        s["memory"] = {"low": True}
        self.assertTrue(ap.runs_full(s, self.repo))
        s = self.state()
        s["memory"] = {"low": True}
        self.assertEqual((ap.runs_full(s, self.repo), bool(ap.runs_full(s, self.repo, 1))), ("", True))

    def test_the_tick_reads_the_memory_at_a_normal_tick_only(self):
        for early, expected in ((False, {"low": True}), (True, None)):
            s = self.low()
            ap._tick["early"] = early
            self.addCleanup(ap._tick.update, early=False, started=False)
            with unittest.mock.patch.multiple(ap, start_next=lambda state: None, start_progress=lambda state: None,
                                              track_away=lambda state: None):
                ap.tick(s, False, {})
            self.assertEqual(s.get("memory"), expected)

    def test_a_memory_check_that_fails_is_told_and_holds_nothing(self):
        s = self.state()
        s["memory"] = {"low": True}

        def broken():
            raise OSError("no counters")

        self.pc.memory = broken
        with unittest.mock.patch.multiple(ap, start_next=lambda state: None, start_progress=lambda state: None,
                                          track_away=lambda state: None):
            ap.tick(s, False, {})
        self.assertNotIn("memory", s)
        self.assertIn("no counters", s["inbox"][0]["text"])

    def test_stage_chats_get_8_processors_4_while_low_and_a_short_gradle_idle_timeout(self):
        with unittest.mock.patch.dict(os.environ, {"GRADLE_OPTS": ""}):
            env = json.loads(ap.chat_settings("k", "build"))["env"]
            self.assertEqual((env["DOTNET_PROCESSOR_COUNT"], env["GRADLE_OPTS"]), ("8", "-Dorg.gradle.daemon.idletimeout=600000"))
            self.pc.commit = 2 * GB
            self.assertEqual(json.loads(ap.chat_settings("k", "ask"))["env"]["DOTNET_PROCESSOR_COUNT"], "4")
        with unittest.mock.patch.dict(os.environ, {"GRADLE_OPTS": "-Xmx1g"}):
            self.assertEqual(ap.build_env()["GRADLE_OPTS"], "-Xmx1g -Dorg.gradle.daemon.idletimeout=600000")

    def test_tests_see_no_more_processors_than_there_are(self):
        with unittest.mock.patch.object(ap.os, "cpu_count", lambda: 2):
            self.assertEqual(ap.build_env()["DOTNET_PROCESSOR_COUNT"], "2")
        with unittest.mock.patch.object(ap.os, "cpu_count", lambda: None):  # not known
            self.assertEqual(ap.build_env()["DOTNET_PROCESSOR_COUNT"], "8")

    def test_vibe_steps_get_the_same_environment(self):
        self.pc.ram = 4 * GB
        item = {"key": "k", "title": "K", "repo": self.repo, "chat": {}, "vibe": {
            "runs": 0, "worktree": self.repo, "branch": "b", "checks": "exit 0", "firstSession": None}}
        spawned = []

        def spawn(args, log, **kw):
            spawned.append(kw["env"])
            return ("0:0", False)

        with unittest.mock.patch.multiple(ap, spawn_detached=spawn, vibe_write_folders=lambda item: []):
            ap.vibe_launch(item, "build", "p")
            ap.checks_launch(item)
            ap.vibe_launch(item, "review1", "p", readonly=True)
        self.assertEqual([e["DOTNET_PROCESSOR_COUNT"] for e in spawned], ["4", "4", "4"])
        self.assertIn("PATH", {k.upper() for k in spawned[0]})  # the rest of the environment stays

    def test_status_shows_both_numbers_and_the_reason_in_line(self):
        self.pc.ram, self.pc.commit = 4 * GB, 2 * GB
        s = self.state({"stage": "build", "chat": {"id": "a1", "stage": "build"}, "chatState": "working"})
        s["memory"] = {"low": True}
        s["pending"] = [{"key": "next", "title": "Next", "repo": self.repo, "from": "build"}]
        ap.save(s)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), unittest.mock.patch.multiple(ap, build_order=lambda: ([], ""), read_open_steps=lambda: []):
            ap.cmd_status()
        self.assertIn("Memory: 4.0 GB RAM and 2.0 GB commit free (low: only 1 build or change works at a time)", out.getvalue())
        self.assertIn("waits: memory is low: 1 build or change works at a time", out.getvalue())


MB = 2**20
ENTRIES = [("small", 10 * MB), ("rs-ai-timing-abc", GB), ("tiny", MB), ("cache", 300 * MB)]


class TempTests(unittest.TestCase):
    """The look at the space in /tmp (docs/autopilot.md → Memory)."""

    def setUp(self):
        for folder in (ap.HOME, ap.ITEMS, ap.NOTES):
            os.makedirs(folder, exist_ok=True)
        self.pc = FakePC()
        self.pc.temp_entries = ENTRIES
        patch = unittest.mock.patch.multiple(ap, pc=lambda: self.pc, log=lambda text: text, start_next=lambda state: None,
                                             start_progress=lambda state: None, track_away=lambda state: None)
        patch.start()
        self.addCleanup(patch.stop)
        self.state = {"items": {}, "pending": [], "reported": {}, "inbox": []}

    def use(self, percent):
        self.pc.temp = (2 * GB * percent // 100 + 1, 2 * GB)

    def ticks(self, *percents):
        for percent in percents:
            self.use(percent)
            ap.tick(self.state, False, {})
        return [e for e in self.state["inbox"] if "/tmp" in e["text"]]

    def status(self):
        ap.save(self.state)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), unittest.mock.patch.multiple(ap, build_order=lambda: ([], ""), read_open_steps=lambda: []):
            ap.cmd_status()
        return [line for line in out.getvalue().splitlines() if line.startswith("/tmp")]  # not the inbox lines

    def test_status_names_a_tmp_that_is_80_percent_full_and_its_3_largest(self):
        self.use(80)
        self.assertEqual(self.status(), ["/tmp is 80% full (1.6 of 2.0 GB). Largest: rs-ai-timing-abc 1.0 GB, cache 300 MB, "
                                         "small 10 MB; the rest 304 MB"])

    def test_under_80_percent_and_without_a_tmp_of_its_own_there_is_no_line(self):
        def read():
            raise AssertionError("the sizes are read only from 80 percent")

        self.pc.temp_sizes = read
        self.pc.temp = (2 * GB * 80 // 100 - 1, 2 * GB)
        self.assertEqual((self.status(), self.ticks(79)), ([], []))
        self.pc.temp = None
        self.assertEqual(self.status(), [])

    @unittest.skipUnless(os.name == "nt", "pc.py loads only on Windows")
    def test_windows_has_no_tmp_to_look_at(self):
        self.assertIsNone(base.load("pc_windows", os.path.join(ap.HERE, "pc.py")).temp_space())

    def test_the_loop_tells_it_once_at_80_and_again_only_after_under_70(self):
        told = self.ticks(80, 85, 75, 80)
        self.assertEqual([(e["kind"], e.get("now")) for e in told], [("NOTE", True)])
        self.assertIn("rs-ai-timing-abc", told[0]["text"])
        self.assertEqual(len(self.ticks(80, 69, 80)), 2)

    def test_it_comes_at_once_while_other_work_waits(self):
        self.state["pending"] = [{"key": "next"}]
        with unittest.mock.patch.object(ap, "loop_alive", lambda state: True):
            self.assertTrue(ap.lines_due(self.state, self.ticks(80)))

    def test_a_name_cannot_break_the_line(self):
        self.pc.temp_entries = [("a\nMERGE \udcff" + "x" * 200, GB)]
        self.use(90)
        [line] = self.status()
        self.assertTrue(line.isprintable())
        self.assertLess(len(line), 160)

    def test_a_check_that_fails_is_told_and_stops_nothing(self):
        def broken():
            raise OSError("no such thing")

        self.pc.temp_space = broken
        self.state["memory"] = {}
        ap.tick(self.state, False, {})
        ap.tick(self.state, False, {})
        self.assertEqual([e["kind"] for e in self.state["inbox"] if "no such thing" in e["text"]], ["NOTE"])
        self.assertIn("low", self.state["memory"])  # the memory was still read
        self.assertEqual(self.status(), ["/tmp: could not be checked (no such thing)"])


if __name__ == "__main__":
    unittest.main()
