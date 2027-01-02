"""Tests of scripts/chat_cleanup.py, which removes old background chats for the autopilot, and of the loop's call of it. A
stand-in takes the place of `claude rm`; the chats, repos and commits are synthetic, in a temp folder (git needs files)."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

import test_autopilot as base
from git_fixture import remove_tree  # noqa: E402  test_autopilot put hooks/tests on the path

ap = base.ap
tearDownModule = base.tearDownModule  # importing test_autopilot made its temp folders
SCRIPTS = Path(__file__).resolve().parents[2]
cc = base.load("chat_cleanup_under_test", str(SCRIPTS / "chat_cleanup.py"))
RUN = cc.run
DAY = 86400


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="chat-cleanup-"))
        self.addCleanup(remove_tree, self.tmp)
        self.folder, self.first, self.other = self.tmp / "autopilot", self.tmp / ".claude", self.tmp / ".claude-other"
        for f in (self.folder, self.first, self.other):
            f.mkdir()
        self.removed, self.refuse, self.said = [], {}, []
        patch = unittest.mock.patch.multiple(cc, run=self.run_command, log=self.said.append,
                                             claude_folders=lambda: [str(self.first), str(self.other)])
        patch.start()
        self.addCleanup(patch.stop)
        which = unittest.mock.patch("shutil.which", lambda name: self.claude)
        which.start()
        self.addCleanup(which.stop)
        self.claude = "claude.exe"

    def run_command(self, args, timeout, env=None, flags=0):
        if args[0] != self.claude:
            return RUN(args, timeout, env)
        self.assertEqual((args[1], flags), ("rm", getattr(subprocess, "NORMAL_PRIORITY_CLASS", 0)))
        if args[2] in self.refuse:
            return 1, "", self.refuse[args[2]]
        home = Path(env.get("CLAUDE_CONFIG_DIR") or self.first)
        remove_tree(home / "jobs" / args[2])
        self.removed.append((home.name, args[2]))
        return 0, f"removed {args[2]}", ""

    def chat(self, name, state="done", days=4, home=None):
        folder = (home or self.first) / "jobs" / name
        (folder / "tmp").mkdir(parents=True)
        (folder / "state.json").write_text(json.dumps({"state": state}), encoding="utf-8")
        (folder / "tmp" / "scratch.txt").write_text("x", encoding="utf-8")
        self.age(folder, days)
        return folder

    @staticmethod
    def age(folder, days=4):
        then = time.time() - days * DAY
        for root, _, files in os.walk(folder):
            for f in files:
                os.utime(os.path.join(root, f), (then, then))

    def git(self, folder, *args):
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false",
                        "-C", str(folder), *args], check=True, capture_output=True)

    def repo(self, folder):
        folder.mkdir(parents=True)
        self.git(folder, "init", "-q", "-b", "main")
        (folder / "a.txt").write_text("a\n", encoding="utf-8")
        self.git(folder, "add", ".")
        self.git(folder, "commit", "-q", "-m", "start")
        return folder

    def clean(self, **kw):
        return cc.clean(str(self.folder), **kw)

    def test_an_old_ended_chat_goes_on_its_own_account(self):
        self.chat("aaaaaaa1")
        self.chat("aaaaaaa2", "stopped", home=self.other)
        self.chat("aaaaaaa3", "failed")
        result = self.clean()
        self.assertEqual(sorted(self.removed), [(".claude", "aaaaaaa1"), (".claude", "aaaaaaa3"), (".claude-other", "aaaaaaa2")])
        self.assertEqual((result["removed"], result["kept"], result["problems"]), (3, {}, {}))
        self.assertEqual(json.loads((self.folder / cc.RESULT).read_text(encoding="utf-8")), result)

    def test_a_chat_at_work_or_changed_lately_stays(self):
        self.chat("aaaaaaa1", "working")
        self.chat("aaaaaaa2", "blocked")
        self.chat("aaaaaaa3", days=2)
        used = self.chat("aaaaaaa4")
        os.utime(used / "tmp" / "scratch.txt")  # another chat used its scratch folder today
        (self.first / "jobs" / "pins.json").write_text("[]", encoding="utf-8")
        (self.first / "jobs" / "other").mkdir()
        self.assertEqual((self.clean()["kept"], self.removed), ({}, []))

    def test_the_chat_of_an_unfinished_item_stays(self):
        self.chat("aaaaaaa1")
        self.chat("aaaaaaa2")
        (self.folder / "state.json").write_text(json.dumps({"items": {"k": {"chat": {"id": "aaaaaaa1"}}}}), encoding="utf-8")
        self.assertEqual(list(self.clean()["kept"]), ["aaaaaaa1"])
        self.assertEqual(self.removed, [(".claude", "aaaaaaa2")])

    def test_nothing_goes_when_the_autopilots_state_cannot_be_read(self):
        self.chat("aaaaaaa1")
        (self.folder / "state.json").write_text("{half", encoding="utf-8")
        self.assertIn("state.json", self.clean()["problems"]["state"])
        self.assertEqual(self.removed, [])

    def test_a_chat_with_git_work_that_is_nowhere_else_stays(self):
        source = self.repo(self.tmp / "source")
        for name in ("aaaaaaa1", "aaaaaaa2", "aaaaaaa3", "aaaaaaa5"):
            chat = self.chat(name)
            self.git(self.tmp, "clone", "-q", str(source), str(chat / "tmp" / "copy"))
        jobs = self.first / "jobs"
        (jobs / "aaaaaaa2" / "tmp" / "copy" / "new.txt").write_text("new", encoding="utf-8")
        self.git(jobs / "aaaaaaa3" / "tmp" / "copy", "commit", "-q", "--allow-empty", "-m", "only here")
        (jobs / "aaaaaaa5" / "tmp" / "copy" / "a.txt").write_text("changed", encoding="utf-8")
        self.git(jobs / "aaaaaaa5" / "tmp" / "copy", "stash")
        self.git(source, "worktree", "add", "-q", "--detach", str(self.chat("aaaaaaa4") / "tmp" / "tree"))
        self.git(source, "remote", "add", "origin", "https://example.com/r.git")
        self.age(jobs)
        kept = self.clean()["kept"]
        self.assertEqual(sorted(kept), ["aaaaaaa2", "aaaaaaa3", "aaaaaaa4", "aaaaaaa5"])
        self.assertIn("uncommitted changes", kept["aaaaaaa2"])
        self.assertIn("on no remote", kept["aaaaaaa3"])
        self.assertIn("on no remote", kept["aaaaaaa5"])  # its stash
        self.assertEqual(self.removed, [(".claude", "aaaaaaa1")])

    def test_a_test_repo_of_the_chat_holds_nothing(self):
        chat = self.chat("aaaaaaa1")
        origin = self.repo(chat / "tmp" / "origin")
        self.git(self.tmp, "clone", "-q", str(origin), str(chat / "tmp" / "copy"))
        self.git(chat / "tmp" / "copy", "commit", "-q", "--allow-empty", "-m", "only here")
        self.age(chat)
        self.assertEqual(self.clean()["kept"], {})
        self.assertEqual(self.removed, [(".claude", "aaaaaaa1")])

    def own_commit(self, bare):
        """A commit on a new branch of the bare repo `bare`, which no other repo has."""
        tree = subprocess.run(["git", "-C", str(bare), "mktree"], input=b"", check=True, capture_output=True).stdout.decode().strip()
        made = subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-C", str(bare), "commit-tree",
                               "-m", "only here", tree], check=True, capture_output=True).stdout.decode().strip()
        self.git(bare, "update-ref", "refs/heads/own", made)

    def bare_clone(self, source, chat, *args):
        """A chat named `chat` with a bare clone of `source`."""
        bare = self.chat(chat) / "tmp" / "copy.git"
        self.git(self.tmp, "clone", "-q", *(args or ["--bare"]), str(source), str(bare))
        return bare

    def test_a_chat_with_a_bare_repo_whose_commits_may_be_nowhere_else_stays(self):
        source = self.repo(self.tmp / "source")
        self.own_commit(self.bare_clone(source, "aaaaaaa1"))
        broken = self.bare_clone(source, "aaaaaaa2")
        self.own_commit(broken)
        (broken / "config").write_text("[core\n", encoding="utf-8")
        self.bare_clone(source, "aaaaaaa3")  # untouched: it has no remote-tracking ref that says the commits are saved
        self.bare_clone(source, "aaaaaaa4", "--mirror")
        self.age(self.first / "jobs")
        kept = self.clean()["kept"]
        self.assertEqual(sorted(kept), ["aaaaaaa1", "aaaaaaa2", "aaaaaaa3", "aaaaaaa4"])
        self.assertIn("on no remote", kept["aaaaaaa1"])
        self.assertIn("git config failed", kept["aaaaaaa2"])
        self.assertEqual(self.removed, [])

    def test_a_bare_repo_that_is_test_data_or_has_no_commit_of_its_own_holds_nothing(self):
        source = self.repo(self.tmp / "source")
        empty = self.chat("aaaaaaa1") / "tmp" / "empty.git"
        self.git(self.tmp, "init", "-q", "--bare", str(empty))
        loose = self.bare_clone(source, "aaaaaaa2")
        self.git(loose, "remote", "remove", "origin")
        inside = self.chat("aaaaaaa3")
        origin = self.repo(inside / "tmp" / "origin")
        self.git(self.tmp, "clone", "-q", "--bare", str(origin), str(inside / "tmp" / "copy.git"))
        self.own_commit(inside / "tmp" / "copy.git")
        fetched = self.chat("aaaaaaa4") / "tmp" / "fetched.git"
        self.git(self.tmp, "init", "-q", "--bare", str(fetched))
        self.git(fetched, "remote", "add", "origin", str(source))
        self.git(fetched, "fetch", "-q", "origin")
        self.age(self.first / "jobs")
        self.assertEqual(self.clean()["kept"], {})
        self.assertEqual(len(self.removed), 4)

    def test_a_shorter_age_takes_a_chat_that_was_idle_that_long(self):
        self.chat("aaaaaaa1", days=0.6)
        self.chat("aaaaaaa2", days=0.4)
        self.assertEqual((self.clean()["removed"], self.clean(hours=12)["removed"]), (0, 1))
        self.assertEqual(self.removed, [(".claude", "aaaaaaa1")])

    def dead_link(self, chat, text):
        """A folder in the chat `chat` whose `.git` is a file that holds `text`."""
        folder = self.first / "jobs" / chat / "tmp" / "made"
        folder.mkdir()
        (folder / ".git").write_text(text, encoding="utf-8")
        self.age(self.first / "jobs" / chat)

    def test_a_dead_git_link_inside_the_chat_or_an_empty_one_holds_nothing(self):
        for name in ("aaaaaaa1", "aaaaaaa2", "aaaaaaa3"):
            self.chat(name)
        self.dead_link("aaaaaaa1", "gitdir: elsewhere\n")
        self.dead_link("aaaaaaa2", "")
        gone = self.first / "jobs" / "aaaaaaa3" / "tmp" / "project" / ".git" / "worktrees" / "made"
        self.dead_link("aaaaaaa3", f"gitdir: {gone}\n")
        self.assertEqual(self.clean()["kept"], {})
        self.assertEqual(len(self.removed), 3)

    def test_a_git_link_that_may_lead_to_work_keeps_the_chat(self):
        for name in ("aaaaaaa1", "aaaaaaa2", "aaaaaaa3", "aaaaaaa4"):
            self.chat(name)
        self.dead_link("aaaaaaa1", f"gitdir: {self.tmp / 'unmounted' / 'repo'}\n")  # gone, but outside the chat
        self.dead_link("aaaaaaa2", "gitdir: ../../../../unmounted\n")
        self.dead_link("aaaaaaa3", "not a git link\n")
        broken = self.repo(self.first / "jobs" / "aaaaaaa4" / "tmp" / "made")
        (broken / ".git" / "config").write_text("[core\n", encoding="utf-8")
        self.age(self.first / "jobs" / "aaaaaaa4")
        kept = self.clean()["kept"]
        self.assertEqual((sorted(kept), self.removed), (["aaaaaaa1", "aaaaaaa2", "aaaaaaa3", "aaaaaaa4"], []))
        self.assertTrue(all("git config failed" in why for why in kept.values()), kept)

    def test_a_repo_that_pytest_made_holds_nothing(self):
        source = self.repo(self.tmp / "source")
        for name, folder in (("aaaaaaa1", "pytest-of-agent"), ("aaaaaaa2", "not-pytest-of-agent")):
            copy = self.chat(name) / "tmp" / folder / "pytest-0" / "copy"
            self.git(self.tmp, "clone", "-q", str(source), str(copy))
            (copy / "new.txt").write_text("new", encoding="utf-8")
        self.age(self.first / "jobs")
        self.assertEqual(list(self.clean()["kept"]), ["aaaaaaa2"])
        self.assertEqual(self.removed, [(".claude", "aaaaaaa1")])

    def test_a_chat_with_a_folder_that_lost_its_write_right_still_goes(self):
        folder = self.chat("aaaaaaa1") / "tmp" / "plugin" / "hooks"
        folder.mkdir(parents=True)
        (folder / "a.py").write_text("x", encoding="utf-8")
        self.age(self.first / "jobs")
        for path in (folder, folder.parent):
            os.chmod(path, 0o555)

        def plain_rm(args, timeout, env=None, flags=0):  # as `claude rm`: it gives no folder its write right back
            try:
                shutil.rmtree(self.first / "jobs" / args[2])
            except OSError as e:
                return 1, "", str(e)
            return 0, "", ""

        with unittest.mock.patch.object(cc, "run", plain_rm):
            result = self.clean()
        self.assertEqual((result["removed"], result["kept"]), (1, {}))

    def test_a_chat_folder_that_is_a_link_stays_and_keeps_its_rights(self):
        outside, linked = self.tmp / "outside", self.first / "jobs" / "aaaaaaa1"
        self.chat("aaaaaaa1").rename(outside)
        if os.name == "nt":  # a junction needs no right of its own, as a symlink does there
            import _winapi
            _winapi.CreateJunction(str(outside), str(linked))
        else:
            linked.symlink_to(outside)
        os.chmod(outside / "tmp", 0o555)
        self.addCleanup(os.chmod, outside / "tmp", 0o755)
        before = [os.stat(p).st_mode for p in (outside, outside / "tmp")]
        self.assertEqual(self.clean()["kept"], {"aaaaaaa1": cc.LINKED})
        self.assertEqual(cc.remove(self.claude, str(self.first), linked), cc.LINKED)  # `remove` refuses a link by itself too
        self.assertEqual(self.removed, [])
        self.assertEqual([os.stat(p).st_mode for p in (outside, outside / "tmp")], before)

    def test_a_refusal_is_told_with_its_reason(self):
        self.chat("aaaaaaa1")
        self.chat("aaaaaaa2")
        self.refuse = {"aaaaaaa1": "kept aaaaaaa1: its worktree is still at C:/x\n2 unpushed commits on y\n"
                                   "To throw them away: claude rm aaaaaaa1 --discard-unpushed z"}
        result = self.clean()
        self.assertIn("2 unpushed commits on y", result["kept"]["aaaaaaa1"])
        self.assertIn("aaaaaaa1: claude rm did not remove it: kept aaaaaaa1", result["problems"]["rm"])
        self.assertEqual(self.removed, [(".claude", "aaaaaaa2")])

    def test_a_folder_of_a_removal_that_was_cut_off_is_told(self):
        for name, days in (("aaaaaaa1", 4), ("aaaaaaa2", 1)):
            (self.chat(name, days=days) / "state.json").unlink()
        result = self.clean()
        self.assertEqual((list(result["kept"]), list(result["problems"]), self.removed), (["aaaaaaa1"], ["cut-off"], []))

    def test_such_a_folder_with_git_work_is_not_told_to_be_deleted(self):
        source, chat = self.repo(self.tmp / "source"), self.chat("aaaaaaa1")
        self.git(self.tmp, "clone", "-q", str(source), str(chat / "tmp" / "copy"))
        self.git(chat / "tmp" / "copy", "commit", "-q", "--allow-empty", "-m", "only here")
        (chat / "state.json").unlink()
        self.age(chat)
        result = self.clean()
        self.assertIn("on no remote", result["kept"]["aaaaaaa1"])
        self.assertEqual(result["problems"], {})

    def test_a_pinned_chat_stays(self):
        self.chat("aaaaaaa1")
        (self.first / "jobs" / "pins.json").write_text('["aaaaaaa1"]', encoding="utf-8")
        self.assertEqual((self.clean()["kept"], self.removed), ({"aaaaaaa1": "it is pinned"}, []))

    def test_without_claude_on_path_it_says_so(self):
        self.chat("aaaaaaa1")
        self.claude = None
        self.assertIn("not on PATH", self.clean()["problems"]["path"])

    def test_a_dry_run_removes_and_saves_nothing(self):
        self.chat("aaaaaaa1")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(self.clean(dry_run=True)["removed"], 1)
        self.assertIn("aaaaaaa1", out.getvalue())
        self.assertEqual((self.removed, (self.folder / cc.RESULT).exists()), ([], False))


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.spawned, self.running, self.result, self.free = [], False, {}, 100
        patch = unittest.mock.patch.multiple(
            ap, spawn_detached=lambda args, log_file: (self.spawned.append(args), ("7:1", True))[1],
            pid_alive=lambda tok: bool(tok) and self.running, load_json=lambda path, default: self.result or default)
        patch.start()
        self.addCleanup(patch.stop)
        disk = unittest.mock.patch("shutil.disk_usage", lambda path: SimpleNamespace(free=self.free * 2**30))
        disk.start()
        self.addCleanup(disk.stop)
        self.state = {"items": {}, "pending": [], "reported": {}, "inbox": []}

    def later(self, hours):
        self.state["chatCleanup"]["at"] -= hours * 3600
        base.CLEAN_CHATS(self.state)

    def test_once_a_day_and_not_while_one_runs(self):
        base.CLEAN_CHATS(self.state)
        self.assertEqual(self.spawned[0][2:], [ap.CHAT_CLEANUP, "--folder", ap.HOME])
        self.later(23)
        self.assertEqual(len(self.spawned), 1)
        self.running = True
        self.later(2)
        self.assertEqual(len(self.spawned), 1)
        self.running = False
        base.CLEAN_CHATS(self.state)
        self.assertEqual(len(self.spawned), 2)

    def hours(self):
        """The `--hours` of each clean-up that started, None for one without."""
        return [a[a.index("--hours") + 1] if "--hours" in a else None for a in self.spawned]

    def test_low_disk_space_starts_a_run_with_the_short_age_at_once_then_each_hour(self):
        base.CLEAN_CHATS(self.state)
        self.free = 9
        self.running = True
        self.later(0)
        self.assertEqual(self.hours(), [None])  # not beside a run that is at work
        self.running = False
        base.CLEAN_CHATS(self.state)
        self.later(0.5)
        self.assertEqual(self.hours(), [None, "12"])
        self.later(1)
        self.assertEqual(self.hours(), [None, "12", "12"])
        self.free = 11
        self.later(2)
        self.assertEqual(len(self.spawned), 3)  # not low: once a day again

    def test_space_that_stays_low_after_the_short_run_is_told_once(self):
        self.free = 9
        base.CLEAN_CHATS(self.state)
        self.assertEqual(self.state["inbox"], [])  # the run has not had its chance yet
        for free in (9, 9, 11, 9, 9):  # 11 GB is not low, but no recovery either
            self.free = free
            self.later(2)
        self.assertEqual([e["kind"] for e in self.state["inbox"]], ["NOTE"])
        self.assertIn("9.0 GB", self.state["inbox"][0]["text"])

    def test_space_that_gets_low_again_later_is_told_only_after_the_next_run(self):
        for free in (9, 11, 9):  # the run frees up to 11 GB, and hours later it is 9 GB again
            self.free = free
            self.later(6) if self.spawned else base.CLEAN_CHATS(self.state)
        self.assertEqual((len(self.spawned), self.state["inbox"]), (2, []))
        base.CLEAN_CHATS(self.state)
        self.assertEqual(len(self.state["inbox"]), 1)

    def test_after_space_came_back_low_space_is_cleaned_first_and_told_again(self):
        self.free = 9
        base.CLEAN_CHATS(self.state)
        self.later(0.1)
        self.free = 20
        base.CLEAN_CHATS(self.state)
        self.free = 9
        base.CLEAN_CHATS(self.state)
        self.assertEqual((len(self.spawned), len(self.state["inbox"])), (2, 1))
        self.later(0.1)
        self.assertEqual(len(self.state["inbox"]), 2)

    def test_each_problem_is_told_once_until_a_run_without_it(self):
        refused, no_path = {"rm": "one chat stays"}, {"path": "claude is not on PATH"}
        for problems in (refused, refused, no_path, refused, {}, refused):
            self.result = {"problems": problems}
            base.CLEAN_CHATS(self.state)
        self.assertEqual([(e["kind"], e["text"]) for e in self.state["inbox"]],
                         [("NOTE", t) for t in ("one chat stays", "claude is not on PATH", "one chat stays")])


if __name__ == "__main__":
    unittest.main()
