"""Copies the autopilot's pictures (mockups, screenshots) from each VM to this PC and opens them in File Explorer.

    python addons/vm/vm_pictures.py [--days 14] [--no-open]

They come from ~/.rs-autopilot/items in the VM, one folder per feature, and go to `( local )/VM pictures/{vm}/{feature}/` next to
RS.AI. Pictures in the notes (projects/) are here already, through GitHub. Only picture files are taken, at most 20 MB each, and a
file name from the VM can never lead outside that folder. A picture that is here stays here when it is gone in the VM.
"""

import argparse
import importlib.util
import io
import re
import subprocess
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
KINDS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
LIMIT = 20 * 1024 ** 2  # bytes of one picture


def everywhere():
    spec = importlib.util.spec_from_file_location("everywhere", HERE / "everywhere.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def target(folder: Path, name: str):
    """The place of a picture here, or None for a file that is no picture. Each part of the name is made safe for Windows."""
    parts = [re.sub(r"[^\w. -]", "_", part).strip(". ") for part in name.split("/")]
    parts = [part for part in parts if part]
    if not parts or Path(parts[-1]).suffix.lower() not in KINDS:
        return None
    path = folder.joinpath(*parts)
    return path if path.resolve().is_relative_to(folder.resolve()) else None


def save(data: bytes, folder: Path) -> int:
    """Writes the new and changed pictures of a tar file. Returns how many."""
    count = 0
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        for member in tar:
            path = target(folder, member.name) if member.isreg() and member.size <= LIMIT else None
            if path is None:
                continue
            picture = tar.extractfile(member).read()
            if path.is_file() and path.read_bytes() == picture:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(picture)
            count += 1
    return count


def fetch(vm: str, days: int) -> bytes:
    names = " -o ".join(f"-iname '*{kind}'" for kind in sorted(KINDS))
    remote = (f"cd ~/.rs-autopilot/items 2>/dev/null || exit 3; find . -type f -mtime -{days} -size -{LIMIT}c \\( {names} \\) -print0 "
              "| { tar -cf - --null -T -; [ $? -le 1 ]; }")  # 1: a file changed while tar read it, as a new screenshot can
    done = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", vm, remote], stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=600)
    if done.returncode == 3:
        return b""  # the autopilot never ran there
    if done.returncode:
        raise RuntimeError(done.stderr.decode("utf-8", "replace").strip() or f"exit code {done.returncode}")
    return done.stdout


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--days", type=int, default=14, help="only pictures changed in the last n days (default 14)")
    parser.add_argument("--no-open", action="store_true", help="do not open File Explorer")
    args = parser.parse_args()
    vms = everywhere().vms()
    if not vms:
        sys.exit("vm_pictures.py: no VM in ~/.rs-ai/vms.txt. addons/vm/setup-vm.ps1 adds one.")
    root = HERE.parents[2] / "( local )" / "VM pictures"  # next to the RS.AI folder
    failed = False
    for vm in vms:
        folder = root / vm
        try:
            data = fetch(vm, args.days)
            new = save(data, folder) if data else 0
        except (RuntimeError, OSError, tarfile.TarError, subprocess.TimeoutExpired) as error:
            print(f"NOT READ: {vm}: {error}. A connection starts the VM when it is off: look at it in Hyper-V Manager.")
            failed = True
            continue
        print(f"{vm}: {new} new pictures in {folder}" if folder.is_dir() else f"{vm}: no pictures yet")
        if folder.is_dir() and not args.no_open:
            subprocess.run(["explorer.exe", str(folder)])  # its exit code says nothing
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
