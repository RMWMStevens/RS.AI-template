"""Brings this PC's RS.AI up to date when a terminal profile of the VM opens. The profiles that setup-vm.ps1 writes run it
through tab-start.ps1, which limits its time, then `ssh`.

The foreground part (`--no-wait`, or no arguments) shows what earlier updates kept in
~/.rs-ai/update-pc-messages.jsonl, each message once and with its time. It shows the command to run setup-vm.ps1 again
as administrator while a script in `RECORDED` differs from what setup-vm.ps1 last ran with, and what phones.ps1 last
found wrong with a test device. It starts the update as a program of its own
(`--update`), with no console and no open input or output, so `cmd` and the terminal do not wait for it, and ends: the
profile goes on to `ssh` at once. When there is something to read, `--no-wait` exits with code 3 and tab-start.ps1 waits
for Enter; without arguments (a profile written before tab-start.ps1) it waits itself.

The update behind it fetches and, on `main`, rebases with autostash. Then it runs setup.py when a setup file changed, or
else copies the new rules. It pulls nothing on another branch, in a worktree, during a merge or rebase, when a changed file
here also changes in the new commits, or when they touch a .claude/ folder in me/ or projects/. Last it looks whether AMD
Software tracks `python.exe`, which can make starts of Python stall (scripts/amd_python.py). What it has to say it adds to
the message file, never over what is there, so two quick updates do not wipe each other's warning. Nobody waits for it, so
the fetch and the lock get 60 s each.
"""
import contextlib
import errno
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

SCRIPT = Path(__file__).resolve()
RS = SCRIPT.parents[2]
NETWORK_WAIT = 60  # seconds for the fetch; nobody waits for the update, so it may take its time
LOCK_WAIT = 60  # seconds for a sync that is running and for the messages lock, the same as hooks/me-sync.py
SHOW_WAIT = 5  # seconds for the messages lock and for each check before `ssh`: three of them fit in tab-start.ps1's limit
GIT_WAIT = 2  # seconds for each git call of those checks: the two calls of unmerged() end within SHOW_WAIT
SETUP_LIMIT = 300  # seconds: setup.py may install a package
STAY = 3  # the exit code of `--no-wait` when what it showed must stay in view; tab-start.ps1 has the same number
MESSAGES = Path.home() / ".rs-ai" / "update-pc-messages.jsonl"  # what the next profile must show, one JSON line per message
MESSAGES_LOCK = MESSAGES.with_name("update-pc-messages.lock")  # keeps keep() and show_messages() from each other
RECORDED = ("setup-vm.ps1", "vm.ps1", "vm_copy.ps1", "wake.cmd", "phones.ps1", "guest-setup.sh", "first-steps.sh",
            "idle-off.sh", "ensure-dotnet.sh", "builder-repos.sh", "guest-phones.sh")  # whose change asks for setup-vm.ps1 again
SWITCHES = ("Claude", "DotNet", "Node", "Adb", "Android")


class NotUpdated(Exception):
    """Why the checkout did not move."""


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rebase(me_sync) -> bool:
    """Rebases main on what was fetched of origin/main. Returns True when commits came in."""
    git_dir = RS / ".git"
    found = me_sync.git("rev-parse", "--verify", "-q", "refs/remotes/origin/main", check=False)
    if found.returncode != 0:
        raise NotUpdated("there is no origin/main")
    if me_sync.out("rev-list", "--count", f"HEAD..{found.stdout.decode('utf-8').strip()}") == "0":
        return False
    try:  # one commit for the checks and the rebase, though a slow fetch may still run
        target = me_sync.checked_main()
    except me_sync.Stop as stop:
        raise NotUpdated(stop.problem + ". " + stop.fix)
    incoming = me_sync.name_status("diff", f"HEAD...{target}")
    hidden = [path for _, path in incoming if path.startswith(me_sync.SYNCED) and not me_sync.in_synced(path)]
    if hidden:
        raise NotUpdated(f"the new commits change a .claude/ folder (for example {hidden[0]}), which can run by itself. "
                         f"Look at it, then run `git -C \"{RS.as_posix()}\" pull --rebase`")
    changed = set(me_sync.paths("diff", "HEAD", "--name-only", "--no-renames", "-z"))
    added = {path for status, path in incoming if status == "A" and os.path.lexists(RS / path)}
    if added:
        changed |= added - set(me_sync.paths("ls-files", "-z"))  # a file of this PC where a new one comes
    both = sorted(changed & {path for _, path in incoming})
    if both:
        raise NotUpdated(f"changed on this PC and in the new commits: {', '.join(both[:5])}. Commit or discard that change")
    try:
        done = me_sync.git("rebase", "--autostash", target, check=False)
    except me_sync.Stop:  # it hung: the sync's own words for that are not for this window
        me_sync.undo_rebase(git_dir)
        raise NotUpdated(f"`git rebase` took over {me_sync.GIT_TIMEOUT_SECONDS} s and was undone")
    if done.returncode == 0:
        me_sync.mark(me_sync.PULLED)
        return True
    conflicts = me_sync.paths("diff", "--name-only", "-z", "--diff-filter=U")
    me_sync.undo_rebase(git_dir)
    if not conflicts:
        error = [line.strip() for line in done.stderr.decode("utf-8", "replace").splitlines() if line.strip()]
        raise NotUpdated(f"`git rebase` failed: {' / '.join(error[-3:])[:300]}. To see it: "
                         f"`git -C \"{RS.as_posix()}\" pull --rebase --autostash`")
    raise NotUpdated(f"a commit of this PC conflicts with origin/main in {', '.join(conflicts)}. The rebase was undone")


def pull(me_sync, fresh) -> tuple:
    """Fetches and rebases. Returns (True when commits came in, what you must know or "")."""
    if me_sync.OFF_SWITCH.is_file():  # a copy of RS.AI that must not sync by itself
        return False, ""
    pulled, failed = False, ""
    try:
        git_dir = RS / ".git"
        if not git_dir.is_dir():
            raise NotUpdated(f"{RS.as_posix()} is a git worktree or no git clone")
        if operation := me_sync.operation_in_progress(git_dir):
            raise NotUpdated(f"{operation} is in progress")
        branch = me_sync.current_branch(git_dir)
        if branch != "main":
            raise NotUpdated(f"it is {'on branch ' + branch if branch else 'on no branch'}, not on main")
        process = fresh.Repo(me_sync, RS).start_fetch()
        code = fresh.wait(process, time.monotonic() + NETWORK_WAIT)
        if code == 0:
            me_sync.mark(me_sync.FETCHED)
        elif code is None:
            failed = f"the fetch took over {NETWORK_WAIT} s. It goes on, and the next terminal profile uses it"
        else:
            failed = f"the fetch failed. `git -C \"{RS.as_posix()}\" fetch origin` shows why"
        pulled = rebase(me_sync)  # also after a failed fetch: an earlier one may have brought commits
    except NotUpdated as reason:
        failed = str(reason)
    if not failed:
        return pulled, ""
    return pulled, f"RS.AI on this PC {'may be old' if pulled else 'was not updated'}: {failed}."


def run_script(me_sync, *args: str):
    """Runs a Python script of RS.AI. Returns (exit code, its whole output, its warnings: what it wrote to stderr)."""
    done = me_sync.run_tree()([sys.executable, *args], SETUP_LIMIT, b"", env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                              creationflags=me_sync.NO_WINDOW)
    output, errors = (data.decode("utf-8", "replace").strip() for data in (done.stdout, done.stderr))
    return done.returncode, f"{output}\n{errors}".strip(), errors


def apply(me_sync, pulled: bool) -> list:
    """Runs setup.py when a setup file changed, else copies the rules that came in.
    Returns the messages for the next profile as (text, True when it must stay in view)."""
    sync_rules = load("sync_rules", RS / "hooks" / "sync-rules.py")  # after the pull: its list of setup files is the new one
    if sync_rules.setup_needed():
        code, output, warnings = run_script(me_sync, str(RS / "setup.py"))
        if code:
            return [(f"RS.AI: setup.py failed (exit {code}):\n{output}", True)]
        said = [("RS.AI: ran setup.py, because its setup files changed.", False)]
        if warnings:  # it does not run again the next time, so they are said now or never
            said.append((f"RS.AI: setup.py warned:\n{warnings}", True))
        return said
    if pulled:  # setup.py copies the rules itself
        code, output, _ = run_script(me_sync, "-I", str(RS / "hooks" / "sync-rules.py"), "--copy-only")
        if code:
            return [(f"RS.AI: the new rules were not copied (exit {code}):\n{output}", True)]
    return []


def amd_notice() -> list:
    """The line for the next profile while AMD Software tracks `python.exe`, which can make starts of Python stall. An update
    of AMD Software turns the tracking on again, so this looks at each update. The line does not wait for Enter."""
    line = load("amd_python", RS / "scripts" / "amd_python.py").notice()
    return [(line, False)] if line else []


def options_of(record: dict) -> list:
    """The options of the last run of setup-vm.ps1, as words of a command. Only known names and checked values: the
    command they go into runs as administrator."""
    options, words = record["options"], []
    name = str(options.get("Name", ""))
    if re.fullmatch(r"[a-z][a-z0-9-]{1,14}", name):
        words.append(f"-Name {name}")
    words += [f"-{switch}" for switch in SWITCHES if options.get(switch) is True]
    words += [f"-{key} {int(options[key])}" for key in ("StartMemoryGB", "MaxMemoryGB") if key in options]
    return words


def unmerged() -> bool:
    """True when the scripts of the VM here are not what `main` holds: such a script is not to be run. Loads the sync
    only here, so a profile whose scripts did not change starts no git program."""
    if not (RS / ".git").exists():
        return False
    me_sync = load("me_sync", RS / "hooks" / "me-sync.py")
    me_sync.GIT_TIMEOUT_SECONDS = GIT_WAIT  # a git that hangs is ended here, before run_with_timeout gives up on the check
    if me_sync.out("branch", "--show-current") != "main":
        return True
    return bool(me_sync.out("status", "--porcelain", "--", *(f"addons/vm/{name}" for name in RECORDED)))


def admin_command() -> str:
    """The command to run as administrator, or "" when setup-vm.ps1 last ran with these scripts."""
    addon = RS / "addons" / "vm"
    record = Path(os.environ.get("ProgramData") or "C:/ProgramData") / "rs-vm" / "last-run.json"
    now = {name: hashlib.sha256((addon / name).read_bytes()).hexdigest() for name in RECORDED}
    why, words = "The scripts of the VM changed since setup-vm.ps1 last ran here.", ["-Claude"]
    try:
        stored = json.loads(record.read_text(encoding="utf-8-sig"))
        words = options_of(stored)
        files = stored["files"]
        if {name: str(files.get(name, "")).lower() for name in RECORDED} == now:  # an older run stored fewer files
            return ""
    except FileNotFoundError:
        why = f"{record.as_posix()} is missing, so no run of setup-vm.ps1 finished here. Add the options you use."
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        why = f"{record.as_posix()} could not be read ({type(error).__name__}: {error}). Add the options you use."
    if unmerged():
        return ""
    command = " ".join([f"powershell -ExecutionPolicy Bypass -File \"{(addon / 'setup-vm.ps1').as_posix()}\"", *words])
    return f"{why} Run this in Windows PowerShell as administrator:\n\n    {command}\n"


def phones_problem() -> str:
    """What phones.ps1 last found wrong with a test device, or "". It removes the file when all is well again."""
    folder = os.environ.get("LOCALAPPDATA")
    if not folder:
        return ""
    try:
        lines = Path(folder, "rs-vm", "phones-problem.txt").read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except FileNotFoundError:
        return ""
    return "\n".join([f"The test devices of the VM, on {lines[0]}:", *lines[1:]]) if len(lines) > 1 else ""


class LockBusy(Exception):
    """The messages lock stayed held for longer than the wait."""


def set_lock(file, held: bool) -> None:
    """Takes or releases the lock on the file (on Windows: on its first byte), without waiting."""
    if os.name == "nt":
        import msvcrt
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK if held else msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB if held else fcntl.LOCK_UN)


@contextlib.contextmanager
def messages_locked(wait=None):
    """Holds the lock file around every read, write and removal of the message file, so an update adds nothing between a
    profile's read and its removal. The OS lets go of the lock when a process dies, so a closed window or a stopped
    update leaves nothing behind. Raises LockBusy after `wait` (default LOCK_WAIT) seconds: a holder that never lets go
    must not hang the profile before `ssh`. Another error than a held lock is raised at once."""
    wait = LOCK_WAIT if wait is None else wait
    MESSAGES_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with MESSAGES_LOCK.open("a+b") as file:
        deadline = time.monotonic() + wait
        while True:
            try:
                set_lock(file, True)
                break
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLOCK):
                    raise
                if time.monotonic() >= deadline:
                    raise LockBusy(f"the messages lock stayed held for {wait} s") from error
                time.sleep(0.05)
        try:
            yield
        finally:
            set_lock(file, False)


def keep(messages: list) -> None:
    """Adds what the next profile must show to the message file, with the time of the update. Adds, never writes over.
    The wait for the lock is bounded (LockBusy): the append is retried once after a second, and a second failure travels
    up, so a stalled holder cannot hang the detached update forever."""
    if not messages:
        return
    MESSAGES.parent.mkdir(parents=True, exist_ok=True)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    for attempt in (1, 2):
        try:
            with messages_locked():
                with MESSAGES.open("a", encoding="utf-8") as file:
                    for text, waits in messages:
                        file.write(json.dumps({"time": now, "waits": waits, "text": text}) + "\n")
            return
        except LockBusy:
            if attempt == 2:
                raise
            time.sleep(1)  # a holder that was only slow gets one more chance


def update() -> None:
    """Updates this PC behind the profile and keeps what the next profile must show in the message file."""
    me_sync = load("me_sync", RS / "hooks" / "me-sync.py")
    me_sync.LOCK_WAIT_SECONDS = LOCK_WAIT
    said = []

    def step(action):
        try:
            messages = action()
        except me_sync.Stop as stop:  # a git call failed: its error, without the sync's words
            messages = [(f"RS.AI: the update failed: {stop.problem}. "
                         f"`git -C \"{RS.as_posix()}\" status` shows the state.", True)]
        except Exception as error:  # the other steps still run
            messages = [(f"RS.AI: the update failed ({type(error).__name__}: {error}).", True)]
        said.extend(messages)

    handle = me_sync.wait_for_lock()
    if handle is None:
        step(lambda: [("RS.AI on this PC was not updated: another sync of it is still running.", True)])
    else:
        try:
            came = []

            def fetch_and_rebase():
                pulled, problem = pull(me_sync, load("fresh_code", RS / "hooks" / "fresh-code.py"))
                came.append(pulled)
                return [(problem, True)] if problem else []

            step(fetch_and_rebase)
            step(lambda: apply(me_sync, any(came)))
        finally:
            me_sync.release(handle)
    step(amd_notice)
    keep(said)


def run_update() -> None:
    """The update behind the profile. Even a broken script around it must not lose what the next profile has to show."""
    try:
        update()
    except Exception as error:
        with contextlib.suppress(OSError):  # the message file or its lock cannot be opened: nowhere to keep it
            keep([(f"RS.AI: the update failed ({type(error).__name__}: {error}).", True)])


def show_messages() -> bool:
    """Shows and removes the messages earlier updates kept. Returns True when one of them must stay in view. A line that
    cannot be read is shown as it is, so it never hides the lines around it."""
    try:
        with messages_locked(SHOW_WAIT):
            try:
                lines = MESSAGES.read_text(encoding="utf-8", errors="replace").splitlines()
            except FileNotFoundError:
                return False
            except OSError as error:
                print(f"RS.AI: the messages in {MESSAGES.as_posix()} could not be read "
                      f"({type(error).__name__}: {error}). The next terminal profile tries again.")
                return True
            waits = False
            for line in filter(str.strip, lines):
                try:
                    entry = json.loads(line)
                    print(f"[{entry['time']}] {entry['text']}")
                    waits = waits or bool(entry.get("waits"))
                except (ValueError, KeyError, TypeError):
                    print(f"RS.AI: a line in {MESSAGES.as_posix()} could not be read: {line}")
                    waits = True
            try:
                MESSAGES.unlink()
            except OSError as error:
                print(f"RS.AI: {MESSAGES.as_posix()} could not be removed ({type(error).__name__}: {error}), "
                      "so these messages show again.")
                return True
            return waits
    except LockBusy:
        print(f"RS.AI: the messages in {MESSAGES.as_posix()} are in use by another program; "
              "the next terminal profile shows them.")
    except OSError as error:
        print(f"RS.AI: the messages lock {MESSAGES_LOCK.as_posix()} could not be used "
              f"({type(error).__name__}: {error}), so no messages show.")
    return True


def start_update():
    """Starts the update as a program of its own that outlives the window, with no open input or output, so `cmd` and the
    terminal do not wait for it. The same Windows flags as `start_run` in hooks/me-sync.py."""
    command = [sys.executable, "-I", str(SCRIPT), "--update"]
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.name != "nt":
        return subprocess.Popen(command, start_new_session=True, **quiet)
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        return subprocess.Popen(command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **quiet)
    except OSError:
        # Inside the parent's job: closing the terminal window can stop the update halfway. The next profile starts one again.
        return subprocess.Popen(command, creationflags=flags, **quiet)


def run_with_timeout(seconds: float, check) -> str:
    """What check() returns or raises. Raises TimeoutError when it has no answer after `seconds`, whatever it is stuck
    in. It runs in a thread, which ends with this program."""
    answers = []

    def run():
        try:
            answers.append((check(), None))
        except Exception as error:
            answers.append(("", error))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    if not answers:
        raise TimeoutError(f"no answer in {seconds} s")
    text, error = answers[0]
    if error:
        raise error
    return text


def foreground() -> bool:
    """Shows the kept messages, the administrator command and a problem with a test device, and starts the update behind
    the profile. Returns True when what it showed must stay in view."""
    stay = show_messages()
    for what, check in (("the administrator command", admin_command), ("the test devices", phones_problem)):
        try:
            text = run_with_timeout(SHOW_WAIT, check)
        except Exception as error:
            problem = getattr(error, "problem", None)  # a failed git call (me-sync.Stop): its problem, not the sync's words
            why = f": {problem}" if problem else f" ({type(error).__name__}: {error})"
            text = f"RS.AI: {what} could not be checked{why}."
        if text:
            print(text)
            stay = True
    try:
        start_update()
    except OSError as error:
        print(f"RS.AI: the update could not be started ({type(error).__name__}: {error}). "
              "The next terminal profile tries again.")
        stay = True
    return stay


def main(args: list) -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args == ["--update"]:
        run_update()
        return
    stay = True
    try:
        stay = foreground()
    except Exception as error:  # the profile still goes on to the VM: cmd runs `ssh` after this program either way
        print(f"RS.AI: the checks before the VM failed ({type(error).__name__}: {error}).")
    if args == ["--no-wait"]:
        sys.exit(STAY if stay else 0)
    if stay and sys.stdin is not None and sys.stdin.isatty():
        try:
            input("Press Enter to go on to the VM. ")
        except (EOFError, KeyboardInterrupt):
            print()


if __name__ == "__main__":
    main(sys.argv[1:])
