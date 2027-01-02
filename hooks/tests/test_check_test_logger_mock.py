"""Independent cases for the template's mocked-logger check."""

import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import runpy
import unittest

HOOKS = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
run_check = runpy.run_path(os.path.join(HOOKS, "check-write-edit.py"))["run_check"]


def run_hook(content, path="C:/sample/Lib.Tests/LoggerTests.cs", tool="Write"):
    field = "content" if tool == "Write" else "new_string"
    payload = json.dumps({"tool_name": tool, "tool_input": {"file_path": path, field: content}})
    return run_check(os.path.join(HOOKS, "check-test-logger-mock.py"), payload.encode())[0]


class LoggerMockTests(unittest.TestCase):
    def test_mock_forms_and_qualified_names_block(self):
        for text in ("new Mock<ILogger<Foo>>();", "Mock.Of<ILogger<Foo>>();",
                     "Substitute.For<ILogger<Foo>>();",
                     "new Mock<Microsoft.Extensions.Logging.ILogger<Foo>>();",
                     "Mock.Of<Microsoft.Extensions.Logging.ILogger<Foo>>();",
                     "Substitute.For<Microsoft.Extensions.Logging.ILogger<Foo>>();"):
            with self.subTest(text=text):
                self.assertEqual(run_hook(text), 2)
        self.assertEqual(run_hook("new Mock<ILogger<Foo>>();", "C:/sample/Lib.Tests/LoggerTests.CS"), 2)

    def test_safe_loggers_and_comment_only_code_pass(self):
        mock = "new Mock<ILogger<Foo>>();"
        for text in ("NullLogger<Foo>.Instance;", "new Mock<ILoggerFactory>();",
                     "// " + mock, "/* " + mock + " */", " * " + mock):
            with self.subTest(text=text):
                self.assertEqual(run_hook(text), 0)

    def test_real_code_beside_comments_or_literals_blocks(self):
        mock = "new Mock<ILogger<Foo>>();"
        for text in ("/* note */ " + mock, " * end */ " + mock,
                     'var marker = "/*"; ' + mock, mock + " // reason"):
            with self.subTest(text=text):
                self.assertEqual(run_hook(text), 2)

    def test_scope_and_edit_input(self):
        mock = "new Mock<ILogger<Foo>>();"
        self.assertEqual(run_hook(mock, "C:/sample/Lib/Logger.cs"), 0)
        self.assertEqual(run_hook(mock, tool="Edit"), 2)


if __name__ == "__main__":
    unittest.main()
