"""Keep RS.AI's synced folders, me/ and projects/, the same on every PC, through git.

sync-rules.py starts this at the start of every chat (`report_and_start`) on every PC.
It prints the last problem, if
there was one, and starts a run as a detached process, so the chat starts at once.
A SessionEnd hook starts a run the same way at the end of every chat
(`python me-sync.py start`), so the changes of a PC's last chat go out at once. It
prints nothing, because Claude Code drops a SessionEnd hook's output.
To see a run in the foreground:  python me-sync.py run

The sync never runs while settings/me-sync.off is there: a copy of RS.AI that must not
commit or push by itself ships with that file, and deleting it turns the sync on.

The synced folders are listed once, in SYNCED. One rule keeps it safe: the sync moves
only those folders. Every file in what it would push or pull must be under one of them,
or it waits for me. So it never moves the hooks, rules, commands or settings that run by
themselves, and a .claude/ folder inside a synced folder waits too (NOT_SYNCED); a
script in projects/ runs only when I run it. It never makes the first push, never
force-pushes and never stashes.

A run, in the RS.AI checkout (a worktree of it is skipped):
1. On another branch than `main` it does nothing, unless a synced folder has changes:
   then it waits. On `main` it waits while a merge, rebase, cherry-pick or revert is in
   progress, or while files outside the synced folders are staged.
2. Fetches origin. Without a `main` on origin, or without a shared history, it waits.
3. Checks every version of a synced file that would leave this PC (unpushed commits and
   the working tree): it must be UTF-8 text of at most MAX_TEXT_BYTES, or an image under
   projects/ (IMAGES, at most MAX_IMAGE_BYTES, its bytes matching its extension), no folder
   may be a git repo of its own, and it may not add a term from
   ~/.rs-ai/private-terms.txt (optional, UTF-8, one term per line, never in
   git). A term matches as a whole word or phrase in any case, also across a line break.
   A term that is already on origin in that file does not block; it is told once. It may
   not add a line that check-hardcoded-secrets.py, the hook that guards each Write and
   Edit, takes for a secret either. A changed file in the working tree that fails a check
   is skipped: it stays on this PC and the rest goes on. One in an unpushed commit stops
   the run.
4. Commits the changes in the synced folders, without the skipped files, and nothing else.
   A file that disappears during a run, such as another program's temp file, does not fail
   it: a `git add` or `git commit` that fails is tried again, COMMIT_TRIES times in all.
5. Rebases on origin/main when another PC pushed, if every incoming file is in a synced
   folder and no other uncommitted change is in the way. A conflict undoes the rebase.
6. Checks the outgoing commits again, then pushes main.

Only one run works at a time (a file lock). A run that finds the lock taken waits up to
LOCK_WAIT_SECONDS for it, so a chat end during another run still commits what that run
missed; after that it ends, and the next chat start picks up what is left.

Git runs without prompts (no terminal prompt, no askpass, and without a console ssh
cannot ask), so a run never opens a sign-in window. A problem becomes one line with
its fix in ~/.rs-ai/me-sync.txt, which the next chat start prints for
Claude to pass on, marked as the last run's report. A network problem or a push race
is written there only when the next run fails too, unless the run also skips a file. The line also names the skipped files
(SHOWN_SKIPS of them, then how many more), each with its fix. A run that works and skips
nothing removes the line.
A note (a term already on origin, or a run Windows would not start outside Claude
Code's job) is printed at one chat start only.

The state files, the private terms and the inbox live in ~/.rs-ai.

Changes pulled from another PC reach the rules at the next chat start: sync-rules.py
copies me/ into ~/.claude/rules/rs-me, and Claude Code loads that copy in the chat after.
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
NOT_SYNCED = ":(glob,exclude)**/.claude/**"
SCRIPT = Path(__file__).resolve()
RS = SCRIPT.parent.parent
OFF_SWITCH = RS / "settings" / "me-sync.off"  # while this file is there the sync never runs
CLAUDE_HOME = Path.home() / ".claude"
STATE_HOME = Path.home() / ".rs-ai"  # this PC's RS.AI files that are not in git: the sync state, the private terms, the inbox
STATUS = STATE_HOME / "me-sync.txt"
PENDING = STATE_HOME / "me-sync-pending.txt"
NOTICE = STATE_HOME / "me-sync-note.txt"
TOLD = STATE_HOME / "me-sync-told.txt"
LOCK = STATE_HOME / "me-sync.lock"
PRIVATE_TERMS = STATE_HOME / "private-terms.txt"
# Screenshots Claude makes while it tests one of my projects. An image gets no term or secret
# check, so only these types, only under projects/, and only when its first bytes match its type.
IMAGES = {".png": (b"\x89PNG\r\n\x1a\n",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",),
          ".webp": (b"RIFF",)}
MAX_IMAGE_BYTES = 1_000_000
MAX_TEXT_BYTES = 50_000_000  # GitHub warns over 50 MiB and refuses a push with a file over 100 MiB
SHOWN_SKIPS = 5  # skipped files the report names
FROM_INPUT = ("--pathspec-from-file=-", "--pathspec-file-nul")  # a long list of skipped files does not fit a command line
GIT_TIMEOUT_SECONDS = 120
COMMIT_TRIES = 3
LOCK_WAIT_SECONDS = 60
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
if os.environ.pop("RS_STAGE_ITEM", None):  # the end of an autopilot's stage chat: its check on a push to main
    os.environ["GIT_CONFIG_KEY_0"] = "rsai.nothing"  # (`chat_settings` of scripts/autopilot/autopilot.py) is not for this sync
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


class Stop(Exception):
    """Ends a run with one line for the next chat start. `passing` marks a problem that
    may go away by itself (network, push race): it is written only when it happens twice,
    or at once when the run also skips a file."""

    def __init__(self, kind: str, problem: str, fix: str, passing: bool = False):
        super().__init__(f"RS.AI {SYNCED_TEXT} sync {kind} ({datetime.now():%Y-%m-%d %H:%M}): "
                         f"{problem}. Fix: {fix}. Tell the user.")
        self.passing = passing


class Refused(Exception):
    """A version of a file that the sync does not take: what is wrong with it, and how to fix that."""

    def __init__(self, problem: str, fix: str):
        super().__init__(problem)
        self.problem, self.fix = problem, fix


@functools.cache
def run_tree():
    """`run_tree` of scripts/run_tree.py, loaded once: a fetch or push that hangs in git's remote helper must end at the
    timeout, or the run keeps the lock and never reports it."""
    spec = importlib.util.spec_from_file_location("run_tree", SCRIPT.parent.parent / "scripts" / "run_tree.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.run_tree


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
    problem = f"`git {' '.join(args)}` failed: {' / '.join(lines[-3:])[:300]}"
    if AUTH_ERROR.search(stderr):
        return Stop("failed", problem, f"run `git -C \"{RS.as_posix()}\" fetch origin` in a terminal "
                                       "and sign in to GitHub when asked")
    return Stop("failed", problem, by_hand(), passing)


def by_hand() -> str:
    return f"run `python \"{SCRIPT.as_posix()}\" run` in a terminal to see the problem in full"


def in_synced(path: str) -> bool:
    return path.startswith(SYNCED) and "/.claude/" not in path


def waits_outside_synced(where: str, outside: list, fix: str, more: str = "") -> Stop:
    files = "1 file" if len(outside) == 1 else f"{len(outside)} files"
    return Stop("waits", f"{where} touch files outside {SYNCED_TEXT} ({files}, for example {outside[0]}), "
                         f"and the sync moves only {SYNCED_TEXT}{more}", fix)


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
    spec = importlib.util.spec_from_file_location("check_hardcoded_secrets",
                                                  SCRIPT.parent / "check-hardcoded-secrets.py")
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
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
    as it is and once with its note lines written as .env lines."""
    hook = secrets_hook()
    kind = hook.kind_of(path)
    found = {}
    lines = text.split("\n")
    texts = [text] if kind else [text, "\n".join(as_key_value(line, hook) for line in lines)]
    for scanned in texts:
        for number, label, key in hook.find_violations(scanned, kind or "env"):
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


def check_content(path: str, data: bytes, patterns: list, where: str = "") -> None:
    """Raise Refused when this version of a synced file is not UTF-8 text or an allowed image, is
    over MAX_IMAGE_BYTES or MAX_TEXT_BYTES, has a private term more often than the version on
    origin, or adds a line that looks like a secret. A term that origin already has becomes a
    note. `where` follows the path in the problem."""
    if is_image(path, data):
        if len(data) > MAX_IMAGE_BYTES:
            raise Refused(f"{path}{where} is an image of {len(data):,} bytes, over the "
                          f"{MAX_IMAGE_BYTES:,} the sync takes",
                          "make it smaller (crop it, or save it as JPEG) or keep it outside projects/")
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
    return [entry[3:] for entry in paths("status", "--porcelain", "-z", "--no-renames", "--untracked-files=all",
                                         "--", *folders, NOT_SYNCED)]


def check_working_tree(patterns: list) -> dict:
    """{path: what is wrong and its fix} of each changed file the sync does not take."""
    skipped = {}
    for path in changed_in(*SYNCED):
        file = RS / path
        try:
            if file.is_file():
                try:
                    data = file.read_bytes()
                except FileNotFoundError:
                    continue  # gone since the listing
                check_content(path, data, patterns)
            elif (file / ".git").exists() and not file.is_symlink():
                raise Refused(f"{path} is a git repo of its own", f"move it outside {SYNCED_TEXT}")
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
    outside = [path for path in paths("diff", "--name-only", "--no-renames", "-z", "HEAD...origin/main")
               if not in_synced(path)]
    if outside:
        unpushed = out("rev-list", "--count", "origin/main..HEAD") != "0"
        kept = f"; this PC's commit of {SYNCED_TEXT} stays unpushed until then" if unpushed else ""
        raise waits_outside_synced("new commits on origin/main", outside,
                                   f"look at them, then pull with `git -C \"{RS.as_posix()}\" pull --rebase`; "
                                   "the next chat start or end pushes this PC's changes", kept)
    dirty = paths("diff", "HEAD", "--name-only", "--no-renames", "-z")
    if dirty:
        fix = "commit or discard those changes"
        if any(path in skipped for path in dirty):
            fix = "fix each skipped file as said below or discard its change, and commit or discard any other change"
        raise Stop("waits", f"another PC pushed changes, and uncommitted changes in "
                            f"{', '.join(dirty[:5])} block the pull", fix)
    try:
        rebase = git("rebase", "--no-autostash", "origin/main", check=False)
    except Stop:
        undo_rebase(git_dir)
        raise
    if rebase.returncode == 0:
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


def sync(skipped: dict) -> bool:
    """One run. Fills `skipped` as check_working_tree returns it. Returns False when it did not
    look at this checkout (a worktree)."""
    found = git("rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir", check=False)
    if found.returncode != 0:
        raise Stop("failed", f"{RS.as_posix()} is not a git clone",
                   "clone RS.AI from GitHub instead of copying it")
    git_dir, common_dir = (Path(line) for line in found.stdout.decode("utf-8").split("\n")[:2])
    if git_dir.resolve() != common_dir.resolve():
        return False
    branch = current_branch(git_dir)
    if branch != "main":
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


def write_whole(path: Path, text: str) -> None:
    """Write `path` through a temp file, so a reader sees the old or the new text, never an empty file."""
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        temp.write_text(text, encoding="utf-8")
        while_busy(lambda: os.replace(temp, path))
    finally:
        temp.unlink(missing_ok=True)


def remove(path: Path) -> None:
    while_busy(lambda: path.unlink(missing_ok=True))


def last_status() -> str:
    """The last problem a run wrote, or "" when there is none. A run may delete the file at any moment."""
    try:
        return while_busy(lambda: STATUS.read_text(encoding="utf-8", errors="replace")).strip()
    except FileNotFoundError:
        return ""


def remember(stop: Stop, skipped: dict) -> None:
    line = f"{stop} It also {skip_report(skipped)}" if skipped else str(stop)
    # A skipped file is reported at once, so the stop goes with it.
    if stop.passing and not skipped and not PENDING.is_file():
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
        time.sleep(1)
    return handle


def run() -> int:
    if OFF_SWITCH.is_file():
        print(f"The sync of {SYNCED_TEXT} is off. Delete {OFF_SWITCH.as_posix()} to turn it on.")
        return 0
    handle = wait_for_lock()
    if handle is None:
        return 0
    skipped = {}
    try:
        if sync(skipped):
            remove(PENDING)
            if skipped:
                report_skipped(skipped)
            else:
                remove(STATUS)
        return 0
    except Stop as stop:
        remember(stop, skipped)
    except Exception as error:
        remember(Stop("failed", f"{type(error).__name__}: {error}", by_hand()), skipped)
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


def start_run() -> None:
    """Start a run that outlives this hook."""
    if OFF_SWITCH.is_file():
        return
    command = [sys.executable, "-I", str(SCRIPT), "run"]
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                 cwd=CLAUDE_HOME)
    if os.name != "nt":
        subprocess.Popen(command, start_new_session=True, **quiet)
        return
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **quiet)
    except OSError as error:
        subprocess.Popen(command, creationflags=flags, **quiet)
        # Without the lock the note waits: the next start that gets it writes the note.
        handle = take_lock()
        if handle is None:
            return
        try:
            note_once("breakaway",
                      f"RS.AI {SYNCED_TEXT} sync note: Windows did not let the sync start outside the job "
                      f"that Claude Code ends when it closes ({error}), so a run at chat end can stop halfway. "
                      f"Fix: check with `git -C \"{RS.as_posix()}\" status` that the last chat's changes went "
                      f"out, and look at `start_run` in {SCRIPT.as_posix()}. Tell the user.")
        finally:
            release(handle)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if sys.argv[1:] == ["run"]:
        sys.exit(run())
    if sys.argv[1:] == ["start"]:
        start_run()
        sys.exit(0)
    report_and_start()
