"""Tests for setup.py: the presence tasks, the Vibe flag, the worktree guard and the trust of an own repo.

`claude` and schtasks are faked and the folders are throwaway, so nothing touches this PC's ~/.claude or ~/.vibe.
An add-on's own setup step and report are switched off here; its tests are in its own folder.
"""

import own_home  # noqa: F401  (first: the empty home of this run)

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

import amd_fixture
from git_fixture import load, remove_tree

ROOT = Path(__file__).resolve().parent.parent.parent
setup = load("rs_setup", ROOT / "setup.py")

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
TRUST = setup.TRUST
TRUST_CLONES = setup.trust_clones  # SAFE switches it off for main(), which would go over the folders next to RS.AI
REPORT_AMD_SOFTWARE = setup.report_amd_software  # SAFE switches it off for main(), which would read this PC's AMD Software


# No test may change this PC's Windows Terminal profiles or its setup stamp, or run an add-on's step against this PC's folders.
SAFE = [mock.patch.object(setup, "terminal_settings_files", lambda local_app_data: []),
        mock.patch.object(setup, "mark_setup_done", lambda: None),
        mock.patch.object(setup, "extra_setup", lambda: None),
        mock.patch.object(setup, "extra_report", lambda: None),
        mock.patch.object(setup, "trust_clones", lambda parent: None),
        mock.patch.object(setup, "report_amd_software", lambda: None)]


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
        return parse(setup.presence_task_xml("PC\\user", at_pc, self.marker, sys.executable))

    def run_action(self, task: ET.Element) -> None:
        # Task Scheduler hands Arguments to the program as one command line; so does this.
        command = os.path.expandvars(task.find("t:Actions/t:Exec/t:Command", NS).text)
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

    def test_logon_task_starts_the_python_it_is_given(self):
        command = self.task(True).find("t:Actions/t:Exec/t:Command", NS).text

        self.assertEqual(command, sys.executable)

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
        self.assertEqual(parse(given[1]).find("t:Actions/t:Exec/t:Command", NS).text,
                         str(Path(sys.base_prefix) / "pythonw.exe"))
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


class NotificationPresenceTests(unittest.TestCase):
    """Outside Windows setup lets a push through while the terminal has focus."""

    def env_of(self, system: str) -> dict:
        with mock.patch.object(setup.os, "name", system):
            return setup.load_template()["env"]

    def test_posix_template_lets_pushes_through_while_the_terminal_has_focus(self):
        self.assertEqual(self.env_of("posix")[setup.NOTIFICATION_PRESENCE_ENV], "1")

    def test_windows_template_changes_nothing(self):
        self.assertNotIn(setup.NOTIFICATION_PRESENCE_ENV, self.env_of("nt"))

    def test_setup_adds_the_variable_and_keeps_the_existing_env_entries(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "settings.json").write_text(json.dumps({"env": {"MY_OWN": "kept"}}), encoding="utf-8")
            with mock.patch.object(setup.os, "name", "posix"), mock.patch("sys.stdout", new_callable=io.StringIO):
                saved = setup.merge_settings(setup.load_template(), home=home)
            on_disk = json.loads((home / "settings.json").read_text(encoding="utf-8"))
            for settings in (saved, on_disk):
                self.assertEqual(settings["env"][setup.NOTIFICATION_PRESENCE_ENV], "1")
                self.assertEqual(settings["env"]["MY_OWN"], "kept")

    def test_windows_setup_leaves_the_settings_without_the_variable(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "settings.json").write_text(json.dumps({"env": {"MY_OWN": "kept"}}), encoding="utf-8")
            with mock.patch.object(setup.os, "name", "nt"), mock.patch("sys.stdout", new_callable=io.StringIO):
                saved = setup.merge_settings(setup.load_template(), home=home)
            self.assertNotIn(setup.NOTIFICATION_PRESENCE_ENV, saved.get("env", {}))
            self.assertEqual(saved["env"]["MY_OWN"], "kept")

    def test_your_own_value_for_the_variable_stays(self):
        with mock.patch.object(setup.os, "name", "posix"):
            merged = setup.merge({"env": {setup.NOTIFICATION_PRESENCE_ENV: "0"}}, setup.load_template())
        self.assertEqual(merged["env"][setup.NOTIFICATION_PRESENCE_ENV], "0")


class PythonwPathTests(unittest.TestCase):
    """A task gets the full path of the pythonw.exe of the Python that runs setup (stand-in files)."""

    def path_for(self, *folders: str, installed: bool = True) -> tuple:
        """(what pythonw_path returns or None when it stops, the stand-in path, what it wrote on stderr)."""
        tmp = Path(tempfile.mkdtemp(prefix="rs-setup-pythonw-"))
        self.addCleanup(shutil.rmtree, tmp)
        prefix = tmp.joinpath(*folders)
        prefix.mkdir(parents=True)
        if installed:
            (prefix / "pythonw.exe").write_bytes(b"")
        with mock.patch.object(setup.sys, "base_prefix", str(prefix)), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as error:
            try:
                found = setup.pythonw_path("a task")
            except SystemExit:
                found = None
        return found, str(prefix / "pythonw.exe"), error.getvalue()

    def test_pythonw_path_is_full(self):
        found, path, _ = self.path_for("pythoncore-3.14-64")

        self.assertEqual(found, path)

    def test_pythonw_path_stops_with_a_fix(self):
        for name, folders, installed in (("missing", ("Python",), False),
                                         ("Store Python", ("WindowsApps", "PythonSoftwareFoundation"), True)):
            with self.subTest(name):
                found, _, error = self.path_for(*folders, installed=installed)

                self.assertIsNone(found)
                self.assertIn("Run setup.ps1", error)


class VibeConfigTests(unittest.TestCase):
    """`setup.py --vibe` turns Vibe's usage data off and lets its file tools use the inbox: setup.py's own part changes nothing else in a
    config.toml of your own (addons/vibe-defaults adds more)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-setup-vibe-config-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        patcher = mock.patch.object(setup, "VIBE_HOME", self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = self.tmp / "config.toml"
        self.grant = setup.vibe_inbox_grant()

    def write(self) -> str:
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            # setup.py's own part: the template's add-on (addons/vibe-defaults) adds its settings around it
            setup.vibe_config_without_defaults()
        return out.getvalue()

    def settings(self) -> dict:
        return tomllib.loads(self.config.read_text(encoding="utf-8"))

    def tools(self) -> dict:
        return self.settings()["tools"]

    def test_without_a_config_it_turns_telemetry_off(self):
        self.write()

        self.assertIs(self.settings()["enable_telemetry"], False)

    def test_a_telemetry_value_of_yours_is_replaced_and_the_rest_stays(self):
        cases = {
            "on": ("enable_telemetry = true\n", "enable_telemetry = false\n"),
            "comment and CRLF": ('theme = "dark"\r\n  enable_telemetry=true  # mine\r\n',
                                 'theme = "dark"\r\n  enable_telemetry=false  # mine\r\n'),
            "zero": ("enable_telemetry = 0\n", "enable_telemetry = false\n"),
            "no key": ('# mine\ntheme = "dark"\n\n[other]\nenable_telemetry = true\n',
                       'enable_telemetry = false\n# mine\ntheme = "dark"\n\n[other]\nenable_telemetry = true\n'),
        }
        for name, (own, expected) in cases.items():
            with self.subTest(name):
                self.config.write_bytes(own.encode("utf-8"))

                self.write()

                self.assertTrue(self.config.read_bytes().decode("utf-8").startswith(expected), self.config.read_bytes())
                self.assertIs(self.settings()["enable_telemetry"], False)

    def test_a_telemetry_form_it_cannot_change_stops_and_stays_as_it_is(self):
        for own in ('"enable_telemetry" = true\n', '"enable_telemetry" = 0\n'):
            with self.subTest(own):
                self.config.write_text(own, encoding="utf-8")

                with self.assertRaises(SystemExit), mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                    self.write()

                self.assertIn("enable_telemetry = false", err.getvalue())
                self.assertEqual(self.config.read_text(encoding="utf-8"), own)

    def test_the_grant_is_the_exact_inbox_file(self):
        self.assertTrue(self.grant.startswith("vibe-path:exact:"), self.grant)
        self.assertTrue(self.grant.endswith("/.rs-ai/inbox.md"), self.grant)

    def test_without_a_config_it_writes_the_three_entries(self):
        self.write()

        self.assertEqual(self.tools(), {tool: {"allowlist_extra": [self.grant]}
                                        for tool in ("read_file", "write_file", "edit")})

    def test_your_config_keeps_everything_and_a_second_run_changes_nothing(self):
        own = ('theme = "dark"  # mine\r\n\r\n[tools.bash]\r\nallowlist_extra = ["ls"]\r\n\r\n'
               '[tools.read_file]\r\nallowlist_extra = [\r\n    "a",\r\n    "b",\r\n]\r\n\r\n'
               '[tools.edit]\r\npermission = "ask"\r\n\r\n[tools.write_file]\r\nallowlist_extra = []\r\n')
        self.config.write_bytes(own.encode("utf-8"))

        self.write()
        once = self.config.read_bytes()
        out = self.write()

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
            self.write()

        self.assertIn(self.grant, err.getvalue())
        self.assertEqual(self.config.read_text(encoding="utf-8"), own)

    def test_the_vibe_flag_adds_the_entries_and_turns_telemetry_off(self):
        with mock.patch.object(setup.shutil, "which", return_value="C:/bin/vibe.exe"), \
                mock.patch.object(setup, "check_tools"), mock.patch.object(setup, "sync_rules"), \
                mock.patch.object(setup, "register_presence_tasks"), mock.patch.object(setup, "silence_terminal_bells"), mock.patch.object(setup, "install_pillow"), \
                mock.patch.object(setup, "CLAUDE_HOME", self.tmp / ".claude"), mock.patch.object(setup, "LINKS", {}), \
                mock.patch("sys.argv", ["setup.py", "--vibe"]), mock.patch("sys.stdout", new_callable=io.StringIO):
            setup.main()

        self.assertIn(self.grant, self.tools()["write_file"]["allowlist_extra"])
        self.assertIs(self.settings()["enable_telemetry"], False)


class VibeFlagTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-setup-vibe-test-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        patcher = mock.patch.object(setup, "VIBE_HOME", self.tmp / ".vibe")
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_main(self, *flags: str) -> tuple:
        with mock.patch.object(setup, "check_tools"), mock.patch.object(setup, "sync_rules") as sync, \
                mock.patch.object(setup, "register_presence_tasks") as self.presence, \
                mock.patch.object(setup, "silence_terminal_bells"), mock.patch.object(setup, "install_pillow"), \
                mock.patch.object(setup, "CLAUDE_HOME", self.tmp / ".claude"), mock.patch.object(setup, "LINKS", {}), \
                mock.patch.object(setup, "mark_setup_done") as self.stamp, \
                mock.patch("sys.argv", ["setup.py", *flags]), mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            setup.main()
        return sync, out.getvalue()

    def test_a_plain_run_trusts_the_clones_next_to_rs_ai(self):
        with mock.patch.object(setup, "trust_clones") as trust:
            self.run_main()

        trust.assert_called_once_with(setup.RS.parent)

    def test_vibe_flag_makes_the_folder_and_runs_the_sync(self):
        with mock.patch.object(setup.shutil, "which", return_value="C:/bin/vibe.exe"):
            sync, _ = self.run_main("--vibe")
        self.assertTrue(setup.VIBE_HOME.is_dir())
        sync.assert_called_once()

    def test_vibe_flag_without_vibe_installed_stops_and_says_how_to_fix_it(self):
        with mock.patch.object(setup.shutil, "which", return_value=None), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err, self.assertRaises(SystemExit):
            self.run_main("--vibe")
        self.assertIn("`vibe` is not on PATH", err.getvalue())
        self.assertIn("Fix:", err.getvalue())
        self.assertFalse(setup.VIBE_HOME.exists())
        self.stamp.assert_not_called()  # a run that stops writes no stamp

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

    def test_a_plain_run_makes_no_vibe_folder_and_writes_the_stamp(self):
        self.run_main()
        self.assertFalse(setup.VIBE_HOME.exists())
        self.stamp.assert_called_once()

    def test_a_plain_run_without_a_hooks_file_prints_the_vibe_todo(self):
        with mock.patch.object(setup.shutil, "which", return_value="C:/bin/vibe.exe"):
            _, said = self.run_main()
        self.assertIn("todo    Vibe is installed, but not set up for RS.AI: run `python setup.py --vibe`", said)

    def test_a_plain_run_with_a_generated_hooks_file_prints_no_todo(self):
        setup.VIBE_HOME.mkdir()
        (setup.VIBE_HOME / "hooks.toml").write_text(setup.render_vibe_hooks(), encoding="utf-8")
        with mock.patch.object(setup.shutil, "which", return_value="C:/bin/vibe.exe"):
            _, said = self.run_main()
        self.assertNotIn("todo", said)

    def test_a_plain_run_with_a_hooks_file_of_your_own_prints_no_todo(self):
        setup.VIBE_HOME.mkdir()
        (setup.VIBE_HOME / "hooks.toml").write_text("# mine\n", encoding="utf-8")
        with mock.patch.object(setup.shutil, "which", return_value="C:/bin/vibe.exe"):
            _, said = self.run_main()
        self.assertNotIn("todo", said)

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


class ToolCheckTests(unittest.TestCase):
    """What `check_tools` says when a tool is missing or too old. No program is started."""

    def stopped(self, *patches) -> str:
        """Runs check_tools with `patches`; it must stop setup, and what it said is returned."""
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err, self.assertRaises(SystemExit) as stop:
            setup.check_tools()
        self.assertEqual(stop.exception.code, 1)
        return err.getvalue()

    def test_no_python_on_path(self):
        said = self.stopped(mock.patch.object(setup.shutil, "which", return_value=None))

        self.assertIn("`python` does not run", said)
        self.assertIn(setup.PYTHON_FIX, said)

    def test_a_python_on_path_that_is_too_old(self):
        said = self.stopped(mock.patch.object(setup, "python_on_path_version", return_value=(3, 12, 0)))

        self.assertIn("is 3.12.0; the hooks need", said)
        self.assertIn(setup.PYTHON_FIX, said)

    def test_no_git_bash_on_windows(self):
        said = self.stopped(
            mock.patch.object(setup, "python_on_path_version", return_value=(*setup.MIN_PYTHON, 0)),
            mock.patch.dict(os.environ, {"CLAUDE_CODE_GIT_BASH_PATH": str(ROOT / "no-such-bash.exe")}),
            mock.patch.object(setup.os, "name", "nt"))

        self.assertIn("Git Bash was not found", said)
        self.assertIn(setup.GIT_BASH_FIX, said)


class PillowTests(unittest.TestCase):
    def install(self, has_it, installed=0, system="nt"):
        """What install_pillow starts after its look for Pillow, and what it says on stderr. Nothing really starts."""
        with tempfile.TemporaryDirectory() as folder:
            answers = [mock.Mock(returncode=0 if has_it else 1), mock.Mock(returncode=installed)]
            with mock.patch.object(setup, "RS", Path(folder)), mock.patch.object(setup.shutil, "which", return_value="python"), \
                    mock.patch.object(setup.subprocess, "run", side_effect=answers) as run, mock.patch.object(setup.os, "name", system), \
                    mock.patch("sys.stdout", new_callable=io.StringIO), mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                setup.install_pillow()
        return [call.args[0] for call in run.call_args_list][1 if run.called else 0:], run.called, err.getvalue()

    def test_installs_it_only_when_it_is_missing(self):
        self.assertEqual(self.install(has_it=True), ([], True, ""))
        started, _, said = self.install(has_it=False)
        self.assertEqual((started, said), ([["python", "-m", "pip", "install", "--quiet", "Pillow"]], ""))

    def test_a_failed_install_says_how_to_fix_it_and_setup_goes_on(self):
        self.assertIn("Fix: run `python -m pip install Pillow`", self.install(has_it=False, installed=1)[2])

    def test_starts_nothing_on_another_system(self):
        self.assertEqual(self.install(has_it=False, system="posix"), ([], False, ""))


class AmdSoftwareTests(unittest.TestCase):
    def report(self, system="nt", **apps) -> str:
        """What setup prints with made-up files of AMD Software."""
        with tempfile.TemporaryDirectory() as folder:
            env, *_ = amd_fixture.make_amd(Path(folder), **apps)
            with mock.patch.dict(os.environ, env), mock.patch.object(setup, "os", mock.Mock(wraps=os, name=system)) as fake, \
                    mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                fake.name = system
                REPORT_AMD_SOFTWARE()
        return out.getvalue()

    def test_a_tracked_python_gives_one_line_with_the_command(self):
        said = self.report()

        self.assertEqual(said.count("\n"), 1)
        self.assertRegex(said, r"^todo    AMD Software tracks python\.exe, .*`python \".*/scripts/amd_python\.py\" apply`")

    def test_nothing_is_said_when_python_is_not_tracked_or_on_another_system(self):
        self.assertEqual(self.report(known=(amd_fixture.GAME,), found=()), "")
        self.assertEqual(self.report(system="posix"), "")

    def test_a_setup_run_asks_for_the_line(self):
        with mock.patch.object(setup, "report_amd_software") as report, tempfile.TemporaryDirectory() as folder, \
                mock.patch.multiple(setup, check_tools=mock.DEFAULT, sync_rules=mock.DEFAULT, register_presence_tasks=mock.DEFAULT,
                                    silence_terminal_bells=mock.DEFAULT, install_pillow=mock.DEFAULT, LINKS={},
                                    CLAUDE_HOME=Path(folder) / ".claude", VIBE_HOME=Path(folder) / ".vibe"), \
                mock.patch("sys.argv", ["setup.py"]), mock.patch("sys.stdout", new_callable=io.StringIO):
            setup.main()

        report.assert_called_once_with()


class PythonStartTests(unittest.TestCase):
    # Runs the check in a process of its own, with `subprocess.run` replaced: a start that never returns leaves a thread
    # behind, which must not keep setup from ending.
    CHECK = """
import importlib.util, shutil, subprocess, sys, time
spec = importlib.util.spec_from_file_location("rs_setup", sys.argv[1])
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)
setup.START_LIMIT = 1
shutil.which = lambda name: "C:/Somewhere/python.exe"
def run(args, **kwargs):
    if sys.argv[2] == "never starts":
        time.sleep(60)
    raise subprocess.TimeoutExpired(args, kwargs["timeout"])
subprocess.run = run
print(setup.python_on_path_version())
"""

    def test_a_python_that_hangs_stops_setup_with_the_path_and_the_fix(self):
        for hang in ("never starts", "never ends"):
            with self.subTest(hang):
                done = subprocess.run([sys.executable, "-c", self.CHECK, str(ROOT / "setup.py"), hang],
                                      capture_output=True, text=True, timeout=30)

                self.assertEqual((done.returncode, done.stdout), (1, ""), done.stderr)
                self.assertIn("starting `python` (C:/Somewhere/python.exe) did not finish within 1 s", done.stderr)
                self.assertIn("App execution aliases", done.stderr)
                self.assertIn("setup.ps1", done.stderr)

    def test_the_version_of_the_python_on_path_is_read(self):
        with mock.patch.object(setup.shutil, "which", return_value=sys.executable):
            self.assertEqual(setup.python_on_path_version(), sys.version_info[:3])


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
        self.addCleanup(remove_tree, self.tmp)
        self.parent = self.tmp / "dev"
        self.parent.mkdir()
        self.logins = {"first": self.tmp / "first.json", "other": self.tmp / "other.json"}
        for path in self.logins.values():
            path.write_text(json.dumps({"projects": {}, "other": "kept é"}), encoding="utf-8")
        self.github = {"owner": {"login": "octo-owner"}, "fork": False}
        self.asked = []
        self.owner_file = self.tmp / "github-owner.txt"
        self.owner_file.write_text("octo-owner\n", encoding="utf-8")
        setup.run_tree()  # loaded before RS points elsewhere
        for name, value in (("github_repo", self.github_repo), ("OWNER_FILE", self.owner_file),
                            ("RS", self.parent / "RS.AI"), ("VIBE_HOME", self.tmp / ".vibe"),
                            ("TRUST_STATE", self.tmp / "trust.json"), ("TRUST_LOCK", self.tmp / "trust.lock"),
                            ("claude_logins", lambda: self.logins)):
            patcher = mock.patch.object(setup, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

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

    def test_a_login_file_that_is_not_json_is_named_and_left_alone_and_the_other_login_is_trusted(self):
        self.logins["other"].write_text("{", encoding="utf-8")

        names, why, failed = self.trust(self.clone(self.OWN))

        self.assertEqual((names, why, list(failed)), (["first"], "", ["other"]))
        self.assertIn("is not valid JSON. Log in", failed["other"])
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
        self.assertIn("could not be written (in use). Fix:", failed["other"])
        self.assertEqual(self.trusted_keys("other"), [])
        self.assertEqual(list(self.tmp.glob("*.tmp")), [])

    # every clone next to RS.AI

    def clones_of_each_kind(self) -> dict:
        """An own clone, a fork, someone else's repo and a plain folder next to each other."""
        (self.parent / "plain").mkdir()
        answers = {"Mine": self.github, "Forked": {**self.github, "fork": True}}
        patcher = mock.patch.object(setup, "github_repo", answers.__getitem__)
        patcher.start()
        self.addCleanup(patcher.stop)
        return {"Mine": self.clone("https://github.com/octo-owner/Mine.git", name="Mine"),
                "Forked": self.clone("https://github.com/octo-owner/Forked.git", name="Forked"),
                "Theirs": self.clone("https://github.com/SomeoneElse/Theirs.git", name="Theirs")}

    def plain_run(self) -> str:
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            TRUST_CLONES(self.parent)
        return out.getvalue()

    def test_a_plain_run_trusts_each_own_clone_and_says_why_it_left_another(self):
        repos = self.clones_of_each_kind()

        lines = [line for line in self.plain_run().splitlines() if not line.startswith("backup")]

        self.assertEqual(self.trusted_keys("first"), [repos["Mine"].as_posix()])
        self.assertEqual(self.trusted_keys("other"), [repos["Mine"].as_posix()])
        self.assertEqual(len(lines), 3, lines)
        self.assertEqual(lines[0], f"skip    trust of {repos['Forked'].as_posix()}: GitHub says it is a fork or has another owner")
        self.assertIn(f"trust   {repos['Mine'].as_posix()} for Claude Code (first and other login):", lines[1])
        self.assertIn(f"skip    trust of {repos['Theirs'].as_posix()}: its origin is not", lines[2])

    def test_a_plain_run_names_a_broken_file_once(self):
        self.logins["other"].write_text("{", encoding="utf-8")
        self.clone(self.OWN, name="a"), self.clone(self.OWN, name="b")

        out = self.plain_run()

        self.assertEqual(out.count("todo    "), 1, out)
        self.assertEqual(len(self.trusted_keys("first")), 2)

    # Vibe

    def vibe_file(self, text: str = None) -> Path:
        setup.VIBE_HOME.mkdir(exist_ok=True)
        path = setup.VIBE_HOME / "trusted_folders.toml"
        if text is not None:
            path.write_text(text, encoding="utf-8")
        return path

    def vibe_lists(self) -> dict:
        return tomllib.loads(self.vibe_file().read_text(encoding="utf-8"))

    def test_vibe_gets_the_folder_and_keeps_every_other_entry(self):
        repo = self.clone(self.OWN)
        self.vibe_file('trusted = [\n    "/srv/é \\\\ kept",\n]\nuntrusted = ["/srv/no"]\n')

        names, _why, failed = self.trust(repo)

        self.assertEqual((names, failed), (["first", "other", "Vibe"], {}))
        self.assertEqual(self.vibe_lists(), {"trusted": ["/srv/é \\ kept", str(repo)], "untrusted": ["/srv/no"]})
        before = self.vibe_file().read_bytes()
        self.assertEqual(self.trust(repo), ([], "", {}))
        self.assertEqual(self.vibe_file().read_bytes(), before)

    def test_vibe_without_a_trust_file_gets_one(self):
        repo = self.clone(self.OWN)
        setup.VIBE_HOME.mkdir()

        self.trust(repo)

        self.assertEqual(self.vibe_lists(), {"trusted": [str(repo)], "untrusted": []})

    def test_without_vibe_nothing_is_made_for_it(self):
        names, _why, _failed = self.trust(self.clone(self.OWN))

        self.assertEqual(names, ["first", "other"])
        self.assertFalse(setup.VIBE_HOME.exists())

    def test_a_folder_refused_in_vibe_or_under_a_refused_one_stays_refused(self):
        repo = self.clone(self.OWN)
        for refused in (repo, self.parent):
            with self.subTest(refused=refused.name):
                path = self.vibe_file(f"trusted = []\nuntrusted = [{json.dumps(str(refused))}]\n")
                before = path.read_bytes()

                names, _why, failed = self.trust(repo)

                self.assertNotIn("Vibe", names)
                self.assertEqual((failed, path.read_bytes()), ({}, before))

    def test_a_vibe_file_in_another_form_is_named_and_left_alone_and_the_logins_get_trust(self):
        for number, text in enumerate(('trusted = []\nsession = ["/x"]\n', 'trusted = "/x"\n', "trusted = [1]\n",
                                       "[trusted]\n", "trusted = [")):
            with self.subTest(text=text):
                repo = self.clone(self.OWN, name=f"r{number}")
                path = self.vibe_file(text)

                names, _why, failed = self.trust(repo)

                self.assertEqual((names, list(failed)), (["first", "other"], ["Vibe"]))
                self.assertIn("nothing is written", failed["Vibe"])
                self.assertIn("Fix:", failed["Vibe"])
                self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_a_vibe_file_that_cannot_be_written_is_named_and_left_whole(self):
        repo = self.clone(self.OWN)
        path = self.vibe_file('trusted = ["/x"]\n')
        replace = os.replace

        def locked(source, target):
            if Path(target) == path:
                raise PermissionError("in use")
            replace(source, target)

        with mock.patch.object(setup.os, "replace", locked):
            names, _why, failed = self.trust(repo)

        self.assertEqual((names, list(failed)), (["first", "other"], ["Vibe"]))
        self.assertEqual(path.read_text(encoding="utf-8"), 'trusted = ["/x"]\n')
        self.assertEqual(list(path.parent.glob("*.tmp")), [])

    # the run in the background

    def due(self, now: float = None) -> tuple:
        return setup.trust_due(time.time() if now is None else now)

    def in_background(self) -> None:
        with mock.patch("sys.stdout", new_callable=io.StringIO):
            setup.trust_in_background()

    def test_the_run_keeps_its_line_for_the_next_check_which_takes_it_once(self):
        repo = self.clone(self.OWN)
        self.assertEqual(self.due(), ([], True))

        self.in_background()
        lines, due = self.due()

        self.assertFalse(due)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn(f"{repo.as_posix()} is now trusted for Claude Code (first and other login)", lines[0])
        self.assertEqual(self.due(), ([], False))

    def test_a_clone_that_was_left_is_asked_again_after_a_day_or_with_another_origin(self):
        self.github = {**self.github, "fork": True}
        repo = self.clone(self.OWN)
        self.in_background()
        self.assertEqual(self.due(), ([], False))  # no line: a fork is no news
        self.assertEqual(self.due(time.time() + setup.ASK_AGAIN - 60), ([], False))
        self.assertTrue(self.due(time.time() + setup.ASK_AGAIN + 60)[1])

        subprocess.run(["git", "-C", str(repo), "config", "remote.origin.url", "https://github.com/octo-owner/Other"],
                       check=True)

        self.assertTrue(self.due()[1])
        self.assertEqual(self.asked, ["Demo"])

    def test_a_broken_file_and_a_gh_that_fails_are_said_once(self):
        self.github = OSError("gh is not installed")
        self.logins["other"].write_text("{", encoding="utf-8")
        self.clone(self.OWN, name="a"), self.clone(self.OWN, name="b")

        self.in_background()
        lines = self.due()[0]

        self.assertEqual(len([line for line in lines if "is not valid JSON" in line]), 1, lines)
        self.assertEqual(len([line for line in lines if "gh auth status" in line]), 2, lines)
        self.in_background()
        self.assertEqual(self.due()[0], [])

    def test_what_is_no_refusal_is_tried_again_at_the_next_check(self):
        for name, break_it, repair in (
                ("a", lambda: setattr(self, "github", OSError("offline")),
                 lambda: setattr(self, "github", {"owner": {"login": "octo-owner"}, "fork": False})),
                ("b", lambda: self.logins["other"].write_text("{", encoding="utf-8"),
                 lambda: self.logins["other"].write_text("{}", encoding="utf-8"))):
            with self.subTest(name=name):
                repo = self.clone(self.OWN, name=name)
                break_it()
                self.in_background()
                repair()

                self.assertTrue(self.due()[1])
                self.in_background()

                self.assertIn(repo.as_posix(), self.trusted_keys("other"))

    def test_a_refused_clone_is_held_also_while_a_login_file_is_broken(self):
        self.github = {**self.github, "fork": True}
        self.logins["other"].write_text("{", encoding="utf-8")
        self.clone(self.OWN)

        self.in_background()
        lines, due = self.due()

        self.assertFalse(due)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("is not valid JSON", lines[0])
        self.assertIn("A later check tries again.", lines[0])

    def test_a_git_that_fails_is_tried_again_at_the_next_check(self):
        repo = self.clone(self.OWN)
        with mock.patch.object(setup, "read_command", side_effect=OSError("git is not there")):
            self.in_background()

        lines, due = self.due()

        self.assertTrue(due)
        self.assertIn(f"{repo.as_posix()} is not trusted: git gives no origin URL (git is not there)", lines[0])

    def test_a_temp_file_that_stayed_behind_is_not_written_into(self):
        repo = self.clone(self.OWN)
        stale = self.tmp / f"first.json.{os.getpid()}.tmp"
        stale.write_text("stale", encoding="utf-8")

        self.trust(repo)

        self.assertEqual(stale.read_text(encoding="utf-8"), "stale")
        self.assertEqual(self.trusted_keys("first"), [repo.as_posix()])

    @unittest.skipIf(os.name == "nt", "Windows has no owner-only mode")
    def test_a_written_login_file_is_for_its_owner_alone(self):
        repo = self.clone(self.OWN)
        os.chmod(self.logins["first"], 0o600)
        os.chmod(self.logins["other"], 0o664)

        self.trust(repo)

        self.assertEqual([path.stat().st_mode & 0o777 for path in self.logins.values()], [0o600, 0o600])

    @unittest.skipIf(os.name == "nt", "a link needs rights on Windows")
    def test_a_linked_vibe_file_is_locked_next_to_its_target(self):
        repo = self.clone(self.OWN)
        target = self.tmp / "kept" / "folders.toml"
        target.parent.mkdir()
        target.write_text("trusted = []\n", encoding="utf-8")
        setup.VIBE_HOME.mkdir()
        link = setup.VIBE_HOME / "trusted_folders.toml"
        link.symlink_to(target)

        self.trust(repo)

        self.assertTrue(link.is_symlink())
        self.assertIn(str(repo), tomllib.loads(target.read_text(encoding="utf-8"))["trusted"])
        self.assertTrue((target.parent / ".folders.toml.lock").exists())

    def test_a_plain_run_without_an_account_says_so_once(self):
        self.clone(self.OWN, name="a"), self.clone(self.OWN, name="b")
        self.owner_file.write_text("", encoding="utf-8")

        out = self.plain_run()

        self.assertEqual(out.count("no GitHub account is set"), 1, out)
        self.assertEqual(self.asked, [])

    def test_a_run_that_fails_says_so(self):
        self.clone(self.OWN)
        with mock.patch.object(setup, "trust_own_repo", side_effect=KeyError("x")):
            self.in_background()

        lines = self.due()[0]

        self.assertEqual(len(lines), 1, lines)
        self.assertIn("failed (KeyError: 'x'). Fix: run `python", lines[0])

    def test_while_a_run_goes_a_check_takes_nothing_and_a_second_run_does_nothing(self):
        self.clone(self.OWN)
        with setup.locked(setup.TRUST_LOCK):
            self.assertEqual(self.due(), ([], False))
            self.in_background()

        self.assertEqual((self.asked, self.trusted_keys()), ([], []))


if __name__ == "__main__":
    unittest.main()
