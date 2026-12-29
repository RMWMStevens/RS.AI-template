"""Copies binary files a stage chat needs (a font, a sound, an icon) into a folder of its own item's worktree
(docs/autopilot.md). The autopilot's guard blocks `cp`, `mv` and redirects there, and the Write tool makes only text.

    python add_file.py {item folder} {file}... {folder in the worktree}

The guard (hooks/guard.py) lets only a build or change chat run it, with that chat's own item folder. Every file is
checked before the first is written, and the checked bytes are what gets written:
- from a chat's job folder (`~/.claude*/jobs/{id}/tmp/`) or the item folder;
- into an existing folder of a linked worktree of the item's repo, on a branch that is not `main`, `master` or the
  default branch and that no other item holds;
- a type in TYPES whose first bytes match, at most MAX_BYTES;
- no secret with a known shape, private term, git e-mail address or home folder path in its readable text;
- a new file: never over other bytes, and nothing git ignores.
A refusal writes nothing and ends with exit code 1.
"""
import functools
import glob
import importlib.util
import json
import os
import re
import subprocess
import sys

RS_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
USAGE = "usage: python add_file.py {item folder} {file}... {folder in the worktree}"
MAX_BYTES = 1_000_000
# Types that hold data only, no code and no packed files, each with the bytes a file of it starts with
TYPES = {".mid": (b"MThd",), ".flac": (b"fLaC",), ".ogg": (b"OggS",), ".wav": (b"RIFF",),
         ".ttf": (b"\x00\x01\x00\x00", b"true"), ".otf": (b"OTTO",), ".woff": (b"wOFF",), ".woff2": (b"wOF2",),
         ".ico": (b"\x00\x00\x01\x00",)}


class Refused(Exception):
    """Why nothing is written, and how to fix it."""


@functools.cache
def me_sync():
    """hooks/me-sync.py, which already reads the private terms and loads the secrets hook."""
    spec = importlib.util.spec_from_file_location("me_sync", os.path.join(RS_ROOT, "hooks", "me-sync.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(folder, *args):
    return subprocess.run(["git", "-C", folder, *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=30)


def real(path):
    """The path with links, `..` and short names resolved, in one case on Windows."""
    return os.path.normcase(os.path.realpath(path))


def inside(path, folder):
    return real(path).startswith(os.path.join(real(folder), ""))


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        raise Refused(f"cannot read {path} ({e}): give the item folder as the RS Autopilot's rules name it")


def holder(item_dir, repo, branch):
    """The key of another item of the same repo that holds `branch`, or None."""
    state = read_json(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(item_dir))), "state.json"))
    own = os.path.basename(os.path.abspath(item_dir))
    for key, item in state.get("items", {}).items():
        branches = (item.get("branch"), (item.get("vibe") or {}).get("branch"), (item.get("failover") or {}).get("branch"))
        if key != own and branch in branches and real(item.get("repo") or "") == real(repo):
            return key
    return None


def target_folder(item_dir, folder):
    """(the worktree, the folder in it) as real paths, once `folder` is one a file may be added to."""
    repo = read_json(os.path.join(item_dir, "item.json")).get("repo")
    if not repo:
        raise Refused(f"{item_dir}/item.json names no repo")
    target = os.path.realpath(folder)
    if not os.path.isdir(target):
        raise Refused(f"{folder} is no folder: give an existing folder of your worktree as the last argument")
    top = git(target, "rev-parse", "--show-toplevel")
    if ".git" in target.lower().split(os.sep) or top.returncode != 0:
        raise Refused(f"{folder} is not a folder of a worktree's files")
    listed = git(repo, "worktree", "list", "--porcelain")
    if listed.returncode != 0:
        raise Refused(f"git worktree list failed in {repo}: {listed.stderr.strip()}")
    trees = [block.splitlines() for block in listed.stdout.split("\n\n") if block.strip()]
    tree = os.path.realpath(top.stdout.strip())
    found = next((i for i, lines in enumerate(trees) if real(lines[0].removeprefix("worktree ")) == real(tree)), None)
    if not found:  # None: no worktree of this repo; 0: its main checkout
        raise Refused(f"{folder} is not in a linked worktree of {repo}: use your own worktree of that repo, not the "
                      f"main checkout or another repo")
    branch = next((line.removeprefix("branch refs/heads/") for line in trees[found]
                   if line.startswith("branch refs/heads/")), None)
    if not branch:
        raise Refused(f"the worktree {tree} has no branch checked out: check out your branch there")
    default = git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").stdout.strip().removeprefix("origin/")
    if branch in ("main", "master", default):
        raise Refused(f"the worktree {tree} is on {branch}: use a worktree on your own branch")
    if other := holder(item_dir, repo, branch):
        raise Refused(f"the branch {branch} belongs to another item ({other}): use your own worktree")
    return tree, target


def source(item_dir, path):
    """The bytes of a file that may be added, checked for where it comes from and what it is."""
    full = os.path.realpath(path)
    home = glob.escape(os.path.expanduser("~"))
    roots = [item_dir, *glob.glob(os.path.join(home, ".claude*", "jobs", "*", "tmp"))]
    if not os.path.isfile(full):
        raise Refused(f"{path} is no file")
    if not any(inside(full, root) for root in roots):
        raise Refused(f"{path} is not in a chat's job folder or the item folder: put it in {item_dir} or, in a "
                      f"Claude chat, in $CLAUDE_JOB_DIR/tmp first")
    name = os.path.basename(os.path.abspath(path))
    ext = os.path.splitext(name)[1].lower()
    if ext not in TYPES or ":" in name:
        raise Refused(f"{name}: only {', '.join(TYPES)} can be added; for another type, ask through questions.json")
    with open(full, "rb") as f:
        data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise Refused(f"{name} is over {MAX_BYTES:,} bytes: use a smaller file, or ask through questions.json")
    if not data.startswith(TYPES[ext]) or (ext == ".wav" and data[8:12] != b"WAVE"):
        raise Refused(f"{name} does not start as a {ext} file does: check what you downloaded")
    return name, data


def leak(name, data, tree):
    """What a file may not hold, found in its readable text, as a few words without the value; None for nothing."""
    # As it is, as UTF-8, and without zero bytes, which turns the UTF-16 text of a font into plain text
    texts = [name, data.decode("latin-1"), data.decode("utf-8", "replace"), data.replace(b"\0", b"").decode("latin-1")]
    sync = me_sync()
    if label := next(filter(None, map(sync.secrets_hook().signature_label, texts)), None):
        return f"a secret ({label})"
    try:
        terms = sync.term_patterns()
    except sync.Stop:
        raise Refused(f"{sync.PRIVATE_TERMS} is not UTF-8 text, so no private term can be checked: ask through "
                      f"questions.json")
    if any(pattern.search(text) for _, pattern in terms for text in texts):
        return "a private term"
    emails = git(tree, "config", "--get-all", "user.email").stdout.split()
    if any(email.lower() in text.lower() for email in emails for text in texts):
        return "the git e-mail address of this PC"

    def as_path(text):
        return re.sub(r"[\\/]+", "/", text).lower()

    home = as_path(os.path.splitdrive(os.path.expanduser("~"))[1])  # without the drive: also /c/Users/x
    if any(home in as_path(text) for text in texts):
        return "the path of the home folder"
    return None


def write_all(planned):
    """Writes each (path, bytes) as a new file; when one fails, removes those written."""
    written = []
    try:
        for path, data in planned:
            with open(path, "xb") as f:
                written.append(path)
                f.write(data)
    except OSError as e:
        for path in written:
            os.remove(path)
        raise Refused(f"writing {path} failed ({e})")


def add(item_dir, files, folder):
    """Returns a line per file: its path and size. Raises Refused before anything is written."""
    tree, target = target_folder(item_dir, folder)
    planned, lines, names = [], [], set()
    for file in files:
        name, data = source(item_dir, file)
        if found := leak(name, data, tree):
            raise Refused(f"{name} holds {found}: use a file without it")
        dest = os.path.join(target, name)
        if os.path.normcase(name) in names:
            raise Refused(f"two files are named {name}")
        names.add(os.path.normcase(name))
        if os.path.lexists(dest):
            same = not os.path.islink(dest) and os.path.isfile(dest)
            if same:
                with open(dest, "rb") as f:
                    same = f.read(MAX_BYTES + 1) == data
            if not same:
                raise Refused(f"{dest} exists with other content: `git rm` it first, so git keeps the old one")
            lines.append(f"already there: {dest} ({len(data):,} bytes)")
            continue
        ignored = git(tree, "check-ignore", "-q", "--", dest).returncode
        if ignored != 1:
            raise Refused(f"git ignores {dest}, so it would never be committed: pick another folder or name")
        planned.append((dest, data))
        lines.append(f"added: {dest} ({len(data):,} bytes)")
    write_all(planned)
    return [line.replace("\\", "/") for line in lines]


def main(argv):
    if len(argv) < 3:
        print(USAGE, file=sys.stderr)
        return 1
    try:
        lines = add(argv[0], argv[1:-1], argv[-1])
    except (Refused, OSError, subprocess.SubprocessError) as e:
        print(f"refused, nothing added: {e}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
