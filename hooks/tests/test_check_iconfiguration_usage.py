"""
Tests for check-iconfiguration-usage.py.

Run from the RS.AI folder:  python hooks/tests/run_parallel.py
"""

import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import runpy
import time
import unittest

HOOKS = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
run_check = runpy.run_path(os.path.join(HOOKS, "check-write-edit.py"))["run_check"]
BLOCK, PASS = 2, 0


def run_hook(content, file_path="C:/Projects/MyApp/src/Lib/Foo.cs"):
    payload = json.dumps({"tool_name": "Write", "tool_input": {"file_path": file_path, "content": content}})
    code, _, err = run_check(os.path.join(HOOKS, "check-iconfiguration-usage.py"), payload.encode())
    return code, err.decode("utf-8")


class IConfigurationUsage(unittest.TestCase):
    def assert_code(self, expected, *contents):
        for content in contents:
            with self.subTest(content):
                self.assertEqual(run_hook(content)[0], expected)

    def test_a_raw_configuration_blocks_and_names_its_line(self):
        code, message = run_hook("/* a\n b */\nclass Foo(IConfiguration c) { } // why\n")
        self.assertEqual(code, BLOCK)
        self.assertIn("  Line 3: class Foo(IConfiguration c) { } // why", message)

    def test_an_options_binding_file_or_call_passes(self):
        self.assertEqual(run_hook("void Add(IConfiguration c) { }", "C:/Projects/MyApp/src/App/Program.cs")[0], PASS)
        self.assert_code(PASS, "void Add(IConfiguration c) => s.Configure<Foo>(c.GetSection(\"Foo\"));")

    def test_a_name_in_a_comment_passes(self):
        self.assert_code(PASS,
                         "var x = 1; // was IConfiguration",
                         "/// <summary>No IConfiguration here.</summary>",
                         "/*\n  IConfiguration is read elsewhere\n*/\nclass Foo { }",
                         " * the end of a block comment names IConfiguration */\nclass Foo { }",
                         "var x = 1; /* IConfiguration */")

    def test_an_options_call_that_only_a_comment_names_does_not_let_the_class_pass(self):
        self.assert_code(BLOCK,
                         "// .Configure<Foo> is elsewhere\nclass Foo(IConfiguration c) { }",
                         "/* see .GetSection( */ class Foo(IConfiguration c) { }")

    def test_comment_marks_inside_a_string_hide_no_code(self):
        self.assert_code(BLOCK,
                         'var u = "https://example.com"; IConfiguration c;',
                         'var u = @"C:\\"; IConfiguration c; // "',
                         'var u = """\n/* "\n"""; IConfiguration c;',
                         "var q = '\"'; IConfiguration c; // \"",
                         'var g = "/*"; IConfiguration c;',
                         'var u = $"{Join("/api/*", x)}";\nclass Foo(IConfiguration c) { }',
                         'var u = $@"{Join("/api/*", x)}";\nclass Foo(IConfiguration c) { }\n/* later */',
                         'var u = @$"{{{Join("/api/*", x)}";\nclass Foo(IConfiguration c) { }\n/* later */',
                         'var u = $"{s.Trim(\'"\')}/*";\nclass Foo(IConfiguration c) { }\n/* later */',
                         'var u = $"{Join(@"C:\\", "/*")}";\nclass Foo(IConfiguration c) { }\n/* later */',
                         'var u = $"{(ok ? "https://a" : "b")}"; IConfiguration c;',
                         'var u = $"{Join("/api/{id}/*", x)}";\nclass Foo(IConfiguration c) { }\n/* later */',
                         'var u = $"{{" + x + "}}/*"; IConfiguration c; /* later */',
                         'var u = $"""\n    /api/*\n    """;\nclass Foo(IConfiguration c) { }\n/* later */',
                         'var u = $$"""\n    http://a""" + Get<IConfiguration>();')

    def test_an_open_mark_with_no_end_hides_no_code(self):
        self.assert_code(BLOCK,
                         "#region routes /api/*\nclass Foo(IConfiguration c) { }",
                         "#region routes /api/*\nvar x = 1; /* why */\nclass Foo(IConfiguration c) { }",
                         'x/*.json\n""";\nclass Foo(IConfiguration c) { }')

    def test_a_long_run_of_quotes_is_read_fast(self):
        started = time.monotonic()
        self.assert_code(BLOCK, "IConfiguration c;" + '"' * 20_000)
        self.assertLess(time.monotonic() - started, 5)

    def test_code_after_a_block_comment_on_the_same_line_still_blocks(self):
        self.assert_code(BLOCK, "/* the settings */ IConfiguration c;", " * the end */ IConfiguration c;")


if __name__ == "__main__":
    unittest.main()
