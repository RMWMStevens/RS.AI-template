"""
PreToolUse check for Write and Edit: blocks a mocked ILogger in C# test code.

A test that does not check what was logged needs NullLogger<T>.Instance, not a mock.
"""
import json
import os
import re
import sys

HOOK_DIR = os.path.dirname(os.path.abspath(__file__))
if HOOK_DIR not in sys.path:
    sys.path.insert(0, HOOK_DIR)  # `python -I` leaves the script's folder out
from cs_code import code_of  # noqa: E402

MOCKED_LOGGER = re.compile(r"\b(?:Mock|Mock\.Of|Substitute\.For)<\s*(?:[\w.]+\.)?ILogger\b")


def mock_lines(text):
    """Returns (number, line) for each code line that mocks ILogger."""
    found = []
    for number, line in enumerate(text.split("\n"), 1):
        if MOCKED_LOGGER.search(code_of(line)):
            found.append((number, line.strip()))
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
    if not path.lower().endswith(".cs") or "Tests" not in path:
        return 0
    found = mock_lines(tool_input.get("content") or tool_input.get("new_string") or "")
    if not found:
        return 0

    # The Windows code page cannot print every character, and a crash here blocks the write.
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    report = [
        "\U0001F534 Guardrail violation: use NullLogger<T>, not a mocked ILogger (guardrails/testing.md)",
        f"File: {path}",
        *(f"  Line {number}: {line}" for number, line in found),
        "Fix: pass NullLogger<T>.Instance, unless the test asserts on a logged message.",
        "Why: a mock logger that no assertion reads adds setup and tests nothing.",
        "If the test does assert on a log call, ask the user before you work around this hook.",
    ]
    print("\n".join(report), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
