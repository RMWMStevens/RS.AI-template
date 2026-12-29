"""Tests for when run_parallel.py runs the template's tests."""

import subprocess
import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_parallel  # noqa: E402


def git_answers(*answers):
    """Stands in for git: one (exit code, output) per call."""
    return unittest.mock.patch.object(run_parallel.subprocess, "run", side_effect=[
        subprocess.CompletedProcess([], code, stdout=out) for code, out in answers])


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


if __name__ == "__main__":
    unittest.main()
