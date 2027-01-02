"""Removes old background chats of Claude Code, whose scratch folders it never clears itself. The autopilot's loop starts
this once a day, detached, and each hour with a short age while disk space is low (docs/autopilot.md, Clean-up of old
chats).

    python chat_cleanup.py [--folder <autopilot folder>] [--hours <idle hours>] [--dry-run]

A chat goes with `claude rm`, which keeps its conversation (`claude --resume` finds it) and refuses a worktree with work
in it. The result is in `<folder>/chat-cleanup.json`, and the loop tells each of its problems once.
"""
import argparse
import contextlib
import glob
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ABOUT = __doc__  # for --help: an add-on's docstring replaces __doc__
RESULT = "chat-cleanup.json"  # {"at", "removed", "kept": {chat id: why}, "problems": {key: text}}
ENDED = ("done", "stopped", "failed")  # the states of a chat that does no work any more
DAYS = 3  # how long nothing in a chat's folder has changed before it goes
CHAT_ID = re.compile(r"[0-9a-f]{8}")
NOT_REMOVED = "claude rm did not remove it"
LINKED = "its folder is a link"  # what it leads to is not this chat's to change or remove
# Tried on 27 Dec 2026: `claude rm` exits 1 on a folder without state.json ("couldn't remove ...")
CUT_OFF = "a removal of it was cut off, and `claude rm` cannot finish it: delete"
RM_LIMIT = 600  # seconds for one `claude rm`: it deletes the chat's scratch files too


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run = load("run_tree").outcome
git_work = load("git_work")
item_temp = load("autopilot/item_temp")


def autopilot_folder():
    return os.environ.get("RS_AUTOPILOT_HOME") or os.path.join(os.path.expanduser("~"), ".rs-autopilot")


def claude_folders():
    """The config folders of Claude Code on this PC whose old chats are removed."""
    return [os.path.join(os.path.expanduser("~"), ".claude")]


def log(text):
    """A line for the autopilot's log, which the loop points this output at."""
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} chat clean-up: {text}", flush=True)


def autopilot_text(folder):
    """The autopilot's state.json as text: it names the chat of each item that is not finished. None when it cannot be
    read: then no chat may go."""
    for attempt in range(5):  # the loop replaces the file, and Windows refuses a read meanwhile
        try:
            text = Path(folder, "state.json").read_text(encoding="utf-8")
            json.loads(text)
            return text
        except FileNotFoundError:
            return ""  # no autopilot ran here yet
        except (OSError, ValueError):
            time.sleep(0.2)
    return None


def look(folder):
    """(time of the newest change, the git repos) in a chat's folder, each repo as (path, bare): a folder with a `.git`, or
    one that is a git folder by itself (`bare`). Links are not followed."""
    newest, repos = 0, []
    for path, entries in git_work.walk(str(folder)):
        if git_work.is_bare(path, {e.name: e for e in entries}):
            repos.append((path, True))
        for e in entries:
            if e.name == ".git":
                repos.append((path, False))
            if not (e.is_symlink() or e.is_junction() or e.is_dir()):
                newest = max(newest, e.stat().st_mtime)
    return newest, repos


def dead_link(repo, chat):
    """True when `repo/.git` is an empty file, or a file that names a git folder which is gone and lay in the chat's own
    folder: what a test or a cache left, with no repo behind it."""
    link = os.path.join(repo, ".git")
    try:
        if not os.path.isfile(link):
            return False
        text = Path(link).read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return False
    if not text:
        return True
    if not text.startswith("gitdir:"):
        return False
    target = os.path.realpath(os.path.join(repo, text.removeprefix("gitdir:").strip()))
    inside = os.path.normcase(os.path.realpath(chat)) + os.sep
    return os.path.normcase(target).startswith(inside) and not os.path.exists(target)


def unsaved(repo, chat, bare=False):
    """Why the git work in `repo` may exist nowhere else, or "". Test data is: a repo below a `pytest-of-{user}` folder of
    the chat, one with no `origin` or with one inside the chat's own folder, and a dead link (`dead_link`)."""
    if any(part.startswith("pytest-of-") for part in os.path.relpath(repo, chat).split(os.sep)):
        return ""
    at = [f"--git-dir={repo}"] if bare else ["-C", repo]
    _, origin, err = git_work.outcome(*at, "config", "--get", "remote.origin.url")
    if err:
        return "" if not bare and dead_link(repo, chat) else f"git config failed in {repo}: {err[:200]}"
    if not origin:
        return ""
    if os.path.normcase(os.path.abspath(origin)).startswith(os.path.normcase(os.path.abspath(chat)) + os.sep):
        return ""
    if bare:
        revs = ["--all"]
    else:
        # In a worktree of another repo these would name that repo's branches and stash, which stay. The glob gives no error
        # in a repo without a stash
        own = [] if os.path.isfile(os.path.join(repo, ".git")) else ["--branches", "--glob=refs/stas[h]"]
        revs = ["HEAD", *own]
    try:
        lost = git_work.unsaved(repo, [*revs, "--not", "--remotes"], bare)
    except OSError as e:
        return f"git could not tell what is saved in {repo}: {str(e)[:200]}"
    return f"{lost} in {repo}" if lost else ""


def is_link(chat):
    return os.path.islink(chat) or os.path.isjunction(chat)


def why_kept(chat, now, in_use, pins, age):
    """Why the chat in folder `chat` stays, or "" when it may go. None: it has not ended, or something in it changed less
    than `age` seconds ago."""
    if is_link(chat):
        return LINKED
    file = chat / "state.json"
    try:
        if ended := file.exists():
            if json.loads(file.read_text(encoding="utf-8")).get("state") not in ENDED:
                return None
            if now - file.stat().st_mtime < age:
                return None
        newest, repos = look(chat)
    except (OSError, ValueError, AttributeError) as e:
        return f"its folder could not be read: {e}"
    if now - newest < age:
        return None
    if chat.name in pins:
        return "it is pinned"
    if chat.name in in_use:
        return "an RS Autopilot item that is not finished names it"
    if why := next((why for path, bare in repos if (why := unsaved(path, chat, bare))), ""):
        return why
    return "" if ended else f"{CUT_OFF} {chat}"


def remove(claude, home, chat):
    """Runs `claude rm` for the chat, on the account of the config folder `home`. Returns "" or why it failed."""
    if is_link(chat):  # again: the git checks since `why_kept` began can take minutes
        return LINKED
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
    if os.path.basename(home) != ".claude":
        env["CLAUDE_CONFIG_DIR"] = home
    # A test may take a folder's write right away, and `claude rm` cannot empty such a folder
    with contextlib.suppress(OSError):  # what stays closed, `claude rm` then names
        item_temp.open_up(str(chat))
    # At normal priority, as in autopilot_body.py's run_claude: a Claude daemon it starts also runs my own background chats
    code, out, err = run([claude, "rm", chat.name], RM_LIMIT, env=env,
                         flags=subprocess.NORMAL_PRIORITY_CLASS if os.name == "nt" else 0)
    if code == 0 and not chat.exists():
        return ""
    # The start of the text: a refusal ends with the command that throws the work away
    return f"{NOT_REMOVED}: {' '.join((err or out or 'no output').split())[:300]}"


def clean(folder, dry_run=False, hours=DAYS * 24):
    """One run over every account. Returns the result it saved (a dry run saves none)."""
    result = {"at": f"{datetime.now():%Y-%m-%d %H:%M}", "removed": 0, "kept": {}, "problems": {}}
    problems = result["problems"]
    in_use, claude = autopilot_text(folder), shutil.which("claude")
    if in_use is None:
        problems["state"] = "no old chat was removed: the RS Autopilot's state.json could not be read"
    elif not claude:
        problems["path"] = "no old chat was removed: `claude` is not on PATH"
    else:
        for home in claude_folders():
            jobs = Path(home, "jobs")
            pins = (jobs / "pins.json").read_text(encoding="utf-8") if (jobs / "pins.json").exists() else ""
            for chat in sorted(jobs.iterdir()) if jobs.is_dir() else []:
                if not CHAT_ID.fullmatch(chat.name) or not chat.is_dir():
                    continue
                why = why_kept(chat, time.time(), in_use, pins, hours * 3600)
                if why is None:
                    continue
                if not why and not dry_run:
                    why = remove(claude, home, chat)
                if why:
                    result["kept"][chat.name] = why
                else:
                    result["removed"] += 1
                    if dry_run:
                        print(f"would remove {chat}")
        for key, start in (("rm", NOT_REMOVED), ("cut-off", CUT_OFF)):
            if found := [f"{name}: {why}" for name, why in result["kept"].items() if why.startswith(start)]:
                problems[key] = f"{len(found)} old background chats stay on disk, see {RESULT}. The first: {found[0]}"
    for name, why in result["kept"].items():
        log(f"kept {name}: {why}")
    for text in problems.values():
        log(text)
    log(f"{'would remove' if dry_run else 'removed'} {result['removed']} old chats, kept {len(result['kept'])}")
    if not dry_run:
        path = os.path.join(folder, RESULT)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(result, f, indent=1)
        os.replace(path + ".tmp", path)
    return result


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="chat_cleanup.py", description=ABOUT, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--folder", default=autopilot_folder())
    ap.add_argument("--hours", type=int, default=DAYS * 24, help="how long a chat must be idle (default: %(default)s)")
    ap.add_argument("--dry-run", action="store_true", help="say what would go, and remove nothing")
    args = ap.parse_args()
    return 1 if clean(args.folder, args.dry_run, args.hours)["problems"] else 0


for _addon in sorted(glob.glob(os.path.join(HERE.parent, "addons", "*", "chat_cleanup.py"))):
    with open(_addon, encoding="utf-8") as _f:
        exec(compile(_f.read(), _addon, "exec"), globals())


if __name__ == "__main__":
    sys.exit(main())
