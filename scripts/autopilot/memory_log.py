"""The memory numbers of a computer over time (docs/autopilot.md → Memory): on Linux the loop adds a line to
~/.rs-autopilot/memory.csv every 5 minutes, and at once when Linux ended a program. Run as a script, it prints what those
lines say:

    python scripts/autopilot/memory_log.py [--since yyyy-mm-dd]

It imports nothing of RS.AI, so `addons/vm/everywhere.py` can run it with `python -I`."""
import argparse
import os
import sys
from datetime import date

FILE = "memory.csv"
# `_mb`: MB of 2**20 bytes. `ended`: programs Linux ended for lack of memory since the line before
FIELDS = ("time", "given_mb", "used_mb", "reserved_mb", "tmp_mb", "disk_free_mb", "chats", "ended")
HEADER = ",".join(FIELDS) + "\n"
MAX_BYTES = 1_000_000  # about 2 months of lines; then the older half goes, so the SSD gets one large write a month


def row(time, numbers, chats, ended):
    """One line. `numbers`: pc_linux.memory_numbers(). `chats` is None when they could not be counted, and /tmp can be
    None."""
    def mb(size):
        return "" if size is None else str(size // 2**20)

    return ",".join((time, *(mb(numbers[key]) for key in ("given", "used", "reserved", "tmp", "disk_free")),
                     "" if chats is None else str(chats), str(ended))) + "\n"


def add(disk, path, line):
    """`disk`: autopilot's Disk."""
    text = disk.read(path)
    if not text:
        disk.write(path, HEADER + line)
    elif len(text) + len(line) > MAX_BYTES:
        lines = text.splitlines(keepends=True)[1:]
        disk.write(path, HEADER + "".join(lines[len(lines) // 2:]) + line)
    else:
        disk.append(path, line)


def samples(text):
    """The lines of the file as {field: number or None, "time": text}. A line cut off by a crash is left out."""
    found = []
    for line in text.splitlines()[1:]:
        values = line.split(",")
        if len(values) == len(FIELDS) and all(v == "" or v.isdigit() for v in values[1:]):
            found.append({"time": values[0], **{k: int(v) if v else None for k, v in zip(FIELDS[1:], values[1:])}})
    return found


def summary(found):
    out = [f"{len(found)} lines, {found[0]['time']} to {found[-1]['time']}, saved while the autopilot loop ran: one each "
           "5 minutes, and one at once when Linux ended a program.",
           f"{'':12}{'median':>8}{'95%':>8}{'highest':>8}"]

    def values(field):
        return sorted(s[field] for s in found if s[field] is not None)

    for field, name in (("given_mb", "given GB"), ("used_mb", "used GB"), ("reserved_mb", "reserved GB"), ("tmp_mb", "/tmp GB")):
        if sizes := values(field):
            picks = (sizes[len(sizes) // 2], sizes[int(len(sizes) * 0.95)], sizes[-1])
            out.append(f"{name:12}" + "".join(f"{n / 1024:8.1f}" for n in picks))
    if free := values("disk_free_mb"):
        out.append(f"Least free disk: {free[0] / 1024:.1f} GB")
    if chats := values("chats"):
        out.append(f"Most chats and runs open: {chats[-1]}")
    out.append(f"Programs Linux ended for lack of memory: {sum(values('ended'))}")
    for s in [s for s in found if s["ended"]]:  # each time, with what the computer had then
        out.append(f"  {s['time']}: {s['ended']} ended, given {(s['given_mb'] or 0) / 1024:.1f} GB, "
                   f"used {(s['used_mb'] or 0) / 1024:.1f} GB")
    return "\n".join(out)


def main(argv=None):
    parser = argparse.ArgumentParser(description="What the memory lines of this computer say.")
    parser.add_argument("--since", type=date.fromisoformat, help="only the lines from this day on (yyyy-mm-dd, local time)")
    day = parser.parse_args(argv).since
    since = day.isoformat() if day else ""
    home = os.environ.get("RS_AUTOPILOT_HOME") or os.path.join(os.path.expanduser("~"), ".rs-autopilot")
    path = os.path.join(home, FILE)
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            found = [s for s in samples(f.read()) if s["time"] >= since]  # both start with yyyy-mm-dd
    except FileNotFoundError:
        found = []
    print(summary(found) if found else f"No memory lines in {path}{f' since {since}' if since else ''}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
