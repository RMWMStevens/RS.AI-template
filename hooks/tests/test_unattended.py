"""The answer per computer (scripts/unattended.py) and the check on agents that a chat starts (hooks/check-unattended.py). The
switch is loaded from a copy without add-ons. The commands are only text: nothing starts an agent."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

RS = Path(__file__).resolve().parents[2]
WHY = "nobody is here"


def load(path, name=None):
    spec = importlib.util.spec_from_file_location(name or path.stem.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = load(RS / "hooks" / "check-unattended.py")


def without_add_ons(test):
    """A copy of RS.AI's scripts/ and hooks/ with no addons/ folder, gone after the test."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    for folder in ("scripts", "hooks"):
        shutil.copytree(RS / folder, Path(tmp.name) / folder, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    return Path(tmp.name)


class SwitchTests(unittest.TestCase):
    def setUp(self):
        self.rs = without_add_ons(self)
        self.switch = load(self.rs / "scripts" / "unattended.py")
        self.switch.ANSWER_FILE = str(self.rs / "home" / "unattended.json")

    @contextlib.contextmanager
    def on(self, platform="linux", kernel="6.12.0-amd64"):
        """A computer of this kind."""
        with mock.patch.object(self.switch.sys, "platform", platform), \
                mock.patch.object(self.switch.os, "uname", lambda: SimpleNamespace(release=kernel), create=True):
            yield

    def problem(self, **computer):
        with self.on(**computer):
            return self.switch.problem()

    def write(self, text):
        Path(self.switch.ANSWER_FILE).parent.mkdir(exist_ok=True)
        Path(self.switch.ANSWER_FILE).write_text(text, encoding="utf-8")

    def run_it(self, *args, **computer):
        """(exit code, output) of the command line."""
        out = io.StringIO()
        out.reconfigure = lambda **_: None
        with self.on(**computer), contextlib.redirect_stdout(out):
            return self.switch.main(list(args)), out.getvalue()

    def test_without_an_answer_it_refuses_and_says_what_to_read(self):
        why = self.problem()
        self.assertIn("interactive only", why)
        self.assertIn("scripts/autopilot/chat/unattended.md", why)
        self.assertEqual(self.run_it("state"), (0, "ask\n"))

    def test_another_system_is_refused_and_never_asked(self):
        code, said = self.run_it("state", platform="darwin")
        self.assertIn("refused: unattended work runs on Windows and Linux only", said)

    def test_own_pc_allows_it_on_windows_and_linux(self):
        self.run_it("answer", "own-pc")
        self.assertIsNone(self.problem())
        self.assertIsNone(self.problem(platform="win32"))
        self.assertIn("interactive only", self.problem(platform="darwin"))
        with self.assertRaisesRegex(SystemExit, "Refused: unattended work runs on Windows and Linux only"):
            self.run_it("answer", "own-pc", platform="darwin")
        self.assertEqual(self.run_it("state"), (0, "allowed\n"))
        self.assertEqual(self.run_it(), (0, "autopilot allowed\n"))

    def test_an_own_pc_is_not_always_on(self):
        self.run_it("answer", "own-pc")
        self.assertFalse(self.switch.always_on())

    def test_no_refuses_and_says_how_to_change_it(self):
        self.run_it("answer", "no")
        why = self.problem()
        self.assertIn("interactive only", why)
        self.assertIn("README.md → Unattended work", why)
        self.assertEqual(self.run_it("state"), (0, f"refused: {why}\n"))
        self.assertEqual(self.run_it()[0], 1)

    def test_a_broken_or_unknown_answer_refuses_and_is_asked_again(self):
        for text in ("", "{", "[]", '"own-pc"', "{}", '{"answer": "yes"}', '{"answer": null}', '{"answer": "vm"}'):
            with self.subTest(text):
                self.write(text)
                why = self.problem()
                self.assertIn("interactive only", why)
                self.assertIn("cannot be read", why)
                self.assertEqual(self.run_it("state"), (0, "ask\n"))
        self.run_it("answer", "own-pc")
        self.assertIsNone(self.problem())

    def test_wsl_is_refused_also_with_own_pc(self):
        wsl = "6.6.87-microsoft-standard-WSL2"
        self.run_it("answer", "own-pc")
        self.assertIn("WSL", self.problem(kernel=wsl))
        with self.assertRaisesRegex(SystemExit, "Refused: this is WSL"):
            self.run_it("answer", "own-pc", kernel=wsl)

    def test_only_the_known_answers_are_stored(self):
        for value in ("vm", "yes", ""):
            with self.subTest(value), self.assertRaises(SystemExit):
                self.run_it("answer", value)
        self.assertFalse(Path(self.switch.ANSWER_FILE).exists())


class NoAddOnTests(unittest.TestCase):
    """RS.AI without its add-ons: the programs that read the switch still load."""

    def test_they_load(self):
        rs = without_add_ons(self)
        for path in (rs / "scripts" / "unattended.py", rs / "hooks" / "sync-rules.py", rs / "scripts" / "autopilot" / "autopilot.py"):
            with self.subTest(path.name):
                load(path, f"bare_{path.stem.replace('-', '_')}")


class AlwaysOnTests(unittest.TestCase):
    def test_the_autopilot_uses_the_switches_always_on_answer(self):
        ap = load(RS / "scripts" / "autopilot" / "autopilot.py")
        for value in (False, True):
            with self.subTest(value=value), mock.patch.object(ap, "load_module",
                                                               return_value=SimpleNamespace(always_on=lambda: value)):
                self.assertEqual(ap.always_on(), value)


class StartsAgentTests(unittest.TestCase):
    def test_finds_an_agent(self):
        for command in ("claude -p 'fix it'", "vibe -p --prompt-file x.md --auto-approve", "env -u KEY vibe -p x", "cd /x && claude --bg 'go'",
                        "bash -c \"claude --print x\"", "timeout 60 claude --dangerously-skip-permissions", "claude.cmd -p x", "claude -cp x", "claude -pc x",
                        "claude --permission-mode bypassPermissions x", "claude --permission-mode=bypassPermissions x", "vibe --prompt x",
                        "vibe --yolo", "vibe --agent auto-approve", "vibe --approval-policy auto-approve"):
            with self.subTest(command):
                self.assertIsNotNone(check.starts_agent(command, False, str(RS)))

    def test_passes_the_rest(self):
        for command in ("claude --version", "claude agents", "claude stop 12", "vibe --version", "echo 'claude -p x'", "mkdir -p claude",
                        "grep -p claude x", "claude --permission-mode plan", "claude --model opus", "vibe --agent default", "git commit -m 'Run claude -p'"):
            with self.subTest(command):
                self.assertIsNone(check.starts_agent(command, False, str(RS)))


class RefusesTests(unittest.TestCase):
    """Each program that starts agents, on a computer where none may work alone."""

    def setUp(self):
        self.enterContext(mock.patch.object(subprocess, "Popen", side_effect=AssertionError("a process was started")))

    def test_the_autopilot(self):
        ap = load(RS / "scripts" / "autopilot" / "autopilot.py")
        with mock.patch.object(ap, "interactive_only", lambda: WHY), mock.patch.object(ap, "save"):
            for start in (lambda: ap.spawn_detached(["x"], "unused.log"), lambda: ap.claude_bg({}, "build", [])):
                with self.assertRaisesRegex(RuntimeError, WHY):
                    start()
            self.assertIn(WHY, ap.spawn_loop({}))
            for command in ap.STARTS_AGENTS:
                with self.subTest(command), mock.patch.object(ap.sys, "argv", ["autopilot.py", command]), \
                        self.assertRaisesRegex(SystemExit, f"Refused: {WHY}"):
                    ap.main()

    def test_status_names_the_question_while_there_is_no_answer(self):
        ap = load(RS / "scripts" / "autopilot" / "autopilot.py")
        switch = ap.load_module("unattended", ap.UNATTENDED)
        for ask in (True, False):
            with self.subTest(ask=ask), mock.patch.object(switch, "should_ask", lambda: ask), \
                    mock.patch.object(ap, "queue_empty", lambda s: False):
                self.assertEqual("unattended.md" in ap.status_parts({"items": {}}, []), ask)

    def test_a_vibe_run(self):
        run = load(RS / "scripts" / "vibe_run.py")
        refuses = SimpleNamespace(require=mock.Mock(side_effect=SystemExit(WHY)))
        with mock.patch.object(run, "load", lambda name: refuses), self.assertRaisesRegex(SystemExit, WHY):
            run.run(SimpleNamespace(out="unused"))

    def test_the_switch_ends_a_program(self):
        switch = load(RS / "scripts" / "unattended.py")
        with mock.patch.object(switch, "problem", lambda: WHY), self.assertRaisesRegex(SystemExit, f"Refused: {WHY}"):
            switch.require()

    def test_the_check_on_a_chat(self):
        for why, code in ((WHY, 2), (None, None)):
            text = json.dumps({"tool_name": "Bash", "cwd": str(RS), "tool_input": {"command": "claude -p x"}})
            ended = None
            with mock.patch.dict(sys.modules, unattended=SimpleNamespace(problem=lambda: why)), \
                    mock.patch.object(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(text.encode()))), \
                    contextlib.redirect_stderr(io.StringIO()) as said:
                try:
                    check.main()
                except SystemExit as e:
                    ended = e.code
            self.assertEqual(ended, code)
            self.assertEqual("BLOCKED" in said.getvalue(), code == 2)


if __name__ == "__main__":
    unittest.main()
