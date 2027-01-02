"""PreToolUse hook: blocks a Write or Edit that logs personal data, a secret or a whole body.

Exit 2 blocks, with the reason on stderr. Exit 0 passes, also when the input
cannot be used. It follows guardrails/privacy.md.

No pattern or loop here may go quadratic: a minified file is one very long line.
"""
import json
import os
import re
import sys
from bisect import bisect_left, bisect_right
from functools import cached_property, lru_cache

DEBUG_RAISE = False  # the tests set this, so an internal error is not hidden

LIMIT = 2_000_000
MAX_CALL_LINES = 40
MAX_CALL_CHARS = 4000
MAX_HOLES = 30
EXTENSIONS = (".cs", ".ts", ".tsx", ".mts", ".cts", ".js", ".mjs", ".cjs", ".jsx")

FIELDS = frozenset(
    "email emails emailaddress emailaddresses phone phones telephone phonenumber phonenumbers "
    "mobilenumber firstname lastname fullname surname dateofbirth birthdate dob iban "
    "accountnumber password secret apikey addressline housenumber postalcode postcode zipcode "
    "zip street streetname".split()
) | frozenset(
    owner + ending
    for owner in "home postal billing shipping delivery invoice street mailing visiting "
    "residential customer user person contact client guest member employee applicant patient "
    "recipient owner".split()
    for ending in ("address", "addresses")
)
LONGEST_FIELD = max(map(len, FIELDS))
BARE_WORDS = ("address", "phone")
WHOLE_OBJECTS = ("user", "applicant", "customer", "request")

_IDENT = re.compile(r"(?<!\w)[^\W\d]\w*")
_WORD = re.compile(r"\w+")
_PARTS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+|[^\W\d_A-Za-z]+")
_YES_NO = re.compile(
    r"_*(?:(?:[Ii]s|[Hh]as|[Cc]an|[Ss]hould|[Ww]as|[Nn]eeds)(?=[A-Z_])"
    r"|(?:IS|HAS|CAN|SHOULD|WAS|NEEDS)_)"
)
_LOGIN = re.compile(
    r"(?i:log(?:in|out)(?:async)?)\Z|[Ll]og(?:[Ii]n|[Oo]ut)(?=[A-Z0-9_])|LOG(?:IN|OUT)(?=[_0-9])"
)
_CALL = re.compile(r"(?<!\w)([^\W\d]\w*)[ \t]*(?:<[^<>\n]*>)?[ \t]*(?:\?\.[ \t]*)?\(")
_DECLARED = re.compile(r"(?<!\w)(?:record(?:\s+(?:class|struct))?|class|struct)\s+([^\W\d]\w*)")
_NAMEOF = re.compile(r"(?<!\w)nameof[ \t]*\([^()\[\]{}]*\)")
_PLACEHOLDER = re.compile(r"\{(@?)([^\W\d]\w*)(?:[,:][^{}\n]*)?\}")
_EXTRA_FIELD = re.compile(
    r"\{(?:email|firstname|lastname|dateofbirth|iban|password|apikey|(phone))\}", re.I
)
_EXTRA_OBJECT = re.compile(r"\{@(?:user|applicant|customer|request)(?:[,:][^{}\n]*)?\}", re.I)
_WRAPPING = "\"'`{}$@"
_MARKER = re.compile(r"pii-log-ok:[ \t]*\w")
_SPACE = re.compile(r"\s*")
_COMMENT_LINE = re.compile(r"[^\S\n]*//")
_NOT_INDEXED = frozenset("return of in case yield await typeof delete else throw new".split())

# Where code, and each kind of string, can change state.
_CODE_STOP = re.compile(r"//|/\*|\"+|'|`|[{}]")
_DOUBLE = re.compile(r'\\.|"|\n')
_DOUBLE_HOLES = re.compile(r'\\.|\{\{|\{|"|\n')
_SINGLE = re.compile(r"\\.|'|\n")
_TEMPLATE = re.compile(r"\\[\s\S]|\$\{|`")
_VERBATIM = re.compile(r'""|"')
_VERBATIM_HOLES = re.compile(r'""|\{\{|\{|"')

# The payload rule.
_DOT = r"\s*(?:\?\.|!\.|\.)\s*"
_OPEN = r"[ \t]*(?:<[^<>\n]*>)?[ \t]*(?:\?\.[ \t]*)?\("
# Payload candidates are all calls. The receiver reader below decides which are log calls.
_CS_LOG = re.compile(r"(?<!\w)(?P<name>[^\W\d]\w*)" + _OPEN)
_JS_LOG = _CS_LOG
_LOGIN_NAMES = frozenset(
    name + ending for name in ("LogIn", "LogOut", "logIn", "logOut") for ending in ("", "Async")
)
_LOG_LOOKALIKE = re.compile(r"(?i)^(?:logic|logistic|logarithm|logbook)")
_LOG_LOWER_LOOKALIKE = frozenset(("logon", "logoff", "logit", "logits", "logotype"))
_CHAIN_METHODS = frozenset(
    "log error warn info debug trace fatal verbose information warning write "
    "beginscope child forcontext withproperty getlogger getcurrentclasslogger "
    "table dir assert".split()
)
_CONSOLE_METHODS = frozenset("log error warn info debug trace table dir assert".split())
_CALL_WORDS = frozenset("await return yield else throw case do in of typeof and or not".split())
_BODY = re.compile(
    r"(?<!\w)(?:payload|body|rawbody|requestbody|responsebody|errorbody|rawtext)(?!\w)", re.I
)
_BODY_HOLDER = re.compile(
    r"\{@?(?:payload|body|rawbody|requestbody|responsebody|errorbody|rawtext)(?:[,:][^{}\n]*)?\}",
    re.I,
)
_TEXT_METHOD = re.compile(
    r"(?:\?\.|!\.|\.)\s*(?:ToString|Substring|Trim|TrimStart|TrimEnd|Replace|ToUpper|ToLower"
    r"|toString|slice|substring|substr|trim|trimStart|trimEnd|replace|toJSON|toUpperCase"
    r"|toLowerCase)\s*(?:\?\.\s*)?\("
)
# What can follow a name when its value is not written.
_NOT_WRITTEN = re.compile(r"\.|\?\.|!\.|\?\[|!?\[|\(|=|!=|is(?!\w)|\?\s*:|\)\s*=>")
_NAME_ONLY = re.compile(r"(?<!\w)(?:nameof|typeof)(?!\w)(?:\s*\([^()]*\)?|\s+[\w$.?!]*)")
_APPEND = re.compile(
    r"(?<!\w)(?:(\w+)\s*(?:\?\.|!\.|\.)\s*Append(?:Line|Format)?"
    r"|(\w+)\s*=\s*new\s+(?:System\.Text\.)?StringBuilder)[ \t]*\("
)
_CHAINED = re.compile(r"\s*(?:\?\.|!\.|\.)\s*Append\w*[ \t]*\(")
_BLOCK_START = re.compile(r"\s*\{")


def _guarded(default, function, *args):
    try:
        return function(*args)
    except Exception:
        if DEBUG_RAISE:
            raise
        return default


# --- Reading C# and JS/TS text ---


def _fill(segment, char):
    """Hides a segment and keeps its line breaks."""
    if "\n" not in segment:
        return char * len(segment)
    return re.sub(r"[^\n]", char, segment)


def _open_string(text, pos, at, token):
    """Returns (stop pattern, quote, verbatim), where the literal starts and where its text starts."""
    if token == "'":
        return (_SINGLE, "'", False), at, at + 1
    if token == "`":
        return (_TEMPLATE, "`", False), at, at + 1
    start = at
    while start > pos and text[start - 1] in "$@":
        start -= 1
    prefix = text[start:at]
    holes = "$" in prefix
    if "@" in prefix:
        return (_VERBATIM_HOLES if holes else _VERBATIM, '"', True), start, at + 1
    if len(token) >= 3:
        stop = r'(?<!")"{%d,}' % len(token)
        if prefix.count("$") == 1:
            stop = r"\{\{|\{|" + stop
        return (re.compile(stop), '"', False), start, at + len(token)
    return (_DOUBLE_HOLES if holes else _DOUBLE, '"', False), start, at + 1


def _lex(text):
    """Splits text into code, string text and comments.

    Returns the code (strings become quotes, comments spaces, same length), the
    string stretches, the comments, the places where a hole opens, and whether
    the result cannot be trusted.
    """
    out, strings, comments, holes, stack = [], [], [], set(), []
    string = None  # the open string, or None in code
    depth = start = pos = 0
    size = len(text)
    too_deep = False
    while pos < size:
        if string is None:
            match = _CODE_STOP.search(text, pos)
            if match is None:
                break
            at, token = match.start(), match.group()
            if token in ("//", "/*"):
                if token == "//":
                    end = text.find("\n", at)
                    end = size if end < 0 else end
                else:
                    end = text.find("*/", at + 2)
                    end = size if end < 0 else end + 2
                out.append(text[pos:at])
                out.append(_fill(text[at:end], " "))
                comments.append((at, end))
                pos = end
            elif token in ("{", "}"):
                out.append(text[pos:at + 1])
                pos = at + 1
                if stack:
                    if token == "{":
                        depth += 1
                    elif depth:
                        depth -= 1
                    else:
                        string, depth = stack.pop()
                        start = pos
            else:
                string, start, after = _open_string(text, pos, at, token)
                out.append(text[pos:start])
                pos = after
        else:
            match = string[0].search(text, pos)
            if match is None:
                break
            stop = match.group()
            if stop == "\n" or (stop[0] == string[1] and not (string[2] and len(stop) == 2)):
                pos = match.start() if stop == "\n" else match.end()
                strings.append((start, pos))
                out.append(_fill(text[start:pos], '"'))
                string = None
            elif stop in ("{", "${"):
                brace = match.end() - 1
                strings.append((start, brace))
                out.append(_fill(text[start:brace], '"'))
                out.append("{")
                holes.add(brace)
                pos = brace + 1
                stack.append((string, depth))
                string, depth = None, 0
                if len(stack) > MAX_HOLES:
                    too_deep = True
                    break
            else:
                pos = match.end()
    if string is None:
        out.append(text[pos:])
    else:
        strings.append((start, size))
        out.append(_fill(text[start:], '"'))
    unreliable = too_deep or string is not None or bool(stack)
    return "".join(out), strings, comments, holes, unreliable


def _brackets(code):
    """Returns the closing place per opening bracket, and the innermost open one after each."""
    pairs = {")": "(", "]": "[", "}": "{"}
    closes, places, tops, stack = {}, [], [], []
    for match in re.finditer(r"[()\[\]{}]", code):
        at, char = match.start(), match.group()
        if char not in pairs:
            stack.append((char, at))
        elif stack and stack[-1][0] == pairs[char]:
            closes[stack.pop()[1]] = at
        else:
            stack.clear()  # misread text: no open call can be trusted
        places.append(at)
        tops.append(stack[-1][0] if stack else "")
    return closes, places, tops


def _top(brackets, pos):
    index = bisect_left(brackets[1], pos) - 1
    return brackets[2][index] if index >= 0 else ""


def _hide(code):
    """Blanks what the name rule never judges: nameof(...) and the name of a declared type."""
    if "nameof" in code:
        code = _NAMEOF.sub(lambda m: _fill(m.group(), " "), code)
    return _DECLARED.sub(
        lambda m: m.group()[: m.start(1) - m.start()] + " " * len(m.group(1)), code
    )


def _back(code, index):
    """Returns the place of the last non-space before index, or -1."""
    index -= 1
    while index >= 0 and code[index].isspace():
        index -= 1
    return index


def _merge(ranges):
    merged = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _touches(spans, start, end):
    """True when [start, end) holds new text. A deletion must lie strictly inside."""
    if spans is None:
        return True
    starts, ends = spans
    index = bisect_right(ends, start)
    return index < len(ends) and starts[index] < end


# --- The name rule ---


@lru_cache(maxsize=4096)
def _judge(name):
    """Returns "field", "bare" or None."""
    if _YES_NO.match(name) and not name.endswith(("Logger", "logger")):
        return None
    core = name.strip("_")
    if core.lower() in BARE_WORDS:
        return "bare"
    if core.rstrip("0123456789").endswith("GZip"):
        return None
    words = _PARTS.findall(name)
    numbered = False
    while words and words[-1].isdigit():
        words.pop()
        numbered = True
    joined = ""
    for word in reversed(words):
        joined = word.lower() + joined
        if len(joined) > LONGEST_FIELD:
            break
        if joined in FIELDS:
            return "field"
    if numbered and words and words[-1].lower() == "address":
        if len(words) < 2 or words[-2].lower() not in ("server", "ip"):
            return "field"
    return None


def _is_index(code, bracket):
    """True when the `[` at this place reads from something, as in row["x"]."""
    at = _back(code, bracket)
    if at >= 0 and code[at] == "!":
        at = _back(code, at)
    elif at > 0 and code[at - 1:at + 1] == "?.":
        at = _back(code, at - 1)
    if at < 0:
        return False
    if code[at] in ")]\"":
        return True
    first = at
    while first >= 0 and (code[first].isalnum() or code[first] in "_$"):
        first -= 1
    word = code[first + 1:at + 1]
    return bool(word) and word not in _NOT_INDEXED


def _phone_is_data(code, start, end, quoted, brackets):
    """In JS/TS a lone `phone` is mostly a page or viewport. True when it is a person's data."""
    before_at = _back(code, start)
    before = code[before_at] if before_at >= 0 else ""
    after_at = _SPACE.match(code, end).end()
    after = code[after_at:after_at + 1]
    if not quoted and (before == "." or code[start - 1:start] == "$"):
        return True
    if quoted and before == "[":
        return after == "]" and _is_index(code, before_at)
    if before in ("{", ",") and _top(brackets, start) == "{":
        return after == ":" if quoted else after in (":", ",", "}")
    return False


def _is_log_name(name):
    """True for a log call name, not for words that merely start with the same letters."""
    lowered = name.lower()
    if _LOG_LOOKALIKE.match(name) or name.startswith("Logo"):
        return False
    if lowered in ("logo", "logos") or lowered.startswith(("logourl", "logo_")):
        return False
    if lowered in _LOG_LOWER_LOOKALIKE and name == lowered:
        return False
    return lowered.startswith("log")


def _logger_word(name):
    lowered = name.lower()
    if _LOGIN.match(name) and not lowered.endswith("logger"):
        return False
    plain = lowered.lstrip("_")
    return (plain == "log" or lowered.endswith("logger") or plain == "logmanager"
            or plain.startswith("getlogger"))


def _open_back(code, close):
    """Returns the opening bracket paired with the closing bracket at close."""
    depth = 0
    for pos in range(close, -1, -1):
        if code[pos] == ")":
            depth += 1
        elif code[pos] == "(":
            depth -= 1
            if depth == 0:
                return pos
    return -1


def _method_before(code, opening):
    """Returns the method name before an opening bracket, skipping a generic argument list."""
    at = _back(code, opening)
    if at >= 0 and code[at] == ">":
        depth = 0
        for pos in range(at, -1, -1):
            if code[pos] == ">":
                depth += 1
            elif code[pos] == "<":
                depth -= 1
                if depth == 0:
                    at = _back(code, pos)
                    break
    first = at
    while first >= 0 and (code[first].isalnum() or code[first] in "_$"):
        first -= 1
    return first + 1, code[first + 1:at + 1]


def _receiver_chain(code, start, cache):
    """Returns (root start, root name, whether the receiver is a call result) for a method."""
    if start in cache:
        return cache[start]
    dot = _back(code, start)
    if dot < 0 or code[dot] != ".":
        end = start
        while end < len(code) and (code[end].isalnum() or code[end] in "_$"):
            end += 1
        result = (start, code[start:end], True)
        cache[start] = result
        return result
    last = _back(code, dot)
    if last >= 0 and code[last] in "?!":
        last = _back(code, last)
    if last >= 0 and code[last] == ")":
        opening = _open_back(code, last)
        method_start, _ = _method_before(code, opening) if opening >= 0 else (-1, "")
        if method_start >= 0:
            parent = _receiver_chain(code, method_start, cache)
            result = (parent[0], parent[1], True)
        else:
            result = (start, "", True)
    else:
        first = last
        while first >= 0 and (code[first].isalnum() or code[first] in "_$"):
            first -= 1
        result = (first + 1, code[first + 1:last + 1], False)
    cache[start] = result
    return result


def _log_call(code, start, name, cache, payload=False):
    """Returns the chain root and whether this call writes a log."""
    dot = _back(code, start)
    if dot < 0 or code[dot] != ".":
        return start, _is_log_name(name)
    root_start, root_name, from_call = _receiver_chain(code, start, cache)
    method = name.lower()
    if root_name.lower() == "math" and method == "log":
        return root_start, False
    accepted = _is_log_name(name)
    if root_name.lower() == "console":
        if payload:
            accepted = accepted or method in _CONSOLE_METHODS
        elif not from_call:
            accepted = True
    elif _logger_word(root_name):
        # A logger variable exposes its own methods to the name rule. Payloads and factory
        # chains need a logging link, so log.push(body) and log.filter(...).map(...) stay out.
        accepted = accepted or method in _CHAIN_METHODS or (not payload and not from_call)
    return root_start, accepted


def _find_calls(code, cache=None):
    """Returns the log calls and the other `...log...(` calls, each as (start, open bracket)."""
    logs, others = [], []
    cache = {} if cache is None else cache
    for match in _CALL.finditer(code):
        name = match.group(1)
        at, opening = match.start(), match.end() - 1
        if _LOGIN.match(name):
            continue
        start, receiver_logs = _log_call(code, at, name, cache)
        if receiver_logs:
            logs.append((start, opening))
        lowered = name.lower()
        if match.end(1) == opening and "log" in lowered[:-1]:
            others.append((at, opening))
    return logs, others


class _Extra:
    """Finds a personal placeholder as first string of any `...log...(` call, on one line."""

    def __init__(self, text):
        self.text = text
        self.quotes = [m.start() for m in re.finditer(r"[\"'`]", text)]
        self.parens = [m.start() for m in re.finditer(r"\)", text)]
        self.objects = [m.start() for m in _EXTRA_OBJECT.finditer(text)]

    def hits(self, opening, line_end, cs):
        """Yields (place, is a field name)."""
        index = bisect_right(self.quotes, opening)
        if index < len(self.quotes) and self.quotes[index] < line_end:
            quote = self.quotes[index]
            close = self.text.find(self.text[quote], quote + 1, min(line_end, quote + 20))
            if close > 0:
                content = self.text[quote + 1:close]
                match = _EXTRA_FIELD.fullmatch(content)
                if match and (cs or content != "{phone}"):
                    yield quote, not match.group(1)
        index = bisect_right(self.objects, opening)
        if index < len(self.objects) and self.objects[index] < line_end:
            place = self.objects[index]
            paren = bisect_right(self.parens, opening)
            if paren == len(self.parens) or place < self.parens[paren]:
                yield place, True


class _Source:
    """One text and what was read from it, each part worked out once."""

    def __init__(self, text):
        self.text = text

    @cached_property
    def starts(self):
        return [0] + [m.end() for m in re.finditer("\n", self.text)]

    def line_of(self, pos):
        return bisect_right(self.starts, pos)

    def line_start(self, line):
        return self.starts[line - 1]

    def line_end(self, line):
        return self.starts[line] - 1 if line < len(self.starts) else len(self.text)

    def line_text(self, line):
        return self.text[self.line_start(line):self.line_end(line)]

    @cached_property
    def lexed(self):
        return _guarded(None, _lex, self.text)

    @property
    def reliable(self):
        return len(self.text) <= LIMIT and self.lexed is not None and not self.lexed[4]

    @property
    def code(self):
        return self.lexed[0]

    @property
    def strings(self):
        return self.lexed[1]

    @property
    def holes(self):
        return self.lexed[3]

    @cached_property
    def string_ends(self):
        return [end for _, end in self.strings]

    @cached_property
    def names(self):
        return _hide(self.code)

    @cached_property
    def brackets(self):
        return _brackets(self.code)

    def call_end(self, opening):
        """Returns where the call at this bracket ends, and whether it is closed."""
        close = self.brackets[0].get(opening)
        line = self.line_of(opening)
        if (close is not None and close - opening < MAX_CALL_CHARS
                and self.line_of(close) - line < MAX_CALL_LINES):
            return close + 1, True
        return self.line_end(line), False

    @cached_property
    def chain_cache(self):
        return {}

    @cached_property
    def calls(self):
        """The log calls and the other `...log...(` calls, each as (start, open bracket, end)."""
        return tuple(
            [(start, opening, self.call_end(opening)[0]) for start, opening in found]
            for found in _find_calls(self.names, self.chain_cache)
        )

    @cached_property
    def extra(self):
        return _Extra(self.text)

    @cached_property
    def regions(self):
        logs, others = self.calls
        ranges = [(opening + 1, end) for _, opening, end in logs]
        ranges += [(opening + 1, self.line_end(self.line_of(opening))) for _, opening, _ in others]
        merged = _merge(ranges)
        return [start for start, _ in merged], [end for _, end in merged]

    @cached_property
    def marker_lines(self):
        return {
            self.line_of(match.start())
            for start, end in self.lexed[2]
            for match in _MARKER.finditer(self.text, start, end)
        }


def _blocked(source, start, end, cs):
    """Yields (place, is a field name) for each blocked name in [start, end)."""
    code = source.names
    for match in _IDENT.finditer(code, start, end):
        name = match.group()
        kind = _judge(name)
        if kind and (cs or name != "phone" or _phone_is_data(
                code, match.start(), match.end(), False, source.brackets)):
            yield match.start(), kind == "field"
    index = bisect_right(source.string_ends, start)
    while index < len(source.strings) and source.strings[index][0] < end:
        first, last = source.strings[index]
        index += 1
        for match in _PLACEHOLDER.finditer(source.text, max(first, start), min(last, end)):
            at_sign, name = match.groups()
            if at_sign and name.lower() in WHOLE_OBJECTS:
                yield match.start(), True
                continue
            kind = _judge(name)
            if kind and (cs or name != "phone"):
                yield match.start(), kind == "field"
        if first < start:
            continue
        word = source.text[first:last].strip(_WRAPPING)
        if _WORD.fullmatch(word):
            kind = _judge(word)
            if kind and (cs or word != "phone" or _phone_is_data(
                    code, first, last, True, source.brackets)):
                yield first, kind == "field"


def _scan_code(source, spans, cs):
    """The name rule on text that was read well. With spans, only calls that hold new text."""
    logs, others = source.calls
    wanted = [(opening + 1, end) for start, opening, end in logs if _touches(spans, start, end)]
    for start, end in _merge(wanted):
        yield from _blocked(source, start, end, cs)
    for start, opening, end in others:
        if _touches(spans, start, end):
            yield from source.extra.hits(opening, source.line_end(source.line_of(opening)), cs)


def _scan_raw(text, cs):
    """The name rule line by line, with nothing hidden. Yields (line, is a field name)."""
    for number, line in enumerate(text.split("\n"), 1):
        lowered = line.lower()
        if "log" not in lowered and "console" not in lowered:
            continue
        if line.lstrip().startswith(("//", "*")):
            continue
        code = _hide(line)
        logs, others = _find_calls(code)
        if others:
            extra = _Extra(line)
            for _, opening in others:
                for _, field in extra.hits(opening, len(line), cs):
                    yield number, field
        if not logs:
            continue
        rest = min(opening for _, opening in logs) + 1
        brackets = None
        for match in _IDENT.finditer(code, rest):
            name, start, end = match.group(), match.start(), match.end()
            kind = _judge(name)
            if not kind:
                continue
            if not cs and name == "phone":
                brackets = brackets or _brackets(code)
                quoted = code[start - 1] in "\"'`" and code[end:end + 1] == code[start - 1]
                if quoted:
                    start, end = start - 1, end + 1
                if not _phone_is_data(code, start, end, quoted, brackets):
                    continue
            yield number, kind == "field"
        for match in _PLACEHOLDER.finditer(line, rest):
            if match.group(1) and match.group(2).lower() in WHOLE_OBJECTS:
                yield number, True


def _mentions_log(text):
    lowered = text.lower()
    return "log" in lowered or "console" in lowered


def _has_marker(source, line):
    """A marker in a comment on the line, or on a `//` line directly above."""
    marked = source.marker_lines
    return line in marked or (
        line - 1 in marked
        and _COMMENT_LINE.match(source.text, source.line_start(line - 1)) is not None
    )


def _marked(source, line):
    return _guarded(False, lambda: _has_marker(source, line))


def _line_has_field(source, line, cs):
    """True when a field name stands anywhere after the first log call on this line."""
    first, last = source.line_start(line), source.line_end(line)
    starts, ends = source.regions
    index = bisect_right(ends, first)
    if index == len(ends) or starts[index] >= last:
        return False
    return any(field for _, field in _blocked(source, max(starts[index], first), last, cs))


def _name_rule(new, target, spans, cs):
    """Returns the blocked line numbers of target, and those blocked by a bare word alone."""
    found = {}  # line -> [has a field name, a marker may allow it]

    def add(line, field, markable):
        entry = found.setdefault(line, [False, True])
        entry[0] = entry[0] or field
        entry[1] = entry[1] and markable

    if _mentions_log(new.text):
        # Where the lines of the new text start in the target.
        offsets = [0] if spans is None else [target.line_of(start) - 1 for start in spans[0]]
        if new.reliable:
            hits = [(new.line_of(pos), field, True) for pos, field in _scan_code(new, None, cs)]
        else:
            hits = [(line, field, False) for line, field in _scan_raw(new.text, cs)]
        for line, field, markable in hits:
            for offset in offsets:
                add(line + offset, field, markable)
    if spans is not None and _mentions_log(target.text) and target.reliable:
        for pos, field in _scan_code(target, spans, cs):
            add(target.line_of(pos), field, True)

    blocked, bare = [], []
    for line, (field, markable) in sorted(found.items()):
        if not field and markable and target.reliable and _marked(target, line):
            if not _line_has_field(target, line, cs):
                continue
            field = True
        blocked.append(line)
        if not field:
            bare.append(line)
    return blocked, bare


# --- The payload rule ---


def _is_written(source, start, end, name_only):
    """True when the value of the name at [start, end) is written out."""
    starts, ends = name_only
    index = bisect_right(ends, start)
    if index < len(ends) and starts[index] <= start:
        return False
    code = source.code
    after = _SPACE.match(code, end).end()
    if _TEXT_METHOD.match(code, after):
        return True
    if _NOT_WRITTEN.match(code, after):
        return False
    if code[after:after + 1] == ":" and code[after + 1:after + 2] != ":":
        before = _back(code, start)
        # `{body:X}` in an interpolated string is a format, not a key.
        if before >= 0 and code[before] in "{,(" and before not in source.holes:
            return False
    return True


def _between(places, start, end):
    index = bisect_right(places, start)
    return index < len(places) and places[index] < end


def _tainted(source, bodies, spans):
    """StringBuilders that got a body: the first such append, and the first one with new text."""
    code, closes = source.code, source.brackets[0]
    first, fresh = {}, {}
    for match in _APPEND.finditer(code):
        name = match.group(1) or match.group(2)
        opening = match.end() - 1
        while True:
            close = closes.get(opening)
            end = source.line_end(source.line_of(opening)) if close is None else close + 1
            if _between(bodies, opening, end):
                first.setdefault(name, match.start())
                if _touches(spans, match.start(), end):
                    fresh.setdefault(name, match.start())
            chained = None if close is None else _CHAINED.match(code, end)
            if chained is None:
                break
            opening = chained.end() - 1
    return first, fresh


def _uses(source, appended, name_only):
    """Places after an append where a fed builder is written out."""
    places, info = [], []
    if appended:
        for match in _IDENT.finditer(source.code):
            name = match.group()
            if (name in appended and appended[name] < match.start()
                    and _is_written(source, match.start(), match.end(), name_only)):
                places.append(match.start())
                info.append((name, appended[name]))
    return places, info


def _feeder(uses, opening, end, call_start):
    places, info = uses
    index = bisect_right(places, opening)
    if index < len(places) and places[index] < end:
        name, appended_at = info[index]
        if appended_at < call_start:
            return name
    return None


def _is_call(code, start, cs):
    """False for a declaration or constructor, judged by what stands before it on its line."""
    at = start - 1
    while at >= 0 and code[at] in " \t\r":
        at -= 1
    if at < 0 or code[at] == "\n":
        return True
    if code[at] == ">":
        return code[at - 1:at] == "="
    first = at
    while first >= 0 and (code[first].isalnum() or code[first] == "_"):
        first -= 1
    word = code[first + 1:at + 1]
    return not word or word in _CALL_WORDS or (not cs and word == "void")


def _payload_call(source, match, cs, spans, bodies, fed, fed_new):
    """Returns (line, builder or None) when this log call writes a body."""
    code = source.code
    name, start = match.group("name"), match.start()
    if name in _LOGIN_NAMES or _LOGIN.match(name):
        return None
    if cs and name == "Log":
        dot = _back(code, start)
        if dot >= 0 and code[dot] == ".":
            last = _back(code, dot)
            if code[max(0, last - 3):last + 1] == "Math":
                return None
    root_start, logging = _log_call(code, start, name, source.chain_cache, payload=True)
    if not logging or not _is_call(code, start, cs):
        return None
    opening = match.end() - 1
    end, closed = source.call_end(opening)
    if closed and _BLOCK_START.match(code, end):
        return None
    touched = _touches(spans, start, end)
    builder = None
    if not (touched and _between(bodies, opening, end)):
        if touched:
            builder = _feeder(fed, opening, end, start)
        builder = builder or _feeder(fed_new, opening, end, start)
        if builder is None:
            return None
    line = source.line_of(start)
    if _marked(source, line) or _marked(source, source.line_of(root_start)):
        return None
    return line, builder


def find_payload_hits(text, file_path, new_spans=None, source=None):
    """Returns (line, shown text, builder or None) per log call that writes a body."""
    if len(text) > LIMIT or not _mentions_log(text):
        return []
    lowered = text.lower()
    if not any(word in lowered for word in ("body", "payload", "rawtext")):
        return []
    source = source or _Source(text)
    if source.lexed is None:
        return []
    cs = file_path.lower().endswith(".cs")
    code = source.code
    skipped = [match.span() for match in _NAME_ONLY.finditer(code)]
    name_only = ([start for start, _ in skipped], [end for _, end in skipped])
    bodies = [
        match.start() for match in _BODY.finditer(code)
        if _is_written(source, match.start(), match.end(), name_only)
    ]
    fed = fed_new = ([], [])
    if cs:
        for first, last in source.strings:
            bodies += [m.start() for m in _BODY_HOLDER.finditer(text, first, last)]
        bodies.sort()
        appended, fresh = _tainted(source, bodies, new_spans)
        fed = _uses(source, appended, name_only)
        fed_new = _uses(source, fresh, name_only)

    hits, shown = [], {}
    for match in (_CS_LOG if cs else _JS_LOG).finditer(code):
        hit = _guarded(
            None, _payload_call, source, match, cs, new_spans, bodies, fed, fed_new
        )
        if hit is None:
            continue
        line, builder = hit
        if line in shown:
            continue
        trimmed = source.line_text(line).strip()
        shown[line] = trimmed if len(trimmed) <= 200 else trimmed[:197] + "..."
        hits.append((line, shown[line], builder))
    return hits


# --- The hook ---


def _apply_edit(tool_input, file_path, cwd, new):
    """Returns the file as it will be and where the new text lands, or None."""
    old = tool_input.get("old_string")
    if not isinstance(old, str) or not old:
        return None
    old = old.replace("\r\n", "\n")
    try:
        if isinstance(cwd, str):
            file_path = os.path.join(cwd, file_path)
        if not os.path.isfile(file_path):
            return None
        with open(file_path, "rb") as handle:
            raw = handle.read(LIMIT + 1)
        if len(raw) > LIMIT:
            return None
        disk = raw.decode("utf-8-sig").replace("\r\n", "\n")
    except (OSError, ValueError):
        return None
    if old not in disk:
        return None
    parts = disk.split(old, -1 if tool_input.get("replace_all") is True else 1)
    starts, ends, at = [], [], 0
    for part in parts[:-1]:
        at += len(part)
        starts.append(at)
        at += len(new)
        ends.append(at)
    return new.join(parts), (starts, ends)


def _name_message(file_path, target, blocked, bare):
    message = [f"\U0001F534 Personal data or a secret in a log call: {file_path}"]
    message += [f"  Line {line}: {target.line_text(line).strip()}" for line in blocked]
    message += [
        "Log the ID of the entity instead, not personal data or a body.",
        "A word in front does not help: `shopperEmail` is still an email address.",
        "A yes/no name (`hasEmail`) passes. See guardrails/privacy.md.",
    ]
    if bare:
        numbers = ", ".join(map(str, bare))
        message += [
            f"Blocked only for `address` or `phone`, at line(s) {numbers}.",
            "If it is not a person's data, use a clearer name such as `serverAddress`, or add",
            "`pii-log-ok: <reason>` in a comment on that line or on a `//` line right above it.",
            "A marker that is already there does not count when it has no reason, is not in a",
            "comment, is on the wrong line, is missing at one of the replace_all places, or the",
            "text cannot be read reliably.",
            "Never use the marker for a person's data, a visitor's IP address included.",
        ]
    return message


def _payload_message(file_path, hits):
    message = [f"\U0001F534 A whole request or response body in a log call: {file_path}"]
    for line, shown, builder in hits:
        suffix = f"  [StringBuilder {builder}]" if builder else ""
        message.append(f"  Line {line}: {shown}{suffix}")
    message += [
        "Log the ID of the entity, or the few safe fields you need, never the body.",
        "If this call is safe, add `pii-log-ok: <reason>` on its first line or final chain link,",
        "or on a `//` line right above either. A middle-link marker does not cover later links.",
        "The reason is required. For the name rule the marker covers only `address` and `phone`.",
        "See guardrails/privacy.md.",
    ]
    return message


def _evaluate(data):
    try:
        tool, tool_input = data["tool_name"], data["tool_input"]
        file_path = tool_input["file_path"]
        if tool not in ("Write", "Edit") or not file_path.lower().endswith(EXTENSIONS):
            return 0, []
        edit = tool == "Edit"
        text = tool_input.get("new_string" if edit else "content")
    except (KeyError, TypeError, AttributeError):
        return 0, []
    if not isinstance(text, str) or not (text or edit):
        return 0, []

    new = target = _Source(text.replace("\r\n", "\n"))
    spans = None
    if edit:
        built = _guarded(None, _apply_edit, tool_input, file_path, data.get("cwd"), new.text)
        if built:
            target, spans = _Source(built[0]), built[1]

    cs = file_path.lower().endswith(".cs")
    blocked, bare = _guarded(([], []), _name_rule, new, target, spans, cs)
    hits = _guarded([], find_payload_hits, target.text, file_path, spans, target)

    message = _name_message(file_path, target, blocked, bare) if blocked else []
    if hits:
        message += ([""] if message else []) + _payload_message(file_path, hits)
    return (2 if message else 0), message


def evaluate(data):
    """Takes the parsed hook input. Returns (exit code, message lines)."""
    return _guarded((0, []), _evaluate, data)


def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig", "replace"))
    except Exception:
        return 0
    code, message = evaluate(data)
    if message:
        try:
            # Windows would otherwise fail on the red dot.
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass
        try:
            sys.stderr.write("\n".join(message) + "\n")
        except (OSError, ValueError):
            pass
    return code


if __name__ == "__main__":
    sys.exit(main())
