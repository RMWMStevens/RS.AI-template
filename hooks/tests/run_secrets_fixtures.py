"""Run the cases in fixtures/hardcoded-secrets.fixture against the secrets hook.

Usage: python hooks/tests/run_secrets_fixtures.py
The fixture holds {{NAME}} placeholders. The values are built here from pieces, so
no scanner flags either file.
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOOK = HERE.parent / "check-hardcoded-secrets.py"
FIXTURE = HERE / "fixtures" / "hardcoded-secrets.fixture"
PLACEHOLDER = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


def mixed(length):
    """Returns upper case, lower case and digits, mixed."""
    unit = "Fp4" "Wn8" "Cz2" "Ht7" "Ms5" "Qd9" "Lr3"
    return (unit * (length // len(unit) + 1))[:length]


VALUES = {
    "TOKEN": mixed(16),
    "LONGTOKEN": mixed(26),
    "LETTERS12": "qzkv" "wmtr" "hpnd",
    "GH_TOKEN": "gh" + "p_" + mixed(40),
    "JWT": ".".join(("ey" + "J" + mixed(16), "ey" + "J" + mixed(16)[::-1], mixed(16))),
    "PRIVATE_KEY": "-" * 5 + "BEGIN RSA PRIVATE" + " KEY" + "-" * 5,
    "ACCOUNT_KEY": mixed(40) + "==",
    "SAS": mixed(24) + "%3D",
    "SK_TOKEN": "sk" + "-" + mixed(30),
    "SK_TOKEN_NO_DIGIT": "sk" + "-" + "".join(c for c in mixed(63) if c.isalpha())[:30],
    "CHAT_STAND_IN": "xox" + "b-" + "your-bot-token-here",
    "AWS_KEY": "AK" + "IA" + "R5TN8WQ2ZK7MB3XD",
    "AWS_TEMPORARY_KEY": "AS" + "IA" + "J4HV9PC6YL2GF8SE",
    "ENCODED_KEY": mixed(6) + "%2B" + mixed(6) + "%2F" + mixed(4) + "%3D",
}


def expand(line):
    # Other double braces, such as pipeline expressions, stay as they are.
    return PLACEHOLDER.sub(lambda m: VALUES.get(m[1], m[0]), line)


def load_hook():
    spec = importlib.util.spec_from_file_location("check_hardcoded_secrets", HOOK)
    module = importlib.util.module_from_spec(spec)
    stdout = sys.stdout
    try:
        spec.loader.exec_module(module)
    finally:
        sys.stdout = stdout
    return module


def hook_input(case, folder):
    text = "\n".join(expand(line) for line in case["lines"]) + "\n"
    tool = case.get("tool", "Write")
    tool_input = {"file_path": str(folder / case["path"])}
    if tool == "Edit":
        tool_input.update(old_string="old", new_string=text)
    else:
        tool_input["content"] = text
    return {"tool_name": tool, "tool_input": tool_input}


def case_folder(case, root):
    if "gitignore" not in case:
        return root / "plain"
    folder = Path(tempfile.mkdtemp(dir=root))
    subprocess.run(["git", "init", "-q", str(folder)], check=True, timeout=30)
    patterns = "".join(p + "\n" for p in case["gitignore"])
    (folder / ".gitignore").write_text(patterns, encoding="utf-8")
    return folder


def smoke_run(case, root):
    """Returns what is wrong with a run of the real script, or None."""
    data = json.dumps(hook_input(case, root / "plain")).encode()
    result = subprocess.run(
        [sys.executable, str(HOOK)], input=data, capture_output=True, timeout=30
    )
    output = result.stdout + result.stderr
    if result.returncode != case["expect"]:
        return "expected exit %d, got %d" % (case["expect"], result.returncode)
    if VALUES["TOKEN"].encode() in output:
        return "the output shows the value"
    if case["expect"] == 2 and b"Line 1" not in output:
        return "the output does not name Line 1"
    return None


def main():
    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))
    by_id = {case["id"]: case for case in cases}
    failures = []
    if len(by_id) != len(cases):
        failures.append("fixture: ids are not unique")
    hook = load_hook()
    root = Path(tempfile.mkdtemp())
    try:
        for case in cases:
            code, _ = hook.evaluate(hook_input(case, case_folder(case, root)))
            if code != case["expect"]:
                failures.append("%s: expected %d, got %d" % (case["id"], case["expect"], code))
        for name in ("ts-literal-api-key", "ts-process-env"):
            problem = smoke_run(by_id[name], root)
            if problem:
                failures.append("smoke %s: %s" % (name, problem))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    for failure in failures:
        print("FAIL " + failure)
    if failures:
        print("%d failure(s)" % len(failures))
        return 1
    print("OK - %d cases" % (len(cases) + 2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
