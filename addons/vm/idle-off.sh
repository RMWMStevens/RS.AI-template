#!/bin/bash
# Turns the VM off after 10 minutes in which nothing used it, so it holds no memory of the PC. A service of the VM runs it as root
# (guest-setup.sh); a connection from the PC turns the VM on again (wake.cmd). `/usr/local/sbin/idle-off check` prints what uses
# it now.
MINUTES=10

in_use() {
    local found
    # A terminal window or a chat on the PC
    [ -n "$(ss -Htn state established 'sport = :22')" ] && { echo 'a connection from the PC'; return; }
    # Anything that the user runs: the autopilot's loop, an agent, a build. Not what stays behind by itself: the user's systemd
    # and the server of adb
    found=$(ps -u agent -o comm= | grep -vxE 'systemd|\(sd-pam\)|dbus-daemon|adb' | sort -u | paste -sd ' ')
    [ -n "$found" ] && { echo "programs: $found"; return; }
    # Updates of Debian
    found=$(ps -u root -o args=)  # first the list, then the search: else the search finds itself
    found=$(grep -oE 'unattended-upgrade( |$)|apt-get|dpkg|apt\.systemd\.daily' <<<"$found" | sort -u | paste -sd ' ')
    [ -n "$found" ] && { echo "updates: $found"; return; }
    return 1
}

if [ "${1:-}" = check ]; then in_use || echo 'nothing'; exit; fi
# Windows finds the VM on the network only after the VM sent something: without this, the first connection is slow.
# The PC does not answer it
for _ in {1..10}; do  # more than once: the network can come up later than this
    ping -c 1 -W 1 "$(ip route show default | awk '{print $3}')" >/dev/null 2>&1
    sleep 1
done
idle=0
while sleep 30; do  # it counts its own rounds: the clock jumps when the PC slept
    if in_use >/dev/null; then idle=0; else idle=$((idle + 1)); fi
    if [ $idle -ge $((MINUTES * 2)) ]; then
        echo "nothing used the VM for $MINUTES minutes: turning it off"
        exec systemctl poweroff
    fi
done
