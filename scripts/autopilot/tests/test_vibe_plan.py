"""Tests of scripts/vibe_plan.py, the reader of Vibe's plan usage for the status line, against a fake `vibe-acp`
(fake_vibe_acp.py), and of the loop's call of it. Every text and number is synthetic."""
import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import subprocess
import sys
import tempfile
import time
import types
import unittest
import unittest.mock
from datetime import datetime, timedelta
from pathlib import Path

import test_autopilot as base
from git_fixture import remove_tree  # noqa: E402  test_autopilot put hooks/tests on the path

ap = base.ap
tearDownModule = base.tearDownModule  # importing test_autopilot made its temp folders
HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parents[1] / "vibe_plan.py"
plan = base.load("vibe_plan_under_test", str(SCRIPT))

MONTH = "Vibe plan: 42% used, resets on 19 Jan 2027."
WEEK = MONTH + "\n- Week: 7% used, resets Mon 11 Jan 09:00."
NOW = datetime(2027, 1, 8, 12, 0)
MONTH_RESET, WEEK_RESET = datetime(2027, 1, 19).timestamp(), datetime(2027, 1, 11, 9, 0).timestamp()
# The texts of Vibe's acp/commands/controller.py that hold no number
NO_NUMBER = ("Sign in to Mistral to see your Vibe plan usage.",
             "No Vibe plan usage to show. It needs a Vibe plan and a Mistral model.",
             "Your API key is billed per use, so there is no Vibe plan usage to show.",
             "Codestral keys have no Vibe plan usage to show.",
             "Vibe plan usage only counts Mistral models. Switch to a Mistral model to see it.",
             "Couldn't read your Team plan usage. Your admin can see it.",
             "Couldn't read your Vibe plan usage. Try again in a moment.",
             "")


class ParseTests(unittest.TestCase):
    def test_the_month_alone_and_with_a_week(self):
        month = {"percent": 42, "resets": MONTH_RESET}
        for text, usage in ((MONTH, {"month": month}),
                            ("Vibe plan: 0% used.", {"month": {"percent": 0}}),
                            ("Vibe plan: 100% used, resets on 1 Feb 2027. Vibe Code is paused until it resets.",
                             {"month": {"percent": 100, "resets": datetime(2027, 2, 1).timestamp()}}),
                            (WEEK, {"month": month, "week": {"percent": 7, "resets": WEEK_RESET}}),
                            (MONTH + "\n- Week: starts with your next request.", {"month": month, "week": {"percent": 0}}),
                            (MONTH + "\n- Week: 100% used. Vibe Code is paused until it resets.",
                             {"month": month, "week": {"percent": 100}})):
            with self.subTest(text=text):
                self.assertEqual(plan.parse(text, NOW), usage)

    def test_a_week_reset_names_no_year_so_the_nearest_one_is_meant(self):
        for text, now, reset in (("3 Jan 09:00", datetime(2026, 12, 30, 12), datetime(2027, 1, 3, 9)),
                                 ("30 Dec 09:00", datetime(2027, 1, 1, 12), datetime(2026, 12, 30, 9))):
            with self.subTest(text=text):
                self.assertEqual(plan.week_reset(text, now), reset)

    def test_a_text_without_a_number_fails_with_that_text(self):
        for text in NO_NUMBER:
            with self.subTest(text=text), self.assertRaises(plan.ReadFailed) as failed:
                plan.parse(text)
            self.assertEqual(str(failed.exception), text or "/usage gave no text")


class ReadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="vibe-plan-"))
        self.addCleanup(remove_tree, self.tmp)
        self.folder = self.tmp / "autopilot"
        self.folder.mkdir()
        self.plan_file, self.log = self.tmp / "plan.json", self.tmp / "acp.log"
        fake = HERE / "fake_vibe_acp.py"
        launcher = self.tmp / ("vibe-acp.cmd" if os.name == "nt" else "vibe-acp")
        launcher.write_text(f'@"{sys.executable}" "{fake}" %*\r\n' if os.name == "nt" else f'#!/bin/sh\nexec "{sys.executable}" "{fake}"\n')
        launcher.chmod(0o755)
        env = unittest.mock.patch.dict(os.environ, {"VIBE_ACP_BIN": str(launcher), "FAKE_ACP_PLAN": str(self.plan_file),
                                                    "FAKE_ACP_LOG": str(self.log), "MISTRAL_API_KEY": "synthetic-key",
                                                    "RS_AUTOPILOT_HOME": str(self.folder)})
        env.start()
        self.addCleanup(env.stop)
        self.answer(MONTH)

    def answer(self, text="", mode="ok"):
        self.plan_file.write_text(json.dumps({"text": text, "mode": mode}), encoding="utf-8")

    def records(self):
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def saved(self):
        return json.loads((self.folder / "usage.vibe.json").read_text(encoding="utf-8"))

    def run_script(self, *args):
        p = subprocess.run([sys.executable, "-I", str(SCRIPT), "--folder", str(self.folder), *args], capture_output=True,
                           text=True, encoding="utf-8", timeout=60)
        return p.returncode, p.stdout.strip(), p.stderr

    def test_a_read_saves_the_numbers_and_asks_only_for_usage_without_a_key(self):
        self.answer(WEEK)
        self.assertEqual(self.run_script("--quiet"), (0, "", ""))
        saved = self.saved()
        self.assertEqual((saved["month"]["percent"], saved["week"]["percent"]), (42, 7))
        self.assertAlmostEqual(saved["at"], time.time(), delta=60)
        records = self.records()
        self.assertEqual([r["method"] for r in records], ["initialize", "session/new", "session/prompt"])
        self.assertEqual(records[2]["params"]["prompt"], [{"type": "text", "text": "/usage"}])
        self.assertEqual({r["key"] for r in records}, {None})
        self.assertEqual(os.path.normcase(records[1]["params"]["cwd"]), os.path.normcase(str(self.folder)))
        self.assertEqual(sorted(os.listdir(self.folder)), ["usage.vibe.json"])

    def test_the_status_line_shows_what_was_read(self):
        reset = datetime.now() + timedelta(days=20)  # it leaves out a month past its reset
        self.answer(f"Vibe plan: 42% used, resets on {reset.day} {reset:%b %Y}.")
        self.run_script("--quiet")
        line = subprocess.run([sys.executable, "-I", str(HERE.parents[1] / "statusline.py")],
                              input=json.dumps({"context_window": {"total_input_tokens": 1000}}), capture_output=True,
                              text=True, encoding="utf-8", check=True, env={**os.environ, "USERPROFILE": str(self.tmp), "HOME": str(self.tmp)})
        self.assertEqual(line.stdout.strip(), "1K context \u00b7 Vibe: 42%")

    def test_a_run_by_hand_prints_the_numbers(self):
        self.answer(WEEK)
        self.assertEqual(self.run_script()[:2], (0, "month 42%, week 7%"))

    def test_a_failed_read_keeps_the_last_file_and_is_logged_once_until_one_works(self):
        self.run_script("--quiet")
        last = self.saved()
        for text, mode, why in ((NO_NUMBER[0], "ok", NO_NUMBER[0]), ("", "error", "synthetic failure"),
                                ("", "exit", "ended before it answered session/prompt: config broken: synthetic")):
            with self.subTest(mode=mode):
                self.answer(text, mode)
                code, out, err = self.run_script("--quiet")
                self.assertEqual((code, err), (1, ""))
                self.assertIn(f"vibe plan usage: could not read it (", out)
                self.assertIn(why, out)
                self.assertEqual(self.run_script("--quiet"), (1, "", ""))
                self.assertIn("Not logged again", out)
                by_hand = self.run_script()[1]  # by hand it says it each time, without the words about the log
                self.assertIn(why, by_hand)
                self.assertNotIn("Not logged again", by_hand)
                self.assertEqual(self.saved(), last)
                self.answer(MONTH)
                self.assertEqual(self.run_script("--quiet"), (0, "", ""))
                last = self.saved()

    def test_a_read_that_hangs_ends_at_the_time_limit_with_its_whole_process_tree(self):
        self.answer(mode="hang")
        real = time.monotonic

        def monotonic():
            """Past the limit once the fake logged its child: the read has then had its whole limit, on a fast or a loaded PC."""
            if self.log.exists() and any("child" in r for r in self.records()):
                return real() + plan.TIME_LIMIT + 1
            return real()

        started = real()
        with unittest.mock.patch.object(plan, "time", types.SimpleNamespace(monotonic=monotonic, time=time.time)), \
                unittest.mock.patch.object(plan, "CLOSE_LIMIT", 1), self.assertRaises(plan.ReadFailed) as failed:
            plan.read_usage(str(self.folder))
        self.assertLess(real() - started, 30)
        self.assertIn(f"no answer to session/prompt within {plan.TIME_LIMIT} seconds", str(failed.exception))
        child = next(r["child"] for r in self.records() if "child" in r)
        for _ in range(50):
            if not ap.pid_alive(str(child)):
                break
            time.sleep(0.1)
        self.assertFalse(ap.pid_alive(str(child)))
        self.assertFalse((self.folder / "usage.vibe.json").exists())

    def test_without_vibe_acp_it_says_how_to_get_it(self):
        with unittest.mock.patch.object(plan, "acp_command", lambda: None), self.assertRaises(plan.ReadFailed) as failed:
            plan.read_usage(str(self.folder))
        self.assertIn("uv tool install mistral-vibe", str(failed.exception))


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="vibe-plan-"))
        self.addCleanup(remove_tree, self.tmp)
        self.spawned, self.alive = [], {"1:1"}
        self.state = {"items": {"a": {"stage": "build", "vibe": {"phase": "build", "pid": "1:1", "last": {}}}}}

    def call(self, at):
        with unittest.mock.patch.object(plan.time, "time", lambda: at):
            plan.loop_read(self.state, str(self.tmp), lambda token: token in self.alive, self.spawned.append)
        return len(self.spawned)

    def test_every_15_minutes_while_a_run_is_at_work_and_once_after_the_last_one_ended(self):
        start = 1_800_000_000
        self.assertEqual(self.call(start), 1)
        self.assertEqual(self.call(start + 60), 1)
        self.assertEqual(self.call(start + 899), 1)
        self.assertEqual(self.call(start + 900), 2)
        self.alive.clear()
        self.assertEqual(self.call(start + 960), 3)  # once after it ended, also a minute after a read
        self.assertEqual(self.call(start + 1020), 3)
        self.assertEqual(self.call(start + 9000), 3)
        self.alive.add("1:1")
        self.assertEqual(self.call(start + 9060), 4)
        self.assertEqual(self.spawned[0], [str(SCRIPT), "--folder", str(self.tmp), "--quiet"])

    def test_a_run_that_starts_soon_after_a_read_waits_its_turn(self):
        start = 1_800_000_000
        self.call(start)
        self.alive.clear()
        self.call(start + 60)
        self.alive.add("1:1")
        self.assertEqual(self.call(start + 120), 2)
        self.assertEqual(self.call(start + 960), 3)

    def test_with_no_vibe_run_the_state_stays_as_it_was(self):
        self.alive.clear()
        self.assertEqual(self.call(1_800_000_000), 0)
        self.assertNotIn("vibeUsage", self.state)

    def test_the_checks_alone_and_a_claude_review_are_no_vibe_run(self):
        for run in ({"phase": "checks", "pid": "1:1", "last": {}}, {"phase": "review1", "pid": "1:1", "last": {"claude": True}}):
            with self.subTest(run=run):
                self.state["items"]["a"]["vibe"] = run
                self.assertEqual(self.call(1_800_000_000), 0)

    def test_a_vibe_check_counts_until_it_ends(self):
        check = self.tmp / "vibe-checks" / "key" / "20270101-0100-build-proof-x"
        check.mkdir(parents=True)
        (self.tmp / "vibe-checks" / "key.json").write_text("{}", encoding="utf-8")
        (check / "pid").write_text("1:1", encoding="utf-8")
        self.assertTrue(plan.at_work({"items": {}}, str(self.tmp), lambda t: t in self.alive))
        self.assertFalse(plan.at_work({"items": {}}, str(self.tmp), lambda t: False))
        (check / "run").mkdir()
        (check / "run" / "exit.json").write_text("{}", encoding="utf-8")
        self.assertFalse(plan.at_work({"items": {}}, str(self.tmp), lambda t: t in self.alive))

    def test_a_review_round_on_vibe_counts_until_it_ends(self):
        self.state = {"items": {}}
        review = self.tmp / "reviews" / "r1"
        review.mkdir(parents=True)
        (review / "pid").write_text("1:1", encoding="utf-8")
        self.assertFalse(plan.at_work(self.state, str(self.tmp), lambda t: t in self.alive))  # a Claude round: no vibe folder
        (review / "vibe").mkdir()
        self.assertTrue(plan.at_work(self.state, str(self.tmp), lambda t: t in self.alive))
        self.assertFalse(plan.at_work(self.state, str(self.tmp), lambda t: False))
        for ended in (review / "vibe" / "exit.json", review / "result.json"):
            with self.subTest(ended=ended.name):
                ended.write_text("{}", encoding="utf-8")
                self.assertFalse(plan.at_work(self.state, str(self.tmp), lambda t: t in self.alive))
                ended.unlink()


class LoopTests(unittest.TestCase):
    """The autopilot's one call: read_vibe_plan, from cmd_loop."""

    def setUp(self):
        os.makedirs(ap.HOME, exist_ok=True)
        saved = {n: getattr(ap, n) for n in ("spawn_detached", "pid_alive", "tick", "has_work", "read_vibe_plan")}
        for name, value in saved.items():
            self.addCleanup(setattr, ap, name, value)

    def test_it_starts_the_reader_detached_with_the_autopilots_folder_and_log(self):
        started = []
        ap.spawn_detached = lambda args, log_file: (started.append((args, log_file)), ("7:1", True))[1]
        ap.pid_alive = lambda token: token == "1:1"
        base.READ_VIBE_PLAN({"items": {"a": {"vibe": {"phase": "build", "pid": "1:1", "last": {}}}}})
        self.assertEqual(started, [([ap.PYTHON, "-I", ap.VIBE_PLAN, "--folder", ap.HOME, "--quiet"], ap.LOG)])
        self.assertEqual(Path(ap.VIBE_PLAN), SCRIPT)

    def test_a_reader_that_cannot_start_is_logged_and_waits_its_turn(self):
        def fail(args, log_file):
            raise OSError("synthetic")

        ap.spawn_detached, ap.pid_alive = fail, lambda token: True
        state = {"items": {"a": {"vibe": {"phase": "build", "pid": "1:1", "last": {}}}}}
        before = base.MEMORY.files.get(ap.LOG, "").count("vibe plan usage")
        base.READ_VIBE_PLAN(state)
        base.READ_VIBE_PLAN(state)
        self.assertEqual(base.MEMORY.files.get(ap.LOG, "").count("vibe plan usage") - before, 1)

    def test_the_loop_calls_it_once_per_tick_before_it_may_end(self):
        ap.save({"items": {}, "pending": [], "reported": {}, "inbox": [], "loop": str(os.getpid())})
        calls = []
        ap.tick = lambda state, first, progress: calls.append("tick")
        ap.read_vibe_plan = lambda state: calls.append("read")
        ap.has_work = lambda state: calls.append("has_work")
        ap.cmd_loop(first=False)
        self.assertEqual(calls, ["tick", "read", "has_work"])


if __name__ == "__main__":
    unittest.main()
