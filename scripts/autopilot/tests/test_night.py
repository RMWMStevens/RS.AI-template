"""Tests of the answers the loop gives at night (docs/autopilot.md → Questions and notes), of the title it gives a PR and of
`unhold`. Every name is synthetic."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import json
import os
import unittest
import unittest.mock
from datetime import datetime, timedelta
from pathlib import Path

import test_autopilot as base

ap = base.ap
tearDownModule = base.tearDownModule
PR = "https://github.com/o/r/pull/7"


local = base.local_time


def question(header="Way", labels=("A (Recommended)", "B"), **extra):
    return {"question": "Which way?", "header": header, "multiSelect": False,
            "options": [{"label": x, "description": "d"} for x in labels], **extra}


class Loop(unittest.TestCase):
    """The setup of the loop tests, without their tests."""
    setUp_loop, tearDown, state, pending = base.LoopTests.setUp, base.LoopTests.tearDown, base.LoopTests.state, base.LoopTests.pending
    facts = base.LoopTests.facts

    def setUp(self):
        base.make_folders()
        self.setUp_loop()
        self.now = local(1)
        ap.utcnow = lambda: self.now


class NightTests(Loop):
    def setUp(self):
        super().setUp()
        end = self.now.astimezone().date() + timedelta(days=1)
        ap.write(ap.AUTO_ON, f"{end:%Y-%m-%d}\n")  # on for the whole test day, unless a test changes the flag
        self.addCleanup(lambda: os.path.exists(ap.AUTO_ON) and os.remove(ap.AUTO_ON))

    def status(self):
        """`status` as it prints, on a saved empty state."""
        ap.save(self.state())
        self.addCleanup(lambda: base.exists(ap.STATE) and base.forget(ap.STATE))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ap.cmd_status()
        return out.getvalue()

    def test_auto_answers_are_off_by_default_and_a_picture_question_waits_too(self):
        os.remove(ap.AUTO_ON)
        s, item = self.asked()
        os.makedirs(ap.item_file(item["key"], "images"), exist_ok=True)
        ap.write(os.path.join(ap.item_file(item["key"], "images"), "shot.png"), "png")
        self.assertNotIn("Auto answers", self.status())
        self.assertFalse(self.answered(s, item))
        self.assertTrue(os.path.exists(ap.item_file(item["key"], "questions.json")))

    def test_auto_answers_on_holds_until_09_00_and_ends_by_itself(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ap.cmd_auto_answers("on")  # at 01:00, so it ends today at 09:00
        today = f"{self.now.astimezone():%Y-%m-%d}"
        self.assertEqual(ap.read(ap.AUTO_ON).strip(), today)
        self.assertIn("Auto answers are on until 09:00 local", out.getvalue())
        self.assertIn("Auto answers: on until 09:00 local", self.status())
        for hour, minute, sent in ((1, 0, True), (8, 59, True), (9, 0, False)):
            with self.subTest(f"{hour}:{minute:02}"):
                self.now = local(hour, minute)
                s, item = self.asked()
                self.assertEqual(self.answered(s, item), sent)
        self.now = local(23, 30)  # 23:30 on the end date: inside the night window, but past its 09:00
        s, item = self.asked()
        self.assertFalse(self.answered(s, item))
        self.assertNotIn("Auto answers", self.status())

    def test_auto_answers_on_prints_the_end_even_when_the_flag_would_read_as_expired(self):
        """The print builds the end from the day it wrote, so a flag that reads as expired (09:00 passed, or a
        concurrent `off`) cannot crash it."""
        with unittest.mock.patch.object(ap, "auto_answers_until", return_value=None):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                ap.cmd_auto_answers("on")
        self.assertIn("Auto answers are on until 09:00 local", out.getvalue())

    def test_auto_answers_on_in_the_evening_holds_for_the_coming_night(self):
        self.now = local(20)
        with contextlib.redirect_stdout(io.StringIO()):
            ap.cmd_auto_answers("on")
        end = self.now.astimezone().date() + timedelta(days=1)
        self.assertEqual(ap.read(ap.AUTO_ON).strip(), f"{end:%Y-%m-%d}")
        end_local = datetime(end.year, end.month, end.day, 9).astimezone()
        self.assertIn(f"Auto answers: on until {end_local:%a %d %b %H:%M} local", self.status())
        self.now = local(23, 30)
        s, item = self.asked()
        self.assertTrue(self.answered(s, item))
        self.now = local(9, 0, day=25)
        s, item = self.asked()
        self.assertFalse(self.answered(s, item))

    def test_auto_answers_off_ends_it_at_once(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ap.cmd_auto_answers("off")
        self.assertEqual(out.getvalue().strip(), "Auto answers are off: every question waits for you.")
        self.assertFalse(os.path.exists(ap.AUTO_ON))
        s, item = self.asked()
        self.assertFalse(self.answered(s, item))
        with self.assertRaises(SystemExit):
            ap.cmd_auto_answers("maybe")

    def test_an_unreadable_flag_means_off(self):
        ap.write(ap.AUTO_ON, "not a date\n")
        s, item = self.asked()
        self.assertFalse(self.answered(s, item))

    def test_an_expired_flag_means_off(self):
        ap.write(ap.AUTO_ON, f"{self.now.astimezone().date() - timedelta(days=1):%Y-%m-%d}\n")
        s, item = self.asked()
        self.assertFalse(self.answered(s, item))
        self.now = local(23, 30, day=23)  # 23:30 on the end date: inside the night window, but past its 09:00
        s, item = self.asked()
        self.assertFalse(self.answered(s, item))

    def asked(self, *questions, stage="build", ago=16, **extra):
        """A feature whose chat has asked `questions` `ago` minutes before now."""
        s = self.state()
        key = self.pending(s, "Feature N", note="n", **{"from": stage})
        ap.start_next(s)
        item = s["items"][key]
        self.addCleanup(lambda: base.remove_tree(ap.item_file(key, "")))
        ap.write(ap.item_file(key, "questions.json"), json.dumps(list(questions) or [question()]))
        item.update(asking=ap.iso(self.now - timedelta(minutes=ago)), **extra)
        return s, item

    def answered(self, s, item):
        before = len(self.fake.started)
        ap.answer_at_night(s, item)
        return len(self.fake.started) > before

    def test_a_build_question_at_night_gets_the_recommended_option_and_is_told_and_logged(self):
        s, item = self.asked(question(), question("Size", ("Small (recommended)", "Big")))
        self.assertTrue(self.answered(s, item))
        sent = self.fake.started[-1][2][-1]
        self.assertIn("- Way: A (Recommended)\n- Size: Small (recommended)", sent)
        self.assertIn("by its night rule", sent)
        self.assertFalse(item.get("asking"))
        note = [e["text"] for e in s["inbox"] if e["kind"] == "NOTE"]
        self.assertEqual(len(note), 1)
        self.assertIn("Way: A (Recommended); Size: Small (recommended)", note[0])
        log = Path(ap.NOTES, "claude-improvement", f"{self.now.astimezone():%Y%m%d}-decisions-while-auto.md").read_text(encoding="utf-8")
        self.assertIn("## Decisions", log)
        self.assertIn("Way: A (Recommended). Asked: Which way?", log)
        self.assertIn("Way: A (Recommended)", ap.read(ap.item_file(item["key"], "qa.md")))
        self.assertFalse(os.path.exists(ap.item_file(item["key"], "answers.md")))

    def test_the_night_runs_from_23_00_to_09_00(self):
        for now, sent in ((local(22, 59), False), (local(23, 0), True), (local(7, 0), True), (local(8, 59), True),
                          (local(9, 0), False), (local(12), False)):
            with self.subTest(now.astimezone().strftime("%H:%M")):
                self.now = now
                s, item = self.asked()
                self.assertEqual(self.answered(s, item), sent)

    def test_a_question_waits_15_minutes_first(self):
        s, item = self.asked(ago=14)
        self.assertFalse(self.answered(s, item))
        self.now += timedelta(minutes=1)
        self.assertTrue(self.answered(s, item))

    def test_a_round_with_a_question_that_cannot_be_picked_waits_whole(self):
        for name, bad in (("no recommended option", question(labels=("A", "B"))),
                          ("two recommended options", question(labels=("A (Recommended)", "B (Recommended)"))),
                          ("needsUser", question(needsUser=True))):
            with self.subTest(name):
                s, item = self.asked(question("Other"), bad)
                self.assertFalse(self.answered(s, item))
                self.assertTrue(item["asking"])

    def test_a_design_question_a_held_chat_and_a_permission_prompt_always_wait(self):
        for name, extra in (("design", {"stage": "design"}), ("held", {"held": "x"}), ("blocked", {"chatState": "blocked"})):
            with self.subTest(name):
                s, item = self.asked(**extra)
                self.assertFalse(self.answered(s, item))

    def test_a_round_with_pictures_waits_for_me(self):
        s, item = self.asked()
        images = ap.item_file(item["key"], "images")
        os.makedirs(images, exist_ok=True)
        ap.write(os.path.join(images, "shot.webp"), "webp")
        self.assertFalse(self.answered(s, item))
        os.remove(os.path.join(images, "shot.webp"))  # an empty folder holds no picture
        self.assertTrue(self.answered(s, item))

    def test_answers_of_mine_that_are_on_their_way_are_left_alone(self):
        s, item = self.asked()
        ap.write(ap.item_file(item["key"], "answers.md"), "- Way: B\n")
        self.assertFalse(self.answered(s, item))
        self.assertEqual(ap.read(ap.item_file(item["key"], "answers.md")), "- Way: B\n")

    def test_the_tick_answers_it(self):
        s, item = self.asked()
        chats = {item["chat"]["id"]: {"id": item["chat"]["id"], "state": "done"}}
        with unittest.mock.patch.multiple(ap, agents=lambda *a, **k: chats, check_chat=lambda *a, **k: None,
                                          start_next=lambda state: None, track_away=lambda state: None,
                                          watch_memory=lambda state: None):
            ap.tick(s, False, {})
        self.assertIn("nightAnswered", item)

    def test_a_question_stays_when_the_chat_does_not_start_again_and_is_not_tried_again(self):
        s, item = self.asked()
        tries = []
        with unittest.mock.patch.object(ap, "resume", lambda *a, **k: tries.append(1) or False):
            ap.answer_at_night(s, item)
            self.now += timedelta(minutes=1)
            ap.answer_at_night(s, item)
        self.assertEqual(len(tries), 1)
        self.assertTrue(item["asking"])
        self.assertNotIn("nightAnswered", item)
        self.assertTrue(ap.has_questions(ap.item_file(item["key"], "questions.json")))

    def send(self, s, item, answers):
        """`answer` as my chat runs it, after it wrote `answers`: what it exits with."""
        ap.save(s)
        self.addCleanup(lambda: base.exists(ap.STATE) and base.forget(ap.STATE))
        ap.write(ap.item_file(item["key"], "answers.md"), answers)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ap.cmd_answer(item["key"])
        except SystemExit as e:
            return str(e.code)
        return ""

    def test_an_answer_of_mine_that_comes_after_the_night_answer_is_not_sent(self):
        s, item = self.asked()
        ap.answer_at_night(s, item)
        sent = len(self.fake.started)
        said = self.send(s, item, "- Way: B\n")
        self.assertIn("answered these questions itself (Way: A (Recommended))", said)
        self.assertEqual(len(self.fake.started), sent)
        self.assertEqual(ap.read(ap.item_file(item["key"], "answers.late.md")), "- Way: B\n")
        self.assertFalse(os.path.exists(ap.item_file(item["key"], "answers.md")))

    def test_an_answer_of_mine_to_the_nights_round_does_not_reach_the_next_round(self):
        s, item = self.asked()
        ap.answer_at_night(s, item)
        ap.write(ap.item_file(item["key"], "questions.json"), json.dumps([question("Next")]))
        item["asking"] = ap.now_iso()
        sent = len(self.fake.started)
        self.assertIn("nothing sent", self.send(s, item, "- Way: B\n"))
        self.assertEqual(len(self.fake.started), sent)
        self.assertEqual(self.send(ap.load(), item, "- Next: B\n"), "", "the answers to the new round go through")
        self.assertEqual(len(self.fake.started), sent + 1)


class TitleTests(Loop):
    def pr(self, title, login="o"):
        return {"url": PR, "state": "OPEN", "title": title, "author": {"login": login}, "isCrossRepository": False}

    def setUp(self):
        super().setUp()
        self.gh, self.fails = [], False
        self.addCleanup(setattr, ap, "run", ap.run)
        ap.own_repo = lambda repo: True
        ap.run = lambda args, timeout=120, cwd=None, env=None: self.gh.append(args) or ((1, "", "HTTP 502") if self.fails else (0, "", ""))
        self.item = {"key": "k", "title": "Show the total", "repo": self.repo, "pr": PR}

    def test_an_open_pr_of_mine_gets_the_items_title_once(self):
        s = self.state()
        ap.set_title(s, self.item, self.pr("wip"))
        ap.set_title(s, self.item, self.pr("A title I typed later"))
        self.assertEqual(self.gh, [["gh", "api", "-X", "PATCH", "repos/o/r/pulls/7", "-f", "title=Show the total"]])

    def test_a_title_i_typed_stays_after_a_change_of_that_pr(self):
        ap.set_title(self.state(), self.item, self.pr("wip"))
        item = ap.entry_of(self.item, "change")
        ap.set_title(self.state(), item, self.pr("A title I typed"))
        self.assertEqual(len(self.gh), 1)

    def test_a_title_that_a_stage_asked_for_is_set(self):
        s = self.state()
        ap.set_title(s, self.item, self.pr("Show the total"))
        ap.ask_title(self.item, {"title": "Show the total with VAT\nmore"})
        ap.set_title(s, self.item, self.pr("Show the total"))
        self.assertEqual([a[-1] for a in self.gh], ["title=Show the total with VAT"])

    def test_a_pr_of_another_account_or_in_a_repo_that_is_not_mine_keeps_its_title(self):
        ap.set_title(self.state(), self.item, self.pr("theirs", login="someone"))
        ap.own_repo = lambda repo: False
        ap.set_title(self.state(), self.item, self.pr("work"))
        self.assertEqual(self.gh, [])

    def test_a_title_that_could_not_be_set_is_told_and_tried_again(self):
        s, self.fails = self.state(), True
        ap.set_title(s, self.item, self.pr("wip"))
        self.assertEqual([e["kind"] for e in s["inbox"]], ["NOTE"])
        self.fails = False
        ap.set_title(s, self.item, self.pr("wip"))
        self.assertEqual((len(self.gh), self.item["titled"]), (2, "Show the total"))

    def test_the_stage_result_can_ask_for_the_title(self):
        s = self.state()
        key = self.pending(s, "Feature T", note="n", **{"from": "build"})
        ap.start_next(s)
        item = s["items"][key]
        self.addCleanup(lambda: base.remove_tree(ap.item_file(key, "")))
        ap.write(ap.item_file(key, "result.json"), json.dumps({"stage": "build", "pr": PR, "title": "A better title"}))
        self.fake.prs[PR] = self.pr("Feature T")
        ap.finish_stage(s, item)
        self.assertEqual(item["prTitle"], "A better title")


class UnholdTests(Loop):
    RUN = "https://github.com/o/r/actions/runs/123"

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, ap, "run", ap.run)
        self.found = {"headSha": "a" * 40, "status": "completed", "conclusion": "success"}
        ap.run = lambda args, timeout=120, cwd=None, env=None: (0, json.dumps(self.found), "")
        self.fake.prs[PR] = {"headRefOid": "a" * 40}
        self.key = "repo-unhold"
        self.addCleanup(lambda: base.remove_tree(ap.item_file(self.key, "")))
        self.addCleanup(lambda: base.exists(ap.STATE) and base.forget(ap.STATE))

    def held(self, *watch, **result):
        s = self.state()
        s["items"][self.key] = {"key": self.key, "title": "T", "repo": self.repo, "stage": "ready", "pr": PR, "prChecked": "x"}
        ap.save(s)
        os.makedirs(ap.item_file(self.key, ""), exist_ok=True)
        ap.write(ap.item_file(self.key, "result.json"), json.dumps({"watchOut": list(watch), **result}))

    def unhold(self, url=None, why=None):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ap.cmd_unhold(self.key, url if url or why is not None else self.RUN, why)
        return out.getvalue()

    def watch(self):
        return ap.load_json(ap.item_file(self.key, "result.json"), {})["watchOut"]

    def test_a_green_run_at_the_prs_head_clears_the_one_hold(self):
        self.held("Before the merge: run the full test suite", "A check of yours after the merge")
        self.unhold()
        self.assertEqual(self.watch()[0], f"Proven at aaaaaaa by {self.RUN}: run the full test suite")
        self.assertFalse(any(ap.holds_merge(w) for w in self.watch()))
        self.assertNotIn("prChecked", ap.load()["items"][self.key])

    def test_a_hold_stays_without_a_passed_run_at_the_head(self):
        for name, found, watch, url in (
                ("another head", {"headSha": "b" * 40}, ["Before the merge: x"], None),
                ("failed", {"conclusion": "failure"}, ["Before the merge: x"], None),
                ("still running", {"status": "in_progress", "conclusion": ""}, ["Before the merge: x"], None),
                ("two holds", {}, ["Before the merge: x", "Before the merge: y"], None),
                ("no hold", {}, ["a note"], None),
                ("no run url", {}, ["Before the merge: x"], PR)):
            with self.subTest(name):
                self.found = {"headSha": "a" * 40, "status": "completed", "conclusion": "success", **found}
                self.held(*watch)
                with self.assertRaises(SystemExit):
                    self.unhold(url)
                self.assertEqual(self.watch(), watch)

    def test_why_clears_every_hold_and_keeps_each_text(self):
        self.held("Before the merge: more monitoring if you like", "A check of yours after the merge",
                  "Before the merge, the title is wrong")
        printed = self.unhold(why="no step needed")
        self.assertEqual(self.watch(), ["Cleared (no step needed): more monitoring if you like",
                                        "A check of yours after the merge",
                                        "Cleared (no step needed): the title is wrong"])
        self.assertFalse(any(ap.holds_merge(w) for w in self.watch()))
        history = " ".join(ap.load()["items"][self.key]["history"])
        for text in ("more monitoring if you like", "the title is wrong"):
            self.assertIn(text, printed)
            self.assertIn(f"because: no step needed: {text}", history)

    def test_unhold_takes_exactly_one_of_run_and_why(self):
        for name, url, why, watch in (("both", self.RUN, "x", ["Before the merge: x"]),
                                      ("empty why", None, "  ", ["Before the merge: x"]),
                                      ("no hold", None, "x", ["a note"])):
            with self.subTest(name):
                self.held(*watch)
                with self.assertRaises(SystemExit):
                    self.unhold(url, why)
                self.assertEqual(self.watch(), watch)

    def held_by_the_loop(self, reviewed="a" * 40):
        """A draft the loop keeps for its one step; `gh` calls land in `self.calls`."""
        self.calls, self.ready_code = [], 0
        ap.run = lambda args, timeout=120, cwd=None, env=None: (self.calls.append(args), (self.ready_code, "", "no"))[1]
        self.held("Before the merge: set the secret", stage="build", published=False, heldDraft=True,
                  draftBecause="held", reviewClean=reviewed, reviewedTo=reviewed)

    def result(self):
        return ap.load_json(ap.item_file(self.key, "result.json"), {})

    def test_clearing_the_hold_publishes_the_draft_the_loop_kept(self):
        self.held_by_the_loop()
        self.assertIn(f"{PR} is published", self.unhold(why="no step needed"))
        self.assertEqual(self.calls, [["gh", "pr", "ready", PR]])
        res = self.result()
        self.assertEqual((res["published"], res["draftBecause"], "heldDraft" in res), (True, "", False))

    def test_the_draft_stays_when_the_review_does_not_cover_the_head(self):
        self.held_by_the_loop()
        res = self.result()
        res["reviewClean"] = ""
        ap.write(ap.item_file(self.key, "result.json"), json.dumps(res))
        self.assertIn("stays a draft: no finished review", self.unhold(why="no step needed"))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.result()["published"], False)
        self.assertFalse(any(ap.holds_merge(w) for w in self.watch()))

    def test_a_failed_publish_clears_nothing(self):
        self.held_by_the_loop()
        self.ready_code, before = 1, self.result()
        with self.assertRaises(SystemExit):
            self.unhold(why="no step needed")
        self.assertEqual(self.result(), before)

    def test_clearing_the_hold_leaves_a_draft_its_chat_kept(self):
        self.held_by_the_loop()
        res = self.result()
        del res["heldDraft"]
        ap.write(ap.item_file(self.key, "result.json"), json.dumps(res))
        self.unhold(why="no step needed")
        self.assertEqual((self.calls, self.result()["draftBecause"]), ([], "held"))


class HeldDraftTests(Loop):
    """A PR whose result holds a step of yours is a draft when its stage ends."""

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, ap, "run", ap.run)
        self.calls, self.undo_code = [], 0
        ap.run = lambda args, timeout=120, cwd=None, env=None: (self.calls.append(args), (self.undo_code, "", "no"))[1]
        self.key = "repo-held"
        self.addCleanup(lambda: base.remove_tree(ap.item_file(self.key, "")))

    def finish(self, draft=False, stage="build", watch=("Before the merge: set the secret",), **result):
        s = self.state()
        item = s["items"][self.key] = {"key": self.key, "title": "T", "repo": self.repo, "stage": stage, "history": [],
                                       "chat": {"id": "c1", "stage": stage}}
        self.fake.prs[PR] = {"url": PR, "state": "OPEN", "isDraft": draft, "headRefName": "f", "baseRefName": "main"}
        os.makedirs(ap.item_file(self.key, ""), exist_ok=True)
        ap.write(ap.item_file(self.key, "result.json"), json.dumps(
            {"stage": stage, "pr": PR, "published": not draft, "draftBecause": "", "reviewClean": "a" * 40,
             "watchOut": list(watch), **result}))
        ap.finish_stage(s, item)
        return s, item, ap.load_json(ap.item_file(self.key, "result.json"), {})

    def test_a_published_pr_with_a_step_of_yours_goes_back_to_draft(self):
        for stage in ("build", "change"):
            with self.subTest(stage):
                self.calls = []
                s, item, res = self.finish(stage=stage)
                self.assertEqual(self.calls, [["gh", "pr", "ready", PR, "--undo"]])
                self.assertEqual((item["stage"], res["published"], res["heldDraft"]), ("ready", False, True))
                self.assertIn("holds it for you: Before the merge", res["draftBecause"])
                self.assertIn(f"{self.key} {PR} draft", " ".join(map(str, s["inbox"])))

    def test_a_draft_its_chat_left_for_the_step_is_marked_and_not_touched(self):
        _, _, res = self.finish(draft=True)
        self.assertEqual((self.calls, res["heldDraft"]), ([], True))

    def test_unhold_may_not_publish_a_draft_with_its_own_reason_or_no_finished_review(self):
        _, _, res = self.finish(draft=True, draftBecause="a finding is open")
        self.assertEqual((res["heldDraft"], res["draftBecause"]), (False, "a finding is open"))
        _, _, res = self.finish(reviewClean="")  # published with no finished review: `unhold` says why it stays a draft
        self.assertEqual((res["published"], res["heldDraft"]), (False, True))
        self.assertIn("no finished review", ap.review_refusal(self.repo, res, "a" * 40))

    def test_without_a_step_of_yours_the_pr_stays_published(self):
        _, item, res = self.finish(watch=("Before the merge: nothing.", "Check the page after the merge"))
        self.assertEqual((self.calls, item["stage"], res["published"], "heldDraft" in res), ([], "ready", True, False))

    def test_the_item_is_held_while_the_draft_cannot_be_set(self):
        self.undo_code = 1
        _, item, res = self.finish()
        self.assertEqual((item["stage"], res["published"]), ("build", True))
        self.assertIn("setting it to draft failed", item["held"])


if __name__ == "__main__":
    unittest.main()
