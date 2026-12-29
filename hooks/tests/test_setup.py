"""Tests for setup.py: the presence tasks, the Vibe flag, the worktree guard and the trust of an own repo.

`claude` and schtasks are faked and the folders are throwaway, so nothing touches this PC's ~/.claude or ~/.vibe.
An add-on's own setup step and report are switched off here; its tests are in its own folder.
"""

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent.parent
spec = importlib.util.spec_from_file_location("rs_setup", ROOT / "setup.py")
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
TRUST = setup.TRUST


# No test may change this PC's Windows Terminal profiles, or run an add-on's step against this PC's folders.
SAFE = [mock.patch.object(setup, "terminal_settings_files", lambda local_app_data: []),
        mock.patch.object(setup, "extra_setup", lambda: None),
        mock.patch.object(setup, "extra_report", lambda: None)]


def setUpModule():
    for patcher in SAFE:
        patcher.start()


def tearDownModule():
    for patcher in SAFE:
        patcher.stop()


def parse(xml: str) -> ET.Element:
    return ET.fromstring(xml.encode("utf-16"))


class PresenceTaskTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-setup-test-"))
        # A space and an ampersand test the quoting on the command line and in the XML.
        self.marker = (self.tmp / "a & b folder" / "presence").as_posix()
        Path(self.marker).parent.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def task(self, at_pc: bool) -> ET.Element:
        return parse(setup.presence_task_xml("PC\\user", at_pc, self.marker))

    def run_action(self, task: ET.Element) -> None:
        # Task Scheduler hands Arguments to the program as one command line; so does this.
        command = os.path.expandvars(task.find("t:Actions/t:Exec/t:Command", NS).text)
        if command == "pythonw.exe":
            command = sys.executable
        arguments = task.find("t:Actions/t:Exec/t:Arguments", NS).text
        result = subprocess.run(f'"{command}" {arguments}', capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def register(self, returncode: int) -> list:
        """Runs register_presence_tasks with a fake schtasks; returns the XML it was given."""
        given = []

        def fake_run(args, **kwargs):
            given.append(Path(args[args.index("/xml") + 1]).read_text(encoding="utf-16"))
            return subprocess.CompletedProcess(args, returncode, "", "access denied")

        with mock.patch.object(setup.subprocess, "run", fake_run), mock.patch("sys.stdout", new_callable=io.StringIO):
            setup.register_presence_tasks({"env": {setup.PRESENCE_ENV: self.marker}})
        return given

    def test_template_puts_the_presence_file_under_claude_home(self):
        env = setup.load_template()["env"]

        self.assertEqual(env[setup.PRESENCE_ENV], f"{setup.CLAUDE_HOME.as_posix()}/presence")

    def test_template_saves_memory_in_every_chat(self):
        env = setup.load_template()["env"]

        # .NET build helpers end with their build, and Claude Code is asked not to stop the waiter for low memory
        self.assertEqual((env["MSBUILDDISABLENODEREUSE"], env["CLAUDE_CODE_DISABLE_BG_SHELL_PRESSURE_REAP"]), ("1", "1"))

    def test_tasks_fire_on_logon_unlock_and_lock_also_on_battery(self):
        on, off = self.task(True), self.task(False)

        self.assertIsNotNone(on.find("t:Triggers/t:LogonTrigger", NS))
        self.assertEqual([s.text for s in on.findall(".//t:StateChange", NS)], ["SessionUnlock"])
        self.assertEqual([s.text for s in off.findall(".//t:StateChange", NS)], ["SessionLock"])
        for task in (on, off):
            self.assertEqual(task.find("t:Settings/t:DisallowStartIfOnBatteries", NS).text, "false")

    def test_lock_task_needs_no_python(self):
        command = self.task(False).find("t:Actions/t:Exec/t:Command", NS).text

        self.assertNotIn("python", command.lower())

    @unittest.skipUnless(os.name == "nt", "the command line is parsed the Windows way")
    def test_task_actions_create_then_delete_the_marker(self):
        on, off = self.task(True), self.task(False)

        self.run_action(on)
        self.assertTrue(Path(self.marker).exists())
        self.run_action(off)
        self.assertFalse(Path(self.marker).exists())
        self.run_action(off)
        self.assertFalse(Path(self.marker).exists())

    @unittest.skipUnless(os.name == "nt", "the tasks are only registered on Windows")
    def test_register_uses_the_settings_path_and_marks_you_present(self):
        given = self.register(0)

        self.assertEqual(len(given), 2)
        self.assertIn("SessionLock", given[0])
        for xml in given:
            self.assertIn(Path(self.marker).name, xml)
            self.assertIn("a &amp; b folder", xml)
        self.assertTrue(Path(self.marker).exists())

    @unittest.skipUnless(os.name == "nt", "the tasks are only registered on Windows")
    def test_register_stops_with_a_fix_when_schtasks_fails(self):
        with mock.patch("sys.stderr", new_callable=io.StringIO) as error, self.assertRaises(SystemExit):
            self.register(1)

        self.assertIn("run this again", error.getvalue())
        self.assertFalse(Path(self.marker).exists())

    def test_register_does_nothing_without_a_marker_path(self):
        with mock.patch.object(setup.subprocess, "run") as run:
            setup.register_presence_tasks({"env": {setup.PRESENCE_ENV: ""}})

        run.assert_not_called()


class VibeInboxTests(unittest.TestCase):
    """`setup.py --vibe` lets Vibe's file tools use the inbox: only those entries are added to a config.toml of your own."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-setup-inbox-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        patcher = mock.patch.object(setup, "VIBE_HOME", self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = self.tmp / "config.toml"
        self.grant = setup.vibe_inbox_grant()

    def allow(self) -> str:
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            setup.allow_vibe_inbox()
        return out.getvalue()

    def tools(self) -> dict:
        return tomllib.loads(self.config.read_text(encoding="utf-8"))["tools"]

    def test_the_grant_is_the_exact_inbox_file(self):
        self.assertTrue(self.grant.startswith("vibe-path:exact:"), self.grant)
        self.assertTrue(self.grant.endswith("/.rs-ai/inbox.md"), self.grant)

    def test_without_a_config_it_writes_the_three_entries(self):
        self.allow()

        self.assertEqual(self.tools(), {tool: {"allowlist_extra": [self.grant]}
                                        for tool in ("read_file", "write_file", "edit")})

    def test_your_config_keeps_everything_and_a_second_run_changes_nothing(self):
        own = ('theme = "dark"  # mine\r\n\r\n[tools.bash]\r\nallowlist_extra = ["ls"]\r\n\r\n'
               '[tools.read_file]\r\nallowlist_extra = [\r\n    "a",\r\n    "b",\r\n]\r\n\r\n'
               '[tools.edit]\r\npermission = "ask"\r\n\r\n[tools.write_file]\r\nallowlist_extra = []\r\n')
        self.config.write_bytes(own.encode("utf-8"))

        self.allow()
        once = self.config.read_bytes()
        out = self.allow()

        self.assertEqual(self.config.read_bytes(), once)
        self.assertEqual(out, "")
        self.assertIn(b'theme = "dark"  # mine\r\n', once)
        self.assertEqual(once.count(b"\n"), once.count(b"\r\n"))
        self.assertEqual(self.tools(), {"bash": {"allowlist_extra": ["ls"]},
                                        "read_file": {"allowlist_extra": [self.grant, "a", "b"]},
                                        "edit": {"allowlist_extra": [self.grant], "permission": "ask"},
                                        "write_file": {"allowlist_extra": [self.grant]}})
        self.assertEqual([b.read_bytes() for b in self.tmp.glob("config.toml.*.bak")], [own.encode("utf-8")])

    def test_a_form_it_cannot_change_stops_with_the_line_to_add_and_stays_as_it_is(self):
        own = '[tools]\nread_file = { permission = "always" }\n'
        self.config.write_text(own, encoding="utf-8")

        with self.assertRaises(SystemExit), mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.allow()

        self.assertIn(self.grant, err.getvalue())
        self.assertEqual(self.config.read_text(encoding="utf-8"), own)

    def test_the_vibe_flag_adds_the_entries(self):
        with mock.patch.object(setup.shutil, "which", return_value="C:/bin/vibe.exe"), \
                mock.patch.object(setup, "check_tools"), mock.patch.object(setup, "sync_rules"), \
                mock.patch.object(setup, "register_presence_tasks"), mock.patch.object(setup, "silence_terminal_bells"), \
                mock.patch.object(setup, "CLAUDE_HOME", self.tmp / ".claude"), mock.patch.object(setup, "LINKS", {}), \
                mock.patch("sys.argv", ["setup.py", "--vibe"]), mock.patch("sys.stdout", new_callable=io.StringIO):
            setup.main()

        self.assertIn(self.grant, self.tools()["write_file"]["allowlist_extra"])


class VibeFlagTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-setup-vibe-test-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        patcher = mock.patch.object(setup, "VIBE_HOME", self.tmp / ".vibe")
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_main(self, *flags: str) -> mock.Mock:
        with mock.patch.object(setup, "check_tools"), mock.patch.object(setup, "sync_rules") as sync, \
                mock.patch.object(setup, "register_presence_tasks") as self.presence, \
                mock.patch.object(setup, "silence_terminal_bells"), \
                mock.patch.object(setup, "CLAUDE_HOME", self.tmp / ".claude"), mock.patch.object(setup, "LINKS", {}), \
                mock.patch("sys.argv", ["setup.py", *flags]), mock.patch("sys.stdout", new_callable=io.StringIO):
            setup.main()
        return sync

    def test_vibe_flag_makes_the_folder_and_runs_the_sync(self):
        with mock.patch.object(setup.shutil, "which", return_value="C:/bin/vibe.exe"):
            sync = self.run_main("--vibe")
        self.assertTrue(setup.VIBE_HOME.is_dir())
        sync.assert_called_once()

    def test_vibe_flag_without_vibe_installed_stops_and_says_how_to_fix_it(self):
        with mock.patch.object(setup.shutil, "which", return_value=None), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err, self.assertRaises(SystemExit):
            self.run_main("--vibe")
        self.assertIn("`vibe` is not on PATH", err.getvalue())
        self.assertIn("Fix:", err.getvalue())
        self.assertFalse(setup.VIBE_HOME.exists())

    def test_a_vibe_problem_in_the_sync_stops_setup_only_with_the_vibe_flag(self):
        problem = subprocess.CompletedProcess([], 2, stdout="", stderr="~/.vibe/AGENTS.md is not generated. Fix: x")
        with mock.patch.object(setup.subprocess, "run", return_value=problem), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            with mock.patch("sys.argv", ["setup.py"]), mock.patch("sys.stdout", new_callable=io.StringIO):
                setup.sync_rules()  # a plain run goes on, with a warning
            self.assertIn("warning ~/.vibe/AGENTS.md is not generated", err.getvalue())
            with mock.patch("sys.argv", ["setup.py", "--vibe"]), self.assertRaises(SystemExit):
                setup.sync_rules()
        other = subprocess.CompletedProcess([], 1, stdout="", stderr="boom")
        with mock.patch.object(setup.subprocess, "run", return_value=other), mock.patch("sys.argv", ["setup.py"]), \
                mock.patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit):
            setup.sync_rules()

    def test_an_argument_nothing_reads_stops_setup(self):
        setup.check_arguments(["--vibe"])
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err, self.assertRaises(SystemExit):
            setup.check_arguments(["--vibe", "-Vibes"])
        self.assertIn("unknown argument: -Vibes. Fix:", err.getvalue())

    def test_a_plain_run_makes_no_vibe_folder(self):
        self.run_main()
        self.assertFalse(setup.VIBE_HOME.exists())

    def test_the_vibe_hooks_file_is_written_by_the_vibe_flag_and_kept_current_by_a_plain_run(self):
        with mock.patch.object(setup.shutil, "which", return_value="C:/bin/vibe.exe"):
            self.run_main("--vibe")
        path = setup.VIBE_HOME / "hooks.toml"
        self.assertTrue(path.read_text(encoding="utf-8").startswith(setup.VIBE_HOOKS_MARK))
        path.write_text(setup.VIBE_HOOKS_MARK + "# stale\n", encoding="utf-8")
        self.run_main()
        self.assertIn("vibe/pre-tool.py", path.read_text(encoding="utf-8"))

    def test_a_hooks_file_of_your_own_stops_setup_only_after_the_claude_part(self):
        setup.VIBE_HOME.mkdir()
        (setup.VIBE_HOME / "hooks.toml").write_text("# mine\n", encoding="utf-8")
        with mock.patch.object(setup.shutil, "which", return_value="C:/bin/vibe.exe"), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err, self.assertRaises(SystemExit):
            self.run_main("--vibe")
        self.presence.assert_called_once()
        self.assertIn("[[hooks]]", err.getvalue())  # the fix holds the block to paste
        self.assertEqual((setup.VIBE_HOME / "hooks.toml").read_text(encoding="utf-8"), "# mine\n")


class RealVibeHomeGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-setup-real-vibe-guard-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / ".git").write_text("gitdir: x", encoding="utf-8")  # a worktree has a .git file

    def test_a_test_may_not_write_the_real_hooks_toml_from_a_worktree(self):
        err = io.StringIO()
        with mock.patch.object(setup, "VIBE_HOME", Path.home() / ".vibe"), mock.patch.object(setup, "RS", self.tmp), \
                mock.patch.object(setup.Path, "write_text", side_effect=AssertionError("wrote a file")), \
                mock.patch("sys.stderr", err), self.assertRaises(SystemExit):
            setup.write_vibe_hooks()
        self.assertIn("a test is about to write the real", err.getvalue())


class WorktreeGuardTests(unittest.TestCase):
    """setup.py refuses to run from a git worktree, with no opt-out flag."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-setup-guard-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def guard(self, git: str = None) -> tuple:
        """Runs guard_worktree with RS patched to a throwaway checkout; returns (exit code or None, stderr)."""
        rs = self.tmp / "rs"
        rs.mkdir(exist_ok=True)
        if git == "file":
            (rs / ".git").write_text("gitdir: /elsewhere/.git/worktrees/x\n", encoding="utf-8")
        elif git == "dir":
            (rs / ".git").mkdir(exist_ok=True)
        errors = io.StringIO()
        with mock.patch.object(setup, "RS", rs), mock.patch("sys.stderr", errors):
            try:
                setup.guard_worktree()
            except SystemExit as stop:
                return stop.code, errors.getvalue()
        return None, errors.getvalue()

    def test_refuses_a_worktree_with_the_fix_in_the_message(self):
        code, errors = self.guard(git="file")
        self.assertEqual(code, 1)
        self.assertIn("setup.py runs from a worktree", errors)
        self.assertIn("main checkout", errors)

    def test_main_checkout_passes(self):
        self.assertEqual(self.guard(git="dir"), (None, ""))

    def test_folder_copy_without_git_passes(self):
        # A plain copy has no .git at all: not detected, as in_worktree documents.
        self.assertEqual(self.guard(), (None, ""))


class WorktreeEntryPointTests(unittest.TestCase):
    """The guard is wired at setup.py's __main__: a subprocess run from a worktree refuses before anything else."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-setup-entry-test-"))
        self.rs = self.tmp / "rs"
        self.rs.mkdir()
        shutil.copy2(ROOT / "setup.py", self.rs / "setup.py")
        self.home = self.tmp / "home"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_refuses_from_a_worktree_before_any_write(self):
        (self.rs / ".git").write_text("gitdir: /elsewhere/.git/worktrees/x\n", encoding="utf-8")
        env = dict(os.environ, USERPROFILE=str(self.home), HOME=str(self.home))
        result = subprocess.run([sys.executable, "-I", str(self.rs / "setup.py")],
                                capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(result.returncode, 1)
        self.assertIn("setup.py runs from a worktree", result.stderr)
        self.assertIn("main checkout", result.stderr)
        self.assertFalse((self.home / ".claude").exists())  # the guard fires before check_tools and any write


class OwnRepoTrustTests(unittest.TestCase):
    """`trust_own_repo`: only a clone of the set GitHub account that is no fork gets trust. Real git on throwaway repos,
    a faked GitHub answer and stand-in `.claude.json` files."""

    OWN = "https://github.com/octo-owner/Demo.git"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-setup-own-repo-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, onexc=self.force_remove)
        self.parent = self.tmp / "dev"
        self.parent.mkdir()
        self.logins = {"first": self.tmp / "first.json", "other": self.tmp / "other.json"}
        for path in self.logins.values():
            path.write_text(json.dumps({"projects": {}, "other": "kept é"}), encoding="utf-8")
        self.github = {"owner": {"login": "octo-owner"}, "fork": False}
        self.asked = []
        self.owner_file = self.tmp / "github-owner.txt"
        self.owner_file.write_text("octo-owner\n", encoding="utf-8")
        for name, value in (("github_repo", self.github_repo), ("OWNER_FILE", self.owner_file)):
            patcher = mock.patch.object(setup, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def force_remove(function, path, _error):
        os.chmod(path, 0o700)  # git's object files are read only
        function(path)

    def github_repo(self, name):
        self.asked.append(name)
        if isinstance(self.github, Exception):
            raise self.github
        return self.github

    def clone(self, *urls, name="Demo", parent=None) -> Path:
        repo = (parent or self.parent) / name
        subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
        for number, url in enumerate(urls):
            add = ["--add"] if number else []
            subprocess.run(["git", "-C", str(repo), "config", *add, "remote.origin.url", url], check=True)
        return repo

    def trust(self, repo):
        with mock.patch("sys.stdout", new_callable=io.StringIO):
            return setup.trust_own_repo(repo, self.logins, self.parent)

    def trusted_keys(self, login="first") -> list:
        projects = json.loads(self.logins[login].read_text(encoding="utf-8"))["projects"]
        return [key for key, value in projects.items() if value.get(TRUST) is True]

    def assert_refused(self, repo, *reason):
        before = {path: path.read_bytes() for path in self.logins.values()}
        names, why, failed = self.trust(repo)
        self.assertEqual((names, failed), ([], {}))
        self.assertTrue(why)
        for part in reason:
            self.assertIn(part, why)
        self.assertEqual({path: path.read_bytes() for path in self.logins.values()}, before)

    # refusals

    def test_without_an_account_name_no_repo_is_trusted_and_github_is_not_asked(self):
        repo = self.clone(self.OWN)
        for content in (None, "", "  \n", "not a name", "octo/owner", "-octo", ".*", "a" * 40):
            with self.subTest(content=content):
                if content is None:
                    self.owner_file.unlink()
                else:
                    self.owner_file.write_text(content, encoding="utf-8")
                self.assertEqual(setup.github_owner(), "")
                self.assert_refused(repo, "no GitHub account is set", "github-owner.txt")
        self.owner_file.write_bytes("octo-owner".encode("utf-16"))
        self.assert_refused(repo, "no GitHub account is set")
        self.assertEqual(self.asked, [])

    def test_the_account_name_is_read_with_or_without_a_byte_order_mark(self):
        for encoding in ("utf-8", "utf-8-sig"):
            with self.subTest(encoding=encoding):
                self.owner_file.write_text("octo-owner\r\n", encoding=encoding)
                self.assertEqual(setup.github_owner(), "octo-owner")

    def test_another_owner_host_or_form_is_not_trusted_and_github_is_not_asked(self):
        for number, url in enumerate((
                "https://github.com/SomeoneElse/Demo.git",
                "https://github.com/octo-owner2/Demo.git",
                "https://github.com/Xocto-owner/Demo.git",
                "https://github.com/Octo-Owner/Demo.git",
                "https://github.com.evil.example/octo-owner/Demo.git",
                "https://notgithub.com/octo-owner/Demo.git",
                "https://evil.example/github.com/octo-owner/Demo.git",
                "https://github.com@evil.example/octo-owner/Demo.git",
                "https://user@github.com/octo-owner/Demo.git",
                "http://github.com/octo-owner/Demo.git",
                "git@github-alias:octo-owner/Demo.git",
                "git@github.com:SomeoneElse/octo-owner/Demo.git",
                "https://github.com/octo-owner/Demo/../../SomeoneElse/Demo",
                "https://github.com/octo-owner/..",
                "C:/elsewhere/octo-owner/Demo")):
            with self.subTest(url=url):
                self.assert_refused(self.clone(url, name=f"r{number}"), "origin")
        self.assertEqual(self.asked, [])

    def test_no_origin_or_two_origin_urls_are_not_trusted(self):
        self.assert_refused(self.clone(name="none"), "git gives no origin URL")
        self.assert_refused(self.clone(self.OWN, "https://github.com/SomeoneElse/Demo.git", name="two"), "origin")

    def test_a_fork_or_another_owner_on_github_is_not_trusted(self):
        repo = self.clone(self.OWN)
        for answer in ({"owner": {"login": "octo-owner"}, "fork": True}, {"owner": {"login": "SomeoneElse"}, "fork": False},
                       {"owner": {"login": "octo-owner"}}, {"fork": False}, {"owner": None, "fork": False}, []):
            with self.subTest(answer=answer):
                self.github = answer
                self.assert_refused(repo)

    def test_a_fork_state_that_cannot_be_read_is_not_trusted(self):
        repo = self.clone(self.OWN)
        for error in (ValueError("`gh` failed: HTTP 404"), OSError("gh is not installed"), subprocess.TimeoutExpired("gh", 30)):
            with self.subTest(error=error):
                self.github = error
                self.assert_refused(repo, "could not be read", "gh auth status")

    def test_a_folder_that_is_not_a_clone_directly_in_the_parent_is_not_trusted(self):
        nested = self.clone(self.OWN, parent=self.parent / "( ref )")
        outside = self.clone(self.OWN, name="outside", parent=self.tmp)
        worktree = self.parent / "tree"
        worktree.mkdir()
        (worktree / ".git").write_text(f"gitdir: {outside.as_posix()}/.git\n", encoding="utf-8")
        empty = self.parent / "empty"
        (empty / ".git").mkdir(parents=True)
        for repo, reason in ((nested, "directly in"), (outside, "directly in"), (worktree, ".git folder"), (empty, "no origin URL")):
            with self.subTest(repo=repo.name):
                self.assert_refused(repo, reason)

    @unittest.skipUnless(os.name == "nt", "a junction is Windows only")
    def test_a_junction_to_a_clone_elsewhere_is_not_trusted(self):
        outside = self.clone(self.OWN, name="outside", parent=self.tmp)
        link = self.parent / "linked"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True, capture_output=True)
        self.addCleanup(os.rmdir, link)

        self.assert_refused(link, "directly in")

    def test_a_login_file_that_is_not_json_raises_and_is_left_alone(self):
        self.logins["other"].write_text("{", encoding="utf-8")

        with self.assertRaises(ValueError):
            self.trust(self.clone(self.OWN))

        self.assertEqual(self.logins["other"].read_text(encoding="utf-8"), "{")

    # trust

    def test_an_own_clone_is_trusted_for_each_login_and_nothing_in_the_repo_changes(self):
        urls = (self.OWN, "https://github.com/octo-owner/Demo", "git@github.com:octo-owner/Demo.git",
                "ssh://git@github.com/octo-owner/Demo.git")
        for number, url in enumerate(urls):
            with self.subTest(url=url):
                repo = self.clone(url, name=f"r{number}")
                before = {p: p.read_bytes() for p in repo.rglob("*") if p.is_file()}

                result = self.trust(repo)

                key = repo.as_posix()
                self.assertEqual(result, (["first", "other"], "", {}))
                self.assertIn(key, self.trusted_keys("first"))
                self.assertIn(key, self.trusted_keys("other"))
                self.assertEqual({p: p.read_bytes() for p in repo.rglob("*") if p.is_file()}, before)
        self.assertEqual(set(self.asked), {"Demo"})
        self.assertEqual(json.loads(self.logins["first"].read_text(encoding="utf-8"))["other"], "kept é")

    def test_a_refused_entry_in_another_spelling_is_turned_on_too_and_a_second_run_does_nothing(self):
        repo = self.clone(self.OWN)
        other = repo.as_posix().lower()
        self.logins["first"].write_text(json.dumps({"projects": {other: {TRUST: False, "x": 1}}}), encoding="utf-8")
        self.trust(repo)
        self.asked.clear()
        before = self.logins["first"].read_bytes()

        self.assertEqual(self.trust(repo), ([], "", {}))

        self.assertEqual(sorted(self.trusted_keys()), sorted({other, repo.as_posix()}))
        self.assertEqual((self.asked, self.logins["first"].read_bytes()), ([], before))  # trusted already: nothing asked

    def test_a_login_with_no_claude_json_gets_none(self):
        self.logins["other"].unlink()

        names, _why, _failed = self.trust(self.clone(self.OWN))

        self.assertEqual(names, ["first"])
        self.assertFalse(self.logins["other"].exists())

    def test_a_write_that_fails_names_only_the_logins_that_were_saved(self):
        repo = self.clone(self.OWN)
        replace = os.replace

        def locked(source, target):
            if Path(target) == self.logins["other"]:
                raise PermissionError("in use")
            replace(source, target)

        with mock.patch.object(setup.os, "replace", locked):
            names, _why, failed = self.trust(repo)

        self.assertEqual((names, list(failed)), (["first"], ["other"]))
        self.assertEqual(self.trusted_keys("other"), [])


if __name__ == "__main__":
    unittest.main()
