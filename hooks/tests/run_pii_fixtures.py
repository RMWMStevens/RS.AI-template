"""Runs the cases of fixtures/pii-in-logs.json against check-pii-in-logs.py.

Exit 0 when all pass, 1 otherwise.
"""
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TESTS = Path(__file__).resolve().parent
HOOK = TESTS.parent / "check-pii-in-logs.py"
FIXTURE = TESTS / "fixtures" / "pii-in-logs.json"
HIT = re.compile(r"  Line (\d+):")


def load_hook():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("check_pii_in_logs", HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def expand(cases):
    for case in cases:
        if "each" not in case:
            yield case
            continue
        for value in case["each"]:
            copy = dict(case, id=case["id"].replace("$X", value))
            if "content" in case:
                copy["content"] = [line.replace("$X", value) for line in case["content"]]
            if "new" in case:
                copy["new"] = case["new"].replace("$X", value)
            yield copy


def joined(lines, crlf=False):
    text = "".join(line + "\n" for line in lines)
    return text.replace("\n", "\r\n") if crlf else text


def build(case, folder):
    """Returns the hook input of one case, and writes the file an Edit reads."""
    kind = case.get("kind", "inline")
    if kind == "raw":
        return case["data"]
    tool = case.get("tool", "Write")
    path = case.get("path", "case.txt")
    if tool != "Edit":
        lines = (case.get("head", [])
                 + case.get("content", []) * case.get("repeat_lines", 1)
                 + case.get("tail", []))
        if kind == "deep_template_nesting":
            depth = case["depth"]
            lines.insert(0, "const nested = " + "`${" * depth + "x" + "}`" * depth + ";")
        content = joined(lines, case.get("crlf", False))
        return {"tool_name": tool, "tool_input": {"file_path": path, "content": content}}

    target = Path(folder) / path
    if "disk_bytes" in case:
        target.write_bytes(bytes.fromhex(case["disk_bytes"]))
    elif case["disk"] is not None:
        target.write_bytes(joined(case["disk"], case.get("crlf", False)).encode("utf-8"))
    else:
        target = Path(folder) / ("missing-" + target.name)
    tool_input = {
        "file_path": target.name if case.get("relative") else str(target),
        "old_string": case["old"],
        "new_string": case["new"],
    }
    if "replace_all" in case:
        tool_input["replace_all"] = case["replace_all"]
    return {"tool_name": tool, "tool_input": tool_input, "cwd": str(folder)}


def run_case(hook, case):
    """Returns what is wrong with a case, or None."""
    with tempfile.TemporaryDirectory() as folder:
        try:
            code, message = hook.evaluate(build(case, folder))
        except Exception as error:
            return f"raised {type(error).__name__}: {error}"
    if code != case["expect"]:
        return f"exit {code}, expected {case['expect']}"
    if "expect_lines" in case:
        matches = (HIT.match(line) for line in "\n".join(message).split("\n"))
        lines = sorted({int(match.group(1)) for match in matches if match})
        if lines != case["expect_lines"]:
            return f"lines {lines}, expected {case['expect_lines']}"
    return None


def broken(*args, **kwargs):
    raise RuntimeError("broken on purpose")


def check_survives(hook, name, line):
    """With one part of the hook broken, this write must still be blocked."""
    original = getattr(hook, name)
    setattr(hook, name, broken)
    hook.DEBUG_RAISE = False
    try:
        data = {"tool_name": "Write", "tool_input": {"file_path": "case.ts", "content": line}}
        code, _ = hook.evaluate(data)
        return None if code == 2 else f"exit {code}, expected 2"
    except Exception as error:
        return f"raised {type(error).__name__}: {error}"
    finally:
        setattr(hook, name, original)
        hook.DEBUG_RAISE = True


def as_list(value):
    return [value] if isinstance(value, str) else value


def run_smoke(case):
    """Starts the real script and returns what is wrong, or None."""
    text = case["stdin_text"] if "stdin_text" in case else json.dumps(case["stdin"])
    try:
        done = subprocess.run(
            [sys.executable, str(HOOK)], input=text.encode("utf-8"),
            capture_output=True, timeout=30,
        )
    except Exception as error:
        return f"did not run: {type(error).__name__}: {error}"
    stderr = done.stderr.decode("utf-8", "replace")
    if done.returncode != case["exit"]:
        return f"exit {done.returncode}, expected {case['exit']}"
    for part in as_list(case.get("stderr_contains", [])):
        if part not in stderr:
            return f"stderr lacks {part!r}"
    for part in as_list(case.get("stderr_lacks", [])):
        if part in stderr:
            return f"stderr holds {part!r}"
    if case.get("stdout_empty") and done.stdout:
        return "stdout is not empty"
    if "Traceback" in stderr:
        return "stderr holds a traceback"
    return None


def main():
    started = time.perf_counter()
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    hook = load_hook()
    hook.DEBUG_RAISE = True
    failures, seen = [], set()

    cases = list(expand(fixture["cases"]))
    for case in cases:
        problem = "id used twice" if case["id"] in seen else run_case(hook, case)
        seen.add(case["id"])
        if problem:
            failures.append((case["id"], problem))

    checks = [
        ("survives-payload-crash", "find_payload_hits", "console.log(user.email);\n"),
        ("survives-marker-crash", "_has_marker",
         "console.log(address); // pii-log-ok: server name\n"),
    ]
    for case_id, name, line in checks:
        problem = check_survives(hook, name, line)
        if problem:
            failures.append((case_id, problem))

    for case in fixture["smoke"]:
        problem = run_smoke(case)
        if problem:
            failures.append((case["id"], problem))

    for case_id, problem in failures:
        print(f"FAIL {case_id}: {problem}")
    total = len(cases) + len(fixture["smoke"]) + len(checks)
    print(f"{total} cases, {len(failures)} failed, {time.perf_counter() - started:.2f} s")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
