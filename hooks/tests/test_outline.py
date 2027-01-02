"""Tests for scripts/outline.py: the outline of a .py, .ps1 or .md file and --show for one part, with made-up files.
Run from the RS.AI folder: python hooks/tests/run_parallel.py
"""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "tests"))
from git_fixture import load, remove_tree  # noqa: E402

outline = load("outline_under_test", ROOT / "scripts" / "outline.py")

PY = '''"""A module docstring."""
import os

# The comment above the function.
@decorator
def outer(arg):
    """Docstring."""
    def inner():
        pass
    return inner


class Thing:
    # The comment above the method.
    def method(self):
        pass

    def run(self):
        pass


class Other:
    def method(self):
        pass

    def run(self):
        pass


def run():
    pass
'''

BROKEN_PY = 'def broken(:\n    pass\n'

MD_NESTED = '''# Title

Intro text.

## First part

Some text.

````markdown
```bash
# inner
```
````

### Deeper

More text.

## Second part

End text.
'''

PS1 = '''# The comment above the function.
function Get-Thing {
    param($Name)
    if ($Name) {
        Write-Output $Name
    }
}

function Set-Thing {
    Write-Output "set"
}
'''

PS1_ONE_LINE = '''function Say { Write-Output "hi" }
function Stop-Thing {
    Write-Output "stop"
}
'''

PS1_TRAILING_COMMENT = '''function Get-A {
    Write-Output "a"
} # trailing comment
function Get-B {
    Write-Output "b"
}
'''

PS1_COMMENT_BRACE = '''function Get-A {
    # a stray { in a comment
    Write-Output "a" }

$after = 1

function Get-B {
    Write-Output "b"
}
'''

PS1_NESTED = '''function Outer {
    function Inner {
        Write-Output "inner"
    }
    Write-Output "outer"
}
'''

PS1_STRING_BRACE = '''function Get-A {
    Write-Output "}"
    Write-Output "a"
}
'''

PS1_HASH_IN_STRING = '''function Get-A {
    if ($x) { Write-Output "a # b" }
    Write-Output "c" }

function Get-B {
    Write-Output "b"
}
'''

PS1_BLOCK_COMMENT = '''function Get-A {
    <# note #> if ($x) {
        Write-Output "a"
    }
}
'''

PS1_COUNT_NEVER_CLOSES = '''function Get-A {
    $h = @{
        a = 1
} # the hash closes here, the function never does
$after = 1
function Get-B {
    Write-Output "b"
}
'''

PS1_FALLBACK_BOUND = '''function Get-A {
    $h = @{
        a = 1
    }
function Get-B {
    Write-Output "b"
}
'''

PS1_HERE_STRING_BRACE = '''function Get-A {
    $here = @"
}
"@
    Write-Output "a"
}

function Get-B {
    Write-Output "b"
}
'''

PS1_FALLBACK_HERE_STRING = '''function Get-A {
    $h = @{
        a = 1
    $here = @"
}
"@
$after = 1
function Get-B {
    Write-Output "b"
}
'''

PS1_FALLBACK_BLOCK_COMMENT = '''function Get-A {
    $h = @{
        a = 1
<#
}
#>
$after = 1
function Get-B {
    Write-Output "b"
}
'''

PS1_BLOCK_COMMENT_FUNCTION = '''<#
function Fake {
#>
$after = 1
function Real {
    Write-Output "r"
}
'''

PS1_HERE_STRING_FUNCTION = '''$here = @'
function Fake {
'@
function Real {
    Write-Output "r"
}
'''

PS1_COMMENT_BEFORE_FUNCTION = '''<# c #> function Outer {
 function Inner {
        Write-Output "inner"
 }
    Write-Output "outer"
}
'''

PS1_COMMENT_END_ON_FUNCTION_LINE = '''<#
 doc
    #> function A {
  function I {
  }
  1
}
'''

PS1_MULTI_LINE_STRINGS = '''function Get-A {
    $x = "
}
"
    $y = '
}
'
}
'''

PS1_SUBEXPRESSION_STRING = '''function Get-A {
    $x = "a $("}" + $(1)) }"
    Write-Output $x
}
'''

PS1_ESCAPED_IN_CODE = '''function Get-A {
    Write-Output `" `}
    Write-Output "a"
}
'''

PS1_BLOCK_COMMENT_ABOVE = '''$before = 1
<#
.SYNOPSIS
Says it.
#>
function Get-A {
}
<# one line #>
function Get-B {
}
$x = 1 <# starts after code
#>
function Get-C {
}
'''

PS1_COMMENT_ENDS_LIKE_A_BLOCK = '''<# header #>
$a = 1
function A {
}
# closes with #>
function B {
}
<#
Reads a <# block
#>
function C {
}
'''

PS1_CURLY_QUOTES = '''function Get-A {
    Write-Host “it's done }”
}
function Get-B {
}
'''

PS1_BLOCK_OPENER_IN_HERE_STRING = '''$x = @'
<# fake
'@
# ordinary #>
function B {
}
'''

MD = '''# Title

Intro text.

## First part

Some text.

```python
# not a heading
```

### Deeper

More text.

## Second part

End text.
'''


class OutlineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.top = Path(tempfile.mkdtemp(prefix="outline-test-"))
        cls.py = cls.top / "sample.py"
        cls.py.write_text(PY, encoding="utf-8")
        cls.broken_py = cls.top / "broken.py"
        cls.broken_py.write_text(BROKEN_PY, encoding="utf-8")
        cls.ps1 = cls.top / "sample.ps1"
        cls.ps1.write_text(PS1, encoding="utf-8")
        cls.ps1_one_line = cls.top / "one-line.ps1"
        cls.ps1_one_line.write_text(PS1_ONE_LINE, encoding="utf-8")
        cls.ps1_trailing = cls.top / "trailing.ps1"
        cls.ps1_trailing.write_text(PS1_TRAILING_COMMENT, encoding="utf-8")
        cls.ps1_comment_brace = cls.top / "comment-brace.ps1"
        cls.ps1_comment_brace.write_text(PS1_COMMENT_BRACE, encoding="utf-8")
        cls.ps1_nested = cls.top / "nested.ps1"
        cls.ps1_nested.write_text(PS1_NESTED, encoding="utf-8")
        cls.ps1_string_brace = cls.top / "string-brace.ps1"
        cls.ps1_string_brace.write_text(PS1_STRING_BRACE, encoding="utf-8")
        cls.ps1_hash_in_string = cls.top / "hash-in-string.ps1"
        cls.ps1_hash_in_string.write_text(PS1_HASH_IN_STRING, encoding="utf-8")
        cls.ps1_block_comment = cls.top / "block-comment.ps1"
        cls.ps1_block_comment.write_text(PS1_BLOCK_COMMENT, encoding="utf-8")
        cls.ps1_never_closes = cls.top / "never-closes.ps1"
        cls.ps1_never_closes.write_text(PS1_COUNT_NEVER_CLOSES, encoding="utf-8")
        cls.ps1_fallback_bound = cls.top / "fallback-bound.ps1"
        cls.ps1_fallback_bound.write_text(PS1_FALLBACK_BOUND, encoding="utf-8")
        cls.ps1_here_string_brace = cls.top / "here-string-brace.ps1"
        cls.ps1_here_string_brace.write_text(PS1_HERE_STRING_BRACE, encoding="utf-8")
        cls.ps1_fallback_here_string = cls.top / "fallback-here-string.ps1"
        cls.ps1_fallback_here_string.write_text(PS1_FALLBACK_HERE_STRING, encoding="utf-8")
        cls.ps1_fallback_block_comment = cls.top / "fallback-block-comment.ps1"
        cls.ps1_fallback_block_comment.write_text(PS1_FALLBACK_BLOCK_COMMENT, encoding="utf-8")
        cls.ps1_block_comment_function = cls.top / "block-comment-function.ps1"
        cls.ps1_block_comment_function.write_text(PS1_BLOCK_COMMENT_FUNCTION, encoding="utf-8")
        cls.ps1_here_string_function = cls.top / "here-string-function.ps1"
        cls.ps1_here_string_function.write_text(PS1_HERE_STRING_FUNCTION, encoding="utf-8")
        cls.ps1_comment_before_function = cls.top / "comment-before-function.ps1"
        cls.ps1_comment_before_function.write_text(PS1_COMMENT_BEFORE_FUNCTION, encoding="utf-8")
        cls.ps1_comment_end_on_function_line = cls.top / "comment-end-on-function-line.ps1"
        cls.ps1_comment_end_on_function_line.write_text(PS1_COMMENT_END_ON_FUNCTION_LINE, encoding="utf-8")
        cls.ps1_multi_line_strings = cls.top / "multi-line-strings.ps1"
        cls.ps1_multi_line_strings.write_text(PS1_MULTI_LINE_STRINGS, encoding="utf-8")
        cls.ps1_subexpression_string = cls.top / "subexpression-string.ps1"
        cls.ps1_subexpression_string.write_text(PS1_SUBEXPRESSION_STRING, encoding="utf-8")
        cls.ps1_escaped_in_code = cls.top / "escaped-in-code.ps1"
        cls.ps1_escaped_in_code.write_text(PS1_ESCAPED_IN_CODE, encoding="utf-8")
        cls.ps1_block_comment_above = cls.top / "block-comment-above.ps1"
        cls.ps1_block_comment_above.write_text(PS1_BLOCK_COMMENT_ABOVE, encoding="utf-8")
        cls.ps1_comment_ends_like_a_block = cls.top / "comment-ends-like-a-block.ps1"
        cls.ps1_comment_ends_like_a_block.write_text(PS1_COMMENT_ENDS_LIKE_A_BLOCK, encoding="utf-8")
        cls.ps1_curly_quotes = cls.top / "curly-quotes.ps1"
        cls.ps1_curly_quotes.write_text(PS1_CURLY_QUOTES, encoding="utf-8")
        cls.py_comment_ends_like_a_block = cls.top / "comment-ends-like-a-block.py"
        cls.py_comment_ends_like_a_block.write_text('x = """\n<# a\n"""\n# closes with #>\ndef c():\n    pass\n', encoding="utf-8")
        cls.md = cls.top / "sample.md"
        cls.md.write_text(MD, encoding="utf-8")
        cls.md_nested = cls.top / "nested.md"
        cls.md_nested.write_text(MD_NESTED, encoding="utf-8")
        cls.txt = cls.top / "sample.txt"
        cls.txt.write_text("plain\n", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        remove_tree(cls.top)

    def run_outline(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = outline.main(["outline.py", *map(str, args)])
        return code, out.getvalue()

    def test_py_lists_functions_classes_and_methods_with_their_lines(self):
        code, out = self.run_outline(self.py)
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertIn("4-10 def outer", lines)  # the comment above counts as the first line
        self.assertIn("8-9 def outer.inner", lines)
        self.assertIn("13-19 class Thing", lines)
        self.assertIn("14-16 def Thing.method", lines)
        self.assertIn("18-19 def Thing.run", lines)
        self.assertIn("22-27 class Other", lines)
        self.assertIn("23-24 def Other.method", lines)
        self.assertIn("26-27 def Other.run", lines)
        self.assertIn("30-31 def run", lines)

    def test_a_word_keeps_only_the_names_that_hold_it(self):
        code, out = self.run_outline(self.py, "run")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["18-19 def Thing.run", "26-27 def Other.run", "30-31 def run"])
        code, out = self.run_outline(self.py, "THING")
        self.assertEqual(len(out.splitlines()), 3)  # case does not matter

    def test_show_prints_the_part_with_line_numbers_decorators_and_comments(self):
        code, out = self.run_outline(self.py, "--show", "outer")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0], "4: # The comment above the function.")
        self.assertEqual(lines[1], "5: @decorator")
        self.assertEqual(lines[2], "6: def outer(arg):")
        self.assertEqual(lines[-1], "10:     return inner")

    def test_show_a_method_by_its_qualified_name(self):
        code, out = self.run_outline(self.py, "--show", "Thing.method")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[0], "14:     # The comment above the method.")
        self.assertIn("15:     def method(self):", out)

    def test_show_an_exact_full_name_match_wins_over_last_part_matches(self):
        code, out = self.run_outline(self.py, "--show", "run")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[0], "30: def run():")
        self.assertEqual(out.splitlines()[-1], "31:     pass")

    def test_show_a_name_with_several_matches_lists_them_and_exits_2(self):
        code, out = self.run_outline(self.py, "--show", "method")  # in two classes, not top-level
        self.assertEqual(code, 2)
        self.assertIn("14-16 def Thing.method", out)
        self.assertIn("23-24 def Other.method", out)

    def test_show_a_name_with_no_match_exits_2(self):
        code, out = self.run_outline(self.py, "--show", "nosuch")
        self.assertEqual(code, 2)
        self.assertIn("no part named nosuch", out)

    def test_a_word_with_no_match_exits_2(self):
        code, out = self.run_outline(self.py, "zzzz")
        self.assertEqual(code, 2)
        self.assertIn("no part of", out)

    def test_an_unknown_option_exits_2(self):
        code, out = self.run_outline(self.py, "--shwo", "top")
        self.assertEqual(code, 2)
        self.assertIn("unknown option --shwo", out)

    def test_a_file_with_a_syntax_error_exits_2_with_one_line(self):
        code, out = self.run_outline(self.broken_py)
        self.assertEqual(code, 2)
        self.assertIn("broken.py:1:", out)
        self.assertEqual(len(out.splitlines()), 1)

    def test_ps1_lists_its_functions(self):
        code, out = self.run_outline(self.ps1)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-7 function Get-Thing", "9-11 function Set-Thing"])

    def test_ps1_show_prints_the_function(self):
        code, out = self.run_outline(self.ps1, "--show", "get-thing")  # PowerShell names are not case-sensitive
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[0], "1: # The comment above the function.")
        self.assertIn("2: function Get-Thing {", out)
        self.assertEqual(out.splitlines()[-1], "7: }")

    def test_ps1_a_one_line_function_ends_on_its_own_line(self):
        code, out = self.run_outline(self.ps1_one_line)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-1 function Say", "2-4 function Stop-Thing"])

    def test_ps1_a_closing_brace_with_a_trailing_comment_closes_the_function(self):
        code, out = self.run_outline(self.ps1_trailing)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-3 function Get-A", "4-6 function Get-B"])

    def test_ps1_the_count_ignores_braces_in_comments(self):
        code, out = self.run_outline(self.ps1_comment_brace)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-3 function Get-A", "7-9 function Get-B"])

    def test_ps1_a_nested_function_does_not_cut_its_outer(self):
        code, out = self.run_outline(self.ps1_nested)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-6 function Outer", "2-4 function Inner"])
        code, out = self.run_outline(self.ps1_nested, "--show", "Outer")
        self.assertEqual(code, 0)
        self.assertEqual(len(out.splitlines()), 6)
        self.assertEqual(out.splitlines()[-1], "6: }")

    def test_ps1_a_brace_in_a_string_does_not_end_the_function(self):
        code, out = self.run_outline(self.ps1_string_brace)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-4 function Get-A"])
        code, out = self.run_outline(self.ps1_string_brace, "--show", "Get-A")
        self.assertEqual(out.splitlines()[-1], "4: }")

    def test_ps1_a_hash_in_a_string_hides_no_braces(self):
        code, out = self.run_outline(self.ps1_hash_in_string)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-3 function Get-A", "5-7 function Get-B"])

    def test_ps1_a_block_comment_hides_no_braces(self):
        code, out = self.run_outline(self.ps1_block_comment)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-5 function Get-A"])

    def test_ps1_the_fallback_ends_the_part_when_the_count_never_closes(self):
        # an unclosed `{` in the code: the count never reaches 0, so the first `}` line at the function's
        # indent ends the part, also when that line carries a trailing comment (startswith, not ==)
        code, out = self.run_outline(self.ps1_never_closes)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-4 function Get-A", "6-8 function Get-B"])

    def test_ps1_the_fallback_stops_at_the_next_function(self):
        # no `}` line before the next function: the part ends at the bound, not at a later `}` line
        code, out = self.run_outline(self.ps1_fallback_bound)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-4 function Get-A", "5-7 function Get-B"])

    def test_ps1_a_brace_in_a_here_string_does_not_end_the_function(self):
        code, out = self.run_outline(self.ps1_here_string_brace)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-6 function Get-A", "8-10 function Get-B"])

    def test_ps1_the_fallback_ignores_a_brace_in_a_here_string(self):
        # the count never closes (an unclosed `{`), and the only `}` line at the function's indent sits inside a
        # here-string body: it must not end the part, so the part runs to the next function
        code, out = self.run_outline(self.ps1_fallback_here_string)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-7 function Get-A", "8-10 function Get-B"])

    def test_ps1_the_fallback_ignores_a_brace_in_a_block_comment(self):
        # same, with the `}` line inside a <# #> block comment
        code, out = self.run_outline(self.ps1_fallback_block_comment)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-7 function Get-A", "8-10 function Get-B"])

    def test_ps1_a_function_inside_a_block_comment_is_no_part(self):
        code, out = self.run_outline(self.ps1_block_comment_function)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["5-7 function Real"])

    def test_ps1_a_function_inside_a_here_string_is_no_part(self):
        code, out = self.run_outline(self.ps1_here_string_function)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["4-6 function Real"])

    def test_ps1_a_comment_before_function_on_its_line_adds_no_indent(self):
        code, out = self.run_outline(self.ps1_comment_before_function)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-6 function Outer", "2-4 function Inner"])

    def test_ps1_the_count_does_not_stop_at_a_function_that_seems_less_indented(self):
        # the outer `function` line starts with the end of a comment, so it looks deeper than the nested one
        code, out = self.run_outline(self.ps1_comment_end_on_function_line)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["3-7 function A", "4-5 function I"])

    def test_ps1_a_brace_in_a_string_over_several_lines_does_not_end_the_function(self):
        code, out = self.run_outline(self.ps1_multi_line_strings)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-8 function Get-A"])

    def test_ps1_a_brace_in_a_string_inside_a_subexpression_does_not_end_the_function(self):
        code, out = self.run_outline(self.ps1_subexpression_string)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-4 function Get-A"])

    def test_ps1_an_escaped_quote_or_brace_in_code_counts_for_nothing(self):
        code, out = self.run_outline(self.ps1_escaped_in_code)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-4 function Get-A"])

    def test_ps1_a_block_comment_above_a_function_is_part_of_it(self):
        code, out = self.run_outline(self.ps1_block_comment_above)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["2-7 function Get-A", "8-10 function Get-B", "13-14 function Get-C"])

    def test_ps1_a_comment_that_ends_like_a_block_reaches_no_earlier_block(self):
        code, out = self.run_outline(self.ps1_comment_ends_like_a_block)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["3-4 function A", "5-7 function B", "8-12 function C"])
        code, out = self.run_outline(self.py_comment_ends_like_a_block)
        self.assertEqual(out.splitlines(), ["4-6 def c"])

    def test_ps1_curly_quotes_are_quotes(self):
        code, out = self.run_outline(self.ps1_curly_quotes)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-3 function Get-A", "4-5 function Get-B"])

    def test_ps1_a_block_opener_in_a_here_string_opens_no_comment_block(self):
        path = self.top / "opener-in-here-string.ps1"
        path.write_text(PS1_BLOCK_OPENER_IN_HERE_STRING, encoding="utf-8")
        code, out = self.run_outline(path)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["4-6 function B"])

    def test_ps1_a_line_comment_that_starts_like_a_block_end_is_part_of_the_function(self):
        path = self.top / "stray-block-end.ps1"
        path.write_text("$x = 1\n#> ordinary\nfunction A {\n}\n<#\n#> $y = 2\nfunction B {\n}\n", encoding="utf-8")
        code, out = self.run_outline(path)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["2-4 function A", "7-8 function B"])

    def test_md_a_hash_at_the_end_of_a_word_stays_in_the_heading(self):
        path = self.top / "hash.md"
        path.write_text("# C#\n\n## Closed ##\n", encoding="utf-8")
        code, out = self.run_outline(path)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1-3 # C#", "3-3 ## Closed"])

    def test_md_lists_headings_and_a_hash_in_a_code_block_is_no_heading(self):
        code, out = self.run_outline(self.md)
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertIn("1-19 # Title", lines)  # no second level-1 heading: runs to the end
        self.assertIn("5-16 ## First part", lines)  # runs to the next heading of the same level
        self.assertIn("13-16 ### Deeper", lines)
        self.assertIn("17-19 ## Second part", lines)
        self.assertNotIn("not a heading", out)

    def test_md_a_nested_code_block_does_not_close_the_outer_one(self):
        code, out = self.run_outline(self.md_nested)
        self.assertEqual(code, 0)
        self.assertNotIn("inner", out)  # the `# inner` inside the nested block is no heading
        lines = out.splitlines()
        self.assertIn("1-21 # Title", lines)
        self.assertIn("5-18 ## First part", lines)

    def test_md_show_prints_the_section(self):
        code, out = self.run_outline(self.md, "--show", "First part")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0], "5: ## First part")
        self.assertEqual(lines[-1], "16: ")
        self.assertIn("9: ```python", out)
        self.assertIn("10: # not a heading", out)  # the code block is part of the section

    def test_another_file_type_says_so_and_exits_2(self):
        code, out = self.run_outline(self.txt)
        self.assertEqual(code, 2)
        self.assertIn("no outline for .txt files", out)
        code, out = self.run_outline(self.txt, "--show", "x")
        self.assertEqual(code, 2)

    def test_a_missing_file_exits_2(self):
        code, out = self.run_outline(self.top / "gone.py")
        self.assertEqual(code, 2)
        self.assertIn("is no file", out)

    def test_no_arguments_exits_2(self):
        code, out = self.run_outline()
        self.assertEqual(code, 2)

    def test_the_outline_of_autopilot_body_py_stays_within_20000_bytes(self):
        target = ROOT / "scripts" / "autopilot" / "autopilot_body.py"
        if not target.is_file():
            self.skipTest("autopilot_body.py is not here")
        code, out = self.run_outline(target)
        self.assertEqual(code, 0)
        self.assertLessEqual(len(out.encode("utf-8")), 20000)


if __name__ == "__main__":
    unittest.main()
