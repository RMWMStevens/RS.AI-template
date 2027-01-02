#!/usr/bin/env python3
"""PreToolUse hook for Write and Edit: block code comments that break the comment rules.

Only comment text is checked. The patterns are narrow, because a hit blocks the write.

A call may keep a comment that the replaced text holds: `old_string` of an Edit, or the file on disk for a Write.
Each copy counts once, so one more copy of such a comment is new.
"""

import json
import os
import re
import sys
from collections import Counter

EXTENSIONS = (".cs", ".ts", ".tsx", ".mts", ".cts", ".js", ".mjs", ".cjs", ".jsx")
JSX_EXTENSIONS = (".tsx", ".jsx")

# A line that is a comment from its first character on.
LINE_MARKER = re.compile(r"\s*(?://+|/\*+|\*+) ?")
# Comments after code. The space before them keeps URLs out.
INLINE_LINE = re.compile(r"(?:^|\s)//+\s?(.*)$")
INLINE_BLOCK = re.compile(r"(?:^|\s)/\*+\s?(.*?)(?:\*+/|$)")
# A JSX comment that ends on its line, and one that stays open.
JSX_CLOSED = re.compile(r"\{\s*/\*+(.*?)\*+/\s*\}")
JSX_OPEN = re.compile(r"\{\s*/\*+((?:(?!\*/).)*)$")

REFERENCES = (
    re.compile(r"\b[\w.-]+/[\w.-]+#\d+\b"),  # owner/repo and a number
    re.compile(r"github\.com/\S*?/(?:issues|pull)/\d+", re.I),
    re.compile(
        r"\b(?:issue|PR|pull request|fix(?:es|ed)?|close[sd]?|resolve[sd]?|ticket|bug)"
        r"\s*#\s*\d+",
        re.I,
    ),
    re.compile(r"\bPR\s*\d+", re.I),
    re.compile(r"\bpull request\s*\d+", re.I),
)
BARE_NUMBER = re.compile(r"(?<![\w&/#])#(\d{3,})\b")

WORKING_NOTE = re.compile(r"\bnotes/\d{8}-")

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
    r"^(?:var|let|const|public|private|protected|internal|static|void|async|await|return"
    r"|using|import|export|namespace|class|interface|function|foreach|switch)\b"
)
# The start of a tag. A comment that starts so and ends with `>` holds markup only: prose seldom does both.
JSX_START = re.compile(r"<[A-Za-z][\w.]*(?=[\s/>])")

ADVICE = (
    "Describe what the code does now. Put issue and PR references in the commit or PR text.",
    "Delete dead code. Use the plain word.",
    "A false positive? Reword the comment. Do not write the file through the shell instead.",
)


def full_path(path, cwd):
    """Returns the absolute path of the file. A relative one starts at the chat's folder."""
    base = cwd if isinstance(cwd, str) and cwd else os.getcwd()
    return os.path.abspath(os.path.join(base, path))


def is_covered(path, cwd):
    """True for a code file inside a git repo and outside the temp folder."""
    if not path.lower().endswith(EXTENSIONS):
        return False
    target = full_path(path, cwd)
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


def plain_comment_spans(line):
    """Returns each plain comment's text, stopping a closed block at its own end."""
    stripped = line.lstrip()
    marker = LINE_MARKER.match(stripped)
    if marker and marker.group().lstrip().startswith("//"):
        return [stripped[marker.end():]]
    if not marker:
        inline = INLINE_LINE.search(line)
        return [inline.group(1)] if inline else []

    start = marker.end()
    end = stripped.find("*/", 2 if stripped.startswith("/*") else 0)
    if end < 0:
        return [stripped[start:]]
    rest = stripped[end + 2:]
    inline = INLINE_LINE.search(rest)
    blocks = INLINE_BLOCK.findall(rest[:inline.start()] if inline else rest)
    return [stripped[start:end].rstrip("*"), *blocks, *([inline.group(1)] if inline else [])]


def comment_texts(line, jsx):
    """Returns (text, is a JSX comment) for each comment on the line."""
    plain = plain_comment_spans(line)
    texts = [(span, False) for span in plain]
    if jsx:
        spans = [match.group(1) for match in JSX_CLOSED.finditer(line)]
        opening = JSX_OPEN.search(JSX_CLOSED.sub(" ", line))
        if opening:
            spans.append(opening.group(1))
        # A span that a plain comment already holds is not read twice.
        texts += [(span, True) for span in spans
                  if not any(span.strip() in text for text in plain)]
    return [(text.strip(), is_jsx) for text, is_jsx in texts if text.strip()]


def has_code_mark(text):
    """True for an assignment or block, a call bracket, or a statement's opening bracket."""
    if any(mark in text for mark in "=;{"):
        return True
    if re.match(r"^(?:using|foreach|switch)\s*\(", text):
        return True
    return any(char == "(" and number and (text[number - 1].isalnum() or text[number - 1] in "_>]")
               for number, char in enumerate(text))


def is_code(text):
    if (text.endswith(";") or text in BARE_CODE) and set(text) & set("=(){}<>"):
        return True
    return bool(CODE_KEYWORD.match(text) and has_code_mark(text))


def broken_rules(text, is_jsx):
    """Returns (rule, matched text), at most one per rule group."""
    hits = []
    for pattern in REFERENCES:
        match = pattern.search(text)
        if match:
            hits.append(("issue or PR reference", match.group()))
            break
    if not hits:
        for match in BARE_NUMBER.finditer(text):
            digits = match.group(1)
            if len(digits) in (3, 6) and len(set(digits)) == 1:
                continue  # a numeric colour such as #000 or #333333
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


def comments_of(text, jsx):
    """Yields (line number, line, comment) for each comment, as comment_texts returns it."""
    for number, line in enumerate(text.split("\n"), 1):
        for comment in comment_texts(line, jsx):
            yield number, line, comment


def report(text, jsx, kept):
    """Returns the message lines for the broken rules in `text`. `kept` counts the comments that may stay."""
    left = Counter(kept)
    lines = []
    for number, line, comment in comments_of(text, jsx):
        if left[comment]:
            left[comment] -= 1
            continue
        for rule, matched in broken_rules(*comment):
            lines.append('  Line %d: %s: "%s"' % (number, rule, matched))
            lines.append("      " + line.strip())
    return lines


def replaced_text(tool, tool_input, target):
    """Returns the text that this call replaces, or "" when there is none to read."""
    if tool == "Edit":
        old = tool_input.get("old_string")
        return old if isinstance(old, str) else ""
    try:
        with open(target, encoding="utf-8-sig") as file:
            return file.read()
    except (OSError, ValueError):  # ValueError also means a file that is not UTF-8
        return ""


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

    jsx = path.lower().endswith(JSX_EXTENSIONS)
    found = report(text, jsx, ())
    if found:  # the old text is read only after a hit, so most calls open no file
        old = replaced_text(data["tool_name"], data["tool_input"], full_path(path, data.get("cwd")))
        found = report(text, jsx, (comment for _, _, comment in comments_of(old, jsx)))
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
