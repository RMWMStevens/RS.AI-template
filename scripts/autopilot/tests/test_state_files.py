"""Tests of the files the state is kept in (docs/autopilot.md → Files): state.json, finished.json and ticks.json. They
use the real `ap.Disk`, in a temporary folder. Every name is synthetic."""
import own_home  # noqa: F401  (first: the empty home of this run)

import builtins
import contextlib
import copy
import io
import json
import os
import tempfile
import unittest
import unittest.mock
from datetime import timedelta

import test_autopilot as base
from git_fixture import remove_tree

ap = base.ap
tearDownModule = base.tearDownModule


def item(key, stage, **more):
    return {"key": key, "stage": stage, "repo": "C:/repo", "title": key, "history": [f"{key} added"], **more}


def state(*items, **more):
    return {"items": {i["key"]: i for i in items}, "pending": [], "reported": {}, "inbox": [], **more}


class Files(unittest.TestCase):
    def setUp(self):
        os.makedirs(ap.HOME, exist_ok=True)
        self.folder = tempfile.mkdtemp(prefix="rs-state-test-")
        self.addCleanup(remove_tree, self.folder)
        names = {"STATE": "state.json", "FINISHED": "finished.json", "TICKS": "ticks.json", "LOCK": "state.lock",
                 "LOG": "autopilot.log"}
        for name, file in names.items():
            self.patch(name, os.path.join(self.folder, file))
        self.patch("DISK", ap.Disk())

    def patch(self, name, value):
        patcher = unittest.mock.patch.object(ap, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def put(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def on_disk(self, path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def files(self):
        """Every state file that is there, as bytes."""
        found = {}
        for path in (ap.STATE, ap.FINISHED, ap.TICKS):
            if os.path.exists(path):
                with open(path, "rb") as f:
                    found[os.path.basename(path)] = f.read()
        return found

    def replaced(self, state_):
        """The names of the files `save` replaces, in order."""
        names, real = [], ap.replace_file

        def replace(tmp, path):
            names.append(os.path.basename(path))
            real(tmp, path)

        with unittest.mock.patch.object(ap, "replace_file", replace):
            ap.save(state_)
        return names


class SplitTests(Files):
    def test_save_of_an_unchanged_state_writes_no_file(self):
        for first in (state(item("a", "build"), item("b", "done"), beat="2026-12-25T10:00:00Z"), state()):
            with self.subTest(first):
                ap.save(first)
                self.assertEqual(self.replaced(ap.load()), [])

    def test_a_new_home_gets_no_empty_finished_or_ticks_file(self):
        self.assertEqual(self.replaced(ap.load()), ["state.json"])

    def test_a_tick_that_changes_only_the_clocks_writes_only_ticks(self):
        ap.save(state(item("a", "done"), beat="2026-12-25T10:00:00Z"))
        clock = base.Clock()
        self.patch("utcnow", clock)
        written = []
        for _ in range(2):
            now = ap.load()
            ap.tick(now, False, {})
            now["beat"] = ap.now_iso()
            written.append(self.replaced(now))
            clock.forward(1)
        self.assertEqual(written[1], ["ticks.json"])
        self.assertEqual((ap.load()["beat"], ap.load()["chatsAt"]), (now["beat"], now["chatsAt"]))

    def test_status_shows_the_last_tick_and_when_the_chats_were_read(self):
        beat, chats_at = "2026-12-20T10:11:00Z", "2026-12-20T08:09:00Z"
        ap.save(state(item("a", "build", chat={"id": "c1", "stage": "build"}), loop=ap.proc_token(os.getpid()), beat=beat,
                      chatsAt=chats_at))
        self.assertNotIn("beat", self.on_disk(ap.STATE))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ap.cmd_status()
        self.assertIn(f"last tick {ap.hm(beat)}", out.getvalue())
        self.assertIn(f"as checked at {ap.hm(chats_at)}", out.getvalue())

    def test_an_item_that_finishes_moves_to_finished(self):
        ap.save(state(item("a", "build"), item("b", "build")))
        now = ap.load()
        for stage in ("done", "answered", "closed", "dropped"):
            with self.subTest(stage):
                now["items"]["a"]["stage"] = stage
                ap.save(now)
                self.assertEqual(list(self.on_disk(ap.STATE)["items"]), ["b"])
                self.assertEqual(self.on_disk(ap.FINISHED), {"a": now["items"]["a"]})
                self.assertEqual(ap.load(), now)

    def test_an_item_that_starts_again_moves_back(self):
        ap.save(state(item("a", "answered"), item("b", "done")))
        now = ap.load()
        now["items"]["a"]["stage"] = "ask"
        ap.save(now)
        self.assertEqual(list(self.on_disk(ap.STATE)["items"]), ["a"])
        self.assertEqual(list(self.on_disk(ap.FINISHED)), ["b"])
        self.assertEqual(ap.load(), now)

    def test_a_finished_item_stays_in_state_while_its_deploy_is_watched(self):
        ap.save(state(item("a", "done", watch={"sha": "abc1234"})))
        self.assertEqual(list(self.on_disk(ap.STATE)["items"]), ["a"])
        now = ap.load()
        now["items"]["a"].pop("watch")
        ap.save(now)
        self.assertEqual(self.on_disk(ap.STATE)["items"], {})
        self.assertEqual(list(self.on_disk(ap.FINISHED)), ["a"])

    def test_the_unfinished_items_keep_their_order(self):
        ap.save(state(item("z", "build"), item("old", "done"), item("a", "design"), item("m", "stopped")))
        now = ap.load()
        self.assertEqual([k for k, i in now["items"].items() if not ap.is_finished(i)], ["z", "a", "m"])
        self.assertEqual(sorted(now["items"]), ["a", "m", "old", "z"])

    def test_an_old_single_state_file_loads_as_it_is_and_the_first_save_splits_it(self):
        old = state(item("a", "build"), item("b", "done"), item("c", "done", watch={"sha": "abc1234"}), item("d", "dropped"),
                    beat="2026-12-25T10:00:00Z", chatsAt="2026-12-25T09:59:00Z", waits={})
        self.put(ap.STATE, json.dumps(old, indent=1))
        self.assertEqual(ap.load(), old)
        ap.save(ap.load())
        self.assertEqual(ap.load(), old)
        self.assertEqual(list(self.on_disk(ap.STATE)["items"]), ["a", "c"])
        self.assertEqual(list(self.on_disk(ap.FINISHED)), ["b", "d"])
        self.assertEqual(self.on_disk(ap.TICKS), {"beat": old["beat"], "chatsAt": old["chatsAt"]})

    def test_an_item_in_both_files_is_read_from_state(self):
        self.put(ap.STATE, json.dumps(state(item("a", "build"))))
        self.put(ap.FINISHED, json.dumps({"a": item("a", "done")}))
        self.assertEqual(ap.load()["items"], {"a": item("a", "build")})

    def test_a_crash_between_two_writes_loses_no_item(self):
        cases = {"finishes": (state(item("a", "build"), item("x", "done")), {"a": "done"}, 2),
                 "starts again": (state(item("a", "done"), item("x", "done")), {"a": "build"}, 2),
                 "both": (state(item("a", "build"), item("b", "done"), item("x", "done")), {"a": "done", "b": "build"}, 3)}
        for name, (old, stages, writes) in cases.items():
            new = copy.deepcopy(old)
            for key, stage in stages.items():
                new["items"][key]["stage"] = stage
            for failing in range(1, writes + 2):
                with self.subTest(name, failing=failing):
                    self.put(ap.STATE, json.dumps(state()))  # from nothing, then the old state
                    self.put(ap.FINISHED, "{}")
                    ap.save(copy.deepcopy(old))
                    calls, real = [], ap.replace_file

                    def replace(tmp, path):
                        calls.append(path)
                        if len(calls) == failing:
                            raise OSError("synthetic crash")
                        real(tmp, path)

                    crashed = False
                    with unittest.mock.patch.object(ap, "replace_file", replace):
                        try:
                            ap.save(copy.deepcopy(new))
                        except OSError:
                            crashed = True
                    self.assertEqual(crashed, failing <= writes, calls)
                    found = ap.load()["items"]
                    self.assertEqual(sorted(found), sorted(old["items"]))
                    for key, one in found.items():
                        self.assertIn(one, (old["items"][key], new["items"][key]))
                    if not crashed:
                        self.assertEqual(ap.load(), new)

    def test_a_new_inbox_line_changes_the_file_the_waiter_watches(self):
        ap.save(state(item("a", "done"), beat="2026-12-25T10:00:00Z"))
        old = 10**18  # a time long past, so a new write shows however coarse the file system's clock is
        os.utime(ap.STATE, ns=(old, old))
        now = ap.load()
        now["beat"] = "2026-12-25T10:01:00Z"
        ap.save(now)
        self.assertEqual(ap.changed_at(ap.STATE), old)
        now["inbox"].append({"kind": "NOTE", "key": "a", "text": "a line"})
        ap.save(now)
        self.assertNotEqual(ap.changed_at(ap.STATE), old)


class UnreadableTests(Files):
    def setUp(self):
        super().setUp()
        self.good = state(item("a", "build"), item("b", "done"), beat="2026-12-25T10:00:00Z")
        ap.save(self.good)

    def test_a_file_that_cannot_be_parsed_is_an_error_that_names_it_and_nothing_is_saved_over_it(self):
        new = state(item("a", "done"), item("c", "build"), beat="2026-12-25T11:00:00Z")
        for path in (ap.STATE, ap.FINISHED, ap.TICKS):
            for damage in (b"{half", b"", b"[]", b"\xff\xfe"):
                with self.subTest(os.path.basename(path), damage=damage):
                    with open(path, "rb") as f:
                        whole = f.read()
                    with open(path, "wb") as f:
                        f.write(damage)
                    before = self.files()
                    for call in (ap.load, lambda: ap.save(copy.deepcopy(new))):
                        with self.assertRaises(ap.StateError) as caught:
                            call()
                        self.assertIn(path, str(caught.exception))
                    self.assertEqual(self.files(), before)
                    with open(path, "wb") as f:
                        f.write(whole)

    def test_a_missing_file_counts_as_empty(self):
        os.remove(ap.FINISHED)
        os.remove(ap.TICKS)
        self.assertEqual(ap.load(), state(item("a", "build")))

    def refusing(self, times):
        """`open` that Windows refuses `times` times for state.json."""
        real, left = builtins.open, [times]

        def refuse(path, *args, **kwargs):
            if path == ap.STATE and left[0]:
                left[0] -= 1
                raise PermissionError("synthetic")
            return real(path, *args, **kwargs)

        return unittest.mock.patch.object(builtins, "open", refuse)

    def test_a_file_that_windows_refuses_for_a_moment_is_tried_again(self):
        with unittest.mock.patch.object(ap.time, "sleep", lambda _: None):
            with self.refusing(19):
                self.assertEqual(ap.load(), self.good)
            with self.refusing(20), self.assertRaises(ap.StateError) as caught:
                ap.load()
        self.assertIn(ap.STATE, str(caught.exception))

    def test_a_command_stops_with_the_message(self):
        self.put(ap.FINISHED, "{half")
        for args in (["status"], ["drop", "a"]):
            with self.subTest(args), unittest.mock.patch.object(ap.sys, "argv", ["autopilot.py", *args]), \
                    self.assertRaises(SystemExit) as caught:
                ap.main()
            self.assertIn(ap.FINISHED, str(caught.exception))

    def test_a_review_worker_hands_the_message_to_the_call_that_waits(self):
        self.put(ap.STATE, "{half")
        ap.save_json(os.path.join(self.folder, "job.json"), {"worktree": self.folder, "branch": "b", "places": [ap.VIBE]})
        ap.review_run(self.folder)
        error = ap.load_json(os.path.join(self.folder, "result.json"), {})["error"]
        self.assertIn("state.json cannot be read", error)

    def test_a_failed_progress_build_is_logged(self):
        self.put(ap.STATE, "{half")
        self.patch("build_progress", lambda since=None: ap.load())
        with self.assertRaises(SystemExit) as caught:
            ap.cmd_progress()
        self.assertIn(ap.STATE, str(caught.exception))
        self.assertIn("progress: the build failed", ap.read(ap.LOG))

    def test_the_waiter_stops_with_the_message(self):
        self.put(ap.STATE, "{half")

        def sleep(_):
            raise AssertionError("the waiter waits on instead")

        with unittest.mock.patch.object(ap.time, "sleep", sleep), contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaises(ap.StateError):
            ap.cmd_wait(take_over=True)

    def test_the_loop_logs_it_and_tries_again_at_the_next_tick(self):
        with open(ap.STATE, "rb") as f:
            whole = f.read().decode()
        ticks = []

        def repair(*_):
            self.put(ap.STATE, whole)

        def damage(now, first, progress):
            ticks.append(sorted(now["items"]))
            if len(ticks) == 1:
                self.put(ap.FINISHED, "{half")

        def nap(woken, watch):
            self.put(ap.FINISHED, json.dumps({"b": self.good["items"]["b"]}))

        self.put(ap.STATE, "{half")  # unreadable when the loop starts, and finished.json after its first tick
        with unittest.mock.patch.object(ap.time, "sleep", repair), unittest.mock.patch.object(ap, "nap", nap), \
                unittest.mock.patch.object(ap, "tick", damage), \
                unittest.mock.patch.object(ap, "has_work", lambda now: len(ticks) < 2), \
                unittest.mock.patch.object(ap, "restart_on_new_code", lambda now, born: False):
            ap.cmd_loop(False)
        self.assertEqual(ticks, [["a", "b"], ["a", "b"]])
        log = ap.read(ap.LOG)
        self.assertIn(f"loop: {ap.STATE} cannot be read", log)


if __name__ == "__main__":
    unittest.main()
