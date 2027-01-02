"""Keeps AMD Software (Adrenalin, the driver app of an AMD graphics card) from tracking python.exe as an app. That tracking
can make starts of Python stall for about a second, and the guards start Python at each tool call.

    python scripts/amd_python.py          the same as check
    python scripts/amd_python.py check    says how it is, changes nothing. Exit 0: fine, or no AMD Software. Exit 2: tracked
    python scripts/amd_python.py apply    stops the tracking. Windows asks for administrator rights
    python scripts/amd_python.py undo     takes that change out again, and names each file it left as it is

Exit 1 is an error, and it says how to fix it.

apply changes up to two files, and first keeps a copy of each file it changes in ~/.rs-ai/amd-python/:
- cn.blb, AMD's list of known apps, for every user of the PC: takes out the app Python and puts python.exe on AMD's own
  list of programs to skip. An update of AMD Software replaces this file, so run apply again when check says so;
- gmdb.blb, the apps AMD found for you: takes out python.exe. Your games and their settings stay as they are.
AMD Software must be stopped for that; apply starts it again.

Only the stop and the change of cn.blb run with administrator rights, in a second run of this script (`--admin`).
AMD does not document these files: every change is checked against the file as it was, and an unknown form stops it.
"""
import ctypes
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

SCRIPT = Path(__file__).resolve()
COPIES = Path.home() / ".rs-ai" / "amd-python"
SKIPPED = ("python.exe", "Python.exe")  # AMD's list has some names in two spellings, so case may count
PROGRAM = "RadeonSoftware.exe"
STOP_WAIT = 10  # seconds for AMD Software to be gone
FINE, TRACKED, ABSENT = "fine", "tracked", "absent"
EXIT_CODES = {FINE: 0, ABSENT: 0, TRACKED: 2}
OTHER_ACCOUNT = 3  # exit code of the run with administrator rights
CANCELLED = 1223  # Windows' ERROR_CANCELLED: No at the prompt for administrator rights
VERB = "runas"  # asks Windows for administrator rights


class AmdError(Exception):
    """Why nothing (more) was changed, with the fix."""


def amd_folder() -> Path:
    return Path(os.environ.get("ProgramFiles", ""), "AMD", "CNext", "CNext")


def known_apps() -> Path:
    """AMD's own list, the same for every user."""
    return amd_folder() / "cn.blb"


def found_apps() -> Path:
    """The apps AMD found for this user."""
    return Path(os.environ.get("LOCALAPPDATA", ""), "AMD", "CN", "gmdb.blb")


def installed() -> bool:
    return bool(os.environ.get("ProgramFiles") and os.environ.get("LOCALAPPDATA")) and known_apps().is_file()


def unknown_form(path: Path) -> AmdError:
    return AmdError(f"AMD changed the form of {path}, so {SCRIPT.name} cannot read it and changed nothing in it. "
                    f"Fix: ask a chat in {SCRIPT.parents[1].as_posix()} to update scripts/{SCRIPT.name} for the new form.")


def read(path: Path) -> "str | None":
    """The text of the file with its own line ends, or None when it is not there."""
    try:
        return path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError as error:
        raise unknown_form(path) from error


def write(path: Path, text: str, backup_for: "Path | None" = None) -> None:
    """Write through a temp file, so a stopped write leaves the original file whole."""
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        temp.write_bytes(text.encode("utf-8"))
        os.replace(temp, path)
    except OSError as error:
        if backup_for is not None:
            older = "The older copy is still there." if path.exists() else "No older copy exists."
            raise AmdError(f"No new copy of {backup_for} was saved in {COPIES} ({error}). {older} "
                           "Fix: run the same command again.") from error
        raise AmdError(f"{path} could not be written ({error}). The file as it was is in {COPIES}.") from error
    finally:
        temp.unlink(missing_ok=True)


def is_python(app: dict) -> bool:
    path = app.get("exe_path") or app.get("standalone_executable") or ""
    return path.lower().endswith("\\python.exe")


def names_python(path: Path) -> bool:
    """True when the file lists python.exe as an app."""
    text = read(path)
    if text is None:
        return False
    try:
        return any(is_python(app) for app in json.loads(text)["games"])
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise unknown_form(path) from error


def without_python(text: str) -> str:
    """The text without its python.exe apps; every other character stays the same."""
    wanted = json.loads(text)
    wanted["games"] = [app for app in wanted["games"] if not is_python(app)]
    start = text.index('"games": [')
    for block in reversed(list(re.finditer(r"        \{\r?\n.*?\r?\n        \}(,?)\r?\n", text[start:], re.S))):
        if not is_python(json.loads(block.group().strip().rstrip(","))):
            continue
        before = text[:start + block.start()]
        if not block.group(1):  # the last app: the comma before it goes too
            before = re.sub(r",(\r?\n)$", r"\1", before)
        text = before + text[start + block.end():]
    if json.loads(text) != wanted:
        raise ValueError("the apps are not where they were expected")
    return text


def with_skips(text: str) -> str:
    """The text with python.exe on AMD's list of programs to skip."""
    wanted = json.loads(text)
    have = {program["exe_name"] for program in wanted["blacklisted_executables"]}
    new = [name for name in SKIPPED if name not in have]
    eol = "\r\n" if "\r\n" in text else "\n"
    head = f'"blacklisted_executables": [{eol}'
    text = text.replace(head, head + "".join(f'        {{{eol}            "exe_name": "{name}"{eol}        }},{eol}' for name in new))
    wanted["blacklisted_executables"][:0] = [{"exe_name": name} for name in new]
    if json.loads(text) != wanted:
        raise ValueError("the skip list is not where it was expected")
    return text


def changed(path: Path, text: str) -> str:
    """The text that apply makes of the file."""
    try:
        text = without_python(text)
        return with_skips(text) if path == known_apps() else text
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise unknown_form(path) from error


def keep_copy(path: Path, text: str) -> None:
    """Only for a file that apply changes now: a copy is then always a file from before apply, never one with its change."""
    write(COPIES / path.name, text, backup_for=path)


def new_text(action: str, path: Path) -> "str | None":
    """What `action` makes of the file, or None when it has nothing to do there.

    undo puts the copy back only when the file is exactly that copy with the change of apply. After an update of AMD
    Software it is not, and the copy would put an older list back."""
    text = read(path)
    if text is None:
        return None
    if action == "apply":
        new = changed(path, text)
    else:
        new = read(COPIES / path.name)
        if new is None or changed(path, new) != text:
            return None
    return new if new != text else None


def undo_state(path: Path) -> str:
    """The file's state for undo: applied, restored, changed since apply, no copy or absent."""
    text = read(path)
    if text is None:
        return "absent"
    copy = read(COPIES / path.name)
    if copy is None:
        return "no copy"
    if text == copy:
        return "restored"
    return "applied" if changed(path, copy) == text else "changed"


def state() -> str:
    """FINE, TRACKED or ABSENT (no AMD Software here). Raises AmdError when a file has an unknown form."""
    if not installed():
        return ABSENT
    return TRACKED if names_python(known_apps()) or names_python(found_apps()) else FINE


def notice() -> str:
    """The line for setup.py and the VM's terminal profiles: AMD Software tracks Python, or it cannot be told. Else ""."""
    try:
        if state() != TRACKED:
            return ""
    except (AmdError, OSError) as error:
        return f"Whether AMD Software tracks Python could not be checked: {error}"
    return ("AMD Software tracks python.exe, which can make starts of Python stall for about a second, also at "
            f"each tool call of a chat. To stop that: `python \"{SCRIPT.as_posix()}\" apply` (Windows asks for administrator rights)")


def is_admin() -> bool:
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def signed_in_user() -> str:
    """The user of this Windows session, also when this program runs as another account. "" without one."""
    wts = ctypes.WinDLL("wtsapi32")
    name, size = ctypes.c_wchar_p(), ctypes.c_ulong()
    this_session, user_name = ctypes.c_ulong(-1), 5  # WTS_CURRENT_SESSION, WTSUserName
    if not wts.WTSQuerySessionInformationW(None, this_session, user_name, ctypes.byref(name), ctypes.byref(size)):
        return ""
    try:
        return name.value or ""
    finally:
        wts.WTSFreeMemory(name)


def other_account() -> str:
    """Why this run may change nothing when it is not the signed-in user's: it would take another user's files. Else ""."""
    own, signed_in = os.environ.get("USERNAME", ""), signed_in_user()
    if own.lower() == signed_in.lower():
        return ""
    return (f"this runs as the account {own or 'without a name'}, but {signed_in or 'nobody'} is signed in to this Windows "
            "session. Fix: sign in to Windows with an account that is an administrator, and run it there.")


def running() -> bool:
    result = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {PROGRAM}", "/NH"], capture_output=True, text=True, errors="replace")
    return PROGRAM.lower() in result.stdout.lower()


def stop_amd() -> None:
    if not running():
        return
    result = subprocess.run(["taskkill", "/F", "/IM", PROGRAM], capture_output=True, text=True, errors="replace")
    deadline = time.monotonic() + STOP_WAIT
    while running():
        if time.monotonic() >= deadline:
            raise AmdError(f"AMD Software ({PROGRAM}) still runs, so nothing was changed. {result.stderr.strip()} "
                           "Fix: end it in Task Manager, and run this again.")
        time.sleep(0.2)


def change_as_admin(action: str) -> None:
    """The part that needs administrator rights: stops AMD Software and changes its own list."""
    stop_amd()
    if (text := new_text(action, known_apps())) is not None:
        write(known_apps(), text)


class ShellExecuteInfo(ctypes.Structure):
    """SHELLEXECUTEINFOW of the Windows API."""
    _fields_ = [("cbSize", ctypes.c_ulong), ("fMask", ctypes.c_ulong), ("hwnd", ctypes.c_void_p),
                ("lpVerb", ctypes.c_wchar_p), ("lpFile", ctypes.c_wchar_p), ("lpParameters", ctypes.c_wchar_p),
                ("lpDirectory", ctypes.c_wchar_p), ("nShow", ctypes.c_int), ("hInstApp", ctypes.c_void_p),
                ("lpIDList", ctypes.c_void_p), ("lpClass", ctypes.c_wchar_p), ("hkeyClass", ctypes.c_void_p),
                ("dwHotKey", ctypes.c_ulong), ("hIcon", ctypes.c_void_p), ("hProcess", ctypes.c_void_p)]


def run_elevated(arguments: list) -> int:
    """Runs this script with administrator rights and no window, and waits. Returns its exit code.
    ShellExecuteEx and not ShellExecute, because only that gives a process to wait for."""
    shell32, kernel32 = ctypes.WinDLL("shell32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    keep_process, no_error_window = 0x40, 0x400  # SEE_MASK_NOCLOSEPROCESS, SEE_MASK_FLAG_NO_UI
    no_window, forever = 0, 0xFFFFFFFF  # SW_HIDE, INFINITE
    info = ShellExecuteInfo(fMask=keep_process | no_error_window, lpVerb=VERB, lpFile=sys.executable, nShow=no_window,
                            lpParameters=subprocess.list2cmdline(["-I", str(SCRIPT), *arguments]))
    info.cbSize = ctypes.sizeof(info)
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        error = ctypes.get_last_error()
        if error == CANCELLED:
            raise AmdError("you gave no administrator rights at the Windows prompt, so nothing was changed. "
                           "Run it again and choose Yes.")
        raise AmdError(f"Windows did not start it with administrator rights ({ctypes.FormatError(error).strip()}), so "
                       "nothing was changed. Fix: run the same command in Windows PowerShell as administrator.")
    process, code = ctypes.c_void_p(info.hProcess), ctypes.c_ulong()
    try:
        kernel32.WaitForSingleObject(process, ctypes.c_ulong(forever))
        kernel32.GetExitCodeProcess(process, ctypes.byref(code))
    finally:
        kernel32.CloseHandle(process)
    return code.value


def change_with_prompt(action: str) -> None:
    """change_as_admin in a run of its own, after the Windows prompt."""
    code = run_elevated(["--admin", action])
    if code == OTHER_ACCOUNT:
        raise AmdError("the administrator rights came from another account than the one signed in to Windows, so nothing "
                       "was changed. Fix: sign in to Windows with an account that is an administrator, and run it there.")
    if code:
        raise AmdError(f"the part with administrator rights failed (exit {code}). Fix: run the same command in Windows "
                       "PowerShell as administrator, which shows why.")


def start_amd() -> None:
    os.startfile(amd_folder() / PROGRAM)


def change(action: str) -> bool:
    """Runs apply or undo. Returns False when there was nothing to change."""
    files = [known_apps(), found_apps()]
    if action == "undo":
        texts = {path: read(COPIES / path.name) for path in files if undo_state(path) == "applied"}
    else:
        texts = {path: read(path) for path in files if new_text(action, path) is not None}
    if not texts:
        return False
    admin = is_admin()
    if admin and (problem := other_account()):
        raise AmdError(problem)
    if action == "apply":
        COPIES.mkdir(parents=True, exist_ok=True)
        for path, text in texts.items():
            keep_copy(path, text)
        print(f"Kept a copy of the AMD files in {COPIES}")
    was_running = running()
    if was_running:
        print(f"Stopping AMD Software ({PROGRAM}) for a moment.")
    try:
        (change_as_admin if admin else change_with_prompt)(action)
        # Read again now that AMD Software is stopped: it writes this file while it runs
        if (text := new_text(action, found_apps())) is not None:
            if action == "apply":
                keep_copy(found_apps(), read(found_apps()))
            write(found_apps(), text)
    finally:
        if was_running and not running():
            if admin:  # started from here it would get administrator rights too
                print("AMD Software is stopped. Start it again from the Start menu.")
            else:
                start_amd()
                print("Started AMD Software again.")
    if action == "undo" and (still := [str(path) for path in texts if undo_state(path) == "applied"]):
        raise AmdError(f"Undo could not restore {', '.join(still)}. Its copy is in {COPIES}. Fix: run the same command "
                       "again, and when that does not help, install AMD Software again, which brings its own list.")
    return True


def check() -> int:
    now = state()
    print({FINE: "Fine: AMD Software does not track python.exe.",
           ABSENT: "Nothing to do: there is no AMD Software here.",
           TRACKED: notice() + "."}[now])
    return EXIT_CODES[now]


def apply() -> int:
    if state() != TRACKED:
        return check()
    change("apply")
    if state() == TRACKED:
        raise AmdError("AMD Software still lists python.exe after the change. Fix: run it again, and when that does not "
                       f"help, ask a chat in {SCRIPT.parents[1].as_posix()} to look at scripts/{SCRIPT.name}.")
    return check()


def undo() -> int:
    if not installed():
        return check()
    applied = [path for path in (known_apps(), found_apps()) if undo_state(path) == "applied"]
    done = change("undo")
    states = {path: undo_state(path) for path in (known_apps(), found_apps())}
    if not done and "restored" not in states.values() and new_text("apply", known_apps()) is None:
        raise AmdError(f"{known_apps()} still has the change of apply, but its copy in {COPIES} is missing or the file changed "
                       "in another way, so undo cannot take it out safely. Fix: install AMD Software again, which brings "
                       "its own list.")
    restored = ", ".join(str(path) for path in applied if states[path] == "restored")
    print(f"Undone: put back {restored}." if restored else "Nothing to undo: no file with a copy is as apply left it.")
    left = {"no copy": f"there is no copy of it in {COPIES}. apply did not change it, or the copy is gone. If apply did "
                       "change it, install AMD Software again, which brings its own list.",
            "changed": "it changed since apply, so its copy would put an older list back."}
    for path, now in states.items():
        if now in left:
            print(f"Left as it is: {path}: {left[now]}")
    return 0


def main(arguments: list) -> int:
    actions = {"check": check, "apply": apply, "undo": undo}
    try:
        if len(arguments) == 2 and arguments[0] == "--admin" and arguments[1] in ("apply", "undo"):
            if other_account():
                return OTHER_ACCOUNT
            change_as_admin(arguments[1])
            return 0
        if len(arguments) > 1 or arguments and arguments[0] not in actions:
            print(__doc__, file=sys.stderr)
            return 1
        return actions[arguments[0] if arguments else "check"]()
    except (AmdError, OSError) as error:
        print(f"STOP: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
