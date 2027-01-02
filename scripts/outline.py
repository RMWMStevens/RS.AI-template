"""Prints the outline of a code or Markdown file: its parts with their first and last line, so a big file is read
in parts instead of whole.

Run: python {RS.AI}/scripts/outline.py {file} [word]
     python {RS.AI}/scripts/outline.py {file} --show {name}

- A `.py` file: its functions, classes and methods (methods as `Class.method`), read with Python's own parser.
- A `.ps1` file: its functions. The end comes from counting the braces, with comments, strings and here-strings
  removed first. A `.md` file: its headings; a `#` inside a fenced code block is no heading.
- A part starts at the comment lines right above it and its decorators, and runs to its last line. A Markdown part
  runs to the next heading of the same or a higher level.
- With a word, only the parts whose name holds it. With `--show {name}`, that one part with line numbers; an exact
  full-name match wins, otherwise a name with several matches lists them, so the qualified name can be given.

Exit codes: 0 when the outline or the one part printed, 2 when the file or the name gives nothing to show.
It reads the file and writes nothing.
"""
import ast
import re
import sys
from pathlib import Path

HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")  # closing #s need a space: `# C#` is `C#`
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
PS_FUNCTION = re.compile(r"^(\s*)function\s+([\w:-]+)", re.I)
# PowerShell takes the curly quotes as quotes too
PS_QUOTES = str.maketrans("“”„‘’‚‛", "\"\"\"''''")


def comment_start(lines, first, blocks=None):
    """The first line of the comment block right above line `first` (1-based), or `first` itself. `blocks`
    (PowerShell, from `ps_code_lines`) maps the line that closes a `<# … #>` block to the line that opens it, or to 0
    when code shares one of those lines."""
    while first > 1:
        closes = (blocks or {}).get(first - 1)
        if closes:
            first = closes
        elif closes is None and lines[first - 2].strip().startswith("#"):
            first -= 1
        else:
            break
    return first


def py_parts(text):
    """The (first, last, kind, name) of each function, class and method, qualified by what holds it."""
    lines = text.splitlines()
    parts = []

    def walk(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                kind = "class" if isinstance(child, ast.ClassDef) else "def"
                name = prefix + child.name
                first = child.lineno
                if child.decorator_list:
                    first = min(first, min(d.lineno for d in child.decorator_list))
                parts.append((comment_start(lines, first), child.end_lineno, kind, name))
                walk(child, name + ".")
            else:
                walk(child, prefix)

    walk(ast.parse(text), "")
    return parts


def ps_code_lines(lines):
    """Each line with its comments, strings and here-strings removed, so only code counts for braces. A string,
    here-string or block comment may run over several lines, and a `$( … )` inside a double-quoted one holds code
    with strings of its own. Also returns the block comments, as {last line: first line}, with 0 for the first line
    when code shares a line with the block's `<#` or `#>`."""
    out, blocks = [], {}
    stack = []  # what is open: `<#`, `'`, `"`, `@'`, `@"`, or `(` for a `$(` inside a string
    opened = 0  # the first line of the open block comment, or 0 when code stands before its `<#`
    for number, line in enumerate(lines, 1):
        line = line.translate(PS_QUOTES)
        code = []
        i = 0
        if stack[-1:] in (["@'"], ['@"']) and line.startswith(stack[-1][::-1]):
            stack.pop()
            i = 2  # the closing mark of a here-string stands in column 0
        while i < len(line):
            top = stack[-1] if stack else ""
            char, pair = line[i], line[i:i + 2]
            step = 1
            if top == "<#":
                if pair == "#>":
                    stack.pop()
                    step = 2
                    blocks[number] = opened if line[i + 2:].strip()[:1] in ("", "#") else 0
            elif top in ("'", "@'"):
                if top == "'" and pair == "''":
                    step = 2  # one quote inside the string
                elif top == "'" and char == "'":
                    stack.pop()
            elif top in ('"', '@"'):
                if char == "`" or (top == '"' and pair == '""'):
                    step = 2  # an escaped character
                elif pair == "$(":
                    stack.append("(")
                    step = 2
                elif top == '"' and char == '"':
                    stack.pop()
            elif char == "#":
                break
            elif char == "`":
                step = 2  # an escaped quote or brace in code is neither
            elif pair == "<#":
                stack.append("<#")
                step = 2
                opened = number if line.lstrip().startswith("<#") else 0
            elif pair in ("@'", '@"') and not line[i + 2:].strip():
                stack.append(pair)  # a here-string opener, the last thing on the line
                break
            elif char in "\"'":
                stack.append(char)
            elif not top:
                code.append(char)
            elif char == "(":
                stack.append("(")
            elif char == ")":
                stack.pop()
            i += step
        out.append("".join(code))
    return out, blocks


def ps_parts(text):
    """The (first, last, kind, name) of each PowerShell function. The end comes from counting the braces in the code
    (`ps_code_lines`). When the count never closes, the first line that starts with `}` at the function's indent ends
    it, looking no further than the next function at the same or a shallower indent. Function lines are matched on
    the code, so a declaration inside a comment or string is no part."""
    lines = text.splitlines()
    code, blocks = ps_code_lines(lines)
    found = []  # (line index, indent, name) of each function line
    for i, cline in enumerate(code):
        m = PS_FUNCTION.match(cline)
        if m:
            # the indent of the line as written: removing a comment before `function` leaves its spaces
            indent = lines[i][:len(lines[i]) - len(lines[i].lstrip())]
            found.append((i, indent, m.group(2)))
    parts = []
    for k, (i, indent, name) in enumerate(found):
        depth, opened = 0, False
        for j in range(i, len(lines)):
            for ch in code[j]:
                if ch == "{":
                    depth, opened = depth + 1, True
                elif ch == "}" and opened:
                    depth -= 1
                    if depth == 0:
                        end = j + 1
                        break
            if opened and depth == 0:
                break
        else:
            # the next function at the same or a shallower indent; a nested function does not cut this one
            bound = len(lines)
            for i2, indent2, _ in found[k + 1:]:
                if len(indent2) <= len(indent):
                    bound = i2
                    break
            end = bound
            for j in range(i + 1, bound):
                if code[j].startswith(indent + "}"):
                    end = j + 1
                    break
        parts.append((comment_start(lines, i + 1, blocks), end, "function", name))
    return parts


def md_parts(text):
    """The (first, last, kind, name) of each heading; a heading in a fenced code block is skipped."""
    lines = text.splitlines()
    heads = []
    fence = None  # the whole opening fence, so a nested block with a shorter one does not close it
    for i, line in enumerate(lines):
        m = FENCE.match(line)
        if m:
            mark = m.group(1)
            if fence is None:
                fence = mark
            elif mark[0] == fence[0] and len(mark) >= len(fence) and not line[m.end():].strip():
                fence = None
            continue
        if fence:
            continue
        m = HEADING.match(line)
        if m:
            heads.append((i + 1, len(m.group(1)), m.group(2)))
    parts = []
    for k, (first, level, title) in enumerate(heads):
        last = len(lines)
        for first2, level2, _ in heads[k + 1:]:
            if level2 <= level:
                last = first2 - 1
                break
        parts.append((first, last, "#" * level, title))
    return parts


def parts_of(path):
    """(the parts of `path`, or None when its type has no outline; its text)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    suffix = path.suffix.lower()
    if suffix == ".py":
        return py_parts(text), text
    if suffix == ".ps1":
        return ps_parts(text), text
    if suffix == ".md":
        return md_parts(text), text
    return None, text


def show_line(first, last, kind, name):
    return f"{first}-{last} {kind} {name}"


def main(argv):
    args = argv[1:]
    if not args:
        print("outline.py: give the file, like: outline.py {file} [word] or outline.py {file} --show {name}")
        return 2
    path = Path(args[0])
    if not path.is_file():
        print(f"outline.py: {path} is no file")
        return 2
    try:
        parts, text = parts_of(path)
    except OSError as e:
        print(f"outline.py: {path} cannot be read: {e}")
        return 2
    except (SyntaxError, ValueError) as e:
        line = getattr(e, "lineno", None) or "?"
        print(f"outline.py: {path}:{line}: {e}")
        return 2
    if parts is None:
        print(f"outline.py: no outline for {path.suffix or 'that'} files; outline reads .py, .ps1 and .md")
        return 2
    rest = args[1:]
    if rest and rest[0].startswith("--") and rest[0] != "--show":
        print(f"outline.py: unknown option {rest[0]}")
        return 2
    if rest[:1] == ["--show"]:
        if len(rest) < 2:
            print("outline.py: --show needs the name of the part")
            return 2
        name = rest[1]
        found = [p for p in parts if p[3] == name]  # an exact full-name match first
        if not found:
            found = [p for p in parts if p[3].split(".")[-1] == name]
        if not found:  # PowerShell and Markdown names are not case-sensitive
            found = [p for p in parts if p[3].lower() == name.lower() or p[3].split(".")[-1].lower() == name.lower()]
        if not found:
            print(f"outline.py: no part named {name} in {path}")
            return 2
        if len(found) > 1:
            print(f"outline.py: {name} matches {len(found)} parts; give the qualified name:")
            for p in found:
                print(show_line(*p))
            return 2
        first, last, _, _ = found[0]
        lines = text.splitlines()
        for n in range(first, min(last, len(lines)) + 1):
            print(f"{n}: {lines[n - 1]}")
        return 0
    word = rest[0].lower() if rest else ""
    shown = 0
    for p in parts:
        if not word or word in p[3].lower():
            print(show_line(*p))
            shown += 1
    if not shown:
        print(f"outline.py: no part of {path} matches \"{word}\"")
        return 2
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv))
