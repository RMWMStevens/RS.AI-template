#!/bin/bash
# The test devices in the VM, as root: setup-vm.ps1 runs it with one `port:model` per device, and with none to take them away.
# `adbkey` and `adbkeypub` (base64) are the key that the devices approve. The PC keeps it, for each new VM.
set -euo pipefail
units=/etc/systemd/system
list=/etc/rs-ai/phones
home=/home/agent

if [ $# -eq 0 ]; then
    systemctl disable --now adb-phones.timer adb-server.service 2>/dev/null || true
    rm -f "$units/adb-phones.timer" "$units/adb-phones.service" "$units/adb-server.service" "$list"
    systemctl daemon-reload
    exit 0
fi

systemctl stop adb-phones.timer adb-server.service 2>/dev/null || true
runuser -l agent -c 'adb kill-server' >/dev/null 2>&1 || true  # a server that is running holds the key it started with
install -d -m 700 -o agent -g agent "$home/.android"
base64 -d <<<"$adbkey" | install -m 600 -o agent -g agent /dev/stdin "$home/.android/adbkey"
base64 -d <<<"$adbkeypub" | install -m 644 -o agent -g agent /dev/stdin "$home/.android/adbkey.pub"

mkdir -p "${list%/*}"
connects=''
: >"$list"
for device in "$@"; do
    echo "10.77.0.1:${device%%:*} ${device#*:}" >>"$list"
    connects+="ExecStart=-/usr/bin/adb connect 10.77.0.1:${device%%:*}"$'\n'
done

cat >"$units/adb-server.service" <<UNIT
[Unit]
Description=The adb server of the agent
StartLimitIntervalSec=0
[Service]
User=agent
ExecStart=/usr/bin/adb server nodaemon
StandardOutput=null
Restart=always
RestartSec=30
[Install]
WantedBy=multi-user.target
UNIT
# It runs adb itself, not a shell: idle-off does not count adb, so this never keeps the VM on
cat >"$units/adb-phones.service" <<UNIT
[Unit]
Description=Connect the test devices of the PC
Wants=adb-server.service
After=adb-server.service
[Service]
Type=oneshot
User=agent
LogLevelMax=notice
ExecStart=-/usr/bin/adb reconnect offline
$connects
UNIT
cat >"$units/adb-phones.timer" <<UNIT
[Unit]
Description=Connect the test devices of the PC
[Timer]
OnBootSec=10s
OnUnitInactiveSec=20s
AccuracySec=1s
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now adb-server.service
# setup-vm.ps1 turns the timer on once you allowed the key, or after 3 minutes. Until the key is allowed, each round
# resets a device that asks you, so its request can show again every 20 s
