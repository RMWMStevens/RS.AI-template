"""Keep RS.AI's synced folders, me/ and projects/, the same on every PC, through git, and bring in what was merged.

sync-rules.py starts this at the start of every chat (`report_and_start`) on every PC.
It prints the last problem, if
there was one, and starts a run as a detached process, so the chat starts at once.
With the full setup, fresh-code.py also starts one at a chat's messages and waits for it.
A SessionEnd hook starts a run the same way at the end of every chat
(`python me-sync.py start`), so the changes of a PC's last chat go out at once. It
prints nothing, because Claude Code drops a SessionEnd hook's output.
To see a run in the foreground:  python me-sync.py run

The sync never runs while settings/me-sync.off is there: a copy of RS.AI that must not
commit or push by itself ships with that file, and deleting it turns the sync on.

The synced folders are listed once, in SYNCED. One rule keeps what it pushes safe: every
file in it must be under one of them, or it waits for me. A .claude/ folder inside a
synced folder is neither pushed nor pulled (NOT_SYNCED): no PR reviews those folders, and
it can hold settings and hooks that run by themselves. It never makes the first push,
never force-pushes and never stashes.

What it pulls runs on this computer, so it takes origin/main only as far as
scripts/main_check.py allows: each change to main since this computer's last commit is a
PR merged by the owner, or a push by the owner of me/ and projects/ alone. It reads that
from GitHub. Otherwise nothing is pulled and the report names the commit, who, and the
command that takes it after a look. That check does not stop whoever holds the owner's
sign-in, such as a chat that merges its own PR.

A run, in the RS.AI checkout (a worktree of it is skipped):
1. On another branch than `main` it only fetches, unless a synced folder has changes:
   then it waits. On `main` it waits while a merge, rebase, cherry-pick or revert is in
   progress, or while files outside the synced folders are staged.
2. Fetches origin. Without a `main` on origin, or without a shared history, it waits.
3. On a PC with the full setup, moves own-project items from ~/.rs-ai/inbox.md to
   projects/claude-improvement/inbox/, one deterministic file per item. It writes or
   verifies each file before removing the exact item block from a fresh read of the inbox.
   Other lines, including work-project lines and PC metadata, stay local.
4. Checks every version of a synced file that would leave this PC (unpushed commits and
   the working tree): it must be UTF-8 text of at most MAX_TEXT_BYTES, or an image under
   projects/ (IMAGES, at most MAX_IMAGE_BYTES, its bytes matching its extension; a PNG that
   is not on origin yet at most MAX_NEW_PNG_BYTES), no folder
   may be a git repo of its own, and it may not add a term from
   ~/.rs-ai/private-terms.txt (optional, UTF-8, one term per line, never in
   git). A term matches as a whole word or phrase in any case, also across a line break.
   A term that is already on origin in that file does not block; it is told once. It may
   not add a line that check-hardcoded-secrets.py, the hook that guards each Write and
   Edit, takes for a secret either. A changed file in the working tree that fails a check
   or cannot be read is skipped: it stays on this PC and the rest goes on. One in an
   unpushed commit that fails a check stops the run.
5. Commits the changes in the synced folders, without the skipped files, and nothing else.
   A file that disappears during a run, such as another program's temp file, does not fail
   it: a `git add` or `git commit` that fails is tried again, COMMIT_TRIES times in all.
6. Rebases on origin/main when it has new commits that pass the check above, if no
   uncommitted change is in the way and no incoming file is in a .claude/ folder of a
   synced folder. A conflict undoes the rebase.
7. Checks the outgoing commits again, then pushes main.

Only one run works at a time (a file lock). A run that finds the lock taken waits up to
LOCK_WAIT_SECONDS for it, so a chat end during another run still commits what that run
missed; after that it exits 1 with a line to run it again, and the next chat start picks up what is left.

Git runs without prompts (no terminal prompt, no askpass, and without a console ssh
cannot ask), so a run never opens a sign-in window. A problem becomes one line with
its fix in ~/.rs-ai/me-sync.txt, which the next chat start prints for
Claude to pass on, marked as the last run's report. A network problem or a push race
is written there only when the next run fails too, unless the run also skips a file or
could not move the inbox. The line also names the skipped files
(SHOWN_SKIPS of them, then how many more), each with its fix. A run that works and skips
nothing removes the line.
A note (a term already on origin, or a run Windows would not start outside Claude
Code's job) is printed at one chat start only.

The state files, the private terms and the inbox live in ~/.rs-ai.

Changes pulled from another PC reach the rules at the next chat start: sync-rules.py
copies me/ (a *-windows.md file only on Windows) into ~/.claude/rules/rs-me, and Claude Code
loads that copy in the chat after.
projects/ is not copied: a chat reads it there when it is about one of my projects.
"""

import functools
import importlib.util
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl

SYNCED = ("me/", "projects/")
SYNCED_TEXT = " and ".join(SYNCED)
# A .claude/ folder in them can hold Claude Code settings, hooks and commands, which run by
# themselves: it is not synced, so it waits for a push or pull by hand after a look.
NOT_SYNCED = ":(glob,exclude,icase)**/.claude/**"
SCRIPT = Path(__file__).resolve()
RS = SCRIPT.parent.parent
OFF_SWITCH = RS / "settings" / "me-sync.off"  # while this file is there the sync never runs
CLAUDE_HOME = Path.home() / ".claude"
STATE_HOME = Path.home() / ".rs-ai"  # this PC's RS.AI files that are not in git: the sync state, the private terms, the inbox
INBOX = STATE_HOME / "inbox.md"
STATUS = STATE_HOME / "me-sync.txt"
PENDING = STATE_HOME / "me-sync-pending.txt"
NOTICE = STATE_HOME / "me-sync-note.txt"
TOLD = STATE_HOME / "me-sync-told.txt"
LOCK = STATE_HOME / "me-sync.lock"
# The times of the last good fetch and of the last rebase onto new commits, which fresh-code.py reads
FETCHED = STATE_HOME / "me-sync-fetched"
PULLED = STATE_HOME / "me-sync-pulled"
PRIVATE_TERMS = STATE_HOME / "private-terms.txt"
# Screenshots Claude makes while it tests one of my projects. An image gets no term or secret
# check, so only these types, only under projects/, and only when its first bytes match its type.
IMAGES = {".png": (b"\x89PNG\r\n\x1a\n",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",),
          ".webp": (b"RIFF",)}
MAX_IMAGE_BYTES = 1_000_000
MAX_NEW_PNG_BYTES = 50_000  # icons stay under it; a screenshot is half the bytes as WebP, and git keeps every version
MAX_TEXT_BYTES = 50_000_000  # GitHub warns over 50 MiB and refuses a push with a file over 100 MiB
SHOWN_SKIPS = 5  # skipped files the report names
FROM_INPUT = ("--pathspec-from-file=-", "--pathspec-file-nul")  # a long list of skipped files does not fit a command line
GIT_TIMEOUT_SECONDS = 120
COMMIT_TRIES = 3
LOCK_WAIT_SECONDS = 60
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
if os.environ.pop("RS_STAGE_ITEM", None):  # the end of an autopilot's stage chat: its check on a push to main
    os.environ["GIT_CONFIG_KEY_0"] = "rsai.nothing"  # (`item_env` of scripts/autopilot/autopilot_body.py) is not for this sync
GIT_ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_ASKPASS="",
               SSH_ASKPASS="", GIT_OPTIONAL_LOCKS="0")
NOTICES = []
AUTH_ERROR = re.compile(r"authentication|could not read username|terminal prompts disabled"
                        r"|permission to .* denied|\b40[13]\b", re.IGNORECASE)
OPERATIONS = (("rebase-merge", "a rebase"), ("rebase-apply", "a rebase"), ("MERGE_HEAD", "a merge"),
              ("CHERRY_PICK_HEAD", "a cherry-pick"), ("REVERT_HEAD", "a revert"))
# Note lines the secrets hook misses: `key: value` with spaces, bold or a list mark around the
# key, a table row, and a Dutch key.
DUTCH_KEYS = (("wachtwoord", "password"), ("pincode", "password"), ("toegangscode", "password"),
              ("inlogcode", "password"), ("sleutel", "key"), ("geheim", "secret"))
KEY_LINE = re.compile(r"^\s*(?:[-*+]\s+|\d+\.\s+)?[*_`]*(?P<key>[^\W\d][\w -]{0,40}?)[*_`]*\s*[:=]\s*"
                      r"[*_`]*(?P<value>.*?)[*_`]*\s*$")
TABLE_ROW = re.compile(r"^\s*\|\s*[*_`]*(?P<key>[^|*_`]+?)[*_`]*\s*\|\s*(?P<value>[^|]+?)\s*\|")
PYTHON_ASSIGNMENT = re.compile(r"\s*[A-Za-z_][\w.]*\s*(?::[^=#]*)?=(?!=)")


class Stop(Exception):
    """Ends a run with one line for the next chat start. `passing` marks a problem that
    may go away by itself (network, push race): it is written only when it happens twice,
    or at once when the run also skips a file or could not move the inbox."""

    def __init__(self, kind: str, problem: str, fix: str, passing: bool = False):
        super().__init__(f"RS.AI {SYNCED_TEXT} sync {kind} ({datetime.now():%Y-%m-%d %H:%M}): "
                         f"{problem}. Fix: {fix}. Tell the user.")
        self.problem, self.fix = problem, fix  # without the sync's own words, for addons/vm/update_pc.py
        self.passing = passing


class Refused(Exception):
    """A version of a file that the sync does not take: what is wrong with it, and how to fix that."""

    def __init__(self, problem: str, fix: str):
        super().__init__(problem)
        self.problem, self.fix = problem, fix


def load(name: str, path: Path):
    """The file at `path` as a module."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def script(name: str):
    """scripts/{name}.py, loaded from its file."""
    return load(name, SCRIPT.parent.parent / "scripts" / f"{name}.py")


@functools.cache
def run_tree():
    """`run_tree` of scripts/run_tree.py, loaded once: a fetch or push that hangs in git's remote helper must end at the
    timeout, or the run keeps the lock and never reports it."""
    return script("run_tree").run_tree


@functools.cache
def main_check():
    """scripts/main_check.py, loaded once: it says how far origin/main may be taken."""
    return script("main_check")


def checked_main() -> str:
    """The commit of origin/main that this checkout may take, or Stop."""
    check = main_check()
    try:
        return check.newest_checked(RS, run=run_tree())
    except check.Refused as refused:
        raise Stop("waits", f"nothing new is taken from origin/main: {refused.problem}", refused.fix,
                   passing=refused.passing)


@functools.cache
def sync_rules():
    """`project_links` and the work-folder rule of hooks/sync-rules.py, loaded once."""
    return load("me_sync_rules", RS / "hooks" / "sync-rules.py")


def git(*args: str, check: bool = True, input: bytes = None) -> subprocess.CompletedProcess:
    """Run git in RS.AI. stdout stays bytes: paths come NUL-separated, files raw."""
    try:
        result = run_tree()(["git", "-c", "core.quotePath=false", "-C", str(RS), *args],
                            GIT_TIMEOUT_SECONDS, input, env=GIT_ENV, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise Stop("failed", f"`git {args[0]}` took longer than {GIT_TIMEOUT_SECONDS} s", by_hand(),
                   passing=True)
    if check and result.returncode != 0:
        raise git_failed(args, result)
    return result


def out(*args: str) -> str:
    return git(*args).stdout.decode("utf-8", "replace").strip()


def paths(*args: str) -> list:
    return [path.decode("utf-8", "replace") for path in git(*args).stdout.split(b"\0") if path]


def git_failed(args: tuple, result: subprocess.CompletedProcess, passing: bool = False) -> Stop:
    stderr = result.stderr.decode("utf-8", "replace")
    lines = [line.strip() for line in (stderr or result.stdout.decode("utf-8", "replace")).splitlines()
             if line.strip()]
    details = " / ".join(lines[-3:])
    if len(details) > 300:
        details = f"{details[:145]} ... {details[-150:]}"  # Git names the file and cause at the end
    problem = f"`git {' '.join(args)}` failed: {details}"
    if AUTH_ERROR.search(stderr):
        return Stop("failed", problem, f"run `git -C \"{RS.as_posix()}\" fetch origin` in a terminal "
                                       "and sign in to GitHub when asked")
    return Stop("failed", problem, by_hand(), passing)


def by_hand() -> str:
    return f"run `python \"{SCRIPT.as_posix()}\" run` in a terminal to see the problem in full"


def in_synced(path: str) -> bool:
    return path.startswith(SYNCED) and "/.claude/" not in path.lower()  # `.Claude/` is the same folder on Windows


def waits_outside_synced(where: str, outside: list, fix: str, more: str = "") -> Stop:
    files = "1 file" if len(outside) == 1 else f"{len(outside)} files"
    return Stop("waits", f"{where} touch files outside {SYNCED_TEXT} ({files}, for example {outside[0]}), "
                         f"and the sync pushes only {SYNCED_TEXT}{more}", fix)


def term_patterns() -> list:
    if not PRIVATE_TERMS.is_file():
        return []
    try:
        terms = PRIVATE_TERMS.read_text(encoding="utf-8-sig").splitlines()
    except UnicodeDecodeError:
        raise Stop("blocked", f"{PRIVATE_TERMS.as_posix()} is not UTF-8 text, so no term could be "
                              "checked and nothing was pushed", "save that file as UTF-8")
    patterns = []
    for term in (term.strip() for term in terms):
        if term:
            body = r"\s+".join(re.escape(word) for word in term.split())
            before = r"(?<!\w)" if re.match(r"\w", term) else ""
            after = r"(?!\w)" if re.search(r"\w$", term) else ""
            patterns.append((term, re.compile(before + body + after, re.IGNORECASE)))
    return patterns


def as_text(data: bytes):
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def line_at(text: str, index: int) -> str:
    end = text.find("\n", index)
    return text[text.rfind("\n", 0, index) + 1:end if end >= 0 else len(text)]


@functools.cache
def secrets_hook():
    """hooks/check-hardcoded-secrets.py, loaded once. Loading it points sys.stdout at stderr."""
    stdout = sys.stdout
    hook = load("check_hardcoded_secrets", SCRIPT.parent / "check-hardcoded-secrets.py")
    sys.stdout = stdout
    return hook


def as_key_value(line: str, hook) -> str:
    """A note line such as `- **Wachtwoord:** x` or `| Password | x |` written as the .env line
    `password: x`, so the secrets hook reads it. Only a one-word value: a sentence that names a
    password ("it is in the password manager") is no secret."""
    match = None if hook.OPT_OUT.search(line) else TABLE_ROW.match(line) or KEY_LINE.match(line)
    if not match or re.search(r"\s", match["value"].strip()):
        return line
    key = match["key"].lower()
    for dutch, english in DUTCH_KEYS:
        key = key.replace(dutch, english)
    return f"{re.sub(r'[^a-z0-9]+', '_', key).strip('_')}: {match['value'].strip()}"


def secret_lines(path: str, text: str) -> list:
    """(line number, label) of each line the secrets hook takes for a secret. A file type the
    hook does not scan (Markdown, CSS, HTML, Python) is read the way it reads a .env file, once
    as it is and once with its note lines written as .env lines. In a .py file, an assignment
    counts only when the hook's Python reading flags it too: an unquoted value there is an
    expression, as in `token = f(x)`."""
    hook = secrets_hook()
    kind = hook.kind_of(path)
    python = path.lower().endswith(".py")
    found = {}
    lines = text.split("\n")
    texts = [text] if kind else [text, "\n".join(as_key_value(line, hook) for line in lines)]
    for scanned in texts:
        hits = hook.find_violations(scanned, kind or "env")
        if python:
            quoted = {hit[0] for hit in hook.find_violations(scanned, "python")}
            hits = [hit for hit in hits if hit[0] in quoted or not PYTHON_ASSIGNMENT.match(lines[hit[0] - 1])]
        for number, label, key in hits:
            found.setdefault(number, label + (f" in `{key}`" if key else ""))
    return sorted(found.items())


def undo_commit(commit: str) -> str:
    base = out("merge-base", "HEAD", "origin/main")
    return (f"; because it is in an unpushed commit, also run `git -C \"{RS.as_posix()}\" reset "
            f"--soft {base}`, which keeps the files, and the next chat start or end commits them again")


def is_image(path: str, data: bytes) -> bool:
    """Returns True for an image type in IMAGES under projects/ whose first bytes match its type."""
    starts = IMAGES.get(Path(path).suffix.lower())
    return bool(starts) and path.startswith("projects/") and data.startswith(starts) \
        and (Path(path).suffix.lower() != ".webp" or data[8:12] == b"WEBP")


def on_origin(path: str, data: bytes) -> bool:
    """True when origin/main has this path under projects/, or a file there with these bytes, as after a move."""
    blob = git("hash-object", "--stdin", input=data).stdout.decode("ascii").strip()
    entries = (entry.split("\t", 1) for entry in paths("ls-tree", "-r", "-z", "origin/main", "--", "projects"))
    return any(name == path or info.split()[2] == blob for info, name in entries)


def check_content(path: str, data: bytes, patterns: list, where: str = "") -> None:
    """Raise Refused when this version of a synced file is not UTF-8 text or an allowed image, is
    over MAX_IMAGE_BYTES or MAX_TEXT_BYTES, is a PNG over MAX_NEW_PNG_BYTES that is not on origin,
    has a private term more often than the version on origin, or adds a line that looks like a
    secret. A term that origin already has becomes a note. `where` follows the path in the problem."""
    if is_image(path, data):
        if len(data) > MAX_IMAGE_BYTES:
            raise Refused(f"{path}{where} is an image of {len(data):,} bytes, over the "
                          f"{MAX_IMAGE_BYTES:,} the sync takes",
                          "make it smaller (crop it, or save it as WebP) or keep it outside projects/")
        if data.startswith(IMAGES[".png"]) and len(data) > MAX_NEW_PNG_BYTES and not on_origin(path, data):
            raise Refused(f"{path}{where} is a PNG of {len(data):,} bytes, over the "
                          f"{MAX_NEW_PNG_BYTES:,} a new one may have",
                          "save it as WebP at quality 85 and remove the PNG")
        return
    text = as_text(data)
    if text is None:
        raise Refused(f"{path}{where} is not plain UTF-8 text",
                      f"save it as UTF-8 text (or, under projects/, as a PNG, JPEG or WebP image), "
                      f"or keep it outside {SYNCED_TEXT}")
    if len(data) > MAX_TEXT_BYTES:
        raise Refused(f"{path}{where} is {len(data):,} bytes, over the {MAX_TEXT_BYTES:,} the sync takes",
                      f"make it smaller or keep it outside {SYNCED_TEXT}")
    public = git("cat-file", "blob", f"origin/main:{path}", check=False)
    public_text = (as_text(public.stdout) or "") if public.returncode == 0 else ""
    public_lines = set(public_text.split("\n"))
    lines = text.split("\n")
    for number, label in secret_lines(path, text):
        if lines[number - 1] not in public_lines:
            raise Refused(f"{path}:{number}{where} looks like a secret ({label})",
                          "keep the secret out of RS.AI, for example in a password manager; when it is "
                          "no secret, add `secret-ok: <reason>` on that line or the line above")
    for term, pattern in patterns:
        found = list(pattern.finditer(text))
        if not found:
            continue
        if len(found) <= len(pattern.findall(public_text)):
            NOTICES.append((term, path))
            continue
        match = next((m for m in found if line_at(text, m.start()) not in public_lines), found[0])
        number = text.count("\n", 0, match.start()) + 1
        raise Refused(f"{path}:{number}{where} contains the private term \"{term}\" from "
                      f"{PRIVATE_TERMS.as_posix()}",
                      "remove it from that file (keep that fact in a project memory instead)")


def name_status(*args: str) -> list:
    fields = paths(*args, "--no-renames", "--name-status", "-z")
    return [(fields[i], fields[i + 1]) for i in range(0, len(fields) - 1, 2)]


def check_commits(patterns: list) -> None:
    """Stop on the unpushed commits unless every file they change is in a synced folder and passes
    check_content. A merge commit counts by what it adds to origin/main."""
    changes = []
    for commit in out("rev-list", "--reverse", "--no-merges", "origin/main..HEAD").split():
        changes += [(commit, *change) for change in name_status("diff-tree", "-r", "--no-commit-id", commit)]
    if out("rev-list", "--count", "--merges", "origin/main..HEAD") != "0":
        head = out("rev-parse", "HEAD")
        changes += [(head, *change) for change in name_status("diff", "origin/main...HEAD")]
    outside = sorted({path for _, _, path in changes if not in_synced(path)})
    if outside:
        raise waits_outside_synced("unpushed commits on main", outside,
                               "push those through a PR, or by hand after a look")
    for commit, status, path in changes:
        if status != "D":
            data = git("cat-file", "blob", f"{commit}:{path}").stdout
            try:
                check_content(path, data, patterns, f" in unpushed commit {commit[:7]}")
            except Refused as refused:
                raise Stop("blocked", f"{refused.problem}; nothing was pushed", refused.fix + undo_commit(commit))


def changed_in(*folders: str) -> list:
    """The changed files in these synced folders, as `git status` lists them. A new git repo of
    its own is one entry, its folder."""
    status = git("status", "--porcelain", "-z", "--no-renames", "--untracked-files=all", "--", *folders, NOT_SYNCED)
    found = [entry[3:].decode("utf-8", "replace") for entry in status.stdout.split(b"\0") if entry]
    if status.stderr:
        # `status` only warns about a folder it cannot enter and leaves its files out, yet a commit takes them as deleted
        found += paths("diff", "HEAD", "--name-only", "--no-renames", "--diff-filter=D", "-z", "--", *folders, NOT_SYNCED)
    return found


def check_working_tree(patterns: list) -> dict:
    """{path: what is wrong and its fix} of each changed file the sync does not take."""
    skipped = {}
    for path in changed_in(*SYNCED):
        file = RS / path
        try:
            try:
                os.lstat(file)  # raises for a folder that cannot be entered, which is_file() hides on some Pythons
                if file.is_file():
                    check_content(path, file.read_bytes(), patterns)
                elif (file / ".git").exists() and not file.is_symlink():
                    raise Refused(f"{path} is a git repo of its own", f"move it outside {SYNCED_TEXT}")
            except (FileNotFoundError, NotADirectoryError):
                continue  # deleted, or gone since the listing
            except OSError as error:
                raise Refused(f"{path} cannot be read ({error.strerror or error})",
                              "close the program that holds it, or give your user the right to read it")
        except Refused as refused:
            skipped[path] = f"{refused.problem}. Fix: {refused.fix}."
    return skipped


def skip_report(skipped: dict) -> str:
    """Returns "skipped N files ...", with what is wrong with the first SHOWN_SKIPS of them."""
    files = "1 file, which stays" if len(skipped) == 1 else f"{len(skipped)} files, which stay"
    listed = " ".join(f"({number}) {text}" for number, text in enumerate(list(skipped.values())[:SHOWN_SKIPS], 1))
    more = len(skipped) - SHOWN_SKIPS
    return (f"skipped {files} on this PC only: {listed}" + (f" And {more} more." if more > 0 else "")
            + " When the rest syncs, a skipped file that was moved or renamed loses its old path on origin too.")


def current_branch(git_dir: Path) -> str:
    """The branch name, also during a rebase (which detaches HEAD); empty when not on one."""
    for name in ("rebase-merge", "rebase-apply"):
        head_name = git_dir / name / "head-name"
        if head_name.is_file():
            return head_name.read_text(encoding="utf-8").strip().removeprefix("refs/heads/")
    return git("symbolic-ref", "--short", "-q", "HEAD", check=False).stdout.decode("utf-8").strip()


def operation_in_progress(git_dir: Path) -> str:
    for name, operation in OPERATIONS:
        if (git_dir / name).exists():
            return operation
    return "a merge" if paths("ls-files", "-u", "-z") else ""


def stop_for_operation(git_dir: Path) -> None:
    operation = operation_in_progress(git_dir)
    if operation == "a rebase":
        raise Stop("waits", "a rebase is in progress in RS.AI",
                   f"finish it, or undo it with `git -C \"{RS.as_posix()}\" rebase --abort`")
    if operation:
        raise Stop("waits", f"{operation} is in progress in RS.AI",
                   f"finish or abort it first; `git -C \"{RS.as_posix()}\" status` shows how")


def rebase_on_origin(git_dir: Path, skipped: dict) -> None:
    if out("rev-list", "--count", "HEAD..origin/main") == "0":
        return
    hidden = [path for path in paths("diff", "--name-only", "--no-renames", "-z", "HEAD...origin/main")
              if path.startswith(SYNCED) and not in_synced(path)]
    if hidden:
        unpushed = out("rev-list", "--count", "origin/main..HEAD") != "0"
        kept = f"; this PC's commit of {SYNCED_TEXT} stays unpushed until then" if unpushed else ""
        raise Stop("waits", f"new commits on origin/main change a .claude/ folder inside {SYNCED_TEXT} (for example "
                            f"{hidden[0]}), which can run by itself{kept}",
                   f"look at it, then pull with `git -C \"{RS.as_posix()}\" pull --rebase`; the next chat start or "
                   "end pushes this PC's changes")
    # The rebase replaces files this run still has to load: run_tree.py (loaded by the first git call) and these
    secrets_hook()
    target = checked_main()
    dirty = paths("diff", "HEAD", "--name-only", "--no-renames", "-z")
    if dirty:
        fix = "commit or discard those changes"
        if any(path in skipped for path in dirty):
            fix = "fix each skipped file as said below or discard its change, and commit or discard any other change"
        raise Stop("waits", f"origin/main has new commits, and uncommitted changes in "
                            f"{', '.join(dirty[:5])} block the pull", fix)
    try:
        rebase = git("rebase", "--no-autostash", target, check=False)
    except Stop:
        undo_rebase(git_dir)
        raise
    if rebase.returncode == 0:
        mark(PULLED)
        return
    conflicts = paths("diff", "--name-only", "-z", "--diff-filter=U")
    undo_rebase(git_dir)
    if not conflicts:
        raise git_failed(("rebase", "origin/main"), rebase)
    raise Stop("failed", f"a change from another PC conflicts with this PC's change in "
                         f"{', '.join(conflicts)}; the rebase was undone and nothing is lost",
               f"in {RS.as_posix()} run `git pull --rebase origin main`, solve the conflict, "
               "then `git push origin main`")


def undo_rebase(git_dir: Path) -> None:
    git("rebase", "--abort", check=False)
    stop_for_operation(git_dir)


def fetch_origin() -> None:
    """Fetch origin, and stop unless its main shares a history with this one."""
    if git("remote", "get-url", "origin", check=False).returncode != 0:
        raise Stop("failed", f"{RS.as_posix()} has no `origin` remote",
                   "clone RS.AI from GitHub instead of copying it, or add the remote")
    fetch = git("fetch", "-q", "origin", check=False)
    if fetch.returncode != 0:
        raise git_failed(("fetch", "origin"), fetch, passing=True)
    mark(FETCHED)
    if git("rev-parse", "--verify", "-q", "origin/main", check=False).returncode != 0:
        raise Stop("waits", "origin has no main yet, and the sync never makes the first push",
                   f"push it by hand after a look: `git -C \"{RS.as_posix()}\" push -u origin main`")
    if git("merge-base", "HEAD", "origin/main", check=False).returncode != 0:
        raise Stop("waits", "main here and main on origin share no history (for example a GitHub repo "
                            "created with a README)",
                   f"join them by hand: `git -C \"{RS.as_posix()}\" pull --rebase origin main`, "
                   "then `git push origin main`")


def exclude(path: str) -> str:
    """The pathspec that leaves out a skipped path. `git add` fails on one that names a file in an ignored folder, also to
    leave it out, but not when it starts with a wildcard: hence the brackets around the first letter."""
    if path.endswith("/"):  # a git repo of its own, which a glob would not match
        return f":(exclude,literal){path.rstrip('/')}"
    return f":(exclude,glob)[{path[0]}]{re.sub(r'([*?[])', r'[\1]', path[1:])}"  # brackets: git on Windows reads a `\` as `/`


def commit_synced(skipped: dict, patterns: list) -> None:
    """Commit the changes in the synced folders, without the skipped files. A file that disappears
    while git reads it fails `git add`, or leaves `git commit` with nothing, so each try lists the
    changes again. After a failed try the files are checked again, which refills `skipped`. The
    last failure is raised only when changes are still left after COMMIT_TRIES tries."""
    failed = None
    for attempt in range(COMMIT_TRIES + 1):
        if failed:
            again = check_working_tree(patterns)  # a file that appeared since the last check
            skipped.clear()
            skipped.update(again)
        changed = [folder for folder in SYNCED if any(path not in skipped for path in changed_in(folder))]
        if not changed:
            return
        if attempt == COMMIT_TRIES:
            raise failed
        excluded = [exclude(path) for path in skipped]
        specs = "".join(f"{spec}\0" for spec in [*changed, NOT_SYNCED, *excluded]).encode("utf-8")
        try:
            git("add", "-A", *FROM_INPUT, input=specs)
            git("commit", "-q", "-m", f"Sync {' and '.join(changed)}", *FROM_INPUT, input=specs)
            return
        except Stop as stop:
            if stop.passing:  # a git call that hit its timeout is not tried again
                raise
            failed = stop


def sync(skipped: dict, unmoved: list) -> bool:
    """One run. Fills `skipped` as check_working_tree returns it, and `unmoved` with the error of a
    failed inbox move. Returns False when it did not look at this checkout (a worktree)."""
    found = git("rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir", check=False)
    if found.returncode != 0:
        raise Stop("failed", f"{RS.as_posix()} is not a git clone",
                   "clone RS.AI from GitHub instead of copying it")
    git_dir, common_dir = (Path(line) for line in found.stdout.decode("utf-8").split("\n")[:2])
    if git_dir.resolve() != common_dir.resolve():
        return False
    branch = current_branch(git_dir)
    if branch != "main":
        if git("fetch", "-q", "origin", check=False).returncode == 0:  # fresh-code.py says how far behind it is
            mark(FETCHED)
        if changed_in(*SYNCED):
            stop_for_operation(git_dir)
            where = f"on branch {branch}" if branch else "not on a branch"
            raise Stop("waits", f"RS.AI is {where} with changes in {SYNCED_TEXT}, which sync only on main",
                       "switch RS.AI back to main when that work is done")
        return True
    stop_for_operation(git_dir)
    staged = [path for path in paths("diff", "--cached", "--name-only", "--no-renames", "-z")
              if not in_synced(path)]
    if staged:
        raise waits_outside_synced("staged changes", staged, "commit or unstage them")
    patterns = term_patterns()
    try:
        fetch_origin()
        try:
            move_inbox()
        except Exception as error:  # the inbox is outside the synced folders, so the rest still syncs
            unmoved.append(error)
    finally:  # also without a network, so that run's report names the skipped files too
        skipped.update(check_working_tree(patterns))
    check_commits(patterns)
    commit_synced(skipped, patterns)
    rebase_on_origin(git_dir, skipped)
    if out("rev-list", "--count", "origin/main..HEAD") != "0":
        check_commits(patterns)
        push = git("push", "-q", "origin", "main", check=False)
        if push.returncode != 0:
            raise git_failed(("push", "origin", "main"), push, passing=True)
    return True


def take_lock():
    """The lock file, open and locked by this process, or None when another run holds it.
    The operating system releases the lock when the process ends, so a crash leaves none."""
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    handle = open(LOCK, "a+b")
    try:
        handle.seek(0)
        if os.name == "nt":
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError:
        handle.close()
        return None


def release(handle) -> None:
    if os.name == "nt":
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    handle.close()


def run_in_progress() -> bool:
    handle = take_lock()
    if handle is None:
        return True
    release(handle)
    return False


def while_busy(action, tries: int = 10, pause: float = 0.1):
    """Run `action`, trying again for about a second while Windows says another process has the file open: a chat start
    or a test that reads the status file blocks a delete or replace of it (WinError 32 or 5). The last error raises."""
    for attempt in range(tries):
        try:
            return action()
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(pause)


def write_whole(path: Path, text: str, newline: str = None) -> None:
    """Write `path` through a temp file, so a reader sees the old or the new text, never an empty file."""
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        with open(temp, "w", encoding="utf-8", newline=newline) as file:
            file.write(text)
        while_busy(lambda: os.replace(temp, path))
    finally:
        temp.unlink(missing_ok=True)


def remove(path: Path) -> None:
    while_busy(lambda: path.unlink(missing_ok=True))


def read_inbox() -> str:
    """Read the local inbox without changing its line endings."""
    try:
        with INBOX.open("r", encoding="utf-8", newline="") as file:
            return file.read()
    except UnicodeDecodeError:
        raise Stop("blocked", f"{INBOX.as_posix()} is not UTF-8 text, so no inbox item was moved",
                   "save that file as UTF-8")


def inbox_blocks(text: str) -> list:
    """Split the inbox into item blocks (a `- ` line and its indented lines) and single other lines."""
    # not splitlines(): that also splits on U+2028 and the like, which pasted text can hold
    lines = re.findall(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+", text)
    blocks, index = [], 0
    while index < len(lines):
        end = index + 1
        if lines[index].startswith("- "):
            while end < len(lines) and lines[end].startswith((" ", "\t")):
                end += 1
        blocks.append("".join(lines[index:end]))
        index = end
    return blocks


def project_names() -> set:
    """Direct project folder names and `Lokale map:` names, case-folded for matching."""
    rules = sync_rules()
    names = {name.casefold() for name in rules.project_links(RS / "projects")}
    for folder in (RS / "projects").iterdir():
        if folder.is_dir() and folder.name.lower() != "work" and not rules.WORK_FOLDER.match(folder.name):
            names.add(folder.name.casefold())
    return {name for name in names if name}  # an empty one, from a blank `Lokale map:` name, matches a blank project


def item_destination(block: str, pc: str, names: set) -> tuple:
    """The destination and canonical text of an own-project item, or (None, "") for a local-only line."""
    match = re.match(r"- (\d{4}-\d{2}-\d{2}) · ([^·\r\n]+?) ·", block)
    if not match:
        return None, ""
    try:
        day = datetime.strptime(match.group(1), "%Y-%m-%d")
    except ValueError:
        return None, ""
    project = match.group(2).strip().casefold()
    own = any(project == name or (project.startswith(name) and project[len(name):len(name) + 1].isspace())
              for name in names)
    if not own:
        return None, ""
    canonical = block.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n") + "\n"
    import hashlib  # only for an own-project item
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
    path = RS / "projects" / "claude-improvement" / "inbox" / f"{day:%Y%m%d}-{pc}-{digest}.md"
    return path, canonical


def inbox_pc(text: str) -> str:
    """The `PC:` name, else the computer's name, made safe for a portable file name."""
    found = re.search(r"(?<![^\r\n])PC:[ \t]*(\S+)", text)  # at a line start, also after a lone CR
    if found:
        name = found.group(1)
    else:
        import socket  # only when the inbox has no PC name
        name = socket.gethostname()
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-")[:40].strip(".-")
    return safe or "pc"


def write_item(path: Path, text: str) -> None:
    """Write an inbox item unless the file has it. Different bytes are a collision, never an overwrite."""
    if path.exists():
        if not path.is_file() or path.read_bytes() != text.encode("utf-8"):
            raise Stop("blocked", f"{path.relative_to(RS).as_posix()} already has different text, so its inbox "
                       "line stays", "keep one version after a look, then run the sync again")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    write_whole(path, text, newline="")


def move_inbox() -> None:
    """Write own-project items to one file each, then remove their blocks from a fresh inbox read."""
    if not (CLAUDE_HOME / "rules" / "rs-ai").is_dir() or not INBOX.is_file():
        return
    text = read_inbox()
    blocks = inbox_blocks(text)
    if not any(block.startswith("- ") for block in blocks):
        return
    pc, names = inbox_pc(text), project_names()
    moves = {}
    for block in blocks:
        if block.startswith("- "):
            path, canonical = item_destination(block, pc, names)
            if path is not None:
                moves[block] = (path, canonical)
    if not moves:
        return
    written = set()
    try:
        for block, (path, canonical) in moves.items():
            write_item(path, canonical)
            written.add(block)
    finally:  # also when a later item fails: the run goes on, so a written file is pushed
        if written:
            kept = [block for block in inbox_blocks(read_inbox()) if block not in written]
            write_whole(INBOX, "".join(kept), newline="")


def mark(path: Path) -> None:
    write_whole(path, f"{time.time()}\n")


def last_status() -> str:
    """The last problem a run wrote, or "" when there is none. A run may delete the file at any moment."""
    try:
        return while_busy(lambda: STATUS.read_text(encoding="utf-8", errors="replace")).strip()
    except FileNotFoundError:
        return ""


def remember(stop: Stop, skipped: dict, unmoved: list) -> None:
    line = f"{stop} It also {skip_report(skipped)}" if skipped else str(stop)
    line += "".join(f" Moving the inbox also failed: {error}" for error in unmoved)
    # A skipped file or a failed inbox move is reported at once, so the stop goes with it.
    if stop.passing and not skipped and not unmoved and not PENDING.is_file():
        write_whole(PENDING, line + "\n")
    else:
        write_whole(STATUS, line + "\n")
    print(line, file=sys.stderr)


def report_skipped(skipped: dict) -> None:
    """The report of a run that synced everything but the skipped files."""
    line = (f"RS.AI {SYNCED_TEXT} sync ({datetime.now():%Y-%m-%d %H:%M}) {skip_report(skipped)} "
            "Everything else did sync. Tell the user.")
    write_whole(STATUS, line + "\n")
    print(line, file=sys.stderr)


def note_once(key: str, note: str) -> None:
    """Add a note for the next chat start, once per key. Call it while holding the lock."""
    if TOLD.is_file() and key in TOLD.read_text(encoding="utf-8").splitlines():
        return
    with NOTICE.open("a", encoding="utf-8") as notes:
        notes.write(note + "\n")
    with TOLD.open("a", encoding="utf-8") as told:
        told.write(key + "\n")
    print(note, file=sys.stderr)


def note_terms_on_origin() -> None:
    """Add a note for each private term that is already on origin, once per term and file."""
    for term, path in dict.fromkeys(NOTICES):
        note_once(f"{term}\t{path}",
                  f"RS.AI {SYNCED_TEXT} sync note: the private term \"{term}\" is already on GitHub in "
                  f"{path}, so the sync did not stop it. Fix: remove it from that file. Tell the user.")


def wait_for_lock():
    """The lock, after waiting up to LOCK_WAIT_SECONDS for the run that holds it, or None.
    So a chat-end run that starts during another run still commits what that run missed."""
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while (handle := take_lock()) is None:
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.1)  # fresh-code.py waits for the run, and the holder is often about to end
    return handle


def run() -> int:
    if OFF_SWITCH.is_file():
        print(f"The sync of {SYNCED_TEXT} is off. Delete {OFF_SWITCH.as_posix()} to turn it on.")
        return 0
    handle = wait_for_lock()
    if handle is None:
        print(f"RS.AI {SYNCED_TEXT} sync failed: another run held the lock for over {LOCK_WAIT_SECONDS} s, "
              f"so nothing was synced. Fix: run `python \"{SCRIPT.as_posix()}\" run` again.", file=sys.stderr)
        return 1
    skipped, unmoved = {}, []
    try:
        synced = sync(skipped, unmoved)
        if unmoved:
            raise unmoved.pop()
        if synced:
            remove(PENDING)
            if skipped:
                report_skipped(skipped)
            else:
                remove(STATUS)
        return 0
    except Stop as stop:
        remember(stop, skipped, unmoved)
    except Exception as error:
        remember(Stop("failed", f"{type(error).__name__}: {error}", by_hand()), skipped, unmoved)
    finally:
        try:
            note_terms_on_origin()
        finally:
            release(handle)
    return 1


def report_and_start() -> None:
    """Print the last problem and any new note, and start a run that outlives this hook."""
    if OFF_SWITCH.is_file():  # no run will clear a problem left from before, so say nothing about it
        return
    if last := last_status():
        print(f"The last sync run reported: {last} A new sync run is under way; once one has nothing to "
              "report, chat starts no longer show this.")
    handle = take_lock()
    if handle is None:
        return
    try:
        if NOTICE.is_file():
            print(NOTICE.read_text(encoding="utf-8", errors="replace").strip())
            NOTICE.unlink()
    finally:
        release(handle)
    start_run()


def start_run():
    """Start a run that outlives this hook, and return its process (None when the sync is off)."""
    if OFF_SWITCH.is_file():
        return None
    command = [sys.executable, "-I", str(SCRIPT), "run"]
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                 cwd=CLAUDE_HOME)
    if os.name != "nt":
        return subprocess.Popen(command, start_new_session=True, **quiet)
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        return subprocess.Popen(command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **quiet)
    except OSError as error:
        process = subprocess.Popen(command, creationflags=flags, **quiet)
        # Without the lock the note waits: the next start that gets it writes the note.
        handle = take_lock()
        if handle is None:
            return process
        try:
            note_once("breakaway",
                      f"RS.AI {SYNCED_TEXT} sync note: Windows did not let the sync start outside the job "
                      f"that Claude Code ends when it closes ({error}), so a run at chat end can stop halfway. "
                      f"Fix: check with `git -C \"{RS.as_posix()}\" status` that the last chat's changes went "
                      f"out, and look at `start_run` in {SCRIPT.as_posix()}. Tell the user.")
        finally:
            release(handle)
        return process


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if sys.argv[1:] == ["run"]:
        sys.exit(run())
    if sys.argv[1:] == ["start"]:
        start_run()
        sys.exit(0)
    report_and_start()
