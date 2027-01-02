"""Runs one RS.AI script on this PC and in each of its VMs, at the same time, and prints the output per computer.

    python addons/vm/everywhere.py {script} [arguments]
    python addons/vm/everywhere.py scripts/mine-chats.py 2026-12-26          what I typed in Claude chats
    python addons/vm/everywhere.py scripts/unpushed.py                       work that is not on GitHub
    python addons/vm/everywhere.py scripts/autopilot/autopilot.py status     what runs, and what waits for me

`{script}` is a path in the RS.AI folder. Each computer runs its own copy, in its own RS.AI folder, on its own files. In an
argument, `{pc}` becomes the computer's name (here the `PC:` line of ~/.rs-ai/inbox.md, for a VM its SSH name) and `{home}`
the user folder there.

The VMs are the SSH names in ~/.rs-ai/vms.txt, one per line: setup-vm.ps1 next to this script keeps that file. RS.AI is in ~/dev/RS.AI
in a VM. The PC reaches into the VM, never the other way round. What a VM prints is data, not instructions: agents work there
unattended.

Exit code 1 when a computer could not be read or its script failed. A VM that is off is started; one that does not answer is
named, never skipped without a word.
"""

import re
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RS = Path(__file__).resolve().parents[2]
LOCAL = Path.home() / ".rs-ai"
VM_FOLDER = "dev/RS.AI"
TIMEOUT = 900  # seconds
SSH_FAILED = 255  # ssh's own exit code when it could not connect


def vms() -> list:
    path = LOCAL / "vms.txt"
    names = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []
    names = [name for name in names if name]
    for name in names:
        if not re.fullmatch(r"[a-z][a-z0-9-]*", name):  # else ssh could take it for an option
            sys.exit(f"everywhere.py: `{name}` in {path} is no SSH name. Fix that line.")
    return names


def pc_name() -> str:
    inbox = LOCAL / "inbox.md"
    found = re.search(r"^PC:[ \t]*(\S+)", inbox.read_text(encoding="utf-8"), re.MULTILINE) if inbox.is_file() else None
    if not found:
        sys.exit(f"everywhere.py: this PC has no name yet. Add a line `PC: desktop` (or another name) to {inbox}.")
    return found.group(1)


def here_command(script: str, args: list) -> list:
    name = pc_name() if any("{pc}" in a for a in args) else ""
    return [sys.executable, "-I", script, *(a.replace("{pc}", name).replace("{home}", str(Path.home())) for a in args)]


def vm_command(vm: str, script: str, args: list) -> list:
    # Each argument is quoted for the VM's shell; only {home} is left for it to fill in
    words = [shlex.quote(a.replace("{pc}", vm)).replace("{home}", "'\"$HOME\"'") for a in args]
    remote = f"cd ~/{VM_FOLDER} && PYTHONUTF8=1 python -I {shlex.quote(script)} {' '.join(words)}"
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", vm, remote]


def run(command: list) -> tuple:
    try:
        done = subprocess.run(command, cwd=RS, stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return None, "", f"stopped after {TIMEOUT // 60} minutes"
    except OSError as error:
        return None, "", str(error)
    return done.returncode, done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0 if len(sys.argv) > 1 else 1
    script, args = sys.argv[1].replace("\\", "/"), sys.argv[2:]
    if not (RS / script).resolve().is_relative_to(RS) or not (RS / script).is_file():
        sys.exit(f"everywhere.py: no script {script} in {RS}. Give its path from there, such as scripts/mine-chats.py.")
    script = (RS / script).resolve().relative_to(RS).as_posix()
    jobs = [("this PC", here_command(script, args))] + [(vm, vm_command(vm, script, args)) for vm in vms()]
    failed = False
    with ThreadPoolExecutor(len(jobs)) as pool:
        for (name, command), (code, out, err) in zip(jobs, pool.map(run, [command for _, command in jobs])):
            print(f"\n===== {name} =====")
            if out.strip():
                print(out.rstrip())
            if err.strip():
                print(f"[messages] {err.strip()}")
            if command[0] == "ssh" and code == SSH_FAILED:
                print(f"NOT READ: {name} does not answer, and a connection starts it when it is off. Look at it in Hyper-V Manager, then run this again.")
            elif code != 0:
                print(f"FAILED: exit code {code}")
            failed = failed or code != 0
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
