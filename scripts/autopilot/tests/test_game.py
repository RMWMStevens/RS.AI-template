"""Tests of game mode: its local time window, build cap, status and command (docs/autopilot.md → Game mode)."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import os
import unittest
import unittest.mock
from datetime import timedelta
from pathlib import Path

import test_autopilot as base

ap = base.ap
tearDownModule = base.tearDownModule


local = base.local_time


class GameTests(unittest.TestCase):
    def setUp(self):
        base.make_folders()
        self.now = local(18)
        self.logged = []
        patch = unittest.mock.patch.multiple(ap, utcnow=lambda: self.now, log=self.logged.append)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.clean_files)
        self.repo = "C:/repo"

    def clean_files(self):
        if base.exists(ap.STATE):
            base.forget(ap.STATE)
        if os.path.exists(ap.WAKE):
            os.remove(ap.WAKE)

    def state(self):
        return {"items": {}, "pending": [], "reported": {}, "inbox": []}

    def record(self, what="now"):
        start, end = ap.game_times(what, self.now)
        return {"from": ap.iso(start), "until": ap.iso(end)}

    def command(self, what):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ap.cmd_game(what)
        return out.getvalue()

    def status(self, state):
        ap.save(state)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), unittest.mock.patch.multiple(
                ap, build_order=lambda: ([], ""), read_open_steps=lambda: [], print_releases=lambda state: None,
                autopilot_chat_line=lambda: ""):
            ap.cmd_status()
        return out.getvalue()

    def test_a_future_game_starts_15_minutes_before_and_ends_at_09_the_next_morning(self):
        self.command("20:00")
        record = ap.load()["game"]
        self.assertEqual(ap.parse_utc(record["from"]).astimezone().strftime("%Y-%m-%d %H:%M"), "2026-12-24 19:45")
        self.assertEqual(ap.parse_utc(record["until"]).astimezone().strftime("%Y-%m-%d %H:%M"), "2026-12-25 09:00")
        for now, active in ((local(19, 44), False), (local(19, 45), True), (local(20), True),
                            (local(8, 59, 25), True), (local(9, 0, 25), False)):
            with self.subTest(now=now):
                self.now = now
                self.assertEqual(ap.game_active(ap.load()), active)

    def test_now_is_active_immediately_and_an_early_game_ends_that_morning(self):
        self.now = local(20)
        output = self.command("now")
        record = ap.load()["game"]
        self.assertTrue(ap.game_active(ap.load()))
        self.assertEqual(ap.hm(record["from"]), "20:00")
        self.assertIn("Game mode is on from 20:00", output)
        self.assertIn("Game mode: on from 20:00", self.status(ap.load()))
        self.assertEqual(ap.parse_utc(record["until"]).astimezone().strftime("%Y-%m-%d %H:%M"), "2026-12-25 09:00")
        self.now = local(8)
        start, end = ap.game_times("08:30", self.now)
        self.assertEqual((start.astimezone().strftime("%H:%M"),
                          end.astimezone().strftime("%Y-%m-%d %H:%M")), ("08:15", "2026-12-24 09:00"))

    def test_a_past_time_means_the_next_day(self):
        self.now = local(21)
        start, end = ap.game_times("20:00", self.now)
        self.assertEqual(start.astimezone().strftime("%Y-%m-%d %H:%M"), "2026-12-25 19:45")
        self.assertEqual(end.astimezone().strftime("%Y-%m-%d %H:%M"), "2026-12-26 09:00")

    def test_the_current_minute_is_not_a_past_time(self):
        self.now = local(20) + timedelta(seconds=5)
        self.command("20:00")
        record = ap.load()["game"]
        self.assertEqual(ap.parse_utc(record["from"]).astimezone().strftime("%Y-%m-%d %H:%M"), "2026-12-24 19:45")
        self.assertTrue(ap.game_active(ap.load()))

    def test_done_ends_the_mode_and_bad_input_changes_nothing(self):
        self.command("now")
        self.assertIn("game", ap.load())
        self.assertIn("Game mode is off", self.command("done"))
        self.assertNotIn("game", ap.load())
        for what in ("tomorrow", "24:00", "20:60"):
            with self.subTest(what=what), self.assertRaises(SystemExit):
                ap.cmd_game(what)
        self.assertNotIn("game", ap.load())

    def test_the_cap_drains_running_work_without_stopping_it_and_keeps_low_memory_separate(self):
        s = self.state()
        s["game"] = self.record()
        s["memory"] = {"low": False}
        new = {"key": "new", "title": "New", "repo": self.repo, "stage": "build", "history": []}
        with unittest.mock.patch.multiple(ap, is_rs=lambda repo: False, small_repo=lambda repo: False,
                                          hold_wait=lambda *args: "", pace_wait=lambda *args: "",
                                          stage_acct=lambda *args: ap.PRIMARY, claude_builds_full=lambda *args: False):
            self.assertEqual(ap.run_cap(s), 1)
            self.assertEqual(ap.build_blocked(s, new), "")
            for n in range(2):
                s["items"][f"w{n}"] = {"key": f"w{n}", "title": f"W{n}", "repo": self.repo,
                                       "stage": "change", "history": []}
            reason = "game mode is on: 1 build or change works at a time"
            self.assertEqual(ap.runs_open(s), 2)
            self.assertEqual(ap.runs_full(s, self.repo), reason)
            self.assertEqual(ap.build_blocked(s, new), reason)
            self.assertEqual(set(s["items"]), {"w0", "w1"})
            s["items"].clear()
            self.assertEqual(ap.build_blocked(s, new), "")
            s["memory"]["low"] = True
            s["game"] = self.record("20:00")  # scheduled, not active yet: memory alone gives the reason
            s["items"]["w0"] = {"key": "w0", "title": "W0", "repo": self.repo, "stage": "change", "history": []}
            self.now = local(18)
            self.assertEqual(ap.runs_full(s, self.repo), "memory is low: 1 build or change works at a time")

    def test_small_repos_count_and_rs_ai_keeps_its_exemption_during_game_mode(self):
        s = self.state()
        s["game"] = self.record()
        with unittest.mock.patch.multiple(ap, is_rs=lambda repo: False, small_repo=lambda repo: True):
            self.assertTrue(ap.takes_places(s, self.repo))
        with unittest.mock.patch.multiple(ap, is_rs=lambda repo: True, small_repo=lambda repo: False):
            self.assertFalse(ap.takes_places(s, self.repo))

    def test_status_shows_scheduled_and_active_windows_and_hides_an_expired_one(self):
        s = self.state()
        s["game"] = self.record("20:00")
        scheduled = self.status(s)
        self.assertIn("Game mode: scheduled from", scheduled)
        self.assertIn("19:45", scheduled)
        self.assertIn("09:00", scheduled)
        self.now = local(19, 45)
        active = self.status(s)
        self.assertIn("Game mode: on from", active)
        self.now = local(9, 0, 25)
        self.assertNotIn("Game mode:", self.status(s))

    def test_the_chat_command_names_the_natural_language_words(self):
        text = Path(ap.COMMAND).read_text(encoding="utf-8")
        for words in ("I'll game at 20:00", "game starts now", "autopilot.py game 20:00",
                      "autopilot.py game now", "autopilot.py game done"):
            self.assertIn(words, text)


if __name__ == "__main__":
    unittest.main()
