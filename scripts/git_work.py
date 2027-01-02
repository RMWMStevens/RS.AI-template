"""Whether the git work of a repo is saved, asked before a folder with that repo is removed (scripts/chat_cleanup.py,
scripts/autopilot/item_temp.py). Loaded by path, like run_tree.py. It only reads, and it runs no hook, file watcher or
filter that the repo's own config names."""
import importlib.util
import os

GIT_LIMIT = 60  # seconds for one git command

_spec = importlib.util.spec_from_file_location("run_tree", os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_tree.py"))
_run_tree = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_run_tree)


def walk(folder, skip=None):
    """(path, its entries) of `folder` and of each folder in it, at any depth, through no link or junction, and not into one
    named `skip`. Raises OSError for a folder it cannot list."""
    todo = [folder]
    while todo:
        path = todo.pop()
        with os.scandir(path) as listing:
            entries = list(listing)
        yield path, entries
        todo.extend(e.path for e in entries if e.name != skip and e.is_dir(follow_symlinks=False) and not e.is_junction())


def is_bare(path, entries):
    """True when the folder `path`, with the `entries` by name, looks like a git folder by itself. `refs` is not asked for: a
    repo that lost it still holds its commits, and git then cannot tell, which keeps it."""
    return os.path.basename(path) != ".git" and "HEAD" in entries and "objects" in entries and entries["objects"].is_dir()


def outcome(*args):
    """(exit code, stdout, stderr) of a git command. No `GIT_` variable of the caller points it elsewhere."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return _run_tree.outcome(["git", "--no-optional-locks", "-c", "safe.directory=*", "-c", "core.fsmonitor=false",
                              "-c", f"core.hooksPath={os.devnull}", *args], GIT_LIMIT, env=env)


def git(*args):
    """The output of a git command, or OSError when it fails."""
    code, out, err = outcome(*args)
    if code:
        raise OSError(" ".join(err.split()) or f"git ended with exit code {code}")
    return out


def unsaved(path, revs, bare=False):
    """What of the repo at `path` is saved nowhere: "uncommitted changes" (also new files), "commits that are on no
    remote" or "". `revs`: the commits that must be on a remote, as `git rev-list` takes them. `bare`: `path` is a git
    folder by itself. Raises OSError when git cannot tell."""
    at = [f"--git-dir={path}"] if bare else ["-C", path]
    # A broken `.git`: git goes up to the repo around it and would answer for that one
    if not bare and not os.path.samefile(git(*at, "rev-parse", "--show-toplevel"), path):
        raise OSError("git reads another folder for it")
    for line in git(*at, "config", "--includes", "--show-scope", "--name-only", "--list").splitlines():
        scope, _, key = line.partition("\t")
        if scope in ("local", "worktree") and key.startswith("filter."):
            raise OSError("its config names a filter, which `git status` would run")
    if not bare and git(*at, "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=dirty"):
        return "uncommitted changes"
    return "commits that are on no remote" if git(*at, "rev-list", "--max-count=1", *revs) else ""
