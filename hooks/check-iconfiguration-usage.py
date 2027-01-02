"""
PreToolUse check for Write and Edit: blocks IConfiguration in Lib and App projects.

Typed IOptions<T> is wanted there. Raw reads spread magic strings and skip validation.
Files that bind options may use IConfiguration. Comments are ignored.
"""
import json
import re
import sys

BINDING_FILES = ("ServiceCollectionExtensions.cs", "Program.cs", "Startup.cs")
BINDING_CALLS = (".Configure<", ".GetSection(", ".Bind(", "AddOptions")
NAME = re.compile(r"\bIConfiguration\b")

# What can start in code: a comment or a literal. Braces matter only inside an interpolation hole.
# The lookbehind stops a long run of $ from being tried again at every $ in it.
CODE = re.compile(
    r"(?P<line>//)"
    r"|(?P<block>/\*)"
    r'|(?P<raw>(?<!\$)\$*"{3,})'
    r'|(?P<interpolated>\$@"|@\$"|\$")'
    r'|(?P<verbatim>@")'
    r'|(?P<string>")'
    r"|(?P<char>')"
    r"|(?P<mark>[{}\n])"
)
# Whole literals. They are written so that a missing end cannot cause much backtracking.
STRING = re.compile(r'"[^"\\\n]*(?:\\.[^"\\\n]*)*"')
VERBATIM = re.compile(r'@"[^"]*(?:""[^"]*)*"')
CHAR = re.compile(r"'(?:\\.[0-9a-fA-F]{0,8}|[^'\\\n])'")
# What matters in the text of an interpolated string.
PLAIN_TEXT = re.compile(r'\\.|\{\{|[{"\n]')
VERBATIM_TEXT = re.compile(r'""|\{\{|[{"]')
STAR_OR_HASH = re.compile(r"[^\S\n]*([*#])")


def line_end(text, position):
    end = text.find("\n", position)
    return len(text) if end < 0 else end


def comment_spans(text):
    """
    Returns (start, end) of each comment in C# text, which may be a fragment of a file.

    When in doubt, text counts as code: a wrong comment would hide code from the check.
    """
    spans = []
    # One [is_verbatim, brace_depth] per open interpolated string. Depth 0 is its text, more is a hole.
    open_strings = []
    last_close = text.rfind("*/")

    def start_line(position):
        """Handles a line that starts with * or #. Returns where to read on."""
        match = STAR_OR_HASH.match(text, position)
        if not match:
            return position
        end = line_end(text, position)
        if match[1] == "#":
            return end
        # The edit may start inside a block comment, so this line is its continuation.
        close = text.find("*/", match.start(1), end)
        stop = end if close < 0 else close + 2
        spans.append((position, stop))
        return stop

    position = start_line(0)
    while True:
        if open_strings and not open_strings[-1][1]:
            match = (VERBATIM_TEXT if open_strings[-1][0] else PLAIN_TEXT).search(text, position)
            if not match:
                break
            position = match.end()
            if match[0] == "{":
                open_strings[-1][1] = 1
            elif match[0] == '"':
                open_strings.pop()
            elif match[0] == "\n":
                # The string never ended. Leave the newline for the code reader.
                open_strings.pop()
                position = match.start()
            continue

        match = CODE.search(text, position)
        if not match:
            break
        kind, start, position = match.lastgroup, match.start(), match.end()
        if kind == "line":
            # In a hole this can be part of a format, as in {day:dd//MM}.
            if not open_strings:
                position = line_end(text, start)
                spans.append((start, position))
        elif kind == "block":
            # An unclosed /* is no comment: it may be the tail of a string that began before the edit.
            close = text.find("*/", position) if position <= last_close else -1
            if close >= 0:
                position = close + 2
                spans.append((start, position))
        elif kind == "raw":
            quotes = match[0].lstrip("$")
            close = text.find(quotes, position)
            # With no end, read on after the quotes as code.
            if close >= 0:
                position = close + len(quotes)
        elif kind == "interpolated":
            open_strings.append(["@" in match[0], 0])
        elif kind == "verbatim":
            literal = VERBATIM.match(text, start)
            if not literal:
                break  # it runs past the end of the edit, so keep the rest as it is
            position = literal.end()
        elif kind == "string":
            literal = STRING.match(text, start)
            # With no end, keep the whole rest of the line as it is.
            position = literal.end() if literal else line_end(text, start)
        elif kind == "char":
            literal = CHAR.match(text, start)
            if literal:
                position = literal.end()
        elif match[0] == "\n":
            if not open_strings:
                position = start_line(position)
        elif open_strings:
            open_strings[-1][1] += 1 if match[0] == "{" else -1
    return spans


def without_comments(text):
    """Returns the text with each comment turned into spaces, so lines and words stay where they are."""
    parts = []
    done = 0
    for start, end in comment_spans(text):
        parts.append(text[done:start])
        parts.append(re.sub(r"[^\n]", " ", text[start:end]))
        done = end
    parts.append(text[done:])
    return "".join(parts)


def in_scope(path):
    if not path.lower().endswith(".cs"):
        return False
    folders = path.replace("\\", "/").split("/")[:-1]
    return any(
        folder in ("Lib", "App") or (len(folder) > 4 and folder.endswith((".Lib", ".App")))
        for folder in folders
    )


def raw_uses(text):
    """Returns (number, line) for each line whose code still names IConfiguration."""
    if not NAME.search(text):
        return []
    code = without_comments(text)
    if any(call in code for call in BINDING_CALLS):
        return []
    lines = zip(code.split("\n"), text.split("\n"))
    return [(number, line.strip()) for number, (bare, line) in enumerate(lines, 1) if NAME.search(bare)]


def main():
    try:
        data = json.loads(sys.stdin.buffer.read())
    except ValueError:
        return 0
    if data.get("tool_name") not in ("Write", "Edit"):
        return 0
    tool_input = data.get("tool_input", {})
    path = tool_input.get("file_path", "")
    if not in_scope(path) or path.endswith(BINDING_FILES):
        return 0
    found = raw_uses(tool_input.get("content") or tool_input.get("new_string") or "")
    if not found:
        return 0

    # The Windows code page cannot print every character, and a crash here blocks the write.
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    report = [
        "\U0001F534 Guardrail violation: IOptions<T> over IConfiguration (rules/dotnet-function-app.md, Configuration)",
        f"File: {path}",
        *(f"  Line {number}: {line}" for number, line in found),
        "Fix: bind a typed options class and inject IOptions<T>.",
        f"Binding is allowed in {', '.join(BINDING_FILES)},",
        f"or in a file that calls one of: {', '.join(BINDING_CALLS)}",
    ]
    print("\n".join(report), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
