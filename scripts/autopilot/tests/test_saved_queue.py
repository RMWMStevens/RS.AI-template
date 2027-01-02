"""Tests for saved_queue.py: the queue kept in projects/progress/, and putting it back after a rebuild.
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
import types
import unittest
from pathlib import Path
from unittest import mock

HOME = tempfile.mkdtemp(prefix="rs-autopilot-test-")
os.environ["RS_AUTOPILOT_HOME"] = HOME  # never this computer's queue: the tests run `drop` and `merge`

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_autopilot as t  # noqa: E402  (the loaded autopilot, with its state files in memory and gh never real)
from git_fixture import copy_repos  # noqa: E402

ap = t.ap


def tearDownModule():
    t.tearDownModule()  # unittest runs it only for a module whose tests run
    t.remove_tree(HOME)


sq = ap.saved_queue()
ADDED = "2030-01-02T10:00:00Z"
LATER = "2030-01-03T10:00:00Z"
PR = "https://github.com/o/app/pull/{}".format


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class Sync:
    """Stands in for hooks/me-sync.py: counts the runs it is asked to start."""

    def __init__(self, root):
        self.OFF_SWITCH, self.busy, self.started = root / "me-sync.off", False, 0

    def run_in_progress(self):
        return self.busy

    def start_run(self):
        self.started += 1

    def wait_for_lock(self):
        return "lock"

    def release(self, handle):
        pass


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """The class's repos, built once: each test gets a copy."""
        cls.template = Path(tempfile.mkdtemp(prefix="rs-queue-template-"))
        cls.addClassCleanup(t.remove_tree, cls.template)
        cls.build_repos(cls.template)

    @classmethod
    def build_repos(cls, root):
        subprocess.run(["git", "init", "-q", "-b", "main", str(root / "RS.AI")], check=True)

    def setUp(self):
        folder = tempfile.mkdtemp(prefix="rs-queue-test-")
        self.addCleanup(t.remove_tree, folder)
        self.root = Path(folder)
        copy_repos(self.template, self.root)
        self.rs, self.repos = self.root / "RS.AI", self.root
        (self.rs / "projects").mkdir(parents=True)
        for name in ("app", "work"):
            (self.repos / name / ".git").mkdir(parents=True)
        inbox = self.root / "inbox.md"
        inbox.write_text("Last run: never\nPC: vm\n", encoding="utf-8")
        self.sync, self.prs, self.listed, self.commands, self.pulls = Sync(self.root), {}, [], [], []
        real_run = ap.run

        def run(args, timeout=120, cwd=None, env=None, flags=0):
            if args[0] != "gh":
                return real_run(args, timeout, cwd, env, flags)
            self.commands.append(args)
            return 0, json.dumps(self.listed) if args[2] == "list" else "", ""

        def gh_pr(url, fields=None):
            if url not in self.prs:
                raise RuntimeError("no network")
            return {"url": url, "author": {"login": "o"}, "isCrossRepository": False, "isDraft": True, **self.prs[url]}

        def spawn_loop(state):
            ap.save(state)
            return "loop faked"

        for target, name, value in ((ap, "RS", str(self.rs)), (ap, "REPOS", str(self.repos)), (ap, "INBOX", str(inbox)),
                                    (ap, "NOTES", str(self.rs / "projects")), (ap, "run", run), (ap, "gh_pr", gh_pr),
                                    (ap, "spawn_loop", spawn_loop),
                                    (ap, "own_repo", lambda repo: os.path.basename(repo) != "work"),
                                    (sq, "me_sync", lambda env: self.sync),
                                    (sq, "pull", lambda env: self.pulls.append(1))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        t.MEMORY.files.clear()
        self.addCleanup(t.MEMORY.files.clear)
        self.file = self.rs / "projects" / "progress" / "queue-vm.md"
        self.app = str(self.repos / "app")

    def note(self, name, text="# Note\n"):
        path = self.rs / "projects" / "app" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return str(path)

    def entry(self, title, repo=None, **extra):
        repo = repo or self.app
        return {"key": ap.key_of(repo, title, ask="question" in extra), "title": title, "repo": repo, "at": ADDED, **extra}

    def item(self, title, stage, **extra):
        e = self.entry(title, extra.pop("repo", None), **extra)
        return {**e, "stage": stage, "history": [f"{ADDED} {stage}"]}

    def state(self, items=(), pending=()):
        return {"items": {i["key"]: i for i in items}, "pending": list(pending), "reported": {}, "inbox": []}

    def save(self, state):
        return sq.save(ap.here(), state)

    def saved(self):
        return sq.parse(self.file.read_text(encoding="utf-8"), self.file)

    def rebuild(self, *records):
        """A queue file from before a rebuild, and no state."""
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(sq.render("vm", list(records)), encoding="utf-8")

    def record(self, title, stage, repo="app", **extra):
        return {"key": ap.key_of(repo, title, ask=stage == "ask"), "repo": repo, "title": title, "stage": stage,
                "since": ADDED, **extra}

    def take_up(self):
        return sq.take_up(ap.here())


class SaveTests(Case):
    def test_save_one_of_each_stage_lists_them_in_line_order_without_local_paths(self):
        note = self.note("n.md")
        state = self.state(
            items=[self.item("Ready", "ready", pr=PR(1), branch="ready"),
                   self.item("Stopped", "stopped", reason=f"see {self.rs}/x", stoppedStage="build"),
                   {**self.item("Only", "designed", note=note), "history": [f"{ADDED} designed only, note {note}"]},
                   self.item("Waits", "design", note=note, buildWait=True),
                   self.item("Designing", "design", brief=f"look at {self.repos}/app/x"),
                   self.item("Building", "build", note=note),
                   self.item("Changing", "change", pr=PR(2), request="more"),
                   self.item("Asking", "ask", question="why?"),
                   self.item("Done", "done"), self.item("Dropped", "dropped"), self.item("Merged", "merged")],
            pending=[self.entry("Next", builder="claude", designOnly=True, selfQueued=True),
                     self.entry("Later", note=note, **{"from": "build"})])
        self.assertEqual("", self.save(state))
        found = {r["title"]: r for r in self.saved()}
        self.assertEqual(["Designing", "Building", "Changing", "Asking", "Waits", "Next", "Later", "Ready", "Stopped", "Only"],
                         list(found))
        self.assertEqual(["design", "build", "change", "ask", "build", "design", "build", "ready", "stopped", "designed"],
                         [r["stage"] for r in found.values()])
        self.assertEqual("rs:projects/app/n.md", found["Building"]["note"])
        self.assertEqual(("claude", True, True), tuple(found["Next"][k] for k in ("builder", "designOnly", "selfQueued")))
        self.assertEqual(ADDED, found["Only"]["designedAt"])
        text = self.file.read_text(encoding="utf-8")
        self.assertNotIn(str(self.root), text)
        self.assertIn("app · Ready: open PR " + PR(1), text)
        self.assertEqual(1, self.sync.started)

    def test_save_no_change_leaves_the_file_and_starts_nothing(self):
        state = self.state(pending=[self.entry("One")])
        self.save(state)
        before = self.file.stat().st_mtime_ns
        self.save(state)
        self.save(state)
        self.assertEqual((before, 1), (self.file.stat().st_mtime_ns, self.sync.started))
        state["items"]["app-one"] = self.item("One", "design")  # it started
        state["pending"].append(self.entry("Two"))
        state["pending"] = state["pending"][1:]
        self.save(state)
        self.assertEqual(2, self.sync.started)

    def test_save_empty_queue_without_a_file_writes_nothing(self):
        self.assertEqual("", self.save(self.state()))
        self.assertFalse(self.file.exists())
        self.assertEqual(0, self.sync.started)

    def test_save_while_a_sync_runs_waits_for_the_next_tick(self):
        self.sync.busy = True
        state = self.state(pending=[self.entry("One")])
        self.assertIn("sync", self.save(state))
        self.assertFalse(self.file.exists())
        self.assertEqual("", sq.save(ap.here(), state, anyway=True))
        self.assertTrue(self.file.exists())

    def test_drop_writes_the_file_at_once(self):
        ap.save(self.state(pending=[self.entry("One"), self.entry("Two")]))
        ap.save_queue()
        with mock.patch.object(sys, "argv", ["autopilot.py", "drop", "app-one"]), mock.patch.object(ap, "wake", lambda: None), \
                contextlib.redirect_stdout(io.StringIO()), mock.patch.object(sys.stdout, "reconfigure", create=True):
            ap.main()
        self.assertEqual(["Two"], [r["title"] for r in self.saved()])

    def test_loop_that_ends_writes_the_file_without_waiting_for_its_own_lock(self):
        ap.save(self.state(pending=[self.entry("One")]))
        logged = []
        quiet = {name: lambda state: None for name in ("read_vibe_plan", "update_vibe", "clean_chats", "gallery_job",
                                                       "addon_jobs")}
        with mock.patch.multiple(ap, tick=lambda *a: None, has_work=lambda state: False, log=logged.append,
                                 nap=lambda *a: None, pc=lambda: t.FakePC(), **quiet):
            ap.cmd_loop()
        self.assertEqual("loop: nothing left, the loop ends", logged[-1])
        self.assertEqual(["One"], [r["title"] for r in self.saved()])

    def test_save_new_state_keeps_what_the_file_holds_also_after_add(self):
        self.rebuild(self.record("Old", "build"))
        self.save(self.state())
        self.assertEqual(["Old"], [r["title"] for r in self.saved()])
        state = self.state(pending=[self.entry("New")])
        self.save(state)
        self.save(state)
        self.assertEqual(["Old", "New"], [r["title"] for r in self.saved()])
        self.assertTrue(self.pulls)  # a state that never saw the file reads the newest one first

    def test_save_new_state_without_the_newest_main_writes_nothing(self):
        self.rebuild(self.record("Old", "build"))
        with mock.patch.object(sq, "pull", side_effect=RuntimeError("no network")):
            self.assertEqual("no network", self.save(self.state(pending=[self.entry("New")])))
        self.assertEqual(["Old"], [r["title"] for r in self.saved()])

    def test_drop_of_a_record_that_is_not_taken_up_takes_it_out(self):
        self.rebuild(self.record("Old", "build", repo="gone"))
        with contextlib.redirect_stdout(io.StringIO()):
            ap.cmd_drop("gone-old")
        self.assertEqual([], self.saved())

    def test_save_damaged_file_is_left_alone(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text("<<<<<<< HEAD\n", encoding="utf-8")
        self.assertIn("cannot be read", self.save(self.state(pending=[self.entry("One")])))
        self.assertEqual("<<<<<<< HEAD\n", self.file.read_text(encoding="utf-8"))

    def test_status_counts_work_features_and_leaves_them_out(self):
        state = self.state(pending=[self.entry("Mine"), self.entry("Secret plan", str(self.repos / "work"))])
        self.save(state)
        self.assertNotIn("Secret", self.file.read_text(encoding="utf-8"))
        self.assertEqual(["Saved queue: 1 of work repos not saved, they are only on this computer."],
                         sq.status(ap.here(), state))

    def test_save_off_main_sync_off_or_without_pc_name_writes_nothing_and_status_says_why(self):
        state = self.state(pending=[self.entry("One")])

        def refused(why):
            self.assertIn(why, self.save(state))
            self.assertFalse(self.file.exists())
            self.assertIn(why, "\n".join(sq.status(ap.here(), state)))

        self.sync.OFF_SWITCH.touch()
        refused("the sync of projects/ is off")
        self.sync.OFF_SWITCH.unlink()
        git(self.rs, "symbolic-ref", "HEAD", "refs/heads/feature")
        refused("RS.AI is on feature, not on main")
        git(self.rs, "symbolic-ref", "HEAD", "refs/heads/main")
        Path(ap.INBOX).write_text("Last run: never\n", encoding="utf-8")
        refused("has no `PC: {name}` line")

    def test_save_claude_build_records_the_branch_it_pushed(self):
        build = self.item("One", "build", chat={"id": "c1", "cwd": self.app})
        folder = self.root / "item"
        folder.mkdir()
        hook = Path(__file__).resolve().parents[1] / "git-hooks" / "check_push.py"
        done = subprocess.run([sys.executable, "-I", str(hook), "origin", "https://example.invalid/o/app.git"],
                              input=f"refs/heads/claude-one {'1' * 40} refs/heads/claude-one {'0' * 40}\n",
                              capture_output=True, text=True, cwd=str(self.rs), env={**os.environ, "RS_STAGE_ITEM": str(folder)})
        self.assertEqual((0, ""), (done.returncode, done.stderr))
        ap.write(ap.item_file(build["key"], "branch"), (folder / "branch").read_text(encoding="utf-8"))
        self.save(self.state(items=[build]))
        self.assertEqual("claude-one", self.saved()[0]["branch"])

    def test_save_open_pr_drops_the_change_that_is_done(self):
        self.save(self.state(items=[self.item("Done", "ready", pr=PR(1), request="OLD CHANGE"),
                                    self.item("Busy", "change", pr=PR(2), request="NEW CHANGE")]))
        self.assertEqual({"Busy": "NEW CHANGE", "Done": None}, {r["title"]: r.get("request") for r in self.saved()})

    def test_save_handed_over_again_counts_from_the_new_hand_over(self):
        self.rebuild(self.record("One", "stopped", reason="x", stoppedStage="build"))
        state = self.state(pending=[self.entry("One", at=LATER)])
        state["savedKeys"] = ["app-one"]
        self.save(state)
        self.assertEqual(LATER, self.saved()[0]["since"])

    def test_save_failed_write_keeps_a_dropped_feature_dropped(self):
        state = self.state(pending=[self.entry("One")])
        self.save(state)
        state["pending"] = []
        with mock.patch.object(ap, "replace_file", side_effect=OSError("disk full")):
            self.assertEqual("disk full", self.save(state))
        self.save(state)
        self.assertEqual([], self.saved())

    def test_status_says_why_a_pull_failed_until_a_save_works(self):
        state = self.state(pending=[self.entry("One")])
        with mock.patch.object(sq, "pull", side_effect=RuntimeError("no network")):
            self.save(state)
        self.assertIn("Queue not saved: no network.", sq.status(ap.here(), state))
        sq.save(ap.here(), state, anyway=True)
        self.assertEqual([], sq.status(ap.here(), state))

    def test_save_failed_pull_is_not_tried_again_by_the_next_tick(self):
        state = self.state(pending=[self.entry("One")])
        with mock.patch.object(sq, "pull", side_effect=RuntimeError("no network")) as pull:
            self.save(state)
            self.assertEqual("no network", self.save(state))
            self.assertEqual(1, pull.call_count)
            sq.save(ap.here(), state, anyway=True)  # a command tries at once
            self.assertEqual(2, pull.call_count)
            state["pullFailed"]["at"] = ADDED.replace("2030", "2000")
            self.save(state)
            self.assertEqual(3, pull.call_count)

    def test_drop_of_a_saved_record_with_the_sync_off_says_why(self):
        self.rebuild(self.record("One", "design"))
        self.sync.OFF_SWITCH.touch()
        with self.assertRaises(SystemExit) as stopped:
            ap.cmd_drop(self.record("One", "design")["key"])
        self.assertIn("the sync of projects/ is off", str(stopped.exception))


class TakeUpTests(Case):
    def test_take_up_puts_each_stage_back_in_old_order(self):
        note = self.note("n.md")
        ref = "rs:projects/app/n.md"
        self.rebuild(self.record("Design", "design", note=ref, brief="in {RS}/x"),
                     self.record("Build", "build", note=ref, builder="vibe"),
                     self.record("Ask", "ask", question="why?"),
                     self.record("Stopped", "stopped", reason="Waits for money", stoppedStage="build", note=ref),
                     self.record("Only", "designed", note=ref, designedAt=ADDED))
        out = self.take_up()
        self.assertEqual("Saved queue: 5 went back in line, 0 did not. loop faked.", out[0])
        state = ap.load()
        self.assertEqual([("Design", "design"), ("Build", "build"), ("Ask", "ask")],
                         [(e["title"], ap.stage_of(e)) for e in state["pending"]])
        self.assertEqual(f"in {self.rs}/x", state["pending"][0]["brief"])
        self.assertEqual(note, state["pending"][1]["note"])
        self.assertEqual("vibe", state["pending"][1]["builder"])
        self.assertEqual(("stopped", "build"), tuple(state["items"]["app-stopped"][k] for k in ("stage", "stoppedStage")))
        only = state["items"]["app-only"]
        self.assertEqual(("designed", ADDED), (only["stage"], ap.designed_only_at(only)))
        self.assertEqual(5, len(self.saved()))

    def test_take_up_open_pr_comes_back_as_a_change_that_reviews_again(self):
        self.prs[PR(1)] = {"state": "OPEN", "isDraft": False}
        self.rebuild(self.record("Ready", "ready", pr=PR(1)))
        self.take_up()
        entry = ap.load()["pending"][0]
        self.assertEqual(("change", PR(1), sq.AGAIN), (entry["from"], entry["pr"], entry["request"]))
        self.assertIn(["gh", "pr", "ready", PR(1), "--undo"], self.commands)
        self.assertNotIn("reviewClean", self.file.read_text(encoding="utf-8"))
        with self.assertRaises(SystemExit):  # nothing to merge until the new review is done
            ap.cmd_merge(entry["key"], None, allowed=True)

    def test_take_up_merged_or_closed_pr_is_left_out(self):
        self.prs[PR(1)], self.prs[PR(2)] = {"state": "MERGED"}, {"state": "CLOSED"}
        self.rebuild(self.record("Merged", "ready", pr=PR(1)), self.record("Closed", "change", pr=PR(2), request="x"))
        out = self.take_up()
        self.assertEqual([f"- app · Merged: its PR {PR(1)} is merged", f"- app · Closed: its PR {PR(2)} is closed"], out[1:])
        self.assertEqual(([], []), (ap.load()["pending"], self.saved()))

    def test_take_up_looks_up_the_pr_of_a_feature_that_names_none(self):
        def listed(title, number, state, created=LATER):
            return {"url": PR(number), "title": title, "state": state, "headRefName": "x", "createdAt": created}

        self.listed = [listed("Merged since", 1, "MERGED"), listed("Open since", 2, "OPEN"),
                       listed("Older", 3, "MERGED", "2029-01-01T00:00:00Z")]
        self.prs[PR(1)], self.prs[PR(2)] = {"state": "MERGED"}, {"state": "OPEN"}
        self.rebuild(*[self.record(title, "build") for title in ("Merged since", "Open since", "Older")])
        self.take_up()
        self.assertEqual([("Open since", "change", PR(2)), ("Older", "build", None)],
                         [(e["title"], e["from"], e.get("pr")) for e in ap.load()["pending"]])

    def test_take_up_note_that_says_merged_is_left_out(self):
        self.note("n.md", "# N\n\nStatus: Built and merged 2030-01-03.\n")
        self.rebuild(self.record("One", "build", note="rs:projects/app/n.md"))
        self.assertEqual("- app · One: its note says it is built and merged", self.take_up()[1])
        self.assertEqual([], ap.load()["pending"])

    def test_take_up_feature_in_another_computers_queue_or_in_this_one_is_not_added(self):
        self.rebuild(self.record("Moved", "build"), self.record("Here", "build"))
        self.file.with_name("queue-desktop.md").write_text(sq.render("desktop", [self.record("Moved", "build")]),
                                                           encoding="utf-8")
        ap.save(self.state(pending=[self.entry("Here")]))
        out = self.take_up()
        self.assertEqual(["- app · Moved: desktop has it in line"], out[1:])
        self.assertEqual(["Here"], [e["title"] for e in ap.load()["pending"]])
        self.assertEqual(["Here"], [r["title"] for r in self.saved()])

    def test_take_up_unreadable_state_starts_nothing_and_checks_again(self):
        self.rebuild(self.record("One", "ready", pr=PR(1)))
        out = self.take_up()
        self.assertIn("GitHub could not be read", out[1])
        self.assertEqual([], ap.load()["pending"])
        self.assertEqual(["One"], [r["title"] for r in self.saved()])
        self.prs[PR(1)] = {"state": "OPEN"}
        self.assertIn("1 went back", self.take_up()[0])

    def test_take_up_without_the_newest_main_starts_nothing(self):
        self.rebuild(self.record("One", "build"))
        with mock.patch.object(sq, "pull", side_effect=RuntimeError("no network")):
            self.assertIn("Nothing started", self.take_up()[0])
        self.assertEqual([], ap.load()["pending"])
        self.assertEqual(["One"], [r["title"] for r in self.saved()])

    def test_take_up_reads_the_file_after_the_pull(self):
        with mock.patch.object(sq, "pull", lambda env: self.rebuild(self.record("Newer", "design"))):
            self.assertIn("1 went back", self.take_up()[0])

    def test_take_up_repo_not_here_stays_in_the_file_with_the_clone_command(self):
        self.rebuild(self.record("One", "build", repo="gone"))
        with mock.patch.object(ap, "github_owner", lambda: "o"):
            out = self.take_up()
        self.assertEqual(f"- gone · One: its repo is not on this computer: gh repo clone o/gone \"{self.repos / 'gone'}\"",
                         out[1])
        self.assertEqual(["One"], [r["title"] for r in self.saved()])

    def test_take_up_twice_adds_nothing_twice(self):
        self.rebuild(self.record("One", "build"))
        self.take_up()
        self.assertEqual([], self.take_up())
        self.assertEqual(1, len(ap.load()["pending"]))

    def test_take_up_stopped_halfway_loses_nothing(self):
        self.rebuild(self.record("One", "build"), self.record("Two", "build"))
        with mock.patch.object(sq, "restore", side_effect=[None, KeyboardInterrupt]), self.assertRaises(KeyboardInterrupt):
            self.take_up()
        self.assertEqual(2, len(self.saved()))
        self.take_up()
        self.assertEqual(["One", "Two"], [e["title"] for e in ap.load()["pending"]])

    def test_take_up_wait_for_a_feature_merged_before_the_rebuild_ends(self):
        note = self.note("n.md", "# N\n\n## Feature\n\nWaits for: First\n")
        state = self.state(items=[self.item("First", "done", pr=PR(1))], pending=[self.entry("Second", note=note)])
        self.save(state)
        self.assertEqual({"First": PR(1)}, self.saved()[0]["waits"])
        t.MEMORY.files.clear()  # the rebuild
        self.prs[PR(1)] = {"state": "MERGED"}
        self.take_up()
        state = ap.load()
        self.assertEqual((True, None), ap.feature_wait(state, "First", state["pending"][0]))
        self.save(state)
        self.assertEqual({"First": PR(1)}, self.saved()[0]["waits"])

    def test_take_up_without_a_file_says_nothing(self):
        self.assertEqual([], self.take_up())
        self.assertEqual([], self.take_up())
        self.assertEqual(1, len(self.pulls))

    def test_take_up_with_the_sync_off_and_nothing_saved_pulls_nothing(self):
        self.sync.OFF_SWITCH.touch()
        self.assertEqual([], self.take_up())
        self.assertEqual([], self.pulls)

    def test_take_up_dropped_feature_does_not_come_back_when_nothing_can_be_written(self):
        self.rebuild(self.record("One", "build"))
        self.sync.OFF_SWITCH.touch()
        self.take_up()
        with contextlib.redirect_stdout(io.StringIO()):
            ap.cmd_drop("app-one")
        self.assertEqual([], self.take_up())
        self.assertEqual([], ap.load()["pending"])

    def test_take_up_vibe_build_is_found_by_its_branch_alone(self):
        self.save(self.state(items=[self.item("One", "build", vibe={"branch": "vibe-one"})]))
        record = self.saved()[0]
        self.assertEqual("vibe-one", record["branch"])
        self.rebuild(record)
        self.listed.append({"url": PR(1), "state": "MERGED", "title": "Another title", "headRefName": "vibe-one",
                            "createdAt": LATER})
        self.prs[PR(1)] = {"url": PR(1), "state": "MERGED"}
        self.assertIn("is merged", self.take_up()[1])

    def test_take_up_open_pr_older_than_the_record_is_found(self):
        self.listed.append({"url": PR(1), "state": "OPEN", "title": "One", "headRefName": "x",
                            "createdAt": "2029-01-01T00:00:00Z"})
        self.prs[PR(1)] = {"state": "OPEN"}
        self.rebuild(self.record("One", "build"))
        self.take_up()
        self.assertEqual(PR(1), ap.load()["pending"][0]["pr"])

    def test_take_up_designed_only_that_got_a_pr_comes_back_as_an_open_pr(self):
        self.listed.append({"url": PR(1), "state": "OPEN", "title": "Only", "headRefName": "x", "createdAt": LATER})
        self.prs[PR(1)] = {"state": "OPEN"}
        self.rebuild(self.record("Only", "designed", designOnly=True))
        self.take_up()
        entry = ap.load()["pending"][0]
        self.assertEqual(("change", PR(1), None), (entry["from"], entry["pr"], entry.get("designOnly")))

    def test_take_up_open_pr_on_a_reverted_one_waits_for_the_fix_until_it_merged(self):
        state = self.state(items=[self.item("Later", "ready", pr=PR(1), waitsFix="app-fix"),
                                  self.item("Fix", "ready", pr=PR(2))])
        self.save(state)
        record = next(r for r in self.saved() if r["title"] == "Later")
        self.assertEqual(("app-fix", PR(2)), (record["waitsFix"], record["waitsFixPr"]))
        for fix_state, waits in (("OPEN", "app-fix"), ("MERGED", None)):
            with self.subTest(fix_state):
                t.MEMORY.files.clear()  # the rebuild
                self.prs[PR(1)], self.prs[PR(2)] = {"state": "OPEN"}, {"state": fix_state}
                self.rebuild(record)
                self.take_up()
                self.assertEqual(waits, ap.load()["pending"][0].get("waitsFix"))

    def test_take_up_fix_in_line_with_a_pr_that_merged_ends_the_waits(self):
        note = self.note("n.md", "# N\n\n## Feature\n\nWaits for: First\n")
        state = self.state(items=[self.item("First", "done", pr=PR(1), revert={"sha": "abc", "fix": "app-fix"}),
                                  self.item("Later", "ready", pr=PR(3), waitsFix="app-fix")],
                           pending=[self.entry("Fix", pr=PR(2), **{"from": "change"}), self.entry("Second", note=note)])
        self.save(state)
        found = {r["title"]: r for r in self.saved()}
        self.assertEqual(({"First": PR(2)}, PR(2)), (found["Second"]["waits"], found["Later"]["waitsFixPr"]))
        t.MEMORY.files.clear()  # the rebuild
        self.prs[PR(2)], self.prs[PR(3)] = {"state": "MERGED"}, {"state": "OPEN"}
        self.rebuild(*found.values())
        self.take_up()
        state = ap.load()
        entries = {e["title"]: e for e in state["pending"]}
        self.assertEqual(["Later", "Second"], sorted(entries))
        self.assertNotIn("waitsFix", entries["Later"])
        entries["Second"]["from"] = "build"
        ap.check_waits(state)
        self.assertNotIn("waitsOn", entries["Second"])

    def test_take_up_feature_parked_for_a_fix_goes_on_waiting_for_it(self):
        reason = "it was built on a PR; it waits for the fix app-fix, and goes on by itself"
        parked = self.record("Parked", "stopped", reason=reason, stoppedStage="build", waitsFix="app-fix")
        self.rebuild(parked)
        self.take_up()
        item = ap.load()["items"]["app-parked"]
        self.assertTrue(ap.stopped_for_fix(item))
        t.MEMORY.files.clear()
        self.rebuild({**parked, "waitsFixPr": PR(2)})
        self.take_up()
        item = ap.load()["items"]["app-parked"]
        self.assertEqual((PR(2), None), (ap.waits_for(item), item.get("waitsFix")))

    def test_take_up_build_on_a_reverted_pr_with_no_pr_of_its_own_is_parked(self):
        self.rebuild(self.record("One", "build", waitsFix="app-fix"))
        self.take_up()
        item = ap.load()["items"]["app-one"]
        self.assertEqual(("build", True), (item["stoppedStage"], ap.stopped_for_fix(item)))

    def test_take_up_wait_for_a_reverted_feature_waits_for_its_fix(self):
        note = self.note("n.md", f"# N\n\n## Feature\n\nWaits for: First\nWaits for: {PR(1)}\n")
        first = self.item("First", "done", pr=PR(1), revert={"sha": "abc", "fix": "app-fix"})
        state = self.state(items=[first], pending=[self.entry("Fix"), self.entry("Second", note=note)])
        self.save(state)
        second = next(r for r in self.saved() if r["title"] == "Second")
        self.assertEqual({"First": "app-fix", PR(1): "app-fix"}, second["waits"])
        state["items"]["app-fix"] = self.item("Fix", "ready", pr=PR(2))
        state["pending"] = state["pending"][1:]
        self.save(state)
        second = next(r for r in self.saved() if r["title"] == "Second")
        self.assertEqual({"First": PR(2), PR(1): PR(2)}, second["waits"])
        t.MEMORY.files.clear()  # the rebuild
        self.prs[PR(1)], self.prs[PR(2)] = {"state": "MERGED"}, {"state": "OPEN"}
        self.rebuild(second)
        self.take_up()
        state = ap.load()
        state["pending"][0]["from"] = "build"
        ap.check_waits(state)
        self.assertEqual(["First", PR(1)], state["pending"][0]["waitsOn"])
        state["waits"] = {PR(2): {"state": "MERGED", "at": LATER}}
        ap.check_waits(state)
        self.assertNotIn("waitsOn", state["pending"][0])

    def test_take_up_old_done_line_or_one_below_a_heading_does_not_count(self):
        old = self.note("old.md", "# N\n\nBuilt and merged 2029-05-01.\n")
        part = self.note("part.md", "# N\n\n## Progress\nBuilt and merged 2030-01-03: part 1.\n")
        self.rebuild(self.record("Old", "build", note=f"rs:{sq.relative(old, str(self.rs))}"),
                     self.record("Part", "build", note=f"rs:{sq.relative(part, str(self.rs))}"))
        self.assertIn("2 went back in line, 0 did not", self.take_up()[0])

    def test_take_up_damaged_queue_of_another_computer_starts_nothing(self):
        self.rebuild(self.record("One", "design"))
        (self.file.parent / "queue-desktop.md").write_text("<<<<<<< HEAD\n", encoding="utf-8")
        said = self.take_up()
        self.assertIn("queue-desktop.md cannot be read", said[0])
        self.assertEqual([], ap.load()["pending"])


class SaveNowTests(Case):
    @classmethod
    def build_repos(cls, root):
        super().build_repos(root)
        rs, origin = root / "RS.AI", root / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        for args in (("config", "user.name", "Test"), ("config", "user.email", "test@example.invalid"),
                     ("remote", "add", "origin", str(origin)), ("commit", "-q", "--allow-empty", "-m", "Start"),
                     ("push", "-q", "-u", "origin", "main")):
            git(rs, *args)

    def setUp(self):
        super().setUp()
        self.origin = self.root / "origin.git"
        self.push = True
        fake_run = ap.run

        def run(args, timeout=120, cwd=None, env=None, flags=0):
            if args[-1] != "run":
                return fake_run(args, timeout, cwd, env, flags)
            if self.push:  # what the sync does
                git(self.rs, "add", "projects")
                git(self.rs, "commit", "-q", "--allow-empty", "-m", "Sync projects/")
                git(self.rs, "push", "-q", "origin", "main")
            return 0, "", "" if self.push else "rejected"

        patcher = mock.patch.object(ap, "run", run)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_save_now_says_saved_and_names_the_build_that_starts_again(self):
        ap.save(self.state(items=[self.item("Building", "build")], pending=[self.entry("Next")]))
        self.assertEqual(["Queue saved: 2 features.", "Starts again after the Reset: Building (build)."],
                         sq.save_now(ap.here()))

    def test_save_now_not_pushed_says_why(self):
        self.push = False
        ap.save(self.state(pending=[self.entry("Next")]))
        self.assertEqual(["Queue NOT saved: the sync did not push it: rejected."], sq.save_now(ap.here()))

    def test_save_now_nothing_in_line_says_no_queue(self):
        self.assertEqual(["No queue: nothing to save."], sq.save_now(ap.here()))

    def test_save_now_a_sync_that_hangs_says_not_saved(self):
        ap.save(self.state(pending=[self.entry("Next")]))
        hang = subprocess.TimeoutExpired("me-sync.py", 180)
        fake_run = ap.run

        def run(args, *rest, **more):
            if args[-1] == "run":
                raise hang
            return fake_run(args, *rest, **more)

        with mock.patch.object(ap, "run", run):
            said = sq.save_now(ap.here())
        self.assertEqual([f"Queue NOT saved: the sync did not push it: {hang}."], said)

    def test_save_queue_command_exits_1_when_not_saved(self):
        ap.save(self.state(pending=[self.entry("Next")]))
        self.sync.OFF_SWITCH.touch()
        with mock.patch.object(sys, "argv", ["autopilot.py", "save-queue"]), contextlib.redirect_stdout(io.StringIO()) as said, \
                mock.patch.object(sys.stdout, "reconfigure", create=True), self.assertRaises(SystemExit) as stopped:
            ap.main()
        self.assertEqual(1, stopped.exception.code)
        self.assertIn("Queue NOT saved: the sync of projects/ is off", said.getvalue())

    def test_save_now_names_no_build_of_a_work_repo(self):
        work = self.item("Work thing", "build", repo=str(self.repos / "work"))
        ap.save(self.state(items=[self.item("Mine", "build"), work]))
        with mock.patch.object(ap, "own_repo", lambda repo: not repo.endswith("work")):
            self.assertEqual("Starts again after the Reset: Mine (build).", sq.save_now(ap.here())[-1])


class PullTests(unittest.TestCase):
    """The real pull, on a repo and its origin, with the real me-sync.py."""

    def setUp(self):
        folder = Path(tempfile.mkdtemp(prefix="rs-pull-test-"))
        self.addCleanup(t.remove_tree, folder)
        self.origin, self.here, other = folder / "origin.git", folder / "here", folder / "other"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(other)], check=True, capture_output=True)
        self.other = other
        self.push("projects/a.md")
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.here)], check=True)
        real = Path(__file__).resolve().parents[3] / "hooks" / "me-sync.py"
        sync = ap.load_module("rs_me_sync_pull", str(real))
        for patcher in (mock.patch.object(sync, "RS", self.here), mock.patch.object(sq, "me_sync", lambda env: sync)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def push(self, name):
        path = self.other / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")
        git(self.other, "add", "-A")
        git(self.other, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", name)
        git(self.other, "push", "-q", "origin", "HEAD:main")

    def test_pull_takes_the_newest_main(self):
        self.push("projects/b.md")
        sq.pull(ap.here())
        self.assertTrue((self.here / "projects" / "b.md").is_file())

    def test_pull_refuses_a_claude_folder_and_leaves_the_checkout(self):
        head = git(self.here, "rev-parse", "HEAD")
        self.push("projects/.claude/settings.json")
        with self.assertRaisesRegex(RuntimeError, r"^pulling RS\.AI failed: .*can run by itself.*\. Fix: look at it.*[^.]$"):
            sq.pull(ap.here())
        self.assertEqual(head, git(self.here, "rev-parse", "HEAD"))


if __name__ == "__main__":
    unittest.main()
