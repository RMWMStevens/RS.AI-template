"""`subprocess.run` with a timeout that works when the program has started children, such as git with its remote helper
or an alias. `subprocess.run` ends only the program itself, then waits for its output, which stays open until the last
child ends. Loaded by path (scripts/vibe_run.py, scripts/vibe_plan.py, scripts/vibe_update.py, scripts/chat_cleanup.py,
scripts/git_work.py, scripts/autopilot/autopilot_body.py, hooks/check-destructive-git.py, hooks/me-sync.py, setup.py),
because `python -I` puts no script folder on the import path.
"""
import contextlib
import os
import signal
import subprocess

TASKKILL_LIMIT = 10  # seconds
DRAIN_LIMIT = 5  # seconds to wait for the last output after that: a child that goes on can still hold it open


def run_tree(args, timeout, input=None, **kwargs):
    """Runs `args` and returns its CompletedProcess with the output captured. `kwargs` go to Popen. On a timeout it ends
    the program and every child it can find, and raises `subprocess.TimeoutExpired`, as `subprocess.run` does. On
    Windows taskkill follows parent links, so a child whose parent has ended (Git's shell does that when it forks) can go
    on: the call then returns after DRAIN_LIMIT. Elsewhere the whole process group ends, so only a child that moved to a
    group or session of its own goes on."""
    p = subprocess.Popen(args, stdin=None if input is None else subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, start_new_session=os.name != "nt", **kwargs)
    try:
        out, err = p.communicate(input, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        end_tree(p)
        with contextlib.suppress(subprocess.TimeoutExpired):
            e.stdout, e.stderr = p.communicate(timeout=DRAIN_LIMIT)
        p.poll()
        raise
    except BaseException:  # Ctrl+C: leave nothing running
        end_tree(p)
        raise
    return subprocess.CompletedProcess(p.args, p.returncode, out, err)


def outcome(args, timeout, env=None, cwd=None, stdin=None, flags=0):
    """(exit code, stdout, stderr) of a command, without a window; one that does not start or does not end in time is exit
    code 1. `flags`: Windows creation flags, such as a priority class."""
    try:
        p = run_tree(args, timeout, input=stdin, env=env, cwd=cwd, text=True, encoding="utf-8", errors="replace",
                     creationflags=flags | 0x08000000 if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        return 1, "", f"{os.path.splitext(os.path.basename(args[0]))[0]} did not end within {timeout} seconds"
    except OSError as e:
        return 1, "", f"{args[0]} did not start: {e}"
    return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()


def end_tree(p):
    if os.name == "nt":
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=TASKKILL_LIMIT, creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(p.pid, signal.SIGKILL)
    p.kill()  # also when taskkill failed; does nothing to a program that has ended
