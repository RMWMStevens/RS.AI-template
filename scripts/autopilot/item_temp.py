"""A temp folder of its own for each feature the autopilot works, on Linux (docs/autopilot.md → Temp folders). /tmp is in
memory there, so what a stage leaves behind costs memory until something removes it.

`sweep` deletes, so it is strict: only real folders of this user directly in the root, never through a link, not one that a
process uses, that holds a mount or that holds git work which may exist nowhere else (after a merge or drop of the feature,
test and review copies are no such work). When it cannot look, it raises and removes nothing.

`blocker` answers the delete check (hooks/check-deletes.py) about a temp path that a chat wants to delete."""
import contextlib
import hashlib
import importlib.util
import os
import re
import shutil
import stat

ROOT = "/tmp/rs-ap"
PROC = "/proc"
NAME_MAX = 40  # a Unix socket path may be 108 bytes at most, and tools make sockets in the temp folder
OVER = ("merged", "done", "closed", "dropped")  # the stages of a merged or dropped feature (autopilot_body.py)
NOTE = ".chat."  # in a feature's folder, `.chat.{account}.{session id}`: an empty file for each chat that started with it

_spec = importlib.util.spec_from_file_location(
    "git_work", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "git_work.py"))
_repo_git = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_repo_git)


def name(key):
    """The folder name of a feature. A long key is cut, with a part of its hash so two long keys never share a folder."""
    if len(key) <= NAME_MAX:
        return key
    return f"{key[:NAME_MAX - 9]}-{hashlib.sha1(key.encode()).hexdigest()[:8]}"


def root(home):
    """Where the folders of the autopilot with this home folder are. Another home than the account's own, as tests have,
    keeps them inside itself: its state does not know the features of the real one, so it would remove their folders."""
    import pwd

    own = os.path.join(pwd.getpwuid(os.getuid()).pw_dir, ".rs-autopilot")
    return ROOT if os.path.realpath(home) == os.path.realpath(own) else os.path.join(home, "tmp")


def _check_own(folder):
    info = os.lstat(folder)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise OSError(f"{folder} is no folder of this user (a link, a file or another user's): remove or rename it")


def make(top, key):
    """Makes the feature's folder with mode 700 when it is not there, and returns it."""
    folder = os.path.join(top, name(key))
    for path in (top, folder):
        os.makedirs(path, mode=0o700, exist_ok=True)
        _check_own(path)
        os.chmod(path, 0o700)
    return folder


@contextlib.contextmanager
def locked(top):
    """Held by the loop from its look at the chats to its last removal, and by a chat's start while it makes its folder
    and notes itself: a chat that starts meanwhile waits, then gets a folder that stays."""
    import fcntl

    os.makedirs(top, mode=0o700, exist_ok=True)
    handle = os.open(top, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        os.close(handle)


def record(folder, session, account):
    """Notes in the feature's folder that the chat with this session id, on this account, uses it. Such a chat does not
    show in its process that it does, and the state names only the feature's last chat. The note is a new empty file
    whose name says both, so nothing is written through a link."""
    if re.fullmatch(r"[0-9a-fA-F-]{8,64}", session or "") and re.fullmatch(r"[\w-]{0,40}", account):
        with contextlib.suppress(FileExistsError):
            os.close(os.open(os.path.join(folder, f"{NOTE}{account}.{session}"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))


def chats(folder):
    """{(session id, account)} of the chats that `record` noted in this folder, read from the names alone. Empty for a
    link or no folder."""
    if os.path.islink(folder) or not os.path.isdir(folder):
        return set()
    return {(session, account) for account, _, session in
            (entry[len(NOTE):].partition(".") for entry in os.listdir(folder) if entry.startswith(NOTE))}


def _paths(pid):
    """Each path that a process has: its TMPDIR, working folder, program, open files and mapped files."""
    base = os.path.join(PROC, pid)
    with open(os.path.join(base, "environ"), "rb") as f:
        for entry in f.read().split(b"\0"):
            if entry.startswith(b"TMPDIR="):
                yield os.path.realpath(os.fsdecode(entry[7:]))
    for link in ("cwd", "exe"):
        yield os.readlink(os.path.join(base, link))
    for fd in os.listdir(os.path.join(base, "fd")):
        try:
            yield os.readlink(os.path.join(base, "fd", fd))
        except FileNotFoundError:
            pass
    with open(os.path.join(base, "maps"), encoding="utf-8", errors="surrogateescape") as f:
        for line in f:
            if len(parts := line.rstrip("\n").split(None, 5)) == 6:
                yield parts[5]


def paths_in_use():
    """Each path that a process of this user has. A process that cannot be read is one of the system's own
    (`systemd --user`, `sshd-session`), which use no temp folder."""
    for pid in os.listdir(PROC):
        if not pid.isdigit():
            continue
        try:
            if os.stat(os.path.join(PROC, pid)).st_uid != os.getuid():
                continue
            yield from _paths(pid)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue  # ended meanwhile, or not readable


def used(top):
    """The names of the folders in `top` that a process of this user has a path in."""
    prefix = os.path.realpath(top) + os.sep
    return {path[len(prefix):].split(os.sep)[0] for path in paths_in_use() if path.startswith(prefix)}


def mounts():
    """Where file systems are mounted. /proc/self/mounts writes a space as `\\040`."""
    with open(os.path.join(PROC, "self", "mounts"), encoding="utf-8", errors="surrogateescape") as f:
        return [line.split()[1].replace("\\040", " ") for line in f]


def open_up(folder):
    """Gives this user every right on `folder`, a real folder of this user, and on each real folder in it, so it can be
    removed (here and by scripts/chat_cleanup.py). A test or a tool can leave read-only folders behind. Changes nothing
    through a link or a junction."""
    os.chmod(folder, stat.S_IMODE(os.lstat(folder).st_mode) | stat.S_IRWXU)
    for _, entries in _repo_git.walk(folder):  # lists a folder only after its rights are back
        for entry in entries:
            if entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                os.chmod(entry.path, stat.S_IMODE(entry.stat(follow_symlinks=False).st_mode) | stat.S_IRWXU)


def _remove(folder):
    try:
        shutil.rmtree(folder)
    except PermissionError:
        open_up(folder)
        shutil.rmtree(folder)


def _repos(folder, skip=None):
    """(path, bare) of each git repo in `folder`, at any depth: a folder with a `.git`, or one that is a git folder itself
    (`bare`), also one inside a `.git`, such as a submodule's. Follows no link, and looks in no folder named `skip`. Raises
    OSError for a folder it cannot list."""
    for path, listing in _repo_git.walk(folder, skip):
        entries = {e.name: e for e in listing}
        if ".git" in entries:
            yield path, False
        elif _repo_git.is_bare(path, entries):
            yield path, True


def _unsaved(folder, path, bare):
    """What of the repo at `path` is lost when `folder` goes, or "". Raises OSError when git cannot tell."""
    revs = ["--all", "--not", "--remotes"]
    if not bare:
        common = os.path.join(path, _repo_git.git("-C", path, "rev-parse", "--git-common-dir"))
        if not os.path.realpath(common).startswith(folder + os.sep):
            # A worktree of a repo elsewhere: the branches stay there, only a commit that HEAD alone holds is lost
            revs = ["HEAD", "--not", "--remotes", "--branches", "--tags"]
    return _repo_git.unsaved(path, revs, bare)


def _text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def _only_copy(folder, path, bare):
    """True when the repo at `path` is only a test or review copy in `folder`, the temp folder of a merged or dropped
    feature: its whole git folder is in it and no remote of it lies outside it. Also a broken one: when git cannot read
    its config, each `url =` line in it counts. Raises OSError when git does not run or a file cannot be read."""
    gitdir = path
    if not bare:
        gitdir = os.path.join(path, ".git")
        if not os.path.isdir(gitdir):  # a worktree or a submodule: the file names its git folder
            gitdir = os.path.join(path, _text(gitdir).removeprefix("gitdir:").strip())
    common = gitdir
    with contextlib.suppress(FileNotFoundError, NotADirectoryError):  # only a worktree has this file
        common = os.path.join(gitdir, _text(os.path.join(gitdir, "commondir")).strip())
    folder, gitdir, common = (os.path.realpath(p) for p in (folder, gitdir, common))
    if not (_within(gitdir, folder) and _within(common, folder)):
        return False
    config = os.path.join(common, "config")
    try:
        text = _text(config)  # first: a config that cannot be read raises, and the folder stays
    except FileNotFoundError:
        text = ""
    urls = _remote_urls(file=config)
    if urls is None:
        if re.search(r"(?mi)^[ \t]*\[include", text):  # an included file may name a remote
            raise OSError("git cannot read its config, which includes another file")
        urls = [url.strip().strip('"') for url in
                re.findall(r"(?mi)^[ \t]*(?:\[[^\]\n]*\][ \t]*)?(?:push)?url[ \t]*=(.*)$", text)]
    return not _outside(urls, path, [folder])


def git_work(folder, over=False):
    """Why `folder` stays for the git work in it, or "" when none of it would be lost. A commit that a remote-tracking ref
    holds is saved: a remote inside `folder` is a repo of its own here, which has no remote itself. `over`: the feature of
    the folder is merged or dropped, so the test and review copies in it hold no work to keep (`_only_copy`)."""
    try:
        for path, bare in _repos(folder):
            name = os.path.relpath(path, folder)
            try:
                lost = "" if over and _only_copy(folder, path, bare) else _unsaved(folder, path, bare)
            except (OSError, ValueError) as e:
                return f"cannot tell whether the git work in {name} is saved elsewhere: {e}"
            if lost:
                return f"git work in {name} is nowhere else: {lost}"
    except OSError as e:
        return f"cannot tell whether it holds git work that is nowhere else: {e}"
    return ""


def _within(path, folder):
    return path == folder or path.startswith(folder + os.sep)


def _sockets():
    """The path of each Unix socket that a program holds: its open files name only a number."""
    with open(os.path.join(PROC, "net", "unix"), encoding="utf-8", errors="surrogateescape") as f:
        for line in f:
            if len(parts := line.rstrip("\n").split(None, 7)) == 8:
                yield parts[7]


def _git_folders(path, roots):
    """(folder, bare) of each git repo around `path`, up to its temp folder, and in it. Not those below a `pytest-of-{user}`
    folder: tests made them. Raises OSError for a folder it cannot list."""
    import pwd

    tests = f"pytest-of-{pwd.getpwuid(os.getuid()).pw_name}"
    above = os.path.dirname(path)
    while any(_within(above, root) for root in roots):
        if tests not in above.split(os.sep):
            with os.scandir(above) as listing:
                entries = {e.name: e for e in listing}
            if ".git" in entries:
                yield above, False
            elif _repo_git.is_bare(above, entries):
                yield above, True
        above = os.path.dirname(above)
    if tests not in path.split(os.sep) and os.path.isdir(path):
        yield from _repos(path, tests)


def _remote_urls(*git, file=None):
    """The URLs of the remotes in the config of the repo that the options `git` name, or in the config file `file`. None
    when git cannot read it. Exit code 1 alone means "no remote"; with a message it raises OSError: git did not start or
    end in time, or a config file, such as an included one, may not be opened."""
    source = ("--file", file) if file else ()
    code, out, err = _repo_git.outcome(*git, "config", *source, "--includes", "--get-regexp", r"^remote\..*url$")
    if code == 1 and err:
        raise OSError(" ".join(err.split()))
    if code not in (0, 1):
        return None
    return [line.partition(" ")[2] for line in out.splitlines()]


def _outside(urls, base, roots):
    """True when one of the remote `urls` lies outside the folders `roots`. A relative one counts from `base`."""
    for url in urls:
        if url.startswith("file://"):
            url = url.removeprefix("file://")
        elif re.match(r"[^/]*:", url):  # `https://...`, `ssh://...` or `host:path`
            return True
        folder = os.path.realpath(os.path.join(base, os.path.expanduser(url)))
        if not any(_within(folder, root) for root in roots):
            return True
    return False


def _git_blocker(path, roots, over=None):
    """Why the git work around or in `path` keeps it, or None. Only copies of real repos count: a remote outside the temp
    folders, or a worktree whose repo is outside them. Such a worktree never goes with `rm`. `over`: the temp folder of a
    merged or dropped feature that holds `path`, whose test and review copies (`_only_copy`) do not count."""
    for folder, bare in _git_folders(path, roots):
        try:
            if over and _only_copy(over, folder, bare):
                continue
            gitdir = folder if bare else os.path.join(folder, ".git")
            if not os.path.isdir(gitdir):  # a worktree or a submodule: the file names its git folder
                with open(gitdir, encoding="utf-8") as f:
                    gitdir = os.path.join(folder, f.read().removeprefix("gitdir:").strip())
            common = os.path.realpath(_repo_git.git(f"--git-dir={gitdir}", "rev-parse", "--path-format=absolute",
                                                    "--git-common-dir"))
            elsewhere = not any(_within(common, root) for root in roots)
            goes = _within(folder, path)  # the whole repo, not only a part of it
            if elsewhere and goes:
                return f"takes the worktree {folder} of the repo {common} with it. Use `git worktree remove` for it"
            if not elsewhere:
                urls = _remote_urls(f"--git-dir={common}")
                if urls is None:
                    raise OSError("git cannot read its config")
            if elsewhere or _outside(urls, folder, roots):
                if lost := _unsaved(path if goes else folder, folder, bare):
                    return f"holds or lies in the git repo {folder}, which has {lost}"
        except (OSError, ValueError) as e:
            return f"holds or lies in the git repo {folder}, and it cannot be told whether its work is saved: {e}"
    return None


def blocker(paths, roots, over=()):
    """(path, why) for the first of `paths` that a chat may not delete, else None. Each is a full path below one of `roots`,
    the temp folders. `over`: the temp folders of merged or dropped features (`_git_blocker`). Raises OSError when it
    cannot look."""
    next(_paths("self"))  # a /proc that cannot be read shows no program in use
    busy = [*paths_in_use(), *_sockets()]
    mounted = mounts()
    for path in paths:
        if os.path.realpath(path) != path:
            return path, "is a link, or goes through one"
        if any(_within(mount, path) or _within(path, mount)
               and any(mount != root and _within(mount, root) for root in roots) for mount in mounted):
            return path, "has a file system mounted in it, or lies in one"
        if any(_within(one, path) for one in busy):
            return path, "is in use by a running program, or something in it is"
        if why := _git_blocker(path, roots, next((folder for folder in over if _within(path, folder)), None)):
            return path, why
    return None


def sweep(top, keep, over=()):
    """Removes each folder of this user directly in `top` whose name is not in `keep`, that no process uses and that holds
    no git work which may exist nowhere else. `over`: the names of the folders of merged or dropped features, whose test
    and review copies are no such work. Returns (the names removed, {name: why another stays that no process
    uses}). Raises OSError when it cannot look, before it removes."""
    try:
        _check_own(top)
    except FileNotFoundError:
        return [], {}
    with os.scandir(top) as entries:
        names = sorted(e.name for e in entries if e.name not in keep and e.is_dir(follow_symlinks=False)
                       and e.stat(follow_symlinks=False).st_uid == os.getuid())
    if not names:
        return [], {}
    busy, mounted = used(top), mounts()
    removed, kept = [], {}
    for child in names:
        if child in busy:
            continue
        folder = os.path.join(os.path.realpath(top), child)
        if any(_within(path, folder) for path in mounted):
            kept[child] = "a file system is mounted in it"
        elif why := git_work(folder, child in over):
            kept[child] = why
        else:
            try:
                _remove(folder)
                removed.append(child)
            except OSError as e:
                kept[child] = f"it could not be removed: {e}"
    return removed, kept
