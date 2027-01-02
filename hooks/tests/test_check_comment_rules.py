"""Tests for hooks/check-comment-rules.py: the script runs as a hook, only exit codes count."""

import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOOK = HERE.parent / "check-comment-rules.py"

BLOCKED = (
    "// Same as acme/shop#4.",
    "// Fixes #8 for empty carts.",
    "/* Closes issue #2 */",
    "// See https://github.com/acme/shop/issues/15",
    "    * From PR 31.",
    "// For #456.",
    "var x = 1; // pull request 9",
    "// Changed to a list for speed.",
    "// The total was previously rounded.",
    "// var total = Sum(items);",
    "// }",
    "// The plan is in notes/20250315-cart.md",
    "// Utilise the cache.",
)

PASSING = (
    "// Step #3 of the checkout.",
    "// The border colour is #eee.",
    "// Retries 5 times.",
    "// if this is set, Foo(x) runs",
    "// while waiting; do nothing",
    "// if the cart is empty; then stop",
    "// for Foo(x) callers",
    "// The API returns local times, so convert before comparing.",
    "// Removes the entry from the cache.",
    "// See issue 12.",
    "// i++;",
    'var link = "https://host/page#1234";',
    "DoWork();// PR 4",
)


class CommentRulesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Next to this file: the hook skips the temp folder.
        cls.repo = Path(tempfile.mkdtemp(prefix="_repo_", dir=HERE))
        cls.addClassCleanup(shutil.rmtree, cls.repo, ignore_errors=True)
        (cls.repo / ".git").mkdir()

    def folder(self):
        path = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, path, ignore_errors=True)
        return path

    def run_hook(self, path, text, tool="Write", cwd=None, temp=None):
        field = "content" if tool == "Write" else "new_string"
        data = {"tool_name": tool, "tool_input": {"file_path": str(path), field: text}}
        if cwd:
            data["cwd"] = str(cwd)
        env = dict(os.environ)
        if temp:
            env.update(TMPDIR=str(temp), TEMP=str(temp), TMP=str(temp))
        return self.run_raw(json.dumps(data).encode(), env)

    def run_raw(self, stdin, env=None):
        return subprocess.run(
            [sys.executable, str(HOOK)], input=stdin, env=env, capture_output=True, timeout=30
        ).returncode

    def check(self, text, name="Cart.cs"):
        return self.run_hook(self.repo / "src" / name, text)

    def test_blocked_comments(self):
        for text in BLOCKED:
            with self.subTest(text=text):
                self.assertEqual(self.check(text), 2)

    def test_passing_comments(self):
        for text in PASSING:
            with self.subTest(text=text):
                self.assertEqual(self.check(text), 0)

    def test_uppercase_code_extensions_are_checked(self):
        self.assertEqual(self.check("// For #456.", "Cart.CS"), 2)
        self.assertEqual(self.check("<div>{/* <Spinner /> */}</div>", "View.TSX"), 2)

    def test_colours_pass_but_other_bare_numbers_block(self):
        for text in ("// Colour #222", "// Colour #abc", "// Colour #aaaaaa", "// Colour #abcdef"):
            with self.subTest(text=text):
                self.assertEqual(self.check(text), 0)
        for text in ("// Colour #122", "// Colour #654321", "// Issue #222"):
            with self.subTest(text=text):
                self.assertEqual(self.check(text), 2)

    def test_keyword_prose_passes_but_code_shaped_text_blocks(self):
        self.assertEqual(self.check("// using a short lock for two writers (rarely)"), 0)
        self.assertEqual(self.check("// return the cached value when fresh"), 0)
        self.assertEqual(self.check("// static content for readers (images)"), 0)
        self.assertEqual(self.check("// return TotalFor(cart)"), 2)
        self.assertEqual(self.check("// using (var stream = Open(path))"), 2)
        self.assertEqual(self.check("// static void Run(string[] args)"), 2)

    def test_a_closed_block_ends_before_code_and_later_comments(self):
        self.assertEqual(self.check("/* Shows the total */ Utilise()"), 0)
        self.assertEqual(self.check("var total = 1; /* See PR 12 */"), 0)
        self.assertEqual(self.check("/* Shows the total */ var total = 1; // Utilise the cache"), 2)
        self.assertEqual(self.check("/* Shows the total */ var total = 1; /* See PR 12 */"), 2)

    def test_edit_checks_the_new_text(self):
        self.assertEqual(self.run_hook(self.repo / "a.ts", "// For #456.", tool="Edit"), 2)

    def test_commented_out_jsx(self):
        text = "<div>{/* <Spinner /> */}</div>"
        self.assertEqual(self.check(text, "View.tsx"), 2)
        self.assertEqual(self.check(text, "view.ts"), 0)
        self.assertEqual(self.check("<div>{/* <Header /><Banner /> */}</div>", "View.tsx"), 2)
        self.assertEqual(self.check("{/* Shows <Spinner /> while loading */}", "View.tsx"), 0)

    def test_open_jsx_comment(self):
        self.assertEqual(self.check("<div>{/* see PR 7", "View.jsx"), 2)

    def test_other_file_type_passes(self):
        self.assertEqual(self.check("// For #456.", "notes.md"), 0)

    def test_relative_path_uses_cwd(self):
        self.assertEqual(self.run_hook("src/a.cs", "// For #456.", cwd=self.repo), 2)

    def test_git_file_marks_a_repo(self):
        worktree = self.folder()
        (worktree / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        code = self.run_hook(worktree / "a.cs", "// For #456.", temp=self.folder())
        self.assertEqual(code, 2)

    def test_file_outside_a_repo_passes(self):
        code = self.run_hook(self.folder() / "a.cs", "// For #456.", temp=self.folder())
        self.assertEqual(code, 0)

    def test_repo_in_the_temp_folder_passes(self):
        temp = self.folder()
        (temp / "repo" / ".git").mkdir(parents=True)
        code = self.run_hook(temp / "repo" / "a.cs", "// For #456.", temp=temp)
        self.assertEqual(code, 0)

    def test_bad_input_passes(self):
        for stdin in (b"", b"not json", b"[1]", b'{"tool_name": "Write", "tool_input": 3}',
                      b'{"tool_name": "Bash", "tool_input": {"command": "ls"}}'):
            with self.subTest(stdin=stdin):
                self.assertEqual(self.run_raw(stdin), 0)


class KeptCommentsTest(unittest.TestCase):
    """A call may keep the comments of the text it replaces. The repo here is a temp folder, and the hook gets
    another folder as its temp folder, so that it still reads the repo."""

    def setUp(self):
        folders = [tempfile.TemporaryDirectory() for _ in range(2)]
        for folder in folders:
            self.addCleanup(folder.cleanup)
        self.repo, temp = (Path(folder.name) for folder in folders)
        (self.repo / ".git").mkdir()
        self.env = dict(os.environ, TMPDIR=str(temp), TEMP=str(temp), TMP=str(temp))

    def code(self, tool, tool_input):
        data = {"tool_name": tool, "tool_input": tool_input, "cwd": str(self.repo)}
        return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(data).encode(), env=self.env,
                              capture_output=True, timeout=30).returncode

    def edit(self, old, new, name="Cart.cs"):
        return self.code("Edit", {"file_path": str(self.repo / name), "old_string": old, "new_string": new})

    def write_over(self, on_disk, content, path=None):
        """Returns the exit code of a Write over a file that holds the bytes `on_disk`."""
        (self.repo / "Cart.cs").write_bytes(on_disk)
        return self.code("Write", {"file_path": path or str(self.repo / "Cart.cs"), "content": content})

    def test_edit_keeps_the_comments_of_its_old_text(self):
        old = "// See PR 12.\nint total = 0;\n"
        self.assertEqual(self.edit(old, "// See PR 12.\nint total = 1;\n"), 0)
        self.assertEqual(self.edit(old, "int total = 1; // See PR 12.\n"), 0)

    def test_edit_blocks_what_the_old_text_does_not_hold(self):
        old = "// See PR 12.\n"
        for new in (old + old, old + "// See PR 13.\n", "// Also see PR 12.\n"):
            with self.subTest(new=new):
                self.assertEqual(self.edit(old, new), 2)

    def test_edit_blocks_old_code_that_becomes_a_comment(self):
        self.assertEqual(self.edit("var total = Sum(items);\n", "// var total = Sum(items);\n"), 2)

    def test_edit_does_not_read_the_rest_of_the_file(self):
        (self.repo / "Cart.cs").write_text("// See PR 12.\nint total = 0;\n", encoding="utf-8")
        self.assertEqual(self.edit("int total = 0;\n", "// See PR 12.\nint total = 1;\n"), 2)

    def test_edit_keeps_a_jsx_comment_only_as_a_jsx_comment(self):
        jsx = "<div>{/* <Spinner /> */}</div>"
        self.assertEqual(self.edit(jsx, "<main>" + jsx + "</main>", "View.tsx"), 0)
        self.assertEqual(self.edit("// <Spinner />", jsx, "View.tsx"), 2)

    def test_write_keeps_the_comments_of_the_file(self):
        for on_disk in (b"// See PR 12.\n", b"\xef\xbb\xbf// See PR 12.\r\nint total = 0;\r\n"):
            with self.subTest(on_disk=on_disk):
                self.assertEqual(self.write_over(on_disk, "// See PR 12.\nint total = 1;\n"), 0)

    def test_write_finds_the_file_from_cwd(self):
        self.assertEqual(self.write_over(b"// See PR 12.\n", "// See PR 12.\n", path="Cart.cs"), 0)

    def test_write_blocks_one_more_copy(self):
        self.assertEqual(self.write_over(b"// See PR 12.\n", "// See PR 12.\n// See PR 12.\n"), 2)

    def test_write_over_a_file_that_is_not_utf8_blocks(self):
        self.assertEqual(self.write_over("// See PR 12.\n".encode("utf-16"), "// See PR 12.\n"), 2)


if __name__ == "__main__":
    unittest.main()
