"""
Tests for check-write-edit.py: how it runs checks, and that the real checks act the same in it.

Run from the RS.AI folder:  python hooks/tests/run_parallel.py
"""

import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

from own_home import unmarked

HOOKS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
RUNNER = os.path.join(HOOKS, "check-write-edit.py")
SETTINGS = os.path.join(HOOKS, "..", "settings", "settings.template.json")
MODULE = runpy.run_path(RUNNER)
GROUPS = MODULE["GROUPS"]


def python(script, *args, payload=b"{}", env=None):
    done = subprocess.run([sys.executable, "-I", script, *args], input=payload, env=env, capture_output=True,
                          timeout=60)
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
        self.assertEqual(self.run_fakes("pass\n"), (0, b"", b""))

    def test_notes_of_passing_checks_are_passed_on(self):
        code, out, err = self.run_fakes(
            "import sys\nsys.stderr.write('first note')\n",
            "pass\n",
            "import sys\nsys.stderr.write('second note')\n",
        )
        self.assertEqual((code, out, err), (0, b"", b"first notesecond note"))

    def test_a_block_leaves_out_the_notes(self):
        code, _, err = self.run_fakes("import sys\nsys.stderr.write('only a note')\n",
                                      "import sys\nsys.stderr.write('a block')\nsys.exit(2)\n")
        self.assertEqual((code, err), (2, b"a block"))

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

    Secrets are put together here, so this file itself holds none. A command that deletes carries its mark: take it
    off with `unmarked` before a check reads the sample.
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
    commands = [
        "git status",
        "git push --force origin main",
        "git reset --hard HEAD~3",
        "git DELETE-clean -fdx",
        "git branch -D feature",
        "taskkill /IM node.exe /F",
        "DELETE-rm -rf ~/Documents",
        "claude -p hello",
        "cat ~/.ssh/id_ed25519",
    ]
    reads = [
        {"tool_name": "Read", "tool_input": {"file_path": "~/.ssh/id_ed25519"}},
        {"tool_name": "Read", "tool_input": {"file_path": "C:/x/src/Lib/Cart.cs"}},
        {"tool_name": "Grep", "tool_input": {"pattern": "key", "path": "~/.ssh"}},
    ]
    return {
        # Only the write-edit checks let input that is not JSON pass: some checks of the other groups then fail on purpose.
        "write-edit": [json.dumps(item, ensure_ascii=False) for item in write_edit] + ["not json"],
        "shell": [json.dumps(shell(command)) for command in commands],
        "read": [json.dumps(item) for item in reads],
    }


class RealChecks(unittest.TestCase):
    """The real checks: in the runner they act as they do on their own."""

    @classmethod
    def setUpClass(cls):
        # Next to this file, because the comment rules skip the temp folder.
        repo = tempfile.mkdtemp(dir=os.path.dirname(os.path.abspath(__file__)), prefix="_repo_")
        cls.addClassCleanup(shutil.rmtree, repo, ignore_errors=True)
        os.mkdir(os.path.join(repo, ".git"))
        cls.samples = samples(repo)
        # A home where nobody allowed unattended agents, so the check on them has something to block.
        home = tempfile.TemporaryDirectory()
        cls.addClassCleanup(home.cleanup)
        cls.env = dict(os.environ, HOME=home.name, USERPROFILE=home.name)
        cls.alone = {
            group: [[python(os.path.join(HOOKS, name), payload=unmarked(payload).encode("utf-8"), env=cls.env)
                     for name in names] for payload in cls.samples[group]]
            for group, names in GROUPS.items()
        }

    def test_the_runner_answers_as_the_checks_do_alone(self):
        for group in GROUPS:
            for payload, results in zip(self.samples[group], self.alone[group]):
                with self.subTest(group=group, payload=payload):
                    codes = [code for code, _, _ in results]
                    expected = 2 if 2 in codes else 1 if any(codes) else 0
                    blocked = b"\n".join(err for code, _, err in results if code == 2)
                    notes = b"".join(err for code, _, err in results if code == 0)
                    printed = b"".join(out.strip() for _, out, _ in results)
                    code, out, err = python(RUNNER, group, payload=unmarked(payload).encode("utf-8"), env=self.env)
                    self.assertEqual((code, out.strip(), err), (expected, printed, blocked if expected else notes))

    def test_no_check_crashes_on_a_sample(self):
        for group, names in GROUPS.items():
            for payload, results in zip(self.samples[group], self.alone[group]):
                for name, (code, _, err) in zip(names, results):
                    with self.subTest(name, payload=payload):
                        self.assertIn(code, (0, 2), err.decode("utf-8", "replace"))

    def test_every_check_blocks_a_sample(self):
        # In the autopilot's VM an unattended agent may always start, so that check blocks nothing there.
        unattended = os.path.join(HOOKS, "..", "scripts", "unattended.py")
        free = python(unattended, "state", env=self.env)[1].strip() == b"allowed"
        for group, names in GROUPS.items():
            for position, name in enumerate(names):
                if free and name == "check-unattended.py":
                    continue
                with self.subTest(name):
                    blocked = any(results[position][0] == 2 for results in self.alone[group])
                    self.assertTrue(blocked, f"add a sample that {name} blocks")

    def test_the_runner_can_be_called_from_python(self):
        payload = json.dumps(write("C:/x/src/Lib/Cart.cs", "class Cart(IConfiguration c) { }")).encode()
        code, out, err = MODULE["run_group"]("write-edit", payload)
        self.assertEqual((code, out), (2, b""))
        self.assertIn(b"IConfiguration", err)


class StageChat(unittest.TestCase):
    """In a chat of an RS Autopilot stage, the shell and write-edit groups run the autopilot's guard as well."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.item = os.path.join(self.folder, "items", "feature")
        os.makedirs(self.item)
        self.mark = os.path.join(self.item, "autopilot.on")
        with open(self.mark, "w", encoding="utf-8"):
            pass

    def answer(self, group, call, stage="build", item=None, runner=RUNNER):
        env = {name: value for name, value in os.environ.items() if name not in ("RS_CHAT_STAGE", "RS_STAGE_ITEM")}
        if stage is not None:
            env["RS_CHAT_STAGE"] = stage
            env["RS_STAGE_ITEM"] = self.item if item is None else item
        return python(runner, group, payload=json.dumps(call).encode("utf-8"), env=env)

    def test_only_a_stage_chat_may_not_merge(self):
        self.assertEqual(self.answer("shell", shell("gh pr merge 7"), stage=None)[0], 0)
        code, _, err = self.answer("shell", shell("gh pr merge 7"))
        self.assertEqual(code, 2)
        self.assertIn(b"BLOCKED by the RS Autopilot guard", err)

    def test_only_a_stage_chat_may_not_write_the_guards_own_file(self):
        self.assertEqual(self.answer("write-edit", write(self.mark, ""), stage=None)[0], 0)
        self.assertEqual(self.answer("write-edit", write(self.mark, ""))[0], 2)

    def test_the_guard_gets_the_stage(self):
        call = write(os.path.join(HOOKS, "..", "docs", "new.md"), "# Title\n")
        self.assertEqual(self.answer("write-edit", call, stage="build")[0], 0)
        self.assertEqual(self.answer("write-edit", call, stage="ask")[0], 2)

    def test_the_guard_and_a_check_both_say_why(self):
        call = write("C:/x/src/Lib/Cart.cs", "class Cart(IConfiguration c) { }")
        code, _, err = self.answer("write-edit", call, stage="ask")
        self.assertEqual(code, 2)
        self.assertIn(b"RS Autopilot", err)
        self.assertIn(b"IOptions", err)

    def test_reads_have_no_guard(self):
        call = {"tool_name": "Read", "tool_input": {"file_path": "C:/x/src/Lib/Cart.cs"}}
        self.assertEqual(self.answer("read", call, stage="ask", item="")[0], 0)

    def test_a_stage_without_a_features_folder_blocks(self):
        for label, stage, item in (("no folder", "build", ""), ("another folder", "build", self.folder),
                                   ("an empty stage", "", None)):
            with self.subTest(label):
                code, _, err = self.answer("shell", shell("git status"), stage=stage, item=item)
                self.assertEqual(code, 2)
                self.assertIn(b"names the stage", err)

    def test_a_released_chat_is_not_guarded(self):
        os.replace(self.mark, os.path.join(self.item, "autopilot.off"))
        self.assertEqual(self.answer("shell", shell("gh pr merge 7"))[0], 0)

    def test_a_missing_or_broken_guard_is_no_pass(self):
        hooks = os.path.join(self.folder, "rs", "hooks")
        guard = os.path.join(self.folder, "rs", "scripts", "autopilot", "hooks")
        os.makedirs(hooks)
        os.makedirs(guard)
        runner = shutil.copy(RUNNER, hooks)
        for name in GROUPS["shell"]:
            with open(os.path.join(hooks, name), "w", encoding="utf-8") as file:
                file.write("pass\n")

        # The settings block on every failed hook (`onFailure`).
        self.assertEqual(self.answer("shell", shell("git status"), runner=runner)[0], 1, "missing")
        with open(os.path.join(guard, "guard.py"), "w", encoding="utf-8") as file:
            file.write("raise RuntimeError('broken on purpose')\n")
        code, _, err = self.answer("shell", shell("git status"), runner=runner)
        self.assertEqual(code, 1)
        self.assertIn(b"broken on purpose", err)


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
                    # Set on stdin itself, or in a loop over the streams that starts with stdin.
                    self.assertRegex(source, r"sys\.stdin\.reconfigure\(encoding="
                                             r"|for stream in \(sys\.stdin,[^)]*\):\s+(?:try:\s+)?"
                                             r"stream\.reconfigure\(encoding=")


if __name__ == "__main__":
    unittest.main()
