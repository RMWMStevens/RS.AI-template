"""Tests of scripts/run_tree.py, and that the callers that run git and claude end a hanging child with its parent."""
import own_home  # noqa: F401  (first: the empty home of this run)

import importlib.util
import os
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_autopilot as base  # noqa: E402

ap = base.ap
SCRIPT = HERE.parents[1] / "run_tree.py"
PYTHON = Path(sys.executable).as_posix()
HANG = "import os, time; print(os.getpid(), flush=True); time.sleep(60)"  # prints its pid, then hangs
PARENT = f"import subprocess, sys; subprocess.run([sys.executable, '-c', '{HANG}'])"
ORPHAN = ("import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
          "open(sys.argv[1], 'w').write(str(p.pid))")  # ends at once, its child goes on
TIMEOUT = 4  # seconds: enough for the child to print its pid on a busy PC


def tearDownModule():
    base.tearDownModule()


def load():
    spec = importlib.util.spec_from_file_location("run_tree", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RunTreeTests(unittest.TestCase):
    def setUp(self):
        self.tree = load()

    def times_out(self, call):
        """`call` raises TimeoutExpired. Returns the pid that the hanging child printed."""
        with self.assertRaises(subprocess.TimeoutExpired) as cm:
            call()
        self.assertEqual(cm.exception.timeout, TIMEOUT)
        pid = (cm.exception.stdout or "").strip()
        self.assertTrue(pid.isdigit(), f"the child gave no pid: {pid!r}")
        self.end_later(pid)
        return pid

    def end_later(self, pid):
        """Ends a child that still runs after the test. By its token: Windows may have given its pid to another program."""
        if ap.pid_alive(pid):
            self.addCleanup(ap.kill_tree, ap.proc_token(int(pid)))

    def assert_gone(self, pid):
        deadline = time.monotonic() + 5
        while ap.pid_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(ap.pid_alive(pid), f"the child {pid} still runs")

    def test_returns_the_code_and_both_outputs(self):
        done = self.tree.run_tree([sys.executable, "-c", "import sys; print(sys.stdin.read()); print('e', file=sys.stderr); sys.exit(3)"],
                                  30, input="x", text=True)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (3, "x\n", "e\n"))

    def test_a_timeout_ends_the_child_too_and_keeps_what_it_printed(self):
        self.assert_gone(self.times_out(lambda: self.tree.run_tree([sys.executable, "-c", PARENT], TIMEOUT, text=True)))

    @unittest.skipUnless(os.name == "nt", "taskkill is a program of Windows")
    def test_a_timeout_ends_the_program_when_taskkill_fails_is_missing_or_hangs(self):
        for name, effect in (("fails", lambda args, **kw: subprocess.CompletedProcess(args, 1)),
                             ("missing", FileNotFoundError("taskkill")), ("hangs", subprocess.TimeoutExpired("taskkill", 10))):
            with self.subTest(name), unittest.mock.patch.object(self.tree.subprocess, "run", side_effect=effect) as taskkill:
                pid = self.times_out(lambda: self.tree.run_tree([sys.executable, "-c", HANG], TIMEOUT, text=True))
                self.assertGreater(taskkill.call_args.kwargs["timeout"], 0)
                self.assert_gone(pid)

    def test_a_child_whose_parent_already_ended_goes_on_but_does_not_hold_the_call(self):
        self.tree.DRAIN_LIMIT = 1
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "pid"
            with self.assertRaises(subprocess.TimeoutExpired):
                self.tree.run_tree([sys.executable, "-c", ORPHAN, str(file)], TIMEOUT)
            pid = file.read_text()
        self.end_later(pid)
        if os.name == "nt":
            self.assertTrue(ap.pid_alive(pid), "the call waited until the child ended")
        else:  # it is still in the program's process group, which ends as a whole
            self.assert_gone(pid)

    def test_a_git_that_hangs_in_a_child_ends_with_that_child(self):
        self.assert_gone(self.times_out(lambda: ap.run(["git", "-c", f'alias.hang=!"{PYTHON}" -c "{HANG}"', "hang"], TIMEOUT)))

    def test_a_claude_review_that_hangs_in_a_child_ends_with_that_child(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            job = {"worktree": tmp, "brief": "b", "model": "opus"}
            with unittest.mock.patch.object(ap, "REVIEW_TIMEOUT", TIMEOUT), \
                    unittest.mock.patch.object(ap.shutil, "which", lambda name: sys.executable), \
                    unittest.mock.patch.object(ap, "claude_review_flags", lambda model, folder: ["-c", PARENT]):
                self.assert_gone(self.times_out(lambda: ap.review_on(ap.PRIMARY, job, tmp)))


if __name__ == "__main__":
    unittest.main()
