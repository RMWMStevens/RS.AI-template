"""Vibe's plan usage for the status line, `autopilot.py status` and balancing builds: the text that Vibe's `/usage`
shows, read through `vibe-acp` (ACP: JSON-RPC, one message per line, on stdin and stdout) and saved as `usage.vibe.json`
in the autopilot's folder. It asks no model and reads no token: Vibe signs itself in. The autopilot's loop starts it
while a Vibe run is at work. `autopilot.py status` reads it again when the last reading is over an hour old, and the loop
reads it before a build is placed when the last reading is a day old (docs/autopilot.md, The Vibe builder).
`scripts/statusline.py` shows what it saved.

    python vibe_plan.py [--folder <autopilot folder>] [--quiet]

A read that fails keeps the last file. With `--quiet` (the loop, whose log gets the output) it prints only the first
failure after a read that worked.
"""
import argparse
import collections
import contextlib
import importlib.util
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

SELF = Path(__file__).resolve()
EVERY = 15 * 60  # seconds between the loop's reads while a Vibe run is at work
TIME_LIMIT = 45  # seconds for one read; 4 to 5 s measured on 24 Dec 2026
CLOSE_LIMIT = 10  # seconds for vibe-acp to end after its stdin closed
FILE = "usage.vibe.json"
FAILED = "usage.vibe.failed"  # there since the loop's last read failed, so that the next failure is not logged again
# The lines of `_month_line` and `_window_line` in Vibe's acp/commands/controller.py. Vibe 3.2.7 prints the month only,
# 3.2.8 and later also a line per window.
MONTH = re.compile(r"^Vibe plan: (\d{1,4})% used(?:, resets on (\d{1,2} [A-Z][a-z]{2} \d{4}))?", re.MULTILINE)
WEEK = re.compile(r"^- Week: (?:(\d{1,4})% used(?:, resets [A-Z][a-z]{2} (\d{1,2} [A-Z][a-z]{2} \d\d:\d\d))?"
                  r"|starts with your next request)", re.MULTILINE)
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class ReadFailed(Exception):
    """Why there is no number."""


def autopilot_folder():
    return os.environ.get("RS_AUTOPILOT_HOME") or os.path.join(os.path.expanduser("~"), ".rs-autopilot")


def load(name):
    """The script `{name}.py` next to this one, as a module: `python -I` leaves this folder off the import path."""
    spec = importlib.util.spec_from_file_location(name, SELF.parent / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def acp_command():
    """The `vibe-acp` to start: VIBE_ACP_BIN (a test's stand-in), else that of the version the autopilot keeps up to date
    (vibe_update.py), else `vibe-acp` on PATH, else None."""
    return os.environ.get("VIBE_ACP_BIN") or load("vibe_update").current("vibe-acp") or shutil.which("vibe-acp")


def end_tree(process):
    load("run_tree").end_tree(process)


def ask_usage(exe, cwd, limit=TIME_LIMIT):
    """The text of `/usage` from one `vibe-acp` process. The process and its children have ended when this returns."""
    env = {k: v for k, v in os.environ.items() if k != "MISTRAL_API_KEY"}  # a set key wins over Vibe's own sign-in
    process = subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd,
                               env=env, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
                               start_new_session=os.name != "nt")
    lines = queue.Queue()

    def pump():
        with contextlib.suppress(OSError, ValueError):
            for one in process.stdout:
                lines.put(one)
        lines.put(None)

    errors = collections.deque(maxlen=1)  # the last line of stderr: why vibe-acp ended

    def drain():
        with contextlib.suppress(OSError, ValueError):
            for one in process.stderr:
                if one.strip():
                    errors.append(one.strip())

    pumper = threading.Thread(target=pump, daemon=True)
    pumper.start()
    drainer = threading.Thread(target=drain, daemon=True)
    drainer.start()
    end = time.monotonic() + limit

    def call(number, method, params):
        """(the result of the request, the text the agent sent meanwhile)."""
        process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": number, "method": method, "params": params}) + "\n")
        process.stdin.flush()
        text = []
        while True:
            try:
                got = lines.get(timeout=max(0, end - time.monotonic()))
            except queue.Empty:
                raise ReadFailed(f"no answer to {method} within {limit} seconds") from None
            if got is None:
                drainer.join(1)
                why = f": {errors[0][:200]}" if errors else ""
                raise ReadFailed(f"vibe-acp ended before it answered {method}{why}")
            try:
                message = json.loads(got)
                update = (message.get("params") or {}).get("update") or {}
                if update.get("sessionUpdate") == "agent_message_chunk":
                    text.append(str(update["content"].get("text", "")))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue  # not a message of the protocol
            if message.get("id") == number and "method" not in message:
                if "error" in message:
                    raise ReadFailed(f"{method}: {message['error']}"[:200])
                return message.get("result") or {}, "".join(text)

    try:
        call(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        session = call(2, "session/new", {"cwd": str(cwd), "mcpServers": []})[0]["sessionId"]
        return call(3, "session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "/usage"}]})[1]
    finally:
        # Closing stdin first lets Vibe end by itself and remove its session lock
        with contextlib.suppress(OSError):
            process.stdin.close()
        try:
            process.wait(CLOSE_LIMIT)
        except subprocess.TimeoutExpired:
            end_tree(process)
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(CLOSE_LIMIT)
        for thread, pipe in ((pumper, process.stdout), (drainer, process.stderr)):
            thread.join(1)
            if not thread.is_alive():  # a child that goes on can hold the pipe open: closing it would then wait
                pipe.close()


def week_reset(text, now):
    """The local time of a week reset such as `11 Jan 09:00`, which names no year: the one nearest to `now`."""
    times = []
    for year in (now.year - 1, now.year, now.year + 1):
        with contextlib.suppress(ValueError):  # 29 Feb in another year
            times.append(datetime.strptime(f"{text} {year}", "%d %b %H:%M %Y"))
    return min(times, key=lambda t: abs(t - now), default=None)


def window(percent, reset):
    """A window of the usage: `resets` (the reset as epoch seconds) only when Vibe names it."""
    return {"percent": percent, **({"resets": reset.timestamp()} if reset else {})}


def parse(text, now=None):
    """{'month': {'percent': n, 'resets': epoch}, 'week': {...}} from the text of `/usage`, the week only when Vibe prints
    it, a reset only when it names one (the week's is a local time; the month's is a date only, read as local midnight).
    A text with no month percentage is a ReadFailed with its first line: not signed in, no plan, or Vibe could not read
    it."""
    month = MONTH.search(text)
    if not month:
        raise ReadFailed((text.strip().splitlines() or ["/usage gave no text"])[0][:200])
    reset = None
    with contextlib.suppress(ValueError, TypeError):  # no date, or one that does not exist
        reset = datetime.strptime(month.group(2), "%d %b %Y")
    usage = {"month": window(int(month.group(1)), reset)}
    if week := WEEK.search(text):
        reset = week_reset(week.group(2), now or datetime.now()) if week.group(2) else None
        usage["week"] = window(int(week.group(1) or 0), reset)
    return usage


def read_usage(folder, limit=TIME_LIMIT):
    """Reads the plan usage and saves it in `folder`. Returns what it saved."""
    exe = acp_command()
    if not exe:
        raise ReadFailed("`vibe-acp` is not on PATH: install Mistral Vibe (uv tool install mistral-vibe)")
    os.makedirs(folder, exist_ok=True)
    usage = {"at": time.time(), **parse(ask_usage(exe, folder, limit))}
    temp = os.path.join(folder, f"usage.vibe.{os.getpid()}.tmp")  # the status line removes a temp file left for a day
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(usage, f)
    os.replace(temp, os.path.join(folder, FILE))
    return usage


def at_work(state, folder, alive):
    """True while a Vibe run goes on: a step of a Vibe stage (not the checks alone or a Claude review), a run of
    `autopilot.py vibe-check` (also of a Claude stage), or a round of `autopilot.py review` that is on Vibe. `alive` says
    whether a process token is still running."""
    for item in state.get("items", {}).values():
        run = item.get("vibe") or {}
        if run.get("phase") != "checks" and not (run.get("last") or {}).get("claude") and alive(run.get("pid")):
            return True
    for check in Path(folder, "vibe-checks").glob("*/*"):  # {key}/{run}, as scripts/autopilot/vibe_checks.py lays them out
        if not (check / "run" / "exit.json").is_file():
            with contextlib.suppress(OSError, ValueError):
                if alive((check / "pid").read_text(encoding="utf-8").strip()):
                    return True
    try:
        with os.scandir(os.path.join(folder, "reviews")) as entries:
            reviews = [e.path for e in entries if e.is_dir()]
    except OSError:
        return False
    for review in reviews:
        vibe = os.path.join(review, "vibe")  # made by the Vibe round, which ends with an exit.json
        if not os.path.isdir(vibe) or os.path.isfile(os.path.join(vibe, "exit.json")) \
                or os.path.isfile(os.path.join(review, "result.json")):
            continue
        with contextlib.suppress(OSError, ValueError):
            if alive(Path(review, "pid").read_text(encoding="utf-8").strip()):
                return True
    return False


def loop_read(state, folder, alive, spawn):
    """One call of the autopilot's loop. Starts a read at most every EVERY seconds while a Vibe run is at work, and once
    after the last one ended. `spawn` starts `python <args>` detached, so the read never holds up a tick. Keeps its place
    in `state['vibeUsage']`."""
    working = at_work(state, folder, alive)
    seen = state.get("vibeUsage") or {}
    if not working and not seen.get("atWork"):
        return
    now = time.time()
    due = not working or not 0 <= now - seen.get("at", 0) < EVERY
    state["vibeUsage"] = {"atWork": working, "at": now if due else seen["at"]}  # before the start: one that fails waits its turn
    if due:
        spawn([str(SELF), "--folder", folder, "--quiet"])


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="vibe_plan.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--folder", default=autopilot_folder())
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    marker = os.path.join(args.folder, FAILED)
    try:
        usage = read_usage(args.folder)
    except Exception as e:  # noqa: BLE001  any cause: the last file stays
        first = not os.path.exists(marker)
        if first or not args.quiet:
            why = str(e) if isinstance(e, ReadFailed) else repr(e)
            later = f" To see it: python \"{SELF}\". Not logged again until a read works." if args.quiet else ""
            print(f"{datetime.now():%Y-%m-%d %H:%M:%S} vibe plan usage: could not read it ({why}). The status line "
                  f"keeps the last reading until its reset.{later}")
        if first and args.quiet:
            with contextlib.suppress(OSError):
                Path(marker).write_text(f"{e!r}\n", encoding="utf-8")
        return 1
    with contextlib.suppress(OSError):
        os.remove(marker)
    if not args.quiet:
        print(", ".join(f"{name} {usage[name]['percent']}%" for name in ("month", "week") if name in usage))
    return 0


if __name__ == "__main__":
    sys.exit(main())
