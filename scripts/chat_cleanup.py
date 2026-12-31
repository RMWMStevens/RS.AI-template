"""Removes old background chats of Claude Code, whose scratch folders it never clears itself. The autopilot's loop starts
this once a day, detached (docs/autopilot.md, Clean-up of old chats).

    python chat_cleanup.py [--folder <autopilot folder>] [--dry-run]

A chat goes with `claude rm`, which keeps its conversation (`claude --resume` finds it) and refuses a worktree with work
in it. The result is in `<folder>/chat-cleanup.json`, and the loop tells each of its problems once.
"""
import argparse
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
# Tried on 27 Dec 2026: `claude rm` exits 1 on a folder without state.json ("couldn't remove ...")
CUT_OFF = "a removal of it was cut off, and `claude rm` cannot finish it: delete"
RM_LIMIT = 600  # seconds for one `claude rm`: it deletes the chat's scratch files too


def load_run():
    spec = importlib.util.spec_from_file_location("run_tree", HERE / "run_tree.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.outcome


run = load_run()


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
    """(time of the newest change, the git checkouts) in a chat's folder. Links are not followed."""
    newest, checkouts, todo = 0, [], [str(folder)]
    while todo:
        path = todo.pop()
        with os.scandir(path) as entries:
            for e in entries:
                if e.name == ".git":
                    checkouts.append(path)
                if e.is_symlink() or e.is_junction():
                    continue
                if e.is_dir():
                    todo.append(e.path)
                else:
                    newest = max(newest, e.stat().st_mtime)
    return newest, checkouts


def unsaved(checkout, chat):
    """Why the git work in `checkout` may exist nowhere else, or "". A repo with no `origin`, or with one inside the chat's
    own folder, is test data."""
    def git(*args):
        return run(["git", "--no-optional-locks", "-c", "safe.directory=*", "-c", "core.fsmonitor=false", "-C", checkout, *args], 60)

    _, origin, err = git("config", "--get", "remote.origin.url")
    if err:
        return f"git config failed in {checkout}: {err[:200]}"
    if not origin:
        return ""
    if os.path.normcase(os.path.abspath(origin)).startswith(os.path.normcase(os.path.abspath(chat)) + os.sep):
        return ""
    code, out, err = git("status", "--porcelain")
    if code != 0:
        return f"git status failed in {checkout}: {err[:200]}"
    if out:
        return f"uncommitted changes in {checkout}"
    # In a worktree of another repo these would name that repo's branches and stash, which stay. The glob gives no error
    # in a repo without a stash
    own = [] if os.path.isfile(os.path.join(checkout, ".git")) else ["--branches", "--glob=refs/stas[h]"]
    code, out, err = git("log", "--oneline", "HEAD", *own, "--not", "--remotes")
    if code != 0:
        return f"git log failed in {checkout}: {err[:200]}"
    return f"commits that are on no remote in {checkout}" if out else ""


def why_kept(chat, now, in_use, pins):
    """Why the chat in folder `chat` stays, or "" when it may go. None: it is not old or not ended yet."""
    file = chat / "state.json"
    try:
        if ended := file.exists():
            if json.loads(file.read_text(encoding="utf-8")).get("state") not in ENDED:
                return None
            if now - file.stat().st_mtime < DAYS * 86400:
                return None
        newest, checkouts = look(chat)
    except (OSError, ValueError, AttributeError) as e:
        return f"its folder could not be read: {e}"
    if now - newest < DAYS * 86400:
        return None
    if chat.name in pins:
        return "it is pinned"
    if chat.name in in_use:
        return "an RS Autopilot item that is not finished names it"
    if why := next((why for c in checkouts if (why := unsaved(c, chat))), ""):
        return why
    return "" if ended else f"{CUT_OFF} {chat}"


def remove(claude, home, chat):
    """Runs `claude rm` for the chat, on the account of the config folder `home`. Returns "" or why it failed."""
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
    if os.path.basename(home) != ".claude":
        env["CLAUDE_CONFIG_DIR"] = home
    # At normal priority, as in autopilot_body.py's run_claude: a Claude daemon it starts also runs my own background chats
    code, out, err = run([claude, "rm", chat.name], RM_LIMIT, env=env,
                         flags=subprocess.NORMAL_PRIORITY_CLASS if os.name == "nt" else 0)
    if code == 0 and not chat.exists():
        return ""
    # The start of the text: a refusal ends with the command that throws the work away
    return f"{NOT_REMOVED}: {' '.join((err or out or 'no output').split())[:300]}"


def clean(folder, dry_run=False):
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
                why = why_kept(chat, time.time(), in_use, pins)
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
    ap.add_argument("--dry-run", action="store_true", help="say what would go, and remove nothing")
    args = ap.parse_args()
    return 1 if clean(args.folder, args.dry_run)["problems"] else 0


for _addon in sorted(glob.glob(os.path.join(HERE.parent, "addons", "*", "chat_cleanup.py"))):
    with open(_addon, encoding="utf-8") as _f:
        exec(compile(_f.read(), _addon, "exec"), globals())


if __name__ == "__main__":
    sys.exit(main())
