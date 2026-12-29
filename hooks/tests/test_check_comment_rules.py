"""Tests for hooks/check-comment-rules.py: the script runs as a hook, only exit codes count."""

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


if __name__ == "__main__":
    unittest.main()
