<#
Makes a small Linux VM in Hyper-V for coding agents: Debian 13 without a desktop, which can reach the internet but not this PC,
its drives or the home network. Run it in Windows PowerShell as administrator:

    powershell -ExecutionPolicy Bypass -File setup-vm.ps1 [-Claude] [-DotNet] [-Node] [-Adb] [-Android]
    powershell -ExecutionPolicy Bypass -File setup-vm.ps1 -Remove

-Remove removes the VM for good, after you typed its name: the VM with its disks and checkpoint, its network and switch, its
tasks, its key and SSH entry, the terminal profiles, the shortcuts, C:\ProgramData\rs-vm, what -Adb made on this PC (port
rules, firewall rule, script, task and key) and its line in ~/.rs-ai/vms.txt. Work in the VM that is not on GitHub is lost.
Before -Remove and -Rebuild remove the VM, they copy its chat transcripts, autopilot records, private word lists and debug
keys to ~/.rs-ai/vm-copies, which stays (vm_copy.ps1). When that copy fails, nothing is removed; -WithoutCopy goes on
without one.
It then stores that no agent works unattended on this PC (RS.AI's README.md, Unattended work). Hyper-V stays on. A run that
stopped halfway: run it again. Give -Name only when it asks for it.

Git, Python with Pillow (for pictures), the GitHub CLI and Mistral Vibe are always installed. The options add more:
  -Claude   Claude Code, and the mark that lets the RS.AI autopilot run in this VM (/etc/rs-ai/autopilot-allowed)
            Also Google Chrome stable (/opt/google/chrome/chrome) and Chromium with fonts for pictures of screens, and on
            this PC the VM in ~/.rs-ai/vms.txt and a Pictures shortcut
  -DotNet   the .NET 10 SDK, PowerShell 7.6.11 and the SDKs that repos pin (installed by ensure-dotnet)
  -Node     Node.js 24
  -Android  the Android build tools: JDK 21, g++, make and an SDK folder, which Gradle fills with what a project names. It
            accepts Google's licence of the Android SDK. Measured 30 Dec 2026: 1.7 GB after a build of one app, 4.2 GB after
            one of an app with C++ code too, which brings the C++ tools of Android. It also gives the VM the Android debug
            key kept on this PC (~/.ssh/rs-vm-debug.keystore) as the VM's own debug key, so a debug build updates the apps
            on your devices. Without that setup key, it prints a Copy-Item command for the PC's own ~/.android/debug.keystore
            when that exists, else the scp line for a key on an old VM
  -Adb      the Android debug tool, and test devices on a USB cable of this PC (below)
  -StartMemoryGB (4) says how much memory the VM starts with; it counts only for a new VM. -MaxMemoryGB defaults to half the PC's memory, at most 16 GB.
            `-MaxMemoryGB` sets another maximum, and later runs keep it until you give a new one. A re-run only raises an existing VM's maximum.

TEST DEVICES (-Adb). This PC needs adb: winget install --id Google.PlatformTools --exact. Plug each phone or tablet in with
USB debugging on. The run asks per device whether the VM may use it; run it again with -Adb to add one or to choose again.
While the VM is on, a script on this PC (phones.ps1) passes only the debug connection of each device on, through one port of
this PC per device. On each device, allow the request that shows, with `Always allow from this computer`, and turn on
`Disable adb authorization timeout` in Developer options. A connected device is a way around the VM's wall: an agent can run
commands on it, so it reaches what the device reaches over Wi-Fi. The run tests that and warns. To close it: forget the home
network on the device, or put it on a guest Wi-Fi that cannot reach the home network. Wi-Fi off alone does not: adb can turn
it on again.

On this PC the run also writes the terminal profiles VM Autopilot, VM Claude and VM Vibe, which start that program in RS.AI.
They follow what is in the VM: the run adds them when the VM has Claude Code, whatever switches it passes. With the full RS.AI
setup on this PC, each of them first runs update_pc.py, which starts an update of this PC's RS.AI behind it and says when to
run this script again.

The VM turns itself off when nothing uses it for 10 minutes (idle-off.sh), and on when you open its profile or something
connects to it (wake.cmd). Its files stay.

It is safe to run again: a VM that is there keeps your sign-ins and work. It gets the base packages, the newest guest scripts
and the programs of the switches that it lacks, and is tested. A Reset goes back to the clean VM without what a later run
added, and the same command adds it again. There is one VM of this script at a time: -Rebuild removes it, also under another
name, and makes a new one, after you typed its name.
When Hyper-V is still off, it turns it on, asks for a restart and goes on by itself once you sign in. No password, token or
key of yours is asked for: you sign in inside the VM, after this is done.
#>
[CmdletBinding()]
param(
    [ValidatePattern('^[a-z][a-z0-9-]{1,14}$')] [string]$Name = 'agent-vm',
    [switch]$Claude, [switch]$DotNet, [switch]$Node, [switch]$Adb, [switch]$Android,
    [int]$StartMemoryGB = 4, [int]$MaxMemoryGB,
    [switch]$Rebuild, [switch]$Remove, [switch]$WithoutCopy
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # the progress bar of PowerShell 5.1 slows a download down a lot
Set-StrictMode -Version 2

$Root = Join-Path $env:ProgramData 'rs-vm'
$Folder = Join-Path $Root $Name
$HostIp, $GuestIp = '10.77.0.1', '10.77.0.2'
$SwitchName = 'rs-vm'
$Key = Join-Path $HOME '.ssh\rs-vm'
$KnownHosts = Join-Path $HOME '.ssh\rs-vm-known-hosts'
$ProfilesFolder = Join-Path $env:LOCALAPPDATA 'Microsoft\Windows Terminal\Fragments\rs-vm'  # one file of profiles per VM
$AdbKey = Join-Path $HOME '.ssh\rs-vm-adbkey'  # the VM's key for the test devices: only you and administrators can read it
$DebugKey = Join-Path $HOME '.ssh\rs-vm-debug.keystore'  # the PC's Android debug key, next to the adb key: the VM's debug builds sign with it
$PhoneNotes = Join-Path $env:LOCALAPPDATA 'rs-vm'  # what phones.ps1 says is wrong
$PhoneTask = 'RS VM phones'
$VmList = Join-Path $HOME '.rs-ai\vms.txt'
$Images = 'https://cloud.debian.org/images/cloud/trixie/latest'
$Image = 'debian-13-genericcloud-amd64.raw'
$Task = 'RS VM setup'
$WakeTask = 'RS VM start'
$Unattended = Join-Path $PSScriptRoot '..\..\scripts\unattended.py'
$GuestScripts = @(
    @('guest-setup.sh', '/usr/local/sbin/guest-setup', '0700'),
    @('first-steps.sh', '/usr/local/bin/first-steps', '0755'),
    @('idle-off.sh', '/usr/local/sbin/idle-off', '0755'),
    @('ensure-dotnet.sh', '/usr/local/bin/ensure-dotnet', '0755'),
    @('builder-repos.sh', '/usr/local/bin/builder-repos', '0755')
)
. (Join-Path $PSScriptRoot 'phones.ps1') -Define  # Invoke-Adb, Get-PhoneConfig, Set-PhoneRules and Restore-Usb
. (Join-Path $PSScriptRoot 'vm_copy.ps1')  # Save-VmCopy

function Say($text) { Write-Host "`n== $text" -ForegroundColor Cyan }
function Stop-Setup($text) { Write-Host "`nSTOPPED: $text" -ForegroundColor Red; exit 1 }

function Write-Lines($path, $text) {
    # Without a byte order mark and with Linux line ends: cloud-init and bash trip over both
    [IO.File]::WriteAllText($path, $text.Replace("`r`n", "`n"), (New-Object Text.UTF8Encoding $false))
}

function Invoke-Guest($user, $command, [int]$seconds = 60) {
    # Runs a command in the VM. Returns its exit code and output. The command goes in on stdin, so no quotes get lost.
    # The \r's go because PowerShell ends the text with a Windows line end
    $old, $ErrorActionPreference = $ErrorActionPreference, 'Continue'
    try {
        $out = $command.Replace("`r`n", "`n") | & ssh.exe -i $Key -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=accept-new `
            -o "UserKnownHostsFile=`"$KnownHosts`"" "$user@$GuestIp" "tr -d '\r' | timeout $seconds bash" 2>&1 | ForEach-Object { "$_" }
        return [pscustomobject]@{ Code = $LASTEXITCODE; Text = ($out -join "`n") }
    } finally { $ErrorActionPreference = $old }
}

function Test-Account {
    # Administrator rights, in the account that is signed in: the key, the shortcuts and the answer are in its folders
    $me = [Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not ([Security.Principal.WindowsPrincipal]$me).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Stop-Setup 'this needs administrator rights. Right-click Start, open Terminal (Admin), and run it there.'
    }
    $pc = Get-CimInstance Win32_ComputerSystem
    if ($pc.UserName -and $pc.UserName -ne $me.Name) {
        Stop-Setup "you are signed in as $($pc.UserName), but this window runs as $($me.Name). The key and the shortcuts would go to the wrong account."
    }
}

function Resolve-MaxMemory($memoryGB) {
    # An explicit value wins, then the last successful run, then half this PC's memory
    if ($script:Given.ContainsKey('MaxMemoryGB')) {
        return $script:MaxMemoryGB
    }
    $file = Join-Path $Root 'last-run.json'
    if (Test-Path -LiteralPath $file) {
        try {
            $record = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json
            $property = $record.options.PSObject.Properties['MaxMemoryGB']
        } catch {
            Stop-Setup "$file could not be read ($_). Remove it, and run setup-vm.ps1 again."
        }
        if ($property) {
            $remembered = 0
            if (-not [int]::TryParse("$($property.Value)", [ref]$remembered) -or $remembered -lt 1) {
                Stop-Setup "$file holds an invalid MaxMemoryGB. Remove it, and run setup-vm.ps1 again."
            }
            return $remembered
        }
    }
    return [int][math]::Min(16, [math]::Floor($memoryGB / 2))
}

function Test-Pc {
    Say 'Checking this PC'
    Test-Account
    $pc = Get-CimInstance Win32_ComputerSystem
    $edition = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').EditionID
    if ($edition -like 'Core*') { Stop-Setup "Windows Home has no Hyper-V. This needs Windows Pro, Education or Enterprise." }
    # With a hypervisor on, Windows can report the BIOS setting as off, so that one comes first
    if (-not $pc.HypervisorPresent -and -not (Get-CimInstance Win32_Processor | Select-Object -First 1).VirtualizationFirmwareEnabled) {
        Stop-Setup 'virtualization is off in the BIOS. Turn it on there (AMD: SVM Mode, Intel: Virtualization Technology), then run this again.'
    }
    if ($StartMemoryGB -lt 2) { Stop-Setup "the VM starts with $StartMemoryGB GB, less than the minimum of 2 GB. Give a higher -StartMemoryGB." }
    $memory = [math]::Round($pc.TotalPhysicalMemory / 1GB)
    $script:MaxMemoryGB = Resolve-MaxMemory $memory
    $script:Given['MaxMemoryGB'] = $script:MaxMemoryGB
    if ($memory -lt $script:MaxMemoryGB + 4) { Stop-Setup "this PC has $memory GB of memory, too little for a VM of at most $script:MaxMemoryGB GB. Give a lower -MaxMemoryGB." }
    if ($StartMemoryGB -gt $script:MaxMemoryGB) { Stop-Setup "the VM starts with $StartMemoryGB GB, more than its maximum of $script:MaxMemoryGB GB. Give a lower -StartMemoryGB or a higher -MaxMemoryGB." }
    if ($Adb) {
        $found = @(Get-Command adb -CommandType Application -ErrorAction SilentlyContinue)
        if (-not $found.Count) { Stop-Setup 'adb is missing on this PC. Run: winget install --id Google.PlatformTools --exact. Then open a new administrator window and run this again.' }
        $script:AdbExe = $found[0].Source
    }
    foreach ($tool in 'ssh.exe', 'ssh-keygen.exe', 'curl.exe') {
        if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { Stop-Setup "$tool is missing. Add it in Settings, System, Optional features (OpenSSH Client)." }
    }
    Write-Host "Windows $edition, $memory GB memory"
}

function Get-GivenOptions {
    # The options of this run, as they go on a command line
    $given = foreach ($p in $script:Given.GetEnumerator()) {
        if ($p.Value -is [switch]) { if ($p.Value) { "-$($p.Key)" } } else { "-$($p.Key) `"$($p.Value)`"" }
    }
    return $given -join ' '
}

function Enable-HyperV {
    $feature = Get-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V-All
    if ($feature.State -eq 'Enabled' -and (Get-Service vmms -ErrorAction SilentlyContinue)) { return }
    if ($feature.State -ne 'EnablePending') {
        Say 'Turning on Hyper-V'
        Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V-All -All -NoRestart -WarningAction SilentlyContinue | Out-Null
    }
    # After the restart this script goes on by itself, with the same options
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' `
        -Argument "-NoProfile -NoExit -ExecutionPolicy Bypass -File `"$PSCommandPath`" $(Get-GivenOptions)"
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    Register-ScheduledTask -TaskName $Task -Action $action -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $user) `
        -Principal (New-ScheduledTaskPrincipal -UserId $user -RunLevel Highest) -Force | Out-Null
    Write-Host 'Windows has to restart to finish turning on Hyper-V. The setup goes on by itself after you sign in again.'
    if ((Read-Host 'Save your work. Restart now? (y/n)') -eq 'y') { Restart-Computer }
    exit 0
}

function Get-Image {
    Say 'Downloading Debian'
    $raw = Join-Path $Root $Image
    $sums = & curl.exe --fail --silent --show-error --location "$Images/SHA512SUMS"
    if ($LASTEXITCODE) { Stop-Setup 'the checksums of Debian could not be downloaded.' }
    $line = @($sums | Where-Object { $_ -match "^([0-9a-f]{128})\s+\*?$([regex]::Escape($Image))$" })
    if ($line.Count -ne 1) { Stop-Setup "the checksum list of Debian has no single line for $Image." }
    $wanted = $line[0].Substring(0, 128)
    if (-not (Test-Path $raw) -or (Get-FileHash $raw -Algorithm SHA512).Hash -ne $wanted) {
        Write-Host '3 GB, from cloud.debian.org'
        & curl.exe --fail --location --progress-bar --output $raw "$Images/$Image"
        if ($LASTEXITCODE) { Stop-Setup 'the download of Debian failed. Run this again.' }
        if ((Get-FileHash $raw -Algorithm SHA512).Hash -ne $wanted) { Stop-Setup 'the downloaded file does not match the checksum of Debian. Run this again.' }
    }
    Write-Host 'The checksum is right.'
    return $raw
}

function Get-VhdFooter([long]$size) {
    # The 512 bytes that make a raw disk a fixed VHD (Virtual Hard Disk Image Format Specification), all numbers big-endian
    $footer = New-Object byte[] 512
    $put = { param($at, [byte[]]$bytes) [Array]::Copy($bytes, 0, $footer, $at, $bytes.Length) }
    $number = { param([long]$value, $length) $b = [BitConverter]::GetBytes($value); [Array]::Reverse($b); [byte[]]$b[(8 - $length)..7] }
    $sectors = [math]::Min([long]($size / 512), 65535L * 16 * 255)
    if ($sectors -ge 65535L * 16 * 63) { $perTrack = 255; $heads = 16; $tracks = [math]::Floor($sectors / $perTrack) }
    else {
        $perTrack = 17; $tracks = [math]::Floor($sectors / 17); $heads = [math]::Max(4, [math]::Floor(($tracks + 1023) / 1024))
        if ($tracks -ge $heads * 1024 -or $heads -gt 16) { $perTrack = 31; $heads = 16; $tracks = [math]::Floor($sectors / 31) }
        if ($tracks -ge $heads * 1024) { $perTrack = 63; $heads = 16; $tracks = [math]::Floor($sectors / 63) }
    }
    $cylinders = [math]::Floor($tracks / $heads)
    & $put 0 ([Text.Encoding]::ASCII.GetBytes('conectix'))
    & $put 8 (& $number 2 4)
    & $put 12 (& $number 0x10000 4)
    & $put 16 ([byte[]](@(0xFF) * 8))
    & $put 24 (& $number ([long]([DateTime]::UtcNow - [DateTime]'2000-01-01').TotalSeconds) 4)
    & $put 28 ([Text.Encoding]::ASCII.GetBytes('rsvm'))
    & $put 32 (& $number 0x10000 4)
    & $put 36 ([Text.Encoding]::ASCII.GetBytes('Wi2k'))
    & $put 40 (& $number $size 8)
    & $put 48 (& $number $size 8)
    & $put 56 (& $number $cylinders 2)
    $footer[58], $footer[59] = [byte]$heads, [byte]$perTrack
    & $put 60 (& $number 2 4)
    & $put 68 ([Guid]::NewGuid().ToByteArray())
    $sum = 0L
    foreach ($b in $footer) { $sum += $b }
    & $put 64 (& $number (0xFFFFFFFFL - $sum) 4)
    return , $footer
}

function New-SystemDisk($raw) {
    Say 'Making the disk'
    $vhd, $disk = (Join-Path $Folder 'debian.vhd'), (Join-Path $Folder 'system.vhdx')
    Copy-Item $raw $vhd -Force
    $size = (Get-Item $vhd).Length
    if ($size % 1MB) { Stop-Setup 'the image of Debian is no whole number of MB, so it cannot be converted.' }
    $file = [IO.File]::Open($vhd, 'Append')
    try { $file.Write((Get-VhdFooter $size), 0, 512) } finally { $file.Close() }
    Convert-VHD -Path $vhd -DestinationPath $disk -VHDType Dynamic -BlockSizeBytes 1MB
    Resize-VHD -Path $disk -SizeBytes 60GB
    Remove-Item -LiteralPath $vhd
    return $disk
}

function New-SeedDisk {
    # A small disk named CIDATA, which cloud-init reads at the first start
    if (-not (Test-Path $Key)) {
        New-Item -ItemType Directory -Force (Split-Path $Key) | Out-Null
        # cmd passes the empty passphrase on; PowerShell 5.1 drops an empty argument
        & cmd.exe /c "ssh-keygen.exe -q -t ed25519 -N `"`" -C rs-vm -f `"$Key`""
        if ($LASTEXITCODE) { Stop-Setup 'the SSH key could not be made.' }
    }
    $public = (Get-Content "$Key.pub" -Raw).Trim()
    $files = foreach ($f in $GuestScripts) {
        $text = [IO.File]::ReadAllText((Join-Path $PSScriptRoot $f[0])).Replace("`r`n", "`n")
        "  - {path: $($f[1]), permissions: '$($f[2])', encoding: b64, content: $([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($text)))}"
    }
    $options = @(Get-Options)
    $user = @"
#cloud-config
hostname: $Name
timezone: Etc/UTC
ssh_pwauth: false
disable_root: false
users:
  - name: root
    ssh_authorized_keys: ['$public']
  - name: agent
    shell: /bin/bash
    lock_passwd: true
    ssh_authorized_keys: ['$public']
write_files:
$($files -join "`n")
runcmd:
  - [/usr/local/sbin/guest-setup, $((@('base') + $options) -join ', ')]
"@
    $network = @"
version: 2
ethernets:
  nic:
    match: {macaddress: '00:15:5d:77:00:02'}
    addresses: [$GuestIp/24]
    routes: [{to: default, via: $HostIp}]
    nameservers: {addresses: [9.9.9.9, 149.112.112.112]}
"@
    $seed, $mount = (Join-Path $Folder 'seed.vhdx'), (Join-Path $Folder 'seed')
    New-Item -ItemType Directory -Force $mount | Out-Null
    New-VHD -Path $seed -SizeBytes 128MB -Dynamic | Out-Null
    $disk = Mount-VHD -Path $seed -NoDriveLetter -Passthru | Get-Disk
    try {
        Initialize-Disk -Number $disk.Number -PartitionStyle MBR
        $partition = New-Partition -DiskNumber $disk.Number -UseMaximumSize
        Format-Volume -Partition $partition -FileSystem FAT32 -NewFileSystemLabel CIDATA -Confirm:$false | Out-Null
        Add-PartitionAccessPath -DiskNumber $disk.Number -PartitionNumber $partition.PartitionNumber -AccessPath $mount
        Write-Lines (Join-Path $mount 'user-data') $user
        Write-Lines (Join-Path $mount 'meta-data') "instance-id: $Name-$(Get-Date -Format yyyyMMddHHmmss)`nlocal-hostname: $Name`n"
        Write-Lines (Join-Path $mount 'network-config') $network
        Remove-PartitionAccessPath -DiskNumber $disk.Number -PartitionNumber $partition.PartitionNumber -AccessPath $mount
    } finally { Dismount-VHD -Path $seed }
    [IO.Directory]::Delete($mount)  # only when it is empty
    return $seed
}

function Set-Network {
    Say 'Making the network'
    $nats = @(Get-NetNat -ErrorAction SilentlyContinue)
    if ($other = $nats | Where-Object Name -ne $SwitchName) {
        Stop-Setup "Windows allows one NAT network, and '$($other[0].Name)' is there already (Docker or another VM tool). This script does not remove it."
    }
    if (-not (Get-VMSwitch -Name $SwitchName -ErrorAction SilentlyContinue)) { New-VMSwitch -Name $SwitchName -SwitchType Internal | Out-Null }
    $card = Get-NetAdapter -Name "vEthernet ($SwitchName)"
    if (-not (Get-NetIPAddress -InterfaceIndex $card.ifIndex -IPAddress $HostIp -ErrorAction SilentlyContinue)) {
        if (Get-NetRoute -AddressFamily IPv4 | Where-Object DestinationPrefix -like '10.77.0.*') { Stop-Setup '10.77.0.x is in use on this PC, and the VM needs it.' }
        New-NetIPAddress -InterfaceIndex $card.ifIndex -IPAddress $HostIp -PrefixLength 24 | Out-Null
    }
    if (-not $nats) { New-NetNat -Name $SwitchName -InternalIPInterfaceAddressPrefix '10.77.0.0/24' | Out-Null }
}

function Get-Options {
    foreach ($o in 'Claude', 'DotNet', 'Node', 'Adb', 'Android') { if ((Get-Variable $o).Value) { $o.ToLower() } }
}

function Test-RuleCount($phones) {
    $wanted = 11 + @($phones).Count
    $count = @(Get-VMNetworkAdapterExtendedAcl -VMName $Name).Count
    if ($count -eq $wanted) { return }
    if ((Get-VM -Name $Name).State -ne 'Off') { Stop-VM -Name $Name -TurnOff -Force }
    Stop-Setup "Windows kept $count network rules of $wanted. The VM is off."
}

function Set-Wall($phones) {
    # What the VM may reach. The virtual switch of Windows enforces it, so nothing in the VM can turn it off.
    # The highest weight wins. A stateful rule also lets the answers through
    $rule = @{ VMName = $Name }
    Add-VMNetworkAdapterExtendedAcl @rule -Action Allow -Direction Inbound -RemoteIPAddress $HostIp -LocalPort 22 -Protocol TCP -Weight 100 -Stateful $true
    Set-PhoneRules $Name $phones
    $weight = 50  # each rule in a direction needs a weight of its own. 224.0.0.0/3 holds multicast and broadcast
    foreach ($range in '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '169.254.0.0/16', '100.64.0.0/10', '224.0.0.0/3', '::/0') {
        Add-VMNetworkAdapterExtendedAcl @rule -Action Deny -Direction Outbound -RemoteIPAddress $range -Weight $weight
        $weight++
    }
    Add-VMNetworkAdapterExtendedAcl @rule -Action Deny -Direction Inbound -Weight 10
    Add-VMNetworkAdapterExtendedAcl @rule -Action Allow -Direction Outbound -Protocol TCP -Weight 2 -Stateful $true
    Add-VMNetworkAdapterExtendedAcl @rule -Action Allow -Direction Outbound -Protocol UDP -Weight 1 -Stateful $true
    Test-RuleCount $phones
}

function Get-UsbDevices {
    foreach ($line in (Invoke-Adb devices -l).Text -split "`n") {
        if ($line -notmatch '^([A-Za-z0-9._-]+)\s+(device|unauthorized)\b(.*)$') { continue }  # a `:` is a network one
        $serial, $state, $rest = $Matches[1], $Matches[2], $Matches[3]
        if ($serial -match '^emulator-|\._adb') { continue }  # not on a cable
        $model = if ($rest -match '\bmodel:([A-Za-z0-9._-]+)') { $Matches[1] } else { 'device' }
        [pscustomobject]@{ serial = $serial; state = $state; model = $model }
    }
}

function Test-Reach($serial) {
    # Whether the device reaches its router or this PC, with a ping and a port: 'reached', 'closed' or 'unclear'
    $route = @(Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | Where-Object NextHop -ne '0.0.0.0' | Sort-Object RouteMetric)
    if (-not $route.Count) { return 'unclear' }
    $router = $route[0].NextHop
    $own = @(Get-NetIPAddress -InterfaceIndex $route[0].InterfaceIndex -AddressFamily IPv4 | ForEach-Object IPAddress)[0]
    $unclear = $false
    foreach ($probe in "ping -c 1 -W 2 $router", "ping -c 1 -W 2 $own", "echo | timeout 6 nc -w 3 $router 80", "echo | timeout 6 nc -w 3 $own 445") {
        $code = (Invoke-Adb -s $serial shell "$probe >/dev/null 2>&1; echo `$?").Text.Trim()
        # ping: 0 is an answer, 1 none, 2 no route. nc: 1 is nothing there; 0, 124 and 143 (stopped after it connected) reached it
        $reached, $closed = if ($probe -like 'ping*') { '0', '1 2' } else { '0 124 143', '1' }
        if (($reached -split ' ') -contains $code) { return 'reached' }
        if (($closed -split ' ') -notcontains $code) { $unclear = $true }
    }
    if ($unclear) { return 'unclear' }
    return 'closed'
}

function Show-Reach($model, $result) {
    $close = 'To close that: forget the home network on the device, or put it on a guest Wi-Fi that cannot reach the home network. ' +
        'Turning Wi-Fi off alone does not: adb can turn it on again. The VM gets the device all the same.'
    if ($result -eq 'reached') {
        Write-Host "WARNING: $model reaches your home network (your router or this PC). An agent in the VM can reach the home network through it. $close" -ForegroundColor Yellow
    } elseif ($result -eq 'unclear') {
        Write-Host "WARNING: it could not be tested whether $model reaches your home network. If it does, an agent in the VM can reach it through the device. $close" -ForegroundColor Yellow
    } else { Write-Host "$model does not reach your router or this PC." }
}

function Select-Phones {
    # Asks per device that is ready on USB, and per device chosen before. Returns the chosen ones, each with a port of this PC
    Say 'Choosing the test devices'
    $stored = @((Get-PhoneConfig $Root).phones)
    $found = @(Get-UsbDevices)
    if ($found | Where-Object state -eq 'unauthorized') {
        Read-Host "A device waits for your approval of this PC: unlock it, tick 'Always allow from this computer', tap Allow, then press Enter" | Out-Null
        $found = @(Get-UsbDevices)
    }
    $ready = @($found | Where-Object state -eq 'device')
    if (-not $ready.Count) {
        Write-Host 'No device is ready on USB. On the device: Settings, About phone, tap Build number 7 times. Then Developer options, USB debugging. Plug it in, tap Allow, and run this again.'
    }
    $plugged = @($ready | ForEach-Object serial)
    $chosen = @(foreach ($d in $ready + @($stored | Where-Object { $plugged -notcontains $_.serial })) {
        $away = if ($plugged -notcontains $d.serial) { ', not on USB now' } else { '' }
        if ((Read-Host "May the VM use $($d.model) ($($d.serial))${away}? (y/n)") -eq 'y') { $d }
    })
    $taken = @{}
    foreach ($s in $stored) { if (@($chosen | ForEach-Object serial) -contains $s.serial) { $taken[[int]$s.port] = $true } }
    $phones = @(foreach ($d in $chosen) {
        $old = @($stored | Where-Object serial -eq $d.serial)
        if ($old.Count) { $port = [int]$old[0].port }
        else {
            $port = $FirstPort
            while ($taken[$port]) { $port++ }
            $taken[$port] = $true
        }
        if ($port -gt $LastPort) { Stop-Setup "the VM can use $($LastPort - $FirstPort + 1) devices at most." }
        [pscustomobject]@{ serial = $d.serial; model = $d.model; port = $port }
    })
    foreach ($p in $phones) {
        Show-Reach $p.model $(if ($plugged -contains $p.serial) { Test-Reach $p.serial } else { 'unclear' })
    }
    Restore-Usb @($stored | Where-Object { @($phones | ForEach-Object serial) -notcontains $_.serial })  # not chosen any more
    Invoke-Adb kill-server | Out-Null  # a server that started here runs as administrator: phones.ps1 starts one as you
    return $phones
}

function Set-PortRules($phones) {
    # Windows passes each port on, from the VM's side of the network to the port that leads to the device. Only the VM gets in
    foreach ($line in & netsh.exe interface portproxy show v4tov4) {
        if ($line -match "^\s*$([regex]::Escape($HostIp))\s+(\d+)\s") {
            & netsh.exe interface portproxy delete v4tov4 listenaddress=$HostIp listenport=$($Matches[1]) | Out-Null
        }
    }
    Get-NetFirewallRule -Name 'rs-vm-phones' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    if (-not @($phones).Count) { return }
    Start-Service iphlpsvc  # IP Helper, which passes the ports on
    foreach ($p in $phones) {
        & netsh.exe interface portproxy add v4tov4 listenaddress=$HostIp listenport=$($p.port) connectaddress=127.0.0.1 connectport=$($p.port) | Out-Null
        if ($LASTEXITCODE) { Stop-Setup "Windows did not pass port $($p.port) on (netsh interface portproxy)." }
    }
    New-NetFirewallRule -Name 'rs-vm-phones' -DisplayName 'RS VM test devices' -Direction Inbound -Action Allow -Protocol TCP `
        -LocalAddress $HostIp -RemoteAddress $GuestIp -LocalPort @($phones | ForEach-Object port) | Out-Null
}

function Set-TaskAccess($task) {
    # You may run the task, and not change it
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $service = New-Object -ComObject Schedule.Service
    $service.Connect()
    $service.GetFolder('\').GetTask($task).SetSecurityDescriptor("D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;GRGX;;;$me)", 0)
}

function Add-PhoneTask {
    # As you, without administrator rights. `conhost --headless` (undocumented) runs it without a window
    $action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\conhost.exe" `
        -Argument "--headless `"$PSHOME\powershell.exe`" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$(Join-Path $Root 'phones.ps1')`""
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    Register-ScheduledTask -TaskName $PhoneTask -Action $action -Settings $settings -Principal (New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited) -Force | Out-Null
    Set-TaskAccess $PhoneTask
}

function Remove-Task($task) {
    if (-not (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue)) { return }
    Stop-ScheduledTask -TaskName $task
    Unregister-ScheduledTask -TaskName $task -Confirm:$false
}

function Copy-Control($file) {
    # A copy that only an administrator can change, as it can run with those rights. A new file each time: an old one that
    # a user made would stay theirs
    $to = Join-Path $Root $file
    if (Test-Path -LiteralPath $to) { Remove-Item -LiteralPath $to }
    Copy-Item (Join-Path $PSScriptRoot $file) $to
}

function Set-Phones($phones) {
    # This PC's side of the test devices. The VM's wall is Set-PhoneRules
    Remove-Task $PhoneTask
    # What the task found wrong: with no device left nothing else removes it, and a run that stays wrong writes it again
    $problem = Join-Path $PhoneNotes 'phones-problem.txt'
    if (Test-Path -LiteralPath $problem) { Remove-Item -LiteralPath $problem }
    Copy-Control 'phones.ps1'
    $config = Join-Path $Root 'phones.json'  # a new file each time, as Copy-Control: -Remove runs the adb it names
    if (Test-Path -LiteralPath $config) { Remove-Item -LiteralPath $config }
    Write-Lines $config ([ordered]@{ adb = $script:AdbExe; guest = $GuestIp; phones = @($phones) } | ConvertTo-Json -Depth 3)
    Set-PortRules $phones
    if (@($phones).Count) { Add-PhoneTask }
}

function Invoke-GuestFile($file, $arguments, $environment, [int]$seconds) {
    # Puts a script of this folder in the VM and runs it as root. All of it goes in on stdin, so a key is in no command line
    $to = "/usr/local/sbin/$($file -replace '\.sh$', '')"
    $copied = Copy-GuestFile $file $to '0700'
    if ($copied.Code) { return $copied }
    return Invoke-Guest 'root' "$environment $to $arguments </dev/null" $seconds
}

function Copy-GuestFile($file, $destination, $mode) {
    # A temporary file and mv keep bash from reading a half-written script while it runs. Text says whether the content changed
    $text = [IO.File]::ReadAllText((Join-Path $PSScriptRoot $file)).Replace("`r`n", "`n")
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($text))
    $temporary = "$destination.new"
    $command = "echo $encoded | base64 -d >$temporary && chmod $mode $temporary && "
    $command += "if [ -f $destination ] && cmp -s $temporary $destination; then mv $temporary $destination && echo unchanged; "
    $command += "else mv $temporary $destination && echo changed; fi"
    return Invoke-Guest 'root' $command 60
}

function Add-Programs {
    # On a VM that is there: what the switches ask for and it lacks, with the base packages too, and the newest guest
    # scripts, so a re-run gives the VM what a new one gets, also when this run has no switch
    $options = @(Get-Options)
    Say 'Installing what the VM lacks'
    $setup = $GuestScripts[0]
    $copied = Copy-GuestFile $setup[0] $setup[1] $setup[2]
    if ($copied.Code) { Stop-Setup "copying $($setup[0]) into the VM failed: $($copied.Text)" }
    $done = Invoke-Guest 'root' "/usr/local/sbin/guest-setup $((@('base') + $options) -join ' ') </dev/null" 1800
    if ($done.Code) { Stop-Setup "installing in the VM failed (exit $($done.Code)):`n$((Invoke-Guest 'root' 'tail -n 25 /var/log/rs-vm-setup.log').Text)" }
    foreach ($f in $GuestScripts | Select-Object -Skip 1) {
        $copied = Copy-GuestFile $f[0] $f[1] $f[2]
        if ($copied.Code) { Stop-Setup "copying $($f[0]) into the VM failed: $($copied.Text)" }
        if ($f[0] -eq 'idle-off.sh' -and $copied.Text -match '(?m)^changed\r?$') {
            $restarted = Invoke-Guest 'root' 'systemctl restart idle-off'
            if ($restarted.Code) { Stop-Setup "restarting idle-off failed (exit $($restarted.Code)): $($restarted.Text)" }
        }
    }
    Write-Host 'A Reset goes back to the clean VM without what a later run added. The same command adds it again.'
}

function Connect-GuestPhones($phones) {
    $phones = @($phones)
    $keys = ''
    if ($phones.Count) {
        Say 'Connecting the test devices to the VM'
        if (-not (Test-Path -LiteralPath $AdbKey)) {
            # Kept on this PC: each new VM gets the same one, so the devices do not ask again
            New-Item -ItemType Directory -Force (Split-Path $AdbKey) | Out-Null
            $made = Invoke-Adb keygen $AdbKey
            if ($made.Code) { Stop-Setup "adb could not make the key: $($made.Text)" }
        }
        $keys = "adbkey='$([Convert]::ToBase64String([IO.File]::ReadAllBytes($AdbKey)))' adbkeypub='$([Convert]::ToBase64String([IO.File]::ReadAllBytes("$AdbKey.pub")))'"
    }
    $done = Invoke-GuestFile 'guest-phones.sh' (@($phones | ForEach-Object { "$($_.port):$($_.model)" }) -join ' ') $keys 120
    if ($done.Code) { Stop-Setup "the test devices could not be set up in the VM: $($done.Text)" }
    if (-not $phones.Count) { return }
    Start-ScheduledTask -TaskName $PhoneTask
    Wait-Approval $phones
    $on = Invoke-Guest 'root' 'systemctl enable --now adb-phones.timer'
    if ($on.Code) { Stop-Setup "the timer that connects the test devices did not start: $($on.Text)" }
}

function Copy-DebugKey {
    # Gives the VM the Android debug key of this PC as its own ~/.android/debug.keystore, so a debug build updates the
    # apps on the devices. Base64 over the ssh stdin, as the adb key: the key is in no command line and no log
    if (-not (Test-Path -LiteralPath $DebugKey)) {
        $ownKey = Join-Path $HOME '.android/debug.keystore'
        if (Test-Path -LiteralPath $ownKey) {
            Write-Host "No Android debug key at $DebugKey, but this PC has its own at $ownKey. Copy it to the setup path once, then run setup again. Until then a debug build in the VM cannot update your apps." -ForegroundColor Yellow
            Write-Host "    Copy-Item -LiteralPath `"$ownKey`" -Destination `"$DebugKey`"" -ForegroundColor Yellow
            return
        }
        Write-Host "No Android debug key on this PC ($DebugKey). A debug build in the VM then signs with a key the VM made itself, and cannot update your apps." -ForegroundColor Yellow
        Write-Host "If an old VM holds your key, copy it here once, on this PC (use the key's real name on that VM):" -ForegroundColor Yellow
        Write-Host "    scp ${Name}:~/.android/debug.keystore `"$DebugKey`"" -ForegroundColor Yellow
        return
    }
    $had = (Invoke-Guest 'agent' 'test -f ~/.android/debug.keystore && echo yes || echo no').Text -eq 'yes'
    $encoded = [Convert]::ToBase64String([IO.File]::ReadAllBytes($DebugKey))
    $done = Invoke-Guest 'agent' "mkdir -p ~/.android && echo $encoded | base64 -d >~/.android/debug.keystore && chmod 600 ~/.android/debug.keystore" 60
    if ($done.Code) { Stop-Setup "the debug key could not be copied into the VM: $($done.Text)" }
    if ($had) { Write-Host 'The debug key in the VM is replaced by the key of this PC (~/.android/debug.keystore).' }
    else { Write-Host 'The debug key of this PC is now the debug key of the VM (~/.android/debug.keystore).' }
}

function Wait-Approval($phones) {
    Write-Host ("When a device asks to allow USB debugging: unlock it, tick 'Always allow from this computer' and tap Allow. " +
        "Also turn on 'Disable adb authorization timeout' in its Developer options, else it forgets this after 7 days without use.")
    $connects = @($phones | ForEach-Object { "adb connect ${HostIp}:$($_.port)" }) -join '; '
    $until = (Get-Date).AddMinutes(3)
    while ($true) {
        $found = (Invoke-Guest 'agent' "$connects; adb devices" 60).Text
        $waiting = @($phones | Where-Object { $found -notmatch "(?m)^$([regex]::Escape("${HostIp}:$($_.port)"))\s+device\b" })
        if (-not $waiting.Count) { break }
        if ((Get-Date) -gt $until) {
            Write-Host "Not connected yet: $(@($waiting | ForEach-Object model) -join ', '). It connects by itself once it is on USB and you allowed it. Until then its request can show again every 20 seconds." -ForegroundColor Yellow
            return
        }
        Start-Sleep -Seconds 5
    }
    Write-Host "The VM reaches: $(@($phones | ForEach-Object model) -join ', ')."
}

function Remove-Phones {
    # What -Adb made on this PC, apart from its task and its files
    try {
        $config = Get-PhoneConfig $Root
        if (@($config.phones).Count -and (Test-Path -LiteralPath $config.adb)) {
            $script:AdbExe = $config.adb
            Restore-Usb $config.phones
            Invoke-Adb kill-server | Out-Null
        }
    } catch { Write-Host "The test devices were not put back to USB only ($_). Restart them." -ForegroundColor Yellow }
    Set-PortRules @()
}

function New-Machine($disk, $seed) {
    Say 'Making the VM'
    New-VM -Name $Name -Generation 2 -MemoryStartupBytes ($StartMemoryGB * 1GB) -VHDPath $disk -SwitchName $SwitchName -Path $Folder | Out-Null
    # Hyper-V takes memory back from an idle VM, and gives it again too slowly for a test run. With a minimum of 1 GB the VM fell
    # to 0.8 GB, and Linux ended a program. RS.AI's test suite uses 1.3 GB at most (29 Dec 2026)
    Set-VM -Name $Name -ProcessorCount 4 -DynamicMemory -MemoryMinimumBytes 2GB -MemoryMaximumBytes ($MaxMemoryGB * 1GB) `
        -AutomaticStartAction Nothing -AutomaticStopAction ShutDown -CheckpointType ProductionOnly -AutomaticCheckpointsEnabled $false -Notes 'setup not finished'
    Set-VMNetworkAdapter -VMName $Name -StaticMacAddress '00155D770002'
    Add-VMHardDiskDrive -VMName $Name -Path $seed
    $start = Get-VMHardDiskDrive -VMName $Name | Where-Object Path -eq $disk
    # The id is that of `MicrosoftUEFICertificateAuthority`, the signature that Linux starts with
    Set-VMFirmware -VMName $Name -FirstBootDevice $start -EnableSecureBoot On -SecureBootTemplateId '272e7447-90a4-4563-a4b9-8e4ab00526ce'
    Set-VMComPort -VMName $Name -Number 1 -Path "\\.\pipe\$Name"  # the console of Debian: without a port its first start can hang
}

function Wait-Guest {
    Say 'Starting Debian and installing the programs in it (about 5 to 15 minutes)'
    if (Test-Path $KnownHosts) { Remove-Item -LiteralPath $KnownHosts }  # a new VM has a new host key
    Start-VM -Name $Name
    $until = (Get-Date).AddMinutes(40)
    while ((Get-Date) -lt $until) {
        Start-Sleep -Seconds 10
        $state = Invoke-Guest 'root' 'cat /var/lib/rs-vm/state 2>/dev/null || echo waiting'
        if ($state.Code -ne 0) { continue }  # it is still starting
        if ($state.Text -match '(?m)^ready$') { return }
        if ($state.Text -match '(?m)^failed') {
            Stop-Setup "the setup inside the VM failed ($(($state.Text -split "`n")[-1])):`n$((Invoke-Guest 'root' 'tail -n 25 /var/log/rs-vm-setup.log').Text)`nRun this again with -Rebuild."
        }
    }
    Stop-Setup "the VM was not ready after 40 minutes. Look at its screen in Hyper-V Manager, then run this again with -Rebuild."
}

function Test-Wall {
    Say 'Testing what the VM can reach'
    # Each address of this PC, its router, and the servers of its network drives
    $closed = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } | ForEach-Object IPAddress)
    $closed += @(Get-NetRoute -DestinationPrefix '0.0.0.0/0' | ForEach-Object NextHop | Where-Object { $_ -ne '0.0.0.0' })
    $servers = @(Get-SmbMapping -ErrorAction SilentlyContinue | ForEach-Object { $_.RemotePath.Split('\')[2] })
    $servers += @(Get-ItemProperty 'HKCU:\Network\*' -ErrorAction SilentlyContinue | ForEach-Object { $_.RemotePath.Split('\')[2] })
    foreach ($s in $servers | Sort-Object -Unique) {
        $closed += @(Resolve-DnsName $s -Type A -ErrorAction SilentlyContinue | Where-Object { $_.PSObject.Properties['IPAddress'] } | ForEach-Object IPAddress)
    }
    $closed = @($closed | Sort-Object -Unique)
    # 5037 is the PC's own adb server: a program that reaches it can make the PC connect anywhere
    $script = @"
reach() { timeout 3 bash -c "exec 3<>/dev/tcp/`$1/`$2" 2>/dev/null; }
for ip in $($closed -join ' '); do for port in 22 53 80 135 139 443 445 3389 5037 5985 8000 8001; do
  reach `$ip `$port && echo "OPEN `$ip `$port"
done; done
reach github.com 443 && echo INTERNET
echo DONE
"@
    $found = Invoke-Guest 'agent' $script 600
    if ($found.Text -notmatch '(?m)^DONE$') { Stop-Setup "the test in the VM did not finish: $($found.Text)" }
    if ($found.Text -match 'OPEN') {
        Stop-VM -Name $Name -TurnOff -Force
        Stop-Setup "the VM reached this PC or the home network, so it was turned off. Do not use it.`n$($found.Text)"
    }
    if ($found.Text -notmatch '(?m)^INTERNET$') { Stop-Setup 'the VM cannot reach github.com.' }
    if ((Invoke-Guest 'agent' 'sudo -n true').Code -eq 0) { Stop-Setup 'the user `agent` in the VM has administrator rights, and it must not.' }
    Write-Host "Closed, as it should be: $($closed -join ', '). The internet works."
}

function Save-Clean {
    Say 'Saving the clean checkpoint'
    Stop-VM -Name $Name -Force  # a normal shutdown
    $seed = Join-Path $Folder 'seed.vhdx'
    Get-VMHardDiskDrive -VMName $Name | Where-Object Path -eq $seed | Remove-VMHardDiskDrive
    if (Test-Path $seed) { Remove-Item -LiteralPath $seed }
    Checkpoint-VM -Name $Name -SnapshotName 'Clean'
    Set-VM -Name $Name -Notes 'ready'
}

function Get-Desktop { [Environment]::GetFolderPath('Desktop') }

function Get-RsAiFolder {
    # The main checkout of RS.AI: this script can run from a worktree, which goes away. Nothing without the full setup
    $rules = Join-Path $HOME '.claude\rules\rs-ai\core.md'
    if ((Test-Path $rules) -and [IO.File]::ReadAllText($rules) -match '(?m)^RS\.AI folder: `([^`]+)`') { return $Matches[1] }
}

function Add-ToRsAi {
    # everywhere.py, vm_pictures.py and unattended.py of this add-on read the VMs in this list
    New-Item -ItemType Directory -Force (Split-Path $VmList) | Out-Null
    $names = @(if (Test-Path $VmList) { Get-Content $VmList | Where-Object { $_.Trim() -and $_.Trim() -ne $Name } })
    Write-Lines $VmList ((@($names) + $Name -join "`n") + "`n")
    $rsai = Get-RsAiFolder
    if ($rsai) {
        $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path (Get-Desktop) "Pictures $Name.lnk"))
        $link.TargetPath = 'powershell.exe'
        $link.Arguments = "-NoProfile -Command `"python -I '$rsai/addons/vm/vm_pictures.py'; if (`$LASTEXITCODE) { Read-Host 'Press Enter to close' }`""
        $link.Save()
    }
}

function Get-RunHashes {
    # What this script runs, on this PC and in the VM (the guest scripts). update_pc.py, which the terminal profiles run,
    # compares them with the files then: RECORDED there names the same files
    $hashes = [ordered]@{}
    foreach ($f in @('setup-vm.ps1', 'vm.ps1', 'vm_copy.ps1', 'wake.cmd', 'phones.ps1') + @($GuestScripts | ForEach-Object { $_[0] }) + 'guest-phones.sh') { $hashes[$f] = (Get-FileHash -LiteralPath (Join-Path $PSScriptRoot $f) -Algorithm SHA256).Hash }
    return $hashes
}

function Save-Run($hashes, $given) {
    # For update_pc.py: the command it prints has the options of this run, never one that removes the VM
    $options = [ordered]@{}
    foreach ($p in $given.GetEnumerator()) {
        if ($p.Key -in 'Rebuild', 'Remove', 'WithoutCopy') { continue }
        $options[$p.Key] = if ($p.Value -is [switch]) { [bool]$p.Value } else { $p.Value }
    }
    Write-Lines (Join-Path $Root 'last-run.json') ([ordered]@{ files = $hashes; options = $options } | ConvertTo-Json)
}

function Add-Wake {
    # Only an administrator may start a VM, so a task does it as SYSTEM, without a window or a question. You may run the task, and
    # not change it. It waits a while, for a VM that is just turning off
    $command = "for (`$i = 0; `$i -lt 20; `$i++) { if ((Get-VM -Name '$Name').State -in 'Off', 'Saved') { Start-VM -Name '$Name'; break }; Start-Sleep -Seconds 1 }"
    $action = New-ScheduledTaskAction -Execute "$PSHOME\powershell.exe" -Argument "-NoProfile -NonInteractive -Command `"$command`""
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
    Register-ScheduledTask -TaskName $WakeTask -Action $action -Settings $settings -Principal (New-ScheduledTaskPrincipal -UserId 'NT AUTHORITY\SYSTEM' -LogonType ServiceAccount -RunLevel Highest) -Force | Out-Null
    Set-TaskAccess $WakeTask
    $wake = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'wake.cmd')).Replace('{address}', $GuestIp).Replace('{task}', $WakeTask).Replace('{phones}', $PhoneTask)
    [IO.File]::WriteAllText((Join-Path $Root 'wake.cmd'), $wake.Replace("`r`n", "`n").Replace("`n", "`r`n"))  # cmd wants Windows line ends
}

function Remove-SshEntry($old) {
    $config = Join-Path $HOME '.ssh\config'
    if (-not (Test-Path $config)) { return }
    $have = [IO.File]::ReadAllText($config)
    $left = $have -replace "(?m)^(?:Host|Match originalhost) $([regex]::Escape($old))(?=[ \t\r\n]).*\r?\n(?:[ \t]+\S.*\n?)*", ''
    if ($left -ne $have) { Write-Lines $config $left }
}

function Add-Profiles {
    New-Item -ItemType Directory -Force $ProfilesFolder | Out-Null
    $profiles = @(@{ name = $Name; commandline = "ssh.exe $Name" })
    # The profiles follow what is in the VM, not this run's switches: a re-run may pass other options
    $ask = Invoke-Guest 'agent' 'test -x ~/.local/bin/claude'
    if ($ask.Code -eq 0) {
        # bash -l puts ~/.local/bin on the PATH, where these programs are. -t: they need a terminal
        $start = "ssh.exe -t $Name `"cd ~/dev/RS.AI && exec bash -lc '{0}'`""
        $commands = @('claude', 'vibe', 'claude --model sonnet --effort high /rs:autopilot' | ForEach-Object { $start -f $_ })
        # The PC's own RS.AI is updated first, by a script with a time limit: a python that hangs must not keep ssh from
        # starting. With `&`, ssh starts whatever that does. /s: cmd takes off only the outer quotes
        $rsai = Get-RsAiFolder
        if ($rsai) { $commands = @($commands | ForEach-Object { "cmd.exe /s /c `"powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$rsai/addons/vm/tab-start.ps1`" & $_`"" }) }
        $icon = '%USERPROFILE%/.local/bin/claude.exe'
        $vibe = @{ name = 'VM Vibe'; commandline = $commands[1] }
        $logo = Join-Path $PSScriptRoot '..\..\settings\vibe.png'
        if (Test-Path -LiteralPath $logo) {  # this copy brings no logo of Vibe: without the file the profile has no icon
            $vibeIcon = Join-Path $ProfilesFolder 'vibe.png'  # a copy: vibe.exe has no logo, and this script can run from a worktree
            Copy-Item -LiteralPath $logo $vibeIcon
            $vibe.icon = $vibeIcon.Replace('\', '/')
        }
        # Windows Terminal shows new profiles in this order
        $profiles += @{ name = 'VM Autopilot'; commandline = $commands[2]; icon = $icon }
        $profiles += @{ name = 'VM Claude'; commandline = $commands[0]; icon = $icon }
        $profiles += $vibe
    } elseif ($ask.Code -ne 1) {
        # 1 means the test was false (no claude). Any other code means the VM did not answer (ssh could not reach it,
        # or the ask timed out), so stop and leave the old fragment in place rather than drop the profiles.
        Stop-Setup "the VM did not answer about its programs (exit $($ask.Code)): $($ask.Text)"
    }
    Write-Lines (Join-Path $ProfilesFolder "$Name.json") (@{ profiles = $profiles } | ConvertTo-Json -Depth 4)
}

function Add-Shortcuts {
    Say 'Adding the terminal profiles and the shortcuts'
    Add-Wake
    Remove-SshEntry $Name
    $config = Join-Path $HOME '.ssh\config'
    $have = if (Test-Path $config) { [IO.File]::ReadAllText($config) } else { '' }
    $entry = "Host $Name`n  HostName $GuestIp`n  User agent`n  IdentityFile `"$Key`"`n  UserKnownHostsFile `"$KnownHosts`"`n  StrictHostKeyChecking accept-new`n"
    $entry += "  ConnectTimeout 3`n  ConnectionAttempts 20`n"  # time for the VM to start
    $entry += "Match originalhost $Name exec `"$((Join-Path $Root 'wake.cmd').Replace('\', '/'))`"`n"
    Write-Lines $config ("$have".TrimEnd() + $(if ($have.Trim()) { "`n`n" }) + $entry)
    Add-Profiles
    if ($Claude) { Add-ToRsAi }
    Copy-Control 'vm_copy.ps1'
    Copy-Control 'vm.ps1'
    $control = Join-Path $Root 'vm.ps1'
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut((Join-Path (Get-Desktop) "Reset $Name.lnk"))
    $link.TargetPath = 'powershell.exe'
    $link.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$control`" $Name"
    $link.Save()
}

function Remove-Shortcuts($old) {
    $desktop = Get-Desktop
    $paths = (Join-Path $desktop "Reset $old.lnk"), (Join-Path $desktop "Pictures $old.lnk"), (Join-Path $ProfilesFolder "$old.json")
    foreach ($p in $paths) { if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p } }
    if (Test-Path $VmList) { Write-Lines $VmList ((@(Get-Content $VmList | Where-Object { $_.Trim() -and $_.Trim() -ne $old }) | ForEach-Object { "$_`n" }) -join '') }
    Remove-SshEntry $old
}

function Confirm-Removal($old, $warning) {
    Write-Host $warning -ForegroundColor Yellow
    if ((Read-Host "Type $old to remove it") -ne $old) { Stop-Setup 'nothing was removed.' }
}

function Get-CopyNote {
    if ($WithoutCopy) { return '-WithoutCopy: nothing is copied to this PC, so its chat transcripts, the records of the autopilot, the private word lists and the Android debug keys are lost too.' }
    return "It first copies its chat transcripts, the records of the autopilot, the private word lists and the Android debug keys to $(Join-Path $HOME '.rs-ai\vm-copies')."
}

function Get-CopySsh {
    # What ssh.exe gets before the command (vm_copy.ps1)
    '-i', $Key, '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=accept-new',
        '-o', "UserKnownHostsFile=`"$KnownHosts`"", "agent@$GuestIp"
}

function Save-Queue($old) {
    # Before a rebuild wipes the VM, as vm.ps1 does before a Reset. A failure only warns
    Say "Saving the queue of the autopilot in '$old'"
    $started = $false
    try { $started = Start-VmForCopy $old (Get-CopySsh) } catch { Write-Host $_ -ForegroundColor Yellow }
    Write-QueueSaved $(if ($started) { Invoke-Guest 'agent' $VmSaveQueue 300 })
}

function Save-Records($old) {
    # Before a VM goes (vm_copy.ps1). A copy that fails stops the run, with the command that goes on without one
    if ($WithoutCopy) { return }
    Say "Copying the records of '$old' to this PC"
    try { Save-VmCopy $old (Get-CopySsh) }
    catch {
        Stop-Setup "the copy of its records failed, so nothing was removed: $_`nTo go on without a copy, run:`n  powershell -ExecutionPolicy Bypass -File `"$PSCommandPath`" $(Get-GivenOptions) -WithoutCopy"
    }
}

function Remove-Machine($vm) {
    $old = $vm.Name
    if ($vm.State -ne 'Off') { Stop-VM -Name $old -TurnOff -Force }
    Get-VMSnapshot -VMName $old | Remove-VMSnapshot
    while ((Get-VM -Name $old).Status -match 'Merging') { Start-Sleep -Seconds 2 }
    $disks = @(Get-VMHardDiskDrive -VMName $old | ForEach-Object Path | Where-Object { $_.StartsWith("$Root\") })
    Remove-VM -Name $old -Force
    foreach ($d in $disks) { if (Test-Path $d) { Remove-Item -LiteralPath $d } }
    Remove-Shortcuts $old
}

function Remove-Setup([bool]$nameGiven) {
    # -Remove: everything this script made. Each step passes over what is gone, so a second run finishes a run that stopped
    if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
        Stop-Setup 'python is missing, and it stores the answer at the end. Install it, then run this again. Nothing was removed.'
    }
    $hyperV = [bool](Get-Command Get-VM -ErrorAction SilentlyContinue)
    $vms = @(if ($hyperV) { Get-VM | Where-Object { $_.Path.StartsWith("$Root\") } })
    $names = @($vms | ForEach-Object Name)
    if ($names.Count) {
        if ($nameGiven -and $names -notcontains $Name) { Stop-Setup "this script's VM is '$($names[0])', not '$Name'. Nothing was removed." }
    } else {
        # No VM any more: its name is that of the folder it left. vms.txt can also hold a VM that this script did not make
        $known = @(Get-ChildItem -LiteralPath $Root -Directory -ErrorAction SilentlyContinue | ForEach-Object Name)
        if (-not $nameGiven -and $known.Count -gt 1) {
            Stop-Setup "there is no VM any more, and more than one name is left: $($known -join ', '). Give the VM's name with -Name. Nothing was removed."
        }
        if ($nameGiven -and $known.Count -and $known -notcontains $Name) {
            Stop-Setup "what is left is of '$($known -join "', '")', not '$Name'. Nothing was removed."
        }
        $names = @(if (-not $nameGiven -and $known.Count) { $known[0] } else { $Name })
    }
    foreach ($n in $names) {
        $warning = if ($vms.Count) {
            "This removes the VM '$n' for good, with everything this script made for it, also work in it that is not on GitHub. Its Reset shortcut shows such work first. $(Get-CopyNote)"
        } else { 'There is no VM any more. This removes what its setup left on this PC.' }
        Confirm-Removal $n $warning
    }
    foreach ($vm in $vms) { Save-Records $vm.Name }  # before anything goes: a failed copy leaves all as it is
    # First the tasks, so that no connection turns the VM on again
    foreach ($t in $Task, $WakeTask, $PhoneTask) { Remove-Task $t }
    Remove-Phones
    foreach ($vm in $vms) { Remove-Machine $vm }
    foreach ($n in $names) { Remove-Shortcuts $n }
    Get-NetNat -Name $SwitchName -ErrorAction SilentlyContinue | Remove-NetNat -Confirm:$false
    if ($hyperV) { Get-VMSwitch -Name $SwitchName -ErrorAction SilentlyContinue | Remove-VMSwitch -Force }
    foreach ($p in $Key, "$Key.pub", $KnownHosts, $AdbKey, "$AdbKey.pub", $PhoneNotes, $ProfilesFolder, $Root) {
        if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Recurse -Force }
    }
    & python -I $Unattended answer no
    if ($LASTEXITCODE) { Stop-Setup "the VM is removed, but the answer could not be stored. In RS.AI's folder, run: python scripts/unattended.py answer no" }
    Write-Host "`nDONE. The VM is removed, and Hyper-V stays on. Close every Windows Terminal window." -ForegroundColor Green
    $left = @(if (Test-Path $VmList) { Get-Content $VmList | Where-Object { $_.Trim() } })
    if ($left.Count) {
        Write-Host "$VmList still names: $($left -join ', '). This PC counts as one with a VM as long as it does. For a VM of this script, run -Remove -Name {its name}." -ForegroundColor Yellow
    }
}

$script:Given = $PSBoundParameters
if ($Remove) {
    Test-Account
    Remove-Setup $PSBoundParameters.ContainsKey('Name')
    exit 0
}
$hashes = Get-RunHashes  # now, so a change while this runs is not missed
Test-Pc
if (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $Task -Confirm:$false }
Enable-HyperV
foreach ($vm in @(Get-VM | Where-Object { $_.Path.StartsWith("$Root\") })) {  # the VM of this script: they share one address
    if ($Rebuild) {
        Confirm-Removal $vm.Name "This removes the VM '$($vm.Name)' and everything in it, also work that is not on GitHub. Its Reset shortcut shows such work first. $(Get-CopyNote)"
        Save-Queue $vm.Name
        Save-Records $vm.Name
        if (-not $Adb) { Remove-Task $PhoneTask; Remove-Phones }  # the new VM gets no test devices: back to USB only
        Remove-Machine $vm
    }
    elseif ($vm.Name -ne $Name) { Stop-Setup "this script made a VM already: '$($vm.Name)'. Run this again with -Rebuild to replace it." }
}
$vm = Get-VM -Name $Name -ErrorAction SilentlyContinue
if ($vm -and -not $vm.Path.StartsWith("$Root\")) { Stop-Setup "the VM '$Name' is not one that this script made. Give another -Name." }
if ($vm -and $vm.Notes -ne 'ready') { Stop-Setup "the VM '$Name' is there, but its setup did not finish. Run this again with -Rebuild." }
# The test devices: chosen now with -Adb, else the ones of an earlier run stay for a VM that is there
$stored = Get-PhoneConfig $Root
if (-not $Adb) { $script:AdbExe = $stored.adb }
$phones = @(if ($Adb) { Select-Phones } elseif ($vm) { $stored.phones })
if ($vm) {
    Say "The VM '$Name' is there already: it keeps your sign-ins, your work and the Clean checkpoint"
    $requestedMaximum = $MaxMemoryGB * 1GB
    if ($vm.MemoryMaximum -lt $requestedMaximum) {
        Set-VMMemory -VMName $Name -MaximumBytes $requestedMaximum
    }
    Set-PhoneRules $Name $phones
    Test-RuleCount $phones
    Set-Phones $phones
    if ($vm.State -ne 'Running') {
        Start-VM -Name $Name
        $until = (Get-Date).AddMinutes(3)
        while ((Invoke-Guest 'agent' 'true').Code -ne 0) {
            if ((Get-Date) -gt $until) { Stop-Setup 'the VM does not answer.' }
            Start-Sleep -Seconds 3
        }
    }
    Add-Programs
    Test-Wall
    if ($Android) { Copy-DebugKey }
    if ($Adb) { Connect-GuestPhones $phones }
    Add-Shortcuts
} else {
    $free = [math]::Floor((Get-Volume -DriveLetter $env:SystemDrive[0]).SizeRemaining / 1GB)
    if ($free -lt 40) { Stop-Setup "$env:SystemDrive has $free GB free; this needs 40 GB." }
    New-Item -ItemType Directory -Force $Folder | Out-Null
    foreach ($left in 'system.vhdx', 'seed.vhdx') {  # of a run that stopped before there was a VM
        if (Test-Path (Join-Path $Folder $left)) { Remove-Item -LiteralPath (Join-Path $Folder $left) }
    }
    $disk = New-SystemDisk (Get-Image)
    Set-Network
    New-Machine $disk (New-SeedDisk)
    Set-Wall $phones
    Set-Phones $phones
    Wait-Guest
    Test-Wall
    if ($Android) { Copy-DebugKey }
    if ($Adb) { Connect-GuestPhones $phones }
    Add-Shortcuts
    Save-Clean
    Start-VM -Name $Name
}
if ($phones.Count) { Start-ScheduledTask -TaskName $PhoneTask }  # it ends when the VM is off; wake.cmd starts it again
Save-Run $hashes $script:Given
$vmNow = Get-VM -Name $Name
$memory = [math]::Round($vmNow.MemoryAssigned / 1GB, 1)
$maximum = [math]::Round($vmNow.MemoryMaximum / 1GB, 1)
$size = [math]::Round(((Get-ChildItem $Folder -Recurse -File | Measure-Object Length -Sum).Sum) / 1GB, 1)
$facts = "Memory: $memory GB now, $maximum GB at most. Disk: $size GB."
if ($vm) {
    Write-Host "`nDONE. The VM '$Name' was there already: it keeps your sign-ins and work, and has the programs that the switches of this run ask for. What it can reach was tested again, and its terminal profiles and shortcuts on this PC were written again: close every Windows Terminal window to load them.`n$facts" -ForegroundColor Green
} else {
    Write-Host "`nDONE. The VM runs. Close every Windows Terminal window, open it again, choose '$Name' under the arrow next to the +, and type: first-steps`n$facts" -ForegroundColor Green
}
