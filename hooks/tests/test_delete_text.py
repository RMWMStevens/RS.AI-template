"""No delete command in test text works when it is copied into a shell.

It reads every string in the files of the test folders (the runner's list) and fails on a word that deletes without the mark
`DELETE-` (own_home.py), and on a delete text that names a full path. It also fails a test file whose first import is not
`own_home`. The delete words come from hooks/check-deletes.py. It runs no text it reads.
"""
import own_home  # noqa: F401  (first: the empty home of this run)

import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
import unittest

from own_home import unmarked
from run_parallel import FOLDERS, ROOT

_spec = importlib.util.spec_from_file_location("check_deletes", ROOT / "hooks" / "check-deletes.py")
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

# `format` alone is a common word: it counts only before a drive letter, below
NAMES = "|".join(sorted(map(re.escape, (check.DELETES | check.WIPES) - {"format"}), key=len, reverse=True))
# The patterns carry the mark too, or this file would fail its own check
DELETE = re.compile(
    rf"(?<![\w.-])(?<!git )(?<!docker )(?<!claude )(?:{NAMES}|" + unmarked(
        r"DELETE-mkfs(?:\.\w+)?)(?![\w-])|"
        r"(?<![\w-])-DELETE-delete\b|::DELETE-delete\b|\.DELETE-delete\(|"
        r"\bgit\b[^\n;|&]*?\bDELETE-clean\b[^\n;|&]*?\s(?:-[a-z]*f|--force)|"
        r"\brsync\b[^\n;|&]*?\s--(?:DELETE-del|DELETE-remove-source)|"
        r"\brobocopy\b[^\n;|&]*?\s//?(?:DELETE-mir|DELETE-purge|DELETE-mov|DELETE-move)\b|"
        r"\b(?:vssadmin|wbadmin)\b[^\n;|&]*?\bDELETE-delete\b|\bwmic\b[^\n;|&]*?\bshadowcopy\b[^\n;|&]*?\bDELETE-delete\b|"
        r"\bformat\s+[a-z]:"), re.I)
MARKED = re.compile(own_home.MARK + r"[\w.-]+")
# Where a program lies, the sink of output, and two switches of cmd written together: none is what a delete takes
NO_TARGET = re.compile(r"(?:/usr)?/s?bin/|/dev/null|(?<![\w/])/s/q(?![\w/])")
FULL_PATH = re.compile(r"(?<![\w.~$}/\\:*?\]-])//?(?:(?:home|root|etc|usr|var|tmp|opt|mnt|srv|boot|lib|dev|Users|Windows)(?![\w-])|[\w.-]+/)|"
                       r"(?<![a-z])[a-z]:[\\/]|(?<![\w\\])\\\\[\w.-]+\\", re.I)
TOP_OF_DRIVE = re.compile(r"(?<![^\s=(])[\"']?/\*?(?=[\s\"';)]|$)")
# The tests that check that a delete of the top of the drive is blocked
TOP_ALLOWED = ("hooks/tests/test_check_deletes.py", "hooks/tests/test_check_destructive_git.py",
               "scripts/autopilot/tests/test_guard_forms.py")


def first_delete(text):
    """The first match of a word that deletes in `text`, or None. One word alone deletes nothing."""
    if re.fullmatch(r"[\w.:-]*", text):
        return None
    return DELETE.search(text) or check.IN_SCRIPT.search(text)


def text_problems(text, name):
    """What is wrong with one string of the file `name`."""
    if found := first_delete(MARKED.sub("_", text)):
        word = found.group().strip(" '\";&|(")
        yield (f"`{word}` has no mark, so a copy of this text deletes. Put `{own_home.MARK}` before the word that deletes, and "
               "pass the text through `own_home.unmarked` on its way to the code under test")
    plain = unmarked(text)
    if first_delete(plain):
        plain = NO_TARGET.sub(" ", plain)
        if FULL_PATH.search(plain) or name not in TOP_ALLOWED and TOP_OF_DRIVE.search(plain):
            yield "a delete text names a full path. Use `~`, `$HOME` or a folder that the test makes itself"


def strings(tree):
    """(line, text) of every string. The parts of an f-string are one text, with `{}` for each value."""
    joined = set()
    for node in ast.walk(tree):  # an f-string comes before its parts
        if isinstance(node, ast.JoinedStr):
            joined.update(map(id, node.values))
            yield node.lineno, "".join(str(v.value) if isinstance(v, ast.Constant) else "{}" for v in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)) and id(node) not in joined:
            value = node.value
            yield node.lineno, value if isinstance(value, str) else value.decode("utf-8", "replace")


def imports_own_home_first(tree):
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module != "__future__":
            return node.module == "own_home"
        if isinstance(node, ast.Import):
            return node.names[0].name == "own_home"
    return False


def problems(name, source):
    """Each problem of the file `name` (its path from the RS.AI folder) as `name:line: what, and the fix`."""
    if not name.endswith(".py"):  # a fixture: each line is a text
        return [f"{name}:{line}: {why}" for line, text in enumerate(source.splitlines(), 1) for why in text_problems(text, name)]
    tree = ast.parse(source, name)
    found = [f"{name}:{line}: {why}" for line, text in strings(tree) for why in text_problems(text, name)]
    if name.rpartition("/")[2].startswith("test") and not imports_own_home_first(tree):
        found.append(f"{name}:1: the first import is not `own_home`, so this test runs on the real home folder. Add "
                     "`import own_home  # noqa: F401` above the other imports")
    return found


class TestFilesTests(unittest.TestCase):
    def test_no_test_file_holds_a_delete_that_works(self):
        found = []
        for folder in FOLDERS:
            for path in sorted(folder.rglob("*")):
                if path.is_file() and "__pycache__" not in path.parts:
                    found += problems(path.relative_to(ROOT).as_posix(), path.read_text(encoding="utf-8-sig"))
        self.assertFalse(found, "\n" + "\n".join(found))


class OwnHomeTests(unittest.TestCase):
    def test_a_started_process_has_the_empty_home_and_no_other_config_folder(self):
        code = ("import json, os; print(json.dumps([os.path.expanduser('~'), "
                "[k for k in ('CLAUDE_CONFIG_DIR', 'VIBE_HOME') if k in os.environ]]))")
        out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), [own_home.HOME, []])
        with open(os.path.join(own_home.HOME, ".rs-ai", "unattended.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"answer": "own-pc"})


class CheckTests(unittest.TestCase):
    def found(self, code, name="hooks/tests/test_x.py"):
        return problems(name, "import own_home\n" + code)

    def test_finds_each_kind_of_delete_without_its_mark(self):
        for text in ("DELETE-rm -rf ~/x", "DELETE-rm ", "sudo DELETE-rm x", "bash -c 'DELETE-rm -rf build'", "ls | xargs DELETE-rm",
                     "DELETE-Remove-Item -Recurse ~", "cmd /c \"DELETE-rd /s /q x\"", "DELETE-rmdir x", "DELETE-shred x",
                     "find . -DELETE-delete", "git DELETE-clean -fdx", "git -C x DELETE-clean --force", "rsync -a --DELETE-delete a/ b/",
                     "robocopy a b //DELETE-MIR", "DELETE-mkfs.ext4 x", "DELETE-diskpart /s x", "DELETE-Format-Volume -DriveLetter D",
                     "DELETE-format d: /q", "vssadmin DELETE-delete shadows", "[IO.Directory]::DELETE-Delete('x')",
                     "python -c \"import shutil; shutil.DELETE-rmtree('x')\"", "python -c \"import os; os.DELETE-remove('x')\"",
                     "node -e \"require('fs').DELETE-rmSync('x')\""):
            with self.subTest(text):
                self.assertTrue(self.found(f"X = {unmarked(text)!r}\n"))
                self.assertEqual(self.found(f"X = {text!r}\n"), [])

    def test_finds_a_delete_in_an_f_string_bytes_and_at_the_top_of_a_file(self):
        for code in ('def f(x):\n    return f"DELETE-rm -rf {x}/y"\n', 'X = b"DELETE-rm -rf y"\n', '"""Run DELETE-rm -rf y."""\n'):
            with self.subTest(code):
                self.assertTrue(problems("hooks/tests/x.py", unmarked(code)))
                self.assertEqual(problems("hooks/tests/x.py", code), [])

    def test_passes_what_only_looks_like_a_delete(self):
        for text in ("git rm old.txt", "git rm --force x", "docker rm web", "claude rm abc123", "rm", "-delete", "git clean -nd",
                     "git branch -D x", "gh pr merge --delete-branch", "dotnet format", "the 3rd model", "an undeleted file"):
            with self.subTest(text):
                self.assertEqual(self.found(f"X = {text!r}\n"), [])

    def test_names_the_file_the_line_and_the_fix(self):
        found = self.found("\nX = " + repr(unmarked("DELETE-rm -rf y")) + "\n")
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].startswith("hooks/tests/test_x.py:3: "), found[0])
        self.assertIn(own_home.MARK, found[0])

    def test_refuses_a_full_path_in_a_delete_text(self):
        for path in ("/home/name", "/c/Users/name", "/etc", "C:/Users/name", "D:\\data", "/media/usb", "/data/photos",
                     "/run/user/1000", "/workspace/x", "/sys/x", "/Volumes/x", "//nas/share", "\\\\nas\\share"):
            with self.subTest(path):
                self.assertTrue(self.found(f"X = {'DELETE-rm -rf ' + path!r}\n"))
        for text in ("DELETE-rm -rf ~/x $HOME/y", "DELETE-rm -rf {home}/Documents", "cmd /c \"DELETE-rd /s /q x\"",
                     "DELETE-rm -rf build/tmp/x"):
            with self.subTest(text):
                self.assertEqual(self.found(f"X = {text!r}\n"), [])
        for text in ("/usr/bin/DELETE-rm -rf build", "DELETE-rm -f x 2>/dev/null"):
            with self.subTest(text):
                self.assertEqual(self.found(f"X = {text!r}\n"), [])
        self.assertEqual(self.found("X = 'C:/x/notes'\n"), [])  # no delete: a path is fine

    def test_the_top_of_the_drive_only_in_the_guard_tests(self):
        code = f"X = {'DELETE-rm -rf ' + '/'!r}\nY = {'DELETE-rm -rf ' + '/*'!r}\n"
        self.assertEqual(len(self.found(code)), 2)
        self.assertEqual(self.found(code, TOP_ALLOWED[0]), [])

    def test_refuses_a_test_file_that_does_not_import_own_home_first(self):
        for code in ("import os\nimport own_home\n", "x = 1\n"):
            with self.subTest(code):
                self.assertIn("own_home", problems("hooks/tests/test_x.py", code)[0])
        for code in ("from __future__ import annotations\nfrom own_home import unmarked\n", '"""Doc."""\nimport own_home\n'):
            with self.subTest(code):
                self.assertEqual(problems("hooks/tests/test_x.py", code), [])


if __name__ == "__main__":
    unittest.main()
