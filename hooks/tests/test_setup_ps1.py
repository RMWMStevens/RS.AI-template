"""Tests for setup.ps1 with synthetic installs and small stand-in processes."""
import own_home  # noqa: F401  (first: the empty home of this run)

import base64
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "setup.ps1"
if os.name == "nt":
    POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
else:
    POWERSHELL = shutil.which("pwsh") or shutil.which("powershell")
ENTRYPOINT = "\nInvoke-Setup @args\n"
ABSENT_PACKAGE = -1978335212  # 0x8A150014: winget found no matching installed package.


def script_functions():
    """Returns the real script with only its final invocation removed for instrumentation."""
    source = SCRIPT.read_text(encoding="utf-8")
    if not source.endswith(ENTRYPOINT):
        raise AssertionError("setup.ps1 must have one final Invoke-Setup @args entrypoint")
    return source[:-len(ENTRYPOINT)] + "\n"


def probe(code=0, lines=(), timed_out=False, cleanup=None, start_error=None):
    return {
        "Code": code,
        "Lines": list(lines),
        "TimedOut": timed_out,
        "CleanupProblem": cleanup,
        "StartError": start_error,
    }


def config_literal(config):
    raw = json.dumps(config, ensure_ascii=True).encode("utf-8")
    encoded = base64.b64encode(raw).decode("ascii")
    return (
        "$config = ConvertFrom-Json ([Text.Encoding]::UTF8.GetString("
        f"[Convert]::FromBase64String('{encoded}')))\n"
    )


def marker(output, name):
    prefix = name + "="
    for line in output.splitlines():
        if line.startswith(prefix):
            return line[len(prefix):]
    return None


class PowerShellHarness:
    def run_source(self, source, folder, timeout=90, extra_env=None):
        harness = Path(folder) / "harness.ps1"
        harness.write_text(source, encoding="utf-8")
        command = [POWERSHELL, "-NoLogo", "-NoProfile", "-NonInteractive"]
        if os.name == "nt":
            command += ["-ExecutionPolicy", "Bypass"]
        command += ["-File", str(harness)]
        child_env = os.environ.copy()
        child_env.update(extra_env or {})
        child_env["DOTNET_ROLL_FORWARD"] = "Major"
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, env=child_env)
        return done.returncode, done.stdout + done.stderr

    def scenario_config(self, folder):
        root = Path(folder)
        python_dir = root / "path python"
        classic_dir = root / "classic python"
        python_dir.mkdir()
        classic_dir.mkdir()
        python_name = "python.exe" if os.name == "nt" else "python"
        classic_name = "classic-python.exe" if os.name == "nt" else "classic-python"
        git_name = "bash.exe" if os.name == "nt" else "bash"
        python_path = python_dir / python_name
        classic_path = classic_dir / classic_name
        git_path = root / git_name

        def fake_application(path):
            if os.name == "nt":
                path.write_bytes(b"")
            else:
                path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                path.chmod(0o755)

        fake_application(classic_path)
        fake_application(git_path)
        return {
            "PythonPath": str(python_path),
            "PythonDir": str(python_dir),
            "ClassicPath": str(classic_path),
            "ClassicDir": str(classic_dir),
            "GitPath": str(git_path),
            "PathEntries": [str(python_dir), str(classic_dir)],
            "PathPythonExists": True,
            "ClassicMissing": 0,
            "ClassicProbe": probe(lines=["3.15.2"]),
            "PathProbe": probe(lines=["3.15.2"]),
            "GitProbe": probe(lines=["ok"]),
            "DotnetProbe": probe(lines=["10.0.100 [synthetic]"]),
            "ManagerQuery": probe(code=ABSENT_PACKAGE),
            "ManagerRemoval": probe(),
            "SetupArguments": ["--vibe", "--auto-approve", "two words"],
            "SetupExitCode": 0,
        }, fake_application

    def run_scenario(self, **changes):
        with tempfile.TemporaryDirectory() as folder:
            config, fake_application = self.scenario_config(folder)
            config.update(changes)
            if config["PathPythonExists"]:
                fake_application(Path(config["PythonPath"]))
            path_entries = []
            if config.get("PythonOnPath", True):
                path_entries.append(config["PythonDir"])
            if config.get("ClassicOnPath", True):
                path_entries.append(config["ClassicDir"])
            config["PathEntries"] = path_entries

            prelude = config_literal(config) + r"""
$script:Events = @()
$script:SetupArgs = $null
$script:ClassicCalls = 0
$env:Path = @($config.PathEntries) -join [string][IO.Path]::PathSeparator
$env:PATH = $env:Path  # Linux is case-sensitive; Windows treats these as the same variable.

function Install-Package([string]$Name, [string]$Id, [string]$Scope, [string]$Custom) {
    $script:Events += [pscustomobject]@{ Type = 'install'; Name = $Name; Id = $Id; Scope = $Scope; Custom = $Custom }
    $script:wingetChanged = $false
}
function Find-ClassicPython {
    $script:ClassicCalls++
    $script:Events += [pscustomobject]@{ Type = 'discover'; Call = $script:ClassicCalls }
    if ($script:ClassicCalls -le $config.ClassicMissing) { return $null }
    return $config.ClassicPath
}
function Find-GitBash { return $config.GitPath }
function Test-Command([string]$Name) { return $true }
function Update-SessionPath {
    $script:Events += [pscustomobject]@{ Type = 'path-refresh' }
}
function winget {
    $script:Events += [pscustomobject]@{ Type = 'winget'; Arguments = @($args) }
    if ($args[0] -eq 'uninstall') {
        $global:LASTEXITCODE = $config.ManagerRemoval.Code
        return
    }
    throw "unexpected direct winget call: $args"
}
function Invoke-Probe([string]$Command, [string[]]$Arguments, [int]$TimeoutSeconds = $probeLimit) {
    $script:Events += [pscustomobject]@{
        Type = 'probe'; Command = $Command; Timeout = $TimeoutSeconds; Arguments = @($Arguments)
    }
    if ($Command -eq $config.ClassicPath) { return $config.ClassicProbe }
    if ($Command -eq $config.PythonPath) { return $config.PathProbe }
    if ($Command -eq $config.GitPath) { return $config.GitProbe }
    if ($Command -eq 'dotnet') { return $config.DotnetProbe }
    if ($Command -eq 'winget' -and $Arguments[0] -eq 'list') { return $config.ManagerQuery }
    throw "unexpected synthetic probe: $Command $Arguments"
}
function Stop-Setup([string]$Problem, [string]$Fix) {
    Write-Output "STOP_PROBLEM=$Problem"
    if ($Fix) { Write-Output "STOP_FIX=$Fix" }
    Write-Output ('EVENTS=' + (ConvertTo-Json -InputObject @($script:Events) -Compress))
    exit 1
}
function python {
    $script:SetupScript = $args[0]
    $script:SetupArgs = @($args | Select-Object -Skip 1)
    $script:Events += [pscustomobject]@{
        Type = 'setup'; Script = $script:SetupScript; Arguments = @($script:SetupArgs)
    }
    $global:LASTEXITCODE = $config.SetupExitCode
}
"""
            ending = r"""
$setupArgs = @($config.SetupArguments)
Invoke-Setup @setupArgs
Write-Output ('EVENTS=' + (ConvertTo-Json -InputObject @($script:Events) -Compress))
Write-Output ('SETUP_ARGS=' + (ConvertTo-Json -InputObject @($script:SetupArgs) -Compress))
"""
            code, output = self.run_source(script_functions() + prelude + ending, folder)
            events_text = marker(output, "EVENTS")
            self.assertIsNotNone(events_text, output)
            setup_text = marker(output, "SETUP_ARGS")
            return {
                "code": code,
                "output": output,
                "events": json.loads(events_text),
                "setup_args": json.loads(setup_text) if setup_text else None,
                "config": config,
            }

    def assert_stopped(self, result):
        self.assertEqual(result["code"], 1, result["output"])
        self.assertIsNotNone(marker(result["output"], "STOP_PROBLEM"), result["output"])

    def events(self, result, kind):
        return [event for event in result["events"] if event["Type"] == kind]

    def run_function_scenario(self, mode, **changes):
        config = {"StartFailure": False, "ExitCode": 0, "WaitResult": True}
        config.update(changes)
        prelude = config_literal(config) + r"""
class SyntheticProcess {
    [int]$ExitCode = 0
    [bool]$WaitResult = $true
    [int]$FirstWait = 0
    [bool]$KillCalled = $false

    [bool] WaitForExit([int]$Milliseconds) {
        $this.FirstWait = $Milliseconds
        return $this.WaitResult
    }
    [void] Kill() { $this.KillCalled = $true }
    [void] Dispose() { }
}
$script:Cleanup = [SyntheticProcess]::new()
$script:Cleanup.ExitCode = $config.ExitCode
$script:Cleanup.WaitResult = $config.WaitResult
function Start-Process {
    [CmdletBinding()]
    param(
        [string]$FilePath, [string]$ArgumentList, [switch]$NoNewWindow, [switch]$PassThru,
        [string]$RedirectStandardOutput, [string]$RedirectStandardError
    )
    if ($FilePath -ne 'taskkill.exe') { throw "unexpected synthetic process: $FilePath" }
    if ($config.StartFailure) { throw 'synthetic launcher start failure' }
    return $script:Cleanup
}
"""
        if mode == "discovery":
            call = r"""
$script:DiscoveredPath = Join-Path $PSScriptRoot 'arm64-python.exe'
[IO.File]::WriteAllText($script:DiscoveredPath, 'synthetic')
$script:Requested = New-Object System.Collections.ArrayList
function Get-ItemProperty {
    param([string]$LiteralPath, [string]$ErrorAction)
    [void]$script:Requested.Add($LiteralPath)
    if ($LiteralPath -eq 'HKLM:\SOFTWARE\Python\PythonCore\3.15-arm64\InstallPath') {
        return [pscustomobject]@{ ExecutablePath = $script:DiscoveredPath }
    }
    return $null
}
$result = Find-ClassicPython
Write-Output ('RESULT=' + (ConvertTo-Json -InputObject @{
    Result = $result; Requested = @($script:Requested)
} -Compress))
"""
        elif mode == "cleanup":
            call = r"""
$result = Stop-ProcessTree 4242
Write-Output ('RESULT=' + (ConvertTo-Json -InputObject @{
    Result = $result; FirstWait = $script:Cleanup.FirstWait; KillCalled = $script:Cleanup.KillCalled
} -Compress))
"""
        with tempfile.TemporaryDirectory() as folder:
            code, output = self.run_source(script_functions() + prelude + call, folder)
        self.assertEqual(code, 0, output)
        result_text = marker(output, "RESULT")
        self.assertIsNotNone(result_text, output)
        return json.loads(result_text)


class PowerShellSkipTests(unittest.TestCase):
    def test_each_powershell_class_has_an_actionable_skip_without_powershell(self):
        spec = importlib.util.spec_from_file_location("setup_ps1_without_powershell", __file__)
        module = importlib.util.module_from_spec(spec)
        with mock.patch("shutil.which", return_value=None):
            spec.loader.exec_module(module)

        for name in ("SetupFlowTests", "ProcessBoundaryTests", "RealProbeTests"):
            with self.subTest(cls=name):
                cls = getattr(module, name)
                self.assertTrue(cls.__unittest_skip__)
                self.assertIn("dotnet tool install --global PowerShell", cls.__unittest_skip_why__)


@unittest.skipUnless(POWERSHELL, "install PowerShell 7 with 'dotnet tool install --global PowerShell --version 7.6.11', then rerun")
class SetupFlowTests(PowerShellHarness, unittest.TestCase):
    def test_fresh_install_then_manager_removal(self):
        result = self.run_scenario(
            ClassicMissing=1,
            ManagerQuery=probe(lines=["Python.PythonInstallManager"]),
        )
        self.assertEqual(result["code"], 0, result["output"])
        installs = self.events(result, "install")
        python_installs = [event for event in installs if event["Id"] == "Python.Python.3.15"]
        self.assertEqual(len(python_installs), 1, result["events"])
        self.assertEqual(python_installs[0]["Scope"], "machine")
        self.assertEqual(python_installs[0]["Custom"], "Include_launcher=0")
        self.assertFalse(any(event["Id"] == "Python.PythonInstallManager" for event in installs))

        events = result["events"]
        classic = next(i for i, event in enumerate(events) if event["Type"] == "probe" and event["Command"] == result["config"]["ClassicPath"])
        query = next(i for i, event in enumerate(events) if event["Type"] == "probe" and event["Command"] == "winget" and event["Arguments"][0] == "list")
        removal = next(i for i, event in enumerate(events) if event["Type"] == "winget" and event["Arguments"][0] == "uninstall")
        path = next(i for i, event in enumerate(events) if event["Type"] == "probe" and event["Command"] == result["config"]["PythonPath"])
        self.assertEqual(events[removal], {
            "Type": "winget",
            "Arguments": [
                "uninstall", "--id", "Python.PythonInstallManager", "--exact", "--source", "winget", "--silent",
                "--accept-source-agreements", "--disable-interactivity",
            ],
        })
        self.assertLess(classic, query)
        self.assertLess(query, removal)
        self.assertLess(removal, path)
        self.assertEqual(events[classic]["Timeout"], 60)
        self.assertEqual(events[path]["Timeout"], 60)
        self.assertIn("installed Python runtimes were left alone", result["output"])
        self.assertIn("Restart Claude Code", result["output"])

    def test_valid_existing_python_is_reused_and_absent_manager_is_fine(self):
        result = self.run_scenario()
        self.assertEqual(result["code"], 0, result["output"])
        self.assertEqual(len(self.events(result, "discover")), 1)
        self.assertFalse(any(event["Id"] == "Python.Python.3.15" for event in self.events(result, "install")))
        self.assertFalse(self.events(result, "winget"))

    def test_post_install_discovery_failure_stops_before_manager_handling(self):
        result = self.run_scenario(ClassicMissing=2)
        self.assert_stopped(result)
        self.assertIn("PEP 514", result["output"])
        self.assertIn("winget uninstall --id Python.Python.3.15 --exact", marker(result["output"], "STOP_FIX"))
        self.assertEqual(len(self.events(result, "discover")), 2)
        self.assertFalse([event for event in result["events"] if event.get("Command") == "winget" or event["Type"] == "winget"])
        self.assertFalse(self.events(result, "setup"))

    def test_broken_classic_python_preserves_the_manager(self):
        result = self.run_scenario(ClassicProbe=probe(code=1))
        self.assert_stopped(result)
        self.assertIn(result["config"]["ClassicPath"], result["output"])
        self.assertFalse([event for event in result["events"] if event.get("Command") == "winget" or event["Type"] == "winget"])

    def test_classic_python_missing_from_path_preserves_the_manager(self):
        result = self.run_scenario(ClassicOnPath=False)
        self.assert_stopped(result)
        self.assertIn("not on PATH", result["output"])
        self.assertIn(result["config"]["ClassicDir"], result["output"])
        self.assertFalse([event for event in result["events"] if event.get("Command") == "winget" or event["Type"] == "winget"])

    def test_inconclusive_manager_query_stops_without_removal(self):
        result = self.run_scenario(ManagerQuery=probe(code=1))
        self.assert_stopped(result)
        self.assertIn("inconclusive", result["output"])
        probes = self.events(result, "probe")
        self.assertFalse(self.events(result, "winget"))
        self.assertFalse(any(event["Command"] == result["config"]["PythonPath"] for event in probes))

    def test_manager_removal_failure_stops_before_path_python(self):
        result = self.run_scenario(
            ManagerQuery=probe(lines=["Python.PythonInstallManager"]),
            ManagerRemoval=probe(code=9),
        )
        self.assert_stopped(result)
        self.assertIn("could not be removed", result["output"])
        self.assertFalse(any(event["Command"] == result["config"]["PythonPath"] for event in self.events(result, "probe")))
        self.assertFalse(self.events(result, "setup"))

    def test_missing_path_python_has_alias_and_path_guidance(self):
        result = self.run_scenario(PathPythonExists=False, PythonOnPath=False)
        self.assert_stopped(result)
        self.assertIn("no 'python' application", result["output"])
        fix = marker(result["output"], "STOP_FIX")
        self.assertIn("PATH", fix)
        self.assertIn("App execution aliases", fix)

    def test_old_path_python_names_its_path_and_minimum(self):
        result = self.run_scenario(PathProbe=probe(lines=["3.12.9"]))
        self.assert_stopped(result)
        problem = marker(result["output"], "STOP_PROBLEM")
        self.assertIn(result["config"]["PythonPath"], problem)
        self.assertIn("3.12.9", problem)
        self.assertIn("3.13", problem)
        fix = marker(result["output"], "STOP_FIX")
        self.assertIn("PATH", fix)
        self.assertIn("App execution aliases", fix)
        self.assertNotIn("Python (default)", fix)
        self.assertNotIn("pymanager", fix)

    def test_hung_path_python_names_its_path_and_sixty_second_limit(self):
        result = self.run_scenario(PathProbe=probe(code=-1, timed_out=True))
        self.assert_stopped(result)
        problem = marker(result["output"], "STOP_PROBLEM")
        self.assertIn(result["config"]["PythonPath"], problem)
        self.assertIn("60 seconds", problem)
        self.assertIn("PATH", marker(result["output"], "STOP_FIX"))

    def test_invalid_path_python_version_is_a_path_diagnosis(self):
        result = self.run_scenario(PathProbe=probe(lines=["not-a-version"]))
        self.assert_stopped(result)
        problem = marker(result["output"], "STOP_PROBLEM")
        self.assertIn(result["config"]["PythonPath"], problem)
        self.assertIn("invalid version", problem)
        self.assertIn("App execution aliases", marker(result["output"], "STOP_FIX"))

    def test_InvokeSetup_ProbeStartErrorsAndTimeouts_NamesFailureReason(self):
        cases = [
            ("git start", {"GitProbe": probe(code=-1, start_error="synthetic git start")}, "could not start: synthetic git start"),
            ("git timeout", {"GitProbe": probe(code=-1, timed_out=True)}, "did not finish within 60 seconds"),
            ("classic start", {"ClassicProbe": probe(code=-1, start_error="synthetic classic start")}, "could not start: synthetic classic start"),
            ("manager start", {"ManagerQuery": probe(code=-1, start_error="synthetic manager start")}, "could not start: synthetic manager start"),
            ("manager timeout", {"ManagerQuery": probe(code=-1, timed_out=True)}, "did not finish within 60 seconds"),
            ("dotnet start", {"DotnetProbe": probe(code=-1, start_error="synthetic dotnet start")}, "could not start: synthetic dotnet start"),
            ("dotnet timeout", {"DotnetProbe": probe(code=-1, timed_out=True)}, "did not finish within 60 seconds"),
        ]
        for label, changes, expected in cases:
            with self.subTest(label=label):
                result = self.run_scenario(**changes)
                self.assert_stopped(result)
                self.assertIn(expected, marker(result["output"], "STOP_PROBLEM"))

    def test_cleanup_failures_preserve_the_original_path_and_fix_diagnosis(self):
        messages = {
            "start": "process-tree cleanup could not start: synthetic start failure",
            "nonzero": "process-tree cleanup exited with code 7.",
            "timeout": "process-tree cleanup timed out after 10 seconds.",
        }
        for label, message in messages.items():
            with self.subTest(label=label):
                result = self.run_scenario(PathProbe=probe(code=-1, timed_out=True, cleanup=message))
                self.assert_stopped(result)
                self.assertIn("Cleanup warning: " + message, result["output"])
                problem = marker(result["output"], "STOP_PROBLEM")
                self.assertIn(result["config"]["PythonPath"], problem)
                self.assertIn("60 seconds", problem)
                fix = marker(result["output"], "STOP_FIX")
                self.assertIn("PATH", fix)
                self.assertIn("App execution aliases", fix)

    def test_dotnet_output_decides_when_the_probe_exit_code_is_nonzero(self):
        result = self.run_scenario(DotnetProbe=probe(code=1, lines=["10.0.100 [synthetic]"]))
        self.assertEqual(result["code"], 0, result["output"])
        self.assertIn(".NET SDK: 10.0.100", result["output"])

    def test_dotnet_probe_without_version_10_stops_even_with_exit_zero(self):
        result = self.run_scenario(DotnetProbe=probe(code=0, lines=["9.0.306 [synthetic]"]))
        self.assert_stopped(result)
        self.assertIn(".NET 10 SDK", marker(result["output"], "STOP_PROBLEM"))
        self.assertFalse(self.events(result, "setup"))

    def test_success_forwards_arguments_and_preserves_other_setup_stages(self):
        arguments = ["--vibe", "--auto-approve", "two words", "--flag=value"]
        result = self.run_scenario(SetupArguments=arguments)
        self.assertEqual(result["code"], 0, result["output"])
        self.assertEqual(result["setup_args"], arguments)
        setup = self.events(result, "setup")
        self.assertEqual(len(setup), 1)
        self.assertEqual(setup[0]["Arguments"], arguments)
        ids = {event["Id"] for event in self.events(result, "install")}
        self.assertTrue({"Git.Git", "GitHub.cli", "Microsoft.DotNet.SDK.10"}.issubset(ids))
        self.assertIn("Restart Claude Code", result["output"])
        self.assertIn("gh auth login", result["output"])


@unittest.skipUnless(POWERSHELL, "install PowerShell 7 with 'dotnet tool install --global PowerShell --version 7.6.11', then rerun")
class ProcessBoundaryTests(PowerShellHarness, unittest.TestCase):
    def test_FindClassicPython_NormalAndArm64Keys_ReadsPep514Registrations(self):
        result = self.run_function_scenario("discovery")
        self.assertTrue(result["Result"].endswith("arm64-python.exe"), result)
        self.assertEqual(result["Requested"], [
            r"HKLM:\SOFTWARE\Python\PythonCore\3.15\InstallPath",
            r"HKLM:\SOFTWARE\Python\PythonCore\3.15-arm64\InstallPath",
        ])

    def test_cleanup_start_failure_is_reported(self):
        result = self.run_function_scenario("cleanup", StartFailure=True)
        self.assertIn("could not start", result["Result"])
        self.assertIn("synthetic launcher start failure", result["Result"])
        self.assertEqual(result["FirstWait"], 0)

    def test_cleanup_nonzero_exit_is_reported(self):
        result = self.run_function_scenario("cleanup", ExitCode=7)
        self.assertIn("code 7", result["Result"])
        self.assertEqual(result["FirstWait"], 10000)
        self.assertFalse(result["KillCalled"])

    def test_hung_cleanup_is_killed_at_ten_seconds_and_reported(self):
        result = self.run_function_scenario("cleanup", WaitResult=False)
        self.assertIn("timed out after 10 seconds", result["Result"])
        self.assertEqual(result["FirstWait"], 10000)
        self.assertTrue(result["KillCalled"])


@unittest.skipUnless(POWERSHELL, "install PowerShell 7 with 'dotnet tool install --global PowerShell --version 7.6.11', then rerun")
class RealProbeTests(PowerShellHarness, unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="setup-ps1-probe-"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.env = {}
        if os.name != "nt":
            bin_folder = self.folder / "bin"
            self.write_executable(bin_folder / "cmd.exe", """#!/bin/sh
command="$*"
command="${command#/d /s /c }"
exec "${command%% -c *}"
""")
            # Like the real one, it ends the children only with /T.
            self.write_executable(bin_folder / "taskkill.exe", """#!/bin/sh
end_tree() {
    for child in $(pgrep -P "$1"); do end_tree "$child"; done
    kill "$1"
}
case " $* " in
    *" /T "*) end_tree "$2" ;;
    *) kill "$2" ;;
esac
""")
            self.env = {
                "ComSpec": str(bin_folder / "cmd.exe"),
                "PATH": str(bin_folder) + os.pathsep + os.environ["PATH"],
            }

    def write_executable(self, path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8", newline="\r\n" if os.name == "nt" else "\n")
        path.chmod(0o755)

    def run_probe(self, outcome, timeout=2):
        if os.name == "nt":
            bodies = {
                "success": "@echo off\n@echo ok\nexit /b 0\n",
                "failure": "@echo off\n@echo ok\nexit /b 7\n",
                "hang": '@echo ok\nstart "" /b cmd /c "%~dp0child.cmd"\nping -n 40 127.0.0.1 >nul\n',
            }
            suffix = ".cmd"
            child = ('@set /a n=0\n:wait\n@if exist "%RS_TEST_RELEASE%" goto release\n'
                     '@if %n% geq 30 goto end\n@ping -n 2 127.0.0.1 >nul\n@set /a n+=1\n@goto wait\n'
                     ':release\n@echo alive>"%RS_TEST_MARKER%"\n:end\n')
        else:
            bodies = {
                "success": "#!/bin/sh\necho ok\nexit 0\n",
                "failure": "#!/bin/sh\necho ok\nexit 7\n",
                "hang": '#!/bin/sh\necho ok\n"$(dirname "$0")/child" &\nsleep 40\n',
            }
            suffix = ""
            child = ('#!/bin/sh\nn=0\nwhile [ ! -f "$RS_TEST_RELEASE" ] && [ "$n" -lt 300 ]; do\n'
                     '    sleep 0.1\n    n=$((n+1))\ndone\n'
                     'if [ -f "$RS_TEST_RELEASE" ]; then\n    echo alive > "$RS_TEST_MARKER"\nfi\n')
        target = self.folder / "stand ins" / f"probe{suffix}"
        self.write_executable(target, bodies[outcome])
        self.write_executable(target.with_name(f"child{suffix}"), child)
        call = """
$result = Invoke-Probe $env:RS_TEST_TARGET @('-c', 'echo ok') -TimeoutSeconds $env:RS_TEST_TIMEOUT
Write-Output ('RESULT=' + (ConvertTo-Json -InputObject @{
    Code = $result.Code; Lines = @($result.Lines); TimedOut = $result.TimedOut
    StartError = $result.StartError; CleanupProblem = $result.CleanupProblem
} -Compress))
"""
        env = {
            **self.env,
            "RS_TEST_TARGET": str(target),
            "RS_TEST_TIMEOUT": str(timeout),
            "RS_TEST_MARKER": str(self.folder / "child-lived"),
            "RS_TEST_RELEASE": str(self.folder / "child-release"),
        }
        code, output = self.run_source(script_functions() + call, self.folder, extra_env=env)
        self.assertEqual(code, 0, output)
        result_text = marker(output, "RESULT")
        self.assertIsNotNone(result_text, output)
        return json.loads(result_text)

    def test_InvokeProbe_Success_ReturnsZeroAndOutput(self):
        result = self.run_probe("success")
        self.assertEqual(result["Code"], 0, result)
        self.assertEqual(result["Lines"], ["ok"], result)
        self.assertFalse(result["TimedOut"], result)
        self.assertIsNone(result["StartError"], result)
        self.assertIsNone(result["CleanupProblem"], result)

    def test_InvokeProbe_NonzeroExit_ReturnsCodeAndOutput(self):
        result = self.run_probe("failure")
        self.assertEqual(result["Code"], 7, result)
        self.assertEqual(result["Lines"], ["ok"], result)
        self.assertFalse(result["TimedOut"], result)
        self.assertIsNone(result["StartError"], result)

    def test_InvokeProbe_Timeout_KillsProcessTree(self):
        started = time.monotonic()
        result = self.run_probe("hang", timeout=1)
        self.assertTrue(result["TimedOut"], result)
        self.assertEqual(result["Code"], -1, result)
        self.assertIsNone(result["CleanupProblem"], result)
        self.assertLess(time.monotonic() - started, 20, result)
        # Only a child that survived cleanup can see the release and write the marker.
        (self.folder / "child-release").touch()
        time.sleep(6)
        self.assertFalse((self.folder / "child-lived").exists(), "a child of the probe outlived the cleanup")


if __name__ == "__main__":
    unittest.main()
