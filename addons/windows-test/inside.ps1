# Runs in Windows Sandbox, started by runner.py as SYSTEM. Nothing is installed: Git and Python are folders of the PC,
# read-only at C:\git and C:\python, which the set-up copies. One sandbox runs one test after another, each as a new user:
#   -Step Setup       once per sandbox
#   -Step Start -N n  starts the step Test as a task of SYSTEM, which goes on by itself
#   -Step Test -N n   makes a user, runs the step Run as that user, removes what the user left and checks that
#   -Step Run         as that user: tests the code of C:\work and writes to C:\work\out, result.json last
# The answers of SYSTEM in C:\out\n (done.json, clean.json) carry the token of the runner, which the user cannot read.
param([ValidateSet('Setup', 'Start', 'Test', 'Run')][string]$Step, [int]$N = 0, [int]$Runs = 4, [string]$Token = '')
$ErrorActionPreference = 'Stop'
$source = "C:\in\$N"
$target = "C:\out\$N"
$work = 'C:\work'
$tools = "$env:ProgramFiles\rs-tools"  # there a user may read and run, but not write
$results = "$work\out"
$unreadableList = 'C:\Windows\rs-unreadable.txt'
$outputs = 'suite.txt', 'run_pii_fixtures.txt', 'run_secrets_fixtures.txt', 'steps.txt', 'git.txt', 'result.json'
$mapped = 'in', 'out', 'git', 'python'

function Note($text) { "$(Get-Date -Format HH:mm:ss) $text" | Add-Content "$results\steps.txt" -Encoding UTF8 }

# A rename, so the reader never gets half a file
function Write-Answer($path, $value) {
    [IO.File]::WriteAllText("$path.tmp", ($value | ConvertTo-Json -Compress -Depth 3))
    Move-Item -LiteralPath "$path.tmp" -Destination $path -Force
}

function Test-Link($item) { [bool]($item.Attributes -band [IO.FileAttributes]::ReparsePoint) }

# The paths in the shared places that $sid owns, and those whose owner cannot be read, with a "?" in front. Of C:\ only
# what is directly in it.
function Find-Owned($sid) {
    $todo = New-Object Collections.Queue
    foreach ($place in 'C:\', 'C:\ProgramData', 'C:\Users\Public', 'C:\Windows\Temp') { $todo.Enqueue($place) }
    while ($todo.Count) {
        $place = $todo.Dequeue()
        # What is gone by now is skipped: Windows' own programs make and remove files all the time
        try { $items = @(Get-ChildItem -LiteralPath $place -Force) }
        catch [Management.Automation.ItemNotFoundException] { continue }
        catch { "?$place"; continue }
        foreach ($item in $items) {
            if ($place -eq 'C:\' -and $mapped -contains $item.Name) { continue }
            # .NET cuts a dot or space at the end of a name off, so the owner of such a path cannot be read
            if ($item.Name -match '[. ]$') { "?$($item.FullName)"; continue }
            try {
                $type = if ($item.PSIsContainer) { [IO.Directory] } else { [IO.File] }
                $owner = $type::GetAccessControl($item.FullName).GetOwner([Security.Principal.SecurityIdentifier]).Value
            } catch [IO.FileNotFoundException], [IO.DirectoryNotFoundException] { continue }
            catch { "?$($item.FullName)"; continue }
            if ($owner -eq $sid) { $item.FullName }
            elseif ($place -ne 'C:\' -and $item.PSIsContainer -and -not (Test-Link $item)) { $todo.Enqueue($item.FullName) }
        }
    }
}

# Removes a file or a folder with all in it, also what is read-only. A link is removed itself, never followed. No shell
# reads a name: the user of a test chose them.
function Remove-Tree($path) {
    $item = Get-Item -LiteralPath $path -Force
    if ($item.PSIsContainer -and -not (Test-Link $item)) {
        foreach ($child in @(Get-ChildItem -LiteralPath $path -Force)) { Remove-Tree $child.FullName }
    }
    if ($item.Attributes -band [IO.FileAttributes]::ReadOnly) {
        $item.Attributes = $item.Attributes -band (-bnot [IO.FileAttributes]::ReadOnly)
    }
    $item.Delete()
}

function Get-Programs($sid) {
    foreach ($program in Get-CimInstance Win32_Process) {
        $owner = Invoke-CimMethod -InputObject $program -MethodName GetOwnerSid -ErrorAction SilentlyContinue
        if ($owner -and $owner.Sid -eq $sid) { $program }
    }
}

function Get-Tasks($user, $sid) {
    Get-ScheduledTask | Where-Object {
        $id = $_.Principal.UserId
        $id -and (($id -replace '^.*\\') -eq $user -or $id -eq $sid)
    }
}

# Ends all the user does: no new logon, no task, no program
function Stop-Tester($user, $sid, $removed) {
    Disable-LocalUser -Name $user
    foreach ($task in @(Get-Tasks $user $sid)) {
        $task | Unregister-ScheduledTask -Confirm:$false
        $removed.tasks++
    }
    foreach ($try in 1..5) {
        $programs = @(Get-Programs $sid)
        if (-not $programs) { return }
        foreach ($program in $programs) {
            Stop-Process -Id $program.ProcessId -Force -ErrorAction SilentlyContinue
            $removed.programs++
        }
        Start-Sleep 1
    }
}

# Whether Windows still has the registry of $sid open. reg.exe looks: PowerShell could keep it open itself
function Test-Registry($sid) { [bool]((cmd /c 'reg query HKEY_USERS 2>nul') -match [regex]::Escape($sid)) }

# Windows keeps the registry of a user open after their task ended (ProfSvc holds it), and a profile that is open cannot
# be removed. So that service stops, the registry is closed, and the service starts again. That fails when it comes too
# soon after the task, so it is tried a few times. The services that depend on ProfSvc (UserManager) start only once the
# profile is gone: they can open it again
function Remove-Profile($sid) {
    $also = @((Get-Service ProfSvc).DependentServices | Where-Object Status -eq 'Running' | ForEach-Object Name)
    try {
        foreach ($try in 1..5) {
            if (-not (Test-Registry $sid)) { break }
            Start-Sleep 2
            Stop-Service ProfSvc -Force
            foreach ($hive in "HKU\${sid}_Classes", "HKU\$sid") { cmd /c "reg unload $hive >nul 2>&1" }
            Start-Service ProfSvc
        }
        foreach ($try in 1..10) {
            $userProfile = Get-CimInstance Win32_UserProfile -Filter "SID='$sid'"
            if (-not $userProfile) { break }
            try { Remove-CimInstance -InputObject $userProfile } catch { Start-Sleep 2 }
        }
    } finally {
        foreach ($name in @('ProfSvc') + $also) { Start-Service $name }
    }
}

function Remove-Tester($user, $sid, $removed) {
    Remove-Profile $sid
    foreach ($path in @(Find-Owned $sid | Where-Object { -not $_.StartsWith('?') }) + $work) {
        try {
            Remove-Tree $path
            $removed.files++
        } catch { }  # the check after this names what is still there
    }
    Remove-LocalUser -Name $user
}

function Find-Left($user, $sid) {
    if (Get-Programs $sid) { 'programs of the user' }
    if (Get-LocalUser | Where-Object Name -eq $user) { 'the user' }
    if ((Get-CimInstance Win32_UserProfile -Filter "SID='$sid'") -or (Test-Path -LiteralPath "C:\Users\$user")) { 'the profile' }
    if (Test-Path -LiteralPath $work) { 'the work folder' }
    if (Get-Tasks $user $sid) { 'tasks of the user' }
    $known = @(Get-Content -LiteralPath $unreadableList -Encoding UTF8 -ErrorAction SilentlyContinue)  # empty: no file
    Find-Owned $sid | Where-Object { $known -notcontains $_ }
}

# The tests, as the user of this test
function Invoke-Run {
    $env:Path = "$tools\git\cmd;$tools\python;$env:Path"
    try {
        Note 'getting the code'
        # The bundle holds main and, on top of it, what is tested. cmd keeps what git and python print on stderr out of
        # PowerShell's error handling
        cmd /c "git config --global user.name test && git config --global user.email test@example.com && git init -q -b test $work\RS.AI && cd /d $work\RS.AI && git fetch -q $work\code.bundle refs/windows-test-work/head:refs/heads/suite >$results\git.txt 2>&1 && git update-ref refs/remotes/origin/main suite~1 && git checkout -q suite >>$results\git.txt 2>&1"
        if ($LASTEXITCODE) { throw "git: exit code $LASTEXITCODE, see git.txt" }
        Note "$(python --version), $(git --version), user $env:USERNAME"
        $start = Get-Date
        $codes = @{}
        if (Test-Path -LiteralPath "$work\files.txt") {  # only these test files
            $codes.ran = 0
            $codes.failed = 0
            foreach ($file in Get-Content -LiteralPath "$work\files.txt" -Encoding UTF8) {
                $folder = Split-Path $file
                $name = Split-Path $file -Leaf
                $command = if ($name -like 'run_*_fixtures.py') { "python -B $file" } else { "python -B -m unittest discover -s $folder -p $name" }
                cmd /c "cd /d $work\RS.AI && $command >>$results\suite.txt 2>&1"
                if ($LASTEXITCODE) { $codes.failed++ }
                $codes.ran++
            }
        } else {
            cmd /c "cd /d $work\RS.AI && python -B hooks\tests\run_parallel.py --runs $Runs >$results\suite.txt 2>&1"
            $codes.suite = $LASTEXITCODE
            foreach ($name in 'pii', 'secrets') {
                cmd /c "cd /d $work\RS.AI && python -B hooks\tests\run_${name}_fixtures.py >$results\run_${name}_fixtures.txt 2>&1"
                $codes.$name = $LASTEXITCODE
            }
        }
        $codes.seconds = [int]((Get-Date) - $start).TotalSeconds
        Note 'done'
        Write-Answer "$results\result.json" $codes
    } catch {
        Note "stopped: $_"
        Write-Answer "$results\result.json" @{ stopped = "$_" }
    }
}

# One test, as SYSTEM: makes the user, waits for its tests, then removes what it left
function Invoke-Test {
    $user = "tester$N"
    $sid = $null
    $why = 'the tests ended without a result'
    New-Item -ItemType Directory -Force $results, $target | Out-Null
    try {
        $password = "Aa1!$([guid]::NewGuid())"
        $sid = (New-LocalUser $user -Password (ConvertTo-SecureString $password -AsPlainText -Force)).SID.Value
        Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $user  # Users: no administrator
        icacls $work /grant "${user}:(OI)(CI)F" | Out-Null
        if ($LASTEXITCODE) { throw "icacls: exit code $LASTEXITCODE" }
        # Copies in the sandbox: the user needs no right on C:\in
        foreach ($name in 'inside.ps1', 'code.bundle', 'files.txt') {
            if (Test-Path -LiteralPath "$source\$name") { Copy-Item -LiteralPath "$source\$name" -Destination "$work\$name" }
        }
        $action = New-ScheduledTaskAction -Execute powershell.exe -Argument "-NoProfile -ExecutionPolicy Bypass -File $work\inside.ps1 -Step Run -Runs $Runs"
        Register-ScheduledTask "suite$N" -Action $action -User $user -Password $password | Out-Null
        Start-ScheduledTask "suite$N"
        $started = Get-Date
        $ran = $false
        while (-not (Test-Path -LiteralPath "$results\result.json")) {
            if ((Get-ScheduledTask "suite$N").State -eq 'Running') {
                $ran = $true
            } elseif ($ran -or ((Get-Date) - $started).TotalSeconds -gt 120) {
                $why = "the task of the tests ended with $((Get-ScheduledTaskInfo "suite$N").LastTaskResult)"
                break
            }
            Start-Sleep 2
        }
    } catch { $why = "$_" }

    $removed = @{ programs = 0; tasks = 0; files = 0 }
    $left = @()
    try {
        if ($sid) { Stop-Tester $user $sid $removed }
    } catch { $left += "ending the user failed: $_" }
    if (-not (Test-Path -LiteralPath "$results\result.json")) { Write-Answer "$results\result.json" @{ stopped = $why } }
    foreach ($name in $outputs) {
        if (Test-Path -LiteralPath "$results\$name" -PathType Leaf) { Copy-Item -LiteralPath "$results\$name" -Destination "$target\$name" -Force }
    }
    Write-Answer "$target\done.json" @{ token = $Token }
    try {
        if (-not $sid) { throw 'the user was not made' }
        Remove-Tester $user $sid $removed
        $left += @(Find-Left $user $sid)
    } catch { $left += "the clean-up failed: $_" }
    Write-Answer "$target\clean.json" @{ token = $Token; removed = $removed; left = @($left | Select-Object -First 20 | ForEach-Object { "$_" }) }
}

# Once per sandbox
function Invoke-Setup {
    New-Item -ItemType Directory -Force $target | Out-Null
    $answer = @{ token = $Token }
    try {
        # Without this Windows checks the reputation of each unsigned program for minutes: there is no network
        cmd /c 'reg add HKLM\SYSTEM\CurrentControlSet\Control\CI\Policy /v VerifiedAndReputablePolicyState /t REG_DWORD /d 0 /f && CiTool.exe --refresh --json' >$null 2>&1
        # Windows PowerShell logs its command line, which holds the token: only SYSTEM and administrators read that log
        wevtutil.exe sl 'Windows PowerShell' '/ca:O:BAG:SYD:(A;;0x7;;;SY)(A;;0x7;;;BA)'
        if ($LASTEXITCODE) { throw "wevtutil: exit code $LASTEXITCODE" }
        # Windows starts a task of a user only with the right "Log on as a batch job": Administrators, Backup Operators,
        # Performance Log Users and Users get it
        Set-Content -LiteralPath C:\Windows\rs-rights.inf -Encoding Unicode -Value '[Unicode]', 'Unicode=yes', '[Version]', 'signature="$CHICAGO$"', 'Revision=1', '[Privilege Rights]', 'SeBatchLogonRight = *S-1-5-32-544,*S-1-5-32-551,*S-1-5-32-559,*S-1-5-32-545'
        secedit /configure /db C:\Windows\rs-rights.sdb /cfg C:\Windows\rs-rights.inf /areas USER_RIGHTS /quiet | Out-Null
        if ($LASTEXITCODE) { throw "secedit: exit code $LASTEXITCODE" }
        # From a folder of the PC, Python takes 4 to 9 times as long to start as from a copy
        foreach ($name in 'git', 'python') {
            robocopy "C:\$name" "$tools\$name" /E /MT:8 /NFL /NDL /NJH /NJS /NP /R:2 /W:1 | Out-Null
            if ($LASTEXITCODE -ge 8) { throw "copying ${name}: robocopy exit code $LASTEXITCODE" }
        }
        # What even SYSTEM cannot read before the first test: no test made that
        Set-Content -LiteralPath $unreadableList -Encoding UTF8 -Value @(Find-Owned 'nobody')
    } catch { $answer.failed = "$_" }
    Write-Answer "$target\done.json" $answer
}

if ((Test-Path 'C:\Dev') -or -not (Test-Path 'C:\Users\WDAGUtilityAccount')) { throw 'this is no sandbox.' }
switch ($Step) {
    'Setup' { Invoke-Setup }
    'Start' {
        $action = New-ScheduledTaskAction -Execute powershell.exe -Argument "-NoProfile -ExecutionPolicy Bypass -File $source\inside.ps1 -Step Test -N $N -Runs $Runs -Token $Token"
        Register-ScheduledTask "supervise$N" -Action $action -User 'NT AUTHORITY\SYSTEM' | Out-Null
        Start-ScheduledTask "supervise$N"
    }
    'Test' { Invoke-Test }
    'Run' { Invoke-Run }
}
