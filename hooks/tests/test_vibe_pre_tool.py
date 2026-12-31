"""
Tests for vibe/pre-tool.py, the adapter that runs RS.AI's Write/Edit and shell checks for Mistral Vibe's
`pre_tool` hook, and for the `~/.vibe/hooks.toml` that setup.py writes. Synthetic data only; no Vibe run.

Vibe's hook input and output are described in the adapter's docstring (read from Vibe 3.2.7).

Run from the RS.AI folder:  python hooks/tests/run_parallel.py
"""

import own_home  # noqa: F401  (first: the empty home of this run)

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
ADAPTER = os.path.join(ROOT, "vibe", "pre-tool.py")
STORAGE_KEY = "DefaultEndpointsProtocol=https;AccountName=x;Account" + "Key=" + "Ab1" * 29 + "=;"
PII = '        _logger.LogInformation("Customer {Email}", customer.Email);\n'


def load(path: str, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ADAPTER_MODULE = load(ADAPTER, "vibe_pre_tool")


def read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def call(tool_name: str, tool_input) -> dict:
    return {"session_id": "s", "cwd": ROOT, "hook_event_name": "pre_tool", "tool_name": tool_name,
            "tool_call_id": "c1", "tool_input": tool_input}


def write_call(path: str, content: str, tool: str = "file_system.write_file") -> dict:
    return call(tool, {"file_path": path, "content": content})


def run(data) -> subprocess.CompletedProcess:
    raw = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
    return subprocess.run([sys.executable, "-I", ADAPTER], input=raw, capture_output=True)


def denied(result: subprocess.CompletedProcess) -> dict:
    """The deny answer of a finished run; fails the test when the run did not deny in Vibe's format."""
    assert result.returncode == 0, f"exit {result.returncode}: {result.stderr.decode()}"
    answer = json.loads(result.stdout)
    assert answer["decision"] == "deny" and answer["reason"], answer
    return answer


class AllowsAndDenies(unittest.TestCase):
    def test_a_clean_markdown_write_passes_with_no_output(self):
        result = run(write_call(os.path.join(ROOT, "docs", "x.md"), "# Title\n"))
        self.assertEqual((result.returncode, result.stdout), (0, b""))

    def test_a_secret_in_a_write_is_denied_with_the_reason_of_the_check(self):
        answer = denied(run(write_call(os.path.join(ROOT, "src", "App", "appsettings.json"),
                                       json.dumps({"Storage": STORAGE_KEY}))))
        self.assertIn("secret", answer["reason"].lower())

    def test_pii_in_an_edit_is_denied(self):
        data = call("file_system.edit", {"file_path": os.path.join(ROOT, "src", "Lib", "Foo.cs"),
                                         "old_string": "x", "new_string": PII, "replace_all": False})
        self.assertIn("Email", denied(run(data))["reason"])

    def test_the_tool_name_may_be_bare_or_qualified(self):
        for tool in ("write_file", "file_system.write_file"):
            with self.subTest(tool=tool):
                denied(run(write_call(os.path.join(ROOT, "src", "App", "appsettings.json"),
                                      json.dumps({"Storage": STORAGE_KEY}), tool=tool)))

    def test_a_kill_by_name_is_denied_in_every_shell_tool(self):
        for tool, command in (("file_system.bash", "taskkill /IM dotnet.exe /F"), ("bash", "pkill -f dotnet"),
                              ("git_bash", "killall node"), ("process.start", "taskkill /IM dotnet.exe"),
                              ("powershell", "Stop-Process -Name dotnet")):
            with self.subTest(tool=tool):
                self.assertIn("PID", denied(run(call(tool, {"command": command})))["reason"])

    def test_text_typed_into_a_running_process_is_checked_as_a_command(self):
        self.assertIn("PID", denied(run(call("process.write", {"text": "taskkill /IM dotnet.exe\n"})))["reason"])
        denied(run(call("process.write", {"processId": "p"})))  # no text: the checks cannot read it
        for key in ("bytesBase64", "bytes_base64"):
            denied(run(call("process.write", {"processId": "p", key: "dGFza2tpbGw="})))
            denied(run(call("process.write", {"processId": "p", "control": ["enter"], key: "dGFza2tpbGw="})))
            denied(run(call("process.write", {"processId": "p", "text": "ls\n", key: "dGFza2tpbGw="})))
        for tool in ("bash_stdin", "git_bash_stdin", "powershell_stdin"):
            with self.subTest(tool=tool):
                self.assertIn("PID", denied(run(call(tool, {"text": "killall node\n"})))["reason"])
                # That shell can stand in another folder than the call, so a relative delete is not allowed
                self.assertIn("cannot be read",
                              denied(run(call(tool, {"text": own_home.unmarked("DELETE-rm -rf build\n")})))["reason"])
        for tool_input in ({"text": "ls\n"}, {"processId": "p", "control": ["ctrl_c"]},
                           {"processId": "p", "text": None, "control": ["enter"]}):
            with self.subTest(tool_input=tool_input):
                result = run(call("process.write", tool_input))
                self.assertEqual((result.returncode, result.stdout), (0, b""))

    def test_a_harmless_shell_command_passes(self):
        result = run(call("file_system.bash", {"command": "git status"}))
        self.assertEqual((result.returncode, result.stdout), (0, b""))

    def test_tools_the_checks_do_not_cover_pass(self):
        for tool in ("web_search", "skill.read", "agents.spawn", "mcp_server_tool", "mcp_x.bash",
                     "mcp_x.edit"):  # an MCP tool whose name ends in a guarded name is not that tool
            with self.subTest(tool=tool):
                result = run(call(tool, {"path": "x"}))
                self.assertEqual((result.returncode, result.stdout), (0, b""))

    def test_a_read_or_search_of_a_sign_in_file_is_denied(self):
        key = os.path.join(os.path.expanduser("~"), ".ssh", "id_ed25519")
        for tool, args in (("file_system.read_file", {"file_path": key}), ("read_file", {"file_path": key}),
                           ("grep", {"pattern": "x", "path": os.path.dirname(key)}),
                           ("file_system.bash", {"command": "cat ~/.ssh/id_ed25519"})):
            with self.subTest(tool=tool):
                self.assertIn("sign-in file", denied(run(call(tool, args)))["reason"])
        for tool, args in (("read_file", {"file_path": os.path.join(ROOT, "README.md")}),
                           ("grep", {"pattern": "x", "path": os.path.join(ROOT, "hooks")})):
            with self.subTest(tool=tool):
                result = run(call(tool, args))
                self.assertEqual((result.returncode, result.stdout), (0, b""))


class FailsClosed(unittest.TestCase):
    def test_input_that_cannot_be_read_is_denied_with_exit_0_and_valid_json(self):
        for label, raw in (("empty", b""), ("not json", b"not json"), ("bad utf-8", b"\xff\xfe{"),
                           ("a list", b"[1]"), ("a string", b'"x"'), ("no tool name", b'{"tool_input": {}}'),
                           ("empty tool name", b'{"tool_name": "", "tool_input": {}}'),
                           ("tool name not text", b'{"tool_name": 5, "tool_input": {}}')):
            with self.subTest(label=label):
                denied(run(raw))

    def test_a_guarded_tool_with_input_that_is_not_an_object_is_denied(self):
        for tool_input in (None, "x", [1]):
            with self.subTest(tool_input=tool_input):
                denied(run(call("file_system.write_file", tool_input)))
                denied(run(call("file_system.bash", tool_input)))

    def test_a_write_with_no_path_or_text_the_checks_can_read_is_denied(self):
        for tool, tool_input in (("write_file", {}), ("write_file", {"file_path": "a.cs"}),
                                 ("edit", {"path": "a.cs", "new_string": "x"}), ("write_file", {"content": "x"})):
            with self.subTest(tool=tool, tool_input=tool_input):
                denied(run(call(tool, tool_input)))

    def test_a_crashing_check_is_denied_not_allowed(self):
        with mock.patch.object(ADAPTER_MODULE, "run_group", return_value=(1, b"", b"Traceback: boom")):
            answer = ADAPTER_MODULE.decide(json.dumps(call("file_system.bash", {"command": "git status"})).encode())
        self.assertEqual(answer["decision"], "deny")
        self.assertIn("boom", answer["reason"])

    def test_an_exception_in_the_adapter_still_ends_with_a_deny_and_exit_0(self):
        with mock.patch.object(ADAPTER_MODULE, "decide", side_effect=RuntimeError("bug")), \
                mock.patch.object(sys, "stdin") as stdin, mock.patch.object(sys, "stdout") as stdout, \
                self.assertRaises(SystemExit) as stop:
            stdin.buffer.read.return_value = b"{}"
            ADAPTER_MODULE.main()
        self.assertEqual(stop.exception.code, 0)
        written = "".join(c.args[0] for c in stdout.write.call_args_list)
        self.assertEqual(json.loads(written)["decision"], "deny")

    def test_hook_json_from_a_check_is_denied(self):
        out = json.dumps({"hookSpecificOutput": {"additionalContext": "careful"}}).encode()
        with mock.patch.object(ADAPTER_MODULE, "run_group", return_value=(0, out, b"")):
            answer = ADAPTER_MODULE.decide(json.dumps(call("file_system.bash", {"command": "ls"})).encode())
        self.assertEqual(answer["decision"], "deny")
        self.assertIn("does not map", answer["reason"])


class CallFolderTests(unittest.TestCase):
    """A shell call may name its own start folder (`cwd`). The checks read the command from there too, and the chat's folder
    stays the project a delete may take from."""

    SHELL_TOOLS = ("file_system.bash", "bash", "git_bash", "process.start", "powershell")

    def setUp(self):
        top = tempfile.TemporaryDirectory(prefix="rs-vibe-cwd-", ignore_cleanup_errors=True)
        self.addCleanup(top.cleanup)
        self.project, self.other = os.path.join(top.name, "project"), os.path.join(top.name, "other")
        for repo in (self.project, self.other):
            subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
        os.makedirs(os.path.join(self.project, "sub"))

    def answer(self, tool, command, cwd=None):
        tool_input = {"command": own_home.unmarked(command)} | ({} if cwd is None else {"cwd": cwd})
        result = run(call(tool, tool_input) | {"cwd": self.project})
        return denied(result)["reason"] if result.stdout else None

    def delete(self, tool):
        return "DELETE-Remove-Item -Recurse build" if tool == "powershell" else "DELETE-rm -rf build"

    def test_a_delete_in_another_folder_is_denied_and_one_in_the_project_passes(self):
        for tool in self.SHELL_TOOLS:
            with self.subTest(tool=tool):
                self.assertIn("outside this project", self.answer(tool, self.delete(tool), self.other))
                self.assertIn("outside this project", self.answer(tool, self.delete(tool), "../other"))
                for cwd in (None, "", self.project, "sub", os.path.join(self.project, "sub")):
                    self.assertIsNone(self.answer(tool, self.delete(tool), cwd), cwd)

    def test_a_start_folder_that_cannot_be_read_is_denied(self):
        for cwd in (os.path.join(self.project, "gone"), os.path.join(self.project, ".git", "HEAD"), 7, ["x"]):
            for tool in self.SHELL_TOOLS:
                with self.subTest(tool=tool, cwd=cwd):
                    self.assertIn("names a start folder (`cwd`) that the checks cannot read", self.answer(tool, "git status", cwd))

    def test_what_the_chats_folder_denies_stays_denied_in_another_folder(self):
        self.assertIn("outside this project", self.answer("bash", "DELETE-rm -rf ../other/build", os.path.join(self.project, "sub")))

    def test_the_git_guard_reads_the_named_folder_too(self):
        git = ["git", "-C", self.other, "-c", "user.name=T", "-c", "user.email=t@example.test"]
        for args in (["commit", "-q", "--allow-empty", "-m", "x"], ["checkout", "-q", "-b", "work"],
                     ["commit", "-q", "--allow-empty", "-m", "only here"], ["checkout", "-q", "main"]):
            subprocess.run(git + args, check=True)
        self.assertIsNone(self.answer("bash", "git branch -D work"))  # the project has no such branch
        self.assertIsNotNone(self.answer("bash", "git branch -D work", self.other))

    def test_a_builder_run_reads_a_script_of_the_named_folder(self):
        for folder, text in ((self.project, "git status\n"), (self.other, "git push origin main\n")):
            with open(os.path.join(folder, "send.sh"), "w", encoding="utf-8") as f:
                f.write(text)
        with mock.patch.dict(os.environ, RS_VIBE_BUILDER="1"):
            self.assertIsNone(self.answer("bash", "bash send.sh"))
            self.assertIn("push", self.answer("bash", "bash send.sh", self.other))


class SameChecksAsClaude(unittest.TestCase):
    """The adapter sends the Claude checks the input they know: Claude's tool names and `tool_input` keys."""

    def test_the_group_and_the_payload_the_checks_get(self):
        seen = []

        def fake(group, payload):
            seen.append((group, json.loads(payload)))
            return 0, b"", b""
        with mock.patch.object(ADAPTER_MODULE, "run_group", side_effect=fake), mock.patch.dict(os.environ):
            os.environ.pop("RS_VIBE_BUILDER", None)  # set in a Vibe builder run, which denies the write to /a.md
            os.environ.pop("RS_VIBE_ALLOW", None)
            for tool, tool_input in (("write_file", {"file_path": "/a.md", "content": "c"}),
                                     ("edit", {"file_path": "/a.md", "old_string": "o", "new_string": "n"}),
                                     ("bash", {"command": "ls"}), ("powershell", {"command": "ls"}),
                                     ("process.start", {"command": "ls"}),
                                     ("process.write", {"processId": "p", "text": "ls\n"})):
                ADAPTER_MODULE.decide(json.dumps(call(tool, tool_input)).encode())
        self.assertEqual([(g, p["tool_name"]) for g, p in seen],
                         [("write-edit", "Write"), ("write-edit", "Edit"), ("shell", "Bash"),
                          ("shell", "PowerShell"), ("shell", "Bash"), ("shell", "Bash")])
        self.assertEqual(seen[-1][1]["tool_input"], {"command": "ls\n"})
        self.assertEqual(seen[1][1]["tool_input"], {"file_path": "/a.md", "old_string": "o", "new_string": "n"})
        self.assertEqual(seen[0][1]["cwd"], ROOT)

    def test_the_adapter_runs_the_same_checks_as_settings_json(self):
        runner = load(os.path.join(ROOT, "hooks", "check-write-edit.py"), "check_write_edit")
        self.assertEqual(set(runner.GROUPS), {"write-edit", "shell", "read"})
        template = json.loads(read(os.path.join(ROOT, "settings", "settings.template.json")))
        wired = [hook["args"][-1] for group in template["hooks"]["PreToolUse"] for hook in group["hooks"]
                 if any("check-write-edit.py" in arg for arg in hook.get("args", []))]
        self.assertEqual(sorted(wired), sorted(runner.GROUPS))


class HooksToml(unittest.TestCase):
    """The file `setup.py --vibe` writes. The rules come from Vibe's `core/hooks` (HookConfig): strict is valid only for
    pre_tool and some other types, a name and a command are required, and a strict hook that fails denies the call."""

    def setUp(self):
        self.setup = load(os.path.join(ROOT, "setup.py"), "rs_setup_for_vibe_test")

    def test_the_file_holds_one_strict_pre_tool_hook_for_every_tool(self):
        with mock.patch.object(self.setup, "RS_POSIX", "C:/Dev/RS.AI"):
            text = self.setup.render_vibe_hooks()
        hooks = tomllib.loads(text)["hooks"]
        self.assertEqual(len(hooks), 2)
        hook, fresh = hooks
        self.assertEqual((fresh["type"], fresh["command"]), ("pre_agent", "python -I 'C:/Dev/RS.AI/hooks/fresh-code.py'"))
        self.assertEqual(set(fresh), {"name", "type", "match", "command", "timeout", "description"})  # no strict: no guard
        self.assertEqual(fresh["match"], "main")  # a subagent's turns do not check
        self.assertEqual((hook["type"], hook["strict"]), ("pre_tool", True))
        self.assertNotIn("match", hook)  # a wrong spelling would silently never fire
        self.assertEqual(set(hooks[0]), {"name", "type", "command", "strict", "timeout", "description"})  # HookConfig fields
        self.assertTrue(hook["name"])
        self.assertEqual(hook["command"], "python -I 'C:/Dev/RS.AI/vibe/pre-tool.py'")
        self.assertTrue(text.startswith(self.setup.VIBE_HOOKS_MARK))

    def test_a_path_with_a_single_quote_is_refused_with_a_fix(self):
        with self.assertRaises(SystemExit) as stop, mock.patch("sys.stderr"), \
                mock.patch.object(self.setup, "RS_POSIX", "C:/Dev/It's/RS.AI"):
            self.setup.render_vibe_hooks()
        self.assertNotEqual(stop.exception.code, 0)


class WritesHooksToml(unittest.TestCase):
    def setUp(self):
        self.setup = load(os.path.join(ROOT, "setup.py"), "rs_setup_for_vibe_write_test")
        self.tmp = tempfile.mkdtemp(prefix="rs-vibe-hooks-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vibe = os.path.join(self.tmp, ".vibe")
        os.mkdir(self.vibe)
        self.path = os.path.join(self.vibe, "hooks.toml")
        patcher = mock.patch.object(self.setup, "VIBE_HOME", __import__("pathlib").Path(self.vibe))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_writes_the_file_and_a_second_run_changes_nothing(self):
        with mock.patch("sys.stdout"):
            self.assertTrue(self.setup.write_vibe_hooks())
            first = os.stat(self.path).st_mtime_ns
            self.assertFalse(self.setup.write_vibe_hooks())
        self.assertEqual(os.stat(self.path).st_mtime_ns, first)
        self.assertIn("vibe/pre-tool.py", read(self.path))

    def test_a_file_of_your_own_is_never_overwritten(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("[[hooks]]\nname = 'mine'\ntype = 'post_tool'\ncommand = 'x'\n")
        with self.assertRaises(SystemExit), mock.patch("sys.stderr") as err:
            self.setup.write_vibe_hooks()
        self.assertIn("Fix:", "".join(c.args[0] for c in err.write.call_args_list))
        self.assertIn("mine", read(self.path))

    def test_a_moved_folder_is_followed_by_a_marked_file(self):
        with mock.patch("sys.stdout"):
            self.setup.write_vibe_hooks()
            with mock.patch.object(self.setup, "RS_POSIX", "C:/Dev/Other"):
                self.assertTrue(self.setup.write_vibe_hooks())
        self.assertIn("C:/Dev/Other/vibe/pre-tool.py", read(self.path))


class BuilderGuardTests(unittest.TestCase):
    """Under the autopilot's Vibe runs (RS_VIBE_BUILDER, set by scripts/vibe_run.py) only the loop pushes and calls `gh`."""

    def decide(self, command, builder=True, tool="git_bash"):
        env = {k: v for k, v in os.environ.items() if k != "RS_VIBE_BUILDER"}
        if builder:
            env["RS_VIBE_BUILDER"] = "1"
        data = {"tool_name": tool, "tool_input": {"command": command}, "cwd": ROOT}
        p = subprocess.run([sys.executable, "-I", ADAPTER], input=json.dumps(data), env=env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout) if p.stdout.strip() else None

    def test_push_and_gh_are_denied_in_every_form_for_the_loops_runs(self):
        for c in ("git push", "git push -u origin feature", "git -C x push origin HEAD", "cd a && git push",
                  "gh pr create --draft", "gh pr view 3", "gh.exe api repos/x", "echo hi; gh issue list",
                  'bash -c "git push origin HEAD:main"', 'powershell -Command "gh pr merge 7"', "git.exe push",
                  "/usr/bin/git push", '"C:/Program Files/GitHub CLI/gh.exe" pr create', '"git" push', "env X=1 git push",
                  "cd a && bash -c 'cd b && gh pr merge 7'", "(cd a; git push)", "x=$(gh pr view 3)", "{ git push; }",
                  "/usr/bin/env gh pr view", "env -u X gh pr view", "nice -n 5 git push", "timeout 5 git push",
                  "stdbuf -o0 git push", "echo `gh pr list`", "if timeout 5 git push; then echo; fi", "then nice -n 5 git push",
                  "do timeout 5 gh pr view", "! timeout 5 git push", "while timeout 5 gh pr view; do :; done",
                  'echo "$(git push)"', 'echo "$(gh pr view)"', 'echo "`gh pr view`"',
                  'x="$(git -C "C:/Dev/( local )/worktrees/repo/x" push)"', 'echo "$(cd "C:/Dev/( local )/x" && gh pr list)"',
                  r"git -C C:/Dev/\(\ local\ \)/worktrees/repo/x push", r"bash -c 'git -C C:/Dev/\(\ local\ \)/x push'",
                  r"bash -c git\ push"):
            answer = self.decide(c)
            self.assertEqual((answer or {}).get("decision"), "deny", c)

    def test_the_loops_runs_cannot_merge_revert_or_clear_a_hold(self):
        for c in ("python autopilot.py merge k abc1234", "python scripts/autopilot/autopilot.py revert k",
                  "bash -c 'python autopilot.py unhold k --why x'"):
            self.assertEqual((self.decide(c) or {}).get("decision"), "deny", c)
        self.assertIsNone(self.decide("python scripts/autopilot/autopilot.py status"))

    def test_other_commands_and_other_vibe_runs_are_left_alone(self):
        for c in ("git status", "git commit -m 'push the button'", "git log --oneline", "dotnet test",
                  'git commit -m "Read the PR with gh pr view"', 'git commit -m "Explain why git push is denied"',
                  "rg -n gh scripts", "grep -rn 'git push' docs",
                  'git commit -m "$(cat <<\'EOF\'\nFix the guard\n\nIt reads groups.\nEOF\n)"'):
            self.assertIsNone(self.decide(c), c)
        self.assertIsNone(self.decide("git push origin feature", builder=False))


class WriteBoundTests(unittest.TestCase):
    """Under a builder run a write or edit is allowed only inside the folders of RS_VIBE_ALLOW."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="vibe-bound-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.tree, self.other = os.path.join(self.tmp, "tree"), os.path.join(self.tmp, "other")
        os.makedirs(self.tree)
        os.makedirs(self.other)

    def decide(self, path, allow="default", tool="write_file", builder=True, cwd=None):
        env = {k: v for k, v in os.environ.items() if k not in ("RS_VIBE_BUILDER", "RS_VIBE_ALLOW")}
        env["HOME"] = env["USERPROFILE"] = self.other  # where `~` points
        if builder:
            env["RS_VIBE_BUILDER"] = "1"
        if allow == "default":
            allow = self.tree
        if allow is not None:
            env["RS_VIBE_ALLOW"] = allow
        data = {"tool_name": tool, "tool_input": {"file_path": path, "content": "x = 1\n", "old_string": "a", "new_string": "b"},
                "cwd": cwd or self.tree}
        p = subprocess.run([sys.executable, "-I", ADAPTER], input=json.dumps(data), env=env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout) if p.stdout.strip() else None

    def test_a_write_inside_an_allowed_folder_passes_for_both_tools(self):
        for tool in ("write_file", "file_system.edit", "edit"):
            self.assertIsNone(self.decide(os.path.join(self.tree, "src", "a.txt"), tool=tool), tool)
        self.assertIsNone(self.decide("notes.txt"), "a relative path is made absolute from the tool's folder")

    def test_a_write_outside_is_denied_with_the_folders_and_a_fix(self):
        for path in (os.path.join(self.other, "a.txt"), os.path.join(self.tree, "..", "other", "a.txt"), "../other/a.txt",
                     self.tree + "-sibling" + os.sep + "a.txt"):
            answer = self.decide(path)
            self.assertEqual((answer or {}).get("decision"), "deny", path)
        self.assertIn(self.tree, answer["reason"])
        self.assertIn("Write in the worktree", answer["reason"])

    def test_a_mistyped_folder_name_is_denied_and_the_right_one_is_named(self):
        right = os.path.join(self.tmp, "projects", "example-site-dev")
        for typed in ("projects/example.site-dev/a.md", "projects/exanple-site-dev/a.md", "projets/example-site-dev/a.md"):
            answer = self.decide(os.path.join(self.tmp, *typed.split("/")), allow=os.pathsep.join((self.tree, right)))
            self.assertEqual(answer["decision"], "deny", typed)
            self.assertIn(f"almost that of {right}: check the spelling", answer["reason"])

    def test_a_tilde_path_is_read_as_the_home_folder(self):
        self.assertEqual(self.decide("~/a.txt")["decision"], "deny")
        self.assertIsNone(self.decide("~/a.txt", allow=self.other))

    def test_several_folders_and_a_link_out_of_the_tree(self):
        both = os.pathsep.join((self.tree, self.other))
        self.assertIsNone(self.decide(os.path.join(self.other, "a.txt"), allow=both))
        link = os.path.join(self.tree, "out")
        try:
            os.symlink(self.other, link, target_is_directory=True)
        except OSError:  # Windows without the symlink right: a junction needs none
            made = subprocess.run(["cmd", "/c", "mklink", "/J", link, self.other], capture_output=True) if os.name == "nt" else None
            if made is None or made.returncode != 0:
                self.skipTest("cannot make a link")
        self.assertEqual(self.decide(os.path.join(link, "a.txt")).get("decision"), "deny")

    def test_a_run_with_no_list_may_write_nowhere(self):
        for allow in (None, ""):
            answer = self.decide(os.path.join(self.tree, "a.txt"), allow=allow)
            self.assertEqual(answer["decision"], "deny")
            self.assertIn("RS_VIBE_ALLOW", answer["reason"])

    def test_a_write_with_no_path_is_denied_and_other_vibe_runs_are_left_alone(self):
        self.assertEqual(self.decide("", allow=self.tree)["decision"], "deny")
        self.assertIsNone(self.decide(os.path.join(self.other, "a.txt"), builder=False))


if __name__ == "__main__":
    unittest.main()
