<#
The test devices of the VM, on this PC. setup-vm.ps1 copies it to C:\ProgramData\rs-vm, and the task `RS VM phones` runs it as
you, without administrator rights, each time something connects to the VM (wake.cmd). While the VM is on, it keeps each device
of phones.json reachable: its debug program `adbd` on port 5555, and a port of this PC that leads to it over the USB cable. It
ends when the VM is off, and puts the devices back to USB only, so their port 5555 does not stay open.
Dot-sourced with -Define it only defines its functions, for setup-vm.ps1 and vm.ps1, which run as administrator.
#>
param([switch]$Define)

$FirstPort, $LastPort = 15555, 15564  # ten devices at most. adb looks for emulators at 5555 to 5585 on its own computer

function Invoke-Adb {
    # adb writes to stderr also when all is well, which PowerShell 5.1 would take for an error
    $old, $ErrorActionPreference = $ErrorActionPreference, 'Continue'
    try {
        $out = & $script:AdbExe @args 2>&1 | ForEach-Object { "$_" }
        return [pscustomobject]@{ Code = $LASTEXITCODE; Text = ($out -join "`n") }
    } finally { $ErrorActionPreference = $old }
}

function Test-Port($address, [int]$port) {
    $client = New-Object Net.Sockets.TcpClient
    try { return $client.ConnectAsync($address, $port).Wait(1000) -and $client.Connected }
    catch { return $false }
    finally { $client.Dispose() }
}

function Get-PhoneConfig($folder) {
    # What setup-vm.ps1 stored. The names and ports go into commands and network rules, so each one is checked
    $file = Join-Path $folder 'phones.json'
    if (-not (Test-Path -LiteralPath $file)) { return [pscustomobject]@{ adb = ''; guest = ''; phones = @() } }
    $config = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json
    foreach ($p in @($config.phones)) {
        if ("$($p.serial)" -notmatch '^[A-Za-z0-9._-]+$' -or "$($p.model)" -notmatch '^[A-Za-z0-9._-]+$' -or
            "$($p.port)" -notmatch '^\d+$' -or [int]$p.port -lt $FirstPort -or [int]$p.port -gt $LastPort) {
            throw "$file holds a device that setup-vm.ps1 did not write. Remove the file, and run setup-vm.ps1 again with -Adb."
        }
    }
    return [pscustomobject]@{ adb = "$($config.adb)"; guest = "$($config.guest)"; phones = @($config.phones) }
}

function Set-PhoneRules($vmName, $phones) {
    # The VM's wall: one rule per device, to its one port of this PC. The weights 90 to 99 are for these rules only
    Get-VMNetworkAdapterExtendedAcl -VMName $vmName | Where-Object { $_.Weight -ge 90 -and $_.Weight -le 99 } |
        Remove-VMNetworkAdapterExtendedAcl
    $weight = 90
    foreach ($p in @($phones)) {
        Add-VMNetworkAdapterExtendedAcl -VMName $vmName -Action Allow -Direction Outbound -RemoteIPAddress '10.77.0.1' `
            -RemotePort ([int]$p.port) -Protocol TCP -Weight $weight -Stateful $true
        $weight++
    }
}

function Update-Phones($phones, $listening) {
    # One round. Returns what is wrong, each with the way to fix it. A device that is not plugged in is no problem
    $devices = Invoke-Adb devices
    if ($devices.Code) { return "adb does not work: $($devices.Text)" }
    $forwards = (Invoke-Adb forward --list).Text
    foreach ($p in $phones) {
        $serial = [regex]::Escape($p.serial)
        if ($devices.Text -match "(?m)^$serial\s+unauthorized") {
            "$($p.model) waits for your approval of this PC: unlock it, tick 'Always allow from this computer', and tap Allow."
            continue
        }
        if ($devices.Text -notmatch "(?m)^$serial\s+device\b") { continue }
        if ($forwards -match "(?m)^$serial\s+tcp:$($p.port)\s+tcp:5555\s*$") {
            if ($listening[$p.serial]) { continue }
            if (Test-Port '10.77.0.1' $p.port) { $listening[$p.serial] = $true; continue }
            "Windows' port rule does not listen on 10.77.0.1:$($p.port) for $($p.model). In a terminal as administrator run: Restart-Service iphlpsvc"
            continue
        }
        $listening.Remove($p.serial)
        if ((Invoke-Adb -s $p.serial shell getprop service.adb.tcp.port).Text.Trim() -ne '5555') {
            # adbd starts again, so the port goes to it in the next round
            Invoke-Adb -s $p.serial tcpip 5555 | Out-Null
            continue
        }
        $done = Invoke-Adb -s $p.serial forward "tcp:$($p.port)" tcp:5555
        if ($done.Code) { "Port $($p.port) of this PC could not lead to $($p.model): $($done.Text). Close the program that uses the port." }
    }
}

function Set-Problems($problems) {
    # update_pc.py prints this file when a terminal profile of the VM opens. Written only when it changes
    $text = @($problems) -join "`n"
    if ($text -ceq $script:Problems) { return }
    $script:Problems = $text
    $file = Join-Path $env:LOCALAPPDATA 'rs-vm\phones-problem.txt'
    if (-not $text) {
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file }
        return
    }
    New-Item -ItemType Directory -Force (Split-Path $file) | Out-Null
    [IO.File]::WriteAllText($file, "$(Get-Date -Format 'dd-MM HH:mm')`n$text`n")
}

function Watch-Phones($config) {
    # Keeps the devices reachable until the VM is off. A round takes 10 s. The VM gets 3 minutes to start, and a restart of it
    # about 1.5 minutes. While it answers, it is asked once in 3 rounds only: each question is a line in its log
    $listening = @{}
    $up, $misses = $false, 0
    for ($round = 0; $true; $round++) {
        if (-not $up -or $misses -or $round % 3 -eq 0) {
            if (Test-Port $config.guest 22) { $up, $misses = $true, 0 } else { $misses++ }
        }
        if ($up -and $misses -ge 9) { return }
        if (-not $up -and $round -ge 18) { return }
        if ($up) { Set-Problems (Update-Phones $config.phones $listening) }
        Start-Sleep -Seconds 10
    }
}

function Restore-Usb($phones) {
    $devices = (Invoke-Adb devices).Text
    foreach ($p in $phones) {
        if ($devices -notmatch "(?m)^$([regex]::Escape($p.serial))\s+device\b") { continue }
        Invoke-Adb -s $p.serial forward --remove "tcp:$($p.port)" | Out-Null
        Invoke-Adb -s $p.serial usb | Out-Null
    }
}

function Start-PhoneWatch($folder) {
    $script:Problems = $null  # so the first round writes or removes the file of an earlier run
    try {
        $config = Get-PhoneConfig $folder
        if (-not $config.phones.Count) { return }
        if (-not (Test-Path -LiteralPath $config.adb)) {
            Set-Problems "$($config.adb) is gone. Run: winget install --id Google.PlatformTools --exact, then setup-vm.ps1 again with -Adb."
            return
        }
        $script:AdbExe = $config.adb
        $own = -not (Test-Port '127.0.0.1' 5037)  # no adb server yet: then the one that starts now is stopped at the end
        try {
            do {
                try { Watch-Phones $config }
                finally { Restore-Usb $config.phones }  # also after an error: their port 5555 does not stay open
            } while (Test-Port $config.guest 22)  # it came back while the devices were put back
        } finally {
            if ($own) { Invoke-Adb kill-server | Out-Null }
        }
    } catch {
        Set-Problems "The script for the test devices stopped: $_"  # it has no window, so this is the only place to say it
        throw
    }
}

if (-not $Define) {
    $ErrorActionPreference = 'Stop'
    Start-PhoneWatch $PSScriptRoot
}
