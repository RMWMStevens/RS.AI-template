#!/usr/bin/env python3
"""PreToolUse hook for Write and Edit: block code comments that break the comment rules.

Only comment text is checked. The patterns are narrow, because a hit blocks the write.
"""

import json
import os
import re
import sys

EXTENSIONS = (".cs", ".ts", ".tsx", ".mts", ".cts", ".js", ".mjs", ".cjs", ".jsx")
JSX_EXTENSIONS = (".tsx", ".jsx")

# A line that is a comment from its first character on.
LINE_MARKER = re.compile(r"\s*(?://+|/\*+|\*+) ?")
# A comment after code. The space before it keeps URLs out.
TRAILING_MARKER = re.compile(r"(?<!\S)//")
JSX_CLOSED = re.compile(r"\{\s*/\*+(.*?)\*+/")
JSX_OPEN = re.compile(r"\{\s*/\*+")

REFERENCES = (
    re.compile(r"(?<![\w.-])[\w.-]+/[\w.-]+#\d+"),
    re.compile(r"github\.com/\S*?/(?:issues|pull)/\d+", re.I),
    re.compile(
        r"\b(?:issue|PR|pull request|fix(?:es|ed)?|close[sd]?|resolve[sd]?|ticket|bug)"
        r"\s*#\s*\d+",
        re.I,
    ),
    re.compile(r"(?<![\w&/#])#\d{3,}\b"),
    re.compile(r"\bPR\s*\d+", re.I),
    re.compile(r"\bpull request\s*\d+", re.I),
)

WORKING_NOTE = re.compile(r"notes/\d{8}-")

NARRATION = re.compile(
    r"\b(?:was\s+(?:previously|formerly|originally)|previously|formerly|used\s+to"
    r"|no\s+longer|renamed|refactored"
    r"|now\s+(?:we|it|this|returns|uses|handles|does)"
    r"|(?:added|changed|removed|moved|updated|introduced|replaced|deleted)\s+"
    r"(?:to|for|from|by|with|because|so|this|that|these|those|it|its|the|a|an|support"
    r"|handling|logic|method|field|property|parameter|param|call|check|line|code|block"
    r"|class|file|test|comment|import|usage|reference))\b",
    re.I,
)

PLAIN_WORDS = {
    "utilise": "use",
    "leverage": "use",
    "subsequently": "then",
    "thereafter": "after",
    "facilitate": "help, let or make",
    "regarding": "about",
    "initiate": "start",
    "in order to": "to",
    "sufficient": "enough",
    "the majority of": "most",
    "mirrors": "same as, or matches",
    "aggregates": "groups",
    "normalises": "handles, or treats",
}
FORMAL_WORD = re.compile(r"\b(?:%s)\b" % "|".join(PLAIN_WORDS), re.I)

BARE_CODE = ("{", "}", "});", "},", "()")
CODE_KEYWORD = re.compile(
    r"(?:var|let|const|public|private|protected|internal|static|void|async|await|return"
    r"|using|import|export|namespace|class|interface|function|foreach|switch)\b"
)
# The start of a tag. A comment that starts so and ends with `>` holds markup only: prose seldom does both.
JSX_START = re.compile(r"<[A-Za-z][\w.]*(?=[\s/>])")

ADVICE = (
    "Describe what the code does now. Put issue and PR references in the commit or PR text.",
    "Delete dead code. Use the plain word.",
    "A false positive? Reword the comment. Do not write the file through the shell instead.",
)


def is_covered(path, cwd):
    """True for a code file inside a git repo and outside the temp folder."""
    if not path.endswith(EXTENSIONS):
        return False
    base = cwd if isinstance(cwd, str) and cwd else os.getcwd()
    target = os.path.abspath(os.path.join(base, path))
    env = os.environ
    temp = env.get("TMPDIR") or env.get("TEMP") or env.get("TMP") or "/tmp"
    temp = os.path.join(os.path.normcase(os.path.abspath(temp)), "")
    if os.path.normcase(target).startswith(temp):
        return False
    folder, below = os.path.dirname(target), None
    while folder != below:
        if os.path.exists(os.path.join(folder, ".git")):  # a worktree has a .git file, not a folder
            return True
        folder, below = os.path.dirname(folder), folder
    return False


def comment_texts(line, jsx):
    """Returns (text, is a JSX comment) for each comment on the line."""
    texts = []
    plain_start = len(line)
    marker = LINE_MARKER.match(line) or TRAILING_MARKER.search(line)
    if marker:
        plain_start = marker.start()
        texts.append((line[marker.end():], False))
    if jsx:
        end = 0
        for match in JSX_CLOSED.finditer(line):
            end = match.end()
            # One that starts inside the plain comment is already read.
            if match.start() < plain_start:
                texts.append((match.group(1), True))
        opening = JSX_OPEN.search(line, end)
        if opening and opening.start() < plain_start:
            texts.append((line[opening.end():], True))
    return [(text.strip(), is_jsx) for text, is_jsx in texts if text.strip()]


def is_code(text):
    if (text.endswith(";") or text in BARE_CODE) and set(text) & set("=(){}<>"):
        return True
    return bool(CODE_KEYWORD.match(text) and set(text) & set("=(;{"))


def broken_rules(text, is_jsx):
    """Returns (rule, matched text), at most one per rule group."""
    hits = []
    for pattern in REFERENCES:
        match = pattern.search(text)
        if match:
            hits.append(("issue or PR reference", match.group()))
            break
    match = WORKING_NOTE.search(text)
    if match:
        hits.append(("working note reference", match.group()))
    match = NARRATION.search(text)
    if match:
        hits.append(("change history", match.group()))
    match = FORMAL_WORD.search(text)
    if match:
        word = match.group()
        hits.append(('formal word, use "%s"' % PLAIN_WORDS.get(word.lower(), "a plain word"), word))
    if is_code(text):
        hits.append(("commented-out code", text))
    elif is_jsx and text.endswith(">") and JSX_START.match(text):
        hits.append(("commented-out JSX", text))
    return hits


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
    try:
        if not is_covered(path, data.get("cwd")):
            return 0, []
    except (OSError, ValueError):
        return 0, []

    jsx = path.endswith(JSX_EXTENSIONS)
    found = []
    for number, line in enumerate(text.split("\n"), 1):
        for comment, is_jsx in comment_texts(line, jsx):
            for rule, matched in broken_rules(comment, is_jsx):
                found.append('  Line %d: %s: "%s"' % (number, rule, matched))
                found.append("      " + line.strip())
    if not found:
        return 0, []
    header = [
        "\U0001F534 Guardrail violation: comment rules "
        "(guardrails/standards.md, guardrails/writing-style.md)",
        "File: " + path,
    ]
    return 2, header + found + list(ADVICE)


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    try:
        # Bytes: the text stream would use the Windows code page.
        data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig", "replace"))
    except (ValueError, RecursionError):
        return 0
    code, lines = evaluate(data)
    if lines:
        print("\n".join(lines), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
