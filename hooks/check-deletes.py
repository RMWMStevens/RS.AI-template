"""PreToolUse check on Bash and PowerShell: a shell command may delete only inside the project it runs for.

The project is the git repo of the chat's folder, with the repo's other worktrees. Everything else is off limits: the user
folder, the top of each drive, backups, recovery folders and other repos. Inside the project these are off limits too: the
project folder itself, a repo or worktree as a whole, and `.git`. When the check cannot tell what a command deletes, it
blocks. In a folder that is no git repo, nothing may be deleted.

It reads the command with the reader of the autopilot's guard (scripts/autopilot/hooks/guard.py), so it also sees a delete
in brackets, a loop, `bash -c`, `eval`, `xargs`, `find -exec` and a shell script file that is new or changed.

What it does not see: a delete by a program (a Python or Node file, a test, a build, an npm script), a script that the repo's
default branch already holds, a shell on another machine, and a move that overwrites. So it is a second layer: let agents
work unattended only where losing files is acceptable (docs/guards.md).

Exit 0 allows the call; exit 2 blocks it, with the reason on stderr. A crash exits 1, which `onFailure: block` turns into a
block.
"""
import fnmatch
import json
import os
import re
import sys

RS_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Only a command that holds one of these is read further: a delete, or a shell script that can hold one
MAY_DELETE = re.compile(
    r"\b(?:rm|rmdir|rd|ri|del|erase|unlink|shred|remove-item|rimraf|rmtree|removedirs|send2trash|robocopy|rsync|diskpart|"
    r"format|format-volume|clear-disk|initialize-disk|remove-partition|clear-recyclebin|vssadmin|wbadmin|shadowcopy|wipefs|"
    r"blkdiscard|clean|bash|sh|zsh|dash|ksh|source|remove|encodedcommand)\b|\bmkfs|rm(?:dir)?sync\b|unlinksync\b|-delete\b|"
    r"\.delete\b|::delete|\.(?:sh|bash|ps1|cmd|bat)\b|-(?:e|ec|enc)\b|(?:^|[\s;&|(])\.\s|\./", re.I)
DELETES = {"rm", "rmdir", "rd", "ri", "del", "erase", "unlink", "shred", "remove-item", "rimraf"}
WRAPPERS = ("busybox", "toybox", "doas", "flock", "npx", "bunx", "pnpx")  # programs that start the command after them
# These wipe a disk, a backup or the recycle bin, wherever they run
WIPES = {"diskpart", "format", "format-volume", "clear-disk", "initialize-disk", "remove-partition", "clear-recyclebin", "wipefs",
         "blkdiscard"}
# Remove-Item's options whose value is the next word
PS_VALUES = re.compile(r"-(?:inc\w*|exc\w*|fil\w*|ea|erroraction|ev|errorvariable|wa|warningaction|ov|outvariable|cred\w*|stream)", re.I)
# A delete in the text of a script that python or node gets in the command
IN_SCRIPT = re.compile(r"rmtree|removedirs|send2trash|rimraf|\bos\.(?:remove|unlink|rmdir)\b|\.(?:unlink|rmdir)\(|"
                       r"\brm(?:dir)?(?:Sync)?\(|unlink(?:Sync)?\(|"
                       r"(?:['\"]|[;&|]\s*)(?:rm|rmdir|rd|del|erase|Remove-Item)\b", re.I)
BACKUP = re.compile(r"\W*(?:backups?|recovery)\b.*", re.I)  # folders with this name hold backups

# The reader's word for a python or node script that it cannot find, and for a text that holds a git push: not checked here
NO_DELETE = re.compile(r"the guard cannot read (?:the script `?(?:py\w*|node|[^`]*\.(?:py|[cm]?js))` runs|"
                       r"what `[^`]*` does with a text that holds a git push)")

CANNOT_TELL = "it cannot be read what this deletes: {why}"


def load_reader():
    """The autopilot guard's reader of commands. Loaded only for a command that may delete: this runs before every shell call."""
    sys.path.insert(0, os.path.join(RS_ROOT, "scripts", "autopilot", "hooks"))
    import guard
    return guard


def repo_of(path):
    """(the top folder of the repo or worktree that `path` is in, its shared git folder), or (None, None). A `path` that is a
    repo itself counts as its own top."""
    while True:
        mark = os.path.join(path, ".git")
        if os.path.isdir(mark):
            return path, real(mark)
        if os.path.isfile(mark):  # a worktree or a submodule: the file names its git folder
            with open(mark, encoding="utf-8") as f:
                folder = os.path.join(path, f.read().removeprefix("gitdir:").strip())
            try:
                with open(os.path.join(folder, "commondir"), encoding="utf-8") as f:
                    folder = os.path.join(folder, f.read().strip())
            except FileNotFoundError:  # a submodule has none
                pass
            return path, real(folder)
        above = os.path.dirname(path)
        if above == path:
            return None, None
        path = above


def real(path):
    """The full path with every link followed, in one spelling."""
    return os.path.normcase(os.path.realpath(path))


def within(path, folder):
    return (path.rstrip(os.sep) + os.sep).startswith(folder.rstrip(os.sep) + os.sep)


def repo_that_goes(path, rest, searched):
    """The first repo or worktree at or below the folder `path` that a delete of the pattern `rest` in it takes (all of `path`
    when `rest` is empty), or None. `searched`: `rest` is the name that a `find` looks for at any depth, so it also finds what
    git keeps in a `.git` folder, such as a branch."""
    names = [name.lower() for name in rest.split("/") if name]
    for folder, dirs, files in os.walk(path):
        if ".git" not in dirs and ".git" not in files:
            continue
        if searched:
            kept = [".git", *(n for _, ds, fs in os.walk(os.path.join(folder, ".git")) for n in ds + fs)]
            if any(fnmatch.fnmatchcase(n.lower(), names[-1]) for n in kept):
                return folder
        else:
            below = [n.lower() for n in os.path.relpath(folder, path).split(os.sep) if n != "."]
            if "**" in names or len(below) >= len(names) and all(map(fnmatch.fnmatchcase, below, names)):
                return folder
        if ".git" in dirs:
            dirs.remove(".git")
    return None


def off_limits(top):
    """Why nothing may be deleted in the repo `top`, or None: it holds the user folder, is the top of a drive, or lies in a
    backup or recovery folder."""
    if os.path.dirname(top) == top:
        return "the project folder is the top of a drive"
    if within(real(os.path.expanduser("~")), top):
        return "the project folder holds the user folder"
    if any(BACKUP.fullmatch(name) for name in top.split(os.sep)[:-1]):
        return "the project folder lies in a backup or recovery folder"
    return None


def words_of(args):
    """The paths among a delete's arguments, without its options."""
    found, k, options = [], 0, True
    while k < len(args):
        word = args[k]
        if options and word == "--":
            options = False
        elif options and PS_VALUES.fullmatch(word):
            k += 1
        elif not (options and word.startswith("-") and len(word) > 1):
            found.append(word)
        k += 1
    return found


def split_list(word, reader):
    """`word` itself, and each path of a PowerShell list such as `a,b`."""
    live = getattr(word, "live", word)
    pieces = [p for p in live.split(",") if p] if "," in live else []
    return [reader.Word.of(p) for p in (pieces if live.endswith(",") else [live, *pieces])]


def find_targets(args, reader):
    """(the folders a `find -delete` searches, why it cannot be told or None). A search needs a name before
    `-delete`: without one it takes everything, and so `.git` too."""
    k = 0
    while k < len(args) and args[k] in ("-H", "-P"):
        k += 1
    if args[k:k + 1] == ["-L"] or "-follow" in args:
        return [], "`find -L` follows links to other folders"
    starts = []
    while k < len(args) and not args[k].startswith(("-", "(", "!")):
        starts.append(args[k])
        k += 1
    before = args[k:args.index("-delete")]
    name = next((before[i + 1] for i, a in enumerate(before[:-1]) if a in ("-name", "-iname")), None)
    if name is None or {"-o", "-or", "!", "-not"} & set(before):  # the name may belong to the other half, or say what stays
        name = "*"
    return [reader.Word.of(f"{getattr(w, 'live', w)}/{name}") for w in starts or [reader.Word.of(".")]], None


def deleted_by(part, reader):
    """What one program deletes: None when it deletes nothing, else (the words that name it, why it cannot be told or None)."""
    name, args = part.name, list(part.words[1:])
    if name in WRAPPERS:
        names = [reader.program(w).split("@")[0] for w in args]  # `npx rimraf@6`
        at = next((i for i, n in enumerate(names) if n in DELETES), None)
        if at is None:
            return None
        name, args = names[at], args[at + 1:]
    low = [a.lower() for a in args]
    if name in DELETES:
        if {"--help", "--version"} & set(low):
            return None
        if name in ("del", "erase", "rd", "rmdir"):  # cmd's options, such as `/s`
            args = [a for a in args if not re.fullmatch(r"/[a-z](?::\S*)?", a, re.I)]
        words = [w for word in words_of(args) for w in split_list(word, reader)]
        return words, None if words else "it gets the paths from a pipe or a list. Name them in the command"
    if name == "find" and "-delete" in args:
        return find_targets(args, reader)
    if name == "git":
        options, sub, rest = reader.git_parts(args)
        forced = sum(a.count("f") for a in rest if re.fullmatch(r"-[a-zA-Z]+", a)) + rest.count("--force")
        if sub != "clean" or not forced or any(a == "--dry-run" or re.fullmatch(r"-[a-zA-Z]*n[a-zA-Z]*", a) for a in rest):
            return None
        if forced > 1:
            return [], "`git clean -ff` also deletes the repos inside this one. Use one `-f`"
        folder = reader.git_dir(options, part.here)
        if folder == reader.UNKNOWN or any(o.startswith(("--git-dir", "--work-tree")) for o, _ in options):
            return [], "the folder of this `git clean` is not written out"
        return [reader.Word.of(folder.replace("\\", "/") + "/*.x")], None
    if name == "robocopy" and any(re.fullmatch(r"//?(?:mir|purge|mov|move)", a) for a in low):
        folders = [a for a in args if not a.startswith("/") or re.match(r"/[a-zA-Z]/", a)][:2]
        return folders, None if len(folders) == 2 else "its two folders are not written out"
    if name == "rsync" and any(a.startswith(("--del", "--remove-source")) for a in low):
        folders = [a for a in args if not a.startswith("-")]
        return folders, "it deletes on another machine" if any(re.match(r"[^/\\]{2,}:", f) for f in folders) else None
    return None


def refused(word, part, project, reader):
    """Why the path `word` may not be deleted, or None. `project`: (its top folder, its shared git folder)."""
    live = getattr(word, "live", word)
    if os.name == "nt":
        live = live.replace("\\", "/")
    pattern = re.search(r"[*?\[]", live)
    cut = live.rfind("/", 0, pattern.start()) + 1 if pattern else len(live)
    fixed, rest = reader.Word.of(live[:cut]), live[cut:]
    shown = reader.Word.of(live)
    if reader.filled(fixed) or re.search(r"[$`{%]|\.\.", rest) or "%" in fixed:
        return CANNOT_TELL.format(why=f"`{shown}` is only known when the command runs. Write the path out in full")
    given = reader.native_path(os.path.expanduser(str(fixed) or "."))
    if part.here == reader.UNKNOWN and not os.path.isabs(given):
        return CANNOT_TELL.format(why=f"`{shown}` comes after a `cd` that cannot be read, or to a folder that is not there. "
                                      "Write the path out in full")
    path = real(os.path.join(part.here or os.getcwd(), given))  # the links first, then each `..`, as the system does it
    top, shared = repo_of(path)
    if top is None or shared != project[1]:
        return f"`{shown}` is outside this project ({project[0]})"
    if why := off_limits(top):
        return why
    if path == top and not rest:
        return f"`{shown}` is a whole repo or worktree. For a worktree, use `git worktree remove`"
    inner = [n for n in os.path.relpath(path, top).split(os.sep) if n != "."]
    first = inner[0] if inner else rest.split("/")[0]
    if fnmatch.fnmatchcase(".git", first.lower()):
        return f"`{shown}` takes `.git` with it, and with that every commit that is not pushed. Name the files or folders"
    searched = part.name == "find"
    if searched:
        start, _, rest = live.rpartition("/")
        if re.search(r"[*?\[]", start):
            return CANNOT_TELL.format(why=f"`find` starts in `{start}`, a pattern. Write its folders out")
        path = real(os.path.join(part.here or os.getcwd(), reader.native_path(os.path.expanduser(str(reader.Word.of(start)) or "/"))))
    if repo := repo_that_goes(path, rest, searched):
        return f"`{shown}` takes files of the git repo or worktree {repo} with it. Name the files or folders"
    return None


def problem(command, powershell, here, folder):
    """Why `command` may not run, or None. `here`: the folder it starts in, None when that is not known. `folder`: the
    chat's folder, whose repo is the project."""
    if not MAY_DELETE.search(command):
        return None
    reader, project, lost = load_reader(), None, False
    for part in reader.parts(command, powershell, here or reader.UNKNOWN):
        moved = reader.moved_to(part.words, part.here)
        # A `cd` to a folder that is not there fails, and the next command runs where the shell still is
        lost = lost or moved not in (None, reader.UNKNOWN) and not os.path.isdir(moved)
        if lost:
            part.here = reader.UNKNOWN
        if part.problem and part.problem.startswith("the guard cannot read") and not NO_DELETE.match(part.problem):
            return CANNOT_TELL.format(why=part.problem)
        if part.inline is not None and IN_SCRIPT.search(str(part.inline)):
            return CANNOT_TELL.format(why="a script in the command deletes files. Delete them with a plain `rm` and the path")
        if not part.words:
            continue
        low = [w.lower() for w in part.words[1:]]
        if part.name in WIPES or part.name.startswith("mkfs") or part.name in ("vssadmin", "wbadmin", "wmic") and "delete" in low and (
                part.name != "wmic" or "shadowcopy" in low):
            return f"`{part.name}` can wipe a disk or a backup"
        if re.search(r"(?:::|\.)delete$", part.words[0], re.I):
            return CANNOT_TELL.format(why=f"`{part.words[0]}` deletes from code. Use a plain delete with the path")
        found = deleted_by(part, reader)
        if found is None:
            continue
        words, why = found
        if why:
            return CANNOT_TELL.format(why=why)
        if project is None:
            project = repo_of(real(folder))
        if project[0] is None:
            return f"this chat's folder ({folder}) is no git repo, so there is no project to delete in"
        for word in words:
            if why := refused(word, part, project, reader):
                return why
    return None


def main():
    payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    if payload.get("tool_name") not in ("Bash", "PowerShell"):
        return
    here = payload.get("cwd") or os.getcwd()
    # vibe/pre-tool.py leaves `session_id` out: a Vibe run that a Claude chat started has that chat's CLAUDE_PROJECT_DIR
    # `project`: the adapter names it when the call starts in another folder than the chat's
    folder = os.environ.get("CLAUDE_PROJECT_DIR") if payload.get("session_id") else payload.get("project")
    why = problem((payload.get("tool_input") or {}).get("command") or "", payload["tool_name"] == "PowerShell",
                  None if payload.get("typed") else here, folder or here)  # typed: text for a shell that runs, in a folder of its own
    if why:
        print(f"BLOCKED, nothing was deleted: {why}.\n", file=sys.stderr)
        print("A command may delete only inside its own project folder. Do not try it another way, such as with a script or "
              "another tool. A throwaway file of your own (a trial copy, a test picture, a log): leave it where it is, and do "
              "not report it. Anything else: say what you want to delete and why, and give the user the command to run.",
              file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
