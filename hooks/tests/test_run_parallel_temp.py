"""Tests for the temp folder of a run_parallel.py run."""

import own_home  # noqa: F401  (first: the empty home of this run)

import os
import subprocess
import sys
import tempfile
import unittest

import run_parallel

LEAVES = ("import os, tempfile; folder = tempfile.mkdtemp(); path = os.path.join(folder, 'f'); "
          "open(path, 'w').close(); os.chmod(path, 0o400); os.chmod(folder, 0o500); print(folder)")


class OwnTempTests(unittest.TestCase):
    def test_own_temp_a_started_process_leaves_nothing_behind(self):
        before = tempfile.gettempdir(), os.environ.get("TMPDIR")
        with run_parallel.own_temp() as folder:
            made = subprocess.run([sys.executable, "-I", "-c", LEAVES], capture_output=True, text=True, check=True)
            self.assertEqual(folder, tempfile.gettempdir())
            self.assertEqual(folder, os.path.dirname(made.stdout.strip()))
        self.assertFalse(os.path.exists(folder))
        self.assertEqual(before, (tempfile.gettempdir(), os.environ.get("TMPDIR")))

    def test_own_temp_is_removed_after_ctrl_c(self):
        with self.assertRaises(KeyboardInterrupt), run_parallel.own_temp() as folder:
            tempfile.mkdtemp()
            raise KeyboardInterrupt
        self.assertFalse(os.path.exists(folder))


if __name__ == "__main__":
    unittest.main()
