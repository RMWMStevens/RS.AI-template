"""Runs `setup-vm.ps1 -Remove` and `-Rebuild` in a home folder and a ProgramData of its own, with stand-ins for everything that
would touch the PC.

The script's functions are loaded first, then the stand-ins, then the script runs without those functions. So it computes its own
paths, from the temp folders, and every command of Hyper-V, the network and the tasks is a stand-in that writes what it was asked.
The copy of the VM's records is a stand-in too (test_vm_copy.py runs the real one), except in one test."""
import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import fake_guest

SCRIPT = Path(__file__).resolve().parents[1] / "setup-vm.ps1"


def powershell():
    """PowerShell, or None. own_home.py puts the .NET tools of the real home folder on PATH."""
    # Windows PowerShell first: the script is written for it
    return (shutil.which("powershell") if os.name == "nt" else None) or shutil.which("pwsh")


HARNESS = r"""
param($Script, $Temp, $VmName, $Fail, $Typed, $GivenName, $Mode, $CopyKind)
$ErrorActionPreference = 'Stop'
Set-Variable -Name HOME -Value (Join-Path $Temp 'home') -Force -Scope Global
$env:ProgramData = Join-Path $Temp 'programdata'
$env:LOCALAPPDATA = Join-Path $Temp 'local'
$env:SystemDrive = 'C:'
if (-not $HOME.StartsWith($Temp)) { throw 'the home folder is not the temp one' }

$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Script, [ref]$null, [ref]$errors)
if ($errors) { throw "setup-vm.ps1 does not parse: $($errors[0])" }
$functions = $ast.FindAll({ $args[0] -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $false)
$main = [IO.File]::ReadAllText($Script)
foreach ($f in $functions | Sort-Object { $_.Extent.StartOffset } -Descending) {
    . ([scriptblock]::Create($f.Extent.Text))
    $main = $main.Remove($f.Extent.StartOffset, $f.Extent.EndOffset - $f.Extent.StartOffset)
}
$copy = Join-Path $Temp 'main.ps1'
[IO.File]::WriteAllText($copy, $main)
Copy-Item (Join-Path (Split-Path $Script) 'phones.ps1') $Temp  # the copy loads it from its own folder
Copy-Item (Join-Path (Split-Path $Script) 'vm_copy.ps1') $Temp
if ($CopyKind -ne 'real') {
    Add-Content -LiteralPath (Join-Path $Temp 'vm_copy.ps1') -Value @'
function Save-VmCopy($name, $ssh) { Log "copy $name from $($ssh[-1])" }
function Start-VmForCopy($name, $ssh) { $true }
'@
}

$global:calls = Join-Path $Temp 'calls.txt'
$global:vm = $VmName
$global:fail = $Fail
$global:typed = $Typed
function global:Log($what) {
    Add-Content -LiteralPath $global:calls -Value $what
    if ($global:fail -and $what.StartsWith($global:fail)) { throw "stopped at $what" }
}
function Test-Account { }
function Get-Desktop { Join-Path $HOME 'Desktop' }
function Read-Host($prompt) { Log "asked $prompt"; $global:typed }
function python { Log "python $($args -join ' ')"; $global:LASTEXITCODE = [int]($global:fail -eq 'python-exit') }
function Get-VM {
    param($Name)
    if ($global:vm) { [pscustomobject]@{ Name = $global:vm; Path = "$(Join-Path $env:ProgramData 'rs-vm')\$global:vm"; State = 'Running'; Status = '' } }
}
function Stop-VM { Log 'Stop-VM' }
function Get-VMSnapshot { 'Clean' }
function Remove-VMSnapshot { process { Log 'Remove-VMSnapshot' } }
function Get-VMHardDiskDrive { [pscustomobject]@{ Path = "$(Join-Path $env:ProgramData 'rs-vm')\$global:vm\system.vhdx" } }
function Remove-VM { Log "Remove-VM $global:vm"; $global:vm = '' }
# What a run removed stays removed for the next one: its stand-in finds nothing then
$global:gone = Join-Path $Temp 'gone.txt'
function global:Test-Gone($what) { (Test-Path -LiteralPath $global:gone) -and @(Get-Content -LiteralPath $global:gone) -contains $what }
function global:Set-Gone($what) { Add-Content -LiteralPath $global:gone -Value $what }
function Get-VMSwitch { if (-not (Test-Gone 'switch')) { 'rs-vm' } }
function Remove-VMSwitch { process { Log "Remove-VMSwitch $_"; Set-Gone 'switch' } }
function Get-NetNat { if (-not (Test-Gone 'nat')) { 'rs-vm' } }
function Remove-NetNat { process { Log "Remove-NetNat $_"; Set-Gone 'nat' } }
function Get-ScheduledTask { param($TaskName) if (-not (Test-Gone $TaskName)) { $TaskName } }
function Unregister-ScheduledTask { param($TaskName, [switch]$Confirm) Log "Unregister-ScheduledTask $TaskName"; Set-Gone $TaskName }
function Stop-ScheduledTask { param($TaskName) }
function netsh.exe {
    $global:LASTEXITCODE = 0
    if ($args -contains 'show') { if (-not (Test-Gone 'port')) { '10.77.0.1       15555       127.0.0.1       15555' }; return }
    Log "netsh $($args[2]) $($args[5])"
    Set-Gone 'port'
}
function Get-NetFirewallRule { param($Name) if (-not (Test-Gone $Name)) { $Name } }
function Remove-NetFirewallRule { process { Log "Remove-NetFirewallRule $_"; Set-Gone $_ } }
function fakeadb {
    $global:LASTEXITCODE = 0
    Log "adb $($args -join ' ')"
    if ($args[0] -eq 'devices') { "PHONE`tdevice" }
}
function Start-Sleep { }
if ($Fail -eq 'no-hyperv') {
    # A PC without the Hyper-V commands, also when this one has them
    function Get-Command { param($Name) if ($Name -notlike 'Get-VM*') { Microsoft.PowerShell.Core\Get-Command $Name -ErrorAction SilentlyContinue } }
    function Get-VM { throw 'there is no Hyper-V' }
    function Get-VMSwitch { throw 'there is no Hyper-V' }
}

$options = @{ Remove = $true }
if ($Mode -like '*rebuild*') {
    # A rebuild goes on to make the new VM: it stops where it looks at the disk for that
    function Test-Pc { }
    function Enable-HyperV { }
    function Get-RunHashes { @{} }
    function Get-Volume { Log 'new VM'; exit 0 }
    function Invoke-Guest($user, $command, $seconds) {
        if ($command -like '*save-queue*') { Log "save-queue as $user" }
        [pscustomobject]@{ Code = [int]($global:fail -eq 'queue-exit'); Text = 'the push failed' }
    }
    $options = @{ Rebuild = $true }
}
if ($Mode -like '*without*') { $options.WithoutCopy = $true }
if ($GivenName) { $options.Name = $GivenName }
$global:LASTEXITCODE = 0
& $copy @options
exit $LASTEXITCODE  # the script's own `exit` ends only the script here
"""


@unittest.skipUnless(powershell(), "no PowerShell: dotnet tool install --global powershell --version 7.6.11")
class RemoveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()
        (self.temp / "harness.ps1").write_text(HARNESS, encoding="utf-8")

    def made(self, name="box"):
        """What a setup of a VM with this name leaves on the PC, next to things of the user's own."""
        (self.temp / "gone.txt").unlink(missing_ok=True)
        home, root = self.temp / "home", self.temp / "programdata" / "rs-vm"
        files = {
            home / ".ssh" / "rs-vm": "key", home / ".ssh" / "rs-vm.pub": "key", home / ".ssh" / "rs-vm-known-hosts": "host",
            home / ".ssh" / "other": "mine",
            home / ".ssh" / "config": (f"Host mine\n  HostName example.org\n\nHost {name}\n  HostName 10.77.0.2\n  User agent\n"
                                       f"Match originalhost {name} exec \"wake.cmd\"\n"),
            home / ".rs-ai" / "vms.txt": f"elsewhere\n{name}\n",
            home / "Desktop" / f"Reset {name}.lnk": "link", home / "Desktop" / f"Pictures {name}.lnk": "link",
            home / "Desktop" / "Mine.lnk": "mine",
            self.temp / "local" / "Microsoft" / "Windows Terminal" / "Fragments" / "rs-vm" / f"{name}.json": "{}",
            root / "debian.raw": "image", root / "wake.cmd": "wake", root / "vm.ps1": "reset", root / name / "system.vhdx": "disk",
            root / "phones.ps1": "devices", home / ".ssh" / "rs-vm-adbkey": "key", home / ".ssh" / "rs-vm-adbkey.pub": "key",
            self.temp / "local" / "rs-vm" / "phones-problem.txt": "problem",
            root / "phones.json": json.dumps({"adb": str(self.temp / "adb.ps1"), "guest": "10.77.0.2",
                                              "phones": [{"serial": "PHONE", "model": "m", "port": 15555}]}),
        }
        (self.temp / "adb.ps1").write_text("fakeadb @args\n", encoding="utf-8")
        for path, text in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def remove(self, vm="box", typed="box", fail="", name="", mode="remove", copy="", env=None):
        """Returns the exit code, what it printed and what it asked of the stand-ins."""
        (self.temp / "calls.txt").unlink(missing_ok=True)
        done = subprocess.run([powershell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                               str(self.temp / "harness.ps1"), str(SCRIPT), str(self.temp), vm, fail, typed, name, mode, copy],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                              env=env or {**os.environ, "DOTNET_ROLL_FORWARD": "Major", "NO_COLOR": "1"})
        calls = self.temp / "calls.txt"
        return done.returncode, done.stdout + done.stderr, calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []

    def files(self):
        return sorted(p.relative_to(self.temp).as_posix() for folder in ("home", "programdata", "local")
                      for p in (self.temp / folder).rglob("*") if p.is_file())

    def removed(self, calls):
        return [c for c in calls if not c.startswith("asked ")]

    def of_the_vm(self, calls):
        """What was done to the VM or its files. A rebuild first ends the task that goes on after a restart, and saves the
        queue, which takes nothing from the VM."""
        return [c for c in self.removed(calls) if c not in ("Unregister-ScheduledTask RS VM setup", "save-queue as agent")]

    def assert_all_gone(self):
        self.assertEqual(self.files(), ["home/.rs-ai/vms.txt", "home/.ssh/config", "home/.ssh/other", "home/Desktop/Mine.lnk"])
        self.assertFalse((self.temp / "programdata" / "rs-vm").exists())
        self.assertFalse((self.temp / "local" / "Microsoft" / "Windows Terminal" / "Fragments" / "rs-vm").exists())
        self.assertFalse((self.temp / "local" / "rs-vm").exists())
        self.assertEqual((self.temp / "home" / ".rs-ai" / "vms.txt").read_text(encoding="utf-8"), "elsewhere\n")
        config = (self.temp / "home" / ".ssh" / "config").read_text(encoding="utf-8")
        self.assertIn("Host mine", config)
        self.assertNotIn("10.77.0.2", config)
        self.assertNotIn("originalhost", config)

    def test_a_wrong_name_removes_nothing(self):
        self.made()
        before = self.files()
        code, said, calls = self.remove(typed="bax")
        self.assertEqual(code, 1, said)
        self.assertIn("nothing was removed", said)
        self.assertIn("not on GitHub", said)
        self.assertEqual(self.removed(calls), [])
        self.assertEqual(self.files(), before)

    def test_another_name_than_that_of_the_vm_removes_nothing(self):
        self.made()
        before = self.files()
        code, said, calls = self.remove(name="other", typed="other")
        self.assertEqual(code, 1, said)
        self.assertIn("'box'", said)
        self.assertEqual(calls, [])
        self.assertEqual(self.files(), before)

    def test_removes_everything_and_stores_no(self):
        self.made()
        code, said, calls = self.remove()
        self.assertEqual(code, 0, said)
        self.assert_all_gone()
        self.assertEqual(calls[0], "asked Type box to remove it")
        # The copy of its records comes before anything goes
        self.assertEqual(calls[1], "copy box from agent@10.77.0.2")
        self.assertIn(".rs-ai", said)
        for call in ("Unregister-ScheduledTask RS VM setup", "Unregister-ScheduledTask RS VM start", "Stop-VM", "Remove-VMSnapshot",
                     "Remove-VM box", "Remove-NetNat rs-vm", "Remove-VMSwitch rs-vm", "Unregister-ScheduledTask RS VM phones",
                     "adb -s PHONE usb", "adb kill-server", "netsh delete listenport=15555", "Remove-NetFirewallRule rs-vm-phones"):
            self.assertIn(call, calls)
        # The wake task goes first, so a connection cannot turn the VM on again halfway
        self.assertLess(calls.index("Unregister-ScheduledTask RS VM start"), calls.index("Stop-VM"))
        self.assertRegex(calls[-1], r"^python -I .*unattended\.py answer no$")
        self.assertIn("still names: elsewhere", said)

    def test_a_second_run_finishes_a_run_that_stopped(self):
        # Where it stopped, whether the VM is still there then, and the name the next run asks for. After the last stop nothing of
        # the VM is left, so it asks for the default name
        for stop, vm, asked in (("Remove-VM box", "box", "box"), ("Remove-NetNat", "", "box"), ("python", "", "agent-vm")):
            with self.subTest(stop=stop):
                self.made()
                code, said, _ = self.remove(fail=stop)
                self.assertNotEqual(code, 0, said)
                code, said, calls = self.remove(vm=vm, typed=asked)
                self.assertEqual(code, 0, said)
                self.assert_all_gone()
                self.assertRegex(calls[-1], r"answer no$")

    def test_a_copy_that_fails_removes_nothing_and_says_how_to_go_on(self):
        for mode, option in (("remove", "-Remove"), ("rebuild", "-Rebuild")):
            with self.subTest(mode):
                self.made()
                before = self.files()
                code, said, calls = self.remove(mode=mode, fail="copy")
                self.assertEqual(code, 1, said)
                self.assertEqual(self.of_the_vm(calls), ["copy box from agent@10.77.0.2"], said)
                self.assertEqual(self.files(), before)
                self.assertIn("nothing was removed", said)
                self.assertIn(f'" {option} -WithoutCopy', said)

    def test_without_a_copy_it_says_what_is_lost_too_and_still_asks(self):
        for mode in ("remove without", "rebuild without"):
            with self.subTest(mode):
                self.made()
                before = self.files()
                code, said, calls = self.remove(mode=mode, typed="bax")
                self.assertEqual(code, 1, said)
                self.assertIn("lost too", said)
                self.assertEqual(self.of_the_vm(calls), [])
                self.assertEqual(self.files(), before)
                code, said, calls = self.remove(mode=mode)
                self.assertEqual(code, 0, said)
                self.assertIn("Remove-VM box", calls)
                self.assertFalse([c for c in calls if c.startswith("copy ")], calls)

    def test_a_rebuild_copies_the_records_before_it_removes_the_vm(self):
        self.made()
        code, said, calls = self.remove(mode="rebuild")
        self.assertEqual(code, 0, said)
        self.assertLess(calls.index("copy box from agent@10.77.0.2"), calls.index("Stop-VM"), said)
        self.assertLess(calls.index("Remove-VM box"), calls.index("new VM"))

    def test_a_rebuild_saves_the_queue_first_and_goes_on_when_that_fails(self):
        for fail, said_of_it in (("", ""), ("queue-exit", "Queue NOT saved: the push failed")):
            with self.subTest(fail=fail):
                self.made()
                code, said, calls = self.remove(mode="rebuild", fail=fail)
                self.assertEqual(code, 0, said)
                self.assertLess(calls.index("save-queue as agent"), calls.index("copy box from agent@10.77.0.2"), said)
                self.assertIn(said_of_it, said)
                self.assertIn("Remove-VM box", calls)

    def test_a_rebuild_without_adb_puts_the_test_devices_back_to_usb_only(self):
        self.made()
        code, said, calls = self.remove(mode="rebuild")
        self.assertEqual(code, 0, said)
        for call in ("Unregister-ScheduledTask RS VM phones", "adb -s PHONE usb", "adb kill-server"):
            self.assertIn(call, calls, said)
        self.assertLess(calls.index("copy box from agent@10.77.0.2"), calls.index("adb -s PHONE usb"), said)

    @unittest.skipIf(os.name == "nt", "the stand-in for ssh.exe runs on Linux only")
    def test_removal_leaves_the_copy_it_made(self):
        self.made()
        fake_guest.build(self.temp, fake_guest.TAKEN)
        code, said, calls = self.remove(copy="real", env=fake_guest.environment(self.temp))
        self.assertEqual(code, 0, said)
        self.assertIn("Remove-VM box", calls)
        [copy] = fake_guest.copies(self.temp)
        self.assertEqual(fake_guest.members(copy), fake_guest.TAKEN)
        self.assertEqual((self.temp / "home" / ".rs-ai" / "vms.txt").read_text(encoding="utf-8"), "elsewhere\n")

    def test_says_what_to_run_when_the_answer_is_not_stored(self):
        self.made()
        code, said, _ = self.remove(fail="python-exit")
        self.assertEqual(code, 1, said)
        self.assertIn("unattended.py answer no", said)

    def test_another_name_than_what_is_left_removes_nothing(self):
        self.made()
        before = self.files()
        code, said, calls = self.remove(vm="", name="bax", typed="bax")
        self.assertEqual(code, 1, said)
        self.assertIn("'box'", said)
        self.assertEqual(calls, [])
        self.assertEqual(self.files(), before)

    def test_with_no_vm_left_it_does_not_speak_of_work_in_it(self):
        self.made()
        code, said, _ = self.remove(vm="")
        self.assertEqual(code, 0, said)
        self.assertIn("There is no VM any more", said)
        self.assertNotIn("not on GitHub", said)
        self.assert_all_gone()

    def test_without_the_commands_of_hyper_v(self):
        """A setup that stopped at the restart, or Hyper-V turned off since: the rest still goes."""
        self.made()
        code, said, calls = self.remove(vm="", fail="no-hyperv")
        self.assertEqual(code, 0, said)
        self.assert_all_gone()
        self.assertNotIn("Remove-VMSwitch rs-vm", calls)
        self.assertIn("Remove-NetNat rs-vm", calls)

    def test_two_known_names_and_no_vm_need_the_name(self):
        self.made()
        (self.temp / "programdata" / "rs-vm" / "older").mkdir()
        before = self.files()
        code, said, calls = self.remove(vm="")
        self.assertEqual(code, 1, said)
        self.assertIn("-Name", said)
        self.assertEqual(calls, [])
        self.assertEqual(self.files(), before)
        code, said, _ = self.remove(vm="", name="box")
        self.assertEqual(code, 0, said)
        self.assert_all_gone()


if __name__ == "__main__":
    unittest.main()
