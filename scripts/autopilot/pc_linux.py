"""pc.py for Linux: what the autopilot loop reads and does on this computer (docs/autopilot.md → Memory, Priority). It reads
`/proc`; no package. It has the functions of pc.py that Linux needs, and the process calls that autopilot.py makes itself on
Windows (`created`, `kill_tree`)."""
import ctypes
import os
import signal
import stat
import threading
import time

PROC = "/proc"
TEMP = "/tmp"  # never tempfile.gettempdir(), which names another folder while /tmp is full
SUBREAPER = 36  # PR_SET_CHILD_SUBREAPER of prctl
SAMPLE = 0.05  # seconds between two reads of peak_meter
# Numbers in /proc/{pid}/stat, counted from the state, the first field after the name
STATE, PARENT, START, PAGES = 0, 1, 19, 21


def _read(*parts):
    with open(os.path.join(PROC, *parts), encoding="utf-8", errors="replace") as f:
        return f.read()


def _stat(pid):
    """The fields of /proc/{pid}/stat from the state on, or None when the process is gone. The name before them stands in
    brackets and can hold spaces and brackets itself, so they start after the last one."""
    try:
        return _read(str(pid), "stat").rpartition(")")[2].split()
    except (FileNotFoundError, ProcessLookupError):
        return None


def _processes():
    """{pid: its fields} of every process."""
    return {int(name): fields for name in os.listdir(PROC) if name.isdigit() and (fields := _stat(name))}


def created(pid):
    """When a running process started, as text without `:`, or None when it does not run. It holds the boot id, because the
    time counts from the boot: after a restart another process can have the same pid and time. A process that ended but that
    its parent has not read yet (a zombie) does not run."""
    fields = _stat(int(pid))
    if not fields or fields[STATE] in "ZXx":
        return None
    return f"{fields[START]}-{_boot()}"


def _boot():
    return _read("sys", "kernel", "random", "boot_id").strip()[:8]


def _signal(pid, number):
    try:
        os.kill(pid, number)
    except ProcessLookupError:
        pass


def kill_tree(pid):
    """Ends a process and everything it started, also what has a session of its own. Each process is stopped before its
    children are read, so it cannot start another one meanwhile. As with taskkill, a process whose parent has ended is not
    found. This process stays running until all others got the signal."""
    tree = level = [int(pid)]
    while level:
        for p in level:
            if p != os.getpid():
                _signal(p, signal.SIGSTOP)
        level = [p for p, fields in _processes().items() if int(fields[PARENT]) in level]
        tree = tree + level
    for p in sorted(tree, key=lambda p: p == os.getpid()):
        _signal(p, signal.SIGKILL)


def peak_meter():
    """Returns a function that gives the most memory (RAM) that this process and everything started from now on held at one
    time, also a child's child that lives on: such a process becomes a child of this one. Read every SAMPLE seconds, so a
    shorter peak can be missed. Memory that processes share counts for each of them."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(SUBREAPER, ctypes.c_ulong(1), ctypes.c_ulong(0), ctypes.c_ulong(0), ctypes.c_ulong(0)):
        raise OSError(ctypes.get_errno(), "prctl refused PR_SET_CHILD_SUBREAPER")
    page, me = os.sysconf("SC_PAGE_SIZE"), os.getpid()
    most, failed, ended = 0, None, threading.Event()

    def held():
        processes = _processes()
        children = {}
        for p, fields in processes.items():
            children.setdefault(int(fields[PARENT]), []).append(p)
        tree = [me]
        for p in tree:  # it grows while it is read
            tree += children.get(p, [])
        return sum(int(processes[p][PAGES]) for p in tree if p in processes) * page

    def watch():
        nonlocal most, failed
        try:
            while not ended.is_set():
                most = max(most, held())
                time.sleep(SAMPLE)
        except Exception as e:  # noqa: BLE001  peak() tells it: nobody sees an error in a thread
            failed = e

    thread = threading.Thread(target=watch, daemon=True)
    thread.start()

    def peak():
        ended.set()
        thread.join()
        if failed:
            raise OSError(f"the memory could not be read: {failed!r}")
        return most

    return peak


def lower_priority(pid):
    """Does nothing: Linux shares the processor between sessions, and a process started detached has its own. A lower
    priority counts only inside a session (`man 7 sched`, autogroup), and without root it can never go up again."""


def runs_higher(pid):
    """False: no priority is set here, so `status` has nothing to say about it."""
    return False


def memory():
    """(free RAM, free RAM and swap) in bytes. Linux promises programs more than it has, so its commit numbers say nothing
    about what is left."""
    sizes = _meminfo()
    try:
        return sizes["MemAvailable"], sizes["MemAvailable"] + sizes["SwapFree"]
    except KeyError as e:
        raise OSError(f"{PROC}/meminfo has no {e}") from None


def _meminfo():
    return {name: int(rest.split()[0]) * 1024 for name, _, rest in
            (line.partition(":") for line in _read("meminfo").splitlines()) if rest}


def memory_numbers(folder):
    """What the memory log saves (memory_log.py), sizes in bytes: memory given, used and reserved, what /tmp holds (None
    as `temp_space`) and the free space on the disk of `folder`. `kills`: the programs Linux ended for lack of memory
    since the start `boot` names."""
    sizes, space = _meminfo(), temp_space()
    counts = dict(line.split() for line in _read("vmstat").splitlines())
    disk = os.statvfs(folder)
    try:
        return {"given": sizes["MemTotal"], "used": sizes["MemTotal"] - sizes["MemAvailable"],
                "reserved": sizes["Committed_AS"], "tmp": space[0] if space else None,
                "disk_free": disk.f_bavail * disk.f_frsize, "boot": _boot(), "kills": int(counts["oom_kill"])}
    except KeyError as e:
        raise OSError(f"{PROC} has no {e}") from None


def temp_space(folder=TEMP):
    """(used, total) bytes of `folder`, or None when it is not a file system of its own (its numbers are then those of the
    whole disk, and what is in the folder does not explain them) or has no size limit."""
    if not os.path.ismount(folder):
        return None
    space = os.statvfs(folder)
    if not space.f_blocks:  # in memory, mounted with size=0
        return None
    return (space.f_blocks - space.f_bfree) * space.f_frsize, space.f_blocks * space.f_frsize


def temp_sizes(folder=TEMP):
    """[(name, bytes on it)] of each entry of `folder`. Reads only, follows no link, stays on the folder's file system and
    counts a hard link once. What cannot be read is left out."""
    device, linked, sizes = os.lstat(folder).st_dev, set(), []
    with os.scandir(folder) as found:
        entries = list(found)
    for entry in entries:
        size, paths = 0, [entry.path]
        while paths:
            path = paths.pop()
            try:
                info = os.lstat(path)
                is_folder = stat.S_ISDIR(info.st_mode)
                if info.st_dev != device or info.st_ino in linked:
                    continue
                if info.st_nlink > 1 and not is_folder:
                    linked.add(info.st_ino)
                size += info.st_blocks * 512
                if is_folder:
                    with os.scandir(path) as inside:
                        paths.extend(e.path for e in inside)
            except OSError:
                pass
        sizes.append((entry.name, size))
    return sizes


def idle_seconds():
    """0: there is no desktop here, so the loop never looks for a Firefox to close."""
    return 0


def process_images():
    """The files that each running process of this account has loaded: its program and its libraries. The program alone is not
    enough: a tool that uv installed runs on a Python outside its own folder, and only its libraries are in it."""
    found = set()
    for name in os.listdir(PROC):
        if name.isdigit():
            try:
                lines = _read(name, "maps").splitlines()
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue  # gone, or of another account
            found.update(parts[5] for line in lines if len(parts := line.split(None, 5)) == 6 and parts[5].startswith("/"))
    return sorted(found)
