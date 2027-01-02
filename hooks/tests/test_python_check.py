"""Runs hooks/python-check.sh the way Claude Code starts a shell hook, with stand-ins for `python` first on PATH."""

import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from git_fixture import hook_commands, hook_shell, remove_tree  # noqa: E402

SHELL = hook_shell()
[COMMAND] = hook_commands("SessionStart", "python-check.sh")


@unittest.skipUnless(SHELL, "needs Git's bash on Windows")
class PythonCheckTests(unittest.TestCase):
    def run_check(self, python=None, **extra):
        """Runs the hook with `python` as a shell script of that body, or with the real python. Returns what it
        printed and the seconds it took."""
        env = {**os.environ, **extra}
        if python is not None:
            folder = Path(tempfile.mkdtemp())
            self.addCleanup(remove_tree, folder)
            stand_in = folder / "python"
            stand_in.write_text(f"#!/bin/sh\n{python}\n", encoding="utf-8", newline="\n")
            stand_in.chmod(0o755)
            env["PATH"] = f"{folder}{os.pathsep}{env['PATH']}"
        started = time.monotonic()
        done = subprocess.run([*SHELL, COMMAND], input='{"source":"startup"}', capture_output=True, text=True,
                              encoding="utf-8", env=env, timeout=30)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return json.loads(done.stdout), time.monotonic() - started

    def test_a_python_that_runs_says_nothing(self):
        said, _ = self.run_check("echo 'Python 3.15.3'")

        self.assertEqual(said, {})

    def test_a_python_that_fails_is_warned_about(self):
        for body, code in (("echo 'Python was not found; run without arguments' >&2\nexit 49", 49),
                           ("exit 0", 0)):
            with self.subTest(body=body):
                said, _ = self.run_check(body)

                self.assertIn(f"`python --version` failed (exit code {code})", said["systemMessage"])
                self.assertIn("python: ", said["systemMessage"])

    def test_the_fix_fits_the_system(self):
        for system, fix in (("msys", "run setup.ps1"), ("linux-gnu", "python-is-python3")):
            with self.subTest(system=system):
                said, _ = self.run_check("exit 1", OSTYPE=system)

                self.assertIn(fix, said["systemMessage"])

    def test_a_python_that_hangs_is_warned_about_after_10_s(self):
        said, seconds = self.run_check("exec sleep 25")

        self.assertIn("`python --version` did not answer within 10 s", said["systemMessage"])
        self.assertLess(seconds, 20)  # the hook's output closed: nothing that hangs holds it open


if __name__ == "__main__":
    unittest.main()
