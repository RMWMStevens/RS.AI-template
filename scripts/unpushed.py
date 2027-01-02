"""Lists the work on this computer that is not on GitHub: per git repo its changed files, commits that no remote has, and stashes.

    python scripts/unpushed.py [folder]

It reads the repos in the folder that holds RS.AI (or in `folder`), at most 5 folders deep, and each repo's worktrees. It
changes nothing and asks GitHub nothing: a commit counts as pushed when this clone saw it on a remote. Files that git ignores,
and files outside a repo, are not listed.
"""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DEPTH = 5
SKIP = {"node_modules", "bin", "obj", ".venv", "__pycache__"}


def repos(root: Path) -> list:
    """Each folder with a `.git` (a folder in a clone, a file in a worktree), also one inside another repo."""
    found = []
    for folder, dirs, files in os.walk(root):
        if ".git" in dirs or ".git" in files:
            found.append(Path(folder))
        depth = len(Path(folder).relative_to(root).parts)
        dirs[:] = [] if depth >= DEPTH else [d for d in dirs if d not in SKIP and d != ".git"]
    return sorted(found)


def lines(repo: Path, *args) -> list:
    done = subprocess.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(repo), *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode:
        raise RuntimeError((done.stderr.strip() or f"git {args[0]} failed").splitlines()[0])
    return done.stdout.splitlines()


def state(repo: Path) -> str:
    try:
        parts = [(len(lines(repo, "status", "--porcelain")), "changed files")]
        if (repo / ".git").is_dir():  # its worktrees share these
            parts.append((len(lines(repo, "log", "--oneline", "--branches", "--not", "--remotes")), "commits not pushed"))
            parts.append((len(lines(repo, "stash", "list")), "stashes"))
        if not lines(repo, "branch", "--show-current"):  # no branch holds what is committed here
            parts.append((len(lines(repo, "log", "--oneline", "HEAD", "--not", "--remotes", "--branches")), "commits on no branch"))
    except RuntimeError as error:
        return f"NOT READ: {error}"
    return ", ".join(f"{count} {what}" for count, what in parts if count)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    root = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent.parent)
    if not root.is_dir():
        sys.exit(f"unpushed.py: no folder {root}")
    found = repos(root)
    with ThreadPoolExecutor(8) as pool:
        states = list(pool.map(state, found))
    for repo, text in zip(found, states):
        if text:
            print(f"{repo.relative_to(root).as_posix()}: {text}")
    unread = sum(1 for text in states if text.startswith("NOT READ"))
    summary = (f"{len(found) - unread} repos and worktrees read in {root}, "
               f"{sum(1 for text in states if text) - unread} with work that is only here.")
    print(summary + (f" {unread} NOT READ, which may hold work too." if unread else ""))
    return 1 if unread else 0


if __name__ == "__main__":
    sys.exit(main())
