"""
Tests for check-write-edit.py: how it runs checks, and that the real checks act the same in it.

Run from the RS.AI folder:  python hooks/tests/run_parallel.py
"""

import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

HOOKS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
RUNNER = os.path.join(HOOKS, "check-write-edit.py")
SETTINGS = os.path.join(HOOKS, "..", "settings", "settings.template.json")
MODULE = runpy.run_path(RUNNER)
GROUPS = MODULE["GROUPS"]


def python(script, *args, payload=b"{}"):
    done = subprocess.run([sys.executable, "-I", script, *args], input=payload, capture_output=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def printing(answer):
    """Returns the source of a fake check that prints this object as hook JSON."""
    return f"import json\nprint(json.dumps({answer!r}))\n"


class FakeChecks(unittest.TestCase):
    """The runner alone, copied next to small checks that have the real names."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.runner = shutil.copy(RUNNER, self.folder)
        self.names = GROUPS["write-edit"]
        for name in self.names + GROUPS["shell"]:
            self.check(name, "pass\n")

    def check(self, name, source):
        with open(os.path.join(self.folder, name), "w", encoding="utf-8") as file:
            file.write(source)

    def run_fakes(self, *sources, payload=b"{}"):
        for name, source in zip(self.names, sources):
            self.check(name, source)
        return python(self.runner, "write-edit", payload=payload)

    def test_quiet_checks_give_no_output(self):
        noisy = "import sys\nprint('only a note', file=sys.stderr)\n"
        self.assertEqual(self.run_fakes(noisy), (0, b"", b""))

    def test_a_block_wins_and_every_check_still_runs(self):
        code, out, err = self.run_fakes(
            "raise RuntimeError('broken on purpose')\n",
            "import sys\nsys.stderr.write('first block')\nsys.exit(2)\n",
            "pass\n",
            "import sys\nsys.stderr.write('second block')\nsys.exit(2)\n",
        )
        self.assertEqual((code, out), (2, b""))
        self.assertTrue(err.startswith(b"first block\nsecond block\n"), err)
        self.assertIn(self.names[0].encode(), err)
        self.assertIn(b"broken on purpose", err)

    def test_every_way_to_fail_gives_exit_1(self):
        for source, text in (
            ("raise ValueError('bad value')\n", b"bad value"),
            ("raise KeyboardInterrupt\n", b"KeyboardInterrupt"),
            ("import sys\nsys.exit('gave up')\n", b"gave up"),
            ("import sys\nsys.exit(3)\n", b"exit code 3"),
            ("def broken(:\n", b"SyntaxError"),
        ):
            with self.subTest(source):
                code, _, err = self.run_fakes(source)
                self.assertEqual(code, 1)
                self.assertIn(self.names[0].encode(), err)
                self.assertIn(text, err)

    def test_stdout_that_is_not_json_is_a_failure(self):
        code, out, err = self.run_fakes("print('x' * 2000)\n")
        self.assertEqual((code, out), (1, b""))
        self.assertIn(b"not hook JSON", err)
        self.assertIn(self.names[0].encode(), err)
        self.assertIn(b"x" * 500, err)
        self.assertNotIn(b"x" * 501, err)

    def test_one_answer_is_passed_on_in_utf8(self):
        source = "import sys\nsys.stdout.reconfigure(encoding='utf-8')\nprint('{\"systemMessage\": \"Zürich\"}')\n"
        code, out, _ = self.run_fakes(source)
        self.assertEqual(code, 0)
        self.assertIn("Zürich".encode("utf-8"), out)
        self.assertEqual(json.loads(out), {"systemMessage": "Zürich"})

    def test_contexts_of_several_answers_are_joined(self):
        def answer(context):
            return printing({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": context}})

        code, out, _ = self.run_fakes(answer("one"), answer(""), answer("two"))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["hookSpecificOutput"],
                         {"hookEventName": "PreToolUse", "additionalContext": "one\n\ntwo"})

    def test_answers_are_kept_when_another_check_blocks(self):
        code, out, _ = self.run_fakes(printing({"systemMessage": "kept"}), "raise SystemExit(2)\n")
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out), {"systemMessage": "kept"})

    def test_a_check_sees_itself_as_the_main_script(self):
        source = """
import os, sys
sys.stdin.reconfigure(encoding="utf-8")
assert __name__ == "__main__"
assert sys.modules["__main__"].__dict__ is globals()
assert os.path.isabs(__file__) and os.path.isfile(__file__)
assert sys.argv == [__file__]
assert sys.stdin.buffer.read() == '{"word": "Łódź"}'.encode("utf-8")
"""
        payload = '{"word": "Łódź"}'.encode("utf-8")
        self.assertEqual(self.run_fakes(source, source, payload=payload), (0, b"", b""))

    def test_text_survives_a_swapped_or_rewrapped_stream(self):
        code, _, err = self.run_fakes(
            "import sys\nsys.stdout = sys.stderr\nprint('swapped')\nsys.exit(2)\n",
            "import io, sys\nsys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')\n"
            "sys.stderr.write('rewrapped')\nsys.exit(2)\n",
        )
        self.assertEqual(code, 2)
        self.assertIn(b"swapped", err)
        self.assertIn(b"rewrapped", err)

    def test_an_unknown_group_is_refused(self):
        for group in ("nope", ""):
            with self.subTest(group=group):
                code, _, err = python(self.runner, group)
                self.assertEqual(code, 1)
                self.assertIn(b"unknown group", err)
                self.assertIn(b"write-edit", err)

    def test_no_group_means_write_edit(self):
        self.check(self.names[-1], "raise SystemExit(2)\n")
        self.assertEqual(python(self.runner)[0], 2)

    def test_checks_run_from_cached_bytecode_that_follows_the_source(self):
        self.assertEqual(self.run_fakes("pass\n")[0], 0)
        cached = os.listdir(os.path.join(self.folder, "__pycache__"))
        self.assertTrue(any(name.startswith(self.names[0][:-3]) for name in cached), cached)
        self.assertEqual(self.run_fakes("raise SystemExit(2)\n")[0], 2)


def write(path, content):
    return {"tool_name": "Write", "tool_input": {"file_path": path, "content": content}}


def shell(command):
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": tempfile.gettempdir()}


def samples(repo):
    """
    Returns the sample inputs of each group. `repo` is a folder with a `.git`, which the comment rules need.

    Secrets are put together here, so this file itself holds none.
    """
    secrets = [
        'var accessKey = "' + "AKIA" + 'Q7ZP4M2K9XW3B6TN";',
        'var token = "' + "ghp_" + 'a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8";',
        'var password = "' + "Xk9#mQ2$vL7pR4wZ" + '";',
        'var db = "Server=db;Database=shop;User Id=sa;' + "Password" + '=Xk9mQ2vL7pR4wZ;";',
    ]
    comments = [
        "// This used to call the old API, changed in the last refactor.\nclass A { }",
        "// var total = 1;\n// return total;\nclass A { }",
        "// The total \u2014 with tax.\nclass A { }",
        "/// <summary>Yields the total.</summary>\npublic int Total() => 1;",
        "/// <summary>\n/// Gets the total.\n/// </summary>\npublic int Total() => 1;",
        "// Added for PR #12: now returns the total.\nclass A { }",
    ]
    anonymous = "public Task Run([HttpTrigger(AuthorizationLevel.Anonymous)] HttpRequest req) => null;"
    edit = {"tool_name": "Edit", "tool_input": {"file_path": "C:/x/src/App/Get.cs", "new_string": anonymous}}
    write_edit = [
        write("C:/x/src/Lib/Clean.cs", "class Clean { }"),
        write("C:/x/src/App/Get.cs", anonymous),
        edit,
        write("C:/x/src/Shop.Tests/CartTests.cs", "var log = new Mock<ILogger<Cart>>();"),
        write("C:/x/src/Lib/Cart.cs", "class Cart(IConfiguration c) { }"),
        write("C:/x/src/Lib/Zürich.cs", "class Łódź(IConfiguration c) { }"),
        write("C:/x/src/App/Users.cs", '_logger.LogInformation("Created {Email}", user.Email);'),
        write("C:/x/src/App/Mail.cs", '_logger.LogError($"Could not mail {customer.EmailAddress}");'),
        *(write("C:/x/src/Lib/Settings.cs", text) for text in secrets),
        *(write(os.path.join(repo, "Notes.cs"), text) for text in comments),
        {"tool_name": "Read", "tool_input": {"file_path": "C:/x/src/Lib/Cart.cs"}},
    ]
    git = [
        "git status",
        "git push --force origin main",
        "git reset --hard HEAD~3",
        "git clean -fdx",
        "git branch -D feature",
        "taskkill /IM node.exe /F",
    ]
    encoded = {
        "write-edit": [json.dumps(item, ensure_ascii=False).encode("utf-8") for item in write_edit],
        "shell": [json.dumps(shell(command)).encode("utf-8") for command in git],
    }
    for payloads in encoded.values():
        payloads.append(b"not json")
    return encoded


class RealChecks(unittest.TestCase):
    """The real checks: in the runner they act as they do on their own."""

    @classmethod
    def setUpClass(cls):
        # Next to this file, because the comment rules skip the temp folder.
        repo = tempfile.mkdtemp(dir=os.path.dirname(os.path.abspath(__file__)), prefix="_repo_")
        cls.addClassCleanup(shutil.rmtree, repo, ignore_errors=True)
        os.mkdir(os.path.join(repo, ".git"))
        cls.samples = samples(repo)
        cls.alone = {
            group: [[python(os.path.join(HOOKS, name), payload=payload) for name in names]
                    for payload in cls.samples[group]]
            for group, names in GROUPS.items()
        }

    def test_the_runner_answers_as_the_checks_do_alone(self):
        for group in GROUPS:
            for payload, results in zip(self.samples[group], self.alone[group]):
                with self.subTest(group=group, payload=payload):
                    codes = [code for code, _, _ in results]
                    expected = 2 if 2 in codes else 1 if any(codes) else 0
                    blocked = b"\n".join(err for code, _, err in results if code == 2)
                    printed = b"".join(out.strip() for _, out, _ in results)
                    code, out, err = python(RUNNER, group, payload=payload)
                    self.assertEqual((code, out.strip(), err), (expected, printed, blocked))

    def test_no_check_crashes_on_a_sample(self):
        for group, names in GROUPS.items():
            for payload, results in zip(self.samples[group], self.alone[group]):
                for name, (code, _, err) in zip(names, results):
                    with self.subTest(name, payload=payload):
                        self.assertIn(code, (0, 2), err.decode("utf-8", "replace"))

    def test_every_check_blocks_a_sample(self):
        for group, names in GROUPS.items():
            for position, name in enumerate(names):
                with self.subTest(name):
                    blocked = any(results[position][0] == 2 for results in self.alone[group])
                    self.assertTrue(blocked, f"add a sample that {name} blocks")

    def test_the_runner_can_be_called_from_python(self):
        payload = json.dumps(write("C:/x/src/Lib/Cart.cs", "class Cart(IConfiguration c) { }")).encode()
        code, out, err = MODULE["run_group"]("write-edit", payload)
        self.assertEqual((code, out), (2, b""))
        self.assertIn(b"IConfiguration", err)


class Wiring(unittest.TestCase):
    def test_the_settings_template_runs_every_group(self):
        with open(SETTINGS, encoding="utf-8") as file:
            entries = json.load(file)["hooks"]["PreToolUse"]
        groups = [hook["args"][-1]
                  for entry in entries for hook in entry["hooks"]
                  if any(arg.endswith("check-write-edit.py") for arg in hook.get("args", []))]
        self.assertEqual(set(groups), set(GROUPS))

    def test_hooks_read_their_input_as_utf8(self):
        # Plain text stdin uses the Windows code page under -I.
        names = ["check-write-edit.py", "allow-shell-commands.py", *(n for names in GROUPS.values() for n in names)]
        for name in names:
            with self.subTest(name), open(os.path.join(HOOKS, name), encoding="utf-8") as file:
                source = file.read()
                if "json.load(sys.stdin)" in source or "sys.stdin.read(" in source:
                    self.assertIn("sys.stdin.reconfigure(encoding=", source)


if __name__ == "__main__":
    unittest.main()
