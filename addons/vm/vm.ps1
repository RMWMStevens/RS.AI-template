<#
Behind the Reset shortcut that setup-vm.ps1 makes: vm.ps1 {name}. It goes back to the clean checkpoint, after it showed the work
that is not on GitHub. Before that it copies the VM's records to this PC (vm_copy.ps1), and it wipes nothing when the copy
fails. -WithoutCopy wipes without one, for a VM that is broken. Hyper-V needs administrator rights, so it asks for them.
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

function Start-Guest {
    if ((Get-VM -Name $Name).State -ne 'Running') { Start-VM -Name $Name }
    for ($i = 0; $i -lt 40; $i++) {
        if ((Invoke-Guest 'true').Code -eq 0) { return $true }
        Start-Sleep -Seconds 3
    }
    return $false
}

try {
    $started = Start-Guest
    # First the autopilot's queue: its sync commits and pushes the file, so the search below does not list it
    Write-Host 'Saving the queue of the autopilot...'
    $queue = if ($started) {
        Invoke-Guest @'
rs=~/dev/RS.AI
if [ ! -f "$rs/scripts/autopilot/saved_queue.py" ] || [ ! -d ~/.rs-autopilot ]; then
  echo 'No queue: no autopilot ran in the VM.'
else
  cd "$rs" && python3 scripts/autopilot/autopilot.py save-queue
fi
'@
    }
    if ($queue -and $queue.Code -eq 0) { Write-Host $queue.Text }
    elseif ($queue -and $queue.Text) {
        $why = if ($queue.Text -like 'Queue NOT saved*') { $queue.Text } else { "Queue NOT saved: $($queue.Text)" }
        Write-Host $why -ForegroundColor Yellow
    }
    else { Write-Host 'Queue NOT saved: the VM did not answer.' -ForegroundColor Yellow }
    Write-Host 'Looking for work that is not on GitHub...'
    $work = if ($started) {
        Invoke-Guest @'
count() { printf '%s' "$1" | grep -c ''; }
find ~ -name .git -prune -not -path '*/node_modules/*' -not -path '*/.cache/*' 2>/dev/null | while read -r g; do
  d=$(dirname "$g")
  # HEAD too: a checkout on no branch can hold commits
  if n=$(git -C "$d" status --porcelain 2>/dev/null) && s=$(git -C "$d" stash list 2>/dev/null) &&
      c=$(git -C "$d" log --oneline --branches HEAD --not --remotes 2>/dev/null); then
    [ -z "$n$c$s" ] || echo "$d: $(count "$n") changed files, $(count "$c") commits not pushed, $(count "$s") stashes"
  else echo "$d: could not be checked"; fi
done
echo CHECKED
'@
    }
    if (-not $work -or $work.Text -notmatch '(?m)^CHECKED$') { Write-Host 'It could not be checked: there may be work that you lose.' -ForegroundColor Yellow }
    elseif ($work.Text -ne 'CHECKED') { Write-Host "You lose this:`n$($work.Text -replace '(?m)^CHECKED$', '')" -ForegroundColor Yellow }
    else { Write-Host 'All work in git repos is on GitHub.' }
    Write-Host 'A reset removes everything you did in the VM since it was made. Lost are the work above that is not on GitHub, your sign-ins, the files of background jobs (~/.claude/jobs), caches, programs installed later and other files outside a git repo.'
    . (Join-Path $PSScriptRoot 'vm_copy.ps1')
    $ssh = '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', '-o', 'ConnectionAttempts=1', $Name
    if ($WithoutCopy) { Write-Host '-WithoutCopy: nothing is copied to this PC. Also lost for good: the chat transcripts, the records of the autopilot, the private word lists and the Android debug keys.' -ForegroundColor Yellow }
    elseif ($started) { Show-VmCopyList $ssh }
    else { Write-Host 'It first copies its records to this PC. The VM does not answer, so their sizes are not known.' -ForegroundColor Yellow }
    if ((Read-Host "Type $Name to reset it") -ne $Name) { Write-Host 'Nothing changed.' }
    else {
        if (-not $WithoutCopy) {
            try { Save-VmCopy $Name $ssh }
            catch { throw "the copy failed, so nothing is wiped: $_`nTo wipe the VM without a copy, run:`n  powershell -ExecutionPolicy Bypass -File `"$PSCommandPath`" $Name -WithoutCopy" }
        }
        Stop-VM -Name $Name -TurnOff -Force
        Restore-VMCheckpoint -VMName $Name -Name 'Clean' -Confirm:$false
        Set-VM -Name $Name -Notes 'ready'  # the checkpoint can bring back the note from before it was made
        # The checkpoint can bring back old network rules: the ones of the test devices are set again, as they are now
        . (Join-Path $PSScriptRoot 'phones.ps1') -Define
        Set-PhoneRules $Name (Get-PhoneConfig $PSScriptRoot).phones
        Start-VM -Name $Name
        Write-Host "$Name is clean again. Open the terminal profile '$Name' and type: first-steps"
    }
} catch { Write-Host "STOPPED: $_" -ForegroundColor Red }
Read-Host 'Press Enter to close'
