"""Helpers for tests that build throwaway git repos: git without its automatic maintenance, a set of repos built once
and copied for each test, a removal that leaves nothing behind on Windows, and a loader that runs a script file as a
module."""
import importlib.util
import os
import shutil
import stat
from pathlib import Path


def load(name, path):
    """Runs the Python file at `path` as a module called `name` and returns it."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
    """Removes a folder, also the object files git makes read-only, which make `shutil.rmtree(ignore_errors=True)`
    leave the whole folder behind on Windows. A folder that is already gone is fine; any other failure is raised."""
    def make_writable(func, target, error):
        if isinstance(error, FileNotFoundError):
            return
        os.chmod(target, stat.S_IWRITE)
        func(target)

    if os.path.lexists(path):
        shutil.rmtree(path, onexc=make_writable)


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
