"""Tests for hooks/fresh-code.py: a throwaway folder of clones with local bare origins stands for the folder that
holds RS.AI. The checks run in this process with a set clock; `main` runs as Claude Code and Vibe start it."""

import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import hashlib
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from git_fixture import copy_repos, load, remove_tree, turn_off_git_maintenance, wait_for_processes, wait_for_sync  # noqa: E402

turn_off_git_maintenance()
ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ("hooks/fresh-code.py", "hooks/me-sync.py", "hooks/sync-rules.py", "hooks/check-hardcoded-secrets.py",
           "scripts/main_check.py", "scripts/run_tree.py")
NOW = 2_000_000_000.0  # the set clock


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout.strip()


def write(folder: Path, path: str, text: str) -> None:
    (folder / path).parent.mkdir(parents=True, exist_ok=True)
    (folder / path).write_text(text, encoding="utf-8", newline="\n")


def identity(repo: Path) -> None:
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")


class Unauthorized(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="test"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


class FreshCodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """dev/rs and dev/app, each with a bare origin and a second clone (`pc-…`) that pushes to it."""
        cls.template = Path(tempfile.mkdtemp(prefix="rs-fresh-code-template-"))
        cls.addClassCleanup(remove_tree, cls.template)
        for name in ("rs", "app"):
            origin, seed = cls.template / "origins" / f"{name}.git", cls.template / f"pc-{name}"
            git(cls.template, "init", "-q", "--bare", "-b", "main", str(origin))
            git(cls.template, "init", "-q", "-b", "main", str(seed))
            identity(seed)
            write(seed, "code.txt", "one\n")
            write(seed, ".gitignore", "__pycache__/\n")
            if name == "rs":
                for script in SCRIPTS:
                    (seed / script).parent.mkdir(exist_ok=True)
                    shutil.copy2(ROOT / script, seed / script)
                write(seed, "me/about.md", "# About me\n")
            git(seed, "add", "-A")
            git(seed, "commit", "-q", "-m", "Seed")
            git(seed, "remote", "add", "origin", str(origin))
            git(seed, "push", "-q", "-u", "origin", "main")
            git(cls.template, "clone", "-q", str(origin), str(cls.template / "dev" / name))
            identity(cls.template / "dev" / name)
        (cls.template / "home" / ".claude").mkdir(parents=True)
        # The stamp of a setup run: the throwaway RS.AI has no setup files.
        write(cls.template / "home", ".rs-ai/setup-stamp", hashlib.sha256().hexdigest() + "\n")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-fresh-code-test-")).resolve()
        self.addCleanup(remove_tree, self.tmp)
        self.background = []  # the processes a check started and may not have waited for
        self.ran_as_subprocess = False
        self.addCleanup(self.wait_for_background_work)  # before `remove_tree`: cleanups run in reverse order
        copy_repos(self.template, self.tmp)
        self.rs, self.app, self.home = self.tmp / "dev" / "rs", self.tmp / "dev" / "app", self.tmp / "home"
        env = {k: v for k, v in os.environ.items()  # this chat's own folders and roles
               if k not in ("RS_STAGE_ITEM", "RS_VIBE_BUILDER", "VIBE_HOME", "CLAUDE_CONFIG_DIR")}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home), NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.fresh = load("fresh_code_under_test", self.rs / "hooks" / "fresh-code.py")
        self.track_background_processes()
        self.waits(30, 40)  # a slow run of these tests must not leave the sync of RS.AI behind the check

    def waits(self, fetches: int, budget: int) -> None:
        for name, seconds in (("FETCH_WAIT", fetches), ("BUDGET", budget)):
            patcher = mock.patch.object(self.fresh, name, seconds)
            patcher.start()
            self.addCleanup(patcher.stop)

    def track_background_processes(self) -> None:
        """Collects every process a check starts that may outlive it, so `wait_for_background_work` can wait for them:
        the sync of RS.AI (`start_run` in the me-sync.py that `load` in fresh-code.py brings in) and a fetch
        (`Repo.start_fetch`)."""
        real_load = self.fresh.load

        def load_and_track(name, path):
            module = real_load(name, path)
            if name == "me_sync":
                real_start_run = module.start_run

                def start_run_tracked():
                    process = real_start_run()
                    if process is not None:
                        self.background.append(process)
                    return process

                module.start_run = start_run_tracked
            return module

        real_start_fetch = self.fresh.Repo.start_fetch

        def start_fetch_tracked(repo):
            process = real_start_fetch(repo)
            self.background.append(process)
            return process

        for target, name, replacement in ((self.fresh, "load", load_and_track),
                                          (self.fresh.Repo, "start_fetch", start_fetch_tracked)):
            patcher = mock.patch.object(target, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def wait_for_background_work(self) -> None:
        """Waits for what a check left running before the folder goes. A sync run and a slow fetch outlive the hook on
        purpose and keep writing into it (marks in `.rs-ai`, files in `.git`, and `take_lock` makes the folders
        again), which failed the removal with "directory not empty". A run that `start` began in a subprocess is not
        in `self.background`: `wait_for_sync` waits until the lock has been free for a moment, so it is seen."""
        wait_for_processes(self.background)
        if self.ran_as_subprocess:
            wait_for_sync(self.home, settle=3)  # a detached run can take over 1 s to start on a busy computer

    def hook(self, now: float = NOW, session: str = "chat", cwd: Path = None) -> str:
        return self.fresh.run({"session_id": session, "cwd": str(cwd or self.app)}, now)

    def push(self, name: str, path: str = "code.txt", text: str = "two\n") -> str:
        """Another PC pushes a commit to the origin of `name`; returns its sha."""
        seed = self.tmp / f"pc-{name}"
        write(seed, path, text)
        git(seed, "add", "-A")
        git(seed, "commit", "-q", "-m", "Change")
        git(seed, "push", "-q", "origin", "main")
        return git(seed, "rev-parse", "HEAD")

    @staticmethod
    def picture(repo: Path) -> tuple:
        """What a check may not change in a checkout it leaves alone: the commit, the branch and every file."""
        files = {path.relative_to(repo).as_posix(): path.read_bytes() for path in repo.rglob("*")
                 if path.is_file() and not {".git", "__pycache__"} & set(path.relative_to(repo).parts)}
        status = git(repo, "status", "--porcelain=v2", "--branch", "--untracked-files=all")
        return (git(repo, "rev-parse", "HEAD"),
                [line for line in status.splitlines() if not line.startswith("# branch.ab")], files)

    def lines_about(self, text: str, repo: Path) -> list:
        return [line for line in text.splitlines() if f"{repo.as_posix()} " in line]

    def test_the_first_message_brings_every_repo_up_to_date(self):
        old_app, old_rs = git(self.app, "rev-parse", "HEAD"), git(self.rs, "rev-parse", "HEAD")
        app, rs = self.push("app"), self.push("rs", "hooks/extra.py", "print('merged')\n")
        text = self.hook(cwd=self.tmp)  # a chat outside every repo still gets the repos next to RS.AI
        self.assertEqual(sorted(text.splitlines()), sorted([
            f"Fresh code: {repo.as_posix()} moved from {old[:8]} to {new[:8]} (origin/main). "
            "Read again what you read there before." for repo, old, new in
            ((self.app, old_app, app), (self.rs, old_rs, rs))]))
        self.assertEqual((self.app / "code.txt").read_text(encoding="utf-8"), "two\n")
        self.assertTrue((self.rs / "hooks" / "extra.py").is_file())

    def test_the_repo_of_the_chat_is_included_wherever_it_is(self):
        outside = self.tmp / "elsewhere" / "tool"
        git(self.tmp, "clone", "-q", str(self.tmp / "origins" / "app.git"), str(outside))
        self.push("app")
        text = self.hook(cwd=outside / ".")
        self.assertEqual(len(self.lines_about(text, outside)), 1, text)
        self.assertEqual((outside / "code.txt").read_text(encoding="utf-8"), "two\n")

    def test_a_later_message_checks_again_after_ten_minutes(self):
        self.assertEqual(self.hook(), "")
        self.push("app")
        self.assertEqual(self.hook(NOW + 599), "")
        self.assertEqual((self.app / "code.txt").read_text(encoding="utf-8"), "one\n")
        self.assertIn("moved from", self.hook(NOW + 600))
        self.assertEqual((self.app / "code.txt").read_text(encoding="utf-8"), "two\n")

    def test_a_checkout_that_may_not_move_stays_as_it_was(self):
        def rebase():
            git(self.app, "switch", "-q", "-c", "other")
            write(self.app, "code.txt", "other\n")
            git(self.app, "commit", "-q", "-am", "Other")
            git(self.app, "switch", "-q", "-c", "mine", "main")
            write(self.app, "code.txt", "mine\n")
            git(self.app, "commit", "-q", "-am", "Mine")
            subprocess.run(["git", "-C", str(self.app), "rebase", "-q", "other"], capture_output=True)

        def own_commit():
            write(self.app, "own.txt", "own\n")
            git(self.app, "add", "-A")
            git(self.app, "commit", "-q", "-m", "Own")

        states = {
            "other branch": (lambda: git(self.app, "switch", "-q", "-c", "feature"), "on branch feature",
                             "it is not on main"),
            "changed file": (lambda: write(self.app, "code.txt", "mine\n"), "on branch main", "it has changed files"),
            "own commit": (own_commit, "on branch main", "it has commits that are not on origin/main"),
            "detached": (lambda: git(self.app, "switch", "-q", "--detach"), "on no branch", "it is not on main"),
            "rebase": (rebase, "on no branch", "a rebase is in progress"),
            "untracked file in the way": (lambda: write(self.app, "new.txt", "mine\n"), "on branch main",
                                          'git said "'),
            "locked index": (lambda: write(self.app, ".git/index.lock", ""), "on branch main", 'git said "'),
        }
        fresh_copy = self.tmp / "app-as-cloned"
        shutil.copytree(self.app, fresh_copy)
        self.push("app", "new.txt", "theirs\n")
        for number, (state, (make, branch, reason)) in enumerate(states.items()):
            with self.subTest(state=state):
                remove_tree(self.app)
                shutil.copytree(fresh_copy, self.app)
                make()
                before = self.picture(self.app)
                text = self.hook(NOW + number * 1000, session=state)
                self.assertEqual(self.picture(self.app), before)
                lines = self.lines_about(text, self.app)
                self.assertEqual(len(lines), 1, text)
                self.assertIn(f"is 1 commit behind origin/main, {branch}, and was not updated: {reason}", lines[0])

    def test_the_same_line_is_said_once_until_the_number_changes(self):
        git(self.app, "switch", "-q", "-c", "feature")
        self.push("app")
        self.assertIn("is 1 commit behind", self.hook())
        self.assertEqual(self.hook(NOW + 600), "")
        self.assertIn("is 1 commit behind", self.hook(NOW + 600, session="another chat"))
        self.push("app", text="three\n")
        self.assertIn("is 2 commits behind", self.hook(NOW + 1200))

    def test_a_repo_without_origin_is_left_alone(self):
        git(self.app, "remote", "remove", "origin")
        self.push("app")
        before = self.picture(self.app)
        self.assertEqual(self.hook(), "")
        self.assertEqual(self.picture(self.app), before)

    def silent_server(self) -> int:
        """A server that takes a connection and never answers. Returns its port."""
        server = socket.create_server(("127.0.0.1", 0))
        taken = []

        def take():
            while True:
                try:
                    taken.append(server.accept()[0])
                except OSError:  # closed
                    return

        thread = threading.Thread(target=take, daemon=True)
        thread.start()

        def close():
            with contextlib.suppress(OSError):  # wakes accept() on Linux; Windows refuses it, and close() does that there
                server.shutdown(socket.SHUT_RDWR)
            server.close()
            for connection in taken:
                connection.close()
            time.sleep(0.5)  # the fetch that was left running ends on the closed connection, before the folder goes

        self.addCleanup(close)
        return server.getsockname()[1]

    def test_a_fetch_that_hangs_holds_the_chat_five_seconds_at_most(self):
        git(self.app, "remote", "set-url", "origin", f"http://127.0.0.1:{self.silent_server()}/app.git")
        self.waits(4, 5)  # the hook's own
        started = time.monotonic()
        text = self.hook()
        self.assertLess(time.monotonic() - started, 5.5)
        self.assertEqual(text, "Fresh code: no fetch from origin just now, so the code may be old in "
                               f"{self.app.as_posix()} (last good fetch: none yet).")
        # Not timed: RS.AI's own sync may take the whole fetch budget.
        with mock.patch.object(self.fresh.Repo, "start_fetch", autospec=True) as fetch:
            self.assertEqual(self.hook(NOW + 119), "")
            self.assertIn(f"{self.app.as_posix()} (last good fetch: none yet)",
                          self.hook(NOW + 119, session="another chat"))
        fetch.assert_not_called()

    def test_a_fetch_that_fails_says_the_last_good_one_and_is_tried_after_two_minutes(self):
        self.assertEqual(self.hook(), "")
        url = git(self.app, "remote", "get-url", "origin")
        git(self.app, "remote", "set-url", "origin", str(self.tmp / "gone.git"))
        text = self.hook(NOW + 600)
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(NOW))
        self.assertIn(f"may be old in {self.app.as_posix()} (last good fetch: {when}).", text)
        git(self.app, "remote", "set-url", "origin", url)
        self.push("app")
        self.assertEqual(self.hook(NOW + 600 + 119), "")
        self.assertIn("moved from", self.hook(NOW + 600 + 120))

    def test_git_never_asks_for_a_sign_in(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Unauthorized)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        marker = self.tmp / "asked.txt"
        askpass = self.tmp / "askpass.sh"
        askpass.write_text(f"#!/bin/sh\necho asked > '{marker.as_posix()}'\necho nothing\n", newline="\n")
        askpass.chmod(0o755)
        git(self.app, "remote", "set-url", "origin", f"http://127.0.0.1:{server.server_port}/app.git")
        git(self.app, "config", "credential.helper", "")
        with mock.patch.dict(os.environ, GIT_ASKPASS=str(askpass)):
            text = self.hook()
        self.assertIn("may be old", text)
        self.assertFalse(marker.exists())

    def test_rs_ai_on_another_branch_or_with_the_sync_off_does_not_move(self):
        git(self.rs, "switch", "-q", "-c", "feature")
        self.push("rs")
        before = self.picture(self.rs)
        text = self.hook()
        self.assertIn("is 1 commit behind origin/main, on branch feature, and was not updated: it is not on main", text)
        self.assertEqual(self.picture(self.rs), before)
        write(self.rs, "settings/me-sync.off", "")
        git(self.rs, "switch", "-q", "main")
        self.assertEqual(self.hook(NOW + 600), "")
        self.assertEqual((self.rs / "code.txt").read_text(encoding="utf-8"), "one\n")

    def test_rs_ai_that_its_sync_cannot_update_says_why(self):
        write(self.rs, "code.txt", "mine\n")
        self.push("rs")
        text = self.hook()
        lines = self.lines_about(text, self.rs)
        self.assertEqual(len(lines), 1, text)
        self.assertIn("uncommitted changes in code.txt block the pull", lines[0])
        self.assertEqual((self.rs / "code.txt").read_text(encoding="utf-8"), "mine\n")

    def test_merged_setup_files_are_said_until_setup_ran(self):
        self.push("rs", "settings/settings.template.json", "{}\n")
        text = self.hook()
        self.assertIn(f"`python \"{self.rs.as_posix()}/setup.py\"` now, without asking", text)
        self.assertIn("moved from", text)
        self.assertIn("setup files changed", self.hook(NOW + 600))
        sync_rules = load("sync_rules_under_test", self.rs / "hooks" / "sync-rules.py")
        sync_rules.mark_setup_done()
        self.assertEqual(self.hook(NOW + 1200), "")

    def test_setup_files_that_are_not_merged_are_not_to_be_installed(self):
        write(self.rs, "settings/settings.template.json", "half written\n")
        self.assertEqual(self.hook(), "")
        git(self.rs, "switch", "-q", "-c", "draft")
        git(self.rs, "add", "-A")
        git(self.rs, "commit", "-q", "-m", "Draft")
        self.assertNotIn("setup files changed", self.hook(NOW + 600))
        git(self.rs, "switch", "-q", "main")
        git(self.rs, "merge", "-q", "--ff-only", "draft")
        self.assertIn("setup files changed", self.hook(NOW + 1200))

    def test_a_chat_in_a_worktree_shares_the_fetch_of_its_clone(self):
        for name, repo in (("app", self.app), ("rs", self.rs)):
            worktree = self.tmp / "worktrees" / name
            git(repo, "worktree", "add", "-q", "-b", "feature", str(worktree))
            self.push(name)
            with mock.patch.object(self.fresh.Repo, "start_fetch", autospec=True,
                                   side_effect=self.fresh.Repo.start_fetch) as fetch:
                text = self.hook(session=name, cwd=worktree)
            self.assertNotIn("may be old in", text)
            self.assertEqual([call.args[0].folder for call in fetch.call_args_list].count(worktree), 0)
            self.assertIn(f"{repo.as_posix()} moved from", text)
            self.assertIn(f"{worktree.as_posix()} is 1 commit behind origin/main, on branch feature", text)

    def test_a_retry_for_one_repo_leaves_alone_what_was_fetched_fine_but_not_rs_ai(self):
        tool = self.tmp / "elsewhere" / "tool"
        git(self.tmp, "clone", "-q", str(self.tmp / "origins" / "app.git"), str(tool))
        git(self.app, "remote", "set-url", "origin", str(self.tmp / "gone.git"))
        self.assertIn("may be old", self.hook(cwd=tool))
        self.push("app")
        self.push("rs")
        self.assertIn(f"{self.rs.as_posix()} moved from", self.hook(NOW + 120, cwd=tool))
        self.assertEqual((tool / "code.txt").read_text(encoding="utf-8"), "one\n")
        self.assertIn(f"{tool.as_posix()} moved from", self.hook(NOW + 600, cwd=tool))

    def test_a_check_while_a_sync_is_between_its_pull_and_its_mark_loses_no_move(self):
        self.assertEqual(self.hook(), "")
        old, new = git(self.rs, "rev-parse", "HEAD"), self.push("rs")
        me_sync = load("me_sync_under_test", self.rs / "hooks" / "me-sync.py")
        lock = me_sync.take_lock()
        try:  # the run that holds the lock has pulled, and has not written its mark yet
            git(self.rs, "fetch", "-q", "origin")
            git(self.rs, "merge", "-q", "--ff-only", "origin/main")
            self.waits(1, 5)
            self.assertNotIn("moved from", self.hook(NOW + 600))
            me_sync.mark(me_sync.PULLED)
        finally:
            me_sync.release(lock)
        self.assertIn(f"moved from {old[:8]} to {new[:8]}", self.hook(NOW + 720))

    def test_a_sync_that_outlasts_the_wait_is_said_at_the_next_check(self):
        self.waits(4, 5)
        old = git(self.rs, "rev-parse", "HEAD")
        new = self.push("rs")
        me_sync = load("me_sync_under_test", self.rs / "hooks" / "me-sync.py")
        me_sync.STATE_HOME.mkdir(exist_ok=True)
        lock = me_sync.take_lock()
        try:
            self.assertIn("may be old", self.hook())
        finally:
            me_sync.release(lock)
        deadline = time.time() + 30
        while time.time() < deadline and (git(self.rs, "rev-parse", "HEAD") != new or me_sync.run_in_progress()):
            time.sleep(0.1)
        self.assertIn(f"{self.rs.as_posix()} moved from {old[:8]} to {new[:8]}", self.hook(NOW + 120))

    def test_a_commit_of_this_pcs_own_sync_is_no_news(self):
        self.assertEqual(self.hook(), "")
        write(self.rs, "me/about.md", "# About me\n\n- New.\n")
        self.assertEqual(self.hook(NOW + 600), "")
        self.assertEqual(git(self.rs, "log", "-1", "--format=%s"), "Sync me/")

    def start(self, data, **env) -> str:
        self.ran_as_subprocess = True
        stdin = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
        result = subprocess.run([sys.executable, "-I", str(self.rs / "hooks" / "fresh-code.py")], input=stdin,
                                capture_output=True, env=dict(os.environ, **env), timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        return result.stdout.decode("utf-8")

    def test_claude_gets_text_and_vibe_gets_json(self):
        self.push("app")
        self.assertTrue(self.start({"session_id": "c", "cwd": str(self.app), "hook_event_name": "UserPromptSubmit"})
                        .startswith("Fresh code: "))
        self.push("app", text="three\n")
        output = json.loads(self.start({"session_id": "v", "cwd": str(self.app), "hook_event_name": "pre_agent"}))
        self.assertIn("moved from", output["hook_specific_output"]["additional_context"])

    def test_stage_chats_builder_runs_and_subagents_are_left_alone(self):
        self.push("app")
        data = {"session_id": "s", "cwd": str(self.app)}
        self.assertEqual(self.start(data, RS_STAGE_ITEM="item"), "")
        self.assertEqual(self.start(data, RS_VIBE_BUILDER="1"), "")
        self.assertEqual(self.start(dict(data, agent_id="a1")), "")
        self.assertEqual((self.app / "code.txt").read_text(encoding="utf-8"), "one\n")

    def test_input_it_cannot_read_is_said_and_the_message_goes_on(self):
        text = self.start(b"not json")
        self.assertIn("Fresh code: the check failed (JSONDecodeError", text)

    # the trust of your own clones

    def trust_setup(self, trusted: tuple = ()) -> Path:
        """The throwaway RS.AI gets setup.py and an account; returns the login file, with `trusted` in it."""
        shutil.copy2(ROOT / "setup.py", self.rs / "setup.py")
        write(self.rs, "settings/github-owner.txt", "octo-owner\n")
        login = self.home / ".claude.json"
        projects = {repo.as_posix(): {"hasTrustDialogAccepted": True} for repo in trusted}
        login.write_text(json.dumps({"projects": projects}), encoding="utf-8")
        return login

    def starts(self) -> list:
        """Collects the trust runs a check starts, and waits for each before the folder goes."""
        started, real = [], self.fresh.start_trust

        def start_tracked(me_sync):
            process = real(me_sync)
            started.append(process)
            self.background.append(process)
            return process

        patcher = mock.patch.object(self.fresh, "start_trust", start_tracked)
        patcher.start()
        self.addCleanup(patcher.stop)
        return started

    def test_with_nothing_to_trust_a_check_starts_no_process(self):
        self.trust_setup(trusted=(self.rs, self.app))
        started = self.starts()

        self.assertEqual((self.hook(), started), ("", []))

    @unittest.skipIf(os.name == "nt", "the stand-in gh is a shell script")
    def test_a_clone_is_trusted_by_a_run_no_message_waits_for_and_named_at_the_next_check(self):
        login = self.trust_setup(trusted=(self.rs, self.app))
        own = self.tmp / "dev" / "own"
        git(self.tmp, "init", "-q", str(own))
        git(own, "remote", "add", "origin", "https://github.com/octo-owner/own.git")
        gh, release = self.tmp / "bin" / "gh", self.tmp / "answer"
        gh.parent.mkdir()
        gh.write_text(f"#!/bin/sh\nn=0\nwhile [ ! -f '{release}' ] && [ $n -lt 300 ]; do sleep 0.1; n=$((n+1)); done\n"
                      "echo '{\"owner\": {\"login\": \"octo-owner\"}, \"fork\": false}'\n", encoding="utf-8", newline="\n")
        gh.chmod(0o755)
        os.environ["PATH"] = f"{gh.parent}{os.pathsep}{os.environ['PATH']}"  # setUp puts the environment back
        real_has_origin = self.fresh.Repo.has_origin
        patcher = mock.patch.object(self.fresh.Repo, "has_origin",  # no fetch from github.com in a test
                                    lambda repo: repo.folder != own and real_has_origin(repo))
        patcher.start()
        self.addCleanup(patcher.stop)
        started = self.starts()
        now = time.time()

        first = self.hook(now)
        before = json.loads(login.read_text(encoding="utf-8"))["projects"]
        release.touch()  # only now does gh answer: the check did not wait for it
        wait_for_processes(started)
        second = self.hook(now + 600)

        self.assertEqual(first, "")
        self.assertNotIn(own.as_posix(), before)
        self.assertIn(own.as_posix(), json.loads(login.read_text(encoding="utf-8"))["projects"])
        self.assertIn(f"Trust: {own.as_posix()} is now trusted for Claude Code (first login)", second)
        self.assertEqual(len(started), 1)
        self.assertNotIn("Trust:", self.hook(now + 1200))

    def test_a_trust_check_that_fails_is_said_and_the_repos_are_still_updated(self):
        self.trust_setup()
        write(self.rs, "setup.py", "raise KeyError('broken')\n")
        self.push("app")

        text = self.hook()

        self.assertIn("Trust: could not check the trust of your clones (KeyError: 'broken'). Fix: run `python", text)
        self.assertIn("moved from", text)


if __name__ == "__main__":
    unittest.main()
