# Installs what this setup needs on a Windows PC, then runs setup.py:
#   - Git for Windows (with Git Bash)
#   - classic Python 3.15
#   - GitHub CLI
#   - .NET 10 SDK
# Claude Code is installed separately.
#
# Usually Claude Code runs this script (docs/setup-chat.md). By hand, from the repo folder:
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1
#
# Safe to run again: it installs missing prerequisites and upgrades Git, GitHub CLI and .NET. It reuses
# existing classic Python without upgrading it. Installers may ask for admin rights. All arguments go to
# setup.py unchanged, such as --vibe or --auto-approve (see the docstrings in setup.py).

$ErrorActionPreference = 'Stop'

$minPython = [version]'3.13'  # Must match MIN_PYTHON in setup.py.
$probeLimit = 60  # seconds for one startup probe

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
function Install-Package([string]$Name, [string]$Id, [string]$Scope, [string]$Custom) {
    Write-Host "== $Name"
    $arguments = @(
        'install', '--id', $Id, '--exact', '--source', 'winget', '--silent',
        '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity'
    )
    if ($Scope) { $arguments += @('--scope', $Scope) }
    if ($Custom) { $arguments += @('--custom', $Custom) }
    winget @arguments
    $code = $LASTEXITCODE
    Update-SessionPath
    $script:wingetChanged = $code -eq 0
    # 0x8A15002B: no newer version. 0x8A150061: already installed.
    if (@(0, -1978335189, -1978335135) -notcontains $code) {
        $hex = '0x{0:X8}' -f $code
        Stop-Setup "winget could not install $Name ($Id), exit code $hex." "run 'winget install --id $Id --exact' by hand to see the full error, then run setup.ps1 again."
    }
}

# Kills a timed-out launcher and its children. The separate cleanup launcher gets at most 10 seconds.
function Stop-ProcessTree([int]$Id) {
    $stdout = [IO.Path]::GetTempFileName()
    $stderr = [IO.Path]::GetTempFileName()
    $process = $null
    $started = $false
    try {
        $process = Start-Process -FilePath 'taskkill.exe' -ArgumentList "/PID $Id /T /F" -NoNewWindow -PassThru `
            -RedirectStandardOutput $stdout -RedirectStandardError $stderr -ErrorAction Stop
        $started = $true
        $null = $process.Handle  # Windows PowerShell 5.1 reads ExitCode only after the handle exists.
        if (-not $process.WaitForExit(10000)) {
            $message = 'process-tree cleanup timed out after 10 seconds.'
            try {
                $process.Kill()
            } catch {
                $message += " The cleanup launcher could not be stopped: $($_.Exception.Message)"
            }
            return $message
        }
        if ($process.ExitCode -ne 0) {
            $message = "process-tree cleanup exited with code $($process.ExitCode)."
            try {
                $detail = [IO.File]::ReadAllText($stderr).Trim()
                if ($detail) { $message += " $detail" }
            } catch {
                # The exit code is enough when the cleanup launcher wrote no readable diagnostic.
            }
            return $message
        }
        return $null
    } catch {
        if (-not $started) {
            return "process-tree cleanup could not start: $($_.Exception.Message)"
        }
        return "process-tree cleanup failed: $($_.Exception.Message)"
    } finally {
        if ($process) {
            try { $process.Dispose() } catch { }
        }
        Remove-Item -LiteralPath @($stdout, $stderr) -Force -ErrorAction SilentlyContinue
    }
}

# Starts the target inside a separate launcher. Waiting on that launcher bounds even a target start
# that never returns; cleanup kills the launcher and any target process tree it created.
function Invoke-Probe([string]$Command, [string[]]$Arguments, [int]$TimeoutSeconds = $probeLimit) {
    $result = @{
        Code = -1
        Lines = @()
        TimedOut = $false
        StartError = $null
        CleanupProblem = $null
    }
    $stdout = [IO.Path]::GetTempFileName()
    $stderr = [IO.Path]::GetTempFileName()
    $process = $null
    $started = $false
    try {
        $argumentLine = @($Arguments | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' '
        $targetLine = '"' + $Command + '"'
        if ($argumentLine) { $targetLine += " $argumentLine" }
        $launcherArguments = '/d /s /c "' + $targetLine + '"'
        $process = Start-Process -FilePath $env:ComSpec -ArgumentList $launcherArguments -NoNewWindow -PassThru `
            -RedirectStandardOutput $stdout -RedirectStandardError $stderr -ErrorAction Stop
        $started = $true
        $null = $process.Handle  # Windows PowerShell 5.1 reads ExitCode only after the handle exists.
        if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
            $result.TimedOut = $true
            $result.CleanupProblem = Stop-ProcessTree $process.Id
        } else {
            $result.Code = $process.ExitCode
        }
    } catch {
        $result.StartError = $_.Exception.Message
        if ($started) { $result.CleanupProblem = Stop-ProcessTree $process.Id }
    } finally {
        try {
            $result.Lines = @([IO.File]::ReadAllLines($stdout))
        } catch {
            $result.Lines = @()
        }
        if ($started -and ($result.TimedOut -or $result.StartError)) {
            try {
                if (-not $process.HasExited) { $process.Kill() }
            } catch {
                $message = "the timed-out launcher could not be stopped: $($_.Exception.Message)"
                if ($result.CleanupProblem) {
                    $result.CleanupProblem += " $message"
                } else {
                    $result.CleanupProblem = $message
                }
            }
        }
        if ($process) {
            try { $process.Dispose() } catch { }
        }
        Remove-Item -LiteralPath @($stdout, $stderr) -Force -ErrorAction SilentlyContinue
    }
    return $result
}

function Show-CleanupProblem($Probe) {
    if ($Probe.CleanupProblem) {
        Write-Host "Cleanup warning: $($Probe.CleanupProblem)" -ForegroundColor Yellow
    }
}

# PEP 514 machine-wide registration; the Python install manager does not use it.
function Find-ClassicPython {
    $registrations = @(
        'HKLM:\SOFTWARE\Python\PythonCore\3.15\InstallPath'
        'HKLM:\SOFTWARE\Python\PythonCore\3.15-arm64\InstallPath'
    )
    foreach ($registration in $registrations) {
        $key = Get-ItemProperty -LiteralPath $registration -ErrorAction SilentlyContinue
        if ($key.ExecutablePath -and (Test-Path -LiteralPath $key.ExecutablePath -PathType Leaf)) {
            return $key.ExecutablePath
        }
    }
    return $null
}

function Test-DirectoryOnPath([string]$Directory) {
    $wanted = [IO.Path]::GetFullPath($Directory).TrimEnd([char[]]@(
        [IO.Path]::DirectorySeparatorChar, [IO.Path]::AltDirectorySeparatorChar
    ))
    foreach ($entry in $env:Path.Split([IO.Path]::PathSeparator)) {
        $candidate = $entry.Trim().Trim('"')
        if (-not $candidate) { continue }
        try {
            $candidate = [IO.Path]::GetFullPath($candidate).TrimEnd([char[]]@(
                [IO.Path]::DirectorySeparatorChar, [IO.Path]::AltDirectorySeparatorChar
            ))
        } catch {
            continue
        }
        if ([string]::Equals($wanted, $candidate, [StringComparison]::OrdinalIgnoreCase)) { return $true }
    }
    return $false
}

function Get-ProbeVersionText($Probe) {
    return "$($Probe.Lines | Select-Object -Last 1)".Trim()
}

function Get-ProbeFailureReason($Probe, [string]$Default) {
    if ($Probe.TimedOut) { return "did not finish within $probeLimit seconds" }
    if ($Probe.StartError) { return "could not start: $($Probe.StartError)" }
    return $Default
}

# Asks an interpreter for its version. Valid is false when the answer is no version.
function Get-PythonVersionProbe([string]$PythonPath) {
    $probe = Invoke-Probe $PythonPath @('-c', 'import sys;print(chr(46).join(map(str,sys.version_info[:3])))')
    Show-CleanupProblem $probe
    $text = Get-ProbeVersionText $probe
    $version = [version]'0.0'
    $valid = [version]::TryParse($text, [ref]$version)
    return @{ Probe = $probe; Text = $text; Version = $version; Valid = $valid }
}

function Get-PythonPathFix([string]$PythonPath) {
    if (-not $PythonPath) {
        return 'add the intended classic Python directory to PATH and check Settings > Apps > Advanced app settings > App execution aliases for conflicting python entries, then open a new terminal and run setup.ps1 again.'
    }
    $directory = [IO.Path]::GetDirectoryName($PythonPath)
    return "check Settings > Apps > Advanced app settings > App execution aliases for conflicting python entries and move '$directory' ahead of older entries on PATH, then open a new terminal and run setup.ps1 again."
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

function Invoke-Setup {
    $setupArgs = $args

    if (-not (Test-Command 'winget')) {
        Stop-Setup "'winget' was not found." "install or update 'App Installer' from the Microsoft Store, then run setup.ps1 again."
    }

    # Git: needed for git itself, and for Git Bash, which Claude Code's Bash tool and hooks use.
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
    Show-CleanupProblem $probe
    if ($probe.Code -ne 0 -or ($probe.Lines -join '').Trim() -ne 'ok') {
        $reason = Get-ProbeFailureReason $probe "returned exit code $($probe.Code) or unexpected output"
        Stop-Setup "Git Bash at $bash $reason." 'reinstall Git for Windows, then run setup.ps1 again.'
    }
    Write-Host "Git Bash: $bash"

    # Reuse machine-wide classic Python 3.15. Only an absent installation is installed, never upgraded.
    $classicPython = Find-ClassicPython
    if (-not $classicPython) {
        Install-Package 'Classic Python 3.15' 'Python.Python.3.15' -Scope 'machine' `
            -Custom 'Include_launcher=0'
        $classicPython = Find-ClassicPython
        if (-not $classicPython) {
            Stop-Setup 'classic Python 3.15 could not be discovered through PEP 514 after installation.' "if Python 3.15 is installed for one user only, run 'winget uninstall --id Python.Python.3.15 --exact', then run setup.ps1 again. Else check the installer's result and its machine-wide PEP 514 registration."
        }
    }

    # The old manager is not touched until this exact interpreter works and its directory is on PATH.
    $classic = Get-PythonVersionProbe $classicPython
    $classicVersionText = $classic.Text
    if ($classic.Probe.Code -ne 0 -or -not $classic.Valid) {
        $reason = Get-ProbeFailureReason $classic.Probe "returned exit code $($classic.Probe.Code) or an invalid version '$classicVersionText'"
        Stop-Setup "classic Python at $classicPython $reason." 'repair or reinstall classic Python 3.15, then run setup.ps1 again.'
    }
    if ($classic.Version.Major -ne 3 -or $classic.Version.Minor -ne 15) {
        Stop-Setup "classic Python at $classicPython is version $classicVersionText, not 3.15." 'correct its PEP 514 registration or reinstall classic Python 3.15, then run setup.ps1 again.'
    }
    $classicDirectory = [IO.Path]::GetDirectoryName($classicPython)
    if (-not (Test-DirectoryOnPath $classicDirectory)) {
        Stop-Setup "classic Python at $classicPython works, but its directory '$classicDirectory' is not on PATH." "add '$classicDirectory' to PATH, open a new terminal and run setup.ps1 again."
    }
    Write-Host "Classic Python: $classicPython ($classicVersionText)"

    # 0x8A150014 means that exact package is absent. Other query failures are not proof of absence.
    $managerQuery = Invoke-Probe 'winget' @(
        'list', '--id', 'Python.PythonInstallManager', '--exact', '--source', 'winget',
        '--accept-source-agreements', '--disable-interactivity'
    )
    Show-CleanupProblem $managerQuery
    if ($managerQuery.Code -eq 0) {
        Write-Host '== Remove old Python install manager'
        # Removing this package leaves its installed runtimes alone. It has no time limit: a kill could cut it off halfway.
        winget uninstall --id 'Python.PythonInstallManager' --exact --source winget --silent `
            --accept-source-agreements --disable-interactivity
        $managerRemovalCode = $LASTEXITCODE
        Update-SessionPath
        if ($managerRemovalCode -ne 0) {
            $hex = '0x{0:X8}' -f $managerRemovalCode
            Stop-Setup "the old Python install manager could not be removed (exit code $hex)." "run 'winget uninstall --id Python.PythonInstallManager --exact' by hand to see the error, then run setup.ps1 again."
        }
        Write-Host 'Old Python install manager removed; installed Python runtimes were left alone. Restart Claude Code and open a new terminal before more work.' -ForegroundColor Yellow
    } elseif ($managerQuery.Code -eq -1978335212) {
        Write-Host 'Old Python install manager: not installed.'
    } else {
        $hex = '0x{0:X8}' -f $managerQuery.Code
        $reason = Get-ProbeFailureReason $managerQuery "returned exit code $hex"
        Stop-Setup "the old Python install manager query was inconclusive: $reason." "run 'winget list --id Python.PythonInstallManager --exact' by hand, resolve the error, then run setup.ps1 again."
    }

    # Check the first python application on PATH: that is the one the hooks and setup.py use.
    $pythonCommand = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $pythonCommand) {
        Stop-Setup "no 'python' application was found on PATH." (Get-PythonPathFix '')
    }
    $pythonPath = $pythonCommand.Source
    if (-not $pythonPath) { $pythonPath = $pythonCommand.Definition }
    if (-not $pythonPath -or -not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
        $displayPath = if ($pythonPath) { $pythonPath } else { 'python' }
        Stop-Setup "the first 'python' application on PATH ($displayPath) does not exist." (Get-PythonPathFix $pythonPath)
    }
    $onPath = Get-PythonVersionProbe $pythonPath
    $pythonVersionText = $onPath.Text
    if ($onPath.Probe.Code -ne 0 -or -not $onPath.Valid) {
        $defaultReason = if ($onPath.Probe.Code -ne 0) {
            "returned exit code $($onPath.Probe.Code) instead of a version"
        } else {
            "returned an invalid version '$pythonVersionText'"
        }
        $reason = Get-ProbeFailureReason $onPath.Probe $defaultReason
        Stop-Setup "'python' at $pythonPath $reason." (Get-PythonPathFix $pythonPath)
    }
    if ($onPath.Version -lt $minPython) {
        Stop-Setup "$pythonPath is Python $pythonVersionText, and this setup needs $minPython or later." (Get-PythonPathFix $pythonPath)
    }
    Write-Host "Python: $pythonVersionText ($pythonPath)"

    # GitHub CLI: for branches and pull requests.
    Install-Package 'GitHub CLI' 'GitHub.cli'
    if (-not (Test-Command 'gh')) {
        Stop-Setup "the 'gh' command is not available after installing GitHub CLI." 'open a new PowerShell window and run setup.ps1 again.'
    }

    # .NET: heavy script work runs as C# file-based apps ('dotnet run job.cs'), see rules/scripts.md.
    Install-Package '.NET 10 SDK' 'Microsoft.DotNet.SDK.10'
    $probe = Invoke-Probe 'dotnet' @('--list-sdks')
    Show-CleanupProblem $probe
    $sdk = $probe.Lines | Where-Object { $_ -like '10.*' } | Select-Object -Last 1
    if (-not $sdk) {
        $reason = Get-ProbeFailureReason $probe "returned no .NET 10 SDK (exit code $($probe.Code))"
        Stop-Setup ".NET SDK check $reason." "run 'winget install --id Microsoft.DotNet.SDK.10 --exact' to see the error, or install it from https://dotnet.microsoft.com/download, then run setup.ps1 again."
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
    Write-Host '  2. Run "gh auth login" to sign in to GitHub (inside a Claude Code chat: ! gh auth login).'
}

Invoke-Setup @args
