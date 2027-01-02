"""Runs the Reset (`vm.ps1`) with a VM and a PC of its own: the stop on an incomplete check for work that is not on GitHub,
the copy of the VM's records, and that nothing is wiped without it.

The check for administrator rights is left out, and Hyper-V is a stand-in that writes what it was asked."""
import own_home  # noqa: F401  (first: the empty home of this run)

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import fake_guest

VM = Path(__file__).resolve().parents[1]

HARNESS = r"""
param($Script, $CopyScript, $Temp, $Typed, $State, $Disk, $GoOn, [switch]$WithoutCopy)
$ErrorActionPreference = 'Stop'
Set-Variable -Name HOME -Value (Join-Path $Temp 'home') -Force -Scope Global
if (-not $HOME.StartsWith($Temp)) { throw 'the home folder is not the temp one' }

$ast = [System.Management.Automation.Language.Parser]::ParseFile($Script, [ref]$null, [ref]$null)
$admin = $ast.Find({ $args[0] -is [System.Management.Automation.Language.IfStatementAst] -and $args[0].Extent.Text -like '*RunAs*' }, $false)
$main = [IO.File]::ReadAllText($Script)
$from = $main.IndexOf('$admin = ')
$main = $main.Remove($from, $admin.Extent.EndOffset - $from)
[IO.File]::WriteAllText((Join-Path $Temp 'vm.ps1'), $main)
Copy-Item $CopyScript $Temp
[IO.File]::WriteAllText((Join-Path $Temp 'phones.ps1'), 'param([switch]$Define) function Set-PhoneRules { } function Get-PhoneConfig { @{ phones = @() } }')

$global:calls = Join-Path $Temp 'calls.txt'
$global:typed = $Typed
$global:state = $State
$global:goOn = $GoOn
function global:Log($what) { Add-Content -LiteralPath $global:calls -Value $what }
function Read-Host($prompt) { Log "asked $prompt"; if ($prompt -like 'Go on anyway*') { $global:goOn } else { $global:typed } }
function Get-VM { [pscustomobject]@{ State = $(if ($global:state -eq 'NoStart') { 'Off' } else { $global:state }) } }
function Start-VM { Log 'Start-VM'; if ($global:state -eq 'NoStart') { throw 'made-up start failure' }; $global:state = 'Running' }
function Stop-VM { Log 'Stop-VM' }
function Restore-VMCheckpoint { Log 'Restore-VMCheckpoint' }
function Set-VM { }
function Start-Sleep { }

$text = [IO.File]::ReadAllText((Join-Path $Temp 'vm.ps1'))
if ($Disk -eq 'full') {
    # A stream that takes 10 bytes and then fails, as a full disk does. It is defined after the script loaded its own
    $text = $text.Replace("'vm_copy.ps1')", "'vm_copy.ps1'); function Open-VmCopyFile(`$path) { [IO.File]::WriteAllText(`$path, 'half'); New-Object IO.MemoryStream (,(New-Object byte[] 10)) }")
    [IO.File]::WriteAllText((Join-Path $Temp 'vm.ps1'), $text)
}
& (Join-Path $Temp 'vm.ps1') 'box' -WithoutCopy:$WithoutCopy
"""


@unittest.skipUnless(shutil.which("pwsh") and os.name != "nt", "needs pwsh on Linux: dotnet tool install --global powershell --version 7.6.11")
class ResetCopyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()
        (self.temp / "harness.ps1").write_text(HARNESS, encoding="utf-8")
        (self.temp / "home").mkdir()

    def reset(self, files=None, typed="box", state="Running", fail="", tar_exit=None, disk="", without=False, go_on=""):
        """Returns what it printed and what it asked of Hyper-V."""
        fake_guest.build(self.temp, {**fake_guest.TAKEN, **fake_guest.LEFT, **fake_guest.SIGN_INS} if files is None else files)
        (self.temp / "calls.txt").unlink(missing_ok=True)
        command = [shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-File", str(self.temp / "harness.ps1"),
                   str(VM / "vm.ps1"), str(VM / "vm_copy.ps1"), str(self.temp), typed, state, disk, go_on]
        done = subprocess.run(command + ["-WithoutCopy"] * without, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=120, env=fake_guest.environment(self.temp, fail, tar_exit))
        calls = self.temp / "calls.txt"
        return done.stdout + done.stderr, calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []

    def assert_nothing_wiped(self, said, calls):
        self.assertNotIn("Restore-VMCheckpoint", calls, said)
        self.assertNotIn("Stop-VM", calls, said)
        self.assertEqual(fake_guest.copies(self.temp), [], said)

    def test_copies_the_records_and_then_wipes(self):
        said, calls = self.reset()
        self.assertIn("Restore-VMCheckpoint", calls, said)
        [copy] = fake_guest.copies(self.temp)
        self.assertRegex(copy.name, r"^\d{8}-\d{6}-box\.tar\.gz$")
        self.assertEqual(fake_guest.members(copy), fake_guest.TAKEN)
        self.assertIn(f"Copied and checked: {copy}", said)
        self.assertRegex(said, r"\(\d+(\.\d+)? MB\)")

    def test_shows_what_it_copies_and_what_is_lost_before_it_asks(self):
        said, calls = self.reset(typed="no")
        for text in ("\t.claude/projects", "\t.rs-autopilot", "\t.android/debug.keystore", "sign-ins", "~/.claude*/jobs",
                     "caches", "programs installed later", "not on GitHub", "Nothing changed."):
            self.assertIn(text, said)
        self.assert_nothing_wiped(said, calls)

    def test_prints_the_commands_that_put_the_word_list_and_key_back(self):
        said, _ = self.reset()
        [copy] = fake_guest.copies(self.temp)
        kept = str(copy).removesuffix(".tar.gz")
        for name in (".rs-ai/template-terms.txt", ".android/debug.keystore"):
            self.assertIn(f'tar.exe -xzf "{copy}" -C "{kept}" {name}', said)
            self.assertIn(f"box:{name}", said)
        self.assertIn("ssh box mkdir -p .rs-ai", said)

    def test_a_linked_word_list_gets_no_command_that_would_put_the_link_back(self):
        fake_guest.build(self.temp, {".rs-ai/inbox.md": "PC: box\n", "dev/terms.txt": "Jane Example\n"})
        (self.temp / "guest" / ".rs-ai" / "template-terms.txt").symlink_to(self.temp / "guest" / "dev" / "terms.txt")

        said, _ = self.reset(files={".rs-ai/inbox.md": "PC: box\n"})

        self.assertIn("Copied and checked", said)
        self.assertNotIn("template-terms.txt", said)

    def test_puts_no_odd_name_from_the_vm_in_a_command(self):
        said, _ = self.reset(files={".rs-ai/a;calc;terms.txt": "x\n", ".rs-ai/inbox.md": "x\n"})
        self.assertIn("Copied and checked", said)
        self.assertNotIn("tar.exe", said)
        self.assertIn("with an unusual name", said)

    def test_names_a_part_that_is_not_there(self):
        said, calls = self.reset(files={".rs-ai/inbox.md": "PC: box\n"})
        self.assertIn("Restore-VMCheckpoint", calls, said)
        self.assertIn("not there, so not in it: .vibe/logs", said)
        self.assertIn("not there, so not in it: .android/*.keystore", said)

    def test_a_vm_without_records_is_wiped(self):
        said, calls = self.reset(files={})
        self.assertIn("nothing to copy", said)
        self.assertIn("Restore-VMCheckpoint", calls, said)
        self.assertEqual(fake_guest.copies(self.temp), [])

    def test_a_file_that_changes_during_the_copy_is_no_failure(self):
        said, calls = self.reset(tar_exit=1)
        self.assertIn("Restore-VMCheckpoint", calls, said)
        self.assertEqual(len(fake_guest.copies(self.temp)), 1, said)

    def test_a_copy_that_fails_wipes_nothing_and_says_how_to_go_on(self):
        for why, expected, how in (("the VM's side", "failed (exit", {"tar_exit": 2}), ("a cut stream", "checksum", {"fail": "cut"}),
                                   ("a full disk", "not expandable", {"disk": "full"}),
                                   ("no answer", "does not answer", {"fail": "down", "go_on": "y"})):
            with self.subTest(why):
                said, calls = self.reset(**how)
                self.assert_nothing_wiped(said, calls)
                self.assertIn("nothing is wiped", said)
                self.assertIn(expected, said)
                self.assertIn('vm.ps1" box -WithoutCopy', said)
                self.assertEqual(list((self.temp / "home" / ".rs-ai" / "vm-copies").glob("*.part")), [])

    def test_without_a_copy_it_says_what_is_lost_and_still_asks(self):
        said, calls = self.reset(typed="no", without=True)
        self.assertIn("lost for good: the chat transcripts", said)
        self.assertIn("asked Type box to reset it", calls)
        self.assert_nothing_wiped(said, calls)
        said, calls = self.reset(without=True, fail="down", go_on="y")
        self.assertIn("Restore-VMCheckpoint", calls, said)
        self.assertEqual(fake_guest.copies(self.temp), [])

    # Each way the check for work that is not on GitHub can be incomplete, and what the user is told
    INCOMPLETE = (
        ("the VM does not answer", {"fail": "down"}),
        ("made-up start failure", {"state": "NoStart"}),
        ("it ended early", {"fail": "early"}),
        ("dev/broken: could not be checked", {"files": {**fake_guest.TAKEN, "dev/broken/.git/HEAD": ""}}),
    )

    def test_an_incomplete_check_keeps_the_vm_by_default(self):
        for told, how in self.INCOMPLETE:
            for go_on in ("", "n"):
                with self.subTest(told, go_on=go_on):
                    said, calls = self.reset(go_on=go_on, **how)
                    self.assertIn(told, said)
                    self.assertIn("is incomplete", said)
                    self.assertIn("Nothing changed.", said)
                    self.assertNotIn("All work in git repos is on GitHub", said)
                    self.assertNotIn("asked Type box to reset it", calls, said)
                    self.assert_nothing_wiped(said, calls)

    def test_the_user_can_go_on_after_an_incomplete_check(self):
        for told, how in self.INCOMPLETE:
            with self.subTest(told):
                said, calls = self.reset(go_on="y", without=True, **how)
                self.assertLess(calls.index("asked Go on anyway? (y/N)"), calls.index("asked Type box to reset it"), said)
                self.assertIn("Restore-VMCheckpoint", calls, said)
                # A VM that could not be started is off already
                self.assertEqual("Stop-VM" in calls, how.get("state") != "NoStart", calls)

    def test_going_on_still_needs_the_typed_name(self):
        said, calls = self.reset(typed="no", go_on="y", fail="early")
        self.assertIn("asked Type box to reset it", calls, said)
        self.assert_nothing_wiped(said, calls)

    def test_a_complete_check_asks_only_for_the_name(self):
        said, calls = self.reset()
        self.assertEqual([call for call in calls if call.startswith("asked")],
                         ["asked Type box to reset it", "asked Press Enter to close"], said)

    def test_a_vm_that_is_off_is_started_for_the_copy(self):
        said, calls = self.reset(state="Off")
        self.assertIn("Start-VM", calls)
        self.assertEqual(len(fake_guest.copies(self.temp)), 1, said)


if __name__ == "__main__":
    unittest.main()
