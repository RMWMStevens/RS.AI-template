"""Helpers for tests: git without its automatic maintenance, a set of repos built once and copied for each test, a
removal that leaves nothing behind on Windows, a wait for the sync runs a test left running, a loader that runs a
script file as a module, and the hook commands of the settings template, run as Claude Code starts them."""
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import time
from pathlib import Path


def load(name, path):
    """Runs the Python file at `path` as a module called `name` and returns it."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_RS_ROOT = Path(__file__).resolve().parents[2]


def hook_shell() -> "list | None":
    """The prefix that runs a hook command as Claude Code starts it on this platform: `sh -c` on Linux, Git's bash
    `-c` on Windows (a bare `bash` can be WSL's, which Windows finds before PATH). None on Windows without Git's bash."""
    if os.name != "nt":
        return ["sh", "-c"]
    bash = load("phone_lock_for_git_fixture", _RS_ROOT / "scripts" / "phone_lock.py").git_bash()
    return [bash, "-c"] if bash else None


def hook_commands(event: str, script: str) -> list:
    """The commands under `event` of the settings template that name `script` (a file name such as "bell.sh"), with
    {RS} filled in (setup.py fills {CLAUDE_HOME} too; no hook command names it). A python hook's command is just
    "python"; its script sits in `args`."""
    raw = (_RS_ROOT / "settings" / "settings.template.json").read_text(encoding="utf-8")
    groups = json.loads(raw.replace("{RS}", _RS_ROOT.as_posix()))["hooks"][event]
    return [hook["command"] for group in groups for hook in group["hooks"] if script in hook["command"]]


def turn_off_git_maintenance():
    """Git runs `git maintenance run --auto` after most commits, fetches and pushes. Off for this process and the git
    and Python processes it starts, which inherit the environment: a commit in a test took 62 ms instead of 118 ms
    (21 Dec 2026). Adds to a GIT_CONFIG_COUNT that is already set, and a second call changes nothing."""
    count = int(os.environ.get("GIT_CONFIG_COUNT") or 0)
    for n in range(count):
        if os.environ.get(f"GIT_CONFIG_KEY_{n}") == "maintenance.auto":
            os.environ[f"GIT_CONFIG_VALUE_{n}"] = "false"
            return
    os.environ[f"GIT_CONFIG_KEY_{count}"] = "maintenance.auto"
    os.environ[f"GIT_CONFIG_VALUE_{count}"] = "false"
    os.environ["GIT_CONFIG_COUNT"] = str(count + 1)


def remove_tree(path):
    """Removes a folder, also the object files git makes read-only, which make `shutil.DELETE-rmtree(ignore_errors=True)`
    leave the whole folder behind on Windows. A folder that is already gone is fine; any other failure is raised.
    A file that another process holds (Windows error 32) is tried again for 10 seconds: a process that a test just
    saw end can hold its output files a moment longer. Changes the mode of nothing outside the folder, also not through a
    link."""
    def make_writable(func, target, error):
        if isinstance(error, FileNotFoundError):
            return
        opened = False
        # The folder around it first (a removal needs that one's rights on Linux), but never around `path` itself
        for name in ([] if os.fspath(target) == os.fspath(path) else [os.path.dirname(target)]) + [target]:
            if os.path.islink(name) or os.path.isjunction(name):  # chmod would change what it points to
                continue
            mode = stat.S_IMODE(os.lstat(name).st_mode)
            wanted = mode | (stat.S_IRWXU if os.path.isdir(name) else stat.S_IWRITE)
            if wanted != mode:
                os.chmod(name, wanted)
                opened = True
        if func in (os.unlink, os.rmdir):
            func(target)
        elif opened:  # the folder could not be read, so it is still whole
            shutil.rmtree(target, onexc=make_writable)
        else:
            raise error

    deadline = time.monotonic() + 10
    while os.path.lexists(path):
        try:
            shutil.rmtree(path, onexc=make_writable)
        except PermissionError as error:  # only a held file passes by itself; any other refusal is raised at once
            if getattr(error, "winerror", None) != 32 or time.monotonic() > deadline:
                raise
            time.sleep(0.05)


_ME_SYNC = None  # hooks/me-sync.py, loaded on first use: its own lock code, so the two cannot drift apart


def me_sync():
    """Returns hooks/me-sync.py as a module. A caller points its LOCK at the file to lock."""
    global _ME_SYNC
    if _ME_SYNC is None:
        # me-sync.py pops RS_STAGE_ITEM at load; this process keeps its environment as it was.
        stage_item = os.environ.pop("RS_STAGE_ITEM", None)
        try:
            _ME_SYNC = load("me_sync_for_lock_check", Path(__file__).resolve().parents[1] / "me-sync.py")
        finally:
            if stage_item is not None:
                os.environ["RS_STAGE_ITEM"] = stage_item
    return _ME_SYNC


def sync_lock_held(home) -> bool:
    """True when a sync run holds the lock of `home`: hooks/me-sync.py holds it for its whole run. The lock file stays
    after a run, so an absent file means no run ever took it (the exists() check comes first, because `take_lock`
    makes the folder). Uses me-sync.py's own `run_in_progress` with its LOCK pointed at `home`, so a change to the
    lock in me-sync.py cannot make this report "free" while a run is busy."""
    sync = me_sync()
    sync.LOCK = Path(home) / ".rs-ai" / "me-sync.lock"
    return sync.LOCK.exists() and sync.run_in_progress()


def wait_for_sync(home, settle: float = 1.0, budget: float = 70.0) -> None:
    """Waits until no sync run of `home` is running or about to start: the lock must have been free for `settle`
    seconds without interruption, so a run still starting or waiting for the lock (me-sync.py polls it every 0.1 s) is
    seen. Gives up after `budget` seconds, above the 60 s a run waits for the lock. Use before `remove_tree`: a run
    that outlives its test keeps writing into the test's folder (marks in `.rs-ai`, and `take_lock` makes the folders
    again with `mkdir`), which fails the removal with "directory not empty"."""
    deadline = time.monotonic() + budget
    free_since = None
    while time.monotonic() < deadline:
        if sync_lock_held(home):
            free_since = None
        elif free_since is None:
            free_since = time.monotonic()
        elif time.monotonic() - free_since >= settle:
            return
        time.sleep(0.05)


def wait_for_processes(processes, budget: float = 70.0) -> None:
    """Waits for the processes a test left running, before its folder goes: they outlive the test on purpose and keep
    writing into it, which fails the removal with "directory not empty". Gives up after `budget` seconds, above the
    60 s a run waits for the lock or the network; what is still running then is named by the removal that follows."""
    deadline = time.monotonic() + budget
    for process in processes:
        try:
            process.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            break  # still running at the deadline: the removal below says what is in the way


# The files in which git keeps an absolute path that it reads back: remote URLs (`config`), the links between a repo and
# its worktrees (`gitdir`, and the `.git` file of a worktree) and FETCH_HEAD. A reflog line also names the path it was
# cloned from, but only as text. Reading only these files keeps a copy fast: each first read of a new file costs about
# 6 ms on Windows. Not covered: `objects/info/alternates`, which holds a path after `clone --shared` or `--reference`;
# no fixture makes one.
PATH_FILES = ("config", "gitdir", ".git", "FETCH_HEAD")


def copy_repos(template, target):
    """Copies a folder of repos (clones, bare remotes, worktrees) into `target`, and points the absolute paths git reads
    back at the copy. The copy is a set of repos of its own, so a test changes nothing another test sees. Raises when
    one of those files still names the template."""
    template, target = Path(template), Path(target)
    shutil.copytree(template, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.sample"))  # hooks that do nothing
    forms = (str, Path.as_posix, lambda p: str(p).replace("\\", "\\\\"))  # as given, with /, and as .git/config escapes it
    # Git for Windows writes the long form of a path in `gitdir` and a worktree's `.git` file, also when %TEMP% is an
    # 8.3 short path (JANEEX~1), while a remote URL stays as given: swap both spellings.
    spellings = [(template, target), (Path(os.path.realpath(template)), Path(os.path.realpath(target)))]
    swaps = [(form(old).encode("utf-8"), form(new).encode("utf-8")) for old, new in spellings for form in forms]
    template_names = {old.name.lower().encode("utf-8") for old, _ in spellings}
    left = []
    for folder, dirs, files in os.walk(target):
        for skip in ("objects", "logs"):
            if skip in dirs and os.path.isfile(os.path.join(folder, "HEAD")):  # a git folder
                dirs.remove(skip)
        for file_name in set(files) & set(PATH_FILES):
            path = os.path.join(folder, file_name)
            data = Path(path).read_bytes()
            new = data
            for old_bytes, new_bytes in swaps:
                new = new.replace(old_bytes, new_bytes)
            if new != data:
                with open(path, "r+b") as f:  # not "wb": Windows refuses to replace the hidden `.git` file of a worktree
                    f.write(new)
                    f.truncate()
            if any(name in new.lower() for name in template_names):
                left.append(path)
    if left:
        raise RuntimeError(f"copy_repos: a path to the template {template} is still in {left}: add that form of the path to `forms`")
