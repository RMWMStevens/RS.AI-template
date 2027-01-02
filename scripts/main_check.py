"""Says which commit of origin/main of RS.AI this computer may take. `python main_check.py [RS.AI folder]` prints it.

A computer runs what it pulls from main, so before it takes new commits it reads GitHub's activity list of main. Every
entry since the last commit this computer has must be a PR merged by the owner (settings/github-owner.txt), or a push by
the owner that changes only me/ and projects/. Anything else, an answer GitHub does not give and a list with a gap all
mean: take nothing. It reads GitHub with the sign-in git uses for origin, so it needs no `gh`.

The last commit this computer has is where its local main and origin/main meet. So a pull by hand, after a look, is all it
takes to accept what the check refused.

hooks/me-sync.py, addons/vm/update_pc.py, addons/vm/first-steps.sh, scripts/autopilot/autopilot.py and addons/windows-test
use it. It takes no other file of RS.AI: the Windows test task runs it as git holds it.
"""
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

SYNCED = ("me/", "projects/")  # the folders the owner pushes to without a PR, as in hooks/me-sync.py
API = "https://api.github.com/"
TIMEOUT_SECONDS = 30
NEWER_ENTRIES = 200  # how far down the list the commit of this computer's last fetch may be
PAGES = 20  # of 100 entries: a computer further behind than that takes it by hand
GITHUB_URL = re.compile(r"^(?:https://(?:[^/@]+@)?github\.com/|ssh://git@github\.com(?::22)?/|git@github\.com:)"
                        r"(?P<slug>[\w.-]+/[\w.-]+?)(?:\.git)?/?$", re.IGNORECASE)
NO_PROMPT = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_ASKPASS": "", "SSH_ASKPASS": ""}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Refused(Exception):
    """Why nothing new is taken: `problem`, the `fix`, and `passing` when the next check may well succeed."""

    def __init__(self, problem: str, fix: str, passing: bool = False):
        super().__init__(f"{problem}. Fix: {fix}")
        self.problem, self.fix, self.passing = problem, fix, passing


def run_program(args: list, timeout: float, data: bytes = b"", **options) -> subprocess.CompletedProcess:
    """The same call as `run_tree` of scripts/run_tree.py, which hooks/me-sync.py passes instead."""
    return subprocess.run(args, input=data or b"", capture_output=True, timeout=timeout, **options)


def read_page(url: str, token: str) -> tuple:
    """Returns (the entries of one page of the activity list, the URL of the next page or "")."""
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "rs-ai",
                                                   "X-GitHub-Api-Version": "2022-11-28"})
    if token:  # not sent on to another address when GitHub redirects
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as answer:
        entries = json.load(answer)
        following = re.search(r'<([^>]+)>;\s*rel="next"', answer.headers.get("Link") or "")
    return entries, following[1] if following and following[1].startswith(API) else ""


class Checkout:
    def __init__(self, rs: Path, run, page):
        self.rs, self.run, self.page = Path(rs), run or run_program, page or read_page

    def git(self, *args: str, data: bytes = b"") -> subprocess.CompletedProcess:
        try:
            return self.run(["git", "-c", "core.quotePath=false", "-C", str(self.rs), *args], TIMEOUT_SECONDS, data,
                            env=dict(os.environ, **NO_PROMPT), creationflags=NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise Refused(f"`git {args[0]}` did not run ({type(error).__name__})", self.by_hand(), passing=True)

    def out(self, *args: str) -> str:
        done = self.git(*args)
        return done.stdout.decode("utf-8", "replace").strip() if done.returncode == 0 else ""

    def is_ancestor(self, older: str, newer: str) -> bool:
        return self.git("merge-base", "--is-ancestor", older, newer).returncode == 0

    def by_hand(self) -> str:
        return f"`python \"{(self.rs / 'scripts' / 'main_check.py').as_posix()}\"` shows what it finds"

    def take(self, base: str, target: str) -> str:
        """The commands that show what came in, and take it."""
        rs = self.rs.as_posix()
        return (f"look with `git -C \"{rs}\" log --stat {base[:12]}..{target[:12]}`, then take it with "
                f"`git -C \"{rs}\" pull --rebase`")

    def is_folder(self, url: str) -> bool:
        """True when origin is a folder of this computer, which only this computer writes to."""
        if url.lower().startswith("file://"):
            return True
        return "://" not in url and not re.match(r"[^/\\]{2,}:", url) and (self.rs / url).is_dir()

    def owner(self) -> str:
        try:
            owner = (self.rs / "settings" / "github-owner.txt").read_text(encoding="utf-8-sig").strip()
        except (OSError, UnicodeDecodeError):
            owner = ""
        if not owner:
            raise Refused("settings/github-owner.txt names no GitHub account, so no commit can be checked",
                          "write yours there, as GitHub writes it")
        return owner

    def token(self, url: str, slug: str) -> str:
        """The password git would use for origin, or "" without one: a public repo needs none."""
        asked = url if url.lower().startswith("https://") else f"https://github.com/{slug}.git"
        done = self.git("credential", "fill", data=f"url={asked}\n\n".encode("utf-8"))
        lines = done.stdout.decode("utf-8", "replace").splitlines() if done.returncode == 0 else []
        return next((line.partition("=")[2] for line in lines if line.partition("=")[0] == "password"), "")

    def entries(self, slug: str, token: str):
        """The activity list of main, newest first, over its pages."""
        url = f"{API}repos/{slug}/activity?ref=refs/heads/main&per_page=100"
        for _ in range(PAGES):
            try:
                found, url = self.page(url, token)
                if not isinstance(found, list):
                    raise ValueError("no list")
            except urllib.error.HTTPError as error:
                signed = "with git's sign-in" if token else "git gave no sign-in for it"
                raise Refused(f"GitHub answered {error.code} to the activity list of {slug} ({signed})",
                              f"the next check tries again; when it stays, run `git -C \"{self.rs.as_posix()}\" fetch "
                              "origin` in a terminal and sign in", passing=True)
            except (OSError, ValueError) as error:  # URLError is an OSError
                raise Refused(f"GitHub gave no answer ({type(error).__name__}: {error})",
                              "the next check tries again", passing=True)
            yield from found
            if not url:
                return

    def judge(self, entry: dict, owner: str, base: str, target: str) -> None:
        """Raise Refused unless this entry of the activity list may run here."""
        kind, before, after = entry["activity_type"], entry["before"], entry["after"]
        who = (entry.get("actor") or {}).get("login") or "an unknown account"
        commit = f"commit {after[:12]} on main"
        if who.casefold() != owner.casefold():
            raise Refused(f"{commit} was put there by {who}, not by {owner} ({kind})", self.take(base, target))
        if kind not in ("pr_merge", "push"):
            raise Refused(f"{commit} came by `{kind}` of {who}, which is no PR merge and no push", self.take(base, target))
        if not self.is_ancestor(before, after):
            raise Refused(f"{commit}, by {who}, does not build on the commit before it", self.take(base, target))
        if kind == "push":
            done = self.git("diff", "--name-only", "--no-renames", "--ignore-submodules=none", "-z", before, after)
            paths = [path.decode("utf-8", "replace") for path in done.stdout.split(b"\0") if path]
            code = [path for path in paths if not path.startswith(SYNCED) or "/.claude/" in path.lower()]
            if done.returncode != 0 or code:
                raise Refused(f"{commit} was pushed by {who} without a PR and changes {code[0] if code else 'unread files'}",
                              self.take(base, target))

    def newest(self) -> str:
        target = self.out("rev-parse", "--verify", "-q", "refs/remotes/origin/main")
        base = self.out("merge-base", "refs/heads/main", target) or self.out("merge-base", "HEAD", target)
        if not target or not base:
            raise Refused("there is no origin/main that shares a history with this checkout", self.by_hand())
        if base == target:
            return target
        url = self.out("remote", "get-url", "origin")
        github = GITHUB_URL.match(url)
        if not github:
            if self.is_folder(url):
                return target
            raise Refused("origin is not a GitHub repo, so no commit can be checked", self.take(base, target))
        owner, slug = self.owner(), github["slug"]
        tip, started = target, False
        for number, entry in enumerate(self.entries(slug, self.token(url, slug))):
            try:
                if not started:
                    if entry["after"] != target:  # pushed after the last fetch
                        if number >= NEWER_ENTRIES:
                            break
                        continue
                    started = True
                if entry["after"] != tip:
                    break
                self.judge(entry, owner, base, target)
                tip = entry["before"]
            except (KeyError, TypeError, AttributeError) as error:
                raise Refused(f"GitHub's activity list has an entry that cannot be read ({type(error).__name__}: {error})",
                              self.take(base, target), passing=True)
            if self.is_ancestor(tip, base):
                return target
        raise Refused(f"GitHub's activity list does not lead from {base[:12]}, which this computer has, to {target[:12]}",
                      f"the next check tries again, as the list can be late; when it stays, {self.take(base, target)}",
                      passing=True)


def newest_checked(rs: Path, run=None, page=None) -> str:
    """Returns the commit of origin/main, as last fetched, that the checkout `rs` may take, or raises Refused.
    `run` starts a program (run_program's arguments) and `page` reads one page of the activity list (read_page's)."""
    return Checkout(rs, run, page).newest()


def newest_or_last(rs: Path, run=None, page=None) -> str:
    """newest_checked(), or the last commit that passed when nothing new may be taken. For the Windows test task, which
    has no window to report to: hooks/me-sync.py reports why."""
    checkout = Checkout(rs, run, page)
    try:
        return checkout.newest()
    except Refused:
        return checkout.out("merge-base", "refs/heads/main", "refs/remotes/origin/main")


def main(argv: list) -> int:
    rs = Path(argv[0]) if argv else Path(__file__).resolve().parent.parent
    try:
        print(newest_checked(rs))
    except Refused as refused:
        print(refused, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
