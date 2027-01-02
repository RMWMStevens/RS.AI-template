"""Tests of the temp folder of each feature (docs/autopilot.md → Temp folders): who gets one, and when the loop removes it.
The removal tests use real processes, and folders of their own in a temp folder, never a live /tmp/rs-ap."""
import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

import test_autopilot as base
from fake_pc import FakePC
from git_fixture import copy_repos, load, remove_tree

ap = base.ap
tearDownModule = base.tearDownModule
temps = base.load("item_temp", os.path.join(ap.HERE, "item_temp.py"))
LINUX = sys.platform.startswith("linux")


class NameTests(unittest.TestCase):
    def test_name_of_a_short_key_is_the_key(self):
        self.assertEqual("rs-ai-stop-tmp", temps.name("rs-ai-stop-tmp"))

    def test_name_of_long_keys_is_cut_to_40_and_stays_their_own(self):
        first, second = "x" * 50 + "-one", "x" * 50 + "-two"
        self.assertEqual(40, len(temps.name(first)))
        self.assertNotEqual(temps.name(first), temps.name(second))

    @unittest.skipUnless(LINUX, "pwd is for Linux")
    def test_root_of_the_real_home_is_in_tmp_also_with_another_home_variable(self):
        import pwd

        real = os.path.join(pwd.getpwuid(os.getuid()).pw_dir, ".rs-autopilot")
        self.assertEqual("/tmp/rs-ap", temps.root(real))
        self.assertEqual(os.path.join("/elsewhere", "tmp"), temps.root("/elsewhere"))


@unittest.skipUnless(LINUX, "temp folders per feature are for Linux: it reads /proc")
class SweepTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="sweep-")
        self.addCleanup(remove_tree, tmp)
        self.top = os.path.realpath(tmp)
        self.root = os.path.join(self.top, "rs-ap")

    def feature(self, name="feature"):
        folder = temps.make(self.root, name)
        with open(os.path.join(folder, "file"), "w", encoding="utf-8") as f:
            f.write("x")
        return folder

    def process(self, code="", cwd=None, tmpdir=None):
        """A process that holds on until the test ends it: it prints a line once it is ready."""
        env = {**os.environ, "TMPDIR": tmpdir or self.top}
        p = subprocess.Popen([sys.executable, "-I", "-c", f"import sys\n{code}\nprint(flush=True)\nsys.stdin.read()"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, cwd=cwd or self.top)
        self.addCleanup(self.end, p)
        p.stdout.readline()
        return p

    def end(self, p):
        p.stdin.close()
        p.wait(10)
        p.stdout.close()

    def assert_kept_while_it_runs(self, folder, p):
        self.assertEqual(([], {}), temps.sweep(self.root, set()))
        self.assertTrue(os.path.exists(os.path.join(folder, "file")))
        self.end(p)
        self.assertEqual((["feature"], {}), temps.sweep(self.root, set()))
        self.assertFalse(os.path.exists(folder))

    def test_sweep_a_process_with_the_folder_as_tmpdir_keeps_it(self):
        folder = self.feature()
        self.assert_kept_while_it_runs(folder, self.process(tmpdir=folder))

    def test_sweep_a_process_with_a_tmpdir_inside_the_folder_keeps_it(self):
        folder = self.feature()
        self.assert_kept_while_it_runs(folder, self.process(tmpdir=os.path.join(folder, "run")))

    def test_sweep_a_process_that_works_in_the_folder_keeps_it(self):
        folder = self.feature()
        self.assert_kept_while_it_runs(folder, self.process(cwd=folder))

    def test_sweep_a_process_with_an_open_file_in_the_folder_keeps_it(self):
        folder = self.feature()
        self.assert_kept_while_it_runs(folder, self.process(f"f = open({os.path.join(folder, 'file')!r})"))

    def test_sweep_a_folder_in_keep_stays_and_another_goes(self):
        kept, gone = self.feature("kept"), self.feature("gone")
        self.assertEqual((["gone"], {}), temps.sweep(self.root, {"kept"}))
        self.assertTrue(os.path.exists(kept))
        self.assertFalse(os.path.exists(gone))

    def test_sweep_follows_no_link(self):
        outside = os.path.join(self.top, "outside")
        os.makedirs(outside)
        precious = os.path.join(outside, "precious")
        with open(precious, "w", encoding="utf-8") as f:
            f.write("x")
        folder = self.feature()
        os.symlink(outside, os.path.join(folder, "link-inside"))
        os.symlink(outside, os.path.join(self.root, "link"))
        self.assertEqual((["feature"], {}), temps.sweep(self.root, set()))
        self.assertTrue(os.path.exists(precious))
        self.assertTrue(os.path.islink(os.path.join(self.root, "link")))

    def test_sweep_a_root_that_is_a_link_removes_nothing(self):
        outside = os.path.join(self.top, "outside")
        os.makedirs(os.path.join(outside, "feature"))
        os.symlink(outside, self.root)
        with self.assertRaises(OSError):
            temps.sweep(self.root, set())
        self.assertTrue(os.path.exists(os.path.join(outside, "feature")))

    def test_sweep_folders_of_another_user_stay(self):
        folder = self.feature()
        with unittest.mock.patch.object(temps.os, "getuid", lambda: os.stat(folder).st_uid + 1):
            with self.assertRaises(OSError):
                temps.sweep(self.root, set())
        self.assertTrue(os.path.exists(folder))

    def test_sweep_leaves_a_file_directly_in_the_root(self):
        self.feature()
        stray = os.path.join(self.root, "stray")
        with open(stray, "w", encoding="utf-8") as f:
            f.write("x")
        temps.sweep(self.root, set())
        self.assertTrue(os.path.exists(stray))

    def test_sweep_removes_read_only_folders_and_changes_no_mode_through_a_link(self):
        outside = os.path.join(self.top, "outside")
        os.makedirs(outside)
        os.chmod(outside, 0o500)
        self.addCleanup(os.chmod, outside, 0o700)
        folder = self.feature()
        locked = os.path.join(folder, "locked", "deeper")
        os.makedirs(locked)
        with open(os.path.join(locked, "file"), "w", encoding="utf-8") as f:
            f.write("x")
        os.symlink(outside, os.path.join(folder, "locked", "link"))
        for path in (locked, os.path.dirname(locked), folder):  # also the feature's folder itself
            os.chmod(path, 0o500)
        self.assertEqual((["feature"], {}), temps.sweep(self.root, set()))
        self.assertFalse(os.path.exists(folder))
        self.assertEqual(0o500, os.stat(outside).st_mode & 0o777)

    def test_sweep_a_folder_with_a_mount_in_it_stays_and_is_named(self):
        folder = self.feature()
        with unittest.mock.patch.object(temps, "mounts", lambda: [os.path.join(folder, "remote")]):
            removed, failed = temps.sweep(self.root, set())
        self.assertEqual(([], ["feature"]), (removed, list(failed)))
        self.assertTrue(os.path.exists(os.path.join(folder, "file")))

    def test_sweep_a_removal_that_fails_is_named_and_the_others_go_on(self):
        self.feature("bad")
        good = self.feature("good")
        real = temps.shutil.rmtree

        def rmtree(path, **kw):
            if path.endswith("bad"):
                raise OSError("busy")
            real(path, **kw)

        with unittest.mock.patch.object(temps.shutil, "rmtree", rmtree):
            removed, failed = temps.sweep(self.root, set())
        self.assertEqual((["good"], {"bad": "it could not be removed: busy"}), (removed, failed))
        self.assertFalse(os.path.exists(good))

    def test_sweep_without_proc_removes_nothing(self):
        folder = self.feature()
        with unittest.mock.patch.object(temps, "PROC", os.path.join(self.top, "no-proc")):
            with self.assertRaises(OSError):
                temps.sweep(self.root, set())
        self.assertTrue(os.path.exists(folder))

    def test_sweep_without_a_root_does_nothing(self):
        self.assertEqual(([], {}), temps.sweep(self.root, set()))

    def test_make_gives_mode_700_also_to_a_folder_that_is_there(self):
        folder = temps.make(self.root, "feature")
        os.chmod(folder, 0o755)
        self.assertEqual(folder, temps.make(self.root, "feature"))
        self.assertEqual([0o700, 0o700], [os.stat(p).st_mode & 0o777 for p in (self.root, folder)])

    def test_make_a_link_in_place_of_the_folder_fails(self):
        temps.make(self.root, "other")
        os.symlink(self.top, os.path.join(self.root, "feature"))
        with self.assertRaises(OSError):
            temps.make(self.root, "feature")


def git(folder, *args):
    """git in `folder` for a test, with a name for its commits."""
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.defaultBranch=main",
                    "-c", "protocol.file.allow=always", "-C", folder, *args], check=True, capture_output=True)


def commit(folder, name="file", text="x"):
    with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
        f.write(text)
    git(folder, "add", name)
    git(folder, "commit", "-m", name)


@unittest.skipUnless(LINUX, "temp folders per feature are for Linux")
class GitWorkTests(unittest.TestCase):
    """A folder with git work that exists nowhere else stays, also when that cannot be told."""

    @classmethod
    def setUpClass(cls):
        """A repo and its remote, built once: each test gets a copy."""
        cls.template = os.path.realpath(tempfile.mkdtemp(prefix="gitwork-template-"))
        cls.addClassCleanup(remove_tree, cls.template)
        origin, main = os.path.join(cls.template, "origin.git"), os.path.join(cls.template, "main")
        os.makedirs(origin)
        git(origin, "init", "--bare")
        git(cls.template, "clone", origin, main)
        commit(main)
        git(main, "push", "origin", "HEAD:main")

    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="gitwork-")
        self.addCleanup(remove_tree, tmp)
        self.top = os.path.realpath(tmp)
        self.root = os.path.join(self.top, "rs-ap")
        self.folder = temps.make(self.root, "feature")
        # a repo and its remote outside the temp folders, as a project of mine and GitHub are
        self.origin = os.path.join(self.top, "origin.git")
        self.main = os.path.join(self.top, "main")
        copy_repos(self.template, self.top)

    def repo(self, *parts):
        path = os.path.join(self.folder, *parts)
        os.makedirs(path)
        git(path, "init")
        return path

    def clone(self, *parts):
        path = os.path.join(self.folder, *(parts or ("clone",)))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        git(self.top, "clone", self.origin, path)
        return path

    def assert_kept(self, words):
        removed, kept = temps.sweep(self.root, set())
        self.assertEqual(([], ["feature"]), (removed, list(kept)))
        self.assertIn(words, kept["feature"])
        self.assertTrue(os.path.isdir(self.folder))

    def assert_removed(self):
        self.assertEqual((["feature"], {}), temps.sweep(self.root, set()))
        self.assertFalse(os.path.exists(self.folder))

    def sweep_over(self):
        """A sweep when the folder's feature is merged or dropped."""
        return temps.sweep(self.root, set(), {"feature"})

    def test_sweep_merged_test_repos_without_an_outside_remote_go_also_broken_ones(self):
        commit(self.repo("repo"))
        bare = os.path.join(self.folder, "remote.git")
        os.makedirs(bare)
        git(bare, "init", "--bare")
        path = os.path.join(self.folder, "work")
        git(self.top, "clone", bare, path)
        commit(path)
        git(path, "push", "origin", "HEAD:main")
        os.makedirs(os.path.join(self.folder, "broken", ".git"))
        os.makedirs(os.path.join(self.folder, "bad-config", ".git"))
        with open(os.path.join(self.folder, "bad-config", ".git", "config"), "w", encoding="utf-8") as f:
            f.write("[remote \"origin\"\n\turl = ../remote.git\n")
        self.assertEqual((["feature"], {}), self.sweep_over())

    def test_sweep_merged_work_of_a_repo_with_an_outside_remote_stays(self):
        with open(os.path.join(self.clone(), "new"), "w", encoding="utf-8") as f:
            f.write("x")
        removed, kept = self.sweep_over()
        self.assertEqual([], removed)
        self.assertIn("uncommitted changes", kept["feature"])

    def test_sweep_merged_broken_repo_that_names_an_outside_remote_stays(self):
        for n, line in enumerate(("url = https://example.invalid/x.git", f"pushurl = {self.origin}",
                                  f"URL=\"{self.origin}\"")):
            path = os.path.join(self.folder, f"broken{n}", ".git")
            os.makedirs(path)
            with open(os.path.join(path, "config"), "w", encoding="utf-8") as f:
                f.write(f"[remote \"origin\"\n\t{line}\n")
            with self.subTest(line):
                removed, kept = self.sweep_over()
                self.assertEqual([], removed)
                self.assertIn("cannot tell", kept["feature"])
            os.remove(os.path.join(path, "config"))

    def test_sweep_merged_worktree_of_a_repo_elsewhere_with_a_new_file_stays(self):
        path = os.path.join(self.folder, "tree")
        git(self.main, "worktree", "add", "-b", "side", path)
        with open(os.path.join(path, "new"), "w", encoding="utf-8") as f:
            f.write("x")
        self.assertEqual([], self.sweep_over()[0])

    def test_sweep_merged_config_that_may_not_be_opened_keeps(self):
        """Its own config, and one that it includes: either may name an outside remote."""
        path = self.clone()
        commit(path, "new")
        config, included = os.path.join(path, ".git", "config"), os.path.join(path, ".git", "more")
        for locked in (config, included):
            if locked == included:
                git(path, "remote", "remove", "origin")
                with open(included, "w", encoding="utf-8") as f:
                    f.write(f"[remote \"origin\"]\n\turl = {self.origin}\n")
                git(path, "config", "include.path", "more")
            os.chmod(locked, 0o000)
            with self.subTest(os.path.basename(locked)):
                removed, kept = self.sweep_over()
                self.assertEqual([], removed)
                self.assertIn("cannot tell", kept["feature"])
            os.chmod(locked, 0o600)

    def test_sweep_merged_without_git_cannot_be_told_and_keeps(self):
        commit(self.repo("repo"))
        with unittest.mock.patch.dict(os.environ, {"PATH": self.top}):
            removed, kept = self.sweep_over()
        self.assertEqual([], removed)
        self.assertIn("did not start", kept["feature"])

    def test_sweep_a_new_file_in_a_clone_keeps_the_folder(self):
        path = self.clone()
        with open(os.path.join(path, "new"), "w", encoding="utf-8") as f:
            f.write("x")
        self.assert_kept("uncommitted changes")

    def test_sweep_a_new_file_that_the_repo_config_hides_keeps_the_folder(self):
        path = self.clone()
        git(path, "config", "status.showUntrackedFiles", "no")
        with open(os.path.join(path, "new"), "w", encoding="utf-8") as f:
            f.write("x")
        self.assert_kept("uncommitted changes")

    def test_sweep_a_changed_file_keeps_the_folder(self):
        path = self.clone()
        with open(os.path.join(path, "file"), "w", encoding="utf-8") as f:
            f.write("changed")
        self.assert_kept("uncommitted changes")

    def test_sweep_a_commit_that_is_not_pushed_keeps_the_folder(self):
        commit(self.clone(), "new")
        self.assert_kept("commits that are on no remote")

    def test_sweep_a_commit_on_another_branch_keeps_the_folder(self):
        path = self.clone()
        git(path, "checkout", "-b", "side")
        commit(path, "new")
        git(path, "checkout", "main")
        self.assert_kept("commits that are on no remote")

    def test_sweep_a_commit_on_a_detached_head_keeps_the_folder(self):
        path = self.clone()
        git(path, "checkout", "--detach")
        commit(path, "new")
        self.assert_kept("commits that are on no remote")

    def test_sweep_a_stash_keeps_the_folder(self):
        path = self.clone()
        with open(os.path.join(path, "file"), "w", encoding="utf-8") as f:
            f.write("changed")
        git(path, "stash")
        self.assert_kept("commits that are on no remote")

    def test_sweep_a_repo_without_a_remote_keeps_the_folder(self):
        commit(self.repo("repo"))
        self.assert_kept("commits that are on no remote")

    def test_sweep_a_repo_deep_in_the_folder_keeps_it(self):
        commit(self.repo("a", "b", "c", "d", "repo"))
        self.assert_kept("a/b/c/d/repo")

    def test_sweep_a_repo_inside_a_clean_repo_keeps_the_folder(self):
        path = self.clone()
        with open(os.path.join(path, ".git", "info", "exclude"), "a", encoding="utf-8") as f:
            f.write("inner/\n")
        commit(self.repo("clone", "inner"))
        self.assert_kept("clone/inner")

    def test_sweep_a_bare_repo_with_commits_keeps_the_folder(self):
        path = os.path.join(self.folder, "bare.git")
        git(self.top, "clone", "--bare", self.origin, path)
        git(path, "remote", "remove", "origin")
        self.assert_kept("bare.git")

    def test_sweep_commits_pushed_only_into_the_folder_keep_it(self):
        bare = os.path.join(self.folder, "remote.git")
        os.makedirs(bare)
        git(bare, "init", "--bare")
        path = os.path.join(self.folder, "work")
        git(self.top, "clone", bare, path)
        commit(path)
        git(path, "push", "origin", "HEAD:main")
        self.assert_kept("remote.git")

    def test_sweep_clean_pushed_clones_and_an_empty_repo_go(self):
        self.clone("one")
        self.clone("deep", "two")
        self.repo("empty")
        self.assert_removed()

    def test_sweep_a_worktree_with_a_new_file_keeps_the_folder(self):
        path = os.path.join(self.folder, "tree")
        git(self.main, "worktree", "add", "-b", "side", path)
        with open(os.path.join(path, "new"), "w", encoding="utf-8") as f:
            f.write("x")
        self.assert_kept("uncommitted changes")

    def test_sweep_a_worktree_with_a_commit_on_no_branch_keeps_the_folder(self):
        path = os.path.join(self.folder, "tree")
        git(self.main, "worktree", "add", "--detach", path)
        commit(path, "new")
        self.assert_kept("commits that are on no remote")

    def test_sweep_a_clean_worktree_goes_also_with_unpushed_commits_on_its_branch(self):
        path = os.path.join(self.folder, "tree")
        git(self.main, "worktree", "add", "-b", "side", path)
        commit(path, "new")  # the branch stays in the main repo, outside the folder
        self.assert_removed()

    def test_sweep_a_link_to_a_repo_with_work_is_not_followed(self):
        with open(os.path.join(self.main, "new"), "w", encoding="utf-8") as f:
            f.write("x")
        os.symlink(self.main, os.path.join(self.folder, "link"))
        self.assert_removed()
        self.assertTrue(os.path.exists(os.path.join(self.main, "new")))

    def test_sweep_an_empty_git_folder_cannot_be_told_and_keeps(self):
        os.makedirs(os.path.join(self.folder, "broken", ".git"))
        self.assert_kept("cannot tell")

    def test_sweep_a_git_file_to_nowhere_cannot_be_told_and_keeps(self):
        os.makedirs(os.path.join(self.folder, "broken"))
        with open(os.path.join(self.folder, "broken", ".git"), "w", encoding="utf-8") as f:
            f.write(f"gitdir: {self.top}/gone\n")
        self.assert_kept("cannot tell")

    def test_sweep_a_folder_that_cannot_be_listed_keeps_it(self):
        locked = os.path.join(self.folder, "locked")
        os.makedirs(locked)
        os.chmod(locked, 0o000)
        self.addCleanup(os.chmod, locked, 0o700)
        self.assert_kept("cannot tell")

    def test_sweep_without_git_cannot_be_told_and_keeps(self):
        self.clone()
        with unittest.mock.patch.dict(os.environ, {"PATH": self.top}):
            self.assert_kept("cannot tell")

    def test_sweep_a_repo_with_a_filter_of_its_own_keeps_and_runs_no_filter(self):
        path = self.clone()
        ran = os.path.join(self.top, "ran")
        git(path, "config", "filter.x.clean", f"touch '{ran}'; cat")
        with open(os.path.join(path, ".git", "info", "attributes"), "w", encoding="utf-8") as f:
            f.write("* filter=x\n")
        os.utime(os.path.join(path, "file"), (0, 0))  # status reads the file again
        self.assert_kept("cannot tell")
        self.assertFalse(os.path.exists(ran))

    def test_sweep_git_variables_of_the_loop_point_nowhere_else(self):
        commit(self.clone(), "new")
        with unittest.mock.patch.dict(os.environ, {"GIT_DIR": os.path.join(self.main, ".git"), "GIT_WORK_TREE": self.main}):
            self.assert_kept("commits that are on no remote")


@unittest.skipUnless(LINUX, "temp folders per feature are for Linux")
class LoopTempTests(unittest.TestCase):
    """What the loop gives each start, and when its tick removes a folder."""

    chats = {}  # what `seen_chats` finds at a tick

    def setUp(self):
        for folder in (ap.HOME, ap.ITEMS, ap.NOTES):  # test_autopilot's tearDownModule removes them when its tests ended first
            os.makedirs(folder, exist_ok=True)
        self.root = temps.root(ap.HOME)
        self.addCleanup(remove_tree, self.root)
        self.pc, self.logged = FakePC(), []
        patch = unittest.mock.patch.multiple(ap, pc=lambda: self.pc, log=self.logged.append, start_next=lambda state: None,
                                             track_away=lambda state: None)
        patch.start()
        self.addCleanup(patch.stop)
        self.state = {"items": {}, "pending": [], "reported": {}, "inbox": []}

    def item(self, key, stage, **extra):
        self.state["items"][key] = {"key": key, "title": key, "repo": ap.HOME, "stage": stage, "history": [], **extra}
        return temps.make(self.root, key)

    def tick(self):
        with unittest.mock.patch.multiple(ap, check_chat=lambda *a: None, check_pr=lambda *a: None,
                                          seen_chats=lambda accts: self.chats, answer_at_night=lambda *a: None):
            ap.tick(self.state, False, {})

    def test_item_env_makes_the_folder_and_names_it_as_tmpdir(self):
        folder = os.path.join(self.root, "k")
        self.assertEqual(folder, ap.item_env("k")["TMPDIR"])
        self.assertTrue(os.path.isdir(folder))

    def test_chat_settings_give_the_chat_the_folder(self):
        for stage in ("design", "build", "change", "ask"):
            self.assertEqual(os.path.join(self.root, "k"), json.loads(ap.chat_settings("k", stage))["env"]["TMPDIR"])

    def test_vibe_step_env_gives_the_step_the_folder(self):
        item = {"key": "k", "vibe": {"worktree": ap.HOME}}
        hooks = unittest.mock.Mock()
        with unittest.mock.patch.object(ap, "load_module", lambda name, path: hooks), \
                unittest.mock.patch.object(ap, "item_temps", lambda: temps):
            self.assertEqual(os.path.join(self.root, "k"), ap.vibe_step_env(item)["TMPDIR"])

    def started(self, call):
        """The environment that `call` gives the process it starts."""
        envs = []

        def spawn(args, log_file, env, **keys):
            envs.append(env)
            return "7:1", True

        with unittest.mock.patch.object(ap, "spawn_detached", spawn):
            call()
        return envs[0]

    def test_claude_review_gives_the_reviewer_the_folder(self):
        item = {"key": "k", "vibe": {"runs": 0, "worktree": ap.HOME}, "chat": {}}
        with unittest.mock.patch.multiple(ap, vibe_dir=lambda item: ap.HOME, review_brief=lambda *a: "brief",
                                          review1_account=lambda state, item: ap.PRIMARY):
            env = self.started(lambda: ap.claude_review_launch(self.state, item, "abc"))
        self.assertEqual(os.path.join(self.root, "k"), env["TMPDIR"])

    def test_vibe_check_gives_the_run_the_folder(self):
        prompt = os.path.join(ap.HOME, "check-prompt.md")
        ap.write(prompt, "look")
        with unittest.mock.patch.multiple(ap, stage_still_on=lambda: True, STAGE_ITEM=os.path.join(ap.ITEMS, "k"),
                                          checked_item=lambda key: {"repo": ap.HOME, "stage": "build"},
                                          record_check=lambda *a: None, vibe_spent=lambda: None,
                                          vibe_check_wait=lambda folder: None), \
                unittest.mock.patch("builtins.print"):
            env = self.started(lambda: ap.cmd_vibe_check(["--name", "x", "--prompt-file", prompt]))
        self.assertEqual(os.path.join(self.root, "k"), env["TMPDIR"])

    def test_the_loop_starts_without_a_features_tmpdir(self):
        def restart():
            with unittest.mock.patch.object(ap, "code_time", lambda: 2):
                ap.restart_on_new_code(dict(self.state), 1)

        def spawn():
            with unittest.mock.patch.multiple(ap, interactive_only=lambda: "", loop_alive=lambda state: False,
                                              save=lambda state: None):
                ap.spawn_loop(dict(self.state))

        with unittest.mock.patch.dict(os.environ, {"TMPDIR": os.path.join(self.root, "k")}):
            for start in (spawn, restart):
                with self.subTest(start=start.__name__):
                    self.assertNotIn("TMPDIR", self.started(start))

    def test_tick_keeps_the_folder_of_an_ended_chat_that_runs_again(self):
        opened = self.item("opened", "ready", chat={"id": "a1"})
        closed = self.item("closed", "ready", chat={"id": "b2"})
        # a real chat process that holds nothing in the folder, as `claude` itself does
        chat = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(60)"], cwd=ap.HOME,
                                env={k: v for k, v in os.environ.items() if k != "TMPDIR"})
        self.addCleanup(chat.wait)
        self.addCleanup(chat.kill)
        self.chats = {"a1": {"id": "a1", "pid": chat.pid}, "b2": {"id": "b2"}}
        self.tick()
        self.assertEqual([True, False], [os.path.isdir(folder) for folder in (opened, closed)])
        chat.kill()
        chat.wait()
        self.chats = {"a1": {"id": "a1"}}
        self.tick()
        self.assertFalse(os.path.isdir(opened))

    def test_tick_keeps_the_folder_while_a_chat_of_an_earlier_stage_runs(self):
        """A design chat opened again after the build: the item names the build's chat only, or one on Vibe."""
        later = {"claude": {"id": "b2"}, "vibe": {"id": "vibe-1", "vibe": True}}
        folders = [self.item(key, "ready", chat=chat) for key, chat in later.items()]
        for n, folder in enumerate(folders):
            temps.record(folder, f"1111111{n}-aaaa", ap.PRIMARY)
        self.chats = {"b2": {"id": "b2"}, **{f"1111111{n}-aaaa": {"pid": 1} for n in range(2)}}
        self.tick()
        self.assertEqual([True, True], [os.path.isdir(folder) for folder in folders])
        self.chats = {"b2": {"id": "b2"}, **{f"1111111{n}-aaaa": {} for n in range(2)}}
        self.tick()
        self.assertEqual([False, False], [os.path.isdir(folder) for folder in folders])

    def test_tick_keeps_the_folder_of_a_noted_chat_on_an_account_that_is_not_set_up(self):
        noted, other = self.item("noted", "ready"), self.item("other", "ready")
        temps.record(noted, "22222222-aaaa", "second")
        with unittest.mock.patch.object(ap, "accounts_on", lambda: (ap.PRIMARY,)):
            self.tick()
        self.assertEqual([True, False], [os.path.isdir(folder) for folder in (noted, other)])

    def test_tick_keeps_the_folder_of_a_noted_chat_whose_account_is_not_noted(self):
        noted = self.item("noted", "ready")
        temps.record(noted, "22222222-aaaa", "")
        self.tick()
        self.assertTrue(os.path.isdir(noted))

    def test_a_note_on_a_chat_writes_through_no_link(self):
        folder = self.item("done", "ready")
        outside = os.path.join(ap.HOME, "outside")
        ap.write(outside, "precious")
        self.addCleanup(os.remove, outside)
        os.symlink(outside, os.path.join(folder, f".chat.{ap.PRIMARY}.22222222-aaaa"))
        temps.record(folder, "22222222-aaaa", ap.PRIMARY)
        with open(outside, encoding="utf-8") as f:
            self.assertEqual("precious", f.read())

    def test_a_chat_that_starts_during_a_removal_waits_and_gets_its_folder_back(self):
        self.item("done", "ready")
        hook = os.path.join(ap.HERE, "hooks", "prompt.py")
        real, started = temps.shutil.rmtree, []

        def rmtree(path, **kw):
            env = {k: v for k, v in os.environ.items() if k != "RS_CHAT_ACCOUNT"}  # a stage chat that runs this has one
            p = subprocess.Popen([sys.executable, "-I", hook, "done", "build", ap.HOME], stdin=subprocess.PIPE,
                                 stdout=subprocess.DEVNULL, env=env)
            self.addCleanup(p.wait)
            self.addCleanup(p.kill)
            p.stdin.write(json.dumps({"session_id": "33333333-aaaa"}).encode())
            p.stdin.close()
            with self.assertRaises(subprocess.TimeoutExpired):
                p.wait(1)  # it waits for the loop
            started.append(p)
            real(path, **kw)

        with unittest.mock.patch.object(ap, "item_temps", lambda: temps), \
                unittest.mock.patch.object(temps.shutil, "rmtree", rmtree):
            self.tick()
        self.assertEqual(0, started[0].wait(30))
        self.assertEqual({("33333333-aaaa", "")}, temps.chats(os.path.join(self.root, "done")))

    def test_tick_a_test_repo_goes_once_its_feature_is_merged_or_dropped(self):
        folders = [self.item(stage, stage) for stage in (*temps.OVER, "answered", "ready")]
        for folder in folders:
            os.makedirs(os.path.join(folder, "repo"))
            git(os.path.join(folder, "repo"), "init")
            commit(os.path.join(folder, "repo"))
        with unittest.mock.patch.object(ap, "item_temps", lambda: temps):
            self.tick()
        self.assertEqual([False] * len(temps.OVER) + [True, True], [os.path.isdir(folder) for folder in folders])

    def test_the_delete_check_knows_the_stages_that_have_a_chat_at_work(self):
        check = load("check_deletes", os.path.join(os.path.dirname(os.path.dirname(ap.HERE)), "hooks", "check-deletes.py"))
        self.assertEqual(ap.ACTIVE, check.ACTIVE)

    def test_the_note_on_a_folder_that_stays_keeps_what_to_do_under_a_long_reason(self):
        self.item("done", "ready")
        with unittest.mock.patch.object(ap, "item_temps", lambda: temps), \
                unittest.mock.patch.object(temps, "sweep", lambda *a: ([], {"done": "why " * 200})):
            self.tick()
        told = [e["text"] for e in self.state["inbox"] if "temp folder" in e["text"]]
        self.assertTrue(told[0].endswith("your chat can then remove it, else remove it by hand"), told)

    def test_tick_removes_nothing_when_the_account_of_an_ended_chat_is_not_set_up(self):
        folders = [self.item("done", "ready", chat={"id": "a1", "account": "second"}), self.item("other", "ready")]
        with unittest.mock.patch.object(ap, "accounts_on", lambda: (ap.PRIMARY,)):
            self.tick()
        self.assertEqual([True, True], [os.path.isdir(folder) for folder in folders])

    def test_tick_removes_nothing_when_an_ended_chat_cannot_be_looked_up(self):
        done = self.item("done", "ready", chat={"id": "a1"})
        self.chats = None
        self.tick()
        self.assertTrue(os.path.isdir(done))

    def test_the_start_hook_makes_the_folder_again(self):
        home = tempfile.mkdtemp()
        self.addCleanup(remove_tree, home)
        hook = os.path.join(ap.HERE, "hooks", "prompt.py")
        os.makedirs(os.path.join(home, "items", "broken"))
        ap.write(os.path.join(home, "items", "broken", "autopilot.on"), "")
        ap.write(os.path.join(home, "items", "broken", "item.json"), "{")  # the rules fail: the folder is still made
        for key in ("k", "broken"):
            session = "0a1b2c3d-1111-2222-3333-444455556666"
            subprocess.run([sys.executable, "-I", hook, key, "build", home], input=json.dumps({"session_id": session}),
                           text=True, check=True, capture_output=True)
            self.assertEqual([session], [noted for noted, _ in temps.chats(os.path.join(home, "tmp", key))], key)

    def test_tick_keeps_a_feature_at_work_also_one_that_waits_for_answers(self):
        working = self.item("working", "build")
        asking = self.item("asking", "design", asking=ap.now_iso())
        done = self.item("done", "ready")
        self.tick()
        self.assertEqual([True, True, False], [os.path.exists(p) for p in (working, asking, done)])
        self.assertIn("removed the temp folder done", self.logged)

    def test_tick_that_cannot_see_the_chats_removes_nothing(self):
        self.item("working", "build", chat={"id": "0a1b2c3d", "stage": "build"})
        done = self.item("done", "ready")
        self.chats = None
        self.tick()
        self.assertTrue(os.path.exists(done))

    def test_loop_with_a_state_it_cannot_read_removes_nothing(self):
        done = self.item("done", "ready")
        with unittest.mock.patch.object(ap, "STATE", os.path.join(ap.HOME, "broken.json")):
            ap.DISK.write(ap.STATE, "{")
            with self.assertRaises(ap.StateError):
                ap.tick(ap.load(), False, {})
        self.assertTrue(os.path.exists(done))

    def test_tick_a_folder_that_stays_is_told_once(self):
        self.item("done", "ready")
        with unittest.mock.patch.object(ap, "item_temps", lambda: temps), \
                unittest.mock.patch.object(temps, "sweep", lambda *a: ([], {"done": "busy"})):
            self.tick()
            self.tick()
        told = [e for e in self.state["inbox"] if "temp folder" in e["text"]]
        self.assertEqual(["NOTE"], [e["kind"] for e in told])
        self.tick()  # it goes after all: a later failure is told again
        self.assertNotIn("temp:done", self.state["reported"])

    def test_tick_a_folder_with_git_work_stays_and_is_told_once(self):
        folder = self.item("done", "ready")
        os.makedirs(os.path.join(folder, "repo"))
        git(os.path.join(folder, "repo"), "init")
        commit(os.path.join(folder, "repo"))
        self.tick()
        self.tick()
        with open(os.path.join(folder, "file"), "w", encoding="utf-8") as f:
            f.write("x")
        holder = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(60)"], cwd=folder)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.tick()  # in use for a while
        holder.kill()
        holder.wait()
        self.tick()
        told = [e["text"] for e in self.state["inbox"] if "temp folder" in e["text"]]
        self.assertEqual(1, len(told), told)
        self.assertIn(folder, told[0])
        self.assertIn("nowhere else", told[0])
        self.assertTrue(os.path.isdir(folder))

    def test_loop_env_drops_the_folder_of_a_feature_and_keeps_another_tmpdir(self):
        with unittest.mock.patch.dict(os.environ, {"TMPDIR": os.path.join(self.root, "k")}):
            self.assertNotIn("TMPDIR", ap.loop_env())
        with unittest.mock.patch.dict(os.environ, {"TMPDIR": "/tmp/mine"}):
            self.assertEqual("/tmp/mine", ap.loop_env()["TMPDIR"])


if __name__ == "__main__":
    unittest.main()
