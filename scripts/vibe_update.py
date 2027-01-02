"""Keeps Vibe up to date for the autopilot, which starts this once a day, detached (docs/autopilot.md, The Vibe builder).

    python vibe_update.py [--folder <autopilot folder>]

A running Vibe locks its own files on Windows, so each version has a folder of its own: `<folder>/vibe/{version}`. This
installs the newest release beside the one in use (`uv tool install`), runs the live checks on it, and only then do new
runs start with it. It also upgrades your own install (`uv tool upgrade mistral-vibe`) while no process runs from it.
What it could not do is in `<folder>/vibe/update.json`, and the loop tells it once.
"""
import argparse
import importlib.util
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import time
import tomllib
import uuid
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
RS = HERE.parent
PACKAGE = "mistral-vibe"
PYTHON_VERSION = "3.14"  # the Python of each install
FOLDER = "vibe"  # in the autopilot's folder
STATE = "update.json"  # in FOLDER: {"version", "previous", "newest", "problem": {"key", "text"}, "ownBroken"}
INSTALLED = "installed"  # a version's folder holds it once its install has ended well
VERSION = re.compile(r"\d+\.\d+\.\d+[0-9A-Za-z.+-]*")
EXE = ".exe" if os.name == "nt" else ""
INSTALL_LIMIT = 900  # seconds; 7 seconds measured on 24 Dec 2026, with the packages in uv's cache
CHECK_LIMIT = 1800  # seconds for one of the two live checks
BUILD_PROMPT = ("Write the file hello.txt with the content hello in the current folder. Then commit it: git add hello.txt, "
                "then git commit -m hello. Do not push. Then answer DONE.")


class Problem(Exception):
    """What could not be done. `key` names the cause: the loop tells each one once."""

    def __init__(self, key, text):
        super().__init__(text)
        self.key = key


def load(name, path=None):
    spec = importlib.util.spec_from_file_location(name, path or HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def autopilot_folder():
    return os.environ.get("RS_AUTOPILOT_HOME") or os.path.join(os.path.expanduser("~"), ".rs-autopilot")


def log(text):
    """A line for the autopilot's log, which the loop points this output at."""
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} vibe update: {text}", flush=True)


def read_state(folder):
    try:
        with open(os.path.join(folder, FOLDER, STATE), encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def save_state(folder, state):
    path = os.path.join(folder, FOLDER, STATE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    for attempt in range(20):  # Windows refuses the replace while another process reads the file
        try:
            return os.replace(path + ".tmp", path)
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.25)


def exe(folder, version, name="vibe"):
    return os.path.join(folder, FOLDER, version, "bin", name + EXE)


def current(name="vibe", folder=None):
    """The program `name` of the version new runs start with, or None while there is none."""
    folder = folder or autopilot_folder()
    version = read_state(folder).get("version")
    if not version:
        return None
    path = exe(folder, version, name)
    return path if os.path.isfile(path) else None


def uv_command():
    """The `uv` to start: VIBE_UV_BIN (a test's stand-in), else `uv` on PATH, else None."""
    return os.environ.get("VIBE_UV_BIN") or shutil.which("uv")


def run(args, timeout=120, env=None, cwd=None, stdin=None):
    return load("run_tree").outcome(args, timeout, env, cwd, stdin)


def last_line(*texts):
    lines = [line.strip() for text in texts for line in text.splitlines() if line.strip()]
    return lines[-1][:300] if lines else "no output"


def newest_release(uv):
    """The newest release uv would install."""
    code, out, err = run([uv, "pip", "compile", "--no-deps", "--no-header", "--no-annotate", "--python-version",
                          PYTHON_VERSION, "--refresh-package", PACKAGE, "-"], 120, stdin=PACKAGE + "\n")
    found = re.search(rf"^{PACKAGE}==({VERSION.pattern})", out, re.MULTILINE)
    if code != 0 or not found:
        raise Problem("lookup", f"the newest Vibe release could not be looked up, so it is not updated: {last_line(err, out)}")
    return found.group(1)


def remove(path):
    """Removes a folder, also its read-only files (git makes them), which `rmtree` leaves on Windows."""
    for root, _, files in os.walk(path):
        for name in files:
            try:
                os.chmod(os.path.join(root, name), stat.S_IREAD | stat.S_IWRITE)
            except OSError:
                pass
    shutil.rmtree(path, ignore_errors=True)


def install(uv, folder, version):
    """Installs `version` in its own folder, unless it is there already."""
    target = os.path.join(folder, FOLDER, version)
    if os.path.isfile(os.path.join(target, INSTALLED)) and os.path.isfile(exe(folder, version)):
        return
    remove(target)  # an install that stopped halfway
    env = {**os.environ, "UV_TOOL_DIR": os.path.join(target, "tools"), "UV_TOOL_BIN_DIR": os.path.join(target, "bin")}
    code, out, err = run([uv, "tool", "install", "--python", PYTHON_VERSION, f"{PACKAGE}=={version}"], INSTALL_LIMIT, env=env)
    if code != 0 or not os.path.isfile(exe(folder, version)):
        raise Problem(f"install:{version}", f"Vibe {version} did not install: {last_line(err, out)}")
    Path(target, INSTALLED).write_text(f"{datetime.now():%Y-%m-%d %H:%M}\n", encoding="utf-8")
    log(f"installed {version} in {target}")


def check_env(program):
    """The environment of a live check: the new version first on PATH and in VIBE_BIN, and no API key."""
    env = {k: v for k, v in os.environ.items() if k not in ("MISTRAL_API_KEY", "RS_VIBE_BUILDER", "RS_VIBE_ALLOW")}
    env["PATH"] = os.path.dirname(program) + os.pathsep + env.get("PATH", "")
    env["VIBE_BIN"] = program
    return env


def build_check(program, env):
    """One small build run through vibe_run.py in a throwaway repo. Returns "" or why it failed."""
    tmp = Path(tempfile.mkdtemp(prefix="vibe-check-"))
    repo, out = tmp / "repo", tmp / "out"
    out.mkdir(parents=True)
    repo.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "check@example.com"], ["config", "user.name", "Vibe check"],
                 ["config", "commit.gpgsign", "false"], ["commit", "-q", "--allow-empty", "-m", "start"],
                 ["checkout", "-q", "-b", "vibe-check"]):
        code, stdout, err = run(["git", "-C", str(repo), *args], env=env)
        if code != 0:
            remove(tmp)
            return f"git {args[0]} failed: {last_line(err, stdout)}"
    (out / "prompt.md").write_text(BUILD_PROMPT + "\n", encoding="utf-8")
    code, stdout, err = run([sys.executable, "-I", str(HERE / "vibe_run.py"), "run", "--cwd", str(repo), "--prompt-file",
                             str(out / "prompt.md"), "--out", str(out), "--session-id", str(uuid.uuid4()), "--branch",
                             "vibe-check", "--time-limit", "600", "--checks", f'"{sys.executable}" -c "open(\'hello.txt\')"'],
                            CHECK_LIMIT, env=env, cwd=repo)
    if code != 0:
        return f"the build run failed: {last_line(err, stdout)} (kept in {tmp})"
    remove(tmp)
    return ""


def live_checks(folder, version):
    """The live checks of a new version: it starts, the guards still deny (hooks/tests/run_vibe_guards.py, which calls
    `vibe` from PATH) and a small build run works. Returns "" or why they failed."""
    program = exe(folder, version)
    env = check_env(program)
    code, out, err = run([program, "--version"], 120, env=env)
    if code != 0 or version not in out:
        return f"`vibe --version` gave: {last_line(out, err)}"
    load("vibe_run").clear_leftovers()  # the guard checks start Vibe themselves, not through vibe_run.py
    for _ in range(2):  # a WARN is a guard that was not proven to deny (the model skipped the call): run them once more
        code, out, err = run([sys.executable, str(RS / "hooks" / "tests" / "run_vibe_guards.py")], CHECK_LIMIT, env=env)
        if code != 0:
            failed_lines = [line for line in out.splitlines() if line.startswith("FAIL")]
            return f"the guard checks failed: {failed_lines[-1][:300] if failed_lines else last_line(out, err)}"
        warned = [line for line in out.splitlines() if line.startswith("WARN")]
        if not warned:
            return build_check(program, env)
    return f"the guard checks were not proven: {warned[-1][:300]}"


def under(path, folder):
    return os.path.normcase(os.path.abspath(path)).startswith(os.path.normcase(os.path.abspath(folder)) + os.sep)


def process_images():
    return load("pc", HERE / "autopilot" / ("pc.py" if os.name == "nt" else "pc_linux.py")).process_images()


def stage_programs(folder):
    """The `vibe` of each Vibe build or change at work: it keeps that one, also when it resumes. None when the autopilot's
    state.json cannot be read: then nothing may be removed or upgraded."""
    for attempt in range(5):  # the loop replaces the file, and Windows refuses a read meanwhile
        try:
            with open(os.path.join(folder, "state.json"), encoding="utf-8") as f:
                items = json.load(f)["items"].values()
            return [i["vibe"]["bin"] for i in items if i.get("stage") in ("build", "change") and (i.get("vibe") or {}).get("bin")]
        except FileNotFoundError:
            return []  # no autopilot ran here yet
        except (OSError, ValueError, KeyError, AttributeError) as e:
            error = e
            time.sleep(0.2)
    log(f"state.json could not be read, so no Vibe folder is removed and your own install is not upgraded: {error!r}")
    return None


def clean(folder, keep):
    """Removes the folders of versions not in `keep`, unless a stage or a process still uses one."""
    root, stages = os.path.join(folder, FOLDER), stage_programs(folder)
    if stages is None:
        return
    used = [*stages, *process_images()]
    for name in os.listdir(root) if os.path.isdir(root) else []:
        target = os.path.join(root, name)
        if not os.path.isdir(target) or not VERSION.fullmatch(name) or name in keep or any(under(p, target) for p in used):
            continue
        if os.path.isfile(os.path.join(target, INSTALLED)):
            os.remove(os.path.join(target, INSTALLED))  # first: a removal that stops halfway is installed again
        remove(target)
        log(f"removed {name}")


def own_install(uv):
    """(its folder, its programs in the bin folder, its requirement) of your own uv install of Vibe, else None."""
    code, out, err = run([uv, "tool", "dir"])
    if code != 0 or not out:
        return None
    target = os.path.join(out.splitlines()[-1], PACKAGE)
    try:
        with open(os.path.join(target, "uv-receipt.toml"), "rb") as f:
            tool = tomllib.load(f)["tool"]
        programs = [os.path.normpath(e["install-path"]) for e in tool["entrypoints"]]
        requirement = next((r for r in tool["requirements"] if r.get("name") == PACKAGE), {})
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return target, programs, PACKAGE + requirement.get("specifier", "")


def version_of(program):
    """The version the program prints, or None when it does not run."""
    code, out, err = run([program, "--version"], 120)
    found = VERSION.search(out)
    return found.group(0) if code == 0 and found else None


def update_own(uv, folder, newest):
    """Upgrades your own install while no process runs from it. A locked file makes `uv tool upgrade` fail and remove
    `vibe.exe`, and `uv tool install --reinstall` with a file locked removes the packages (uv 0.14.0, 24 Dec 2026): so
    both run only with nothing running, the programs a failed upgrade removed are put back, and a `vibe` that still does
    not work is reinstalled."""
    found = own_install(uv)
    if not found:
        return
    target, programs, requirement = found
    program = next((p for p in programs if Path(p).stem.lower() == "vibe"), None)
    if not program:
        return
    names = {os.path.normcase(p) for p in programs}

    def in_use():
        return any(under(p, target) or os.path.normcase(p) in names for p in process_images())

    have, stages = version_of(program), stage_programs(folder)
    if have == newest or any(os.path.normcase(os.path.abspath(p)) in names for p in stages or []):
        return
    broken = Problem("own-broken", "your own Vibe install does not work. Close every Vibe, then run "
                                   f"`uv tool install --reinstall --python {PYTHON_VERSION} {requirement}` (the next run "
                                   "tries it too)")
    if stages is None or in_use():
        if have:
            return
        raise broken
    if have:
        saved = {p: Path(p).read_bytes() for p in programs if os.path.isfile(p)}
        code, out, err = run([uv, "tool", "upgrade", PACKAGE], INSTALL_LIMIT)
        for path, data in saved.items():  # a Vibe that started meanwhile locked a file
            if not os.path.isfile(path):
                try:
                    Path(path).write_bytes(data)
                except OSError as e:
                    raise broken from e
        after = version_of(program)
        if after:
            if code != 0:
                raise Problem("own-upgrade", f"the upgrade of your own Vibe install failed, it runs {after}: {last_line(err, out)}")
            if after != have:
                log(f"upgraded your own install from {have} to {after}")
            return
    if in_use():
        raise broken
    run([uv, "tool", "install", "--reinstall", "--python", PYTHON_VERSION, requirement], INSTALL_LIMIT)
    if not version_of(program):
        raise broken
    log("reinstalled your own install")


def failed(state, error):
    """Keeps what stopped the run in `state`, for the loop to tell: the first cause, under a key per cause."""
    if isinstance(error, Problem):
        key, text = error.key, str(error)
    else:
        key, text = f"error:{type(error).__name__}", f"the Vibe update stopped on an error: {error!r}"
    state.setdefault("problem", {"key": key, "text": text})
    state["ownBroken"] = key == "own-broken" or state.get("ownBroken", False)
    log(text)


def update(folder):
    """One run. Returns the state it saved."""
    state = read_state(folder)
    for key in ("problem", "ownBroken"):
        state.pop(key, None)
    try:
        uv = uv_command()
        if not uv:
            how = "winget install --id astral-sh.uv --exact" if os.name == "nt" else "curl -LsSf https://astral.sh/uv/install.sh | sh"
            raise Problem("uv", f"uv is not on PATH, so Vibe is not updated: `{how}`")
        newest = state["newest"] = newest_release(uv)
        if newest != state.get("version") or not current(folder=folder):
            install(uv, folder, newest)
            save_state(folder, state)
            if why := live_checks(folder, newest):
                raise Problem(f"checks:{newest}", f"Vibe {newest} failed the checks, so new runs stay on "
                                                  f"{state.get('version') or 'your own install'}: {why}")
            if state.get("version") != newest:
                state["previous"], state["version"] = state.get("version"), newest
            save_state(folder, state)
            log(f"{newest} passed the checks: new runs start with it")
        update_own(uv, folder, newest)
    except Exception as e:  # noqa: BLE001  any cause is told, not only a traceback in the log
        failed(state, e)
    try:
        clean(folder, {state.get("version"), state.get("previous"), state.get("newest")})
    except Exception as e:  # noqa: BLE001
        failed(state, e)
    try:
        save_state(folder, state)
    except OSError as e:  # nowhere to tell the loop: the log names the cause
        log(f"the result of this run could not be saved in update.json: {e!r}")
    return state


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="vibe_update.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--folder", default=autopilot_folder())
    args = ap.parse_args()
    return 1 if update(args.folder).get("problem") else 0


if __name__ == "__main__":
    sys.exit(main())
