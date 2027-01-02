"""The test devices of the VM on the PC's side: phones.ps1, and the functions of setup-vm.ps1 that use it. They run with stand-ins
for adb, Windows' port rule, the firewall, Hyper-V and the tasks, in a home folder and a ProgramData of their own."""
import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_vm_remove import powershell

ADDON = Path(__file__).resolve().parents[1]

# Loads phones.ps1 and the functions of setup-vm.ps1, without its main part, from a folder of their own, so that $PSScriptRoot is
# that folder. Then the stand-ins. A test's body puts what it wants to check in $result.
HARNESS = r"""
param($Addon, $Temp, $Body)
$ErrorActionPreference = 'Stop'
Set-Variable -Name HOME -Value (Join-Path $Temp 'home') -Force -Scope Global
$env:ProgramData = Join-Path $Temp 'programdata'
$env:LOCALAPPDATA = Join-Path $Temp 'local'
if (-not $HOME.StartsWith($Temp)) { throw 'the home folder is not the temp one' }
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $Addon 'setup-vm.ps1'), [ref]$null, [ref]$errors)
if ($errors) { throw "setup-vm.ps1 does not parse: $($errors[0])" }
$functions = $ast.FindAll({ $args[0] -is [System.Management.Automation.Language.FunctionDefinitionAst] -or
    ($args[0] -is [System.Management.Automation.Language.AssignmentStatementAst] -and
    $args[0].Left.VariablePath.UserPath -eq 'GuestScripts') }, $false)
[IO.File]::WriteAllText((Join-Path $Addon 'functions.ps1'), (@($functions | ForEach-Object { $_.Extent.Text }) -join "`n"))
. (Join-Path $Addon 'functions.ps1')
. (Join-Path $Addon 'phones.ps1') -Define

$Root = Join-Path $env:ProgramData 'rs-vm'
New-Item -ItemType Directory -Force $Root, $HOME | Out-Null
$Name, $HostIp, $GuestIp, $PhoneTask = 'box', '10.77.0.1', '10.77.0.2', 'RS VM phones'
$AdbKey = Join-Path $HOME '.ssh/rs-vm-adbkey'
$script:AdbExe = 'fakeadb'

$global:log = Join-Path $Temp 'log.txt'
function global:Log($what) { Add-Content -LiteralPath $global:log -Value $what }
$global:usb = [ordered]@{}  # serial -> state, model, tcp (the port of adbd) and reach (a probe -> its exit code)
$global:forwards = [Collections.ArrayList]@()
function Device($serial, $model, $reach = @{ else = '1' }, $state = 'device') {
    $global:usb[$serial] = @{ state = $state; model = $model; tcp = ''; reach = $reach }
}
function global:fakeadb {
    $global:LASTEXITCODE = 0
    $a = @($args | ForEach-Object { "$_" })
    Log "adb $($a -join ' ')"
    if ($a[0] -eq 'devices') {
        'List of devices attached'
        foreach ($s in $global:usb.Keys) {
            $d = $global:usb[$s]
            if ($a[1] -eq '-l') { "$s       $($d.state) usb:1-1 model:$($d.model) transport_id:1" } else { "$s`t$($d.state)" }
        }
        return
    }
    if ($a[0] -eq 'forward') { return $global:forwards }
    if ($a[0] -eq 'keygen') { Set-Content -LiteralPath $a[1] -Value 'private'; Set-Content -LiteralPath "$($a[1]).pub" -Value 'public'; return }
    if ($a[0] -ne '-s') { return }
    $d = $global:usb[$a[1]]
    if ($a[2] -eq 'shell') {
        if ($a[3] -eq 'getprop') { return $d.tcp }
        $probe = $a[3] -replace ' >/dev/null.*', ''
        if ($d.reach.ContainsKey($probe)) { return $d.reach[$probe] }
        return $d.reach['else']
    }
    if ($a[2] -eq 'tcpip') { $d.tcp = $a[3] }
    if ($a[2] -eq 'usb') { $d.tcp = '' }
    if ($a[2] -eq 'forward' -and $a[3] -ne '--remove') { [void]$global:forwards.Add("$($a[1]) $($a[3]) $($a[4])") }
}
$global:answers = [Collections.Queue]@()
function Read-Host($prompt) {
    Log "asked $prompt"
    if ($prompt -like '*approval*') { foreach ($d in $global:usb.Values) { $d.state = 'device' }; return '' }
    return $global:answers.Dequeue()
}
function Start-Sleep { }
function Get-NetRoute { [pscustomobject]@{ NextHop = '192.168.1.1'; RouteMetric = 1; InterfaceIndex = 7 } }
function Get-NetIPAddress { [pscustomobject]@{ IPAddress = '192.168.1.20' } }
function netsh.exe {
    $global:LASTEXITCODE = 0
    if ($args -contains 'show') { return 'Listen on ipv4:             Connect to ipv4:', '10.77.0.1       15559       127.0.0.1       15559', '0.0.0.0         80          10.0.0.5        80' }
    Log "netsh $($args -join ' ')"
}
function Start-Service($name) { Log "Start-Service $name" }
function Get-NetFirewallRule { param($Name) 'old-rule' }
function Remove-NetFirewallRule { process { Log 'Remove-NetFirewallRule' } }
function New-NetFirewallRule { param($Name, $DisplayName, $Direction, $Action, $Protocol, $LocalAddress, $RemoteAddress, $LocalPort) Log "firewall $Name $LocalAddress $RemoteAddress $($LocalPort -join ',')" }
function Start-ScheduledTask { param($TaskName) Log "Start-ScheduledTask $TaskName" }

$result = $null
. ([scriptblock]::Create([IO.File]::ReadAllText($Body)))
# PowerShell 5.1 writes nothing for $null, so result.json would stay empty and Python could not read it
$json = if ($null -eq $result) { 'null' } else { ConvertTo-Json -InputObject $result -Depth 5 }
[IO.File]::WriteAllText((Join-Path $Temp 'result.json'), $json)
"""


@unittest.skipUnless(powershell(), "no PowerShell: dotnet tool install --global powershell --version 7.6.11")
class PhonesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()
        self.addon = self.temp / "addon"
        self.addon.mkdir()
        for name in ("setup-vm.ps1", "phones.ps1", "guest-phones.sh", "guest-setup.sh", "first-steps.sh",
                     "idle-off.sh", "ensure-dotnet.sh", "builder-repos.sh"):
            shutil.copy2(ADDON / name, self.addon / name)
        (self.temp / "harness.ps1").write_text(HARNESS, encoding="utf-8")

    def run_ps(self, body):
        """Returns ($result, what the stand-ins were asked, what it printed)."""
        (self.temp / "body.ps1").write_text(body, encoding="utf-8")
        (self.temp / "log.txt").unlink(missing_ok=True)
        done = subprocess.run([powershell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                               str(self.temp / "harness.ps1"), str(self.addon), str(self.temp), str(self.temp / "body.ps1")],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                              env={**os.environ, "DOTNET_ROLL_FORWARD": "Major", "NO_COLOR": "1"})
        said = done.stdout + done.stderr
        self.assertEqual(done.returncode, 0, said)
        log = self.temp / "log.txt"
        return (json.loads((self.temp / "result.json").read_text(encoding="utf-8-sig")),
                log.read_text(encoding="utf-8").splitlines() if log.exists() else [], " ".join(said.split()))

    def test_it_asks_per_device_and_each_keeps_its_port(self):
        stored = {"adb": "x", "guest": "10.77.0.2", "phones": [
            {"serial": "AWAY", "model": "Tablet", "port": 15555}, {"serial": "OLD", "model": "Old", "port": 15557}]}
        result, log, said = self.run_ps(rf"""
Set-Content -LiteralPath (Join-Path $Root 'phones.json') -Value '{json.dumps(stored)}'
Device 'NEW' 'Acme_P1'
Device 'OLD' 'Old'
Device 'emulator-5554' 'sdk'
Device '192.168.1.9:5555' 'wifi'
foreach ($a in 'y', 'n', 'y') {{ $global:answers.Enqueue($a) }}  # NEW, OLD, AWAY
$result = @(Select-Phones)
""")
        self.assertEqual(result, [{"serial": "NEW", "model": "Acme_P1", "port": 15556},
                                  {"serial": "AWAY", "model": "Tablet", "port": 15555}])
        asked = [line for line in log if line.startswith("asked ")]
        self.assertEqual(len(asked), 3, asked)
        self.assertIn("not on USB now", asked[2])
        self.assertIn("adb -s OLD forward --remove tcp:15557", log)  # not chosen any more: back to USB only
        self.assertIn("adb -s OLD usb", log)
        self.assertEqual(log[-1], "adb kill-server")
        self.assertIn("Acme_P1 does not reach your router or this PC", said)
        self.assertIn("could not be tested whether Tablet reaches", said)  # it is not on USB: no test, so a warning

    def test_with_no_device_it_says_how_and_goes_on(self):
        result, _, said = self.run_ps("$result = @(Select-Phones)")
        self.assertEqual(result, [])
        self.assertIn("tap Build number 7 times", said)

    def test_a_device_that_waits_for_approval_is_looked_at_again(self):
        result, log, _ = self.run_ps("""
Device 'A' 'Acme' -state 'unauthorized'
$global:answers.Enqueue('y')
$result = @(Select-Phones)
""")
        self.assertEqual([p["serial"] for p in result], ["A"])
        self.assertIn("tap Allow", log[1])

    def test_whether_a_device_reaches_the_home_network(self):
        result, _, said = self.run_ps("""
Device 'ROUTER' 'a' @{ 'ping -c 1 -W 2 192.168.1.1' = '0'; else = '1' }
Device 'PC' 'b' @{ 'echo | timeout 6 nc -w 3 192.168.1.20 445' = '124'; 'ping -c 1 -W 2 192.168.1.20' = '2'; else = '1' }
Device 'CLOSED' 'c' @{ 'ping -c 1 -W 2 192.168.1.1' = '2'; else = '1' }
Device 'UNCLEAR' 'd' @{ 'echo | timeout 6 nc -w 3 192.168.1.1 80' = '127'; else = '1' }
$result = @('ROUTER', 'PC', 'CLOSED', 'UNCLEAR' | ForEach-Object { Test-Reach $_ })
Show-Reach 'Handset' 'reached'
Show-Reach 'Tablet' 'unclear'
""")
        self.assertEqual(result, ["reached", "reached", "closed", "unclear"])
        for text in ("WARNING: Handset reaches your home network", "could not be tested whether Tablet reaches",
                     "forget the home network", "guest Wi-Fi", "Turning Wi-Fi off alone does not", "gets the device all the same"):
            self.assertIn(text, said)

    def test_the_port_rules_and_the_firewall(self):
        _, log, _ = self.run_ps("Set-PortRules @([pscustomobject]@{ port = 15555 }, [pscustomobject]@{ port = 15556 })")
        rule = "netsh interface portproxy {} v4tov4 listenaddress=10.77.0.1 listenport={}"
        self.assertEqual(log, [
            rule.format("delete", 15559), "Remove-NetFirewallRule", "Start-Service iphlpsvc",
            rule.format("add", 15555) + " connectaddress=127.0.0.1 connectport=15555",
            rule.format("add", 15556) + " connectaddress=127.0.0.1 connectport=15556",
            "firewall rs-vm-phones 10.77.0.1 10.77.0.2 15555,15556"])
        _, log, _ = self.run_ps("Set-PortRules @()")
        self.assertEqual(log, [rule.format("delete", 15559), "Remove-NetFirewallRule"])

    def test_the_wall_opens_one_port_per_device_and_nothing_else(self):
        result, log, _ = self.run_ps("""
function Get-VMNetworkAdapterExtendedAcl { 100, 92, 50 | ForEach-Object { [pscustomobject]@{ Weight = $_ } } }
function Remove-VMNetworkAdapterExtendedAcl { process { Log "remove $($_.Weight)" } }
function Add-VMNetworkAdapterExtendedAcl { param($VMName, $Action, $Direction, $RemoteIPAddress, $RemotePort, $Protocol, $Weight, $Stateful) Log "$Action $Direction $VMName $RemoteIPAddress $RemotePort $Protocol $Weight" }
Set-PhoneRules 'box' @([pscustomobject]@{ port = 15555 }, [pscustomobject]@{ port = 15556 })
""")
        self.assertEqual(log, ["remove 92", "Allow Outbound box 10.77.0.1 15555 TCP 90", "Allow Outbound box 10.77.0.1 15556 TCP 91"])
        script = (ADDON / "setup-vm.ps1").read_text(encoding="utf-8")
        self.assertIn(" 5037 ", script.split("for port in ")[1].split(";")[0] + " ")  # adb's server is tested as closed
        reset = (ADDON / "vm.ps1").read_text(encoding="utf-8")
        self.assertLess(reset.index("Restore-VMCheckpoint"), reset.index("Set-PhoneRules"))
        self.assertLess(reset.index("Set-PhoneRules"), reset.rindex("Start-VM"))

    def test_a_round_connects_a_device_and_says_what_is_wrong(self):
        result, log, _ = self.run_ps("""
Device 'A' 'Acme'
Device 'B' 'Slate' -state 'unauthorized'
$phones = @([pscustomobject]@{ serial = 'A'; model = 'Acme'; port = 15555 }, [pscustomobject]@{ serial = 'B'; model = 'Slate'; port = 15556 },
    [pscustomobject]@{ serial = 'AWAY'; model = 'Away'; port = 15557 })
$global:listens = $false
function Test-Port { $global:listens }
$seen = @{}
$first = @(Update-Phones $phones $seen)
$second = @(Update-Phones $phones $seen)
$silent = @(Update-Phones $phones $seen)
$global:listens = $true
$well = @(Update-Phones $phones $seen)
$result = @{ first = $first; second = $second; silent = $silent; well = $well }
""")
        self.assertEqual([line for line in log if line.startswith("adb -s")],
                         ["adb -s A shell getprop service.adb.tcp.port", "adb -s A tcpip 5555",
                          "adb -s A shell getprop service.adb.tcp.port", "adb -s A forward tcp:15555 tcp:5555"])
        approval = "Slate waits for your approval"
        for turn in ("first", "second", "well"):
            self.assertEqual(len(result[turn]), 1, result)
            self.assertIn(approval, result[turn][0])
        self.assertIn("does not listen on 10.77.0.1:15555", result["silent"][0])
        self.assertIn("Restart-Service iphlpsvc", result["silent"][0])

    def test_the_watch_ends_when_the_vm_is_off(self):
        result, _, _ = self.run_ps("""
function Update-Phones { $global:rounds++ }
function Set-Problems { }
$config = [pscustomobject]@{ guest = '10.77.0.2'; phones = @() }
$global:rounds, $global:asked = 0, 0
function Test-Port { $global:asked++; $global:asked -le 3 }  # up, then off
Watch-Phones $config
$off = $global:rounds
$global:rounds = 0
function Test-Port { $false }  # it never comes up
Watch-Phones $config
$result = @($off, $global:rounds)
""")
        self.assertEqual(result, [17, 0])  # 1.5 minutes without an answer, and no round when the VM never came up

    def test_the_task_puts_the_devices_back_and_writes_what_is_wrong(self):
        result, log, _ = self.run_ps("""
$adb = Join-Path $Root 'adb.ps1'
Set-Content -LiteralPath $adb -Value 'fakeadb @args'
@{ adb = $adb; guest = '10.77.0.2'; phones = @(@{ serial = 'A'; model = 'Acme'; port = 15555 }) } | ConvertTo-Json -Depth 3 |
    Set-Content -LiteralPath (Join-Path $Root 'phones.json')
Device 'A' 'Acme'
$problem = Join-Path $env:LOCALAPPDATA 'rs-vm/phones-problem.txt'
function Test-Port { $false }
function Watch-Phones { Set-Problems 'something is wrong' }
Start-PhoneWatch $Root
# ReadAllLines gives plain strings; Get-Content adds properties that PowerShell 5.1 writes into the JSON
$first = [IO.File]::ReadAllLines($problem)
Log 'second run'
function Test-Port($address, $port) { $port -eq 5037 }  # an adb server of the user's own is running
function Watch-Phones { Set-Problems @() }
Start-PhoneWatch $Root
$result = @{ first = $first; left = Test-Path -LiteralPath $problem }
""")
        self.assertEqual(result["first"][1:], ["something is wrong"])
        self.assertFalse(result["left"])
        first, second = log[:log.index("second run")], log[log.index("second run"):]
        for call in ("adb -s A forward --remove tcp:15555", "adb -s A usb", "adb kill-server"):
            self.assertIn(call, first)
        self.assertIn("adb -s A usb", second)
        self.assertNotIn("adb kill-server", second)

    def test_an_error_of_the_task_is_written_and_the_devices_go_back(self):
        result, log, _ = self.run_ps("""
$adb = Join-Path $Root 'adb.ps1'
Set-Content -LiteralPath $adb -Value 'fakeadb @args'
@{ adb = $adb; guest = '10.77.0.2'; phones = @(@{ serial = 'A'; model = 'Acme'; port = 15555 }) } | ConvertTo-Json -Depth 3 |
    Set-Content -LiteralPath (Join-Path $Root 'phones.json')
Device 'A' 'Acme'
function Test-Port { $false }
function Watch-Phones { throw 'it broke' }
$problem = Join-Path $env:LOCALAPPDATA 'rs-vm/phones-problem.txt'
try { Start-PhoneWatch $Root } catch { Log 'thrown' }
$first = [IO.File]::ReadAllLines($problem)
Set-Content -LiteralPath (Join-Path $Root 'phones.json') -Value '{"phones": [{"serial": "a b", "model": "m", "port": 15555}]}'
try { Start-PhoneWatch $Root } catch { Log 'thrown' }
$result = @{ first = $first; second = [IO.File]::ReadAllLines($problem) }
""")
        self.assertIn("The script for the test devices stopped: it broke", result["first"][1])
        self.assertIn("holds a device that setup-vm.ps1 did not write", result["second"][1])
        self.assertIn("adb -s A usb", log)
        self.assertIn("adb kill-server", log)  # the server this run started does not stay
        self.assertEqual(log.count("thrown"), 2)

    def test_the_pc_keeps_the_devices_and_a_task_without_administrator_rights(self):
        result, log, _ = self.run_ps("""
$PhoneNotes = Join-Path $env:LOCALAPPDATA 'rs-vm'
function Get-ScheduledTask { }
function Add-PhoneTask { Log "task $PhoneTask" }  # the real one asks Windows who you are
function Write-Lines($path, $text) { [IO.File]::WriteAllText($path, $text) }
New-Item -ItemType Directory -Force $PhoneNotes | Out-Null
Set-Content -LiteralPath (Join-Path $PhoneNotes 'phones-problem.txt') -Value 'old'
Set-Phones @([pscustomobject]@{ serial = 'A'; model = 'Acme'; port = 15555 })
$stored = Get-PhoneConfig $Root
$left = Test-Path -LiteralPath (Join-Path $PhoneNotes 'phones-problem.txt')
Set-Phones @()
$result = @{ stored = $stored; left = $left; after = @((Get-PhoneConfig $Root).phones).Count }
""")
        self.assertEqual(result["stored"], {"adb": "fakeadb", "guest": "10.77.0.2",
                                            "phones": [{"serial": "A", "model": "Acme", "port": 15555}]})
        self.assertEqual((result["left"], result["after"]), (False, 0))
        self.assertEqual([line for line in log if line.startswith("task ")], ["task RS VM phones"])  # none without a device
        task = (ADDON / "setup-vm.ps1").read_text(encoding="utf-8").split("function Add-PhoneTask {")[1].split("\n}")[0]
        self.assertIn("-LogonType Interactive -RunLevel Limited", task)  # as you, without administrator rights

    def test_a_wrong_number_of_rules_turns_the_vm_off(self):
        result, log, _ = self.run_ps("""
function Get-VMNetworkAdapterExtendedAcl { 1..$global:rules }
function Get-VM { [pscustomobject]@{ State = 'Running' } }
function Stop-VM { param($Name, [switch]$TurnOff, [switch]$Force) Log "Stop-VM $Name" }
function Stop-Setup($why) { throw $why }
$global:rules = 12
Test-RuleCount @('one device')
$result = @()
try { Test-RuleCount @() } catch { $result = @("$_") }
""")
        self.assertEqual(log, ["Stop-VM box"])
        self.assertIn("kept 12 network rules of 11", result[0])

    def assert_guest_scripts_copied_atomically(self, log):
        targets = {
            "/usr/local/sbin/guest-setup": "0700",
            "/usr/local/bin/first-steps": "0755",
            "/usr/local/sbin/idle-off": "0755",
            "/usr/local/bin/ensure-dotnet": "0755",
            "/usr/local/bin/builder-repos": "0755",
        }
        for target, mode in targets.items():
            copy = f"base64 -d >{target}.new && chmod {mode} {target}.new"
            move = f"mv {target}.new {target}"
            self.assertTrue(any(copy in line and move in line and "cmp -s" in line for line in log), target)

    def test_a_vm_that_is_there_gets_the_switches_and_restarts_a_changed_idle_off(self):
        result, log, _ = self.run_ps("""
$Claude, $DotNet, $Node, $Adb, $Android = $false, $true, $false, $false, $true
function Invoke-Guest($user, $command) {
    Log "guest $user $command"
    $text = if ($command -like '*/usr/local/sbin/idle-off.new*') { 'changed' } else { '' }
    [pscustomobject]@{ Code = 0; Text = $text }
}
Add-Programs
$result = 'went on'
""")
        self.assertEqual(result, "went on")
        self.assert_guest_scripts_copied_atomically(log)
        self.assertIn("guest root /usr/local/sbin/guest-setup base dotnet android </dev/null", log)
        self.assertIn("guest root systemctl restart idle-off", log)

    def test_add_programs_with_no_switch_still_runs_the_base_and_copies_the_scripts(self):
        result, log, _ = self.run_ps("""
$Claude, $DotNet, $Node, $Adb, $Android = $false, $false, $false, $false, $false
function Invoke-Guest($user, $command) {
    Log "guest $user $command"
    [pscustomobject]@{ Code = 0; Text = 'unchanged' }
}
Add-Programs
$result = 'went on'
""")
        self.assertEqual(result, "went on")
        self.assert_guest_scripts_copied_atomically(log)
        self.assertIn("guest root /usr/local/sbin/guest-setup base </dev/null", log)
        self.assertNotIn("guest root systemctl restart idle-off", log)

    def test_a_failed_setup_stops(self):
        result, _, _ = self.run_ps("""
$Claude, $DotNet, $Node, $Adb, $Android = $false, $false, $false, $false, $false
function Invoke-Guest($user, $command) {
    if ($command -like 'tail*') { return [pscustomobject]@{ Code = 0; Text = 'the last lines' } }
    $code = if ($command -like '/usr/local/sbin/guest-setup base*') { 3 } else { 0 }
    [pscustomobject]@{ Code = $code; Text = 'unchanged' }
}
function Stop-Setup($why) { throw $why }
$result = @()
try { Add-Programs } catch { $result = @("$_") }
""")
        self.assertIn("installing in the VM failed (exit 3)", result[0])
        self.assertIn("the last lines", result[0])

    def test_no_debug_key_on_the_pc_says_how_to_copy_it_and_goes_on(self):
        result, log, said = self.run_ps("""
$DebugKey = Join-Path $HOME '.ssh/rs-vm-debug.keystore'
function Invoke-Guest($user, $command) { Log "guest $user $command"; [pscustomobject]@{ Code = 0; Text = '' } }
Copy-DebugKey
$result = @{ state = 'went on'; debug = $DebugKey }
""")
        self.assertEqual(result["state"], "went on")
        self.assertEqual(log, [])  # nothing is copied or asked
        self.assertIn("No Android debug key on this PC", said)
        self.assertIn(f'scp box:~/.android/debug.keystore "{result["debug"]}"', said)
        self.assertNotIn("Copy-Item", said)

    def test_the_pcs_own_debug_key_prints_a_copy_item_command(self):
        result, log, said = self.run_ps("""
$DebugKey = Join-Path $HOME '.ssh/rs-vm-debug.keystore'
$ownKey = Join-Path $HOME '.android/debug.keystore'
New-Item -ItemType Directory -Force (Split-Path $ownKey) | Out-Null
[IO.File]::WriteAllBytes($ownKey, [byte[]](1, 2, 3))
function Invoke-Guest($user, $command) { Log "guest $user $command"; [pscustomobject]@{ Code = 0; Text = '' } }
Copy-DebugKey
$result = @{ own = $ownKey; debug = $DebugKey; copied = Test-Path -LiteralPath $DebugKey }
""")
        self.assertEqual(log, [])
        self.assertFalse(result["copied"])  # the command is guidance, not a copy behind the user's back
        self.assertIn(f'Copy-Item -LiteralPath "{result["own"]}" -Destination "{result["debug"]}"', said)
        self.assertIn("Until then a debug build in the VM cannot update your apps.", said)
        self.assertNotIn("scp", said)

    def debug_key(self, had):
        """A body with a throwaway key on the PC; the VM has its own key when `had`."""
        answer = "yes" if had else "no"
        return f"""
$DebugKey = Join-Path $HOME '.ssh/rs-vm-debug.keystore'
New-Item -ItemType Directory -Force (Split-Path $DebugKey) | Out-Null
[IO.File]::WriteAllBytes($DebugKey, [byte[]](1, 2, 3))
function Invoke-Guest($user, $command) {{
    Log "guest $user $command"
    $text = if ($command -like 'test -f*') {{ '{answer}' }} else {{ '' }}
    [pscustomobject]@{{ Code = 0; Text = $text }}
}}
Copy-DebugKey
$result = 'ok'
"""

    def test_the_debug_key_goes_into_the_vm_on_stdin(self):
        result, log, said = self.run_ps(self.debug_key(had=False))
        self.assertEqual(result, "ok")
        guest = [line for line in log if line.startswith("guest ")]
        self.assertEqual(guest[0], "guest agent test -f ~/.android/debug.keystore && echo yes || echo no")
        # The key goes in on stdin as base64, in no command line of its own, at the VM's normal path and mode
        self.assertEqual(guest[1], "guest agent mkdir -p ~/.android && echo AQID | base64 -d >~/.android/debug.keystore "
                                  "&& chmod 600 ~/.android/debug.keystore")
        self.assertIn("The debug key of this PC is now the debug key of the VM", said)

    def test_a_debug_key_the_vm_made_itself_is_replaced_and_says_so(self):
        _, _, said = self.run_ps(self.debug_key(had=True))
        self.assertIn("The debug key in the VM is replaced by the key of this PC", said)

    def test_a_failed_debug_key_copy_stops(self):
        result, _, _ = self.run_ps("""
$DebugKey = Join-Path $HOME '.ssh/rs-vm-debug.keystore'
New-Item -ItemType Directory -Force (Split-Path $DebugKey) | Out-Null
[IO.File]::WriteAllBytes($DebugKey, [byte[]](1, 2, 3))
function Invoke-Guest($user, $command) {
    Log "guest $user $command"
    [pscustomobject]@{ Code = $(if ($command -like 'mkdir*') { 1 } else { 0 }); Text = 'copy failed' }
}
function Stop-Setup($why) { throw $why }
$result = @()
try { Copy-DebugKey } catch { $result = @("$_") }
""")
        self.assertIn("the debug key could not be copied into the VM: copy failed", result[0])

    def test_a_stored_device_that_setup_did_not_write_is_refused(self):
        bad = [{"serial": "a b", "model": "m", "port": 15555}, {"serial": "a", "model": "m;calc", "port": 15555},
               {"serial": "a", "model": "m", "port": 22}, {"serial": "a", "model": "m", "port": "15555 80"}]
        body = "$result = @()\n"
        for phone in bad:
            body += (f"Set-Content -LiteralPath (Join-Path $Root 'phones.json') -Value '{json.dumps({'phones': [phone]})}'\n"
                     "try { Get-PhoneConfig $Root | Out-Null; $result += 'taken' } catch { $result += 'refused' }\n")
        result, _, _ = self.run_ps(body)
        self.assertEqual(result, ["refused"] * len(bad))

    def test_the_vm_gets_the_key_and_the_timer_after_the_approval(self):
        _, log, said = self.run_ps("""
$global:asks = 0
function Invoke-Guest($user, $command) {
    Log "guest $user $command"
    $text = ''
    if ($command -like '*adb devices') {
        $global:asks++
        $text = if ($global:asks -lt 3) { "10.77.0.1:15555`tunauthorized" } else { "10.77.0.1:15555`tdevice" }
    }
    [pscustomobject]@{ Code = 0; Text = $text }
}
Connect-GuestPhones @([pscustomobject]@{ serial = 'A'; model = 'Acme'; port = 15555 })
""")
        guest = [line for line in log if line.startswith("guest ")]
        self.assertIn("/usr/local/sbin/guest-phones 15555:Acme </dev/null", guest[1])
        self.assertRegex(guest[1], r"adbkey='[A-Za-z0-9+/=]+' adbkeypub='[A-Za-z0-9+/=]+' ")
        self.assertEqual(len([line for line in guest if line.endswith("adb devices")]), 3)
        self.assertEqual(guest[-1], "guest root systemctl enable --now adb-phones.timer")
        self.assertIn("Start-ScheduledTask RS VM phones", log)
        self.assertIn("Always allow from this computer", said)
        self.assertIn("Disable adb authorization timeout", said)
        self.assertIn("The VM reaches: Acme.", said)
        self.assertEqual(len([line for line in log if line.startswith("adb keygen")]), 1)

    def test_with_no_device_the_vm_only_loses_them(self):
        _, log, _ = self.run_ps("""
function Invoke-Guest($user, $command) { Log "guest $user $command"; [pscustomobject]@{ Code = 0; Text = '' } }
Connect-GuestPhones @()
""")
        self.assertEqual(len(log), 2, log)
        self.assertIn("/usr/local/sbin/guest-phones.new", log[0])
        self.assertIn("/usr/local/sbin/guest-phones  </dev/null", log[1])


if __name__ == "__main__":
    unittest.main()
