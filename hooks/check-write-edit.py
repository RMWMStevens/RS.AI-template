"""
Runs a group of check scripts in one Python process, which is much faster than one process each.

Usage: check-write-edit.py [write-edit|shell|read], with the hook input JSON on stdin.

Each check stays a script of its own: it runs here as __main__, with fresh streams.
Exit 2 means a check blocked. Exit 1 means a check failed. With exit 0, stderr holds what the checks wrote there.

A stage chat of the RS Autopilot has `RS_CHAT_STAGE` in its environment (`chat_settings` in autopilot_body.py sets it).
There the shell and write-edit groups also run the autopilot's guard, so one process does both: the chat's settings name
the same hook handler as yours, and Claude Code runs a handler that two settings files define only once. `run_group`
leaves the guard out, because Vibe calls it and has guard rules of its own.

This file imports no sibling module, so it works next to any set of checks.
"""
import io
import json
import os
import sys
from importlib.machinery import SourceFileLoader

HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))

GROUPS = {
    "write-edit": [
        "check-pii-in-logs.py",
        "check-anonymous-endpoints.py",
        "check-hardcoded-secrets.py",
        "check-comment-rules.py",
        "check-test-logger-mock.py",
        "check-iconfiguration-usage.py",
    ],
    "shell": [
        "check-destructive-git.py",
        "check-deletes.py",
        "check-unattended.py",
        "check-secret-reads.py",
    ],
    "read": [  # the Read and Grep tools
        "check-secret-reads.py",
    ],
}
GUARD = os.path.join(os.path.dirname(HOOKS_DIR), "scripts", "autopilot", "hooks", "guard.py")
GUARDED_GROUPS = ("shell", "write-edit")  # the guard judges the calls of these tools too


class _Capture(io.BytesIO):
    """Keeps its bytes when a check drops a text stream around it, which closes the buffer."""

    def close(self):
        pass


def _text_writer(buffer, errors):
    # The default newline setting writes the same line ends as a real stdout or stderr.
    return io.TextIOWrapper(buffer, encoding="utf-8", errors=errors, write_through=True)


def run_check(path: str, payload: bytes, args: tuple = ()) -> tuple[int, bytes, bytes]:
    """Returns the exit code, stdout and stderr of one check script run on this input, with these arguments."""
    path = os.path.abspath(path)
    out, err = _Capture(), _Capture()
    # This list holds the streams, so that a check which replaces one does not close it.
    streams = [
        io.TextIOWrapper(io.BytesIO(payload), encoding="utf-8"),
        _text_writer(out, "strict"),
        _text_writer(err, "backslashreplace"),
    ]
    module = type(sys)("__main__")
    module.__file__ = path

    saved_streams = sys.stdin, sys.stdout, sys.stderr
    saved_argv, saved_path = sys.argv, sys.path[:]
    saved_main = sys.modules.get("__main__")
    sys.stdin, sys.stdout, sys.stderr = streams
    sys.argv = [path, *args]
    sys.modules["__main__"] = module
    code = 0
    try:
        try:
            # get_code reads and writes __pycache__, so an unchanged check is not compiled again.
            exec(SourceFileLoader("__main__", path).get_code("__main__"), module.__dict__)
        except SystemExit as stop:
            if isinstance(stop.code, int):
                code = stop.code
            elif stop.code is not None:
                print(stop.code, file=sys.stderr)
                code = 1
        except BaseException:
            import traceback  # slow to import, and only needed for a crash

            traceback.print_exc()
            code = 1
        # A check may have put its own stream in place, with text still waiting in it.
        for stream in (sys.stdout, sys.stderr):
            if not stream.closed:
                stream.flush()
    finally:
        sys.stdin, sys.stdout, sys.stderr = saved_streams
        sys.argv, sys.path[:] = saved_argv, saved_path
        if saved_main is None:
            sys.modules.pop("__main__", None)
        else:
            sys.modules["__main__"] = saved_main
    return code, out.getvalue(), err.getvalue()


def _merge(answers):
    """Returns the hook JSON of all answers as one object in UTF-8, or nothing."""
    if not answers:
        return b""
    merged = answers[0]
    if len(answers) > 1:
        with_context = []
        for answer in answers:
            specific = answer.get("hookSpecificOutput")
            if isinstance(specific, dict) and specific.get("additionalContext"):
                with_context.append(specific)
        if with_context:
            base = merged.get("hookSpecificOutput") or with_context[0]
            joined = "\n\n".join(str(item["additionalContext"]) for item in with_context)
            merged["hookSpecificOutput"] = {**base, "additionalContext": joined}
    return json.dumps(merged, ensure_ascii=False).encode("utf-8", "replace")


def run_group(group: str, payload: bytes) -> tuple[int, bytes, bytes]:
    """Runs every check of a group. Returns the combined exit code, stdout and stderr."""
    blocks, failures, notes, answers = [], [], [], []
    for name in GROUPS[group]:
        code, out, err = run_check(os.path.join(HOOKS_DIR, name), payload)
        if code == 2:
            blocks.append(err)
        elif code != 0:
            failures.append(f"{name} failed with exit code {code}:\n".encode() + err)
        else:
            notes.append(err)  # a check that lets the call pass may still have something to say
        if out.strip():
            try:
                answer = json.loads(out.decode("utf-8"))
                if not isinstance(answer, dict):
                    raise ValueError("not an object")
                answers.append(answer)
            except ValueError:
                shown = out.decode("utf-8", "replace").strip()[:500]
                failures.append(f"{name} printed output that is not hook JSON: {shown}".encode())
    final = 2 if blocks else 1 if failures else 0
    message = b"\n".join(blocks + failures) if final else b"".join(notes)
    return final, _merge(answers), message


def run_guard(payload: bytes):
    """Returns the exit code and stderr of the autopilot's guard, or None outside a stage chat."""
    stage = os.environ.get("RS_CHAT_STAGE")
    if stage is None:
        return None
    # The feature's folder is {autopilot folder}/items/{key}.
    item = os.environ.get("RS_STAGE_ITEM", "")
    items, key = os.path.split(os.path.normpath(item))
    if not stage or not key or os.path.basename(items) != "items":
        message = (f"BLOCKED by the RS Autopilot guard: this chat's environment names a stage ({stage!r}), but "
                   f"RS_STAGE_ITEM is {item!r}, which is no feature's folder. The guard cannot judge the call. "
                   "End the turn and say so.\n")
        return 2, message.encode("utf-8")
    code, _, err = run_check(GUARD, payload, (key, os.path.dirname(items), stage))
    return code, err


def main():
    group = sys.argv[1] if len(sys.argv) > 1 else "write-edit"
    if group not in GROUPS:
        valid = ", ".join(GROUPS)
        print(f"check-write-edit.py: unknown group '{group}'. Use one of: {valid}.", file=sys.stderr)
        return 1
    payload = sys.stdin.buffer.read()
    # The guard runs first, so that no check can change what it sees.
    guard = run_guard(payload) if group in GUARDED_GROUPS else None
    code, out, err = run_group(group, payload)
    if guard:
        guard_code, guard_err = guard
        if guard_code == 0:
            err = guard_err + err
        else:
            # With code 0, `err` holds only notes, and a block leaves those out.
            err = guard_err + (err if code else b"")
            code = 2 if 2 in (guard_code, code) else 1
    sys.stdout.buffer.write(out)
    sys.stderr.buffer.write(err)
    return code


if __name__ == "__main__":
    sys.exit(main())
