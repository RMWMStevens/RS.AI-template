"""The terminal profiles that setup-vm.ps1 writes, and what it stores for update_pc.py. A copy of the script runs on a VM that is there,
with stand-ins for everything that would touch the PC, in a home folder, a ProgramData and an RS.AI of its own. The stand-ins go
into the copy, so that its own folder is that of the throwaway RS.AI."""
import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_vm_remove import powershell

ADDON = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ADDON.parents[1] / "hooks" / "tests"))
from git_fixture import load  # noqa: E402

MAIN = "$script:Given = $PSBoundParameters\n"
STAND_INS = r"""
$script:MadeVM = $false
function Test-Account { }
function Get-CimInstance($Class) {
    if ($Class -eq 'Win32_ComputerSystem') {
        return [pscustomobject]@{ TotalPhysicalMemory = [double]$env:RS_TEST_PC_MEMORY; HypervisorPresent = $true; UserName = '' }
    }
    return [pscustomobject]@{ VirtualizationFirmwareEnabled = $true }
}
function Get-ItemProperty($Path) { [pscustomobject]@{ EditionID = 'Professional' } }
function Get-Command {
    if ($args[0] -in 'ssh.exe', 'ssh-keygen.exe', 'curl.exe') { return [pscustomobject]@{ Source = $args[0] } }
    Microsoft.PowerShell.Core\Get-Command @args
}
function Enable-HyperV { }
function Get-ScheduledTask { }
$script:MemoryMaximum = [double]$env:RS_TEST_CURRENT_MAXIMUM
function Get-VM {
    if ($env:RS_TEST_NEW_VM -and -not $script:MadeVM) { return }
    [pscustomobject]@{ Name = 'agent-vm'; Path = "$Root\agent-vm"; Notes = 'ready'; State = 'Running';
        MemoryAssigned = 4GB; MemoryMaximum = $script:MemoryMaximum }
}
function Get-Volume { [pscustomobject]@{ SizeRemaining = 100GB } }
function Get-Image { return 'image' }
function New-SystemDisk($raw) {
    $script:MadeVM = $true
    [IO.File]::WriteAllText((Join-Path $Folder 'system.vhdx'), 'disk')
    return Join-Path $Folder 'system.vhdx'
}
function Set-Network { }
function New-SeedDisk { return Join-Path $Folder 'seed.vhdx' }
function New-Machine($disk, $seed) { $script:MemoryMaximum = $MaxMemoryGB * 1GB }
function Set-VMMemory($VMName, $MaximumBytes) {
    $script:MemoryMaximum = $MaximumBytes
}
function Set-Wall { }
function Wait-Guest { }
function Save-Clean { }
function Start-VM { }
function Test-Wall { if ($env:RS_TEST_FAIL) { throw 'the wall is open' } }
function Invoke-Guest($user, $command) { [pscustomobject]@{ Code = $(if ($command -like 'test -x*') { [int]$env:RS_TEST_CLAUDE } else { 0 }); Text = '' } }
function Get-VMNetworkAdapterExtendedAcl { 1..11 | ForEach-Object { [pscustomobject]@{ Weight = $_ } } }
function Remove-VMNetworkAdapterExtendedAcl { process { } }
function netsh.exe { }
function Get-NetFirewallRule { }
function Remove-NetFirewallRule { process { } }
function Add-Shortcuts { Add-Profiles }
"""
HARNESS = r"""
param($Script, $Temp)
$ErrorActionPreference = 'Stop'
Set-Variable -Name HOME -Value (Join-Path $Temp 'home') -Force -Scope Global
$env:ProgramData = Join-Path $Temp 'programdata'
$env:LOCALAPPDATA = Join-Path $Temp 'local'
$env:SystemDrive = 'C:'
if (-not $HOME.StartsWith($Temp)) { throw 'the home folder is not the temp one' }
$options = @{ Claude = $true; Node = $true; Android = $true }
if ($env:RS_TEST_MAX_MEMORY) { $options.MaxMemoryGB = [int]$env:RS_TEST_MAX_MEMORY }
if ($env:RS_TEST_START_MEMORY) { $options.StartMemoryGB = [int]$env:RS_TEST_START_MEMORY }
$global:LASTEXITCODE = 0
& $Script @options
exit $LASTEXITCODE
"""
UPDATE = 'cmd.exe /s /c "powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{rs}/addons/vm/tab-start.ps1" & {ssh}"'
SSH = """ssh.exe -t agent-vm "cd ~/dev/RS.AI && exec bash -lc '{}'\""""


@unittest.skipUnless(powershell(), "no PowerShell: dotnet tool install --global powershell --version 7.6.11")
class ProfileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()
        self.addon = self.temp / "rs" / "addons" / "vm"
        self.addon.mkdir(parents=True)
        for name in ("vm.ps1", "vm_copy.ps1", "wake.cmd", "update_pc.py", "phones.ps1", "guest-setup.sh", "first-steps.sh",
                     "idle-off.sh", "ensure-dotnet.sh", "builder-repos.sh", "guest-phones.sh"):
            shutil.copy2(ADDON / name, self.addon / name)
        (self.temp / "rs" / "settings").mkdir()
        (self.temp / "rs" / "settings" / "vibe.png").write_bytes(b"logo")
        script = (ADDON / "setup-vm.ps1").read_text(encoding="utf-8")
        self.assertEqual(script.count(MAIN), 1)
        (self.addon / "setup-vm.ps1").write_text(script.replace(MAIN, STAND_INS + MAIN), encoding="utf-8")
        (self.temp / "harness.ps1").write_text(HARNESS, encoding="utf-8")
        (self.temp / "programdata" / "rs-vm" / "agent-vm").mkdir(parents=True)
        (self.temp / "programdata" / "rs-vm" / "agent-vm" / "system.vhdx").write_text("disk", encoding="utf-8")
        self.record = self.temp / "programdata" / "rs-vm" / "last-run.json"

    def full_setup(self):
        rules = self.temp / "home" / ".claude" / "rules" / "rs-ai"
        rules.mkdir(parents=True)
        (rules / "core.md").write_text(f"RS.AI folder: `{(self.temp / 'rs').as_posix()}`\n\n# Rules\n", encoding="utf-8")

    def run_setup(self, claude=True, fail=False, new=False, max_memory=12, pc_memory=32, current_maximum=10,
                  record_options=None, record_text=None, start_memory=None):
        """Returns the exit code, what it printed, and each profile's command line by name."""
        if record_text is not None:
            self.record.write_text(record_text, encoding="utf-8")
        elif record_options is not None:
            self.record.write_text(json.dumps({"files": {}, "options": record_options}), encoding="utf-8")
        else:
            self.record.unlink(missing_ok=True)
        done = subprocess.run([powershell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                               str(self.temp / "harness.ps1"), str(self.addon / "setup-vm.ps1"), str(self.temp)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                              env={**os.environ, "DOTNET_ROLL_FORWARD": "Major", "NO_COLOR": "1",
                                   "RS_TEST_CLAUDE": "0" if claude else "1", "RS_TEST_FAIL": "1" if fail else "",
                                   "RS_TEST_NEW_VM": "1" if new else "", "RS_TEST_MAX_MEMORY": "" if max_memory is None else str(max_memory),
                                   "RS_TEST_START_MEMORY": "" if start_memory is None else str(start_memory),
                                   "RS_TEST_PC_MEMORY": str(pc_memory * 1024**3),
                                   "RS_TEST_CURRENT_MAXIMUM": str(current_maximum * 1024**3)})
        written = self.temp / "local" / "Microsoft" / "Windows Terminal" / "Fragments" / "rs-vm" / "agent-vm.json"
        profiles = json.loads(written.read_text(encoding="utf-8"))["profiles"] if written.exists() else []
        self.icons = {p["name"]: p.get("icon") for p in profiles}
        return done.returncode, done.stdout + done.stderr, {p["name"]: p["commandline"] for p in profiles}

    def commands(self):
        return (("VM Claude", "claude"), ("VM Vibe", "vibe"),
                ("VM Autopilot", "claude --model sonnet --effort high /rs:autopilot"))

    def test_the_program_profiles_update_the_pc_before_ssh(self):
        self.full_setup()
        code, said, profiles = self.run_setup()
        self.assertEqual(code, 0, said)
        rs = (self.temp / "rs").as_posix()
        self.assertEqual(profiles, {"agent-vm": "ssh.exe agent-vm",
                                    **{name: UPDATE.format(rs=rs, ssh=SSH.format(run)) for name, run in self.commands()}})

    def test_the_autopilot_comes_first_and_vibe_has_its_logo(self):
        code, said, profiles = self.run_setup()
        self.assertEqual(code, 0, said)
        self.assertEqual(list(profiles), ["agent-vm", "VM Autopilot", "VM Claude", "VM Vibe"])
        self.assertEqual(self.icons["VM Claude"], "%USERPROFILE%/.local/bin/claude.exe")
        self.assertEqual(Path(self.icons["VM Vibe"]).read_bytes(), b"logo")

    def test_without_vibes_logo_the_vibe_profile_has_no_icon(self):
        (self.temp / "rs" / "settings" / "vibe.png").unlink()
        code, said, profiles = self.run_setup()
        self.assertEqual(code, 0, said)
        self.assertEqual(list(profiles), ["agent-vm", "VM Autopilot", "VM Claude", "VM Vibe"])
        self.assertIsNone(self.icons["VM Vibe"])
        self.assertEqual(self.icons["VM Claude"], "%USERPROFILE%/.local/bin/claude.exe")

    def test_without_the_full_setup_the_profiles_only_run_ssh(self):
        code, said, profiles = self.run_setup()
        self.assertEqual(code, 0, said)
        self.assertEqual(profiles, {"agent-vm": "ssh.exe agent-vm", **{name: SSH.format(run) for name, run in self.commands()}})

    def test_a_vm_without_claude_gets_the_plain_profile_only(self):
        self.full_setup()
        code, said, profiles = self.run_setup(claude=False)
        self.assertEqual((code, profiles), (0, {"agent-vm": "ssh.exe agent-vm"}), said)

    def test_a_run_that_fails_stores_nothing(self):
        code, said, _ = self.run_setup(fail=True)
        self.assertNotEqual(code, 0, said)
        self.assertFalse(self.record.exists())

    def test_a_vm_that_was_there_ends_with_what_was_checked(self):
        code, said, _ = self.run_setup()
        self.assertEqual(code, 0, said)
        self.assertIn("DONE. The VM 'agent-vm' was there already: it keeps your sign-ins and work, and has the programs "
                      "that the switches of this run ask for. What it can reach was tested again, and its terminal profiles "
                      "and shortcuts on this PC were written again: close every Windows Terminal window to load them.", said)
        self.assertNotIn("first-steps", said)
        # the re-run raises the existing 10 GB maximum to the requested 12 GB
        self.assertIn("Memory: 4 GB now, 12 GB at most. Disk: ", said)

    def test_a_new_vm_ends_with_the_first_steps(self):
        code, said, _ = self.run_setup(new=True)
        self.assertEqual(code, 0, said)
        self.assertIn("DONE. The VM runs. Close every Windows Terminal window, open it again, choose 'agent-vm' under "
                      "the arrow next to the +, and type: first-steps", said)
        self.assertNotIn("was there already", said)
        self.assertIn("Memory: 4 GB now, 12 GB at most. Disk: ", said)

    def test_what_a_run_stores_is_what_update_pc_reads(self):
        code, said, _ = self.run_setup()
        self.assertEqual(code, 0, said)
        stored = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertEqual(stored["options"], {"Claude": True, "Node": True, "Android": True, "MaxMemoryGB": 12})
        with mock.patch.dict(os.environ, ProgramData=str(self.temp / "programdata")):
            update_pc = load("update_pc_of_profiles", self.addon / "update_pc.py")
            self.assertEqual(update_pc.admin_command(), "")
            (self.addon / "vm.ps1").write_text("changed\n", encoding="utf-8")
            self.assertIn('setup-vm.ps1" -Claude -Node -Android -MaxMemoryGB 12\n',
                          update_pc.admin_command())

    def test_the_default_is_half_the_pc_memory_with_a_16_gb_cap(self):
        for pc_memory, expected in ((16, 8), (32, 16), (64, 16)):
            with self.subTest(pc_memory=pc_memory):
                code, said, _ = self.run_setup(new=True, max_memory=None, pc_memory=pc_memory)
                self.assertEqual(code, 0, said)
                self.assertIn(f"Memory: 4 GB now, {expected} GB at most. Disk: ", said)
                stored = json.loads(self.record.read_text(encoding="utf-8"))
                self.assertEqual(stored["options"]["MaxMemoryGB"], expected)

    def test_an_explicit_value_wins_over_the_remembered_value_and_the_cap(self):
        code, said, _ = self.run_setup(max_memory=20, pc_memory=64, record_options={"MaxMemoryGB": 8})
        self.assertEqual(code, 0, said)
        self.assertIn("Memory: 4 GB now, 20 GB at most. Disk: ", said)
        stored = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertEqual(stored["options"]["MaxMemoryGB"], 20)

    def test_a_remembered_value_wins_over_the_computed_default(self):
        code, said, _ = self.run_setup(max_memory=None, record_options={"MaxMemoryGB": 12})
        self.assertEqual(code, 0, said)
        self.assertIn("Memory: 4 GB now, 12 GB at most. Disk: ", said)
        stored = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertEqual(stored["options"]["MaxMemoryGB"], 12)

    def test_a_record_without_a_memory_value_uses_the_default_on_an_existing_vm(self):
        code, said, _ = self.run_setup(max_memory=None, record_options={"Claude": True, "Node": True, "Android": True})
        self.assertEqual(code, 0, said)
        self.assertIn("Memory: 4 GB now, 16 GB at most. Disk: ", said)

    def test_an_unreadable_record_stops_with_the_cause_and_a_fix_message(self):
        code, said, _ = self.run_setup(max_memory=None, record_text="not JSON")
        self.assertNotEqual(code, 0, said)
        self.assertIn(f"{self.record} could not be read (", said)
        self.assertIn("Remove it, and run setup-vm.ps1 again", said)

    def test_a_zero_start_and_maximum_stop_on_an_existing_vm(self):
        code, said, _ = self.run_setup(start_memory=0, max_memory=0)
        self.assertNotEqual(code, 0, said)
        self.assertIn("the VM starts with 0 GB, less than the minimum of 2 GB. Give a higher -StartMemoryGB.", said)
        self.assertFalse(self.record.exists())

    def test_a_start_of_1_gb_stops_as_the_vm_takes_2_gb_at_least(self):
        code, said, _ = self.run_setup(start_memory=1)
        self.assertNotEqual(code, 0, said)
        self.assertIn("the VM starts with 1 GB, less than the minimum of 2 GB. Give a higher -StartMemoryGB.", said)

    def test_a_start_value_above_the_maximum_stops_with_a_fix_message(self):
        code, said, _ = self.run_setup(max_memory=None, pc_memory=7)
        self.assertNotEqual(code, 0, said)
        self.assertIn("the VM starts with 4 GB, more than its maximum of 3 GB. "
                      "Give a lower -StartMemoryGB or a higher -MaxMemoryGB.", said)

    def test_a_rerun_never_lowers_the_existing_maximum(self):
        code, said, _ = self.run_setup(max_memory=8, current_maximum=16)
        self.assertEqual(code, 0, said)
        self.assertIn("Memory: 4 GB now, 16 GB at most. Disk: ", said)
        stored = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertEqual(stored["options"]["MaxMemoryGB"], 8)
        # The run records the files that update_pc.py compares
        self.assertEqual(sorted(stored["files"]), sorted(load("update_pc_for_profiles", ADDON / "update_pc.py").RECORDED))

    def test_an_invalid_remembered_value_stops_with_a_fix_message(self):
        code, said, _ = self.run_setup(max_memory=None, record_options={"MaxMemoryGB": "8; calc"})
        self.assertNotEqual(code, 0, said)
        self.assertIn("invalid MaxMemoryGB", said)
        self.assertIn("Remove it, and run setup-vm.ps1 again", said)


if __name__ == "__main__":
    unittest.main()
