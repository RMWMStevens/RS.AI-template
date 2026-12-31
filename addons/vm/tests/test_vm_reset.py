"""The look for work that is not on GitHub, which addons/vm/vm.ps1 runs in the VM before a Reset removes everything there. The
tests take that bash text out of the script and run it on a home folder of their own."""
import own_home  # noqa: F401  (first: the empty home of this run)

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

RESET = Path(__file__).resolve().parents[1] / "vm.ps1"


@unittest.skipIf(os.name == "nt", "this part of vm.ps1 runs in the Linux VM")
class WorkBeforeResetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = {**os.environ, "HOME": tmp.name, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_AUTHOR_NAME": "Test", "GIT_COMMITTER_NAME": "Test",
                    "GIT_AUTHOR_EMAIL": "test@example.com", "GIT_COMMITTER_EMAIL": "test@example.com"}

    def git(self, repo, *args):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=self.env)

    def repo(self, name):
        """A repo with one commit, which is on GitHub."""
        folder = self.home / name
        folder.mkdir(parents=True)
        self.git(folder, "init", "-q")
        self.git(folder, "commit", "-q", "--allow-empty", "-m", "first")
        self.git(folder, "update-ref", "refs/remotes/origin/main", "HEAD")
        return folder

    def guest(self, mark):
        """Runs the script that vm.ps1 sends into the VM and that holds `mark`."""
        blocks = re.findall(r"Invoke-Guest @'\n(.*?)\n'@", RESET.read_text(encoding="utf-8"), re.S)
        text = next(block for block in blocks if mark in block)
        return subprocess.run(["bash"], input=text, capture_output=True, text=True, timeout=60, env=self.env)

    def test_the_queue_is_saved_by_the_autopilot_of_the_vm(self):
        script = self.home / "dev" / "RS.AI" / "scripts" / "autopilot"
        script.mkdir(parents=True)
        (self.home / ".rs-autopilot").mkdir()
        (script / "saved_queue.py").touch()
        (script / "autopilot.py").write_text("import sys\nprint('Queue saved: 2 features.', sys.argv[1])\n", encoding="utf-8")
        self.assertEqual(self.guest("saved_queue.py").stdout, "Queue saved: 2 features. save-queue\n")

    def test_a_vm_without_the_autopilot_has_no_queue(self):
        done = self.guest("saved_queue.py")
        self.assertEqual((done.stdout, done.returncode), ("No queue: no autopilot ran in the VM.\n", 0))

    def look(self):
        """The lines that it prints, without the last one, which says that it got to the end."""
        done = self.guest("CHECKED")
        *found, last = done.stdout.splitlines()
        self.assertEqual((last, done.stderr), ("CHECKED", ""))
        return [line.replace(str(self.home), "~") for line in found]

    def test_work_that_is_on_github_is_not_named(self):
        self.repo("dev/clean")
        self.assertEqual(self.look(), [])

    def test_files_commits_and_stashes_are_counted(self):
        repo = self.repo("dev/work")
        (repo / "a.txt").write_text("a", encoding="utf-8")
        self.git(repo, "add", ".")
        self.git(repo, "stash")
        for name in ("b.txt", "c.txt"):
            (repo / name).write_text("b", encoding="utf-8")
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "second")
        self.assertEqual(self.look(), ["~/dev/work: 2 changed files, 1 commits not pushed, 1 stashes"])

    def test_a_commit_on_no_branch_is_counted(self):
        repo = self.repo("dev/loose")
        self.git(repo, "checkout", "-q", "--detach")
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "loose")
        self.assertEqual(self.look(), ["~/dev/loose: 0 changed files, 1 commits not pushed, 0 stashes"])

    def test_a_repo_that_git_cannot_read_is_named(self):
        (self.home / "dev" / "broken" / ".git").mkdir(parents=True)
        self.assertEqual(self.look(), ["~/dev/broken: could not be checked"])

    def test_a_cache_is_left_out(self):
        (self.home / ".cache" / "uv" / ".git").mkdir(parents=True)
        self.assertEqual(self.look(), [])


if __name__ == "__main__":
    unittest.main()
