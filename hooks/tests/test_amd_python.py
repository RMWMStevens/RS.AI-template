"""Tests for scripts/amd_python.py on made-up AMD files. AMD Software, the administrator rights and the signed-in user are
stand-ins, so nothing of this PC is read, stopped or changed."""
import own_home  # noqa: F401  (first: the empty home of this run)

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import amd_fixture
from git_fixture import load

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "amd_python.py"
amd = load("amd_python_under_test", SCRIPT)


class AmdPythonTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="rs-amd-test-")
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.is_running, self.is_admin, self.wrong_account, self.log = True, False, "", []
        self.patch(COPIES=self.tmp / "copies", running=lambda: self.is_running, stop_amd=self.stop, start_amd=self.start,
                   is_admin=lambda: self.is_admin, other_account=lambda: self.wrong_account, run_elevated=self.elevated)
        self.make()

    def patch(self, **stand_ins):
        for name, stand_in in stand_ins.items():
            patcher = mock.patch.object(amd, name, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def make(self, **apps):
        env, self.known, self.found = amd_fixture.make_amd(self.tmp, **apps)
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def stop(self):
        self.log.append("stop")
        self.is_running = False

    def start(self):
        self.log.append("start")
        self.is_running = True

    def elevated(self, arguments: list) -> int:
        """The run with administrator rights, in this process."""
        self.log.append("prompt")
        self.is_admin = True
        try:
            return amd.main(arguments)
        finally:
            self.is_admin = False

    def run_main(self, *arguments: str) -> tuple:
        """(exit code, stdout, stderr)"""
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out, mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            code = amd.main(list(arguments))
        return code, out.getvalue(), err.getvalue()

    def files(self) -> tuple:
        return self.known.read_bytes(), self.found.read_bytes()

    def test_check_tells_tracked_fine_and_absent_apart_and_changes_nothing(self):
        cases = (("known and found", {}, 2, "AMD Software tracks python.exe"),
                 ("only known", {"found": (amd_fixture.FOUND_GAME,)}, 2, "AMD Software tracks python.exe"),
                 ("only found", {"known": (amd_fixture.GAME,)}, 2, "AMD Software tracks python.exe"),
                 ("neither", {"known": (amd_fixture.GAME,), "found": ()}, 0, "Fine:"))
        for label, apps, code, said in cases:
            with self.subTest(label):
                self.make(**apps)
                before = self.files()

                result = self.run_main()

                self.assertEqual((result[0], result[2]), (code, ""))
                self.assertIn(said, result[1])
                self.assertEqual(self.files(), before)
        self.assertEqual(self.log, [])

    def test_without_amd_software_there_is_nothing_to_do(self):
        self.known.unlink()
        for label, env in (("not installed", {}), ("another system", {"ProgramFiles": "", "LOCALAPPDATA": ""})):
            for action in ("check", "apply", "undo"):
                with self.subTest(label, action=action), mock.patch.dict(os.environ, env):
                    self.assertEqual(self.run_main(action), (0, "Nothing to do: there is no AMD Software here.\n", ""))
        self.assertEqual((self.log, amd.notice()), ([], ""))

    def test_before_amd_software_ran_for_this_user_its_own_list_alone_counts(self):
        self.found.unlink()

        self.assertEqual(self.run_main("apply")[0], 0)

        self.assertEqual(amd.state(), amd.FINE)
        self.assertFalse(self.found.exists())

    def test_apply_takes_python_out_and_leaves_every_other_character(self):
        for place in ("first", "middle", "last"):
            with self.subTest(place):
                order = {"first": 0, "middle": 1, "last": 2}[place]
                games = [amd_fixture.GAME, amd_fixture.OTHER_GAME]
                found = [amd_fixture.FOUND_GAME, amd_fixture.found_app("Other", "D:\\other.exe")]
                self.make(known=games, found=found, skipped=("python.exe", "Python.exe", "launcher.exe"))
                wanted = self.files()
                games.insert(order, amd_fixture.PYTHON)
                found.insert(order, amd_fixture.FOUND_PYTHON)
                self.make(known=games, found=found, skipped=("launcher.exe",))
                self.is_running, self.log = True, []

                code, said, error = self.run_main("apply")

                self.assertEqual((code, error), (0, ""))
                self.assertIn("Stopping AMD Software (RadeonSoftware.exe)", said)
                self.assertIn("Fine:", said)
                self.assertEqual(self.files(), wanted)
                self.assertEqual(self.log, ["prompt", "stop", "start"])

    def test_a_skip_list_that_has_python_already_gets_no_second_one(self):
        self.make(skipped=("launcher.exe", "python.exe", "Python.exe"))

        self.assertEqual(self.run_main("apply")[0], 0)

        skipped = json.loads(self.known.read_bytes())["blacklisted_executables"]
        self.assertEqual([program["exe_name"] for program in skipped], ["launcher.exe", "python.exe", "Python.exe"])

    def test_apply_a_second_time_changes_and_stops_nothing(self):
        self.run_main("apply")
        after, self.log = self.files(), []

        self.assertEqual(self.run_main("apply")[0], 0)

        self.assertEqual((self.files(), self.log), (after, []))

    def test_apply_then_undo_gives_the_same_bytes_back(self):
        before = self.files()
        self.run_main("apply")
        self.assertNotEqual(self.files(), before)
        self.log = []

        code, said, error = self.run_main("undo")

        self.assertEqual((code, error), (0, ""))
        self.assertIn("Undone:", said)
        self.assertEqual((self.files(), self.log), (before, ["prompt", "stop", "start"]))
        self.assertIn("Nothing to undo", self.run_main("undo")[1])

    def test_apply_after_an_update_preserves_the_found_backup_for_undo(self):
        original = self.files()
        self.run_main("apply")
        applied_found = self.found.read_bytes()
        updated_known = original[0].replace(b"Example Game", b"Updated Game")
        self.known.write_bytes(updated_known)

        self.assertEqual(self.run_main("apply")[0], 0)

        self.assertEqual(self.found.read_bytes(), applied_found)
        self.log = []
        code, said, error = self.run_main("undo")

        self.assertEqual((code, error), (0, ""))
        self.assertIn("Undone:", said)
        self.assertEqual((amd.COPIES / self.found.name).read_bytes(), original[1])
        self.assertEqual(self.files(), (updated_known, original[1]))

    def test_apply_after_lost_copies_keeps_no_copy_of_a_file_with_its_change_and_undo_says_so(self):
        original = self.files()
        self.run_main("apply")
        applied_found = self.found.read_bytes()
        for copy in amd.COPIES.iterdir():
            copy.unlink()
        updated_known = original[0].replace(b"Example Game", b"Updated Game")
        self.known.write_bytes(updated_known)

        self.assertEqual(self.run_main("apply")[0], 0)

        self.assertEqual([copy.name for copy in amd.COPIES.iterdir()], [self.known.name])
        code, said, error = self.run_main("undo")
        self.assertEqual((code, error), (0, ""))
        self.assertEqual(self.files(), (updated_known, applied_found))
        self.assertIn(f"Left as it is: {self.found}: there is no copy of it", said)

    def test_apply_can_be_run_again_after_the_backup_of_the_found_list_failed(self):
        for label, apps, code in (("both change", {}, 1),
                                  # the found list needs no change, so no copy of it is written
                                  ("one changes", {"found": (amd_fixture.FOUND_GAME,)}, 0)):
            with self.subTest(label):
                self.make(**apps)
                for copy in amd.COPIES.glob("*"):
                    copy.unlink()
                original = self.files()
                write_bytes = Path.write_bytes

                def fail_found_backup(path, data):
                    if path.parent == amd.COPIES and path.name.startswith(self.found.name):
                        raise OSError("disk full")
                    write_bytes(path, data)

                with mock.patch.object(Path, "write_bytes", autospec=True, side_effect=fail_found_backup):
                    first = self.run_main("apply")[0]

                self.assertEqual(first, code)
                if code:
                    self.assertEqual(self.files(), original)
                    self.assertEqual(self.run_main("apply")[0], 0)
                self.assertEqual(amd.state(), amd.FINE)
                self.assertEqual(self.run_main("undo")[:3:2], (0, ""))
                self.assertEqual(self.files(), original)

    def test_undo_with_the_applied_change_but_no_copy_stops_and_says_so(self):
        self.run_main("apply")
        changed, self.log = self.files(), []
        for copy in amd.COPIES.iterdir():
            copy.unlink()
        amd.COPIES.rmdir()

        code, _, error = self.run_main("undo")

        self.assertEqual((code, self.files(), self.log), (1, changed, []))
        self.assertIn(f"copy in {amd.COPIES} is missing", error)
        self.assertIn("Fix: install AMD Software again", error)

    def test_undo_with_one_missing_copy_restores_the_other_and_names_the_one_it_left(self):
        original = self.files()
        self.run_main("apply")
        applied = self.files()
        (amd.COPIES / self.found.name).unlink()

        code, said, error = self.run_main("undo")

        self.assertEqual((code, error), (0, ""))
        self.assertEqual(self.files(), (original[0], applied[1]))
        self.assertIn("Undone:", said)
        self.assertIn(f"Left as it is: {self.found}: there is no copy of it in {amd.COPIES}", said)

    def test_undo_without_the_copy_of_the_known_list_names_it_and_the_fix_each_time(self):
        original = self.files()
        self.run_main("apply")
        applied = self.files()
        (amd.COPIES / self.known.name).unlink()

        first, second = self.run_main("undo"), self.run_main("undo")

        self.assertEqual(self.files(), (applied[0], original[1]))
        self.assertIn(f"Undone: put back {self.found}.", first[1])
        self.assertIn("Nothing to undo: no file with a copy is as apply left it.", second[1])
        for code, said, error in (first, second):
            self.assertEqual((code, error), (0, ""))
            self.assertIn(f"Left as it is: {self.known}: there is no copy of it", said)
            self.assertIn("If apply did change it, install AMD Software again", said)

    def test_undo_run_again_after_a_failed_write_names_only_what_it_put_back_now(self):
        original = self.files()
        self.run_main("apply")
        write_bytes = Path.write_bytes

        def fail_found(path, data):
            if path.parent == self.found.parent:
                raise OSError("disk full")
            write_bytes(path, data)

        with mock.patch.object(Path, "write_bytes", autospec=True, side_effect=fail_found):
            self.assertEqual(self.run_main("undo")[0], 1)

        code, said, error = self.run_main("undo")

        self.assertEqual((code, error, self.files()), (0, "", original))
        self.assertIn(f"Undone: put back {self.found}.", said)

    def test_undo_reports_a_file_that_the_admin_run_did_not_restore(self):
        self.run_main("apply")
        self.log = []

        with mock.patch.object(amd, "run_elevated", return_value=0):
            code, _, error = self.run_main("undo")

        self.assertEqual(code, 1)
        self.assertIn(str(self.known), error)
        self.assertIn("Undo could not restore", error)

    def test_a_second_undo_is_nothing_when_only_the_found_list_tracked_python(self):
        self.make(known=(amd_fixture.GAME,), found=(amd_fixture.FOUND_GAME, amd_fixture.FOUND_PYTHON))
        self.run_main("apply")
        self.assertEqual(self.run_main("undo")[:3:2], (0, ""))
        restored, self.log = self.files(), []

        code, said, error = self.run_main("undo")

        self.assertEqual((code, error), (0, ""))
        self.assertIn("Nothing to undo", said)
        self.assertEqual((self.files(), self.log), (restored, []))

    def test_a_second_undo_is_nothing_when_the_known_list_already_had_both_skips(self):
        self.make(known=(amd_fixture.GAME,), found=(amd_fixture.FOUND_GAME, amd_fixture.FOUND_PYTHON),
                  skipped=("python.exe", "Python.exe"))
        self.run_main("apply")
        self.assertEqual(self.run_main("undo")[:3:2], (0, ""))
        restored, self.log = self.files(), []

        code, said, error = self.run_main("undo")

        self.assertEqual((code, error), (0, ""))
        self.assertIn("Nothing to undo", said)
        self.assertEqual((self.files(), self.log), (restored, []))

    def test_undo_leaves_the_games_amd_software_wrote_since(self):
        before = self.known.read_bytes()
        self.run_main("apply")
        self.make(found=(amd_fixture.FOUND_GAME, amd_fixture.found_app("New", "D:\\new.exe")))
        self.known.write_bytes(amd.changed(self.known, before.decode("utf-8")).encode("utf-8"))
        found = self.found.read_bytes()

        self.assertEqual(self.run_main("undo")[0], 0)

        self.assertEqual(self.files(), (before, found))

    def test_undo_after_an_update_of_amd_software_puts_no_old_list_back(self):
        self.run_main("apply")
        self.make(known=(amd_fixture.GAME, amd_fixture.PYTHON), found=())
        updated, self.log = self.files(), []

        code, said, _ = self.run_main("undo")

        self.assertEqual((code, self.files(), self.log), (0, updated, []))
        self.assertIn("Nothing to undo", said)

    def test_undo_of_a_list_that_changed_in_another_way_stops_and_says_so(self):
        self.run_main("apply")
        self.known.write_bytes(self.known.read_bytes().replace(b"Example Game", b"Renamed Game"))
        self.make_found_plain()
        changed, self.log = self.files(), []

        code, _, error = self.run_main("undo")

        self.assertEqual((code, self.files(), self.log), (1, changed, []))
        self.assertIn("Fix: install AMD Software again", error)

    def make_found_plain(self):
        self.found.write_bytes(amd_fixture.as_file({"games": [amd_fixture.FOUND_GAME]}, "\n"))

    def test_an_unknown_form_stops_before_any_change(self):
        known, found = self.files()
        cases = (("no JSON", self.known, b"AMD\x00\x01binary\xff"),
                 ("no games", self.known, known.replace(b'"games"', b'"apps"')),
                 ("apps in another form", self.known, known.replace(b'"standalone_executable": "', b'"standalone_executable": 5, "x": "')),
                 ("no skip list", self.known, known.replace(b'"blacklisted_executables"', b'"skipped"')),
                 ("on one line", self.known, json.dumps(json.loads(known)).encode()),
                 ("found apps in another form", self.found, found.replace(b"        {", b"      {")))
        for label, path, data in cases:
            with self.subTest(label):
                self.known.write_bytes(known)
                self.found.write_bytes(found)
                path.write_bytes(data)
                before = self.files()

                code, _, error = self.run_main("apply")

                self.assertEqual((code, self.files(), self.log), (1, before, []))
                self.assertIn(f"STOP: AMD changed the form of {path}", error)
                self.assertIn("Fix:", error)

    def test_a_failed_write_leaves_the_original_and_removes_the_temp_file(self):
        before = self.known.read_bytes()
        write_bytes = Path.write_bytes
        temp = self.known.with_name(f"{self.known.name}.{os.getpid()}.tmp")

        def fail_after_partial_write(path, data):
            write_bytes(path, data[:8])
            raise OSError("disk full")

        with mock.patch.object(Path, "write_bytes", autospec=True, side_effect=fail_after_partial_write):
            with self.assertRaisesRegex(amd.AmdError, "could not be written"):
                amd.write(self.known, "replacement")

        self.assertEqual(self.known.read_bytes(), before)
        self.assertFalse(temp.exists())

    def test_a_failed_first_backup_write_says_there_is_no_copy_and_how_to_retry(self):
        before = self.files()
        write_bytes = Path.write_bytes

        def fail_backup(path, data):
            if path.parent == amd.COPIES and path.name.startswith(self.known.name):
                write_bytes(path, data[:8])
                raise OSError("disk full")
            write_bytes(path, data)

        with mock.patch.object(Path, "write_bytes", autospec=True, side_effect=fail_backup):
            code, _, error = self.run_main("apply")

        self.assertEqual((code, self.files(), self.log), (1, before, []))
        self.assertIn("disk full", error)
        self.assertIn("No new copy", error)
        self.assertIn("No older copy exists", error)
        self.assertIn("Fix: run the same command again", error)
        self.assertNotIn("The file as it was is in", error)
        self.assertEqual(list(amd.COPIES.iterdir()), [])

    def test_a_failed_backup_write_preserves_the_existing_copy_and_amd_files(self):
        self.run_main("apply")
        copies = {path.name: path.read_bytes() for path in amd.COPIES.iterdir()}
        self.known.write_bytes(copies[self.known.name])
        before = self.files()
        write_bytes = Path.write_bytes

        def fail_backup(path, data):
            if path.parent == amd.COPIES and path.name.startswith(self.known.name):
                write_bytes(path, data[:8])
                raise OSError("disk full")
            write_bytes(path, data)

        with mock.patch.object(Path, "write_bytes", autospec=True, side_effect=fail_backup):
            code, _, error = self.run_main("apply")

        self.assertEqual(code, 1)
        self.assertIn("disk full", error)
        self.assertIn("No new copy", error)
        self.assertIn("The older copy is still there", error)
        self.assertIn("Fix: run the same command again", error)
        self.assertEqual(self.files(), before)
        self.assertEqual({path.name: path.read_bytes() for path in amd.COPIES.iterdir()}, copies)
        self.assertEqual(list(amd.COPIES.glob("*.tmp")), [])

    def test_a_failed_found_backup_refresh_preserves_the_existing_copy(self):
        self.run_main("apply")
        copies = {path.name: path.read_bytes() for path in amd.COPIES.iterdir()}
        self.known.write_bytes(copies[self.known.name])
        self.found.write_bytes(copies[self.found.name])
        original_found = self.found.read_bytes()
        write_bytes = Path.write_bytes
        found_writes = 0

        def fail_refresh(path, data):
            nonlocal found_writes
            if path.parent == amd.COPIES and path.name.startswith(self.found.name):
                found_writes += 1
                if found_writes == 2:
                    write_bytes(path, data[:8])
                    raise OSError("disk full")
            write_bytes(path, data)

        with mock.patch.object(Path, "write_bytes", autospec=True, side_effect=fail_refresh):
            code, _, error = self.run_main("apply")

        self.assertEqual(code, 1)
        self.assertIn("disk full", error)
        self.assertEqual(self.found.read_bytes(), original_found)
        self.assertEqual({path.name: path.read_bytes() for path in amd.COPIES.iterdir()}, copies)
        self.assertEqual(list(amd.COPIES.glob("*.tmp")), [])

    def test_no_at_the_windows_prompt_changes_nothing(self):
        before = self.files()
        refused = amd.AmdError("you gave no administrator rights at the Windows prompt, so nothing was changed.")
        with mock.patch.object(amd, "run_elevated", side_effect=refused):
            code, _, error = self.run_main("apply")

        self.assertEqual((code, self.files(), self.log), (1, before, []))
        self.assertIn("no administrator rights", error)

    def test_a_failed_run_with_rights_leaves_the_other_file_and_starts_amd_software_again(self):
        before = self.files()

        def fails(arguments):
            self.stop()
            return 1

        with mock.patch.object(amd, "run_elevated", fails):
            code, _, error = self.run_main("apply")

        self.assertEqual((code, self.files(), self.log), (1, before, ["stop", "start"]))
        self.assertIn("run the same command in Windows PowerShell as administrator", error)

    def test_rights_of_another_account_change_nothing(self):
        before = self.files()
        self.wrong_account = "this runs as the account admin, but someone is signed in."

        code, _, error = self.run_main("apply")

        self.assertEqual((code, self.files(), self.log), (1, before, ["prompt"]))
        self.assertIn("another account", error)

        self.is_admin, self.log = True, []  # a terminal of that account
        code, _, error = self.run_main("apply")

        self.assertEqual((code, self.files(), self.log), (1, before, []))
        self.assertIn(self.wrong_account, error)

    def test_a_terminal_with_rights_shows_no_prompt_and_does_not_start_amd_software(self):
        self.is_admin = True

        code, said, _ = self.run_main("apply")

        self.assertEqual((code, self.log), (0, ["stop"]))
        self.assertIn("Start it again from the Start menu", said)

    def test_amd_software_that_was_not_running_is_not_started(self):
        self.is_running = False

        self.assertEqual(self.run_main("apply")[0], 0)

        self.assertNotIn("start", self.log)

    def test_the_notice_names_the_command_only_while_python_is_tracked(self):
        self.assertIn(f"`python \"{SCRIPT.as_posix()}\" apply`", amd.notice())
        self.make(known=(amd_fixture.GAME,), found=())
        self.assertEqual(amd.notice(), "")
        self.known.write_bytes(b"new form")
        self.assertIn("Whether AMD Software tracks Python could not be checked: AMD changed the form", amd.notice())

    def test_an_argument_it_does_not_know_shows_the_usage(self):
        for arguments in (("aply",), ("apply", "now"), ("--admin",), ("--admin", "check")):
            with self.subTest(arguments):
                code, _, error = self.run_main(*arguments)
                self.assertEqual(code, 1)
                self.assertIn("amd_python.py apply", error)
        self.assertEqual(self.log, [])


class StopTests(unittest.TestCase):
    def test_amd_software_that_does_not_end_stops_the_change_with_the_fix(self):
        ended = subprocess.CompletedProcess([], 1, "", "Access is denied.")
        with mock.patch.object(amd, "running", return_value=True), mock.patch.object(amd, "STOP_WAIT", 0), \
                mock.patch.object(amd.subprocess, "run", return_value=ended):
            with self.assertRaisesRegex(amd.AmdError, "still runs, so nothing was changed. Access is denied. Fix: "):
                amd.stop_amd()

    def test_nothing_is_ended_when_it_does_not_run(self):
        with mock.patch.object(amd, "running", return_value=False), mock.patch.object(amd.subprocess, "run") as run:
            amd.stop_amd()
        run.assert_not_called()


@unittest.skipUnless(os.name == "nt", "calls the Windows API")
class WindowsTests(unittest.TestCase):
    def test_the_second_run_is_waited_for_and_its_exit_code_comes_back(self):
        """The real call with the verb `open`, which asks for no rights, on a script that only ends."""
        with tempfile.TemporaryDirectory(prefix="rs amd test ") as folder:
            script = Path(folder) / "ends.py"
            script.write_text("import sys\nsys.exit(len(sys.argv) + 40)\n", encoding="utf-8")
            with mock.patch.object(amd, "VERB", "open"), mock.patch.object(amd, "SCRIPT", script):
                self.assertEqual(amd.run_elevated(["--admin", "apply"]), 43)

    def test_a_program_that_cannot_start_is_an_error_with_the_fix(self):
        with mock.patch.object(amd, "VERB", "open"), mock.patch.object(sys, "executable", "Z:\\no-such\\python.exe"):
            with self.assertRaisesRegex(amd.AmdError, "nothing was changed. Fix: "):
                amd.run_elevated(["--admin", "apply"])


if __name__ == "__main__":
    unittest.main()
