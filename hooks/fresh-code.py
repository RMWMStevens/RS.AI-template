"""Bring the repos a chat reads up to date at its messages, before the model reads anything.

A `UserPromptSubmit` hook in Claude Code and a `pre_agent` hook in Vibe (setup.py adds both). It checks at a chat's first
message, then at the first message 10 minutes after the last check, or 2 minutes after one that could not fetch. The repos:
every git clone in the folder that holds RS.AI, and the repo the chat is in. It fetches origin and fast-forwards a checkout
that is on its default branch with no changed tracked files, no commits of its own and no merge or rebase in progress.
RS.AI itself it leaves to me-sync.py, which it starts and waits for.

A check also sees to it that your own clones next to RS.AI are trusted (setup.py `trust_own_repo` says which). When one
lacks trust it starts `setup.py --trust-clones`, which asks GitHub and may outlive the hook: no message waits for it.

It prints only what the chat must know: a repo that moved, one that is behind and was not updated, code that may be old,
a clone the last such run trusted, and a setup.py that has to run. It waits at most BUDGET seconds for the network. A fetch that takes longer is left
running, so a slow line still gets there and the next check uses it. Git never asks for a sign-in.

It does nothing in a stage chat of the autopilot (RS_STAGE_ITEM) or in a Vibe builder run (RS_VIBE_BUILDER): the loop
updates their repos.
"""
import json
import os
import sys
import time
from pathlib import Path

RS = Path(__file__).resolve().parent.parent
STATE = Path.home() / ".rs-ai" / "fresh-code.json"
EVERY = 600  # seconds from a check of a chat to its next one
RETRY = 120  # the same after a failed fetch, for the chat and for that repo in every chat
BUDGET = 5  # seconds the hook waits in all
FETCH_WAIT = 4  # of those, for the fetches: the rest is for the local git calls
LOCAL_LIMIT = 60  # a fast-forward is never ended halfway by the budget
FORGET = 14 * 86400  # a chat with no check for this long is forgotten


def load(name: str, path: Path):
    import importlib.util  # only when a check is due
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_state() -> dict:
    """Returns what the last checks left. A file that is missing or cannot be read starts over: every check is then due."""
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
        if isinstance(state.get("chats"), dict) and isinstance(state.get("repos"), dict):
            return state
    except (OSError, ValueError, AttributeError):
        pass
    return {"chats": {}, "repos": {}}


def key_of(folder: Path) -> str:
    return os.path.normcase(os.path.realpath(folder))


def repos_of(cwd) -> dict:
    """Returns {key: folder} of the clones next to RS.AI, and of the repo that holds `cwd`."""
    repos = {key_of(child): child for child in sorted(RS.parent.iterdir()) if (child / ".git").is_dir()}
    if isinstance(cwd, str) and cwd:
        for folder in (Path(cwd), *Path(cwd).parents):
            if (folder / ".git").exists():
                repos.setdefault(key_of(folder), folder)
                break
    return repos


class Repo:
    """One repo of a check, with the git calls it takes. `me_sync` is hooks/me-sync.py as a module."""

    def __init__(self, me_sync, folder: Path):
        self.me_sync, self.folder, self.shown = me_sync, folder, folder.as_posix()

    def git(self, *args: str):
        return self.me_sync.run_tree()(["git", "-C", str(self.folder), *args], LOCAL_LIMIT, env=self.me_sync.GIT_ENV,
                                       creationflags=self.me_sync.NO_WINDOW)

    def out(self, *args: str) -> str:
        """Returns the output of a git call, or "" when it failed."""
        done = self.git(*args)
        return done.stdout.decode("utf-8", "replace").strip() if done.returncode == 0 else ""

    def has_origin(self) -> bool:
        config = self.folder / ".git" / "config"
        if config.is_file():  # no git call: most repos are clones
            return '[remote "origin"]' in config.read_text(encoding="utf-8", errors="replace")
        return bool(self.out("config", "--get", "remote.origin.url"))

    def common(self) -> str:
        """The key of the git folder a checkout shares with its worktrees. One fetch serves them all, and two at once
        can fail on the same ref."""
        git_dir = self.folder / ".git"
        return key_of(git_dir if git_dir.is_dir() else self.folder / self.out("rev-parse", "--git-common-dir"))

    def start_fetch(self):
        """Starts `git fetch` and returns its process, which may outlive this hook."""
        import subprocess
        quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     env=self.me_sync.GIT_ENV)
        if os.name == "nt":
            quiet["creationflags"] = self.me_sync.NO_WINDOW
        else:
            quiet["start_new_session"] = True  # without a terminal ssh cannot ask for a passphrase
        return subprocess.Popen(["git", "-C", str(self.folder), "-c", "http.lowSpeedLimit=1000",
                                 "-c", "http.lowSpeedTime=30", "fetch", "-q", "origin"], **quiet)

    def default_branch(self) -> str:
        head = self.out("symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD").removeprefix("origin/")
        if head:
            return head
        return next((name for name in ("main", "master")
                     if self.out("rev-parse", "--verify", "-q", f"refs/remotes/origin/{name}")), "")

    def behind(self, default: str) -> int:
        return int(self.out("rev-list", "--count", f"HEAD..refs/remotes/origin/{default}") or 0)

    def branch(self) -> str:
        return self.out("symbolic-ref", "--short", "-q", "HEAD")

    def moved_line(self, old: str, default: str) -> str:
        return (f"Fresh code: {self.shown} moved from {old[:8]} to {self.out('rev-parse', 'HEAD')[:8]} "
                f"(origin/{default}). Read again what you read there before.")

    def behind_line(self, count: int, default: str, reason: str) -> str:
        branch = self.branch()
        return (f"Fresh code: {self.shown} is {count} commit{'' if count == 1 else 's'} behind origin/{default}, "
                f"{'on branch ' + branch if branch else 'on no branch'}, and was not updated: {reason}. "
                "Its code may be old.")

    def why_not(self, default: str) -> str:
        """Returns why this checkout may not move, or ""."""
        git_dir = Path(self.out("rev-parse", "--absolute-git-dir"))
        for name, operation in self.me_sync.OPERATIONS:
            if (git_dir / name).exists():
                return f"{operation} is in progress"
        branch = self.branch()
        if branch != default:
            return f"it is not on {default}"
        if self.out("--no-optional-locks", "status", "--porcelain", "--untracked-files=no"):
            return "it has changed files"
        if self.out("rev-list", "--count", f"refs/remotes/origin/{default}..HEAD") != "0":
            return f"it has commits that are not on origin/{default}"
        return ""

    def update(self) -> tuple:
        """Fast-forwards the checkout when it may move. Returns (moved line or "", behind line or "")."""
        default = self.default_branch()
        count = self.behind(default) if default else 0
        if not count:
            return "", ""
        if reason := self.why_not(default):
            return "", self.behind_line(count, default, reason)
        old = self.out("rev-parse", "HEAD")
        done = self.git("merge", "-q", "--ff-only", "--no-autostash", "--no-overwrite-ignore",
                        f"refs/remotes/origin/{default}")
        if done.returncode != 0:
            error = [line.strip() for line in done.stderr.decode("utf-8", "replace").splitlines() if line.strip()]
            return "", self.behind_line(count, default, f"git said \"{error[0] if error else done.returncode}\"")
        return self.moved_line(old, default), ""


def rs_seen(repo: Repo) -> list:
    """[HEAD of RS.AI, the time of the last pull of its sync]: what a chat knows of RS.AI."""
    pulled = marked(repo.me_sync.PULLED)
    return [repo.out("rev-parse", "HEAD"), pulled]


def rs_lines(repo: Repo, chat: dict, seen: list, failed: bool, running: bool) -> tuple:
    """(moved line or "", behind line or "") of RS.AI. `seen` is what the chat knew of it: a sync run that outlives a
    check moves it afterwards, and the next check says so. A commit of this PC's own sync alone is no news."""
    me_sync = repo.me_sync
    head, pulled = rs_seen(repo)
    moved = repo.moved_line(seen[0], "main") if pulled != seen[1] and head != seen[0] else ""
    # A sync run moves HEAD before it writes the mark: while one may be between the two, the chat keeps what it knew.
    settled = moved or not (me_sync.run_in_progress() or marked(me_sync.PULLED) != pulled)
    chat["rs"] = [head, pulled] if settled else seen
    count = repo.behind("main")
    if not count:
        return moved, ""
    if repo.branch() != "main":
        reason = "it is not on main"
    elif running:
        reason = "its sync is still running"
    elif failed:
        reason = "its sync could not fetch"
    else:
        reason = me_sync.last_status().rstrip(".") or "its sync did not take them"
    return moved, repo.behind_line(count, "main", reason)


def marked(path: Path) -> float:
    """Returns the time me-sync.py wrote into its mark file, or 0."""
    try:
        return float(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0


def wait(process, deadline: float):
    """Returns the exit code, or None when the process still runs at the deadline."""
    import subprocess
    try:
        return process.wait(timeout=max(0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        return None


def trust_lines(me_sync, now: float) -> list:
    """Returns what the last trust run has to say, and starts one when a clone next to RS.AI lacks trust."""
    if not (RS / "settings" / "github-owner.txt").is_file():
        return []  # no account, so no repo is ever trusted
    try:
        setup = load("rs_setup", RS / "setup.py")
        if not setup.github_owner():
            return []
        lines, due = setup.trust_due(now)
        if due:
            start_trust(me_sync)
    except Exception as error:  # the rest of the check still has to reach the chat
        return [f"Trust: could not check the trust of your clones ({type(error).__name__}: {error}). Fix: run "
                f"`python \"{(RS / 'setup.py').as_posix()}\"`. Tell the user."]
    return lines


def start_trust(me_sync):
    """Starts setup.py's trust run and returns its process, which may outlive this hook."""
    import subprocess
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=Path.home())
    if os.name == "nt":
        quiet["creationflags"] = me_sync.NO_WINDOW
    else:
        quiet["start_new_session"] = True
    return subprocess.Popen([sys.executable, "-I", str(RS / "setup.py"), "--trust-clones"], **quiet)


def check(me_sync, state: dict, chat: dict, cwd, now: float) -> list:
    """Fetches and updates the repos, and returns the lines for the chat. Changes `state` and `chat`."""
    started = time.monotonic()
    me_sync.run_tree()  # loaded before anything moves, as me-sync.py and sync-rules.py are: an update replaces them
    sync_rules = load("sync_rules", RS / "hooks" / "sync-rules.py")
    repos = {key: repo for key, repo in ((key, Repo(me_sync, folder)) for key, folder in repos_of(cwd).items())
             if repo.has_origin()}
    groups = {key: repo.common() for key, repo in repos.items()}  # a worktree shares its clone's fetch
    rs_key, rs_group = key_of(RS), key_of(RS / ".git")
    if me_sync.OFF_SWITCH.is_file():  # a copy of RS.AI that must not sync by itself
        repos = {key: repo for key, repo in repos.items() if groups[key] != rs_group}
    seen = chat.get("rs") or (rs_seen(repos[rs_key]) if rs_key in repos else None)
    moved, behind, stale = [], {}, set()
    fetches, wall = {}, time.time()
    for key, repo in repos.items():
        group = groups[key]
        entry = state["repos"].get(group, {})
        if group in fetches:
            continue
        if now - entry.get("failed", 0) < RETRY:
            stale.add(group)
        elif chat.get("retry") and group != rs_group and now - entry.get("fetched", 0) < EVERY:
            continue  # a retry for another repo leaves alone what was fetched fine; RS.AI's sync also sends notes out
        elif group == rs_group:
            wall = time.time()
            fetches[group] = me_sync.start_run()
        else:
            fetches[group] = repo.start_fetch()
    codes = {group: wait(process, started + FETCH_WAIT) for group, process in fetches.items()}
    for group, code in codes.items():
        entry = state["repos"].setdefault(group, {})
        if marked(me_sync.FETCHED) >= wall if group == rs_group else code == 0:
            entry["fetched"] = now
            entry.pop("failed", None)
        else:
            entry["failed"] = now
            stale.add(group)
    for key, repo in repos.items():
        group = groups[key]
        if time.monotonic() > started + BUDGET:  # not checked: said, never silently left
            stale.add(group)
            continue
        try:
            if key == rs_key:
                line, problem = rs_lines(repo, chat, seen, group in stale, group in codes and codes[group] is None)
            else:
                line, problem = repo.update()
        except (OSError, ValueError, me_sync.subprocess.SubprocessError) as error:
            line, problem = "", f"Fresh code: could not check {repo.shown}: {error}. Its code may be old."
        if line:
            moved.append(line)
        behind[key] = problem
    said = chat.setdefault("said", {})
    lines = moved
    for key, problem in behind.items():
        if problem and said.get(key) != problem:
            lines.append(problem)
        said[key] = problem
    old = ", ".join(f"{repo.shown} (last good fetch: {when(state, groups[key])})"
                    for key, repo in repos.items() if groups[key] in stale)
    if old and said.get("stale") != old:
        lines.append(f"Fresh code: no fetch from origin just now, so the code may be old in {old}.")
    said["stale"] = old
    lines += trust_lines(me_sync, now)
    if sync_rules.setup_needed():
        lines.append(sync_rules.setup_line("setup.py"))
    chat["retry"] = bool(stale)
    chat["next"] = now + (RETRY if stale else EVERY)
    return lines


def when(state: dict, key: str) -> str:
    fetched = state["repos"].get(key, {}).get("fetched")
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(fetched)) if fetched else "none yet"


def run(data: dict, now: float) -> str:
    """Returns the lines for a message of a chat: "" when nothing is due or there is nothing to say."""
    session = str(data.get("session_id") or "")
    state = load_state()
    chat = state["chats"].get(session)
    if chat and now < chat.get("next", 0):
        return ""
    chat = chat or {}
    me_sync = load("me_sync", RS / "hooks" / "me-sync.py")
    lines = check(me_sync, state, chat, data.get("cwd"), now)
    state["chats"] = {name: other for name, other in state["chats"].items() if now - other.get("next", 0) < FORGET}
    state["chats"][session] = chat
    STATE.parent.mkdir(parents=True, exist_ok=True)
    me_sync.write_whole(STATE, json.dumps(state))
    return "\n".join(lines)


def main() -> None:
    if os.environ.get("RS_STAGE_ITEM") or os.environ.get("RS_VIBE_BUILDER"):
        return
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    data = {}
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
        if data.get("agent_id"):  # a subagent works from its brief, in the files its chat gave it
            return
        text = run(data, time.time())
    except Exception as error:  # the message goes through, with what the chat must know
        text = (f"Fresh code: the check failed ({type(error).__name__}: {error}), so the code may be old. Fix: pull by "
                f"hand, and run `python \"{Path(__file__).resolve().as_posix()}\"` with `{{}}` on stdin to see it "
                "fail. Tell the user.")
    if not text:
        return
    if isinstance(data, dict) and data.get("hook_event_name") == "pre_agent":
        print(json.dumps({"hook_specific_output": {"additional_context": text}}))
    else:
        print(text)


if __name__ == "__main__":
    main()
