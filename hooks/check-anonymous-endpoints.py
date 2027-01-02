"""
PreToolUse check for Write and Edit: blocks C# that declares an anonymous HTTP trigger.

Passes a health check file, and a line marked with `// anonymous-ok: <reason>` on it or just above.
"""
import json
import os
import re
import sys

HOOK_DIR = os.path.dirname(os.path.abspath(__file__))
if HOOK_DIR not in sys.path:
    sys.path.insert(0, HOOK_DIR)  # `python -I` leaves the script's folder out
from cs_code import code_of  # noqa: E402

OPT_OUT = re.compile(r"anonymous-ok:\s*\S")
HEALTH = re.compile(r"health(?!care)", re.IGNORECASE)


def open_lines(text):
    """Returns (number, line) for each line that allows anonymous access without saying why."""
    found = []
    previous = ""
    for number, line in enumerate(text.split("\n"), 1):
        if (
            "AuthorizationLevel.Anonymous" in code_of(line)
            and not OPT_OUT.search(line)
            and not OPT_OUT.search(previous)
        ):
            found.append((number, line.strip()))
        previous = line
    return found


def main():
    try:
        data = json.loads(sys.stdin.buffer.read())
    except ValueError:
        return 0
    if data.get("tool_name") not in ("Write", "Edit"):
        return 0
    tool_input = data.get("tool_input", {})
    path = tool_input.get("file_path", "")
    if not path.lower().endswith(".cs") or HEALTH.search(path.replace("\\", "/").rsplit("/", 1)[-1]):
        return 0
    found = open_lines(tool_input.get("content") or tool_input.get("new_string") or "")
    if not found:
        return 0

    # The Windows code page cannot print every character, and a crash here blocks the write.
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    report = [
        "\U0001F534 Guardrail violation: anonymous HTTP endpoint (guardrails/security.md)",
        f"File: {path}",
        *(f"  Line {number}: {line}" for number, line in found),
        "Fix: use AuthorizationLevel.Function at minimum.",
        "If anonymous access is on purpose, add `// anonymous-ok: <reason>` on the same line or the line above.",
        "For an Edit, include the marker in the submitted replacement text; surrounding file text is not read.",
    ]
    print("\n".join(report), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
