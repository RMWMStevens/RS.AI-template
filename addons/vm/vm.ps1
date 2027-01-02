<#
Behind the Reset shortcut that setup-vm.ps1 makes: vm.ps1 {name}. It goes back to the clean checkpoint, after it showed the work
that is not on GitHub. When that check is incomplete, it first asks whether to go on; Enter keeps the VM. Before the wipe it
copies the VM's records to this PC (vm_copy.ps1), and it wipes nothing when the copy fails. -WithoutCopy wipes without one,
for a VM that is broken. Hyper-V needs administrator rights, so it asks for them.
#>
param([string]$Name, [switch]$WithoutCopy)
$ErrorActionPreference = 'Stop'
$admin = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $admin.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process powershell.exe -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" $Name$(if ($WithoutCopy) { ' -WithoutCopy' })"
    exit
}

function Invoke-Guest($command) {
    $old, $ErrorActionPreference = $ErrorActionPreference, 'Continue'
    try {
        $out = $command.Replace("`r`n", "`n") | & ssh.exe -o BatchMode=yes -o ConnectTimeout=5 -o ConnectionAttempts=1 $Name "tr -d '\r' | bash" 2>&1 | ForEach-Object { "$_" }
        return [pscustomobject]@{ Code = $LASTEXITCODE; Text = ($out -join "`n") }
    } finally { $ErrorActionPreference = $old }
}

try {
    . (Join-Path $PSScriptRoot 'vm_copy.ps1')  # Start-VmForCopy, Save-VmCopy and the save of the queue
    $ssh = '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', '-o', 'ConnectionAttempts=1', $Name
    # A VM that cannot be started counts as one that does not answer: it can still be reset
    $started, $noStart = $false, ''
    try { $started = Start-VmForCopy $Name $ssh } catch { $noStart = " ($_)" }
    # First the autopilot's queue: its sync commits and pushes the file, so the search below does not list it
    Write-Host 'Saving the queue of the autopilot...'
    Write-QueueSaved $(if ($started) { Invoke-Guest $VmSaveQueue })
    Write-Host 'Looking for work that is not on GitHub...'
    $work = if ($started) {
        Invoke-Guest @'
count() { printf '%s' "$1" | grep -c ''; }
# Left out: caches, and the throwaway files of background jobs (~/.claude*/jobs itself: * in -path also matches a /)
LC_ALL=C find ~ -ignore_readdir_race \( -name node_modules -o -name .cache -o -path "$HOME/.claude*/jobs" ! -path "$HOME/.claude*/*/*jobs" \) \
    -prune -o -name .git -prune -print 2>&1 | while read -r g; do
  # An error of find, such as a folder it may not read: nothing in there was looked at
  case $g in find:*) echo "$g: could not be checked"; continue;; esac
  d=$(dirname "$g")
  # HEAD too: a checkout on no branch can hold commits. Not without a first commit: git log fails on that name. A branch
  # file that is there but broken stays an error
  head=HEAD
  if ! git -C "$d" --git-dir=.git rev-parse -q --verify HEAD >/dev/null 2>&1 &&
      ref=$(git -C "$d" --git-dir=.git symbolic-ref -q HEAD 2>/dev/null) &&
      [ ! -e "$(git -C "$d" --git-dir=.git rev-parse --path-format=absolute --git-path "$ref")" ]; then head=; fi
  # --git-dir: a broken .git inside a repo must not show that repo
  if n=$(git -C "$d" --git-dir=.git status --porcelain 2>/dev/null) && s=$(git -C "$d" --git-dir=.git stash list 2>/dev/null) &&
      c=$(git -C "$d" --git-dir=.git log --oneline --branches $head --not --remotes 2>/dev/null); then
    [ -z "$n$c$s" ] || echo "$d: $(count "$n") changed files, $(count "$c") commits not pushed, $(count "$s") stashes"
  else echo "$d: could not be checked"; fi
done
echo CHECKED
'@
    }
    # Why the check is incomplete. It stays empty when the search saw everything
    $gap = if (-not $started) { "the VM does not answer$noStart" }
    elseif ($work.Code -ne 0 -or $work.Text -notmatch '(?m)^CHECKED$') { 'it ended early, so not every folder was looked at' }
    elseif ($work.Text -match '(?m): could not be checked$') { 'not everything could be checked (see above)' }
    $found = "$($work.Text -replace '(?m)^CHECKED$', '')".Trim()
    if ($gap) {
        if ($found) { Write-Host "The check found:`n$found" -ForegroundColor Yellow }
        Write-Host "The check for work that is not on GitHub is incomplete: $gap.`nYou may lose work that it did not see." -ForegroundColor Yellow
    } elseif ($found) { Write-Host "You lose this:`n$found" -ForegroundColor Yellow }
    else { Write-Host 'All work in git repos is on GitHub. The folders of background jobs are not searched.' }
    if ($gap -and (Read-Host 'Go on anyway? (y/N)') -ne 'y') { Write-Host 'Nothing changed.'; return }
    Write-Host 'A reset removes everything you did in the VM since it was made. Lost are the work above that is not on GitHub, your sign-ins, the files of background jobs (~/.claude*/jobs), caches, programs installed later and other files outside a git repo.'
    if ($WithoutCopy) { Write-Host '-WithoutCopy: nothing is copied to this PC. Also lost for good: the chat transcripts, the records of the autopilot, the private word lists and the Android debug keys.' -ForegroundColor Yellow }
    elseif ($started) { Show-VmCopyList $ssh }
    else { Write-Host 'It first copies its records to this PC. The VM does not answer, so their sizes are not known.' -ForegroundColor Yellow }
    if ((Read-Host "Type $Name to reset it") -ne $Name) { Write-Host 'Nothing changed.'; return }
    if (-not $WithoutCopy) {
        try { Save-VmCopy $Name $ssh }
        catch { throw "the copy failed, so nothing is wiped: $_`nTo wipe the VM without a copy, run:`n  powershell -ExecutionPolicy Bypass -File `"$PSCommandPath`" $Name -WithoutCopy" }
    }
    # A VM that could not be started is off already
    if ((Get-VM -Name $Name).State -ne 'Off') { Stop-VM -Name $Name -TurnOff -Force }
    Restore-VMCheckpoint -VMName $Name -Name 'Clean' -Confirm:$false
    Set-VM -Name $Name -Notes 'ready'  # the checkpoint can bring back the note from before it was made
    # The checkpoint can bring back old network rules: the ones of the test devices are set again, as they are now
    . (Join-Path $PSScriptRoot 'phones.ps1') -Define
    Set-PhoneRules $Name (Get-PhoneConfig $PSScriptRoot).phones
    Start-VM -Name $Name
    Write-Host "$Name is clean again. Open the terminal profile '$Name' and type: first-steps"
    Write-Host "If you ran setup-vm.ps1 again after the VM was made, run it again first with the same switches: the reset took away what it added."
} catch { Write-Host "STOPPED: $_" -ForegroundColor Red }
finally { Read-Host 'Press Enter to close' }
