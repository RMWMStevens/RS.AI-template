"""Tests of the balancing of builds between Vibe and Claude: a build or change that would go to Vibe starts on Claude while
Vibe's plan is far ahead of its window and the account is under its weekly target. Chats, the Vibe build and the read of
Vibe's plan are faked; every number is synthetic."""
import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import time
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone

import test_autopilot as base

ap = base.ap
tearDownModule = base.tearDownModule  # importing test_autopilot made its temp folders
VIBE_USAGE = os.path.join(ap.HOME, "usage.vibe.json")
DAY = 24 * 3600
ON_DAY_4 = 3 * DAY  # a week that resets in 3 days: 57% of it has passed
# The account's week in these tests: it resets on Wednesday 6 Jan 2027 at 03:00
RESET = datetime(2027, 1, 6, 3, 0)
THURSDAY = datetime(2026, 12, 31, 12, 0)  # 20% of that week has passed: today's target


class Balance(unittest.TestCase):
    """What the balancing tests share. It holds no test, so another module can subclass it."""
    state, pending, facts = base.LoopTests.state, base.LoopTests.pending, base.LoopTests.facts
    status_text = base.LoopTests.status_text

    def setUp(self):
        for folder in (ap.HOME, ap.ITEMS, ap.NOTES):  # test_autopilot's tearDownModule removes them when its tests ended first
            os.makedirs(folder, exist_ok=True)
        base.LoopTests.setUp(self)
        ap.prechecks = lambda state, repo, acct=ap.PRIMARY: (None, repo)
        ap._gh_ok["at"] = time.time()
        self.addCleanup(self.cleanup)
        base.log_in(self, "me@example.com")
        self.readme = os.path.join(self.repo, "README.md")
        self.write_readme("Builder checks: exit 0\n")
        self.note = os.path.join(self.repo, "20261224-note.md")
        ap.write(self.note, "# Note\n")
        saved = {n: getattr(ap, n) for n in ("notes_readme", "start_vibe")}
        for n, v in saved.items():
            self.addCleanup(setattr, ap, n, v)
        ap.notes_readme, ap.own_repo = lambda repo: self.readme, lambda repo: True
        self.vibe_started = []
        ap.start_vibe = lambda state, item, stage: self.vibe_started.append((item["key"], stage)) or True
        self.clock(THURSDAY)

    def tearDown(self):
        base.LoopTests.tearDown(self)

    def cleanup(self):
        for path in (VIBE_USAGE, ap.usage_file()):
            if base.exists(path):
                base.forget(path)

    def clock(self, local):
        """The time now: a local time."""
        moment = local.astimezone(timezone.utc)
        ap.utcnow = lambda: moment
        self.now = moment.timestamp()

    def write_readme(self, text):
        with open(self.readme, "w", encoding="utf-8") as f:
            f.write(text)

    def item(self, **extra):
        """A build that is at work."""
        return {"key": "k-two", "title": "Two", "repo": self.repo, "stage": "build",
                "chat": {"id": "0a1b2c3d", "sessionId": "s-1", "stage": "build"}, **extra}

    # --- the readings ---

    def vibe(self, week=None, month=None, week_in=ON_DAY_4, month_in=20 * DAY, age=60):
        """usage.vibe.json as scripts/vibe_plan.py writes it; a reset `*_in` seconds from now. The reading is `age` seconds
        old, by the real clock."""
        usage = {"at": time.time() - age}
        for name, percent, resets_in in (("week", week, week_in), ("month", month, month_in)):
            if percent is not None:
                usage[name] = {"percent": percent, "resets": self.now + resets_in}
        ap.write(VIBE_USAGE, json.dumps(usage))

    def work(self, percent, resets=RESET, five=None, acct=ap.PRIMARY):
        """The reading of the account that takes balanced builds, as the status line writes it."""
        data = {"at": time.time() - 60, "sevenDay": {"percent": percent, "resetsAt": resets.astimezone().timestamp()}}
        if five is not None:
            data["fiveHour"] = {"percent": five, "resetsAt": self.now + 3600}
        ap.write(ap.usage_file(acct), json.dumps(data))

    # --- a start ---

    def start(self, state=None, **extra):
        """Puts one entry in line, starts it, and returns (the state, `claude` or `vibe`, the item)."""
        state = state or self.state()
        claude, vibe = len(self.fake.started), len(self.vibe_started)
        key = self.pending(state, extra.pop("title", f"Feature {claude + vibe}"), **{"from": "build", "note": self.note, **extra})
        ap.start_next(state)
        who = "claude" if len(self.fake.started) > claude else "vibe" if len(self.vibe_started) > vibe else None
        return state, who, state["items"].get(key)

    def builder(self, **extra):
        return self.start(**extra)[1]


class BalanceTests(Balance):
    def test_vibe_ahead_and_the_account_under_its_target_builds_on_claude(self):
        self.vibe(week=70)
        self.work(10)
        state, who, item = self.start()
        line = "runs on Claude, balancing: Vibe 70% used at 57% of its week, account 10%, target today 20%"
        self.assertEqual((who, ap.account_of(item), item["balanced"]), ("claude", ap.PRIMARY, line))
        self.assertNotIn("account", item["chat"])
        self.assertEqual([(e["kind"], e["text"]) for e in state["inbox"]], [("NOTE", f"{ap.label(item)}: the build {line}")])
        self.assertIn("NOTE", ap.HELD_KINDS)  # it does not wake me
        self.assertIn(line, self.status_text(state))

    def test_vibe_on_pace_or_behind_stays_on_vibe(self):
        self.work(10)
        for percent, who in ((20, "vibe"), (57, "vibe"), (62, "vibe"), (63, "claude")):  # 57.1% of the week has passed
            with self.subTest(percent=percent):
                self.vibe(week=percent)
                self.assertEqual(self.builder(), who)

    def test_the_window_of_vibe_with_the_higher_lead_counts(self):
        self.vibe(week=60, month=80)  # the month resets in 20 days of about 30: far further ahead than the week
        self.work(10)
        item = self.start()[2]
        self.assertIn("Vibe 80% used", item["balanced"])
        self.assertIn("of its month", item["balanced"])

    def test_the_target_is_the_share_of_the_week_that_has_passed(self):
        self.assertIsNone(ap.work_target(ap.PRIMARY), "no reading")
        self.work(30)
        self.assertEqual(ap.work_target(ap.PRIMARY), (30, 20))
        self.clock(datetime(2027, 1, 2, 12))
        self.assertEqual(ap.work_target(ap.PRIMARY), (30, 48))
        self.clock(datetime(2027, 1, 6, 4))
        self.assertIsNone(ap.work_target(ap.PRIMARY), "the reading's week is over")
        for name, now, percent, who in (("under the target", THURSDAY, 19, "claude"),
                                        ("at the target", THURSDAY, 20, "vibe"),
                                        ("Saturday, under", datetime(2027, 1, 2, 12), 47, "claude"),
                                        ("Saturday, at", datetime(2027, 1, 2, 12), 48, "vibe")):
            with self.subTest(name):
                self.clock(now)
                self.vibe(week=80)
                self.work(percent)
                self.assertEqual(self.builder(), who)

    def test_a_new_week_starts_at_the_reset(self):
        with self.subTest("before the reset: the old week, almost all of it passed"):
            self.clock(datetime(2027, 1, 6, 2, 0))
            self.vibe(week=80)
            self.work(70)
            item = self.start()[2]
            self.assertIn("account 70%, target today 99%", item["balanced"])
        with self.subTest("after the reset, the old reading: no usable one"):
            self.clock(datetime(2027, 1, 6, 4, 0))
            self.vibe(week=80)
            self.assertEqual(self.builder(), "vibe")
        with self.subTest("after the reset, a reading of the new week"):
            self.work(0, resets=RESET + timedelta(days=7))
            item = self.start()[2]
            self.assertIn("target today 1%", item["balanced"])
            self.work(1, resets=RESET + timedelta(days=7))
            self.assertEqual(self.builder(), "vibe")

    def test_the_account_must_be_usable(self):
        self.vibe(week=80)
        with self.subTest("at the usage stop"):
            self.work(10, five=96)
            self.assertEqual(self.builder(), "vibe")
        with self.subTest("paused at the usage limit"):
            self.work(10)
            state = {**self.state(), "limitHit": ap.now_iso()}
            self.assertEqual(self.start(state)[1], "vibe")
        self.assertEqual(self.builder(), "claude")

    def test_without_a_usable_reading_it_builds_as_without_this_rule(self):
        for name, write in (("no Vibe reading", lambda: self.work(10)),
                            ("no account reading", lambda: self.vibe(week=80)),
                            ("a Vibe reading over a day old", lambda: (self.work(10), self.vibe(week=80, age=DAY + 60))),
                            ("Vibe's windows past their reset",
                             lambda: (self.work(10), self.vibe(week=95, week_in=-60, month=95, month_in=-60))),
                            ("the account's week past its reset",
                             lambda: (self.work(10, resets=THURSDAY - timedelta(hours=1)), self.vibe(week=80))),
                            ("a reading without reset times", lambda: (self.work(10), ap.write(VIBE_USAGE, json.dumps(
                                {"at": time.time(), "month": {"percent": 99}}))))):
            with self.subTest(name):
                self.cleanup()
                write()
                self.assertEqual(self.builder(), "vibe")

    def test_usage_past_the_plan_still_counts(self):
        self.vibe(month=104)
        self.work(10)
        self.assertIn("Vibe 104% used", self.start()[2]["balanced"])

    def test_a_week_past_its_reset_leaves_the_month(self):
        self.vibe(week=95, week_in=-60, month=80)
        self.work(10)
        self.assertIn("of its month", self.start()[2]["balanced"])

    def test_an_explicit_builder_wins(self):
        self.vibe(week=80)
        self.work(10)
        self.assertEqual(self.builder(builder="vibe"), "vibe")
        logged = base.MEMORY.read(ap.LOG) or ""
        state, who, item = self.start(builder="claude")
        self.assertEqual((who, item.get("balanced")), ("claude", None))
        self.assertEqual([e["kind"] for e in state["inbox"]], [])
        self.assertIn("REPORT SONNET BUILD", (base.MEMORY.read(ap.LOG) or "")[len(logged):])
        self.write_readme("Builder checks: exit 0\nBuilder: claude: synthetic reason\n")
        logged = base.MEMORY.read(ap.LOG) or ""
        state, who, item = self.start()
        self.assertEqual((who, item.get("balanced"), state["inbox"]), ("claude", None, []))
        self.assertNotIn("SONNET BUILD", (base.MEMORY.read(ap.LOG) or "")[len(logged):])

    def test_with_no_claude_place_vibe_takes_it_and_the_last_place_is_taken(self):
        self.vibe(week=80)
        self.work(10)
        for open_builds, who in ((ap.MAX_BUILDS - 1, "claude"), (ap.MAX_BUILDS, "vibe")):
            with self.subTest(open_builds=open_builds):
                state = self.state()
                state["items"] = {f"k{n}": {**self.item(), "key": f"k{n}", "asking": True} for n in range(open_builds)}
                self.assertEqual(self.start(state)[1], who)

    def test_a_change_and_the_build_of_a_finished_design_balance_too(self):
        self.vibe(week=80)
        self.work(10)
        state, who, item = self.start(**{"from": "change", "request": "synthetic change", "pr": "https://github.com/o/r/pull/7"})
        self.assertEqual((who, item["stage"]), ("claude", "change"))
        self.assertIn("balancing", item["balanced"])
        state = self.state()
        design = {"key": "k-design", "title": "Designed", "repo": self.repo, "stage": "design", "buildWait": True,
                  "note": self.note, "history": [], "chat": {"id": "0a1b2c3d", "stage": "design"}}
        state["items"]["k-design"] = design
        ap.write_on("k-design")  # its folder, as at the hand-over
        ap.start_next(state)
        self.assertEqual((design["stage"], "balancing" in design["balanced"]), ("build", True))

    def test_each_start_decides_again(self):
        self.vibe(week=10)
        self.work(10)
        state, who, item = self.start(balanced="a line of the start before")
        self.assertEqual((who, item.get("balanced")), ("vibe", None))

    # --- far ahead of the window, or used up ---

    def test_a_used_up_window_builds_on_claude_until_its_reset_also_past_the_target(self):
        self.work(45)  # over today's target of 20
        self.vibe(week=100, age=3 * DAY)
        logged = base.MEMORY.read(ap.LOG) or ""
        state, who, item = self.start()
        self.assertEqual((who, ap.account_of(item)), ("claude", ap.PRIMARY))
        self.assertEqual(item["balanced"], "runs on Claude: Vibe's week is used up until Sun 03 Jan 12:00")
        self.assertEqual([e["kind"] for e in state["inbox"]], ["NOTE"], "no SONNET BUILD line")
        self.assertNotIn("SONNET BUILD", (base.MEMORY.read(ap.LOG) or "")[len(logged):])
        self.vibe(week=100, week_in=-60)
        self.assertEqual(self.builder(), "vibe", "after the reset")

    def test_a_used_up_window_waits_for_the_account_and_an_explicit_builder_wins(self):
        self.vibe(week=100)
        self.work(99)
        ap.prechecks = self.saved["prechecks"]  # the real one: it holds a start at the account's usage stop
        with unittest.mock.patch.object(ap, "repo_checks", lambda repo: None):
            self.assertIsNone(self.builder(selfQueued=True))
            self.assertEqual(self.builder(builder="vibe"), "vibe")

    def test_from_30_points_ahead_a_new_feature_i_asked_for_starts_on_claude(self):
        self.work(40)  # over today's target: no balancing
        self.vibe(week=88)
        state, who, item = self.start()
        line = "runs on Claude: Vibe 88% used at 57% of its week, over 30 points ahead, and you asked for it"
        self.assertEqual((who, ap.account_of(item), item["balanced"]), ("claude", ap.PRIMARY, line))
        self.assertIn(line, self.status_text(state))
        with self.subTest("the account at its real limit: it waits"):
            self.work(100)
            self.assertIsNone(self.builder())

    def test_from_30_points_ahead_a_self_queued_new_feature_waits_and_other_work_goes_on(self):
        self.work(40)  # over today's target: no balancing
        self.vibe(week=88)  # 57.1% of the week has passed
        state, who, _ = self.start(selfQueued=True)
        self.assertIsNone(who)
        self.assertIn("waits: Vibe 88% used at 57% of its week, over 30 points ahead: new features wait", self.status_text(state))
        self.assertEqual(self.builder(title="Bug list 2026-12-31", selfQueued=True), "vibe")
        self.assertEqual(self.builder(builder="vibe", selfQueued=True), "vibe")
        self.assertEqual(self.builder(selfQueued=True, **{"from": "change", "pr": "https://github.com/o/r/pull/7", "request": "x"}), "vibe")
        self.vibe(week=87)
        self.assertEqual(self.builder(selfQueued=True), "vibe")
        self.vibe(week=88)
        self.work(19)
        self.assertEqual(self.builder(selfQueued=True), "claude", "the account is under its target again")

    def test_a_finished_design_waits_too_and_says_why(self):
        self.work(40)
        self.vibe(week=88)
        item = {"key": "k", "title": "Feature", "repo": self.repo, "note": self.note, "stage": "design", "selfQueued": True}
        self.assertIn("over 30 points ahead", ap.build_blocked(self.state(), item))

    def test_20_points_ahead_is_told_once_per_window_and_at_once(self):
        state = self.state()
        self.vibe(week=77)
        ap.pace_report(state)
        self.assertEqual(state["inbox"], [])
        self.vibe(week=78)
        ap.pace_report(state)
        self.vibe(week=90)
        ap.pace_report(state)
        self.assertEqual([e["kind"] for e in state["inbox"]], ["VIBE AHEAD"])
        self.assertIn("Vibe 78% used at 57% of its week, which resets Sun 03 Jan 12:00", state["inbox"][0]["text"])
        self.assertNotIn("VIBE AHEAD", ap.HELD_KINDS)
        self.vibe(week=95, week_in=ON_DAY_4 + 7 * DAY)
        ap.pace_report(state)
        self.assertEqual(len(state["inbox"]), 2, "a new week")

    def test_a_used_up_window_is_not_told_as_ahead(self):
        state = self.state()
        self.vibe(week=100)
        ap.pace_report(state)
        self.assertEqual(state["inbox"], [])

    def test_an_asked_start_on_a_high_account_is_noted_once_per_window_with_both_in_one_line(self):
        self.write_readme("Builder: claude\nBuilder checks: exit 0\n")
        self.work(82, five=90)
        state, _, item = self.start()
        (note,) = [e["text"] for e in state["inbox"]]
        self.assertEqual(note, f"{ap.label(item)}: started on the account, which is at 90% of its 5 hours "
                               f"(resets {datetime.fromtimestamp(self.now + 3600):%A %H:%M}) and 82% of its week "
                               f"(resets {RESET:%A %H:%M})")
        self.start(state)
        self.assertEqual(len(state["inbox"]), 1)
        state = self.state()
        self.start(state, selfQueued=True, builder="claude")
        self.assertEqual(state["inbox"], [])

    def test_a_pc_without_vibe_builds_on_claude_with_no_failover_line(self):
        self.addCleanup(setattr, ap, "VIBE_HOME", ap.VIBE_HOME)
        ap.VIBE_HOME = os.path.join(self.repo, "no-vibe")
        entry = {"key": "k", "title": "Feature", "repo": self.repo, "note": self.note}
        self.assertEqual(ap.builder_of(self.state(), entry, "build"), "claude")
        self.assertIsNone(ap.claude_build_cause(self.state(), entry, "build"))
        state, who, _ = self.start()
        self.assertEqual((who, state["inbox"]), ("claude", []))
        self.assertEqual(self.builder(builder="vibe"), "vibe", "an explicit builder stays")

    def test_a_vibe_folder_that_is_gone_after_vibe_ran_here_is_told(self):
        self.addCleanup(setattr, ap, "VIBE_HOME", ap.VIBE_HOME)
        ap.VIBE_HOME = os.path.join(self.repo, "no-vibe")
        self.vibe(week=10)
        entry = {"key": "k", "title": "Feature", "repo": self.repo, "note": self.note}
        why = ap.claude_build_cause(self.state(), entry, "build")
        self.assertIn("`vibe --setup`, then `python setup.py --vibe`", why)


class ReadOnceTests(unittest.TestCase):
    def test_the_files_are_read_once_while_the_line_is_looked_at_and_again_after_it(self):
        calls = []
        ask = lambda: ap.read_once("synthetic", lambda: calls.append(1) or len(calls))
        saved = ap.start_in_line
        self.addCleanup(setattr, ap, "start_in_line", saved)
        seen = []
        ap.start_in_line = lambda state: seen.extend((ask(), ask()))
        ap.start_next({})
        self.assertEqual((seen, ask(), ask()), ([1, 1], 2, 3))


class ReadForBalance(unittest.TestCase):
    """What the tests of the read of Vibe's plan share. It holds no test, so another module can subclass it."""
    state, facts = base.LoopTests.state, base.LoopTests.facts

    def setUp(self):
        for folder in (ap.HOME, ap.ITEMS, ap.NOTES):  # as in Balance.setUp
            os.makedirs(folder, exist_ok=True)
        base.LoopTests.setUp(self)
        self.addCleanup(self.cleanup)
        self.reads, self.fails = 0, False
        saved = ap.load_module
        self.addCleanup(setattr, ap, "load_module", saved)

        class Plan:
            EVERY = 900

            @staticmethod
            def read_usage(folder):
                self.reads += 1
                if self.fails:
                    raise RuntimeError("synthetic: not signed in")

        ap.load_module = lambda name, path: Plan if name == "vibe_plan" else saved(name, path)

    def tearDown(self):
        base.LoopTests.tearDown(self)

    def cleanup(self):
        if base.exists(VIBE_USAGE):
            base.forget(VIBE_USAGE)

    def read(self, state, **entry):
        before = self.reads
        base.READ_VIBE_FOR_BALANCE(state, [{"key": "k", "repo": self.repo, "from": "build", **entry}])
        return self.reads - before


class ReadForBalanceTests(ReadForBalance):
    """A reading of Vibe's plan over a day old is read again before a build is placed."""

    def test_only_an_old_or_missing_reading_is_read_again(self):
        ap.write(VIBE_USAGE, json.dumps({"at": time.time() - 3600, "month": {"percent": 10}}))
        self.assertEqual(self.read(self.state()), 0)
        ap.write(VIBE_USAGE, json.dumps({"at": time.time() - DAY - 60, "month": {"percent": 10}}))
        self.assertEqual(self.read(self.state()), 1)
        base.forget(VIBE_USAGE)
        self.assertEqual(self.read(self.state()), 1)

    def test_not_for_a_design_or_an_explicit_builder(self):
        self.assertEqual(self.read(self.state(), **{"from": "design"}), 0)
        self.assertEqual(self.read(self.state(), builder="vibe"), 0)

    def test_a_read_that_fails_is_tried_again_after_a_quarter(self):
        self.fails, state = True, self.state()
        self.assertEqual((self.read(state), self.read(state)), (1, 0))
        state["balanceRead"] -= 901
        self.assertEqual(self.read(state), 1)


class MonthTests(unittest.TestCase):
    def test_a_month_window_starts_one_calendar_month_before_its_reset(self):
        for reset, start in ((datetime(2027, 1, 19), datetime(2026, 12, 19)), (datetime(2027, 3, 31), datetime(2027, 2, 28))):
            self.assertEqual(ap.month_before(reset), start)


if __name__ == "__main__":
    unittest.main()
