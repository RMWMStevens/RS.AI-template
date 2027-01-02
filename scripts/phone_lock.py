#!/usr/bin/env python3
"""One chat at a time uses the test phone. The lock is the folder `~/.test-phone.lock` with a file `holder`, the one the
phone scripts under projects/ take.

    python phone_lock.py take [--wait] [--what "{what for}"]
    python phone_lock.py release
    python phone_lock.py status

The holder line written here names the chat and its process (CLAUDE_CODE_SESSION_ID, CLAUDE_PID; scripts/vibe_run.py
gives a Vibe run its own two), with the time that process started. It does not start with a number, so those scripts,
which take over a lock that starts with the number of a gone process, leave it alone. `take` refuses a process that is
gone or whose start time cannot be read. A lock is stale only when the process its line names is gone. A phone script
takes the lock itself: release it before you run one. hooks/check-destructive-git.py blocks `adb install`, `adb uninstall`
and `adb shell am broadcast` while another chat holds it.

That lock is per computer. So `take` also locks each connected device, which another computer can reach too: a folder
`/data/local/tmp/rs-phone.lock` on it, with a `holder` that names the computer. Another computer's lock there holds for 3
hours after its last take, by the device's own clock; a second `take` renews it. The lock of this computer is taken over,
as the lock above has decided already. Without adb or a device, only the lock above holds. The phone scripts and the guard
read only that one."""
import argparse
import importlib.util
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime

LOCK = os.path.join(os.path.expanduser("~"), ".test-phone.lock")
DEVICE_LOCKED = "devices"  # a file in LOCK: the devices that the last take locked
OTHER_HOLDS = 3 * 60 * 60  # how long another computer's lock on a device holds: `--wait` gives up sooner
TAKING_OVER = 60  # how long the folder holds that one taker of an expired lock makes
ADB_SECONDS = 30
WAIT_LOOK = 10  # seconds between two looks of `take --wait`
WAIT_MAX = 110 * 60  # it gives up before Claude Code's limit of 2 hours for a background command
_autopilot = None

# The shell script that runs on a device. Before it: ACTION (take, release or status), ME (how this computer's holder line
# starts) and LINE (the holder line to write). It prints one line: `rs-{word} {holder line}`
ON_DEVICE = f"""
L="/data/local/tmp/rs-phone.lock"
write() {{ printf '%s\\n' "$LINE" > "$L/holder"; }}
mine() {{ case "$(cat "$L/holder" 2>/dev/null)" in "$ME"*) return 0;; esac; return 1; }}
older() {{ t=$(stat -c %Y "$1/holder" 2>/dev/null || stat -c %Y "$1" 2>/dev/null) && [ $(($(date +%s) - t)) -ge "$2" ]; }}
say() {{ echo "rs-$1 $(cat "$L/holder" 2>/dev/null)"; }}
case $ACTION in
take)
  if mkdir "$L" 2>/dev/null; then write && say new
  elif [ ! -d "$L" ]; then say failed
  elif mine; then write && say renewed
  elif older "$L" {OTHER_HOLDS}; then
    # One taker at a time: of several, one would else write over the other
    older "$L.take" {TAKING_OVER} && rmdir "$L.take"
    if mkdir "$L.take" 2>/dev/null; then
      if older "$L" {OTHER_HOLDS}; then write && say new; else say held; fi
      rmdir "$L.take"
    else say held; fi
  else say held; fi;;
release)
  if [ ! -d "$L" ]; then say free
  elif mine; then rm -f "$L/holder"; rmdir "$L" && say released
  else say held; fi;;
status)
  if [ ! -d "$L" ]; then say free
  elif older "$L" {OTHER_HOLDS}; then say expired
  else say held; fi;;
esac
"""


def holder(lock=None):
    """The holder line, "" for a lock with no readable line, None when the phone is free."""
    lock = lock or LOCK
    try:
        with open(os.path.join(lock, "holder"), encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return "" if os.path.isdir(lock) else None


def is_mine(line, session):
    return bool(session) and re.search(rf"\bchat {re.escape(session)}(?![\w-])", line or "") is not None


def autopilot():
    """autopilot.py, for its process tokens (`pid:start time`): Windows reuses process ids, so a pid alone may name another
    process later. Loaded only when a holder or a process is looked at."""
    global _autopilot
    if not _autopilot:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "autopilot", "autopilot.py")
        spec = importlib.util.spec_from_file_location("autopilot_for_phone_lock", path)
        _autopilot = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_autopilot)
    return _autopilot


def git_bash():
    """Git's own bash, never the `bash.exe` of WSL that Windows has on PATH; None when not found."""
    configured = os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")
    if configured:
        return configured if os.path.isfile(configured) else None
    git = shutil.which("git")
    folder = os.path.dirname(os.path.realpath(git)) if git else ""
    while folder and os.path.dirname(folder) != folder:
        folder = os.path.dirname(folder)
        path = os.path.join(folder, "bin", "bash.exe")
        if os.path.isfile(os.path.join(folder, "git-bash.exe")) and os.path.isfile(path):
            return path
    return None


def msys_alive(pid):
    """True when Git Bash still knows the pid, as `$$` in a .sh script gives it, or when that cannot be asked. Only Windows
    has such pids of its own."""
    if os.name != "nt":
        return False
    bash = git_bash()
    if not bash:
        return True
    pid = int(pid)
    try:
        checked = subprocess.run([bash, "-c", f"echo $$; kill -0 {pid}"], capture_output=True, text=True, timeout=20)
        # A new probe can reuse the holder's pid; kill -0 then checks the probe itself.
        return checked.returncode == 0 and int(checked.stdout.splitlines()[0]) != pid
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return True


def gone(line):
    """True only when the process the line names is gone. A line that names none keeps the phone."""
    if m := re.match(r"chat \S+ pid (\d+(?::[\w-]+)?) ", line):
        return not autopilot().pid_alive(m[1])
    if m := re.match(r"(\d+) ", line):  # a phone script: a Windows pid (.mjs) or a Git Bash one (.sh)
        return not autopilot().pid_alive(m[1]) and not msys_alive(int(m[1]))
    return False


def remove_stale(line):
    """Removes a stale lock. It is renamed aside first, so of two takers only one removes it, and a lock that someone
    else took meanwhile is put back."""
    aside = f"{LOCK}.stale.{os.getpid()}"
    try:
        os.rename(LOCK, aside)
    except OSError:
        return False
    if holder(aside) != line:
        os.rename(aside, LOCK)
        return False
    shutil.rmtree(aside, ignore_errors=True)
    return True


def take(session, token, what=""):
    """Takes the lock with the chat's process token. Returns None, or the holder line of the chat that keeps it."""
    while True:
        line = holder()
        if line is None:
            try:
                os.mkdir(LOCK)  # fails when another took it just now
            except FileExistsError:
                continue
            with open(os.path.join(LOCK, "holder"), "w", encoding="utf-8", newline="\n") as f:
                f.write(f"chat {session} pid {token} in {os.getcwd().replace(os.sep, '/')} since "
                        f"{datetime.now().astimezone().isoformat(timespec='seconds')}{': ' + what if what else ''}\n")
            return None
        if is_mine(line, session):
            return None
        if line and gone(line) and remove_stale(line):
            continue
        return line or f"a lock with no holder line (when nothing uses the phone, remove {LOCK} by hand)"


def adb_path():
    """adb, or "" when there is none. RS_PHONE_ADB names another one, or none when empty: tests set it."""
    named = os.environ.get("RS_PHONE_ADB")
    path = shutil.which("adb") if named is None else named
    return path if path and os.path.isfile(path) else ""


def adb(*args, script=""):
    """(exit code, output) of an adb call, with `script` on its input; the exit code is None when it did not run or end."""
    # A server that adb starts keeps its temp folder and working folder in use, and outlives the chat
    env = {k: v for k, v in os.environ.items() if k != "TMPDIR"}
    # The server inherits the pipes on Windows, and a read would wait for its end: so `start-server` gets none
    quiet = args == ("start-server",)
    try:
        r = subprocess.run([adb_path(), *args], input=None if quiet else script.encode(), timeout=ADB_SECONDS, env=env,
                           cwd=os.path.expanduser("~"), stdin=subprocess.DEVNULL if quiet else None,
                           stdout=subprocess.DEVNULL if quiet else subprocess.PIPE,
                           stderr=subprocess.DEVNULL if quiet else subprocess.STDOUT)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, str(e)
    return r.returncode, (r.stdout or b"").decode("utf-8", "replace")


def devices():
    """(the serials of the connected devices, why there are none)."""
    if not adb_path():
        return [], "no adb on PATH"
    adb("start-server")
    code, out = adb("devices")
    if code != 0:
        return [], f"`adb devices` failed: {' '.join(out.split())[:200]}"
    found = [line.split("\t")[0] for line in out.splitlines() if line.endswith("\tdevice")]
    return found, "" if found else "no device is connected"


def on_device(serial, action, line=""):
    """Runs ON_DEVICE on the device `serial`. Returns (word, holder line): the word is "" when the device did not answer."""
    values = {"ACTION": action, "ME": f"computer {socket.gethostname()} ", "LINE": line}
    script = "".join(f"{name}={shlex.quote(value)}\n" for name, value in values.items()) + ON_DEVICE
    code, out = adb("-s", serial, "shell", "sh", script=script)
    if code is not None and (m := re.search(r"^rs-(\w+) ?(.*?)\r?$", out, re.MULTILINE)):
        return m[1], m[2].strip()
    return "", ""


def take_devices(session, what, had):
    """Locks each connected device. Returns None, or the holder line of the computer that keeps one: then what this take
    locked is given back. `had`: the chat had the phone before, so it keeps what it locked then."""
    serials, why = devices()
    if why:
        print(f"Only this computer's lock: {why}. Another computer can use a device at the same time.")
    line = (f"computer {socket.gethostname()} chat {session} since {datetime.now().astimezone().isoformat(timespec='seconds')}"
            f"{': ' + ' '.join(what.split()) if what else ''}")
    back, locked = [], []
    for serial in serials:
        word, holds = on_device(serial, "take", line)
        if word == "held":
            for other in back:
                on_device(other, "release")
            return f"{holds or 'a lock with no holder line'} (on device {serial})"
        if word in ("new", "renewed"):
            locked.append(serial)
            if word == "new" or not had:
                back.append(serial)
        else:
            print(f"Device {serial} was not locked: it did not answer as expected. Another computer can use it at the same time.")
    with open(os.path.join(LOCK, DEVICE_LOCKED), "w", encoding="utf-8") as f:
        f.write("".join(f"{serial}\n" for serial in locked))
    return None


def release_devices():
    """Frees what this computer locked on the connected devices, and says when a lock on a device that is away expires."""
    serials, _ = devices()
    answered = [serial for serial in serials if on_device(serial, "release")[0]]
    try:
        with open(os.path.join(LOCK, DEVICE_LOCKED), encoding="utf-8") as f:
            away = [serial for serial in f.read().splitlines() if serial not in answered]
            until = datetime.fromtimestamp(os.fstat(f.fileno()).st_mtime + OTHER_HOLDS)
    except OSError:
        return
    for serial in away:
        print(f"Device {serial} is away: its lock stays, and expires at {until:%H:%M} for another computer.")


def device_status():
    serials, why = devices()
    if why:
        print(f"Only this computer's lock: {why}.")
    words = {"free": "free", "held": "held by: {}", "expired": "free, an expired lock of: {}", "": "did not answer"}
    for serial in serials:
        word, line = on_device(serial, "status")
        print(f"Device {serial}: {words.get(word, 'did not answer').format(line or 'a lock with no holder line')}")


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("take", "release", "status"))
    parser.add_argument("--wait", action="store_true", help="take: wait until the phone is free")
    parser.add_argument("--what", default="", help="take: what the phone is used for")
    args = parser.parse_args(argv)
    session, pid = os.environ.get("CLAUDE_CODE_SESSION_ID", ""), os.environ.get("CLAUDE_PID", "")
    line = holder()
    if args.command == "status":
        if line is None:
            print("The phone is free.")
        else:
            print(f"The phone is held by: {line or 'a lock with no holder line'}"
                  + (" (that process is gone: `take` takes it over)" if line and gone(line) else ""))
        device_status()
        return 0
    if not session or not pid.isdigit():
        print("No chat to name as the holder: CLAUDE_CODE_SESSION_ID and CLAUDE_PID are not set. Run this from a Claude Code "
              "chat (2.1.214 or later) or an RS Autopilot Vibe run. In a Vibe chat or a terminal, use the project's phone script: it takes the lock itself.",
              file=sys.stderr)
        return 1
    if args.command == "release":
        if line is None:
            release_devices()  # one that was away at the last release
            print("The phone is free: nothing to release.")
        elif is_mine(line, session) or (line and gone(line)):
            release_devices()  # first: once the lock below is free, another chat here may take the devices
            shutil.rmtree(LOCK)
            print("Released the phone.")
        else:
            print(f"Not released, the phone is held by: {line or 'a lock with no holder line'}", file=sys.stderr)
            return 1
        return 0
    born = autopilot().proc_token(int(pid))
    if born == str(int(pid)):
        print(f"NOT taken: process {pid} is not running or its creation time cannot be read. "
              "Run this from the chat that uses the phone.", file=sys.stderr)
        return 1
    started, told = time.monotonic(), None
    while True:
        had = is_mine(holder(), session)
        other = take(session, born, args.what)
        if other is None and (other := take_devices(session, args.what, had)) and not had:
            shutil.rmtree(LOCK)
        if other is None:
            print("Took the phone. Release it when you are done: python phone_lock.py release")
            return 0
        if not args.wait or time.monotonic() - started > WAIT_MAX:
            print(f"NOT taken: the phone is held by: {other}"
                  + ("" if args.wait else "\nWait for it with `take --wait`, run_in_background true."), file=sys.stderr)
            return 1
        if other != told:
            print(f"Waiting for the phone, held by: {other}", flush=True)
            told = other
        time.sleep(WAIT_LOOK)


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    sys.stderr.reconfigure(errors="replace")
    sys.exit(main(sys.argv[1:]))
