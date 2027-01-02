"""hooks/tests/run_guard_compare.py, on a clone of this repo where one made-up commit weakens the sign-in file guard. Each
run judges the commands of its list as they are, without the wrappers."""
import own_home  # noqa: F401  (first: the empty home of this run)

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from git_fixture import remove_tree, turn_off_git_maintenance

REPO = Path(__file__).resolve().parents[2]
COMPARE = REPO / "hooks" / "tests" / "run_guard_compare.py"


class CompareGuardsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        turn_off_git_maintenance()
        top = tempfile.mkdtemp(prefix="guard-compare-test-")
        cls.addClassCleanup(remove_tree, top)
        cls.clone = f"{top}/clone"
        subprocess.run(["git", "clone", "-q", "--shared", str(REPO), cls.clone], check=True, capture_output=True)

        def git(*args):
            return subprocess.run(["git", "-C", cls.clone, "-c", "user.name=t", "-c", "user.email=t@example.test", *args],
                                  check=True, capture_output=True, text=True).stdout.strip()

        start = git("rev-parse", "HEAD")
        checks = Path(cls.clone, "hooks", "check-destructive-git.py")
        checks.write_text(checks.read_text(encoding="utf-8").replace('os.environ.get("RS_REVIEW_RUN")', "False"), encoding="utf-8")
        git("commit", "-qam", "no review check")
        cls.no_review_check = git("rev-parse", "HEAD")
        # A clone of a shallow checkout (CI) copies only commits that a branch reaches.
        git("branch", "no-review-check", cls.no_review_check)
        git("reset", "-q", "--hard", start)
        Path(cls.clone, "hooks", "check-secret-reads.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
        git("commit", "-qam", "weaker")

    def compare(self, base, branch):
        done = subprocess.run([sys.executable, str(COMPARE), "--repo", self.clone, "--base", base, "--branch", branch, "--quick"],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
        return done.returncode, done.stdout + done.stderr

    def test_a_weaker_guard_exits_1_and_is_named(self):
        code, said = self.compare("HEAD~1", "HEAD")
        self.assertEqual(code, 1, said)
        self.assertRegex(said, r"WEAKER \(\d+ calls; [^)]*secret-reads")

    def test_a_weaker_check_of_a_headless_review_exits_1(self):
        code, said = self.compare("HEAD~1", self.no_review_check)
        self.assertEqual(code, 1, said)
        self.assertIn("git in a review", said)

    def test_equal_guards_exit_0(self):
        code, said = self.compare("HEAD~1", "HEAD~1")
        self.assertEqual(code, 0, said)
        self.assertIn("Weaker on the branch: 0. Stricter: 0.", said)


if __name__ == "__main__":
    unittest.main()
