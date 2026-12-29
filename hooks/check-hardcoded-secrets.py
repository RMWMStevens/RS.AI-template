#!/usr/bin/env python3
"""PreToolUse hook for Write and Edit: block a literal secret in a file git would commit.

The message never shows the value. Other scripts load this file as a module, so
loading it must not run anything, and these names must stay: kind_of,
find_violations, signature_label, OPT_OUT, evaluate.
"""

import json
import os
import re
import sys

KINDS = (
    ((".yml", ".yaml"), "yaml"),
    ((".json",), "json"),
    ((".cs", ".ts", ".tsx", ".mts", ".cts", ".js", ".mjs", ".cjs", ".jsx"), "code"),
)

TEST_PATH = re.compile(
    r"[^/]\.Tests?/"
    r"|(?:^|/)__(?:tests|mocks)__/"
    r"|Tests?\.cs$"
    r"|\.(?:test|spec)\.[cm]?(?:js|ts|jsx|tsx)$"
)
LOCK_FILES = ("package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml")

# The reason is required.
OPT_OUT = re.compile(r"secret-ok:[ \t]*\S")

# A value that stands in for a secret, or points to one.
STAND_IN = re.compile(
    r"""
    \$\( | \$\{ | \$\[ | \#\{ | \{\{
    | %(?!25|2B|2F|3D)[\w:.-]+%          # %NAME%, but not a URL-encoded character
    | @Microsoft\.KeyVault\(
    | <[^<>]+>
    | x{4} | \*{3} | \.{3}
    | change[-_ ]?me | replace[-_ ]?me
    | your[-_ ]
    | example | placeholder | dummy | fake | sample | redacted
    """,
    re.I | re.X,
)

SHAPES = (
    ("private key", re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----")),
    ("JWT", re.compile(
        r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("storage account key", re.compile(r"AccountKey=[A-Za-z0-9+/=]{20,}")),
    ("Service Bus / Event Hubs shared access key",
     re.compile(r"SharedAccessKey=[A-Za-z0-9+/=]{20,}")),
    ("SAS signature", re.compile(r"[?&]sig=[A-Za-z0-9%+/=]{20,}")),
    ("SQL connection string with a password", re.compile(
        r"""(?:Server|Data Source)=[^;"'\n]+;.*\b(?:Password|Pwd)=[^;"'\s]{4,}""", re.I)),
    ("bearer token", re.compile(r"""["'`]Bearer [A-Za-z0-9._~+/=-]{20,}["'`]""")),
)
KEY_SHAPES = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}"
    r"|github_pat_[A-Za-z0-9_]{40,}"
    # A digit or capital keeps long CSS class names out.
    r"|sk-(?=[a-z_-]*[0-9A-Z])[A-Za-z0-9_-]{20,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|ASIA[0-9A-Z]{16}\b"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|AIza[A-Za-z0-9_-]{35})"
)

SECRET_WORD = (
    r"(?:api[_-]?key"
    r"|(?:access|private|secret|admin|write|management|signing|encryption|master"
    r"|function|account|shared[_-]?access)[_-]?key"
    r"|client[_-]?secret|secret|password|passwd|pwd|token|sas)"
)
NAME = r"(?<![A-Za-z0-9_])(?P<name>[A-Za-z0-9_]*?" + SECRET_WORD + r")"
QUOTED = r"""(?P<quote>["'`])(?P<value>[^"'`]*)(?P=quote)"""

ASSIGNMENT = re.compile(NAME + r"""["']?\s*[=:](?![=>])\s*""" + QUOTED, re.I)
FALLBACK = re.compile(NAME + r"""["'`]?[\s\])]*(?:\|\||\?\?)\s*""" + QUOTED, re.I)
KEY_VALUE = re.compile(
    r"""\s*(?:-\s+)?(?:export\s+)?["']?(?P<name>[A-Za-z0-9_.-]*?"""
    + SECRET_WORD
    + r""")["']?\s*[:=](?P<rest>.*)""",
    re.I,
)
SAFE_LINE = re.compile(
    r"@Microsoft\.KeyVault\(|configuration\[|options\.Value\."
    r"|Environment\.GetEnvironmentVariable|process\.env\b|import\.meta\.env\b",
    re.I,
)

PLAIN_VALUES = frozenset((
    "", "true", "false", "null", "none", "undefined", "test", "testing",
    "secret", "password", "token", "string",
))
PASSWORD_NAME = re.compile(r"(?:pass|password|passwd|pwd)$", re.I)
VERSION = re.compile(r"[\^~<>=v]*\d+(?:\.[A-Za-z0-9-]+)+")
NOT_IN_A_TOKEN = re.compile(r"[\s,;]")

FALLBACK_LABEL = "literal fallback secret"
VALUE_LABEL = "literal secret value"


def kind_of(path):
    """Returns "env", "yaml", "json", "code" or None."""
    name = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if name == ".env" or name.startswith(".env."):
        return "env"
    for suffixes, kind in KINDS:
        if name.endswith(suffixes):
            return kind
    return None


def signature_label(line):
    """Returns the label of the first known secret shape in the text, or None."""
    for label, pattern in SHAPES:
        if pattern.search(line):
            return label
    for match in KEY_SHAPES.finditer(line):
        if not STAND_IN.search(match.group()):
            return "access token"
    return None


def is_secret_value(value, name):
    value = value.strip()
    if value.lower() in PLAIN_VALUES or STAND_IN.search(value) or VERSION.fullmatch(value):
        return False
    # A password can be short and hold spaces.
    if PASSWORD_NAME.search(name):
        return len(value) >= 4
    return (
        len(value) >= 8
        and not NOT_IN_A_TOKEN.search(value)
        and not value.startswith(("http://", "https://", "/", "./", "../"))
        and not value.endswith((".json", ".yaml", ".yml", ".txt", ".pem", ".pfx", ".env"))
    )


def is_ui_label(value, name):
    """True for a translated field label: words of letters under a password name."""
    return bool(PASSWORD_NAME.search(name)) and all(
        word.isalpha() for word in value.strip().split(" "))


def line_value(rest):
    """Returns the value of a yaml or env line, without quotes or trailing comment."""
    start = rest.lstrip()
    if start[:1] in ("'", '"'):
        return start[1:].split(start[0], 1)[0]
    return re.split(r"\s#", rest, maxsplit=1)[0].strip()


def check_line(line, kind):
    """Returns (label, key name or None), or None. The order of the checks matters."""
    label = signature_label(line)
    if label:
        return label, None
    markers = "#" if kind in ("yaml", "env") else ("//", "/*", "*")
    if line.lstrip().startswith(markers):
        return None
    # Before the safe-line check: a fallback sits on the same line as the safe read.
    if kind == "code":
        for match in FALLBACK.finditer(line):
            if is_secret_value(match["value"], match["name"]):
                return FALLBACK_LABEL, match["name"]
    if SAFE_LINE.search(line):
        return None
    if kind in ("yaml", "env"):
        match = KEY_VALUE.match(line)
        if match and is_secret_value(line_value(match["rest"]), match["name"]):
            return VALUE_LABEL, match["name"]
    for match in ASSIGNMENT.finditer(line):
        value, name = match["value"], match["name"]
        if is_secret_value(value, name) and not (kind == "json" and is_ui_label(value, name)):
            return VALUE_LABEL, name
    return None


def find_violations(content, kind):
    """Returns (line number, label, key name or None), at most one per line."""
    found = []
    above = ""
    for number, line in enumerate(content.split("\n"), 1):
        if line.strip() and not (OPT_OUT.search(line) or OPT_OUT.search(above)):
            hit = check_line(line, kind)
            if hit:
                found.append((number,) + hit)
        above = line
    return found


def is_test_or_lock_file(path):
    path = path.replace("\\", "/")
    return bool(TEST_PATH.search(path)) or path.rsplit("/", 1)[-1] in LOCK_FILES


def is_ignored_by_git(path):
    """True only when git says so. Any failure counts as not ignored."""
    # Slow to import, and only needed after a finding.
    import subprocess

    try:
        target = os.path.abspath(path)
        folder = os.path.dirname(target)
        while not os.path.isdir(folder) and os.path.dirname(folder) != folder:
            folder = os.path.dirname(folder)
        result = subprocess.run(
            ["git", "-C", folder, "check-ignore", "-q", "--", target],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=10,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def evaluate(data):
    """Returns (exit code, message lines) for one hook call."""
    try:
        writes = data["tool_name"] in ("Write", "Edit")
        path = data["tool_input"]["file_path"]
        text = data["tool_input"].get("content") or data["tool_input"].get("new_string")
    except (KeyError, TypeError):
        return 0, []
    if not writes or not isinstance(path, str) or not isinstance(text, str):
        return 0, []
    kind = kind_of(path)
    if kind is None or is_test_or_lock_file(path):
        return 0, []
    found = find_violations(text, kind)
    if not found or is_ignored_by_git(path):
        return 0, []

    lines = [
        "\U0001F534 Guardrail violation: hardcoded secret detected (guardrails/security.md)",
        "File: " + path,
        "Findings (values are not shown):",
    ]
    for number, label, key in found:
        lines.append("  Line %d: %s%s" % (number, label, " in `%s`" % key if key else ""))
    lines += [
        "Use a Key Vault reference, a pipeline secret variable, an environment variable",
        "or a bound app setting.",
        "For a fake value, add `secret-ok: <reason>` on that line or the line above.",
        "See guardrails/security.md.",
    ]
    return 2, lines


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    try:
        # Bytes: the text stream would use the Windows code page.
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
    except (ValueError, RecursionError):
        return 0
    code, lines = evaluate(data)
    if lines:
        print("\n".join(lines), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
