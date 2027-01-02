#!/usr/bin/env python3
"""PreToolUse hook for Write and Edit: block a literal secret in a file git would commit.

The message never shows the value. Other scripts load this file as a module, so
loading it must not run anything, and these names must stay: kind_of,
find_violations, signature_label, OPT_OUT, evaluate.
"""

import ast
import json
import os
import re
import sys
import textwrap

KINDS = (
    ((".yml", ".yaml"), "yaml"),
    ((".json",), "json"),
    ((".cs", ".ts", ".tsx", ".mts", ".cts", ".js", ".mjs", ".cjs", ".jsx"), "code"),
)

TEST_PATH = re.compile(
    r"[^/]\.Tests?/"
    r"|(?:^|/)__(?:tests|mocks)__/"
    r"|(?:^|/)(?:test_[^/]*|[^/]*_test|conftest)\.py$"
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
    r"|openai[_-]?key"
    r"|(?:access|private|secret|admin|write|management|signing|encryption|master"
    r"|function|account|shared[_-]?access)[_-]?key"
    r"|client[_-]?secret|secret|password|passwd|pwd|token|sas)"
)
NAME = r"(?<![A-Za-z0-9_])(?P<name>[A-Za-z0-9_]*?" + SECRET_WORD + r")"
QUOTED = r"""(?P<quote>["'`])(?P<value>(?:\\.|(?!(?P=quote))[\s\S])*)(?P=quote)"""

ASSIGNMENT = re.compile(
    r"(?=" + NAME + r"""["']?\s*(?::[^=\n]+)?[=:](?![=>])\s*""" + QUOTED + r")", re.I
)
PYTHON_FRAGMENT_ASSIGNMENT = re.compile(NAME + r"\s*(?<![<>=!])=(?![=>])\s*", re.I)
PYTHON_FORMATTED = re.compile(
    r"""(?<![A-Za-z0-9_])(?:f|fr|rf)(?P<fquote>\"\"\"|'''|"|')"""
    r"""(?:\\.|(?!(?P=fquote))[\s\S])*(?P=fquote)""",
    re.I,
)
PYTHON_COMPARISON = re.compile(
    r"==|!=|<=|>=|<>|(?<!<)<(?![<=])|(?<![->])>(?![>=])"
    r"|(?<!\w)(?:is|in)(?!\w)"
)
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
    if name.lower() == "pwd" and value.startswith(("/", "./", "../", "~")):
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
        part.isalpha() for word in value.strip().split() for part in re.split(r"['’]", word))


def line_value(rest):
    """Returns the value of a yaml or env line, without quotes or trailing comment."""
    start = rest.lstrip()
    if start[:1] in ("'", '"'):
        return start[1:].split(start[0], 1)[0]
    return re.split(r"\s#", rest, maxsplit=1)[0].strip()


def _python_write_exception(match, line):
    """True when a Write/Edit line match is Python syntax, not an assigned literal."""
    name_start = match.start("name")
    before_value = line[match.end("name"):match.start("quote")]
    if re.match(r"[\"']?\s*:", before_value):
        if "," in before_value or re.search(r"\b(?:if|lambda)\s+$", line[:name_start]):
            return True

    # A value quote that closes an earlier string is not the opening quote of a value.
    quote_at = match.start("quote")
    delimiter, start, pos = None, -1, 0
    while pos < quote_at:
        char = line[pos]
        if delimiter:
            if line.startswith(delimiter, pos):
                pos += len(delimiter)
                delimiter = None
                continue
            pos += 2 if char == "\\" else 1
            continue
        if char in ("\"", "'"):
            delimiter = char * (3 if line.startswith(char * 3, pos) else 1)
            start = pos
            pos += len(delimiter)
        else:
            pos += 1
    return pos == quote_at and delimiter == line[quote_at] and start < name_start


def check_line(line, kind):
    """Returns (label, key name or None), or None. The order of the checks matters."""
    label = signature_label(line)
    if label:
        return label, None
    # "python" is how the sync reads a .py file: as .env, but an unquoted value is an expression, no secret.
    markers = "#" if kind in ("yaml", "env", "python", "python-write") else ("//", "/*", "*")
    if line.lstrip().startswith(markers):
        return None
    # Before the safe-line check: a fallback sits on the same line as the safe read.
    if kind == "code":
        for match in FALLBACK.finditer(line):
            if is_secret_value(match["value"], match["name"]):
                return FALLBACK_LABEL, match["name"]
    if kind in ("yaml", "env"):
        match = KEY_VALUE.match(line)
        if match:
            value = line_value(match["rest"])
            if not SAFE_LINE.search(value) and is_secret_value(value, match["name"]):
                return VALUE_LABEL, match["name"]
    for match in ASSIGNMENT.finditer(line):
        value, name = match["value"], match["name"]
        if kind in ("yaml", "env") and SAFE_LINE.search(value):
            continue
        if not is_secret_value(value, name) or (kind == "json" and is_ui_label(value, name)):
            continue
        if kind == "python-write" and _python_write_exception(match, line):
            continue
        return VALUE_LABEL, name
    return None


SECRET_NAME = re.compile(r"^[A-Za-z0-9_.:-]*?" + SECRET_WORD + r"$", re.I)
YAML_FIELD = re.compile(
    r"^[ \t]*(?:-[ \t]+)?[\"']?(?P<key>[A-Za-z0-9_.-]+)[\"']?[ \t]*:[ \t]*(?P<rest>.*)$"
)


def _string_value(node):
    """Returns a plain string literal."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
        return node.value.decode("utf-8", "replace") if isinstance(node.value, bytes) else node.value
    return None


def _target_name(node):
    """Returns the setting name written by an assignment target or read by a reference."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):
        return _string_value(node.slice)
    return None


def _secret_reference(node, allow_key=False):
    name = _target_name(node)
    if name is None and isinstance(node, ast.Call) and node.args:
        name = _string_value(node.args[0])
    if name and (SECRET_NAME.fullmatch(name) or (allow_key and name.lower() == "key")):
        return name
    return None


def _reader_name(node):
    """Returns the name of a call that reads a setting, or None for another call."""
    if isinstance(node.func, ast.Name):
        name = node.func.id
    elif isinstance(node.func, ast.Attribute):
        name = node.func.attr
        if name == "str":
            receiver = node.func.value
            bare_env = isinstance(receiver, ast.Name) and receiver.id == "env"
            qualified_env = isinstance(receiver, ast.Attribute) and receiver.attr == "env"
            if not bare_env and not qualified_env:
                return None
            name = "env"
    else:
        return None
    return name if name in ("Field", "getenv", "get", "pop", "setdefault", "env", "config") else None


def _default_values(node):
    """Returns the argument nodes that hold a reader call's default value."""
    name = _reader_name(node)
    if name is None:
        return []
    if name == "Field":
        if node.args:
            return node.args[:1]
    elif len(node.args) > 1:
        return node.args[1:2]
    return [keyword.value for keyword in node.keywords if keyword.arg == "default"]


def _assignment_literals(node, kind):
    """Yields the literals in an assigned value, but not in reads, comparisons or formatted strings.
    `python` (the sync) also reads the arguments of any call; `python-write` reads only the default
    of a settings read.
    """
    if isinstance(node, (ast.JoinedStr, ast.Compare, ast.Name, ast.Attribute, ast.Subscript)):
        return
    literal = _string_value(node)
    if literal is not None:
        yield node, literal
        return
    if isinstance(node, ast.Call):
        if kind == "python" and _reader_name(node) is None:
            values = list(node.args) + [keyword.value for keyword in node.keywords]
        else:
            values = _default_values(node)
        if kind == "python" and isinstance(node.func, ast.Attribute):
            values.append(node.func.value)
        for value in values:
            yield from _assignment_literals(value, kind)
    elif isinstance(node, ast.BinOp):
        for value in (node.left, node.right):
            yield from _assignment_literals(value, kind)
    elif isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        for value in node.values:
            yield from _assignment_literals(value, kind)
    elif isinstance(node, ast.Dict):
        for value in node.values:
            yield from _assignment_literals(value, kind)
    elif isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        for value in node.elts:
            yield from _assignment_literals(value, kind)


def _python_fragment_expression(rest, mode="eval"):
    """Returns the fragment AST, ignoring one trailing binary operator, or None."""
    candidate = rest.strip()
    for attempt in range(2):
        if not candidate:
            break
        try:
            parsed = ast.parse(candidate, mode=mode)
            return parsed.body if mode == "eval" else parsed
        except (SyntaxError, ValueError, TypeError, MemoryError, RecursionError):
            if attempt:
                break
            shortened = re.sub(
                r"(?:\*\*|//|<<|>>|[-+*/%@&|^])\s*$", "", candidate).rstrip()
            if shortened == candidate:
                break
            candidate = shortened
    return None


def _python_fragment_hits(text):
    """Returns quoted secrets in assignment statements when Python does not parse."""
    found = []
    for number, line in enumerate(text.split("\n"), 1):
        # Mask once so quoted semicolons and assignment-like text stay inside their string.
        unquoted = re.sub(QUOTED, lambda match: " " * len(match.group()), line)
        comment_at = unquoted.find("#")
        if comment_at >= 0:
            line = line[:comment_at]
            unquoted = unquoted[:comment_at]
        assignments = list(PYTHON_FRAGMENT_ASSIGNMENT.finditer(unquoted))
        if not assignments:
            continue
        statement = _python_fragment_expression(line, mode="exec")
        if statement is not None:
            hits = _python_tree_hits(line, "python", statement)
            if hits:
                _, label, name = hits[0]
                found.append((number, label, name))
            continue
        semicolons = [pos for pos, char in enumerate(unquoted) if char == ";"]
        semicolon_at = 0
        statement_expressions = {}
        read_statements = set()
        for index, assignment in enumerate(assignments):
            name = assignment["name"]
            if not SECRET_NAME.fullmatch(name):
                continue
            start = assignment.end()
            while semicolon_at < len(semicolons) and semicolons[semicolon_at] < start:
                semicolon_at += 1
            statement_end = semicolons[semicolon_at] if semicolon_at < len(semicolons) else len(line)
            statement = semicolon_at
            if statement in read_statements:
                continue
            if statement not in statement_expressions:
                compared = PYTHON_COMPARISON.search(unquoted[start:statement_end])
                statement_expressions[statement] = (
                    _python_fragment_expression(line[start:statement_end]) if compared else None)
            expression = statement_expressions[statement]
            if expression is not None:
                # Parse a compared statement once so the comparison hides only its own expression.
                read_statements.add(statement)
                values = (value for _, value in _assignment_literals(expression, "python"))
                if any(is_secret_value(value, name) for value in values):
                    found.append((number, VALUE_LABEL, name))
                    break
                continue
            end = assignments[index + 1].start() if index + 1 < len(assignments) else len(line)
            end = min(end, statement_end)
            rest = line[start:end]
            expression = _python_fragment_expression(rest)
            if expression is None:
                if PYTHON_COMPARISON.search(unquoted[start:end]):
                    values = ()
                else:
                    rest = PYTHON_FORMATTED.sub(" ", rest)
                    values = (match["value"] for match in re.finditer(QUOTED, rest))
            else:
                values = (value for _, value in _assignment_literals(expression, "python"))
            if any(is_secret_value(value, name) for value in values):
                found.append((number, VALUE_LABEL, name))
                break
    return found


def _python_tree_hits(content, kind, tree=None):
    """Returns literal-secret findings, or None for an unparsed Write/Edit fragment."""
    text = textwrap.dedent(content)
    if tree is None:
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, TypeError, MemoryError, RecursionError):
            tree = None
            if text.rstrip().endswith(":"):
                # An Edit can submit a block header without its body; check its defaults with a pass body.
                try:
                    tree = ast.parse(text + "\n    pass")
                except (SyntaxError, ValueError, TypeError, MemoryError, RecursionError):
                    pass
    if tree is None:
        return _python_fragment_hits(text) if kind == "python" else None
    found = []

    def add(node, value, name, label=VALUE_LABEL):
        if name and is_secret_value(value, name):
            found.append((getattr(node, "lineno", 1), label, name))

    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                name = _target_name(target)
                if not name or not SECRET_NAME.fullmatch(name):
                    continue
                for literal_node, value in _assignment_literals(node.value, kind):
                    add(literal_node, value, name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            arguments = node.args
            positional = arguments.posonlyargs + arguments.args
            for argument, default in zip(positional[-len(arguments.defaults):], arguments.defaults):
                if SECRET_NAME.fullmatch(argument.arg):
                    for literal_node, value in _assignment_literals(default, kind):
                        add(literal_node, value, argument.arg)
            for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults):
                if default is not None and SECRET_NAME.fullmatch(argument.arg):
                    for literal_node, value in _assignment_literals(default, kind):
                        add(literal_node, value, argument.arg)
        elif isinstance(node, ast.Call):
            for keyword in node.keywords:
                if keyword.arg and SECRET_NAME.fullmatch(keyword.arg):
                    for literal_node, value in _assignment_literals(keyword.value, kind):
                        add(literal_node, value, keyword.arg)
            defaults = _default_values(node)
            if defaults and node.args:
                name = _string_value(node.args[0])
                if name and (SECRET_NAME.fullmatch(name) or name.lower() == "key"):
                    for default in defaults:
                        for literal_node, value in _assignment_literals(default, kind):
                            add(literal_node, value, name, FALLBACK_LABEL)
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                name = _string_value(key) if key is not None else None
                if name and SECRET_NAME.fullmatch(name):
                    for literal_node, literal in _assignment_literals(value, kind):
                        add(literal_node, literal, name)
        elif isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
            references = [_secret_reference(value, allow_key=True) for value in node.values]
            for index, value_node in enumerate(node.values):
                value = _string_value(value_node)
                if value is None:
                    continue
                for other, name in enumerate(references):
                    if other != index and name:
                        add(value_node, value, name, FALLBACK_LABEL)
                        break
    return found


def _field_tokens(text, kind):
    """Lexes fields and their values in linear time. Comments disappear; strings keep their own line."""
    tokens = []
    pos, line, size = 0, 1, len(text)
    while pos < size:
        char = text[pos]
        if char == "\n":
            line += 1
            pos += 1
            continue
        if char.isspace():
            pos += 1
            continue
        if text.startswith("//", pos) and kind in ("code", "json"):
            end = text.find("\n", pos + 2)
            pos = size if end < 0 else end
            continue
        if text.startswith("/*", pos) and kind in ("code", "json"):
            end = text.find("*/", pos + 2)
            end = size if end < 0 else end + 2
            line += text.count("\n", pos, end)
            pos = end
            continue
        if char == "#" and kind in ("yaml", "python", "python-write", "env"):
            end = text.find("\n", pos + 1)
            pos = size if end < 0 else end
            continue
        if char in ("\"", "'", "`"):
            start_line = line
            quote = char
            triple = kind in ("python", "python-write") and text.startswith(char * 3, pos)
            mark = char * 3 if triple else char
            pos += len(mark)
            value = []
            while pos < size:
                if text.startswith(mark, pos):
                    pos += len(mark)
                    break
                char = text[pos]
                if char == "\\" and pos + 1 < size:
                    value.append(text[pos + 1])
                    line += text.count("\n", pos, pos + 2)
                    pos += 2
                    continue
                if char == "\n":
                    if not triple:
                        break
                    line += 1
                value.append(char)
                pos += 1
            tokens.append(("string", "".join(value), start_line))
            continue
        if char in "{}[](),:=;":
            tokens.append(("punct", char, line))
            pos += 1
            continue
        end = pos + 1
        while end < size and not text[end].isspace() and text[end] not in "{}[](),:=;\"'`":
            if text.startswith(("//", "/*"), end) and kind in ("code", "json"):
                break
            if text[end] == "#" and kind in ("yaml", "python", "python-write", "env"):
                break
            end += 1
        tokens.append(("word", text[pos:end], line))
        pos = end
    return tokens


def _token_pairs(tokens):
    pairs, stack = {}, []
    closing = {")": "(", "]": "[", "}": "{"}
    for index, (kind, value, _) in enumerate(tokens):
        if kind != "punct":
            continue
        if value in "([{":
            stack.append((value, index))
        elif value in closing:
            if stack and stack[-1][0] == closing[value]:
                opening, start = stack.pop()
                pairs[start], pairs[index] = index, start
            else:
                stack.clear()
    return pairs


def _brace_pair_hits(content, kind):
    """Finds name/key plus value fields inside one object, including a secret key around a nested object."""
    tokens = _field_tokens(content, kind)
    pairs = _token_pairs(tokens)
    found = []

    def add(line, value, name, scope_line, name_line):
        if (is_secret_value(value, name)
                and not (kind == "json" and is_ui_label(value, name))):
            found.append((line, VALUE_LABEL, name, scope_line, name_line))

    def scan_region(start, end, inherited):
        index = start
        while index < end:
            kind_of_token, value, _ = tokens[index]
            if kind_of_token == "punct" and value in "([{":
                close = pairs.get(index)
                if close is None or close >= end:
                    index += 1
                    continue
                if value == "{":
                    scan_object(index, inherited)
                else:
                    scan_region(index + 1, close, inherited)
                index = close + 1
            else:
                index += 1

    def scan_object(opening, inherited):
        close = pairs[opening]
        scope_line = tokens[opening][2]
        name, name_line = inherited, scope_line
        pending = []
        index = opening + 1
        while index < close:
            token_kind, key, _ = tokens[index]
            if token_kind == "punct" and key in "([{":
                nested_end = pairs.get(index)
                if nested_end is None or nested_end > close:
                    break
                scan_region(index, nested_end + 1, None)
                index = nested_end + 1
                continue
            if (token_kind not in ("word", "string") or index + 2 >= close
                    or tokens[index + 1][1] not in (":", "=")):
                index += 1
                continue
            start = index + 2
            if tokens[start][0] == "punct" and tokens[start][1] in "([{":
                nested_end = pairs.get(start)
                if nested_end is not None and nested_end <= close:
                    nested_name = key if SECRET_NAME.fullmatch(key) else None
                    scan_region(start, nested_end + 1, nested_name)
                    index = nested_end + 1
                    if index < close and tokens[index][1] == ",":
                        index += 1
                    continue
            value_kind, value, value_line = tokens[start]
            literal = value if value_kind == "string" or (kind == "yaml" and value_kind == "word") else None
            after = start + 1
            simple = after >= close or tokens[after][1] == ","
            lower = key.lower()
            if simple and literal is not None and lower in ("name", "key", "value"):
                if lower in ("name", "key"):
                    name = literal if SECRET_NAME.fullmatch(literal) else None
                    name_line = value_line
                    if name:
                        for pending_line, pending_value in pending:
                            add(pending_line, pending_value, name, scope_line, name_line)
                    pending = []
                elif name:
                    add(value_line, literal, name, scope_line, name_line)
                else:
                    pending.append((value_line, literal))
            cursor = start
            while cursor < close and tokens[cursor][1] != ",":
                if tokens[cursor][0] == "punct" and tokens[cursor][1] in "([{":
                    nested_end = pairs.get(cursor)
                    if nested_end is None or nested_end > close:
                        break
                    cursor = nested_end
                cursor += 1
            index = cursor + 1 if cursor < close else cursor

    scan_region(0, len(tokens), None)
    return found


def _yaml_pair_hits(content):
    """Finds name/key plus value at each mapping indent in block YAML, with list items as boundaries."""
    found, stack = [], []
    root = {"name": None, "line": 1, "pending": [], "scope": 1}

    def add(state, line, value):
        name = state["name"]
        if name and is_secret_value(value, name):
            found.append((line, VALUE_LABEL, name, state["scope"], state["line"]))

    def field(state, key, rest, line):
        value = line_value(rest)
        lower = key.lower()
        if lower in ("name", "key"):
            state["name"] = value if SECRET_NAME.fullmatch(value) else None
            state["line"] = line
            if state["name"]:
                for pending_line, pending_value in state["pending"]:
                    add(state, pending_line, pending_value)
            state["pending"] = []
        elif lower == "value":
            if state["name"]:
                add(state, line, value)
            else:
                state["pending"].append((line, value))

    for number, raw in enumerate(content.split("\n"), 1):
        stripped = raw.lstrip(" ")
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(stripped)
        dash = stripped.startswith("-") and (len(stripped) == 1 or stripped[1].isspace())
        if dash:
            while stack and indent <= stack[-1]["indent"]:
                stack.pop()
            state = {"indent": indent, "content": indent + 2, "name": None,
                     "line": number, "pending": [], "scope": number}
            stack.append(state)
            match = YAML_FIELD.match(raw)
            if match:
                field(state, match["key"], match["rest"], number)
            continue
        while stack and indent < stack[-1]["content"]:
            stack.pop()
        if stack and indent == stack[-1]["content"]:
            state = stack[-1]
        elif not stack and indent == 0:
            state = root
        else:
            state = {"indent": indent, "content": indent, "name": None,
                     "line": number, "pending": [], "scope": number}
            stack.append(state)
        match = YAML_FIELD.match(raw)
        if match:
            field(state, match["key"], match["rest"], number)
    return found


def _pair_candidates(content, kind):
    if kind == "env":
        return []
    found = _brace_pair_hits(content, kind)
    if kind == "yaml":
        found += _yaml_pair_hits(content)
    return found


def _pair_marked(lines, hit):
    line, _, _, scope_line, name_line = hit
    for place in {line, scope_line, name_line}:
        if OPT_OUT.search(lines[place - 1]):
            return True
        if place > 1 and OPT_OUT.search(lines[place - 2]):
            return True
    return False


def find_violations(content, kind):
    """Returns (line number, label, key name or None), at most one per line.
    `python` serves the sync and template scan; `python-write` serves a Write/Edit of a .py file.
    """
    lines = content.split("\n")
    pairs = _pair_candidates(content, kind)
    pair_marked = {hit[0] for hit in pairs if _pair_marked(lines, hit)}
    found = {}
    python = kind in ("python", "python-write")
    tree_hits = _python_tree_hits(content, kind) if python else None

    def add(hit):
        found.setdefault(hit[0], hit)

    above = ""
    for number, line in enumerate(lines, 1):
        marked = OPT_OUT.search(line) or OPT_OUT.search(above)
        if line.strip() and not marked and number not in pair_marked:
            hit = check_line(line, kind)
            if hit:
                add((number,) + hit)
        above = line
    if tree_hits is not None:
        for number, label, name in tree_hits:
            if (number <= len(lines) and number not in pair_marked
                    and not OPT_OUT.search(lines[number - 1])
                    and not (number > 1 and OPT_OUT.search(lines[number - 2]))):
                add((number, label, name))
    for hit in pairs:
        if not _pair_marked(lines, hit):
            add(hit[:3])
    return [found[number] for number in sorted(found)]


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
    normalized = path.replace("\\", "/")
    # The sync reads Python itself through find_violations, so kind_of keeps .py out.
    kind = "python-write" if normalized.lower().endswith(".py") else kind_of(normalized)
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
        "For an Edit, put the marker in the submitted `new_string` replacement fragment.",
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
