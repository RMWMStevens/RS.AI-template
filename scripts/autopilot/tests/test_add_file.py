"""Tests of add_file.py: run as the chats run it, on throwaway git repos, with a home folder of its own."""
import own_home  # noqa: F401  (first: the empty home of this run)

import glob
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "hooks" / "tests"))
from git_fixture import copy_repos, remove_tree, turn_off_git_maintenance  # noqa: E402

SCRIPT = ROOT / "scripts" / "autopilot" / "add_file.py"
sys.path.insert(0, str(SCRIPT.parent))
import add_file  # noqa: E402
FONT = b"wOF2" + bytes(range(256)) * 2
SAMPLES = {"a.mid": b"MThd\x00\x00\x00\x06", "a.flac": b"fLaC\x00", "a.ogg": b"OggS\x00", "a.wav": b"RIFF\x04\0\0\0WAVE",
           "a.ttf": b"\x00\x01\x00\x00\x00", "b.ttf": b"true\x00", "a.otf": b"OTTO\x00", "a.woff": b"wOFF\x00",
           "a.woff2": FONT, "a.ico": b"\x00\x00\x01\x00\x01", "A.MID": b"MThd\x01"}
# Made up, and built from parts so no line here holds it
FAKE_TOKEN = "ghp_" + "a1B2" * 10
EMAIL = "jane@example.test"
TERM = "Contoso Bakery"


class AddFileTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        """The repo and its worktree, built once: each test gets a copy."""
        turn_off_git_maintenance()
        cls.template = os.path.realpath(tempfile.mkdtemp(prefix="add-file-template-"))
        cls.addClassCleanup(remove_tree, cls.template)
        repo = os.path.join(cls.template, "repo")
        os.makedirs(repo)
        Path(repo, ".gitignore").write_bytes(b"ignored/\n")
        env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1"}
        for args in (("init", "-q", "-b", "main"), ("add", "."), ("commit", "-q", "-m", "start"),
                     ("worktree", "add", "-q", "-b", "feature", os.path.join(cls.template, "trees", "feature"))):
            subprocess.run(["git", "-C", repo, "-c", f"user.email={EMAIL}", "-c", "user.name=Jane Example", *args],
                           check=True, env=env, capture_output=True)

    def setUp(self):
        self.top = os.path.realpath(tempfile.mkdtemp(prefix="add-file-"))
        self.addCleanup(remove_tree, self.top)
        copy_repos(self.template, self.top)
        self.home = self.folder("home")
        self.env = {**os.environ, "USERPROFILE": self.home, "HOME": self.home,
                    "GIT_CONFIG_GLOBAL": os.path.join(self.home, "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1"}
        self.put(os.path.join(self.home, ".rs-ai", "private-terms.txt"), f"{TERM}\n".encode())
        self.put(os.path.join(self.home, "gitconfig"),
                 f"[user]\n\temail = {EMAIL}\n\tname = Jane Example\n[init]\n\tdefaultBranch = main\n".encode())
        self.repo = self.folder("repo")
        self.tree = os.path.join(self.top, "trees", "feature")
        self.dest = self.folder("trees", "feature", "assets")
        self.auto = self.folder("autopilot")
        self.item = self.folder("autopilot", "items", "k")
        self.put(os.path.join(self.item, "item.json"), json.dumps({"repo": self.repo}).encode())
        self.state({"k": {"repo": self.repo}})
        self.job = self.folder("home", ".claude-other", "jobs", "abc123", "tmp")

    def folder(self, *parts):
        path = os.path.join(self.top, *parts)
        os.makedirs(path, exist_ok=True)
        return path

    def put(self, path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def state(self, items):
        self.put(os.path.join(self.auto, "state.json"), json.dumps({"items": items}).encode())

    def git(self, folder, *args):
        subprocess.run(["git", "-C", folder, *args], check=True, env=self.env, capture_output=True)

    def file(self, name="a.woff2", data=FONT, folder=None):
        return self.put(os.path.join(folder or self.job, name), data)

    def run_add(self, *files, folder=None, item=None):
        return subprocess.run([sys.executable, "-I", str(SCRIPT), item or self.item, *files, folder or self.dest],
                              env=self.env, capture_output=True, text=True, encoding="utf-8")

    def assert_added(self, run):
        self.assertEqual((run.returncode, run.stderr), (0, ""))

    def assert_refused(self, run, why):
        self.assertEqual(run.returncode, 1, run.stdout)
        self.assertIn("refused, nothing added", run.stderr)
        self.assertIn(why, run.stderr)

    def added(self):
        return sorted(os.listdir(self.dest))

    def test_copies_each_file_byte_for_byte_and_names_it_with_its_size(self):
        other = self.file("tune.mid", SAMPLES["a.mid"], folder=self.item)
        run = self.run_add(self.file(), other)
        self.assert_added(run)
        self.assertEqual(Path(self.dest, "a.woff2").read_bytes(), FONT)
        self.assertEqual(Path(self.dest, "tune.mid").read_bytes(), SAMPLES["a.mid"])
        self.assertEqual(run.stdout.splitlines(), [
            f"added: {self.dest}/a.woff2 ({len(FONT)} bytes)".replace("\\", "/"),
            f"added: {self.dest}/tune.mid ({len(SAMPLES['a.mid'])} bytes)".replace("\\", "/")])

    def test_each_listed_type_passes(self):
        for name, data in SAMPLES.items():
            folder = self.folder("trees", "feature", "types", name.replace(".", "-") + str(len(data)))
            self.assert_added(self.run_add(self.file(name, data), folder=folder))

    def test_a_wrong_target_is_refused(self):
        detached = os.path.join(self.top, "trees", "detached")
        self.git(self.repo, "worktree", "add", "-q", "--detach", detached)
        on_default = os.path.join(self.top, "trees", "master")
        self.git(self.repo, "worktree", "add", "-q", "-b", "master", on_default)
        other = self.folder("other")
        self.git(other, "init", "-q", "-b", "feature")
        file = self.file()
        for folder, why in ((self.repo, "not in a linked worktree"), (other, "not in a linked worktree"),
                            (detached, "no branch checked out"), (on_default, "is on master"),
                            (os.path.join(self.repo, ".git"), "not a folder of a worktree"),
                            (os.path.join(self.dest, "..", "..", "..", "repo"), "not in a linked worktree"),
                            (os.path.join(self.dest, "missing"), "is no folder"),
                            (self.home, "not a folder of a worktree")):
            with self.subTest(folder=folder):
                self.assert_refused(self.run_add(file, folder=folder), why)
                self.assertFalse(os.path.exists(os.path.join(folder, "a.woff2")))

    def test_the_default_branch_under_another_name_is_refused(self):
        self.git(self.repo, "update-ref", "refs/remotes/origin/feature", "HEAD")
        self.git(self.repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/feature")
        self.assert_refused(self.run_add(self.file()), "is on feature")

    def test_a_branch_another_item_of_the_repo_holds_is_refused(self):
        for holds in ({"branch": "feature"}, {"vibe": {"branch": "feature"}}, {"failover": {"branch": "feature"}}):
            with self.subTest(holds=holds):
                self.state({"k": {"repo": self.repo}, "other": {"repo": self.repo, **holds}})
                self.assert_refused(self.run_add(self.file()), "belongs to another item (other)")
        self.assertEqual(self.added(), [])
        # The same branch name in another repo, and the item's own branch, hold nothing back
        self.state({"k": {"repo": self.repo, "branch": "feature"}, "other": {"repo": self.home, "branch": "feature"}})
        self.assert_added(self.run_add(self.file()))

    def test_a_source_elsewhere_is_refused(self):
        outside = self.file(folder=self.folder("home", "Documents"))
        self.assert_refused(self.run_add(outside), "not in a chat's job folder")
        link = os.path.join(self.job, "linked.woff2")
        try:
            os.symlink(outside, link)
        except OSError:  # Windows without the right to make links: a junction to the folder does the same
            link = os.path.join(self.job, "linked", "a.woff2")
            subprocess.run(["cmd", "/c", "mklink", "/J", os.path.dirname(link), os.path.dirname(outside)],
                           check=True, capture_output=True)
        self.assert_refused(self.run_add(link), "not in a chat's job folder")
        self.assertEqual(self.added(), [])

    def test_another_type_wrong_first_bytes_and_a_big_file_are_refused(self):
        for name, data, why in (("a.jar", b"PK\x03\x04", "only .mid"), ("a.mid", b"just text", "does not start as"),
                                ("a.wav", b"RIFF\0\0\0\0AVI ", "does not start as"),
                                ("big.woff2", b"wOF2" + b"0" * 999_997, "over 1,000,000 bytes")):
            with self.subTest(name=name):
                self.assert_refused(self.run_add(self.file(name, data)), why)
        self.assertEqual(self.added(), [])
        self.assert_added(self.run_add(self.file("max.woff2", b"wOF2" + b"0" * 999_996)))

    def test_a_secret_is_refused_as_plain_and_utf16_text_without_showing_it(self):
        for text in (FAKE_TOKEN.encode(), FAKE_TOKEN.encode("utf-16-be"), FAKE_TOKEN.encode("utf-16-le")):
            run = self.run_add(self.file(data=b"wOF2\0\x01" + text))
            self.assert_refused(run, "holds a secret (access token)")
            self.assertNotIn(FAKE_TOKEN, run.stderr)

    def test_personal_data_is_refused_without_showing_it(self):
        home = os.path.splitdrive(self.home)[1]
        for text, why in ((f"by {TERM.upper()}", "a private term"), (f"<{EMAIL}>", "the git e-mail address"),
                          (os.path.join(self.home, "x"), "the path of the home folder"),
                          ("/c" + home.replace("\\", "/") + "/x", "the path of the home folder")):
            with self.subTest(why=why):
                run = self.run_add(self.file(data=b"wOF2 " + text.encode("utf-16-be")))
                self.assert_refused(run, why)
                self.assertNotIn(text, run.stderr)
        self.assert_added(self.run_add(self.file(data=b"wOF2 maker@example.test C:/Users/Maker/fonts")))

    def test_other_bytes_under_the_name_are_refused_and_the_same_bytes_are_left(self):
        self.put(os.path.join(self.dest, "a.woff2"), b"wOF2 old")
        self.assert_refused(self.run_add(self.file()), "`git rm` it first")
        self.assertEqual(Path(self.dest, "a.woff2").read_bytes(), b"wOF2 old")
        self.put(os.path.join(self.dest, "a.woff2"), FONT)
        run = self.run_add(self.file())
        self.assert_added(run)
        self.assertTrue(run.stdout.startswith("already there: "), run.stdout)

    def test_a_folder_git_ignores_is_refused(self):
        folder = self.folder("trees", "feature", "ignored")
        self.assert_refused(self.run_add(self.file(), folder=folder), "git ignores")
        self.assertEqual(os.listdir(folder), [])

    def test_one_bad_file_means_nothing_is_written(self):
        good, bad = self.file(), self.file("b.mid", b"text")
        self.assert_refused(self.run_add(good, bad), "does not start as")
        twice = self.file(folder=self.item)
        self.assert_refused(self.run_add(good, twice), "two files are named")
        self.assertEqual(self.added(), [])
        self.assertEqual(glob.glob(os.path.join(self.tree, "**", "*.mid"), recursive=True), [])

    def test_a_write_that_fails_removes_the_files_already_written(self):
        first = os.path.join(self.dest, "a.woff2")
        with self.assertRaisesRegex(add_file.Refused, "writing"):
            add_file.write_all([(first, FONT), (os.path.join(self.dest, "missing", "b.woff2"), FONT)])
        self.assertEqual(self.added(), [])

    def test_private_terms_that_are_not_utf8_refuse_every_file(self):
        self.put(os.path.join(self.home, ".rs-ai", "private-terms.txt"), b"\xff\n")
        self.assert_refused(self.run_add(self.file()), "is not UTF-8 text")
        self.assertEqual(self.added(), [])

    def test_a_missing_state_or_item_file_is_refused(self):
        self.assert_refused(self.run_add(self.file(), item=self.folder("autopilot", "items", "none")), "item.json")
        os.remove(os.path.join(self.auto, "state.json"))
        self.assert_refused(self.run_add(self.file()), "state.json")


if __name__ == "__main__":
    unittest.main()
