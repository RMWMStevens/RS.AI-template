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
and `adb shell am broadcast` while another chat holds it."""
import argparse
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime

LOCK = os.path.join(os.path.expanduser("~"), ".test-phone.lock")
WAIT_LOOK = 10  # seconds between two looks of `take --wait`
WAIT_MAX = 110 * 60  # it gives up before Claude Code's limit of 2 hours for a background command
_autopilot = None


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
    if configured and os.path.isfile(configured):
        return configured
    folder = os.path.dirname(shutil.which("git") or "")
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
        return 0
    if not session or not pid.isdigit():
        print("No chat to name as the holder: CLAUDE_CODE_SESSION_ID and CLAUDE_PID are not set. Run this from a Claude Code "
              "chat (2.1.214 or later) or an RS Autopilot Vibe run. In a Vibe chat or a terminal, use the project's phone script: it takes the lock itself.",
              file=sys.stderr)
        return 1
    if args.command == "release":
        if line is None:
            print("The phone is free: nothing to release.")
        elif is_mine(line, session) or (line and gone(line)):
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
        other = take(session, born, args.what)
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
