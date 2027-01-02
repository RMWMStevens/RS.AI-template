"""Tests for when run_parallel.py runs the template's tests, what it prints and in which order it starts the runs."""

import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_parallel  # noqa: E402


def git_answers(*answers):
    """Stands in for git: one (exit code, output) per call."""
    return unittest.mock.patch.object(run_parallel.subprocess, "run", side_effect=[
        subprocess.CompletedProcess([], code, stdout=out) for code, out in answers])


def free(*values):
    """Stands in for the disk: one free size per look, then the last one again."""
    left = list(values)
    return unittest.mock.patch.object(run_parallel.shutil, "disk_usage",
                                      lambda path: unittest.mock.Mock(free=left.pop(0) if len(left) > 1 else left[0]))


def memory(*values):
    """Stands in for the memory check: one low/not-low answer per look, then the last one again."""
    left = list(values)
    return unittest.mock.patch.object(run_parallel, "low_memory",
                                      lambda: left.pop(0) if len(left) > 1 else left[0])


class TemplateChangedTests(unittest.TestCase):
    def test_no_change_and_no_new_file_skips_them(self):
        with git_answers((0, b""), (0, b"")):
            self.assertFalse(run_parallel.template_changed())

    def test_a_changed_file_runs_them(self):
        with git_answers((0, b"scripts/template/map.json\n")):
            self.assertTrue(run_parallel.template_changed())

    def test_a_new_file_runs_them(self):
        with git_answers((0, b""), (0, b"addons/template/new.py\n")):
            self.assertTrue(run_parallel.template_changed())

    def test_they_run_when_git_cannot_say(self):
        with git_answers((128, b"")):
            self.assertTrue(run_parallel.template_changed())
        with unittest.mock.patch.object(run_parallel.subprocess, "run", side_effect=OSError("no git")):
            self.assertTrue(run_parallel.template_changed())


class RunsTests(unittest.TestCase):
    def test_runs_says_how_many_run_at_once(self):
        for argv, at_once in (([], 8), (["--runs", "3"], 3)):
            with unittest.mock.patch.object(run_parallel, "FOLDERS", []), \
                    unittest.mock.patch.object(run_parallel, "ThreadPoolExecutor") as pool, \
                    unittest.mock.patch.object(run_parallel.sys, "stdout"):
                pool.return_value.__enter__.return_value.map.return_value = []
                run_parallel.main(argv)
            pool.assert_called_once_with(at_once)

    def test_main_prints_seconds_of_each_run_and_ends_with_the_summary(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "tests"
            folder.mkdir()
            for stem, body in (("test_quick", "pass"), ("test_broken", "self.fail()")):
                (folder / f"{stem}.py").write_text(
                    f"import unittest\nclass T(unittest.TestCase):\n    def test_it(self):\n        {body}\n",
                    encoding="utf-8")
            printed = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")  # main() reconfigures it, as a real stdout
            with unittest.mock.patch.object(run_parallel, "ROOT", Path(temp)), free(run_parallel.ROOM), memory(False), \
                    unittest.mock.patch.object(run_parallel, "FOLDERS", [folder]), contextlib.redirect_stdout(printed):
                self.assertEqual(1, run_parallel.main(["--runs", "1"]))
            printed.flush()
            lines = printed.buffer.getvalue().decode("utf-8").splitlines()
        for stem in ("test_quick", "test_broken"):
            self.assertEqual(1, sum(line.endswith(f" s  tests/{stem}") for line in lines), stem)
        self.assertEqual("1 of 2 runs passed", lines[-1])


class LowMemoryTests(unittest.TestCase):
    def test_linux_is_low_under_the_room_for_ram(self):
        pc, room = unittest.mock.Mock(), run_parallel.MEMORY_ROOM
        with unittest.mock.patch.multiple(run_parallel, LINUX=True, PC_LINUX=pc):
            for ram, low in ((room, False), (room - 1, True), (2 * room, False)):
                pc.memory.return_value = (ram, ram)
                with self.subTest(ram=ram):
                    self.assertEqual(low, run_parallel.low_memory())

    def test_windows_does_not_read_memory(self):
        pc = unittest.mock.Mock()
        with unittest.mock.patch.multiple(run_parallel, WINDOWS=True, LINUX=False, PC_LINUX=pc):
            self.assertFalse(run_parallel.low_memory())
        pc.memory.assert_not_called()

    def test_a_read_error_propagates(self):
        pc = unittest.mock.Mock()
        pc.memory.side_effect = OSError("no counters")
        with unittest.mock.patch.multiple(run_parallel, LINUX=True, PC_LINUX=pc):
            with self.assertRaisesRegex(OSError, "no counters"):
                run_parallel.low_memory()


class RoomTests(unittest.TestCase):
    def setUp(self):
        patch = memory(False)
        patch.start()
        self.addCleanup(patch.stop)

    def test_room_waits_until_there_is_room(self):
        room = run_parallel.Room()
        with free(0, 0, run_parallel.ROOM), unittest.mock.patch.object(run_parallel, "LOOK", 0.01), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            with room():
                self.assertEqual(1, room.running)
        self.assertEqual((0, None), (room.running, room.stuck))
        self.assertIn("little room", printed.getvalue())

    def test_room_goes_on_one_run_at_a_time_when_none_comes(self):
        room, order = run_parallel.Room(), []

        def second():
            with room():
                order.append("second")

        with free(0), unittest.mock.patch.multiple(run_parallel, PATIENCE=0.05, LOOK=0.01), \
                contextlib.redirect_stdout(io.StringIO()):
            other = threading.Thread(target=second)
            with room():
                other.start()
                other.join(0.3)
                order.append("first ends")
            other.join(10)
        self.assertEqual(["first ends", "second"], order)

    def test_memory_waits_until_there_is_enough(self):
        room, order = run_parallel.Room(), []
        low, printed_memory = threading.Event(), threading.Event()

        def memory_reading():
            return low.is_set()

        def print_and_signal(*args, **kwargs):
            print(*args, **kwargs)
            printed_memory.set()

        def second():
            with room():
                order.append("second")

        with free(run_parallel.ROOM), unittest.mock.patch.object(run_parallel, "low_memory", memory_reading), \
                unittest.mock.patch.object(run_parallel, "print", side_effect=print_and_signal, create=True), \
                unittest.mock.patch.multiple(run_parallel, PATIENCE=0.05, LOOK=0.01), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            other = threading.Thread(target=second, daemon=True)
            with room():
                low.set()
                other.start()
                self.assertTrue(printed_memory.wait(1))
                self.assertEqual([], order)
                self.assertEqual(1, printed.getvalue().count("little memory: one run at a time"))
                low.clear()
            other.join(10)
        self.assertEqual(["second"], order)
        self.assertEqual((0, None), (room.running, room.stuck))
        self.assertEqual(1, printed.getvalue().count("little memory: one run at a time"))

    def test_memory_goes_on_one_run_at_a_time_when_none_comes(self):
        room, order = run_parallel.Room(), []
        waiting = threading.Event()
        real_wait = room.changed.wait

        def wait_for_room(timeout):
            waiting.set()
            return real_wait(timeout)

        def second():
            with room():
                order.append("second")

        with free(run_parallel.ROOM), memory(True), \
                unittest.mock.patch.object(room.changed, "wait", side_effect=wait_for_room), \
                unittest.mock.patch.multiple(run_parallel, PATIENCE=0.05, LOOK=0.01), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            other = threading.Thread(target=second, daemon=True)
            with room():
                other.start()
                self.assertTrue(waiting.wait(1))
                self.assertEqual([], order)
                self.assertTrue(other.is_alive())
                order.append("first ends")
            other.join(10)
            self.assertFalse(other.is_alive())
        self.assertEqual(["first ends", "second"], order)
        self.assertIsNone(room.stuck)
        self.assertEqual(1, printed.getvalue().count("little memory: one run at a time"))
        self.assertNotIn("waiting up to", printed.getvalue())

    def test_low_temp_room_keeps_the_wait_when_memory_is_low(self):
        room, order = run_parallel.Room(), []
        now, waiting = [0.0], threading.Event()
        real_wait = room.changed.wait

        def wait_for_room(timeout):
            if room.running:
                waiting.set()
                return real_wait(timeout)
            now[0] += timeout
            return real_wait(0)

        def second():
            with room():
                order.append("second")

        with free(0), memory(True), \
                unittest.mock.patch.object(run_parallel.time, "monotonic", lambda: now[0]), \
                unittest.mock.patch.object(room.changed, "wait", side_effect=wait_for_room), \
                unittest.mock.patch.multiple(run_parallel, PATIENCE=2, LOOK=1), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            other = threading.Thread(target=second, daemon=True)
            with room():
                self.assertEqual(2, now[0])
                other.start()
                self.assertTrue(waiting.wait(1))
                self.assertEqual([], order)
                self.assertTrue(other.is_alive())
                order.append("first ends")
            other.join(10)
            self.assertFalse(other.is_alive())
        self.assertEqual(["first ends", "second"], order)
        self.assertEqual(0, room.running)
        self.assertIn("waiting up to 2 s", printed.getvalue())
        self.assertEqual(1, printed.getvalue().count("little memory: one run at a time"))

    def test_enough_memory_allows_eight_runs_at_once(self):
        room, barrier, errors = run_parallel.Room(), threading.Barrier(8), []

        def work():
            try:
                with room():
                    barrier.wait(timeout=2)
            except Exception as e:  # noqa: BLE001  the test reports every thread's error
                errors.append(e)

        with free(run_parallel.ROOM), memory(False):
            threads = [threading.Thread(target=work) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(10)
        self.assertEqual([], errors)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(0, room.running)

    def test_run_has_a_temp_folder_of_its_own_that_is_removed_after_it(self):
        seen = []

        def started(args, env, **keys):
            seen.append(env["TMPDIR"])
            with open(os.path.join(env["TMPDIR"], "left"), "w", encoding="utf-8") as f:
                f.write("x")
            return subprocess.CompletedProcess(args, 0, "", "")

        with unittest.mock.patch.object(run_parallel.subprocess, "run", started), free(run_parallel.ROOM):
            for _ in range(2):
                run_parallel.run((Path("."), ["test_x"]), run_parallel.Room())
        self.assertNotEqual(*seen)
        self.assertEqual([False, False], [os.path.exists(folder) for folder in seen])


class StartOrderTests(unittest.TestCase):
    JOBS = [("hooks", ["test_a"]), ("hooks", ["test_me_sync.T.test_b"]),
            ("addons", [run_parallel.FIRST[1]]), ("addons", [run_parallel.FIRST[0]])]

    def test_start_order_on_windows_long_files_of_a_later_folder_start_first(self):
        with unittest.mock.patch.object(run_parallel, "WINDOWS", True):
            self.assertEqual([self.JOBS[i] for i in (3, 2, 0, 1)], run_parallel.start_order(self.JOBS))

    def test_start_order_elsewhere_stays_as_it_came(self):
        with unittest.mock.patch.object(run_parallel, "WINDOWS", False):
            self.assertEqual(self.JOBS, run_parallel.start_order(self.JOBS))

    def test_first_names_only_files_that_exist(self):
        stems = {path.stem for folder in run_parallel.FOLDERS for path in folder.glob("test*.py")}
        self.assertLessEqual(set(run_parallel.FIRST) - stems, {"test_second_review", "test_setup_ps1"})  # not in the template


if __name__ == "__main__":
    unittest.main()
