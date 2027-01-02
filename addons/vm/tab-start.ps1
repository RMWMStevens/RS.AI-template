# What a terminal profile of the VM runs before `ssh` (setup-vm.ps1 writes the profiles): update_pc.py, with a time
# limit, so that `ssh` starts also on a PC where starting `python` hangs. cmd.exe starts python, not this script: a start
# that never returns then holds up cmd, which this script stops waiting for.

$ErrorActionPreference = 'Stop'
$Limit = 20   # seconds; update_pc.py gives its lock and each check 5 s, and starts the update as its own program
$Stay = 3     # update_pc.py's exit code when what it showed must stay in view

function Stop-Tree([int]$Id) {
    # taskkill can fail or hang too: it gets 10 s, and no failure of it keeps the caller from going on
    try {
        $info = New-Object System.Diagnostics.ProcessStartInfo 'taskkill.exe'
        $info.Arguments = "/PID $Id /T /F"
        $info.UseShellExecute = $false
        $info.RedirectStandardOutput = $true
        $info.RedirectStandardError = $true
        $kill = [System.Diagnostics.Process]::Start($info)
        if ($kill.WaitForExit(10000)) { if ($kill.ExitCode -eq 0) { return } } else { $kill.Kill() }
    } catch { Write-Host "RS.AI: taskkill: $($_.Exception.Message)" }
    Write-Host "RS.AI: process $Id could not be stopped, so it may still run."
}

try {
    $update = Join-Path $PSScriptRoot 'update_pc.py'
    $info = New-Object System.Diagnostics.ProcessStartInfo $env:ComSpec
    $info.Arguments = "/d /s /c `"python -I `"$update`" --no-wait`""
    $info.UseShellExecute = $false
    $run = [System.Diagnostics.Process]::Start($info)
    if ($run.WaitForExit($Limit * 1000)) {
        if ($run.ExitCode -eq 0) { exit 0 }
        if ($run.ExitCode -ne $Stay) {
            Write-Host "RS.AI: the update of this PC before the VM failed (exit code $($run.ExitCode))."
        }
    } else {
        Write-Host "RS.AI: update_pc.py did not finish within $Limit s, so this PC may not be updated. When python hangs, setup.ps1 in RS.AI shows what is wrong."
        Stop-Tree $run.Id
    }
} catch {
    Write-Host "RS.AI: the update of this PC before the VM failed: $($_.Exception.Message)"
}
if (-not [Console]::IsInputRedirected) { Read-Host 'Press Enter to go on to the VM' | Out-Null }
