"""The C# of a line without its comments, for the hooks that look for words in C# code."""
import re

# A string or char is kept as a whole (group 1), so a `//` or `/*` inside it starts no comment
STRING_OR_COMMENT = re.compile(
    r'(@\$?"(?:""|[^"])*"|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')|(?<![^\s;{}(),])(?://.*|/\*.*?(?:\*/|$))')


def code_of(line: str) -> str:
    """The C# of one line without its comments. A line that starts with `*` is inside a `/* */` up to its `*/`."""
    code = line.lstrip()
    if code.startswith('*'):
        code = code.partition('*/')[2]
    return STRING_OR_COMMENT.sub(lambda m: m.group(1) or ' ', code)
