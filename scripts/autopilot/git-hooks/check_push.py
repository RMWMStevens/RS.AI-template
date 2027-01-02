"""The check of `pre-push` for the autopilot's stage chats: `check_push.py {remote} {url}`, with git's lines `{local ref} {local
commit} {remote ref} {remote commit}` on stdin. Exit 1 refuses the whole push: one to main, master or a default branch, one
that drops commits of a branch, and a delete, as a delete and a push together are a forced push. git runs it for every
program that pushes, but not for `--no-verify`, `git send-pack`, or a git that gets another `core.hooksPath` (`-c`, the
environment). The guard (../hooks/guard.py) blocks those in the commands of the chat, not inside a program.

It lets everything through once the autopilot let go of the feature (`autopilot.off` in its folder, `RS_STAGE_ITEM`), and a push to a
folder on this PC, as a test suite does with a repo of its own. When it fails, the push stops too.
"""
import os
import subprocess
import sys

NONE = set("0")  # git writes a commit that is not there as zeros


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")


def refusal(lines):
    """Why the push may not go, or None."""
    heads = git("for-each-ref", "--format=%(refname) %(symref)", "refs/remotes/**/HEAD")  # of every remote: one may be a URL
    heads.check_returncode()
    protected = {"main", "master"} | {symref.removeprefix(name.removesuffix("HEAD")) for name, _, symref in
                                      (line.partition(" ") for line in heads.stdout.splitlines()) if symref}
    for line in lines:
        _, local, target, old = line.split()
        name = target.removeprefix("refs/heads/")
        if name in protected:
            return f"a push to {name}: main changes only through a PR"
        if set(local) == NONE:
            return f"a delete of {name} on the remote: with a push after it, that is a forced push. Leave it, and say so"
        if set(old) != NONE and git("merge-base", "--is-ancestor", old, local).returncode:
            return f"a push that drops commits of {target}: never force-push. Run `git fetch`, and merge what is new"
    return None


def main():
    url = sys.argv[2]
    item = os.environ.get("RS_STAGE_ITEM")
    on, off = (item and os.path.exists(os.path.join(item, f"autopilot.{x}")) for x in ("on", "off"))
    let_go = off and not on
    if let_go or os.path.isdir(url.removeprefix("file://")):
        return 0
    lines = [line for line in sys.stdin.read().splitlines() if line.strip()]
    if why := refusal(lines):
        print(f"BLOCKED by the RS Autopilot's pre-push check: {why}.", file=sys.stderr)
        return 1
    if item:
        record_branch(item, lines)
    return 0


def record_branch(item, lines):
    """Writes the pushed branch to the feature's folder: a rebuilt computer finds its PR by it (../saved_queue.py)."""
    for line in lines:
        target = line.split()[2]
        if target.startswith("refs/heads/"):
            try:
                with open(os.path.join(item, "branch"), "w", encoding="utf-8") as f:
                    f.write(target.removeprefix("refs/heads/"))
            except OSError as e:  # the push goes on: only the lookup by branch is lost
                print(f"RS Autopilot: the pushed branch is not recorded: {e}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
