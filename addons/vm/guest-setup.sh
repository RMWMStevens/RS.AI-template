#!/bin/bash
# Installs the programs in the VM, as root (setup-vm.ps1 gives the options). cloud-init runs it with `base` at the first start,
# and setup-vm.ps1 again on a VM that is there, with `base` and the switches: then it gives the VM what a new one gets,
# and installs only what it lacks. /var/lib/rs-vm/state says how the last run went: ready, or failed.
set -Eeuo pipefail
exec >>/var/log/rs-vm-setup.log 2>&1
mkdir -p /var/lib/rs-vm

wants() { [[ " $options " == *" $1 "* ]]; }
as_agent() { runuser -l agent -c "$1"; }
apt() { apt-get -o DPkg::Lock::Timeout=600 "$@"; }  # the updates of Debian can hold the lock
have() { [[ "$(dpkg-query -W -f='${Status}' "$1" 2>/dev/null)" == *'ok installed' ]]; }
updated=
need() {  # installs the packages when one of them is missing
    local package
    for package; do
        have "$package" && continue
        [ -n "$updated" ] || { apt update; updated=1; }
        apt install -y --no-install-recommends "$@"
        return
    done
}
options="$*"
export DEBIAN_FRONTEND=noninteractive

if wants base; then
    trap 'echo "failed at line $LINENO" >/var/lib/rs-vm/state' ERR
    echo working >/var/lib/rs-vm/state
    need ca-certificates curl git python3 python3-venv python-is-python3 python3-pil jq unzip xz-utils \
        auditd hyperv-daemons unattended-upgrades

    # Every command the agent starts goes in /var/log/audit, which only root can read or change. At most 10 files of 50 MB.
    # EXECVE holds the whole command, so the records PATH and PROCTITLE are left out.
    cat >/etc/audit/rules.d/rs-vm.rules <<RULES
-a always,exclude -F msgtype=PATH
-a always,exclude -F msgtype=PROCTITLE
-a always,exit -F arch=b64 -S execve -F auid=$(id -u agent) -k agent
RULES
    # flush = NONE: Linux itself writes the log to the disk, within about 30 s. Debian's INCREMENTAL_ASYNC made the disk
    # save each few lines by themselves, and that was most of what the VM wrote. A crash can lose those last seconds
    sed -i 's/^max_log_file = .*/max_log_file = 50/; s/^num_logs = .*/num_logs = 10/; s/^flush = .*/flush = NONE/' /etc/audit/auditd.conf
    pkill -HUP -x auditd  # reads its settings again; systemd refuses a restart of auditd by hand
    augenrules --load
fi

# gh from GitHub's own packages, not Debian's 2.46: there `gh pr edit` fails and `gh pr revert` does not exist. The
# keyring is checked against the sha256 of the file cli.github.com serves (measured 30 Dec 2026), so a changed key
# stops the install loudly instead of trusting a key that changed on the way. The mark /var/lib/rs-vm/gh is written
# after the install, so a run that failed on the way tries the whole block again
if wants base && [ ! -f /var/lib/rs-vm/gh ]; then
    curl -fsSL -o /tmp/githubcli-archive-keyring.gpg https://cli.github.com/packages/githubcli-archive-keyring.gpg
    echo "6084d5d7bd8e288441e0e94fc6275570895da18e6751f70f057485dc2d1a811b  /tmp/githubcli-archive-keyring.gpg" | sha256sum -c - \
        || { echo "the GitHub keyring does not match its published sha256; gh is not installed" >&2; false; }
    install -m 644 /tmp/githubcli-archive-keyring.gpg /usr/share/keyrings/githubcli-archive-keyring.gpg
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
        >/etc/apt/sources.list.d/github-cli.list
    apt update
    updated=1
    apt install -y --no-install-recommends gh
    touch /var/lib/rs-vm/gh
elif wants base; then
    need gh
fi

if wants dotnet; then
    if ! have dotnet-sdk-10.0; then
        curl -fsSL -o /tmp/microsoft.deb https://packages.microsoft.com/config/debian/13/packages-microsoft-prod.deb
        dpkg -i /tmp/microsoft.deb
        updated=  # the list of packages must hold Microsoft's now
        need dotnet-sdk-10.0
    fi
    # The SDKs that repos pin go into the agent's own folder (ensure-dotnet), which comes first on PATH: a pin wins over
    # the apt SDK above. The apt SDK is the base for a repo without a pin until a pinned SDK is there; from then on such
    # a repo uses the newest SDK in ~/.dotnet. DOTNET_ROOT only when ~/.dotnet/dotnet exists: it moves the start program
    # of a .NET tool, and pwsh stops with "You must install .NET" while that folder has no runtime (checked 30 Dec)
    as_agent 'mkdir -p ~/.dotnet; grep -q DOTNET_ROOT ~/.profile 2>/dev/null || echo "[ -x \"\$HOME/.dotnet/dotnet\" ] && export DOTNET_ROOT=\"\$HOME/.dotnet\"" >>~/.profile'
    as_agent 'grep -q ".dotnet/tools" ~/.profile 2>/dev/null || echo "PATH=\"\$HOME/.dotnet:\$HOME/.dotnet/tools:\$PATH\"" >>~/.profile'
    touch /var/lib/rs-vm/dotnet  # the mark of -DotNet: ensure-dotnet does nothing without it
    # PowerShell as a .NET tool of the agent, at 7.6.11: made for .NET 10. Without it the VM tests skip
    as_agent 'tools="$(dotnet tool list -g 2>/dev/null)"; if printf "%s\n" "$tools" | grep -Eqi "^powershell[[:space:]]+7[.]6[.]11([[:space:]]|$)"; then :; elif printf "%s\n" "$tools" | grep -qi "^powershell"; then dotnet tool update --global powershell --version 7.6.11 --allow-downgrade; else dotnet tool install --global powershell --version 7.6.11; fi'
fi

if wants node && ! command -v node >/dev/null; then
    base=https://nodejs.org/dist/latest-v24.x
    curl -fsSL -o /tmp/node-sums "$base/SHASUMS256.txt"
    file=$(awk '$2 ~ /linux-x64\.tar\.xz$/ {print $2}' /tmp/node-sums)
    curl -fsSL -o "/tmp/$file" "$base/$file"
    (cd /tmp && grep " $file\$" node-sums | sha256sum -c -)
    tar -xJf "/tmp/$file" -C /usr/local --strip-components=1 --no-same-owner
fi

if wants adb; then need adb; fi

if wants android; then
    # g++, make and libc6-dev build the C++ tests of an app. Gradle downloads the SDK parts that a project names by itself, once
    # the licence file is there: writing it accepts Google's licence of the Android SDK
    need openjdk-21-jdk-headless g++ make libc6-dev
    licence=24333f8a63b6825ea9c5514f83c2829b004d1fee
    as_agent "mkdir -p ~/Android/Sdk/licenses && cd ~/Android/Sdk/licenses &&
        { grep -qx $licence android-sdk-license 2>/dev/null || printf '\n%s\n' $licence >>android-sdk-license; }"
    as_agent 'grep -q ANDROID_HOME ~/.profile || echo "export ANDROID_HOME=\"\$HOME/Android/Sdk\"" >>~/.profile'
    # Gradle's background process stays 3 hours by default, and idle-off counts it: the VM would stay on as long
    as_agent 'mkdir -p ~/.gradle && { grep -qs "^org.gradle.daemon.idletimeout=" ~/.gradle/gradle.properties ||
        echo org.gradle.daemon.idletimeout=600000 >>~/.gradle/gradle.properties; }'
fi

if wants base; then
    # On the PATH before Vibe goes in: its installer ends with an error when its folder is not there. Debian's .profile adds
    # the folder only when it exists
    as_agent 'mkdir -p ~/dev ~/.local/bin; grep -q "\.local/bin" ~/.profile || echo "PATH=\"\$HOME/.local/bin:\$PATH\"" >>~/.profile'
    # ssh does not pass on that Windows Terminal shows all colours: without this, programs fall back to 256 of them
    as_agent 'grep -q COLORTERM ~/.profile 2>/dev/null || echo "export COLORTERM=truecolor" >>~/.profile'
    as_agent 'command -v vibe' || as_agent 'curl -LsSf https://mistral.ai/vibe/install.sh | bash'
fi

if wants claude; then
    # Google's package adds its apt repo and installs /opt/google/chrome/chrome for screen scripts.
    if ! have google-chrome-stable; then
        chrome_installer=$(mktemp --suffix=.deb /tmp/google-chrome-stable.XXXXXX)
        # set -e would otherwise leave the download behind when need fails
        trap 'rm -f "$chrome_installer"' EXIT
        curl -fsSL -o "$chrome_installer" \
            https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
        need "$chrome_installer"
        rm "$chrome_installer"
        trap - EXIT
    fi
    need chromium chromium-headless-shell fonts-liberation fonts-noto-color-emoji fonts-dejavu-core  # for pictures of screens; DejaVu: screen tests can fail on Liberation Mono
    as_agent 'command -v claude' || as_agent 'curl -fsSL https://claude.ai/install.sh | bash'
    # The switch that lets the RS.AI autopilot run on this computer (addons/vm/unattended.py there)
    mkdir -p /etc/rs-ai
    echo 'made by setup-vm.ps1' >/etc/rs-ai/autopilot-allowed
    as_agent 'command -v claude'
fi

if wants base; then
    # ssh on the PC looks at the port before each connection (wake.cmd), which must not count as an attack
    echo "PerSourcePenaltyExemptList $(ip route show default | awk '{print $3}')" >/etc/ssh/sshd_config.d/rs-vm.conf
    /usr/sbin/sshd -t
    cat >/etc/systemd/system/idle-off.service <<UNIT
[Unit]
Description=Turn the VM off when nothing uses it
[Service]
ExecStart=/usr/local/sbin/idle-off
Restart=on-failure
[Install]
WantedBy=multi-user.target
UNIT
    systemctl enable idle-off  # it works from the next start on, so it cannot turn off a VM that is still being made

    # /tmp is in memory. It holds 4 GB at most (Debian: half the memory at the start) and takes memory only for what is in it
    mkdir -p /etc/systemd/system/tmp.mount.d /etc/systemd/system/systemd-tmpfiles-clean.timer.d /etc/tmpfiles.d
    cat >/etc/systemd/system/tmp.mount.d/rs-vm.conf <<UNIT
[Mount]
Options=mode=1777,strictatime,nosuid,nodev,size=4G,nr_inodes=1m
UNIT
    # Debian's cleaner runs each hour. It removes what nothing read or changed for 24 hours in /dev/shm, which is memory too.
    # /tmp keeps Debian's own rule (10 days), except /tmp/rs-ap: the autopilot's loop owns it, and keeps a folder there that
    # holds unsaved git work (docs/autopilot.md → Temp folders)
    cat >/etc/tmpfiles.d/rs-vm.conf <<'AGES'
e /dev/shm - - - 24h
x /tmp/rs-ap
AGES
    cat >/etc/systemd/system/systemd-tmpfiles-clean.timer.d/rs-vm.conf <<UNIT
[Timer]
OnBootSec=
OnBootSec=15min
OnUnitActiveSec=1h
UNIT
    systemctl daemon-reload
    mount -o remount,size=4G /tmp  # a VM that is on gets the size at once, and keeps what is in /tmp
    systemctl restart systemd-tmpfiles-clean.timer
    as_agent 'command -v vibe'

    echo ready >/var/lib/rs-vm/state
fi
