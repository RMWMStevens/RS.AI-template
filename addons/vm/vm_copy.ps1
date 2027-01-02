# The copy of the VM's records to this PC, before something wipes the VM. vm.ps1 (Reset) and setup-vm.ps1 (-Rebuild, -Remove)
# load it. One packed file in ~/.rs-ai/vm-copies holds the chat transcripts, the autopilot folder, the .rs-ai folder with the
# private word lists and the Android debug keys. Never sign-ins, SSH or adb keys. Never to GitHub: chats can hold private text.
# $ssh is what ssh.exe gets before the command, with the host last.

# Windows PowerShell that PowerShell 7 started through another program (Python, cmd) looks in 7's module folders first,
# cannot load those modules, and then misses commands such as Get-FileHash. Also for setup-vm.ps1, which loads this file.
if ($PSVersionTable.PSEdition -eq 'Desktop') { $env:PSModulePath = "$PSHOME\Modules;$env:PSModulePath" }

# The save of the autopilot's queue before a wipe (vm.ps1 and -Rebuild): its sync commits and pushes the file, so
# `take-up` finds it in the new VM
$VmSaveQueue = @'
rs=~/dev/RS.AI
if [ ! -f "$rs/scripts/autopilot/saved_queue.py" ] || [ ! -d ~/.rs-autopilot ]; then
  echo 'No queue: no autopilot ran in the VM.'
else
  cd "$rs" && python3 scripts/autopilot/autopilot.py save-queue
fi
'@

function Write-QueueSaved($queue) {
    # $queue: the exit code and output of $VmSaveQueue, or nothing when the VM did not answer. A failure only warns
    if ($queue -and $queue.Code -eq 0) { Write-Host $queue.Text }
    elseif ($queue -and $queue.Text) {
        $why = if ($queue.Text -like 'Queue NOT saved*') { $queue.Text } else { "Queue NOT saved: $($queue.Text)" }
        Write-Host $why -ForegroundColor Yellow
    }
    else { Write-Host 'Queue NOT saved: the VM did not answer.' -ForegroundColor Yellow }
}

# What both scripts in the VM look at. A part that is not there is named, and is no failure
$VmCopyParts = @'
cd ~ || exit 1
shopt -s nullglob
parts=() missing=()
for name in '.claude*/projects' .vibe/logs .rs-autopilot .rs-ai '.android/*.keystore'; do
  found=()
  for p in $name; do [ -e "$p" ] && found+=("$p"); done
  if [ ${#found[@]} -gt 0 ]; then parts+=("${found[@]}"); else missing+=("$name"); fi
done
'@

$VmCopyList = $VmCopyParts + @'

for p in "${parts[@]}"; do printf '  %s\t%s\n' "$(du -sh --exclude=.rs-autopilot/vibe "$p" | cut -f1)" "$p"; done
for p in "${missing[@]}"; do echo "  not there: $p"; done
'@

# The packed file goes to stdout, its sha256 to stderr. tar's exit code 1 says that a file changed while it read it, as a
# running chat does: no failure
$VmCopySend = $VmCopyParts + @'

for p in "${missing[@]}"; do echo "NOT THERE $p" >&2; done
[ ${#parts[@]} -gt 0 ] || { echo NOTHING >&2; exit 0; }
for p in .rs-ai/*terms*.txt .android/*.keystore; do [ -f "$p" ] && [ ! -L "$p" ] && echo "KEPT $p" >&2; done  # a link's file is not in the copy
exec 3> >(sha256sum >&2)
summed=$!
{ tar -czf - --exclude=.rs-autopilot/vibe --exclude=.credentials.json --exclude=oidc_tokens.json --exclude='.claude.json*' \
    --exclude='id_rsa*' --exclude='id_ed25519*' --exclude=adbkey --exclude=adbkey.pub "${parts[@]}"; [ $? -le 1 ]; } | tee /dev/fd/3
status=("${PIPESTATUS[@]}")
exec 3>&-
wait $summed
[ "${status[0]}" = 0 ] && [ "${status[1]}" = 0 ]
'@

function Start-VmSsh($ssh, $script) {
    # The script goes as part of the command, so no quotes or line ends get lost
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($script.Replace("`r", '')))
    $arguments = @('-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=4') + $ssh + "echo $encoded | base64 -d | bash"
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = 'ssh.exe'
    $start.Arguments = ($arguments | ForEach-Object { '"' + ($_ -replace '"', '\"') + '"' }) -join ' '
    $start.UseShellExecute = $false
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    [Diagnostics.Process]::Start($start)
}

function Invoke-VmScript($ssh, $script) {
    # Runs a script with a short output. Returns its exit code, output and errors
    $p = Start-VmSsh $ssh $script
    $errors = $p.StandardError.ReadToEndAsync()
    $text = $p.StandardOutput.ReadToEnd()
    $p.WaitForExit()
    [pscustomobject]@{ Code = $p.ExitCode; Text = $text; Errors = $errors.Result }
}

function Start-VmForCopy($name, $ssh) {
    # A VM that is off is started first. False when it does not answer
    if ((Get-VM -Name $name).State -ne 'Running') { Start-VM -Name $name }
    for ($i = 0; $i -lt 40; $i++) {
        if ((Invoke-VmScript $ssh 'true').Code -eq 0) { return $true }
        Start-Sleep -Seconds 3
    }
    return $false
}

function Show-VmCopyList($ssh) {
    # What the copy will hold, with sizes
    Write-Host "It first copies these to $(Join-Path $HOME '.rs-ai\vm-copies') on this PC:"
    $done = Invoke-VmScript $ssh $VmCopyList
    if ($done.Code) { Write-Host "  They could not be listed: $($done.Errors.Trim())" -ForegroundColor Yellow }
    else { Write-Host $done.Text.TrimEnd() }
}

function Open-VmCopyFile($path) { [IO.File]::Create($path) }

function Save-VmCopy($name, $ssh) {
    # Makes the copy, proves it complete and says where it is. Throws when it cannot, and leaves no half copy
    if (-not (Start-VmForCopy $name $ssh)) { throw 'the VM does not answer, so nothing could be copied' }
    $folder = Join-Path $HOME '.rs-ai\vm-copies'
    New-Item -ItemType Directory -Force $folder | Out-Null
    $stem = "$(Get-Date -Format 'yyyyMMdd-HHmmss')-$name"
    $file = Join-Path $folder "$stem.tar.gz"
    $part = "$file.part"
    Write-Host "Copying to $file ..."
    $p = $null
    try {
        $out = Open-VmCopyFile $part
        try {
            $p = Start-VmSsh $ssh $VmCopySend
            $errors = $p.StandardError.ReadToEndAsync()
            # .NET passes the bytes on as they are; PowerShell's own redirection would change them
            $p.StandardOutput.BaseStream.CopyTo($out)
        } finally { $out.Dispose() }
        $p.WaitForExit()
        $said = $errors.Result
        if ($p.ExitCode) { throw "the VM's side failed (exit $($p.ExitCode)): $($said.Trim())" }
        if ($said -match '(?m)^NOTHING\r?$') {
            Remove-Item -LiteralPath $part
            Write-Host 'There is nothing to copy: the VM holds no records.'
            return
        }
        if ($said -notmatch '(?m)^([0-9a-f]{64})\s') { throw "the VM sent no checksum: $($said.Trim())" }
        $sent = $Matches[1]
        if ((Get-FileHash -LiteralPath $part -Algorithm SHA256).Hash -ne $sent) { throw 'the file on this PC differs from what the VM sent (checksum)' }
        Move-Item -LiteralPath $part -Destination $file
    } catch {
        if ($p -and -not $p.HasExited) { $p.Kill() }
        if (Test-Path -LiteralPath $part) { Remove-Item -LiteralPath $part }
        throw
    }
    Show-VmCopy $name $file $said
}

function Show-VmCopy($name, $file, $said) {
    $size = [math]::Round((Get-Item -LiteralPath $file).Length / 1MB, 1)
    Write-Host "Copied and checked: $file ($size MB)" -ForegroundColor Green
    foreach ($m in [regex]::Matches($said, '(?m)^NOT THERE (.+?)\r?$')) { Write-Host "  not there, so not in it: $($m.Groups[1].Value)" }
    Write-Host '  /rs:improve deletes it once it read the chats in it. It keeps the word lists and debug keys.'
    # Agents work in the VM, so a name from it goes in a command only when it is a plain one
    $kept = @([regex]::Matches($said, '(?m)^KEPT (\.(?:rs-ai|android)/[A-Za-z0-9._-]+)\r?$') | ForEach-Object { $_.Groups[1].Value })
    if ([regex]::Matches($said, '(?m)^KEPT ').Count -gt $kept.Count) {
        Write-Host '  It holds a word list or debug key with an unusual name too: no command is printed for that one.' -ForegroundColor Yellow
    }
    if (-not $kept.Count) { return }
    $keep = $file -replace '\.tar\.gz$', ''
    New-Item -ItemType Directory -Force $keep | Out-Null
    Write-Host 'To put the word lists and debug keys back, once the VM is there again, run on this PC:'
    foreach ($k in $kept) {
        Write-Host "  tar.exe -xzf `"$file`" -C `"$keep`" $k"
        Write-Host "  ssh $name mkdir -p $($k.Substring(0, $k.LastIndexOf('/')))"
        Write-Host "  scp `"$(Join-Path $keep $k)`" ${name}:$k"
    }
}
