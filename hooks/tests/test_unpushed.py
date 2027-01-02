"""Tests for scripts/unpushed.py, on repos in a temp folder."""

import own_home  # noqa: F401  (first: the empty home of this run)

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "unpushed.py"


class UnpushedTest(unittest.TestCase):
    def git(self, folder, *args):
        subprocess.run(["git", "-C", str(folder), "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
                       check=True, capture_output=True)

    def test_commits_and_files_that_are_only_here(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("clean", "work"):
                (root / name).mkdir()
                self.git(root / name, "init", "-q")
                (root / name / "a.txt").write_text("a", encoding="utf-8")
                self.git(root / name, "add", ".")
                self.git(root / name, "commit", "-qm", "First")
            self.git(root / "clean", "update-ref", "refs/remotes/origin/main", "HEAD")
            shutil.copytree(root / "clean", root / "loose")
            self.git(root / "loose", "checkout", "-q", "--detach")
            self.git(root / "loose", "commit", "-q", "--allow-empty", "-m", "loose")
            (root / "work" / "b.txt").write_text("b", encoding="utf-8")
            done = subprocess.run([sys.executable, "-I", str(SCRIPT), tmp], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("work: 1 changed files, 1 commits not pushed", done.stdout)
        self.assertIn("loose: 1 commits on no branch", done.stdout)
        self.assertNotIn("clean:", done.stdout)

    def test_a_stash_is_listed_and_a_repo_that_cannot_be_read_is_counted_apart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "stashed").mkdir()
            self.git(root / "stashed", "init", "-q")
            (root / "stashed" / "a.txt").write_text("a", encoding="utf-8")
            self.git(root / "stashed", "add", ".")
            self.git(root / "stashed", "commit", "-qm", "First")
            self.git(root / "stashed", "update-ref", "refs/remotes/origin/main", "HEAD")
            (root / "stashed" / "a.txt").write_text("b", encoding="utf-8")
            self.git(root / "stashed", "stash")
            (root / "broken").mkdir()
            (root / "broken" / ".git").write_text("gitdir: nowhere\n", encoding="utf-8")
            done = subprocess.run([sys.executable, "-I", str(SCRIPT), tmp], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("1 stashes", done.stdout)
        self.assertIn("broken: NOT READ: ", done.stdout)
        self.assertIn("1 repos and worktrees read in ", done.stdout)
        self.assertIn(", 1 with work that is only here. 1 NOT READ, which may hold work too.", done.stdout)


if __name__ == "__main__":
    unittest.main()
