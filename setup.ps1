# Installs what this setup needs on a Windows PC, then runs setup.py:
#   - Git for Windows (with Git Bash)
#   - the newest Python
#   - GitHub CLI
#   - .NET 10 SDK
# Claude Code is installed separately.
#
# Usually Claude runs this script (docs/setup-chat.md). By hand, from the repo folder:
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1
#
# Safe to run again: it installs what is missing and upgrades the rest. Installers may ask for
# admin rights. All arguments go to setup.py unchanged, such as --vibe or --auto-approve
# (see the docstrings in setup.py).

$ErrorActionPreference = 'Stop'

$setupArgs = $args
$minPython = [version]'3.13'  # Must match MIN_PYTHON in setup.py.

function Stop-Setup([string]$Problem, [string]$Fix) {
    Write-Host "`nSetup stopped: $Problem" -ForegroundColor Red
    if ($Fix) {
        Write-Host "Fix: $Fix" -ForegroundColor Yellow
    }
    exit 1
}

# Any error that no check below expects.
trap {
    Stop-Setup "$($_.Exception.Message)" 'solve the error named above, then run setup.ps1 again.'
}

function Test-Command([string]$Name) {
    [bool](Get-Command $Name -ErrorAction SilentlyContinue)
}

# Installers change PATH in the registry. A running session does not see that by itself.
function Update-SessionPath {
    $env:Path = @(
        [Environment]::GetEnvironmentVariable('Path', 'Machine')
        [Environment]::GetEnvironmentVariable('Path', 'User')
    ) -join ';'
}

# Sets $script:wingetChanged to true when winget installed or upgraded the package.
function Install-Package([string]$Name, [string]$Id) {
    Write-Host "== $Name"
    winget install --id $Id --exact --source winget --silent --accept-package-agreements --accept-source-agreements --disable-interactivity
    $code = $LASTEXITCODE
    Update-SessionPath
    $script:wingetChanged = $code -eq 0
    # 0x8A15002B: no newer version. 0x8A150061: already installed.
    if (@(0, -1978335189, -1978335135) -notcontains $code) {
        $hex = '0x{0:X8}' -f $code
        Stop-Setup "winget could not install $Name ($Id), exit code $hex." "run 'winget install --id $Id --exact' by hand to see the full error, then run setup.ps1 again."
    }
}

# Asks a program something. In Windows PowerShell 5.1 a redirected stderr line of a program
# becomes an error record, which throws under 'Stop'. So the probe runs under 'Continue'.
function Invoke-Probe([string]$Command, [string[]]$Arguments) {
    $ErrorActionPreference = 'Continue'  # for this function only
    try {
        $lines = @(& $Command @Arguments 2>$null)
        return @{ Code = $LASTEXITCODE; Lines = $lines }
    } catch {
        return @{ Code = -1; Lines = @() }
    }
}

# Looks for Git Bash the way Claude Code does.
function Find-GitBash {
    $chosen = $env:CLAUDE_CODE_GIT_BASH_PATH
    if ($chosen) {
        # A set variable decides alone: no search when its file is missing.
        if (Test-Path -LiteralPath $chosen -PathType Leaf) { return $chosen }
        return $null
    }
    $git = Get-Command git -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $git) { return $null }
    $folder = [IO.Path]::GetDirectoryName($git.Source)
    while ($folder) {
        $candidate = Join-Path $folder 'bin\bash.exe'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
        $folder = [IO.Path]::GetDirectoryName($folder)
    }
    return $null
}

if (-not (Test-Command 'winget')) {
    Stop-Setup "'winget' was not found." "install or update 'App Installer' from the Microsoft Store, then run setup.ps1 again."
}

# Git: needed for git itself, and for Git Bash, which Claude Code's Bash tool and the
# time and bell hooks use.
Install-Package 'Git for Windows' 'Git.Git'
if ($script:wingetChanged) {
    Write-Host 'winget installed or upgraded Git for Windows: restart Claude Code before you do more work in a chat.' -ForegroundColor Yellow
}

$bash = Find-GitBash
if (-not $bash) {
    $fix = 'close this window, open a new PowerShell window and run setup.ps1 again.'
    if ($env:CLAUDE_CODE_GIT_BASH_PATH) {
        $fix = "correct or remove the CLAUDE_CODE_GIT_BASH_PATH variable (now '$env:CLAUDE_CODE_GIT_BASH_PATH'), $fix"
    }
    Stop-Setup 'Git Bash was not found after installing Git for Windows.' $fix
}
$probe = Invoke-Probe $bash @('-c', 'echo ok')
if (($probe.Lines -join '').Trim() -ne 'ok') {
    Stop-Setup "Git Bash at $bash does not run." 'reinstall Git for Windows, then run setup.ps1 again.'
}
Write-Host "Git Bash: $bash"

# Python comes from the Python install manager: python.org recommends it, the classic installer
# is deprecated, and the global 'python' command starts the newest runtime the manager installed.
Install-Package 'Python install manager' 'Python.PythonInstallManager'
if (-not (Test-Command 'pymanager')) {
    Stop-Setup "the 'pymanager' command is not available." "in Settings > Apps > Advanced app settings > App execution aliases, turn on the 'Python install manager' entries, then run setup.ps1 again."
}
Write-Host '== Newest Python runtime'
pymanager install --update default
if ($LASTEXITCODE -ne 0) {
    Stop-Setup "'pymanager install --update default' failed with exit code $LASTEXITCODE." "run 'pymanager install default' by hand to see the error, then run setup.ps1 again."
}

# Check the 'python' on PATH: that is the one the hooks use.
$probe = Invoke-Probe 'python' @('-c', 'import sys; print(''%d.%d.%d'' % sys.version_info[:3])')
$pythonVersion = "$($probe.Lines | Select-Object -Last 1)".Trim()
if ($probe.Code -ne 0 -or -not $pythonVersion) {
    Stop-Setup "'python' does not run or opens the Microsoft Store." "in Settings > Apps > Advanced app settings > App execution aliases, turn off the two 'App Installer' python entries and turn on 'Python (default)', then run setup.ps1 again."
}
if ([version]$pythonVersion -lt $minPython) {
    $pythonPath = (Get-Command python | Select-Object -First 1).Source
    Stop-Setup "$pythonPath is Python $pythonVersion, and this setup needs $minPython or later." 'uninstall the older Python, or move it after the newer one in PATH, then run setup.ps1 again.'
}
Write-Host "Python: $pythonVersion"

# GitHub CLI: for branches and pull requests.
Install-Package 'GitHub CLI' 'GitHub.cli'
if (-not (Test-Command 'gh')) {
    Stop-Setup "the 'gh' command is not available after installing GitHub CLI." 'open a new PowerShell window and run setup.ps1 again.'
}

# .NET: heavy script work runs as C# file-based apps ('dotnet run job.cs'), see rules/scripts.md.
Install-Package '.NET 10 SDK' 'Microsoft.DotNet.SDK.10'
$probe = Invoke-Probe 'dotnet' @('--list-sdks')
$sdk = $probe.Lines | Where-Object { $_ -like '10.*' } | Select-Object -Last 1
if ($probe.Code -ne 0 -or -not $sdk) {
    Stop-Setup 'no .NET 10 SDK was found.' "run 'winget install --id Microsoft.DotNet.SDK.10 --exact' to see the error, or install it from https://dotnet.microsoft.com/download, then run setup.ps1 again."
}
Write-Host ".NET SDK: $("$sdk" -replace '\s*\[.*\]\s*$', '')"

Write-Host '== RS.AI'
python (Join-Path $PSScriptRoot 'setup.py') @setupArgs
if ($LASTEXITCODE -ne 0) {
    # No fix line here: setup.py prints its own.
    Stop-Setup 'setup.py failed; its message is above.'
}

Write-Host ''
Write-Host 'Done. Still to do by hand:' -ForegroundColor Green
Write-Host '  1. Restart Claude Code and open a new terminal, so all PATH changes load.'
Write-Host '  2. Run "gh auth login" to sign in to GitHub (inside a Claude chat: ! gh auth login).'
