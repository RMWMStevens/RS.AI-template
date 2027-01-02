"""Tests for the temp folder of a run_parallel.py run."""

import own_home  # noqa: F401  (first: the empty home of this run)

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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


# what a test file sees after its first import
SEES = ("import sys; sys.path.insert(0, sys.argv[1]); import own_home, os, tempfile; "
        "print(os.environ['TMPDIR']); print(tempfile.gettempdir())")


@unittest.skipIf(os.name == "nt", "a feature has a temp folder of its own only on Linux")
class OwnHomeTempTests(unittest.TestCase):
    def setUp(self):
        """A copy of own_home.py whose root of the features' folders is one of this test: the autopilot removes the
        folders in the real one that no process uses."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = temp.name
        text = Path(__file__).with_name("own_home.py").read_text(encoding="utf-8")
        self.assertIn('"/tmp/rs-ap"', text)
        Path(self.root, "own_home.py").write_text(text.replace('"/tmp/rs-ap"', repr(self.root)), encoding="utf-8")

    def sees(self, temp):
        os.makedirs(temp)
        result = subprocess.run([sys.executable, "-B", "-c", SEES, self.root], env={**os.environ, "TMPDIR": temp},
                                capture_output=True, text=True, check=True)
        return result.stdout.split("\n")[:2]

    def test_a_features_temp_folder_moves_the_temp_files_one_level_down_until_the_end(self):
        feature = os.path.join(self.root, "feature")
        moved, used = self.sees(feature)
        self.assertEqual((feature, moved), (os.path.dirname(moved), used))
        self.assertFalse(os.path.exists(moved))

    def test_another_temp_folder_stays(self):
        other = os.path.join(self.root, "feature", "deeper")
        self.assertEqual([other, other], self.sees(other))


if __name__ == "__main__":
    unittest.main()
