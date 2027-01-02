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
        texts = (RESET.parent / "vm_copy.ps1").read_text(encoding="utf-8") + RESET.read_text(encoding="utf-8")
        blocks = re.findall(r"(?:Invoke-Guest|\$VmSaveQueue =) @'\n(.*?)\n'@", texts, re.S)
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

    def test_a_repo_without_a_commit_is_counted(self):
        folder = self.home / "dev" / "new"
        folder.mkdir(parents=True)
        self.git(folder, "init", "-q")
        self.assertEqual(self.look(), [])
        (folder / "a.txt").write_text("a", encoding="utf-8")
        self.assertEqual(self.look(), ["~/dev/new: 1 changed files, 0 commits not pushed, 0 stashes"])

    def test_a_commit_on_a_packed_ref_that_is_no_branch_is_counted(self):
        repo = self.repo("dev/own")
        self.git(repo, "symbolic-ref", "HEAD", "refs/own/head")
        self.git(repo, "update-ref", "refs/own/head", "refs/remotes/origin/main")
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "second")
        self.git(repo, "pack-refs", "--all")
        self.assertEqual(self.look(), ["~/dev/own: 0 changed files, 1 commits not pushed, 0 stashes"])

    def test_a_broken_branch_is_named(self):
        repo = self.repo("dev/cut")
        branch = subprocess.run(["git", "-C", str(repo), "symbolic-ref", "HEAD"], check=True, capture_output=True, text=True,
                                env=self.env).stdout.strip()
        (repo / ".git" / branch).write_text("", encoding="utf-8")  # as a VM that lost power can leave it
        self.assertEqual(self.look(), ["~/dev/cut: could not be checked"])

    def test_a_broken_repo_inside_a_repo_is_named(self):
        outer = self.repo("dev/outer")
        (outer / "inner" / ".git").mkdir(parents=True)
        self.assertEqual(self.look(), ["~/dev/outer/inner: could not be checked"])

    def test_a_linked_worktree_is_counted(self):
        repo = self.repo("dev/main")
        self.git(repo, "worktree", "add", "-q", str(self.home / "dev" / "side"))
        (self.home / "dev" / "side" / "a.txt").write_text("a", encoding="utf-8")
        self.assertEqual(self.look(), ["~/dev/side: 1 changed files, 0 commits not pushed, 0 stashes"])

    def closed(self, name):
        """A folder that find may not read."""
        folder = self.home / name
        folder.mkdir(parents=True)
        folder.chmod(0)
        self.addCleanup(folder.chmod, 0o700)

    @unittest.skipIf(getattr(os, "geteuid", lambda: -1)() == 0, "root can read every folder")
    def test_a_folder_that_cannot_be_read_is_named(self):
        self.closed("dev/closed")
        (line,) = self.look()
        self.assertIn("~/dev/closed", line)
        self.assertTrue(line.endswith(": could not be checked"), line)

    @unittest.skipIf(getattr(os, "geteuid", lambda: -1)() == 0, "root can read every folder")
    def test_a_closed_folder_in_a_folder_that_is_left_out_is_not_named(self):
        self.closed(".cache/closed")
        self.closed("dev/app/node_modules/closed")
        self.assertEqual(self.look(), [])

    def test_the_folders_of_background_jobs_are_left_out(self):
        for name in (".claude/jobs/1a/tmp/clone", ".claude-other/jobs/2b/clone"):
            (self.home / name / ".git").mkdir(parents=True)
        self.assertEqual(self.look(), [])

    def test_a_jobs_folder_deeper_down_is_searched(self):
        for name in (".claude/projects/x/jobs/repo", "dev/jobs/repo"):
            (self.home / name / ".git").mkdir(parents=True)
        self.assertEqual(sorted(self.look()), ["~/.claude/projects/x/jobs/repo: could not be checked",
                                               "~/dev/jobs/repo: could not be checked"])

    def test_a_cache_is_left_out(self):
        (self.home / ".cache" / "uv" / ".git").mkdir(parents=True)
        (self.home / "dev" / "app" / "node_modules" / "lib" / ".git").mkdir(parents=True)
        self.assertEqual(self.look(), [])


if __name__ == "__main__":
    unittest.main()
