"""Tests for the Windows test's part of setup.py (addons/windows-test/setup.py): the task (R1) and that it starts the
runner of the checked commit of main (R2). schtasks is faked.
Run from the RS.AI folder: python hooks/tests/run_parallel.py
"""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "hooks" / "tests"))
from git_fixture import load, remove_tree, turn_off_git_maintenance  # noqa: E402

turn_off_git_maintenance()
os.environ.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
                  GIT_COMMITTER_EMAIL="t@example.invalid")
setup = load("rs_setup_for_windows_test", ROOT / "setup.py")

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


GIT = "C:/Program Files/Git/cmd/git.EXE"


class TaskTests(unittest.TestCase):
    def setUp(self):
        self.python = Path(tempfile.mkdtemp(prefix="rs-wt-python-"))  # holds a stand-in pythonw.exe
        self.addCleanup(remove_tree, self.python)
        (self.python / "pythonw.exe").write_bytes(b"")

    def register(self, sandbox, exists=True, windows=True, git=GIT, off=False):
        """The schtasks calls, and the XML handed to `/create`."""
        calls, made = [], []

        def run(args, **kwargs):
            calls.append(args[1])
            if args[1] == "/create":
                self.assertIn("/f", args)  # over a task that is there
                made.append(Path(args[args.index("/xml") + 1]).read_text(encoding="utf-16"))
            return subprocess.CompletedProcess(args, 0 if exists or args[1] != "/query" else 1, "", "")

        with mock.patch.object(setup, "windows_sandbox_on", return_value=sandbox), \
                mock.patch.object(setup, "windows_test_off", return_value=off), \
                mock.patch.object(setup.subprocess, "run", run), \
                mock.patch.object(setup.sys, "base_prefix", str(self.python)), \
                mock.patch.object(setup.shutil, "which", return_value=git), \
                mock.patch.dict(os.environ, USERDOMAIN="PC", USERNAME="user"), \
                contextlib.redirect_stdout(io.StringIO()):
            setup.register_windows_test(windows=windows)
        return calls, made

    def test_a_task_every_5_minutes_without_administrator_rights(self):
        calls, made = self.register(sandbox=True)
        self.assertEqual(calls, ["/create"])
        task = ET.fromstring(made[0].encode("utf-16"))
        self.assertEqual(task.findtext("t:Triggers/t:TimeTrigger/t:Repetition/t:Interval", namespaces=NS), "PT5M")
        self.assertEqual(task.findtext("t:Principals/t:Principal/t:RunLevel", namespaces=NS), "LeastPrivilege")
        self.assertEqual(task.findtext("t:Principals/t:Principal/t:UserId", namespaces=NS), "PC\\user")
        self.assertEqual(task.findtext("t:Settings/t:MultipleInstancesPolicy", namespaces=NS), "Queue")
        self.assertEqual(task.findtext("t:Settings/t:ExecutionTimeLimit", namespaces=NS), "PT2H")  # ends a run that hangs
        self.assertEqual(task.findtext("t:Actions/t:Exec/t:Command", namespaces=NS), str(self.python / "pythonw.exe"))
        self.assertIn(GIT, task.findtext("t:Actions/t:Exec/t:Arguments", namespaces=NS))

    def test_setup_stops_without_python_or_git(self):
        for name, python, git in (("git", True, None), ("pythonw", False, GIT)):
            with self.subTest(name):
                if not python:
                    (self.python / "pythonw.exe").unlink()

                with contextlib.redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
                    self.register(sandbox=True, git=git)

                self.assertIn(name, error.getvalue())

    def test_it_is_removed_where_the_sandbox_is_off(self):
        self.assertEqual(self.register(sandbox=False)[0], ["/query", "/delete"])
        self.assertEqual(self.register(sandbox=False, exists=False)[0], ["/query"])

    def test_switched_off_it_makes_no_task_and_removes_one_that_is_there(self):
        self.assertEqual(self.register(sandbox=True, off=True)[0], ["/query", "/delete"])
        self.assertEqual(self.register(sandbox=True, off=True, exists=False)[0], ["/query"])

    def test_the_switch_is_the_file_in_rs_ai(self):
        folder = self.python / "rs"
        (folder / "settings").mkdir(parents=True)
        with mock.patch.object(setup, "RS", folder):
            self.assertFalse(setup.windows_test_off())
            (folder / "settings" / "windows-test.off").write_bytes(b"")
            self.assertTrue(setup.windows_test_off())

    def test_nothing_happens_outside_windows(self):
        self.assertEqual(self.register(sandbox=True, windows=False), ([], []))

    def test_a_setup_run_reaches_it_after_the_other_add_ons(self):
        with mock.patch.object(setup, "register_windows_test") as register, \
                mock.patch.object(setup, "_extra_setup_without_windows_test") as others:
            setup.extra_setup()
        register.assert_called_once_with()
        others.assert_called_once_with()


class StartTests(unittest.TestCase):
    """R2: the task runs what git holds in the checked commit of main, never the files of the checkout."""

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.rs), *args], check=True, capture_output=True)

    def runner(self, word):
        (self.rs / "addons" / "windows-test" / "runner.py").write_text(
            f"import sys\nif __name__ == '__main__':\n    print('{word}', sys.argv[1:] == [r'{self.rs}'])\n",
            encoding="utf-8")

    def repo(self):
        """A throwaway RS.AI whose local main and origin/main are one commit, which holds the runner that says `main`."""
        self.rs = Path(tempfile.mkdtemp(prefix="rs-wt-start-"))
        self.addCleanup(remove_tree, self.rs)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.rs)], check=True)
        (self.rs / "addons" / "windows-test").mkdir(parents=True)
        (self.rs / "scripts").mkdir()
        shutil.copy(ROOT / "scripts" / "main_check.py", self.rs / "scripts")
        self.runner("main")
        self.git("add", "-A")
        self.git("commit", "-qm", "main")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def start(self):
        start = setup.windows_test_start(shutil.which("git"))
        done = subprocess.run([sys.executable, "-I", "-c", start, str(self.rs)], capture_output=True,
                              text=True, cwd=self.rs, env=dict(os.environ, PATH=""))  # git is not looked up
        return done.returncode, done.stdout.strip() or done.stderr

    def test_another_branch_and_a_local_change_have_no_effect(self):
        self.repo()
        self.git("checkout", "-qb", "other")
        self.runner("branch")
        self.git("commit", "-qam", "branch")
        self.runner("local")

        self.assertEqual(self.start(), (0, "main True"))

    def test_a_newer_origin_main_runs_only_when_it_passes_the_check(self):
        self.repo()
        self.git("checkout", "-qb", "newer")
        self.runner("newer")
        self.git("commit", "-qam", "newer")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("checkout", "-q", "main")
        self.git("remote", "add", "origin", "https://example.invalid/o/r.git")  # not GitHub: nothing can be checked

        self.assertEqual(self.start(), (0, "main True"))
        self.git("remote", "set-url", "origin", str(self.rs))  # a folder of this computer passes
        self.assertEqual(self.start(), (0, "newer True"))


if __name__ == "__main__":
    unittest.main()
