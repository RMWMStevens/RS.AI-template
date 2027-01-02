"""Tests for addons/vm/update_pc.py: a throwaway RS.AI with a local bare origin, and a second clone that pushes to it. Its
setup.py is a stand-in that says what it was asked to do, and ProgramData is a folder of the test. The update runs behind
the terminal profile and keeps what the next one must show in a message file; the foreground part shows it and starts the
update."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import hashlib
import http.server
import io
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

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "hooks" / "tests"))
import amd_fixture  # noqa: E402
from git_fixture import copy_repos, load, remove_tree, turn_off_git_maintenance, wait_for_processes, wait_for_sync  # noqa: E402

turn_off_git_maintenance()
SCRIPTS = ("addons/vm/update_pc.py", "addons/vm/setup-vm.ps1", "addons/vm/vm.ps1", "addons/vm/vm_copy.ps1", "addons/vm/wake.cmd",
           "addons/vm/phones.ps1", "addons/vm/guest-setup.sh", "addons/vm/first-steps.sh", "addons/vm/idle-off.sh",
           "addons/vm/ensure-dotnet.sh", "addons/vm/builder-repos.sh", "addons/vm/guest-phones.sh",
           "hooks/me-sync.py", "hooks/fresh-code.py", "hooks/sync-rules.py", "hooks/check-hardcoded-secrets.py", "scripts/run_tree.py",
           "scripts/main_check.py", "scripts/amd_python.py")
# Stands for setup.py: counts its runs, and fails while ~/setup-fails is there
SETUP = """import importlib.util, sys
from pathlib import Path
with open(Path.home() / "setup-runs", "a") as runs:
    runs.write("run\\n")
if (Path.home() / "setup-fails").is_file():
    print("first line of setup")
    sys.exit("setup: no room")
spec = importlib.util.spec_from_file_location("sync_rules", Path(__file__).parent / "hooks" / "sync-rules.py")
rules = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rules)
rules.mark_setup_done()
print("Done.")
"""


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout.strip()


def write(folder: Path, path: str, text: str) -> None:
    (folder / path).parent.mkdir(parents=True, exist_ok=True)
    (folder / path).write_text(text, encoding="utf-8", newline="\n")


def identity(repo: Path) -> None:
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")


def commit(repo: Path, path: str, text: str) -> str:
    write(repo, path, text)
    git(repo, "add", "-A", "-f")
    git(repo, "commit", "-q", "-m", "Change")
    return git(repo, "rev-parse", "HEAD")


class Unauthorized(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="test"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


class UpdatePcTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """rs (the PC's checkout), its bare origin, and pc, another clone that pushes to it."""
        cls.template = Path(tempfile.mkdtemp(prefix="rs-update-pc-template-"))
        cls.addClassCleanup(remove_tree, cls.template)
        origin, seed = cls.template / "origin.git", cls.template / "pc"
        git(cls.template, "init", "-q", "--bare", "-b", "main", str(origin))
        git(cls.template, "init", "-q", "-b", "main", str(seed))
        identity(seed)
        for script in SCRIPTS:
            (seed / script).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / script, seed / script)
        # As in the real repo: Git for Windows would else write CRLF when it puts a file back
        shutil.copy2(ROOT / ".gitattributes", seed)
        for path, text in (("code.txt", "one\n"), ("other.txt", "one\n"), (".gitignore", "__pycache__/\n*.log\n"),
                           ("me/about.md", "# About me\n"), ("setup.py", SETUP)):
            write(seed, path, text)
        git(seed, "add", "-A")
        git(seed, "commit", "-q", "-m", "Seed")
        git(seed, "remote", "add", "origin", str(origin))
        git(seed, "push", "-q", "-u", "origin", "main")
        git(cls.template, "clone", "-q", str(origin), str(cls.template / "rs"))
        identity(cls.template / "rs")
        (cls.template / "home" / ".claude").mkdir(parents=True)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-update-pc-test-")).resolve()
        self.addCleanup(remove_tree, self.tmp)
        self.background = []  # the fetches the update started and left running
        self.addCleanup(wait_for_processes, self.background)  # before `remove_tree`: cleanups run in reverse order
        copy_repos(self.template, self.tmp)
        self.rs, self.pc, self.home = self.tmp / "rs", self.tmp / "pc", self.tmp / "home"
        env = {k: v for k, v in os.environ.items() if k not in ("RS_STAGE_ITEM", "VIBE_HOME", "CLAUDE_CONFIG_DIR")}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home), ProgramData=str(self.tmp / "programdata"),
                   LOCALAPPDATA=str(self.tmp / "local"), ProgramFiles=str(self.tmp / "programs"),
                   NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.update_pc = load("update_pc_under_test", self.rs / "addons" / "vm" / "update_pc.py")
        self.track_background_fetches()
        self.update_pc.NETWORK_WAIT = 30  # a slow run of these tests is no slow network
        self.setup_ran()
        self.recorded()

    def setup_ran(self):
        """The stamp that a setup run of this checkout leaves."""
        load("sync_rules_under_test", self.rs / "hooks" / "sync-rules.py").mark_setup_done()

    def recorded(self, **options):
        """What setup-vm.ps1 writes after a run with these scripts."""
        files = {name: hashlib.sha256((self.rs / "addons" / "vm" / name).read_bytes()).hexdigest().upper()
                 for name in self.update_pc.RECORDED}
        write(self.tmp, "programdata/rs-vm/last-run.json", json.dumps({"files": files, "options": options or {"Claude": True}}))

    def track_background_fetches(self) -> None:
        """Collects every fetch the update starts (`Repo.start_fetch` in the fresh-code.py that `load` in update_pc.py
        brings in), so the cleanup can wait for the ones it leaves running before the folder goes."""
        real_load = self.update_pc.load

        def load_and_track(name, path):
            module = real_load(name, path)
            if name == "fresh_code":
                real_start_fetch = module.Repo.start_fetch

                def start_fetch_tracked(repo):
                    process = real_start_fetch(repo)
                    self.background.append(process)
                    return process

                module.Repo.start_fetch = start_fetch_tracked
            return module

        patcher = mock.patch.object(self.update_pc, "load", load_and_track)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_update(self) -> tuple:
        """Runs the update behind the profile. Returns (True when a kept message must stay in view, the messages it kept)."""
        self.update_pc.update()
        return self.kept()

    def kept(self) -> tuple:
        """The messages the update kept, as (True when one must stay in view, their text without the times)."""
        path = self.update_pc.MESSAGES
        if not path.is_file():
            return False, ""
        entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        path.unlink()
        return any(entry["waits"] for entry in entries), "".join(f"{entry['text']}\n" for entry in entries)

    def push(self, path: str = "code.txt", text: str = "two\n") -> str:
        sha = commit(self.pc, path, text)
        git(self.pc, "push", "-q", "origin", "main")
        return sha

    def state(self) -> tuple:
        """What a run may not change in a checkout it leaves alone: the commit, the branch, the stashes and every file."""
        files = {path.relative_to(self.rs).as_posix(): path.read_bytes() for path in self.rs.rglob("*")
                 if path.is_file() and not {".git", "__pycache__"} & set(path.relative_to(self.rs).parts)}
        return (git(self.rs, "rev-parse", "HEAD"), git(self.rs, "status", "--porcelain", "--untracked-files=all"),
                git(self.rs, "stash", "list"), files)

    def read(self, path: str) -> str:
        return (self.rs / path).read_text(encoding="utf-8")

    def setup_runs(self) -> int:
        runs = self.home / "setup-runs"
        return len(runs.read_text().splitlines()) if runs.is_file() else 0

    def copied(self) -> bool:
        return (self.home / ".claude" / "rules" / "rs-me" / "about.md").is_file()

    def test_nothing_new_prints_nothing(self):
        self.assertEqual(self.run_update(), (False, ""))
        self.assertEqual((self.setup_runs(), self.copied()), (0, False))

    def test_new_commits_come_in_and_the_rules_are_copied(self):
        sha = self.push("me/about.md", "# About me, new\n")
        self.assertEqual(self.run_update(), (False, ""))
        self.assertEqual(git(self.rs, "rev-parse", "HEAD"), sha)
        self.assertEqual((self.home / ".claude" / "rules" / "rs-me" / "about.md").read_text(encoding="utf-8"),
                         "# About me, new\n")
        self.assertTrue((self.home / ".rs-ai" / "me-sync-fetched").is_file())
        self.assertTrue((self.home / ".rs-ai" / "me-sync-pulled").is_file())

    def test_a_changed_file_and_a_commit_of_this_pc_stay_on_top(self):
        commit(self.rs, "me/mine.md", "mine\n")
        write(self.rs, "other.txt", "changed here\n")
        sha = self.push()
        self.assertEqual(self.run_update(), (False, ""))
        self.assertEqual(git(self.rs, "rev-parse", "HEAD~1"), sha)
        self.assertEqual((self.read("code.txt"), self.read("other.txt"), self.read("me/mine.md")),
                         ("two\n", "changed here\n", "mine\n"))
        self.assertEqual(git(self.rs, "stash", "list"), "")

    def test_a_checkout_that_may_not_move_stays_as_it_was(self):
        def merge():
            git(self.rs, "switch", "-q", "-c", "other")
            commit(self.rs, "other.txt", "theirs\n")
            git(self.rs, "switch", "-q", "main")
            commit(self.rs, "other.txt", "ours\n")
            subprocess.run(["git", "-C", str(self.rs), "merge", "-q", "other"], capture_output=True)

        def rebase():
            git(self.rs, "switch", "-q", "-c", "other")
            commit(self.rs, "other.txt", "theirs\n")
            git(self.rs, "switch", "-q", "main")
            commit(self.rs, "other.txt", "ours\n")
            subprocess.run(["git", "-C", str(self.rs), "rebase", "-q", "other"], capture_output=True)

        states = {
            "other branch": (lambda: git(self.rs, "switch", "-q", "-c", "feature"), "on branch feature, not on main"),
            "detached": (lambda: git(self.rs, "switch", "-q", "--detach"), "on no branch, not on main"),
            "merge": (merge, "a merge is in progress"),
            "rebase": (rebase, "a rebase is in progress"),
            "changed file": (lambda: write(self.rs, "code.txt", "mine\n"), "new commits: code.txt."),
            "staged file": (lambda: (write(self.rs, "code.txt", "mine\n"), git(self.rs, "add", "code.txt")),
                            "new commits: code.txt."),
            "untracked file": (lambda: write(self.rs, "new.txt", "mine\n"), "new commits: new.txt."),
            "ignored file": (lambda: write(self.rs, "new.log", "mine\n"), "new commits: new.log."),
            "locked index": (lambda: write(self.rs, ".git/index.lock", ""), "`git rebase` failed: "),
        }
        fresh_copy = self.tmp / "rs-as-cloned"
        shutil.copytree(self.rs, fresh_copy)
        for path in ("new.txt", "new.log", "code.txt"):
            self.push(path, "theirs\n")
        for state, (make, reason) in states.items():
            with self.subTest(state=state):
                remove_tree(self.rs)
                shutil.copytree(fresh_copy, self.rs)
                self.recorded()
                make()
                before = self.state()
                stay, said = self.run_update()
                self.assertEqual(self.state(), before)
                self.assertTrue(stay)
                self.assertIn("RS.AI on this PC was not updated: ", said)
                self.assertIn(reason, said)

    def test_a_worktree_does_not_move(self):
        git(self.rs, "worktree", "add", "-q", "-b", "side", str(self.tmp / "side"))
        self.push()
        update_pc = load("update_pc_in_worktree", self.tmp / "side" / "addons" / "vm" / "update_pc.py")
        update_pc.update()
        stay, said = self.kept()
        self.assertTrue(stay)
        self.assertIn("is a git worktree", said)
        self.assertEqual((self.tmp / "side" / "code.txt").read_text(encoding="utf-8"), "one\n")
        self.assertEqual(self.setup_runs(), 0)

    def test_new_commits_that_did_not_pass_the_check_of_main_stay_out(self):
        self.push()
        source = self.read("scripts/main_check.py")
        # A folder origin passes by itself: without that, this origin is one that cannot be checked
        write(self.rs, "scripts/main_check.py", source.replace("if self.is_folder(url):", "if False:"))
        before = self.state()
        stay, said = self.run_update()
        self.assertEqual((stay, self.state()), (True, before))
        self.assertIn("origin is not a GitHub repo, so no commit can be checked", said)

    def test_new_commits_in_a_claude_folder_stay_out(self):
        self.push("me/.claude/settings.json", "{}\n")
        before = self.state()
        stay, said = self.run_update()
        self.assertEqual((stay, self.state()), (True, before))
        self.assertIn("change a .claude/ folder (for example me/.claude/settings.json)", said)

    def test_a_conflict_between_commits_is_undone(self):
        commit(self.rs, "code.txt", "mine\n")
        write(self.rs, "other.txt", "changed here\n")
        self.push()
        before = self.state()
        stay, said = self.run_update()
        self.assertEqual((stay, self.state()), (True, before))
        self.assertIn("conflicts with origin/main in code.txt. The rebase was undone", said)
        self.assertFalse((self.rs / ".git" / "rebase-merge").exists())

    def test_setup_runs_when_its_files_changed(self):
        self.push("settings/settings.template.json", "{}\n")
        self.assertEqual(self.run_update(), (False, "RS.AI: ran setup.py, because its setup files changed.\n"))
        self.assertEqual((self.setup_runs(), self.copied()), (1, False))  # setup.py copies the rules itself
        self.assertEqual(self.run_update(), (False, ""))
        self.assertEqual(self.setup_runs(), 1)

    def test_setup_runs_also_when_nothing_was_pulled(self):
        (self.home / ".rs-ai" / "setup-stamp").unlink()
        self.assertIn("ran setup.py", self.run_update()[1])
        self.assertEqual(self.setup_runs(), 1)

    def test_a_setup_that_fails_is_kept_at_each_update(self):
        (self.home / ".rs-ai" / "setup-stamp").unlink()
        write(self.home, "setup-fails", "")
        for run in (1, 2):
            stay, said = self.run_update()
            self.assertTrue(stay)
            self.assertIn("setup.py failed (exit 1)", said)
            self.assertIn("first line of setup", said)
            self.assertIn("setup: no room", said)
            self.assertEqual(self.setup_runs(), run)

    def test_a_git_call_that_fails_is_said_without_the_words_of_the_sync(self):
        (self.rs / ".git" / "index").write_text("broken", encoding="utf-8")
        stay, said = self.run_update()
        self.assertTrue(stay)
        self.assertIn("RS.AI: the update failed: `git ls-files -u -z` failed: ", said)
        self.assertNotIn("Tell the user", said)
        self.assertNotIn("me-sync.py", said)

    def test_a_git_call_that_fails_before_the_vm_is_said_without_the_words_of_the_sync(self):
        (self.rs / ".git" / "index").write_text("broken", encoding="utf-8")
        write(self.rs, "addons/vm/vm.ps1", "changed\n")  # the scripts differ from the last run, so the profile asks git
        asked, said, _ = self.run_main()
        self.assertEqual(asked, ["Press Enter to go on to the VM. "])
        self.assertIn("the administrator command could not be checked: `git ", said)
        self.assertNotIn("Tell the user", said)
        self.assertNotIn("me-sync.py", said)
        self.assertNotIn("Fix:", said)

    def test_the_warnings_of_a_setup_that_ran_are_shown_and_stay(self):
        warns = SETUP.replace('print("Done.")', 'print("Done.")\nprint("Pillow was not installed", file=sys.stderr)')
        commit(self.rs, "setup.py", warns)  # its own change is what makes it run
        stay, said = self.run_update()
        self.assertTrue(stay)
        self.assertEqual(said, "RS.AI: ran setup.py, because its setup files changed.\n"
                               "RS.AI: setup.py warned:\nPillow was not installed\n")

    def test_a_copy_of_the_rules_that_fails_is_said(self):
        write(self.home, ".claude/rules/rs-me", "a file where the folder comes\n")
        self.push()
        stay, said = self.run_update()
        self.assertTrue(stay)
        self.assertIn("the new rules were not copied (exit 1)", said)
        self.assertIn("RS.AI rule sync failed", said)

    def test_with_the_sync_off_nothing_is_pulled(self):
        write(self.rs, "settings/me-sync.off", "")
        self.push()
        self.assertEqual(self.run_update(), (False, ""))
        self.assertEqual(self.read("code.txt"), "one\n")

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

        threading.Thread(target=take, daemon=True).start()

        def close():
            with contextlib.suppress(OSError):
                server.shutdown(socket.SHUT_RDWR)
            server.close()
            for connection in taken:
                connection.close()
            time.sleep(0.5)  # the fetch that was left running ends on the closed connection, before the folder goes

        self.silent_close = close  # a test may close the server early, so a fetch left running fails at once
        self.addCleanup(close)
        return server.getsockname()[1]

    def test_a_fetch_that_hangs_is_left_running(self):
        git(self.rs, "remote", "set-url", "origin", f"http://127.0.0.1:{self.silent_server()}/rs.git")
        self.update_pc.NETWORK_WAIT = 1
        started = time.monotonic()
        stay, said = self.run_update()
        self.assertLess(time.monotonic() - started, 3)
        self.assertTrue(stay)
        self.assertEqual(said, "RS.AI on this PC was not updated: the fetch took over 1 s. It goes on, and the next terminal "
                               "profile uses it.\n")

    def test_a_fetch_that_fails_still_takes_what_was_fetched_before(self):
        sha = self.push()
        git(self.rs, "fetch", "-q", "origin")
        git(self.rs, "remote", "set-url", "origin", str(self.tmp / "home"))  # a folder, so it passes the check of main
        stay, said = self.run_update()
        self.assertTrue(stay)
        self.assertIn("RS.AI on this PC may be old: the fetch failed.", said)
        self.assertEqual(git(self.rs, "rev-parse", "HEAD"), sha)
        self.assertIn("was not updated: the fetch failed.", self.run_update()[1])

    def test_git_never_asks_for_a_sign_in(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Unauthorized)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        marker = self.tmp / "asked.txt"
        askpass = self.tmp / "askpass.sh"
        write(self.tmp, "askpass.sh", f"#!/bin/sh\necho asked > '{marker.as_posix()}'\necho nothing\n")
        askpass.chmod(0o755)
        git(self.rs, "remote", "set-url", "origin", f"http://127.0.0.1:{server.server_port}/rs.git")
        git(self.rs, "config", "credential.helper", "")
        with mock.patch.dict(os.environ, GIT_ASKPASS=str(askpass)):
            self.assertIn("the fetch failed", self.run_update()[1])
        self.assertFalse(marker.exists())

    def test_another_sync_that_holds_the_lock_is_waited_for_a_short_time(self):
        me_sync = load("me_sync_under_test", self.rs / "hooks" / "me-sync.py")
        handle = me_sync.take_lock()
        self.addCleanup(me_sync.release, handle)
        self.push()
        self.update_pc.LOCK_WAIT = 0.2
        started = time.monotonic()
        stay, said = self.run_update()
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual((stay, said), (True, "RS.AI on this PC was not updated: another sync of it is still running.\n"))
        self.assertEqual(self.read("code.txt"), "one\n")

    def test_changed_vm_scripts_print_the_command_with_the_options_of_the_last_run(self):
        self.recorded(Claude=True, DotNet=True, Node=False, Android=True, Name="box", MaxMemoryGB=12,
                      Rebuild=True, Remove=True)
        command = (f"    powershell -ExecutionPolicy Bypass -File \"{self.rs.as_posix()}/addons/vm/setup-vm.ps1\" "
                   "-Name box -Claude -DotNet -Android -MaxMemoryGB 12\n")
        for name in self.update_pc.RECORDED:
            with self.subTest(changed=name):
                git(self.rs, "reset", "-q", "--hard", "origin/main")
                self.assertEqual(self.run_main()[:2], ([], ""))  # nothing to say while the scripts match
                self.push(f"addons/vm/{name}", f"changed {name}\n")
                self.assertEqual(self.run_update(), (False, ""))  # the update behind the profile pulls it in
                for _ in (1, 2):  # each time, until it ran
                    asked, said, started = self.run_main()
                    self.assertEqual(asked, ["Press Enter to go on to the VM. "])
                    self.assertIn("Run this in Windows PowerShell as administrator:", said)
                    self.assertIn(command, said)
                    self.assertTrue(started.called)
                self.recorded(Claude=True, DotNet=True, Node=False, Android=True, Name="box", MaxMemoryGB=12)
                self.assertEqual(self.run_main()[:2], ([], ""))

    def test_a_record_of_an_older_setup_gives_the_command_without_what_is_gone(self):
        record = self.tmp / "programdata" / "rs-vm" / "last-run.json"
        record.write_text('{"files": {"setup-vm.ps1": "AB"}, "options": {"Claude": true, "PhoneIp": "192.168.1.50"}}',
                          encoding="utf-8")
        said = self.run_main()[1]
        self.assertIn("The scripts of the VM changed", said)
        self.assertIn('setup-vm.ps1" -Claude\n', said)

    def test_what_is_wrong_with_a_test_device_is_said(self):
        problem = self.tmp / "local" / "rs-vm" / "phones-problem.txt"
        self.assertEqual(self.run_main()[:2], ([], ""))
        write(self.tmp, "local/rs-vm/phones-problem.txt", "30-12 14:00\nHandset waits for your approval.\n")
        self.assertEqual(self.run_main()[:2],
                         (["Press Enter to go on to the VM. "],
                          "The test devices of the VM, on 30-12 14:00:\nHandset waits for your approval.\n"))
        problem.unlink()
        self.assertEqual(self.run_main()[:2], ([], ""))

    def test_a_test_device_problem_that_cannot_be_read_is_said_and_the_update_starts(self):
        (self.tmp / "local" / "rs-vm" / "phones-problem.txt").mkdir(parents=True)  # a folder, where a file is read
        asked, said, started = self.run_main()
        self.assertEqual(asked, ["Press Enter to go on to the VM. "])
        self.assertIn("RS.AI: the test devices could not be checked (", said)
        self.assertTrue(started.called)

    def test_no_command_for_vm_scripts_that_are_not_merged(self):
        write(self.rs, "addons/vm/vm.ps1", "half written\n")
        self.assertEqual(self.run_main()[:2], ([], ""))  # changed here, so not merged: no command
        git(self.rs, "switch", "-q", "-c", "draft")
        git(self.rs, "commit", "-q", "-am", "Draft")
        self.assertNotIn("administrator", self.run_main()[1])

    def test_a_record_that_is_missing_or_wrong_gives_a_command_that_is_safe(self):
        record = self.tmp / "programdata" / "rs-vm" / "last-run.json"
        record.unlink()
        said = self.run_main()[1]
        self.assertIn("is missing, so no run of setup-vm.ps1 finished here", said)
        self.assertIn('setup-vm.ps1" -Claude\n', said)
        for text in ("not JSON", '{"files": {}}', '{"options": {"StartMemoryGB": "4 & calc"}, "files": {}}',
                     '{"options": {"MaxMemoryGB": "8; calc"}, "files": {}}'):
            with self.subTest(record=text):
                record.write_text(text, encoding="utf-8")
                asked, said, _ = self.run_main()
                self.assertTrue(asked)
                self.assertIn("could not be read", said)
                self.assertNotIn("calc\n", said.split("administrator:")[1])
        record.write_text('{"options": {"Name": "a; calc", "Claude": "yes; calc"}, "files": {}}', encoding="utf-8")
        self.assertNotIn("calc", self.run_main()[1])

    def run_main(self, terminal: bool = True, typed=None, start_error: Exception = None) -> tuple:
        """Runs `main` as a terminal profile does, with the start of the update mocked. Returns (the prompts it showed, what
        it printed, the mocked start)."""
        asked = []

        def answer(prompt):
            asked.append(prompt)
            if typed:
                raise typed

        stdin = mock.Mock(isatty=lambda: terminal)
        out = io.StringIO()
        out.reconfigure = lambda **kwargs: None
        started = mock.Mock(side_effect=start_error)
        with mock.patch.object(sys, "stdin", stdin), mock.patch.object(sys, "stdout", out), \
                mock.patch("builtins.input", answer), mock.patch.object(self.update_pc, "start_update", started):
            self.update_pc.main([])
        return asked, out.getvalue(), started

    def test_a_refusal_shows_at_the_next_profile_once_with_its_time(self):
        git(self.rs, "switch", "-q", "-c", "feature")
        self.update_pc.update()  # the update behind the profile refuses and keeps why
        asked, said, started = self.run_main()
        self.assertEqual(asked, ["Press Enter to go on to the VM. "])
        self.assertRegex(said, r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] RS\.AI on this PC was not updated: "
                               r"it is on branch feature, not on main")
        self.assertTrue(started.called)
        self.assertEqual(self.run_main()[:2], ([], ""))  # each message shows once

    def test_a_setup_that_ran_shows_but_does_not_wait(self):
        (self.home / ".rs-ai" / "setup-stamp").unlink()
        self.update_pc.update()
        asked, said, _ = self.run_main()
        self.assertEqual(asked, [])  # the line that setup.py ran waits for no Enter
        self.assertIn("ran setup.py", said)

    def test_python_tracked_by_amd_software_shows_with_the_command_and_does_not_wait(self):
        amd_fixture.make_amd(self.tmp)
        self.update_pc.update()
        asked, said, _ = self.run_main()
        self.assertEqual(asked, [])
        self.assertIn("AMD Software tracks python.exe", said)
        self.assertIn(f"`python \"{self.rs.as_posix()}/scripts/amd_python.py\" apply`", said)
        amd_fixture.make_amd(self.tmp, known=(amd_fixture.GAME,), found=())  # as apply leaves it
        self.assertEqual(self.run_update(), (False, ""))

    def test_two_updates_before_the_next_profile_show_both(self):
        git(self.rs, "switch", "-q", "-c", "feature")
        self.update_pc.update()
        self.update_pc.update()
        asked, said, _ = self.run_main()
        self.assertEqual(said.count("was not updated: it is on branch feature"), 2)

    def test_a_message_added_while_the_messages_show_is_kept_for_the_next_profile(self):
        """An update that keeps a message while the profile reads must not lose it: keep() waits for the lock and then
        starts a new file, so the message shows at the next profile."""
        path = self.update_pc.MESSAGES
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"time": "2026-12-30 10:00:00", "waits": False, "text": "first"}) + "\n",
                        encoding="utf-8")
        real_read_text = Path.read_text
        once, keepers = [], []

        def read_then_keep(file, *args, **kwargs):
            text = real_read_text(file, *args, **kwargs)
            if not once:  # an update keeps a message while the profile is reading, in a thread: keep() takes the lock
                once.append(True)
                keeper = threading.Thread(target=lambda: self.update_pc.keep([("second", True)]))
                keeper.start()
                keepers.append(keeper)
            return text

        with mock.patch.object(Path, "read_text", read_then_keep):
            asked, said, _ = self.run_main()
        for keeper in keepers:
            keeper.join(5)
        self.assertEqual(asked, [])  # "first" waits for no Enter
        self.assertIn("first", said)
        stay, kept_text = self.kept()
        self.assertTrue(stay)
        self.assertIn("second", kept_text)

    def test_a_line_that_cannot_be_read_hides_no_other_message(self):
        """A line cut off by a PC that turned off during a write shows as it is, once, and the lines around it and every
        later message show too."""
        path = self.update_pc.MESSAGES
        path.parent.mkdir(parents=True, exist_ok=True)
        good = json.dumps({"time": "2026-12-30 10:00:00", "waits": False, "text": "first"})
        path.write_bytes(good.encode() + b'\n{"time": "2026-12-30 10:05:00", "te\xff')
        asked, said, _ = self.run_main()
        self.assertEqual(asked, ["Press Enter to go on to the VM. "])
        self.assertIn("first", said)
        self.assertIn('could not be read: {"time": "2026-12-30 10:05:00", "te', said)
        self.update_pc.keep([("later", True)])
        said = self.run_main()[1]
        self.assertIn("later", said)
        self.assertNotIn("could not be read", said)

    def test_messages_that_cannot_be_removed_show_again(self):
        path = self.update_pc.MESSAGES
        self.update_pc.keep([("kept", False)])
        with mock.patch.object(Path, "unlink", side_effect=PermissionError("in use")):
            asked, said, _ = self.run_main()
        self.assertEqual(asked, ["Press Enter to go on to the VM. "])
        self.assertIn("kept", said)
        self.assertIn("could not be removed (PermissionError: in use), so these messages show again", said)
        self.assertTrue(path.is_file())

    def test_a_keep_that_started_before_the_profile_opened_shows_its_message_too(self):
        """An update that already holds the message file open when the profile opens must not lose its message either:
        keep() and show_messages() take the same lock, so the profile reads only after the keep has flushed and closed the
        file, and both messages are read."""
        path = self.update_pc.MESSAGES
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"time": "2026-12-30 10:00:00", "waits": False, "text": "first"}) + "\n",
                        encoding="utf-8")
        writing, let_go = threading.Event(), threading.Event()
        real_dumps = json.dumps

        def dumps_then_wait(*args, **kwargs):
            if not writing.is_set():  # keep() has the file open and holds the lock; pause it there
                writing.set()
                let_go.wait(5)
            return real_dumps(*args, **kwargs)

        shown = []
        with mock.patch.object(json, "dumps", dumps_then_wait):
            keeper = threading.Thread(target=lambda: self.update_pc.keep([("second", True)]))
            keeper.start()
            self.assertTrue(writing.wait(5))
            opener = threading.Thread(target=lambda: shown.append(self.run_main()))
            opener.start()
            time.sleep(0.3)
            self.assertTrue(opener.is_alive())  # the profile waits for the lock that keep() holds
            let_go.set()
            keeper.join(5)
            opener.join(5)
        asked, said, _ = shown[0]
        self.assertIn("first", said)
        self.assertIn("second", said)  # read after the keep flushed: both messages show in this window
        self.assertEqual(self.kept(), (False, ""))  # nothing is left for the next profile

    def test_a_messages_lock_held_too_long_is_given_up_on_and_the_profile_goes_on(self):
        """A process that holds the messages lock past SHOW_WAIT must not hang the profile before `ssh`: it says the
        messages are in use, waits for Enter, still starts the update, and the messages stay for the next profile."""
        path = self.update_pc.MESSAGES
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"time": "2026-12-30 10:00:00", "waits": True, "text": "kept"}) + "\n",
                        encoding="utf-8")
        holding, let_go = threading.Event(), threading.Event()

        def hold():
            with self.update_pc.messages_locked():
                holding.set()
                let_go.wait(10)

        holder = threading.Thread(target=hold, daemon=True)
        holder.start()
        self.assertTrue(holding.wait(5))
        self.addCleanup(let_go.set)
        self.update_pc.SHOW_WAIT = 0.2
        started = time.monotonic()
        asked, said, started_update = self.run_main()
        self.assertLess(time.monotonic() - started, 3)
        let_go.set()
        holder.join(5)
        self.assertEqual(asked, ["Press Enter to go on to the VM. "])
        self.assertIn("in use by another program; the next terminal profile shows them", said)
        self.assertTrue(started_update.called)  # the update still starts, so the profile goes on to `ssh`
        self.assertIn("kept", self.kept()[1])  # the messages stay for the next profile

    def test_an_error_nobody_expected_shows_at_the_next_profile(self):
        (self.rs / "hooks" / "me-sync.py").write_text("broken(", encoding="utf-8")
        out = io.StringIO()
        out.reconfigure = lambda **kwargs: None
        with mock.patch.object(sys, "stdout", out):
            self.update_pc.main(["--update"])  # the detached program must not crash and lose the message
        asked, said, _ = self.run_main()
        self.assertEqual(asked, ["Press Enter to go on to the VM. "])
        self.assertIn("RS.AI: the update failed (SyntaxError", said)

    def test_the_enter_wait_ends_well_without_a_terminal_or_on_a_key(self):
        git(self.rs, "switch", "-q", "-c", "feature")
        for kwargs, prompts in ((dict(terminal=False), 0), (dict(typed=KeyboardInterrupt), 1), (dict(typed=EOFError), 1)):
            with self.subTest(**kwargs):
                self.update_pc.update()  # keeps the refusal again
                asked, said, _ = self.run_main(**kwargs)
                self.assertIn("was not updated", said)
                self.assertEqual(len(asked), prompts)

    def test_a_check_that_hangs_is_given_up_on_and_the_update_still_starts(self):
        write(self.rs, "addons/vm/vm.ps1", "# changed\n")  # the scripts differ from the last run, so git is asked
        self.update_pc.SHOW_WAIT = 0.2
        let_go = threading.Event()
        self.addCleanup(let_go.set)
        started_at = time.monotonic()
        with mock.patch.object(self.update_pc, "unmerged", side_effect=lambda: let_go.wait(30)):  # a git that hangs
            _, said, started = self.run_main()
        self.assertLess(time.monotonic() - started_at, 3)
        self.assertIn("the administrator command could not be checked (TimeoutError: no answer in 0.2 s)", said)
        self.assertTrue(started.called)

    @unittest.skipIf(os.name == "nt", "a script cannot stand in for git.exe")
    def test_a_git_that_hangs_is_ended_and_the_update_still_starts(self):
        write(self.rs, "addons/vm/vm.ps1", "# changed\n")
        pid_file = self.tmp / "pid"
        write(self.tmp, "slow/git", f'#!/bin/sh\necho $$ > "{pid_file}"\nexec sleep 30\n')
        (self.tmp / "slow" / "git").chmod(0o755)
        started_at = time.monotonic()
        with mock.patch.dict(os.environ, PATH=f"{self.tmp / 'slow'}{os.pathsep}{os.environ['PATH']}"):
            _, said, started = self.run_main()
        self.assertLess(time.monotonic() - started_at, 10)
        self.assertIn("the administrator command could not be checked: `git branch` took longer than 2 s", said)
        self.assertLess(2 * self.update_pc.GIT_WAIT, self.update_pc.SHOW_WAIT)  # also a hung second call is ended first
        self.assertTrue(started.called)
        with self.assertRaises(ProcessLookupError):  # nothing of it is left to run next to the update
            os.kill(int(pid_file.read_text(encoding="utf-8")), 0)

    def test_no_wait_tells_by_the_exit_code_whether_there_is_something_to_read(self):
        for stay, code in ((True, 3), (False, 0)):
            with self.subTest(stay=stay), mock.patch.object(self.update_pc, "foreground", return_value=stay), \
                    mock.patch("builtins.input", side_effect=AssertionError("waited")), \
                    mock.patch.object(self.update_pc.sys.stdout, "reconfigure", create=True):
                with self.assertRaises(SystemExit) as ended:
                    self.update_pc.main(["--no-wait"])

                self.assertEqual(ended.exception.code, code)

    def test_an_update_that_cannot_be_started_is_said_and_waits(self):
        asked, said, started = self.run_main(start_error=OSError("no room for a process"))
        self.assertEqual(asked, ["Press Enter to go on to the VM. "])
        self.assertIn("RS.AI: the update could not be started (OSError: no room for a process)", said)
        self.assertTrue(started.called)

    def test_an_update_that_cannot_keep_its_message_still_ends_well(self):
        (self.rs / "hooks" / "me-sync.py").write_text("broken(", encoding="utf-8")
        self.update_pc.MESSAGES.mkdir(parents=True)  # a folder where the file belongs: keeping a message fails
        self.addCleanup(self.update_pc.MESSAGES.rmdir)
        self.update_pc.run_update()

    def test_a_line_that_cannot_be_parsed_is_said_and_waits(self):
        path = self.update_pc.MESSAGES
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not JSON\n", encoding="utf-8")
        asked, said, started = self.run_main()
        self.assertEqual(asked, ["Press Enter to go on to the VM. "])
        self.assertIn("could not be read", said)
        self.assertTrue(started.called)  # the update still starts, and the profile still goes on to the VM

    def test_a_message_file_or_lock_the_system_cannot_open_is_named_and_the_update_starts(self):
        for path, said_of_it in ((self.update_pc.MESSAGES, "the messages in {} could not be read"),
                                 (self.update_pc.MESSAGES_LOCK, "the messages lock {} could not be used")):
            with self.subTest(path=path.name):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.unlink(missing_ok=True)
                path.mkdir()  # a folder where the file belongs: opening it fails
                self.addCleanup(path.rmdir)
                asked, said, started = self.run_main()
                self.assertEqual(asked, ["Press Enter to go on to the VM. "])
                self.assertIn(said_of_it.format(path.as_posix()), said)
                self.assertTrue(started.called)

    def test_the_foreground_part_ends_at_once_with_the_lock_held_and_a_server_that_never_answers(self):
        """The real script, as the profile runs it: with the sync lock held and a server that never answers, the foreground
        part still ends in under 3 s. The update it starts behind it is waited for before the folder goes."""
        me_sync = load("me_sync_under_test", self.rs / "hooks" / "me-sync.py")
        handle = me_sync.take_lock()
        git(self.rs, "remote", "set-url", "origin", f"http://127.0.0.1:{self.silent_server()}/rs.git")
        started = time.monotonic()
        try:
            done = subprocess.run([sys.executable, "-I", str(self.rs / "addons" / "vm" / "update_pc.py")],
                                  capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=15)
            elapsed = time.monotonic() - started
        finally:
            self.silent_close()  # the fetch of the update behind fails at once now, not after its 60 s
            me_sync.release(handle)
            wait_for_sync(self.home)  # the update behind the profile has ended before the folder goes
        self.assertLess(elapsed, 3)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))

    def test_the_foreground_part_starts_no_git_program_while_the_scripts_are_unchanged(self):
        with mock.patch.object(self.update_pc, "unmerged", side_effect=AssertionError("git before ssh")) as unmerged:
            asked, said, _ = self.run_main()
        self.assertEqual((asked, said), ([], ""))
        unmerged.assert_not_called()

    def test_run_as_the_profile_runs_it(self):
        sha = self.push()
        done = subprocess.run([sys.executable, "-I", str(self.rs / "addons" / "vm" / "update_pc.py")], capture_output=True,
                              text=True, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        until = time.monotonic() + 60
        while time.monotonic() < until and git(self.rs, "rev-parse", "HEAD") != sha:
            time.sleep(0.2)
        self.assertEqual(git(self.rs, "rev-parse", "HEAD"), sha)  # the update behind went on without the foreground part
        self.assertEqual(self.read("code.txt"), "two\n")
        wait_for_sync(self.home)  # the update goes on after the pull (the rules copy, the messages): wait until it has let go


if __name__ == "__main__":
    unittest.main()
