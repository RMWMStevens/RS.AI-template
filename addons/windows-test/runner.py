"""The Windows test of RS.AI's PRs, on the PC (addons/windows-test/README.md). A task starts this file every 5 minutes as
git holds it in CHECKED, the commit of origin/main that passed scripts/main_check.py (setup.py), so no file of the
checkout and no unchecked commit is ever run. One run tests one thing after another: main when this PC never tested it,
then the open PRs with no result, the longest published first. It posts the commit status `Windows test`. A PR's code
runs only inside Windows Sandbox, and what comes out of the sandbox is data. One sandbox serves all tests and stays on
after a run.

    pythonw -I -c "{the start code of setup.py}" {the RS.AI folder}
"""
import collections
import ctypes
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import time
import traceback
import types
import urllib.request
import zipfile
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

CONTEXT = "Windows test"  # the commit status
LABEL = "windows-test-again"  # on a PR: test its head again
REFS = "refs/windows-test/"  # the output of a test that did not pass; the only references this file writes
ADDON = "addons/windows-test"
WORK = Path.home() / ".rs-ai" / "windows-test"
MEMORY_MB = 4096
RUNS = 8
TIMEOUT = 40 * 60  # seconds without a result before the sandbox is stopped
SETUP_TIMEOUT = 10 * 60
CLEAN_TIMEOUT = 5 * 60  # seconds for the sandbox to remove what a test left
PING_TIMEOUT = 60  # seconds for a running sandbox to answer
START_FOR = 60 * 60  # seconds in which a run starts tests: the task ends it after 2 hours
SETTLE = 2 * 60  # seconds a PR has been published before its test starts: one can go back to draft at once
POSTED_FOR = 5 * 60  # seconds a later run leaves a head with a result alone: GitHub's list can still show it without one
# Seconds a run stays after a try that broke off or an error. A held start runs when it ends: without the wait, a short
# problem on the PC would use up all TRIES at once.
RETRY_AFTER = 5 * 60
POLL = 5  # seconds between two looks
TRIES = 3  # runs that broke off for one head, before its status is `error`
RETRY_DOWNLOAD = 6 * 3600  # seconds before a tool with a wrong checksum, or one that did not unpack, is tried again
UNPACK_TIMEOUT = 10 * 60
UNPACKED = ".unpacked"  # in a tool's folder when it is complete, with the checksum of its archive
STOP_FOR_GAMES = "stop-for-games.on"  # in WORK: a full-screen program stops the sandbox
CODE_LIMIT = 10 * 2**20  # bytes of the files the sandbox gets
READ_LIMIT = 5 * 2**20  # bytes of a file of the sandbox that is read
KEEP_HEAD, KEEP_TAIL = 50_000, 150_000  # bytes of a saved output file
LOG_LIMIT = 200_000
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WAIT_GAME = "waits: a full-screen program is open"
WAIT_SANDBOX = "waits: a sandbox is open"
TESTING_MAIN = "failed; testing main too"
OUTPUT_FILES = ("suite.txt", "run_pii_fixtures.txt", "run_secrets_fixtures.txt", "steps.txt", "git.txt", "result.json")
FIXTURES = {"pii": "hooks/tests/run_pii_fixtures.py", "secrets": "hooks/tests/run_secrets_fixtures.py"}
# A window that covers a screen is a game or a video, unless it is one of these or see-through
SHELL_CLASSES = ("Progman", "WorkerW", "Shell_TrayWnd", "Windows.UI.Core.CoreWindow")
WS_CAPTION = 0x00C00000
OVERLAY = 0x00000020 | 0x00000080 | 0x00080000 | 0x08000000  # WS_EX_TRANSPARENT, TOOLWINDOW, LAYERED, NOACTIVATE
GRACE = 10  # seconds that something must stay full screen: an overlay can flash a window over the whole screen
SIGNALS = {2: "busy: a full-screen program or presentation settings", 3: "a Direct3D full-screen program",
           4: "presentation mode"}  # Windows' own signals that count (pc.FULL_SCREEN)

pc = None  # scripts/autopilot/pc.py of CHECKED, loaded on Windows
CHECKED = globals().get("CHECKED", "")  # the commit of main this run takes; the task's start gives it


class Stop(Exception):
    """Why this run cannot test now. The text is ours, so it may go into a status."""


# How one test ended. `failed`: the test files that failed; `number`: the test's number in its sandbox
Outcome = collections.namedtuple("Outcome", "state description url failed number", defaults=(None, (), 0))


def log(text):
    """A line of the log, which stays under LOG_LIMIT."""
    WORK.mkdir(parents=True, exist_ok=True)
    path = WORK / "log.txt"
    if path.is_file() and path.stat().st_size > LOG_LIMIT:
        path.write_bytes(path.read_bytes()[-LOG_LIMIT // 2:])
    with path.open("a", encoding="utf-8") as file:
        file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")


# --- git and gh ------------------------------------------------------------------------------------------------------

def run(args, timeout=120, env=None, data=None):
    """A program without a window; `data`: bytes for its input. Returns (exit code, stdout bytes, stderr text)."""
    done = subprocess.run(args, capture_output=True, timeout=timeout, env=env, creationflags=NO_WINDOW,
                          **({"input": data} if data is not None else {"stdin": subprocess.DEVNULL}))
    return done.returncode, done.stdout, done.stderr.decode("utf-8", "replace").strip()


def git_bytes(rs, *args, env=None, data=None):
    code, out, err = run(["git", "-C", str(rs), *args], 300, env=env, data=data)
    if code:
        raise RuntimeError(f"git {args[0]} failed ({code}): {err[:300]}")
    return out


def git(rs, *args, env=None, data=None):
    return git_bytes(rs, *args, env=env, data=data).decode("utf-8", "replace").strip()


def show(rs, path):
    """A file as git holds it in CHECKED."""
    return git_bytes(rs, "show", f"{CHECKED}:{path}")


def exists(rs, sha, path):
    """Whether the commit or tree `sha` holds the file."""
    return run(["git", "-C", str(rs), "cat-file", "-e", f"{sha}:{path}"])[0] == 0


def checked(rs):
    """The newest commit of origin/main that this computer may take, else the last one that passed."""
    module = types.ModuleType("rs_main_check")
    exec(compile(show(rs, "scripts/main_check.py"), "main_check.py", "exec"), module.__dict__)
    return module.newest_or_last(rs)


def gh(*args):
    code, out, err = run(["gh", *args], 90)
    if code:
        raise RuntimeError(f"gh {' '.join(args[:2])} failed: {err[:300]}")
    return out.decode("utf-8", "replace")


def repo_of(rs):
    """`owner/name` of the origin, which must be a repo of the account in settings/github-owner.txt."""
    url = git(rs, "remote", "get-url", "origin")
    match = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", url)
    owner = show(rs, "settings/github-owner.txt").decode("utf-8-sig").strip()
    if not match or not owner or match[1].lower() != owner.lower():
        raise RuntimeError(f"the origin {url} is not a repo of the account in settings/github-owner.txt")
    return f"{match[1]}/{match[2]}", owner


def open_prs(slug):
    return json.loads(gh("pr", "list", "--repo", slug, "--state", "open", "--limit", "100", "--json",
                         "number,headRefOid,baseRefName,isDraft,isCrossRepository,author,labels,files,statusCheckRollup"))


def post(slug, sha, state, description, url=None):
    """Sets the commit status on `sha`."""
    args = ["api", "-X", "POST", f"repos/{slug}/statuses/{sha}", "-f", f"state={state}", "-f", f"context={CONTEXT}",
            "-f", f"description={description[:140]}"]
    gh(*args, *(["-f", f"target_url={url}"] if url else []))


# --- Which PR --------------------------------------------------------------------------------------------------------

def head_result(pr):
    """The state of the `Windows test` status of the PR's head, "" when it has none."""
    return next((str(c.get("state") or "").upper() for c in pr.get("statusCheckRollup") or []
                 if c.get("context") == CONTEXT), "")


def labelled(pr):
    return any(label.get("name") == LABEL for label in pr.get("labels") or [])


def wants_test(pr, owner):
    """A published PR of your account on main, not from a fork: one that changes a file that is not `.md` and has no
    result for its head, one whose head is `pending` (a run that broke off), or one with the label that asks for a
    test."""
    files = pr.get("files") or []
    changes_code = len(files) >= 100 or any(not f["path"].lower().endswith(".md") for f in files)  # gh lists 100 at most
    return (not pr.get("isDraft") and pr.get("baseRefName") == "main" and pr.get("isCrossRepository") is False
            and ((pr.get("author") or {}).get("login") or "").lower() == owner.lower()
            # the label and its `pending` count alone: gh names only the new path of a file renamed to `.md`
            and (labelled(pr) or head_result(pr) == "PENDING" or (changes_code and head_result(pr) in ("", "EXPECTED"))))


def published_times(slug):
    """{number: when the open PR was last published, in seconds since 1970}: the last time it left draft, else when it was
    opened. `gh pr list` has no field for this."""
    owner, name = slug.split("/")
    query = ("query($owner:String!,$name:String!){repository(owner:$owner,name:$name){pullRequests(states:OPEN,first:100,"
             "orderBy:{field:CREATED_AT,direction:DESC}){nodes{number createdAt timelineItems(last:1,"
             "itemTypes:READY_FOR_REVIEW_EVENT){nodes{... on ReadyForReviewEvent{createdAt}}}}}}}")
    answer = json.loads(gh("api", "graphql", "-f", f"query={query}", "-f", f"owner={owner}", "-f", f"name={name}"))
    return {pr["number"]: datetime.fromisoformat((pr["timelineItems"]["nodes"] or [pr])[-1]["createdAt"]).timestamp()
            for pr in answer["data"]["repository"]["pullRequests"]["nodes"]}


def in_turn(slug, prs):
    """The PRs whose test may start, the longest published first: those published SETTLE seconds ago or longer."""
    if not prs:
        return []
    times, latest = published_times(slug), time.time() - SETTLE
    return sorted((pr for pr in prs if times.get(pr["number"], latest + 1) <= latest),
                  key=lambda pr: (times[pr["number"]], pr["number"]))


# --- What the sandbox gets -------------------------------------------------------------------------------------------

def goes_along(path):
    """Whether the sandbox gets the file: everything but the notes of projects/ that the suite needs none of."""
    name = path.rsplit("/", 1)[-1].lower()
    return not path.startswith("projects/") or (name.startswith("readme") and name.endswith(".md"))


def small_tree(rs, tree):
    """The tree with only the files of `goes_along`. Raises Stop when they are over CODE_LIMIT."""
    entries, size = [], 0
    for line in git_bytes(rs, "ls-tree", "-r", "-z", "-l", tree).split(b"\0"):
        if not line:
            continue
        meta, path = line.split(b"\t", 1)
        mode, _, sha, length = meta.split()
        if goes_along(path.decode("utf-8", "replace")):
            entries.append(mode + b" " + sha + b"\t" + path + b"\0")
            size += 0 if length == b"-" else int(length)
    if size > CODE_LIMIT:
        raise Stop(f"the code for the sandbox is over {CODE_LIMIT // 2**20} MB")
    WORK.mkdir(parents=True, exist_ok=True)
    index = WORK / "index"
    index.unlink(missing_ok=True)
    env = dict(os.environ, GIT_INDEX_FILE=str(index))  # an index of our own: the checkout's stays as it is
    git(rs, "update-index", "-z", "--index-info", env=env, data=b"".join(entries))
    small = git(rs, "write-tree", env=env)
    index.unlink()
    return small


def commit(rs, tree, parents, message):
    """A commit that no branch points at. Fixed name and date, so the same tree gives the same commit."""
    env = dict(os.environ, GIT_AUTHOR_NAME="RS.AI Windows test", GIT_AUTHOR_EMAIL="windows-test@example.invalid",
               GIT_AUTHOR_DATE="2000-01-01T00:00:00Z", GIT_COMMITTER_NAME="RS.AI Windows test",
               GIT_COMMITTER_EMAIL="windows-test@example.invalid", GIT_COMMITTER_DATE="2000-01-01T00:00:00Z")
    return git(rs, "commit-tree", tree, *[arg for parent in parents for arg in ("-p", parent)], "-m", message, env=env)


def merged_tree(rs, main, head):
    """The tree of `head` merged into `main`, without a checkout; None when they conflict."""
    code, out, err = run(["git", "-C", str(rs), "merge-tree", "--write-tree", "--no-messages", main, head], 300)
    if code == 1:
        return None
    if code:
        raise RuntimeError(f"git merge-tree failed ({code}): {err[:300]}")
    return out.decode("utf-8").split()[0]


def bundle(rs, main, tree, path):
    """Writes the code for the sandbox to `path`: two commits, main and what is tested, without history."""
    base = commit(rs, small_tree(rs, f"{main}^{{tree}}"), [], "main")
    head = commit(rs, small_tree(rs, tree), [base], "test")
    ref = "refs/windows-test-work/head"
    git(rs, "update-ref", ref, head)
    try:
        git(rs, "bundle", "create", "-q", str(path), ref)
    finally:
        git(rs, "update-ref", "-d", ref)


# --- Git and Python, unpacked on the PC ------------------------------------------------------------------------------

def file_hash(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def download(url, path):
    with urllib.request.urlopen(url, timeout=120) as source, path.open("wb") as target:
        shutil.copyfileobj(source, target)


def remove(path):
    """Removes a file or folder of WORK, also what is read-only, as Git's files are. What cannot go stays for later."""
    def writable(function, name, _):
        try:
            os.chmod(name, stat.S_IWRITE)
            function(name)
        except OSError as error:
            log(f"{name} could not be removed: {error}")

    if path.is_dir() and not is_link(path):
        shutil.rmtree(path, **{"onexc" if sys.version_info >= (3, 12) else "onerror": writable})
    elif os.path.lexists(path):
        try:
            path.unlink()
        except OSError as error:
            log(f"{path} could not be removed: {error}")


def fetch_archive(root, name, item):
    """The archive of a tool in `root`, downloaded when it is missing or differs."""
    path = root / item["url"].rsplit("/", 1)[-1]
    if path.is_file() and file_hash(path) == item["sha256"]:
        return path
    part = root / f"{name}.part"
    try:
        download(item["url"], part)
    except OSError as error:
        log(f"downloading {item['url']} failed: {error}")
        raise Stop(f"waits: {path.name} cannot be downloaded") from None
    if file_hash(part) != item["sha256"]:
        part.unlink()
        refuse(root, name, item, f"waits: the checksum of the downloaded {path.name} is wrong")
    os.replace(part, path)
    return path


def refuse(root, name, item, why):
    """Keeps this archive of a tool from being tried again for RETRY_DOWNLOAD, and raises Stop."""
    (root / f"{name}.bad").write_text(f"{item['url']} {item['sha256']}\n{why}", encoding="utf-8")
    log(why)
    raise Stop(why)


def unpack(archive, folder):
    """Unpacks a zip, or the self-extracting archive of PortableGit, which runs its own post-install step. Python's
    standard library is compiled here, once: the sandbox cannot write to it. Returns whether the tool works."""
    try:
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as zipped:
                zipped.extractall(folder)
            code, _, err = run([str(folder / "python.exe"), "-I", "-m", "compileall", "-q", "--invalidation-mode",
                                "unchecked-hash", str(folder / "Lib")], UNPACK_TIMEOUT)
            if code:
                log(f"compiling Python's library ended with {code}: {err[:300]}")
            return any((folder / "Lib" / "__pycache__").glob("os.*.pyc"))
        code, _, err = run([str(archive), "-y", f"-o{folder}"], UNPACK_TIMEOUT)
        if not code:  # the archive exits 0 also when its post-install step failed
            code, _, err = run([str(folder / "bin" / "bash.exe"), "-c", "git --version"], 120)
    except (OSError, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        code, err = 1, str(error)
    if code:
        log(f"unpacking {archive.name} failed ({code}): {err[:300]}")
    return not code


def ensure_tools(rs):
    """Git and Python of installers.json, each unpacked in WORK/tools/{name}-{version}. Returns {name: folder}. An archive
    with a wrong checksum, or one that did not unpack, is not tried again for RETRY_DOWNLOAD unless installers.json
    changes: it would be 100 MB of writes every 5 minutes."""
    root = WORK / "tools"
    root.mkdir(parents=True, exist_ok=True)
    folders = {}
    for name, item in json.loads(show(rs, f"{ADDON}/installers.json")).items():
        folder = folders[name] = root / f"{name}-{item['version']}"
        mark, bad = folder / UNPACKED, root / f"{name}.bad"
        if mark.is_file() and mark.read_text(encoding="utf-8") == item["sha256"]:
            continue
        if bad.is_file() and time.time() - bad.stat().st_mtime < RETRY_DOWNLOAD:
            tried, _, why = bad.read_text(encoding="utf-8").partition("\n")
            if tried == f"{item['url']} {item['sha256']}":
                raise Stop(why)
        archive = fetch_archive(root, name, item)
        remove(folder)  # half unpacked, or of another archive
        if not unpack(archive, folder):
            refuse(root, name, item, f"waits: {archive.name} cannot be unpacked")
        mark.write_text(item["sha256"], encoding="utf-8")
        remove(archive)
        remove(bad)
    return folders


# --- What comes out of the sandbox is data ----------------------------------------------------------------------------

def is_link(path):
    """A symbolic link or, on Windows, a junction or other reparse point. False when there is nothing."""
    try:
        status = os.lstat(path)
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(status.st_mode) or bool(getattr(status, "st_file_attributes", 0) & 0x400)


def clear(folder):
    """Makes `folder` anew and empty. A link is removed itself, and never followed."""
    if is_link(folder):
        try:
            os.unlink(folder)
        except OSError:  # a junction is removed as a folder
            os.rmdir(folder)
    elif folder.exists():
        shutil.rmtree(folder)  # removes a link or junction inside, not what it points at
    folder.mkdir(parents=True)


def read_out(out, name, cut=False):
    """The bytes of a file the sandbox wrote, or None: missing, a link, no plain file, or over READ_LIMIT. `cut`: a big
    file gives its first and last part."""
    path = out / name
    try:
        status = os.lstat(path)
        if is_link(path) or not stat.S_ISREG(status.st_mode):
            return None
        if status.st_size <= (KEEP_HEAD + KEEP_TAIL if cut else READ_LIMIT):
            return path.read_bytes()
        if not cut:
            return None
        with path.open("rb") as file:
            head = file.read(KEEP_HEAD)
            file.seek(-KEEP_TAIL, os.SEEK_END)
            return head + b"\n[cut]\n" + file.read(KEEP_TAIL)
    except OSError:
        return None


def read_json(out, name):
    """The object in a JSON file the sandbox wrote, or None."""
    try:
        value = json.loads((read_out(out, name) or b"").decode("utf-8-sig"))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def from_system(out, name, token):
    """What SYSTEM of the sandbox answered in `out`: an object with our token, which the user of a test cannot know."""
    value = read_json(out, name)
    return value if value and value.get("token") == token else None


def failed_tests(rs, commit_sha, suite, codes):
    """The test files that failed, only names that exist in the tested commit."""
    paths = [path for key, path in FIXTURES.items() if codes[key]]
    for folder, names in re.findall(r"^FAILED in (\S+): (.+)$", suite, re.M):
        for name in names.split():
            paths.append(f"{folder.replace(chr(92), '/')}/{name.split('.', 1)[0]}.py")
    found = []
    for path in paths:
        if (path not in found and re.fullmatch(r"[\w./-]+", path) and ".." not in path
                and exists(rs, commit_sha, path)):
            found.append(path)
    return found


def results(rs, out, tested, written=None):
    """(state, description, failed test files) of a full test, from what the sandbox wrote. An answer that is missing or
    does not fit is an `error`. `written`: MB written on the PC during the test."""
    unusable = "error", "the sandbox gave no usable answer", []
    codes = read_json(out, "result.json")
    if codes is not None and "stopped" in codes:  # its text stays in the output: a status holds no free text
        return "error", "the sandbox stopped before the tests ran", []
    if codes is None or any(type(codes.get(k)) is not int for k in ("suite", "pii", "secrets", "seconds")):
        return unusable
    suite = (read_out(out, "suite.txt") or b"").decode("utf-8", "replace")
    lines = suite.strip().splitlines()
    summary = re.fullmatch(r"(\d{1,5}) of (\d{1,5}) runs passed", lines[-1].strip() if lines else "")
    if not summary:
        return unusable
    passed, total = int(summary[1]), int(summary[2])
    if total == 0 or passed > total or (codes["suite"] == 0) != (passed == total):
        return unusable
    counts = f"{passed} of {total} runs"
    disk = "" if written is None else f", {written} MB written"
    if passed == total and codes["pii"] == 0 and codes["secrets"] == 0:
        return "success", f"passed: {counts} in {codes['seconds']} s{disk}", []
    text, names = f"failed: {counts}{disk}", failed_tests(rs, tested, suite, codes)
    for number, name in enumerate(names):
        if len(text) + len(name) > 100:
            text += f" (+{len(names) - number} more)"
            break
        text += f"{'; ' if number == 0 else ', '}{name}"
    return "failure", text, names


def files_result(out, count):
    """`success` or `failure` of a test of `count` files, or `error` when the answer does not say."""
    codes = read_json(out, "result.json") or {}
    if type(codes.get("ran")) is not int or type(codes.get("failed")) is not int or codes["ran"] != count:
        return "error"
    return "success" if codes["failed"] == 0 else "failure"


# --- The output of a test that did not pass ---------------------------------------------------------------------------

def push(rs, *specs):
    """Pushes references under REFS, and no other: `{commit}:{ref}`, or `:{ref}` to remove one."""
    if not all(not spec.startswith("+") and spec.split(":", 1)[1].startswith(REFS) for spec in specs):  # `+`: force
        raise ValueError(f"not a reference under {REFS}: {specs}")
    git(rs, "push", "-q", "origin", *specs)


def save_output(rs, slug, out, name):
    """Pushes the output to a reference of its own, outside branches and tags. Returns the URL of its commit, or None."""
    entries = []
    for file in OUTPUT_FILES:
        data = read_out(out, file, cut=True)
        if data is not None:
            blob = git(rs, "hash-object", "-w", "--stdin", "--no-filters", data=data)
            entries.append(f"100644 blob {blob}\t{file}\n")
    if not entries:
        return None
    try:
        tree = git(rs, "mktree", data="".join(entries).encode())
        saved = commit(rs, tree, [], "Output of a Windows test")
        push(rs, f"{saved}:{REFS}{name}")
    except RuntimeError as error:
        log(f"the output was not saved: {error}")
        return None
    return f"https://github.com/{slug}/commit/{saved}"


def clean_refs(rs, prs):
    """Removes the outputs of PRs that are closed, and all but the newest of main."""
    numbers = {pr["number"] for pr in prs}
    refs = [line.split("\t")[1] for line in git(rs, "ls-remote", "origin", f"{REFS}*").splitlines() if "\t" in line]
    mains = sorted(ref for ref in refs if ref.startswith(f"{REFS}main/"))
    gone = []
    for ref in refs:
        of_pr = re.fullmatch(rf"{REFS}pr-(\d+)/.+", ref)
        if not (of_pr and int(of_pr[1]) in numbers or mains and ref == mains[-1]):
            gone.append(f":{ref}")
    if gone:
        push(rs, *gone)


# --- The sandbox -----------------------------------------------------------------------------------------------------

def wsb(*args):
    code, out, err = run(["wsb.exe", *args], 300)
    if code:
        raise RuntimeError(f"wsb {args[0]} failed: {out.decode('utf-8', 'replace').strip()} {err}"[:400])
    return out.decode("utf-8", "replace")


def open_sandboxes():
    return json.loads(wsb("list", "--raw"))["WindowsSandboxEnvironments"]


def listed(sandbox):
    """Whether `wsb list` still holds it. The shape of an entry is not documented, so the text of the list is searched."""
    return sandbox.lower() in json.dumps(open_sandboxes()).lower()


def stop_sandbox(sandbox):
    """Returns whether it stopped."""
    try:
        wsb("stop", "--id", sandbox)
        return True
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        log(f"stopping the sandbox {sandbox} failed: {error}")
        return False


def stop_box(state):
    """Stops the sandbox of `state` and forgets it. False when it did not stop: the next test tries again."""
    box = state.get("box")
    if box:
        if listed(box["id"]) and not stop_sandbox(box["id"]):
            return False
        del state["box"]
        save_state(state)
    return True


def sandbox_config(inside, out, tools):
    """The settings of the sandbox: no network, clipboard, printer or graphics card, and four folders, of which only
    `out` is writable."""
    folders = ((inside, "in", True), (out, "out", False), (tools["git"], "git", True), (tools["python"], "python", True))
    mapped = "".join(f"<MappedFolder><HostFolder>{escape(str(host))}</HostFolder><SandboxFolder>C:\\{name}</SandboxFolder>"
                     f"<ReadOnly>{'true' if read_only else 'false'}</ReadOnly></MappedFolder>"
                     for host, name, read_only in folders)
    return (f"<Configuration><Networking>Disable</Networking><ClipboardRedirection>Disable</ClipboardRedirection>"
            f"<AudioInput>Disable</AudioInput><PrinterRedirection>Disable</PrinterRedirection><VGpu>Disable</VGpu>"
            f"<MemoryInMB>{MEMORY_MB}</MemoryInMB><MappedFolders>{mapped}</MappedFolders></Configuration>")


def setup_hash(rs, tools):
    """What a sandbox is set up from: the tools, the settings and the set-up script."""
    parts = [show(rs, f"{ADDON}/inside.ps1"), show(rs, f"{ADDON}/installers.json"),
             sandbox_config(WORK / "in", WORK / "out", tools).encode()]
    return hashlib.sha256(b"\0".join(parts)).hexdigest()


def command(sandbox, line):
    """Starts `line` in the sandbox as SYSTEM. Returns the program: what it did shows in a file it writes."""
    return subprocess.Popen(["wsb.exe", "exec", "--id", sandbox, "-r", "System", "-c", line], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)


def start_in(sandbox, number, step, token):
    """Starts a step of the inside.ps1 of WORK/in/{number}."""
    return command(sandbox, f"powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\\in\\{number}\\inside.ps1 "
                            f"-Step {step} -N {number} -Runs {RUNS} -Token {token}")


def end(program):
    if program.poll() is None:
        program.kill()


def stops_for_games():
    return os.path.lexists(WORK / STOP_FOR_GAMES)


def wait_for(ready, sandbox, program, seconds, state, meter=None, games=True):
    """Waits until `ready()`. Returns ("done", ""), ("game", "") for a full-screen program with stop-for-games on,
    ("late", why) after `seconds`, or ("broke", why)."""
    deadline = look_at = time.monotonic()
    deadline += seconds
    while True:
        if ready():
            return "done", ""
        if games and stops_for_games() and game_open(state) and not ready():  # the answer may arrive during the 10 s
            return "game", ""
        if program.poll():
            return "broke", "the sandbox did not start the command"
        if time.monotonic() - look_at >= 30:
            look_at = time.monotonic()
            if not listed(sandbox):
                return "broke", "the sandbox is gone"
        if time.monotonic() >= deadline:
            return "late", f"no answer after {seconds // 60} minutes"
        if meter:
            meter.sample()
        time.sleep(POLL)


def answers(sandbox, state):
    """Whether the sandbox runs a short command. It writes a file: no source says that the exit code of `wsb exec` is
    the command's."""
    mark = WORK / "out" / f"ping-{secrets.token_hex(8)}"
    program = command(sandbox, f"cmd.exe /c echo ok>C:\\out\\{mark.name}")
    try:
        return wait_for(mark.is_file, sandbox, program, PING_TIMEOUT, state, games=False)[0] == "done"
    finally:
        end(program)
        remove(mark)


def reusable(state, setup):
    """Whether the next test can use the sandbox of `state`: ours, set up from the same files, clean after its last test,
    and it answers."""
    box = state.get("box")
    return bool(box and box.get("clean") and box.get("files") == setup and listed(box["id"])
                and answers(box["id"], state))


def sandbox_memory():
    """MB that the sandbox takes of the PC now."""
    row = run(["tasklist", "/fi", "imagename eq vmmemWindowsSandbox", "/fo", "csv", "/nh"])[1].decode("utf-8", "replace")
    size = re.sub(r"[^0-9]", "", row.strip().rsplit('","', 1)[-1])
    return int(size) // 1024 if size else 0


def cpu_times():
    """The idle time and the whole time of all processors since the start of Windows."""
    idle, kernel, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
    ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
    return idle.value, kernel.value + user.value  # kernel holds the idle time


def number_of(line):
    """The number that a line of PowerShell gives, or None."""
    try:
        return int(run(["powershell.exe", "-NoProfile", "-Command", line])[1].strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def bytes_written():
    """Bytes written to all disks since the start of Windows, or None."""
    return number_of("(Get-CimInstance Win32_PerfRawData_PerfDisk_PhysicalDisk -Filter \"Name='_Total'\")"
                     ".DiskWriteBytesPersec")


def open_handles():
    """The open handles (references to files and the like) of all programs on the PC, or None."""
    return number_of("(Get-Process | Measure-Object -Property HandleCount -Sum).Sum")


class Meter:
    """What a set-up or a test took of the PC, for the log."""

    def __init__(self):
        self.started, self.cpu, self.written, self.memory = time.monotonic(), cpu_times(), bytes_written(), 0

    def sample(self):
        self.memory = max(self.memory, sandbox_memory())

    def measure(self):
        """(the text for the log, MB written on the whole PC or None)."""
        idle, total = cpu_times()
        busy = 100 - 100 * (idle - self.cpu[0]) / max(total - self.cpu[1], 1)
        written = bytes_written()
        megabytes = None if None in (written, self.written) else (written - self.written) // 2**20
        wrote = "not measured" if megabytes is None else f"{megabytes} MB"
        return (f"{int(time.monotonic() - self.started)} s; the sandbox took {self.memory} MB at most; processor "
                f"{busy:.0f}% busy and {wrote} written on the whole PC"), megabytes


def new_box(rs, state, tools, setup):
    """Stops the old sandbox and sets up a new one. Returns how and why, as `wait_for`."""
    if not stop_box(state):
        return "broke", "the old sandbox did not stop"
    # No sandbox of ours runs now: the mapped folders can be emptied, and old versions of the tools can go
    clear(WORK / "in")
    clear(WORK / "out")
    for entry in (WORK / "tools").iterdir() if (WORK / "tools").is_dir() else []:
        if entry not in tools.values() and entry.suffix != ".bad":
            remove(entry)
    source, out, token = WORK / "in" / "0", WORK / "out" / "0", secrets.token_hex(16)
    clear(source)
    clear(out)
    (source / "inside.ps1").write_bytes(show(rs, f"{ADDON}/inside.ps1"))
    meter = Meter()
    sandbox = json.loads(wsb("start", "--config", sandbox_config(WORK / "in", WORK / "out", tools), "--raw"))["Id"]
    box = state["box"] = {"id": sandbox, "files": setup, "tests": 0, "clean": False}
    save_state(state)  # a run that is ended halfway leaves it: the next test stops it
    program = start_in(sandbox, 0, "Setup", token)
    try:
        how, why = wait_for(lambda: from_system(out, "done.json", token), sandbox, program, SETUP_TIMEOUT, state, meter)
    finally:
        end(program)
    if how == "done" and (failed := from_system(out, "done.json", token).get("failed")):
        log(f"the set-up failed in the sandbox: {str(failed)[:300]!r}")
        how, why = "broke", "the set-up of the sandbox failed"
    box["clean"] = how == "done"
    save_state(state)
    if how in ("game", "late"):
        stop_box(state)
    log(f"sandbox set-up: {meter.measure()[0]}{'' if how == 'done' else f'; {why or how}'}")
    return how, why


def cleaned(answer):
    """What the sandbox says it removed after a test, for the log."""
    if not answer:
        return "the clean-up gave no answer"
    removed = answer.get("removed") if isinstance(answer.get("removed"), dict) else {}
    counts = ", ".join(f"{removed[key]} {key}" for key in ("programs", "tasks", "files") if type(removed.get(key)) is int)
    left = answer.get("left")
    return f"clean-up removed {counts or 'nothing known'}{'' if left == [] else f'; left: {left!r:.300}'}"


def run_sandbox(rs, state, tools, only, label):
    """Tests WORK/code.bundle in the sandbox: all tests, or the files of `only`. Returns (how, why, the folder with the
    output, MB written, the number of the test in its sandbox); how is "done", "game" or "broke"."""
    setup = setup_hash(rs, tools)
    if not reusable(state, setup):
        how, why = new_box(rs, state, tools, setup)
        if how != "done":
            return ("game" if how == "game" else "broke"), why, None, None, 0
    box = state["box"]
    box["tests"] += 1
    number, box["clean"] = box["tests"], False
    save_state(state)
    source, out, token = WORK / "in" / str(number), WORK / "out" / str(number), secrets.token_hex(16)
    clear(source)
    clear(out)
    os.replace(WORK / "code.bundle", source / "code.bundle")  # moved, not copied: fewer disk writes
    (source / "inside.ps1").write_bytes(show(rs, f"{ADDON}/inside.ps1"))
    if only:
        (source / "files.txt").write_bytes("".join(f"{name}\n" for name in only).encode("utf-8"))
    meter, answer = Meter(), None
    program = start_in(box["id"], number, "Start", token)
    try:
        how, why = wait_for(lambda: from_system(out, "done.json", token), box["id"], program, TIMEOUT, state, meter)
        if how == "done":  # the result is there: a game does not stop the clean-up
            if wait_for(lambda: from_system(out, "clean.json", token), box["id"], program, CLEAN_TIMEOUT, state, meter,
                        games=False)[0] == "done":
                answer = from_system(out, "clean.json", token)
    finally:
        end(program)
    box["clean"] = bool(answer) and answer.get("left") == []
    save_state(state)
    # A game, no result in time, or a test that left something: the sandbox goes, and nothing can write to `out` any more
    if how in ("game", "late") or how == "done" and not box["clean"]:
        stop_box(state)
    text, written = meter.measure()
    handles = open_handles()
    log(f"sandbox: test {number} ({label}): {text}; {'an unknown number of' if handles is None else handles} handles "
        f"open on the PC{f'; {cleaned(answer)}' if how == 'done' else ''}")
    return ("broke" if how == "late" else how), why, out, written, number


# --- Full screen -----------------------------------------------------------------------------------------------------

def spans_screen(window):
    """Whether the window's size covers its whole screen."""
    left, top, right, bottom = window["rect"]
    screen_left, screen_top, screen_right, screen_bottom = window["screen"]
    return left <= screen_left and top <= screen_top and right >= screen_right and bottom >= screen_bottom


def excuse(window):
    """Why the window is no full-screen program, or "" when it is one."""
    if not window["visible"] or window["cloaked"]:
        return "hidden"
    if window["class"] in SHELL_CLASSES:
        return "part of Windows"
    if window["exstyle"] & OVERLAY:
        return "an overlay"
    if window["style"] & WS_CAPTION == WS_CAPTION:
        return "has a title bar"
    return "" if spans_screen(window) else "does not cover its screen"


def covers_screen(window):
    """Whether the window covers its whole screen without a title bar, as a game does, also behind another window. The
    desktop, hidden windows and see-through overlays do not count."""
    return not excuse(window)


class MonitorInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


class Placement(ctypes.Structure):  # WINDOWPLACEMENT
    _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT),
                ("ptMinPosition", wintypes.POINT), ("ptMaxPosition", wintypes.POINT), ("rcNormalPosition", wintypes.RECT)]


def windows_now():
    """Each visible top-level window, as `excuse` and `described` read it. A minimised one with the size it returns to."""
    dll = pc._dll
    front = dll("user32", "GetForegroundWindow", wintypes.HWND)()
    owner = dll("user32", "GetWindowThreadProcessId", wintypes.DWORD, wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    visible = dll("user32", "IsWindowVisible", wintypes.BOOL, wintypes.HWND)
    class_name = dll("user32", "GetClassNameW", ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    long_of = dll("user32", "GetWindowLongW", wintypes.LONG, wintypes.HWND, ctypes.c_int)
    attribute = dll("dwmapi", "DwmGetWindowAttribute", ctypes.c_long, wintypes.HWND, wintypes.DWORD, ctypes.c_void_p,
                    wintypes.DWORD)
    iconic = dll("user32", "IsIconic", wintypes.BOOL, wintypes.HWND)
    placement = dll("user32", "GetWindowPlacement", wintypes.BOOL, wintypes.HWND, ctypes.POINTER(Placement))
    rect_of = dll("user32", "GetWindowRect", wintypes.BOOL, wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    monitor_of = dll("user32", "MonitorFromRect", wintypes.HMONITOR, ctypes.POINTER(wintypes.RECT), wintypes.DWORD)
    monitor_info = dll("user32", "GetMonitorInfoW", wintypes.BOOL, wintypes.HMONITOR, ctypes.POINTER(MonitorInfo))
    found = []

    def look(window, _):
        if not visible(window):
            return True
        name = ctypes.create_unicode_buffer(256)
        class_name(window, name, 256)
        cloaked = wintypes.DWORD()
        attribute(window, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))  # DWMWA_CLOAKED
        rect = wintypes.RECT()
        if iconic(window):
            place = Placement(length=ctypes.sizeof(Placement))
            if not placement(window, ctypes.byref(place)):
                return True
            rect = place.rcNormalPosition
        elif not rect_of(window, ctypes.byref(rect)):
            return True
        info = MonitorInfo(cbSize=ctypes.sizeof(MonitorInfo))
        if not monitor_info(monitor_of(ctypes.byref(rect), 2), ctypes.byref(info)):  # 2: the nearest screen
            return True
        screen = info.rcMonitor
        pid = wintypes.DWORD()
        owner(window, ctypes.byref(pid))
        found.append({"class": name.value, "visible": True, "cloaked": bool(cloaked.value), "pid": pid.value,
                      "front": window == front,
                      "style": long_of(window, -16), "exstyle": long_of(window, -20),  # GWL_STYLE, GWL_EXSTYLE
                      "rect": (rect.left, rect.top, rect.right, rect.bottom),
                      "screen": (screen.left, screen.top, screen.right, screen.bottom)})
        return True

    dll("user32", "EnumWindows", wintypes.BOOL, enum_proc, wintypes.LPARAM)(enum_proc(look), 0)
    return found


def described(window):
    """A window for the log: its class, program, size and why it counts or not. Never its title: it can hold private text."""
    program = os.path.basename(pc._image_path(window["pid"]).replace("\\", "/")) or "unknown program"
    left, top, right, bottom = window["rect"]
    why = excuse(window)
    return f"{window['class']} {program} {right - left}x{bottom - top} ({f'not counted: {why}' if why else 'counts'})"


def sighting():
    """What looks full screen now: (what counts, the line for the log), or None when nothing does."""
    signal, windows = pc.notification_state(), windows_now()
    counted = [window for window in windows if covers_screen(window)]
    if signal not in pc.FULL_SCREEN and not counted:
        return None
    said = f"Windows signal {signal} ({SIGNALS.get(signal, 'no full screen')})"
    front = next((described(window) for window in windows if window["front"]), "none")
    covering = "; ".join(described(window) for window in windows if spans_screen(window)) or "none"
    return (f"{signal} {' '.join(sorted(map(described, counted)))}",
            f"{said}; in front: {front}; covering a screen: {covering}")


def game_open(state):
    """Whether a full-screen program is open: Windows says so or a window covers a screen, and still does GRACE seconds
    later. Logs what it saw, once per sighting: `state` keeps the last one."""
    first = sighting()
    if first:
        time.sleep(GRACE)
        if now := sighting():
            counted, line = now
            if state.get("seen") != counted:
                log(f"full screen, still there after {GRACE} s: {line}")
                state["seen"] = counted
                save_state(state)
            return True
        log(f"full screen, gone within {GRACE} s: {first[1]}")
    if state.pop("seen", None):
        save_state(state)
    return False


def load_pc(rs):
    """scripts/autopilot/pc.py of CHECKED, and this process at below-normal priority with real screen sizes."""
    module = types.ModuleType("rs_pc")
    exec(compile(show(rs, "scripts/autopilot/pc.py"), "pc.py", "exec"), module.__dict__)
    module._dll("user32", "SetProcessDpiAwarenessContext", wintypes.BOOL, ctypes.c_void_p)(ctypes.c_void_p(-4))
    module.lower_priority(os.getpid())
    return module


# --- One run ---------------------------------------------------------------------------------------------------------

def load_state():
    try:
        state = json.loads((WORK / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    state.setdefault("tries", {})
    state.setdefault("waits", {})
    state["posted"] = {head: when for head, when in state.get("posted", {}).items() if time.time() - when < POSTED_FOR}
    if old := state.pop("sandbox", None):  # the runner before this one left it: never used again
        state["box"] = {"id": old}
    return state


def save_state(state):
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "state.tmp").write_text(json.dumps(state), encoding="utf-8")
    os.replace(WORK / "state.tmp", WORK / "state.json")


def wait(slug, state, head, why):
    """Sets `pending` with why the test waits, once per head and reason."""
    if head and state["waits"].get(head) != why:
        post(slug, head, "pending", why)
        state["waits"][head] = why
        save_state(state)
        log(f"{head[:12]} {why}")


def attempt(rs, slug, state, tools, key, head, main, tree_of, output, only=None, of=None):
    """Tests the tree that `tree_of()` gives, all of it or the files of `only`, for the status of `head`. Returns the
    Outcome, or None when it has to run again. `key`: what the runs that broke off are counted by. `output`: what is
    tested, which names the output's reference and the log line. With `only`: `of` is the number of the PR that failed."""
    tries = state["tries"].get(key, 0)
    if tries >= TRIES:
        state["tries"].pop(key)
        save_state(state)
        return Outcome("error", f"the run broke off {TRIES} times")
    state["tries"][key] = tries + 1  # before anything that can fail, so no head blocks the others for good
    save_state(state)
    try:
        tree = tree_of()
        if tree is None:
            raise Stop("does not merge with main")
        bundle(rs, main, tree, WORK / "code.bundle")
    except Stop as stop:
        state["tries"].pop(key)
        save_state(state)
        return Outcome("error", str(stop))
    state["waits"].pop(head, None)  # the same reason is posted again the next time
    save_state(state)
    post(slug, head, "pending", TESTING_MAIN if only else "testing on Windows")
    log(f"test {output} {head[:12]} starts")
    how, why, out, written, number = run_sandbox(rs, state, tools, only, f"{output} {head[:12]}")
    if how == "game":
        state["tries"][key] = tries  # no try of the head
        wait(slug, state, head, WAIT_GAME)
        save_state(state)
        return None
    failed = []
    if how == "broke":
        log(f"test {output} broke off: {why}")
        if tries + 1 < TRIES:
            post(slug, head, "pending", f"broke off ({why}); it tries again")
            time.sleep(RETRY_AFTER)
            return None
        answer, description = "error", f"the run broke off {TRIES} times: {why}"
    elif only:
        answer = files_result(out, len(only))
        description = f"{len(only)} test files: {answer}"
    else:
        answer, description, failed = results(rs, out, tree, written)
    url, names = None, ""
    if out and answer != "success":
        # A rerun ends in `output` (its step), so the reference of the PR's full run is the one that ends in the head
        ref = f"pr-{of}/{int(time.time())}-{head[:12]}-{output}" if only else f"{output}/{int(time.time())}-{head[:12]}"
        url = save_output(rs, slug, out, ref)
        if only:
            suite = (read_out(out, "suite.txt", cut=True) or b"").decode("utf-8", "replace")
            names = ", ".join(line[:200] for line in re.findall(r"^(?:FAIL|ERROR): (.+?)\s*$", suite, re.M)[:20])
    state["tries"].pop(key, None)
    save_state(state)
    log(f"test {output} {head[:12]}: {description}" + (f"; failed: {names}" if names else ""))
    return Outcome(answer, description, url, failed, number)


def test_main(rs, slug, state, tools):
    """The one full test of main, when this PC never tested it. Returns whether to go on at once."""
    main = git(rs, "rev-parse", CHECKED)
    outcome = attempt(rs, slug, state, tools, "main", main, main, lambda: git(rs, "rev-parse", f"{main}^{{tree}}"),
                      "main")
    if outcome is None:
        return False
    post(slug, main, outcome.state, outcome.description, outcome.url)
    state["main"] = {"sha": main}
    save_state(state)
    return True


def test_pr(rs, slug, state, tools, pr, again=False):
    """A full test of a PR. One that fails is held until its failed files ran on main. `again`: the full test in a new
    sandbox, after the failed files passed there. Returns whether to go on at once."""
    number, head = pr["number"], pr["headRefOid"]
    main = git(rs, "rev-parse", CHECKED)  # before the label goes: nothing may fail between that and the next save
    if labelled(pr) and not again:
        post(slug, head, "pending", "a new test was asked for")  # keeps it due when this run breaks off
        gh("api", "-X", "DELETE", f"repos/{slug}/issues/{number}/labels/{LABEL}")
        state["tries"].pop(head, None)
        state["posted"].pop(head, None)  # a try of the new test that breaks off is due again
    outcome = attempt(rs, slug, state, tools, head, head, main, lambda: merged_tree(rs, main, head), f"pr-{number}")
    if outcome is None:
        return False
    if outcome.state != "failure":
        post(slug, head, outcome.state, outcome.description, outcome.url)
        return True
    # "state": the runner before this one reads it, after a revert
    state["held"] = {"head": head, "number": number, "state": outcome.state, "description": outcome.description,
                     "url": outcome.url, "files": list(outcome.failed), "used": outcome.number > 1 and not again,
                     "step": "main"}
    save_state(state)
    post(slug, head, "pending", TESTING_MAIN)
    return True


def finish_held(rs, slug, state, tools, prs):
    """The next step for a PR that failed: its failed files on main, in the sandbox it failed in. When they fail there too
    and the PR was not the first test of that sandbox, the files of both run again in a new one, so an earlier PR is never
    the cause of "main fails too". Returns whether to go on at once."""
    held = state["held"]
    head, step = held["head"], held["step"]
    if step == "full":  # its failed files passed in the new sandbox: a pass comes from one full run
        del state["held"]
        save_state(state)
        return test_pr(rs, slug, state, tools, next(p for p in prs if p["headRefOid"] == head), again=True)
    main = git(rs, "rev-parse", CHECKED)
    of_pr = step == "again"
    files = [name for name in held["files"] if of_pr or exists(rs, main, name)]
    answer = "success"  # a file that main does not have does not fail there
    if files:
        def tree():
            return merged_tree(rs, main, head) if of_pr else git(rs, "rev-parse", f"{main}^{{tree}}")

        outcome = attempt(rs, slug, state, tools, f"{step}:{head}", head, main, tree, step, only=files, of=held["number"])
        if outcome is None:
            return False
        answer = outcome.state
    if of_pr and answer != "error":
        held["step"] = "full" if answer == "success" else "again-main"
    elif step == "main" and answer == "failure" and held["used"]:
        held["step"] = "again"
        if state.get("box"):
            state["box"]["clean"] = False  # so the next test gets a new sandbox
    else:
        also = "; main fails too" if answer == "failure" else ""
        post(slug, head, "failure", held["description"] + also, held["url"])
        del state["held"]
    save_state(state)
    return True


def turn(rs, slug, owner, state, started, until, posted):
    """One thing: a test, or a step for a PR that failed. Returns whether to look for the next one at once. `started`:
    the version of this add-on. `until`: when this run starts nothing more. `posted`: the heads this run gave a result,
    which GitHub's list can still show without one; `state` keeps them for the next run."""
    global CHECKED
    prs = open_prs(slug)
    held = state.get("held")
    if held and ("step" not in held or held["head"] not in [pr["headRefOid"] for pr in prs]):
        held = None
        del state["held"]
        save_state(state)
    candidates = in_turn(slug, [pr for pr in prs if wants_test(pr, owner) and pr["headRefOid"] not in posted
                                and (labelled(pr) or pr["headRefOid"] not in state["posted"])
                                and not (held and held["head"] == pr["headRefOid"])])
    work = bool(held or candidates or not state.get("main"))
    stops = stops_for_games()
    if not work and not (stops and state.get("box")):
        return False
    waiting = held["head"] if held else candidates[0]["headRefOid"] if candidates else None
    if game_open(state):
        if stops:
            stop_box(state)
        wait(slug, state, waiting, WAIT_GAME)
        return False
    if not work or time.monotonic() >= until:
        return False
    box = state.get("box")
    opened = open_sandboxes()
    if box and box["id"].lower() not in json.dumps(opened).lower():  # stopped by hand, or the PC started again
        box = None
        del state["box"]
        save_state(state)
    if opened and not box:  # somebody else's: never touched
        wait(slug, state, waiting, WAIT_SANDBOX)
        return False
    # main first when this PC never tested it, then a failed PR that waits for main
    pr = None if held or not state.get("main") else candidates[0]
    number = held["number"] if held else pr["number"] if pr else None
    git(rs, "fetch", "-q", "--no-tags", "origin", "+refs/heads/main:refs/remotes/origin/main",
        *([f"refs/pull/{number}/head"] if number else []))
    CHECKED = checked(rs)
    if git(rs, "rev-parse", f"{CHECKED}:{ADDON}") != started:
        return False  # main brought a new version of this file: the next run uses it
    try:
        tools = ensure_tools(rs)
    except Stop as stop:
        wait(slug, state, waiting, str(stop))
        return False
    heads = {p["headRefOid"] for p in prs}
    state["waits"] = {head: why for head, why in state["waits"].items() if head in heads}
    state["tries"] = {key: n for key, n in state["tries"].items() if key == "main" or key.split(":")[-1] in heads}
    if held:
        done = held["head"]
        go_on = finish_held(rs, slug, state, tools, prs)
    elif pr:
        done = pr["headRefOid"]
        go_on = test_pr(rs, slug, state, tools, pr)
    else:
        done = None
        go_on = test_main(rs, slug, state, tools)
    if go_on and done and "held" not in state:
        posted.add(done)
        state["posted"][done] = time.time()
        save_state(state)
    clean_refs(rs, prs)
    return go_on


def look(rs):
    """One run of the task: one test after another, while there is one. With nothing to test it writes nothing."""
    slug, owner = repo_of(rs)
    state = load_state()
    started = git(rs, "rev-parse", f"{CHECKED}:{ADDON}")
    until, posted = time.monotonic() + START_FOR, set()
    while turn(rs, slug, owner, state, started, until, posted):
        pass


def main(argv):
    global pc
    if len(argv) != 1:
        print(__doc__)
        return 2
    if not CHECKED:  # the task of an older setup.py ran this file from origin/main, which nothing checked
        log("this task was made before the check of main: run `python setup.py` in RS.AI")
        return 1
    try:
        rs = Path(argv[0])
        pc = load_pc(rs)
        look(rs)
    except Exception:  # noqa: BLE001  a task has no window: the log is where a problem shows
        log(traceback.format_exc().strip())
        time.sleep(RETRY_AFTER)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
