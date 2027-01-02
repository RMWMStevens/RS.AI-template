"""Runs tab-start.ps1, which the terminal profiles run before `ssh`, next to a stand-in update_pc.py. cmd.exe starts
python on Windows, a stand-in for it elsewhere."""

import own_home  # noqa: F401  (first: the empty home of this run)

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ADDON = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"
# Ends as the variable says, and hangs without one
UPDATE = """import os, sys, time
if sys.argv[1:] != ["--no-wait"]:
    sys.exit("not the arguments of tab-start.ps1")
if not os.environ.get("RS_TEST_EXIT"):
    os.close(1)  # lets go of the test's pipes: a stand-in that nothing stops would hold the test up
    os.close(2)
    time.sleep(40)
sys.exit(int(os.environ["RS_TEST_EXIT"]))
"""


def powershell():
    return (shutil.which("powershell") if WINDOWS else None) or shutil.which("pwsh")


@unittest.skipUnless(powershell(), "no PowerShell: dotnet tool install --global powershell --version 7.6.11")
class TabStartTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()
        folder = self.temp / ("with a space" if WINDOWS else "rs")
        folder.mkdir()
        source = (ADDON / "tab-start.ps1").read_text(encoding="utf-8")
        for old, new in (("$Limit = 20 ", "$Limit = 4 "), ("-not [Console]::IsInputRedirected", "$true")):
            self.assertEqual(source.count(old), 1, old)
            source = source.replace(old, new)
        self.script = folder / "tab-start.ps1"
        self.script.write_text("function Read-Host { Write-Host 'WAITS' }\n" + source, encoding="utf-8")
        (folder / "update_pc.py").write_text(UPDATE, encoding="utf-8")

    def run_tab(self, code, taskkill='kill "$2"'):
        env = {**os.environ, "NO_COLOR": "1", "DOTNET_ROLL_FORWARD": "Major", "RS_TEST_EXIT": code}
        if not WINDOWS:  # stand-ins for cmd.exe and taskkill.exe
            bin_folder = self.temp / "bin"
            bin_folder.mkdir(exist_ok=True)
            for name, body in (("cmd", 'command="$*"\nexec ${command#/d /s /c }'), ("taskkill.exe", taskkill)):
                if body is None:  # no such program
                    (bin_folder / name).unlink(missing_ok=True)
                    continue
                (bin_folder / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
                (bin_folder / name).chmod(0o755)
            env.update(ComSpec=str(bin_folder / "cmd"), PATH=f"{bin_folder}{os.pathsep}{env['PATH']}")
        started = time.monotonic()
        done = subprocess.run([powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(self.script)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=30)
        return " ".join((done.stdout + done.stderr).split()), time.monotonic() - started

    def test_it_goes_on_at_once_when_there_is_nothing_to_read(self):
        said, _ = self.run_tab("0")

        self.assertEqual(said, "")

    def test_it_waits_for_enter_when_there_is_something_to_read(self):
        said, _ = self.run_tab("3")

        self.assertEqual(said, "WAITS")

    def test_a_failed_update_is_said_and_waits(self):
        said, _ = self.run_tab("1")

        self.assertIn("failed (exit code 1)", said)
        self.assertIn("WAITS", said)

    def test_a_python_that_hangs_is_given_up_on(self):
        said, seconds = self.run_tab("")

        self.assertIn("update_pc.py did not finish within 4 s", said)
        self.assertIn("WAITS", said)
        self.assertLess(seconds, 25)

    @unittest.skipIf(WINDOWS, "the real taskkill.exe cannot be replaced")
    def test_a_taskkill_that_hangs_does_not_hold_the_tab(self):
        said, seconds = self.run_tab("", taskkill='kill "$2"\nexec sleep 15 >/dev/null 2>&1')  # 15: over the 10 s limit

        self.assertIn("could not be stopped", said)
        self.assertIn("WAITS", said)
        self.assertLess(seconds, 28)

    @unittest.skipIf(WINDOWS, "the real taskkill.exe cannot be replaced")
    def test_a_taskkill_that_cannot_start_is_said(self):
        said, _ = self.run_tab("", taskkill=None)

        self.assertIn("update_pc.py did not finish within 4 s", said)
        self.assertIn("could not be stopped", said)
        self.assertIn("WAITS", said)


if __name__ == "__main__":
    unittest.main()
