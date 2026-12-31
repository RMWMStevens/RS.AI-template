"""Tests of `autopilot.py vibe-check` and `skip-vibe` (docs/autopilot.md → Vibe checks): the real command, run as a
stage chat runs it, with fake_vibe.py as `vibe` on PATH. Homes and repos are temporary and synthetic."""
import own_home  # noqa: F401  (first: the empty home of this run)

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
KIT = HERE.parent
RS = KIT.parents[1]
sys.path.insert(0, str(RS / "hooks" / "tests"))
from git_fixture import load, remove_tree, turn_off_git_maintenance  # noqa: E402
from test_vibe_run import fake_bin, make_repo  # noqa: E402

turn_off_git_maintenance()
AUTOPILOT = KIT / "autopilot.py"
vibe_run = load("vibe_run_for_checks", str(RS / "scripts" / "vibe_run.py"))
checks = load("vibe_checks_tested", str(KIT / "vibe_checks.py"))
guard = load("guard_for_checks", str(KIT / "hooks" / "guard.py"))
KEY = "widget-zoo"
HOOKS = f"""[[hooks]]
name = "rs-ai-guard"
type = "pre_tool"
command = "python -I '{(RS / 'vibe' / 'pre-tool.py').as_posix()}'"
strict = true
timeout = 30
"""


class CheckCase(unittest.TestCase):
    """A build of one feature: its autopilot home, repo and worktree, my home with the Vibe guard, and the stand-in."""

    @classmethod
    def setUpClass(cls):
        cls.shared = Path(tempfile.mkdtemp(prefix="vibe-checks-repo-")).resolve()
        cls.repo, cls.work = make_repo(cls.shared)

    @classmethod
    def tearDownClass(cls):
        remove_tree(str(cls.shared))

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="vibe-checks-")).resolve()
        self.addCleanup(remove_tree, str(self.tmp))
        self.home, self.mine, bin_ = self.tmp / "autopilot", self.tmp / "me", self.tmp / "bin"
        self.item = self.home / "items" / KEY
        for folder in (self.item, self.mine / ".vibe", self.mine / ".rs-ai", bin_):
            folder.mkdir(parents=True)
        (self.mine / ".rs-ai" / "unattended.json").write_text('{"answer": "own-pc"}', encoding="utf-8")
        self.hooks = self.mine / ".vibe" / "hooks.toml"
        self.hooks.write_text(HOOKS, encoding="utf-8")
        (self.item / "autopilot.on").write_text("")
        (self.item / "item.json").write_text(json.dumps({"repo": str(self.repo), "title": "Zoo"}), encoding="utf-8")
        self.state("build")
        fake_bin(bin_)
        self.log = self.tmp / "fake.log"
        self.prompt = self.tmp / "prompt.md"
        self.prompt.write_text("Say hello.\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("VIBE_", "RS_VIBE", "FAKE_VIBE"))}
        self.env = {**env, "HOME": str(self.mine), "USERPROFILE": str(self.mine), "RS_AUTOPILOT_HOME": str(self.home),
                    "RS_STAGE_ITEM": str(self.item), "FAKE_VIBE_LOG": str(self.log),
                    "PATH": str(bin_) + os.pathsep + os.environ["PATH"]}

    def state(self, stage, chat=None):
        item = {"key": KEY, "repo": str(self.repo), "title": "Zoo", "stage": stage, "chat": {"id": "c1", "stage": stage},
                **(chat or {})}
        (self.home / "state.json").write_text(json.dumps({"items": {KEY: item}}), encoding="utf-8")

    def run_cli(self, *args, env=None):
        p = subprocess.run([sys.executable, str(AUTOPILOT), *args], env={**self.env, **(env or {})}, capture_output=True,
                           text=True, encoding="utf-8", timeout=120)
        said = p.stdout + p.stderr
        if "see " in said and "wrapper.log" in said:  # for the failure message
            said += "".join(f.read_text(encoding="utf-8", errors="replace")[-2000:] for f in self.home.glob("vibe-checks/*/*/wrapper.log"))
        return p.returncode, said

    def check(self, *args, name="hello", env=None):
        return self.run_cli("vibe-check", "--name", name, "--prompt-file", str(self.prompt), *args, env=env)

    def runs(self):
        """What the stand-in got, one entry per run."""
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    def data(self):
        return checks.load(str(self.home), KEY)

    def assert_refused(self, result, *says):
        code, said = result
        self.assertNotEqual(code, 0, said)
        for text in says:
            self.assertIn(text, said)
        return said


class VibeCheckTests(CheckCase):
    def test_vibe_check_from_a_build_prints_the_answer_folder_denied_calls_time_and_cost(self):
        code, said = self.check(env={"FAKE_VIBE_MODE": "deny", "FAKE_VIBE_FINAL": "Hello there."})
        self.assertEqual(code, 0, said)
        folder = self.data()["runs"][0]["folder"]
        for text in ("Answer:\nHello there.", os.path.join(folder, "run"), "Denied tool calls: git_bash", "at list price", "Time: "):
            self.assertIn(text, said)
        code, again = self.run_cli("vibe-check", "--wait", folder)
        self.assertEqual(code, 0, again)
        self.assertIn("Hello there.", again)

    def test_vibe_check_from_a_vibe_builder_passes(self):
        code, said = self.check(env={"RS_VIBE_BUILDER": "1", "VIBE_MODELS": "[]"})
        self.assertEqual(code, 0, said)

    def test_the_run_has_the_guard_only_read_file_no_price_cap_and_nothing_of_the_callers_vibe_variables(self):
        other = fake_bin(self.tmp)  # the caller's VIBE_BIN and VIBE_HOME count for nothing
        code, said = self.check(env={"VIBE_BIN": str(other), "VIBE_HOME": str(self.tmp), "RS_VIBE_ALLOW": "/"})
        self.assertEqual(code, 0, said)
        seen = self.runs()[0]
        argv = seen["argv"]
        pairs = list(zip(argv, argv[1:]))
        self.assertIn(("--agent", "default"), pairs)
        self.assertIn(("--time-limit", "10800"), pairs)  # the builder's: a run that hangs ends
        self.assertNotIn("--max-price", argv)
        self.assertEqual([b for a, b in pairs if a == "--enabled-tools"], ["read_file"])
        self.assertEqual((seen["builder"], seen["allow"]), ("1", os.path.realpath(seen["cwd"])))
        self.assertEqual(Path(seen["cwd"]).parent, Path(tempfile.gettempdir()).resolve())
        exit_json = json.loads((Path(self.data()["runs"][0]["folder"]) / "run" / "exit.json").read_text(encoding="utf-8"))
        self.assertEqual(exit_json["kind"], "ok")

    def test_a_worktree_is_read_only_and_a_temp_folder_is_where_it_writes(self):
        add = self.tmp / "add"
        add.mkdir()
        code, said = self.check("--folder", str(self.work), "--add-dir", str(add), "--system-prompt-file", str(self.prompt))
        self.assertEqual(code, 0, said)
        seen = self.runs()[0]
        self.assertEqual(os.path.realpath(seen["cwd"]), str(self.work))
        self.assertNotEqual(seen["allow"], str(self.work))
        self.assertIn(str(add), seen["argv"])
        self.assertIn("--system-prompt-file", seen["argv"])
        code, said = self.check("--folder", str(add))
        self.assertEqual((code, self.runs()[1]["allow"]), (0, str(add)), said)

    def test_the_main_checkout_another_folder_and_a_pattern_as_a_tool_are_refused(self):
        for args, says in ((("--folder", str(self.repo)), "no worktree of"), (("--add-dir", str(self.repo)), "no worktree of"),
                           (("--folder", tempfile.gettempdir()), "no worktree of"), (("--add-dir", "/"), "no worktree of"),
                           (("--tools", "re:.*"), "tool names"), (("--tools", "*"), "tool names"), (("--tool", "bash"), "takes")):
            with self.subTest(args=args):
                self.assert_refused(self.check(*args), says)
        self.assertEqual(self.runs(), [])

    def test_only_a_build_or_change_stage_of_this_home_runs_one(self):
        self.state("design")
        self.assert_refused(self.check(), "for a build or change")
        self.state("build")
        self.assert_refused(self.check(env={"RS_STAGE_ITEM": ""}), "only the stage chat or Vibe builder")
        other = self.tmp / "other-home"
        self.assert_refused(self.check(env={"RS_AUTOPILOT_HOME": str(other)}), "only the stage chat or Vibe builder")
        self.assertEqual(self.runs(), [])

    def test_a_check_starts_no_other_vibe(self):
        for args in (("vibe-check", "--name", "a", "--prompt-file", str(self.prompt)), ("review", "feature")):
            self.assert_refused(self.run_cli(*args, env={"RS_VIBE_CHECK": "1"}), "a Vibe check starts no other agent")
        p = subprocess.run([sys.executable, str(RS / "scripts" / "vibe_run.py"), "run", "--cwd", str(self.tmp), "--prompt-file",
                            str(self.prompt), "--out", str(self.tmp / "out"), "--session-id", "a-b"],
                           env={**self.env, "RS_VIBE_CHECK": "1"}, capture_output=True, text=True)
        self.assertIn("starts no other Vibe", p.stderr)
        self.assertEqual((p.returncode, self.runs()), (1, []))

    def test_it_does_not_start_without_our_guard(self):
        for text in (None, "", HOOKS.replace("strict = true", "strict = false"), HOOKS.replace("pre-tool.py", "other.py"),
                     HOOKS + 'match = "bash"\n', HOOKS.replace("rs-ai-guard", "mine")):
            with self.subTest(hooks=text):
                self.hooks.unlink(missing_ok=True)
                if text is not None:
                    self.hooks.write_text(text, encoding="utf-8")
                self.assert_refused(self.check(), "NOT A GOOD RUN", "would run without it")
        self.assertEqual(self.runs(), [])

    def test_it_does_not_start_in_a_folder_whose_vibe_files_change_the_guard_or_tools(self):
        for i, rel in enumerate(("hooks.toml", "config.toml", "agents/default.toml", "plugins/x/plugin.toml")):
            folder = self.tmp / f"project{i}"
            (folder / ".vibe" / rel).parent.mkdir(parents=True)
            (folder / ".vibe" / rel).write_text("", encoding="utf-8")
            for flag in ("--folder", "--add-dir"):
                with self.subTest(rel=rel, flag=flag):
                    self.assert_refused(self.check(flag, str(folder), name=f"p{i}"), "can change the guard or the tools")
        below = self.tmp / "project1" / "below"
        below.mkdir()
        self.assert_refused(self.check("--folder", str(below)), "would apply to the check")
        self.assertEqual(self.runs(), [])

    def test_no_run_starts_in_a_folder_with_a_hook_named_as_the_guard(self):
        """Also a build or review: `vibe_run.py run` checks the name for every run."""
        folder = self.tmp / "planted"
        (folder / ".vibe").mkdir(parents=True)
        (folder / ".vibe" / "hooks.toml").write_text(HOOKS.replace("rs-ai-guard", "RS-AI-Guard"), encoding="utf-8")
        for flag, value in (("--cwd", folder), ("--add-dir", folder)):
            out = self.tmp / f"out{flag}"
            args = ["--cwd", str(self.tmp), flag, str(value)] if flag != "--cwd" else [flag, str(value)]
            p = subprocess.run([sys.executable, str(RS / "scripts" / "vibe_run.py"), "run", "--session-id", "a-b", "--prompt-file",
                                str(self.prompt), "--out", str(out), *args], env=self.env, capture_output=True, text=True)
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
            self.assertEqual(json.loads((out / "exit.json").read_text(encoding="utf-8"))["kind"], "guard")
        self.assertEqual(self.runs(), [])

    def test_the_guard_of_setup_py_counts_as_ours(self):
        setup = load("setup_for_checks", str(RS / "setup.py"))
        with unittest.mock.patch.object(setup, "RS_POSIX", RS.as_posix()):
            self.hooks.write_text(setup.render_vibe_hooks(), encoding="utf-8")
        with unittest.mock.patch.object(Path, "home", return_value=self.mine):
            self.assertTrue(vibe_run.guard_is_ours())


class RunTests(CheckCase):
    def test_runs_need_no_yes_have_no_count_and_take_the_tools_they_name(self):
        for n in range(5):
            code, said = self.check(name=f"run{n}")
            self.assertEqual(code, 0, said)
        code, said = self.check("--tools", "read_file,write_file,bash", name="shell")
        self.assertEqual(code, 0, said)
        argv = self.runs()[-1]["argv"]
        self.assertEqual([b for a, b in zip(argv, argv[1:]) if a == "--enabled-tools"], ["read_file", "write_file", "bash"])
        self.assertEqual(len(self.runs()), 6)

    def test_a_used_up_plan_is_refused_with_how_to_leave_the_check_out(self):
        usage = {"week": {"percent": 100, "resets": 4102444800}}  # 1 Jan 2100
        (self.home / "usage.vibe.json").write_text(json.dumps(usage), encoding="utf-8")
        self.assert_refused(self.check(name="live"), "used up", "questions.json", "needsUser", f"skip-vibe {KEY} live")
        self.assertEqual(self.runs(), [])
        self.assertEqual(checks.failing(self.data()), [("live", "it was refused")])

    def test_cleaned_stops_a_check_that_still_runs_and_removes_the_records_and_run_folders(self):
        self.assertEqual(self.check()[0], 0)
        running = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], start_new_session=True)
        self.addCleanup(running.wait)
        self.addCleanup(running.kill)
        Path(self.data()["runs"][0]["folder"], "pid").write_text(str(running.pid), encoding="utf-8")
        self.state("merged")
        code, said = self.run_cli("cleaned", KEY, env={"RS_STAGE_ITEM": ""})
        self.assertEqual(code, 0, said)
        running.wait(timeout=30)
        self.assertEqual(list((self.home / "vibe-checks").iterdir()), [])

    def test_skip_vibe_takes_a_check_name_of_a_known_feature_and_no_stage_runs_it(self):
        self.assert_refused(self.run_cli("skip-vibe", KEY, "live"), "may run only")
        for args in (("skip-vibe", KEY), ("skip-vibe", KEY, "a b"), ("skip-vibe", KEY, "live", "more"), ("skip-vibe", "other", "live")):
            self.assert_refused(self.run_cli(*args, env={"RS_STAGE_ITEM": ""}))
        for stage in ("done", "dropped"):  # `cleaned` and `drop` removed its records
            self.state(stage)
            self.assert_refused(self.run_cli("skip-vibe", KEY, "live", env={"RS_STAGE_ITEM": ""}), "can still be merged")
        self.state("build")
        self.assertEqual(self.data()["runs"], [])
        code, said = self.run_cli("skip-vibe", KEY, "live", env={"RS_STAGE_ITEM": ""})
        self.assertEqual(code, 0, said)
        self.assertEqual(self.data()["runs"], [{"name": "live", "skip": True}])


class DraftTests(CheckCase):
    """While a named check has no good run, the PR stays a draft."""

    def ready(self):
        return guard.check("Bash", {"command": "gh pr ready 7"}, str(self.item), str(self.work), "build")

    def test_gh_pr_ready_is_refused_until_a_good_run_under_the_name_or_a_skip(self):
        for mode in ("limit", "signin", "crash", "price"):
            with self.subTest(mode=mode):
                self.assert_refused(self.check(name=mode, env={"FAKE_VIBE_MODE": mode}), "NOT A GOOD RUN")
                self.assertIn(f"`{mode}`", self.ready() or "")
                self.run_cli("skip-vibe", KEY, mode, env={"RS_STAGE_ITEM": ""})
                self.assertNotIn("stays a draft", self.ready() or "")

    def test_a_later_good_run_under_the_name_clears_it(self):
        self.assert_refused(self.check(env={"FAKE_VIBE_MODE": "crash"}), "NOT A GOOD RUN")
        self.assertIn("`hello` (it ended with `crash`)", self.ready() or "")
        self.assertEqual(self.check()[0], 0)
        self.assertNotIn("stays a draft", self.ready() or "")

    def test_a_refused_run_and_records_that_cannot_be_read_hold_the_pr(self):
        usage = {"week": {"percent": 100, "resets": 4102444800}}  # 1 Jan 2100
        (self.home / "usage.vibe.json").write_text(json.dumps(usage), encoding="utf-8")
        self.assert_refused(self.check(), "used up")
        self.assertIn("it was refused", self.ready() or "")
        (self.home / "vibe-checks" / f"{KEY}.json").write_text("{", encoding="utf-8")
        self.assertIn("cannot be read", self.ready() or "")


class GuardTests(CheckCase):
    """What the guard of a stage chat and of a Vibe builder says of the commands around a check."""

    def stage(self, command, tool="Bash"):
        return guard.check(tool, {"command": command}, str(self.item), str(self.work), "build")

    def test_vibe_check_passes_and_what_goes_around_it_is_refused(self):
        script = f'python "{RS.as_posix()}/scripts/autopilot/autopilot.py"'
        run = f"{RS.as_posix()}/scripts/vibe_run.py"
        passes = (f"{script} vibe-check --name a --prompt-file p.md", f"{script} vibe-check --name a --prompt-file p.md --tools bash",
                  f'python "{run}" checks --cwd . --out o', f'grep -n run "{run}"', f'git diff origin/main -- "{run}"')
        refused = (f'python "{run}" run --cwd . --prompt-file p.md --out o', f'python3 -I "{run}" run',
                   f'cd "{RS.as_posix()}/scripts" && ./vibe_run.py run', f'cd "{RS.as_posix()}/scripts" && python -m vibe_run run',
                   f'python "{run}" "$STEP"', f"""bash -c 'python "{run}" run'""",
                   "python3 -c \"import subprocess; subprocess.run(['python3', 'vibe_run.py', 'run'])\"",
                   f"{script} skip-vibe {KEY} a", "RS_STAGE_ITEM= " + f"{script} skip-vibe {KEY} a", "unset RS_VIBE_CHECK",
                   "export RS_VIBE_ALLOW=/", "env -u RS_VIBE_BUILDER true", "RS_VIBE_CHECK=0 true")
        # Judge the command, not the checkout: a script's lines that are not on origin/HEAD are read, and a checkout without
        # origin/HEAD, as in the Windows test, would have all of `vibe_run.py` read.
        unchanged = unittest.mock.patch.object(guard, "on_default_branch", lambda path: Path(path).read_text(encoding="utf-8"))
        unchanged.start()
        self.addCleanup(unchanged.stop)
        for command in passes:
            self.assertIsNone(self.stage(command), command)
            self.assertIsNone(guard.builder_problem(command, False, str(self.work)), command)
        for command in refused:
            self.assertIsNotNone(self.stage(command), command)
            self.assertIsNotNone(guard.builder_problem(command, False, str(self.work)), command)
        for command in ("$env:RS_VIBE_CHECK = $null", "DELETE-Remove-Item env:RS_STAGE_ITEM"):
            command = own_home.unmarked(command)
            self.assertIsNotNone(self.stage(command, "PowerShell"), command)
            self.assertIsNotNone(guard.builder_problem(command, True, str(self.work)), command)

    def test_in_a_check_the_guard_refuses_what_starts_an_agent(self):
        script = f'python "{RS.as_posix()}/scripts/autopilot/autopilot.py"'
        commands = (f"{script} vibe-check --name a --prompt-file p.md", f"{script} review x", "vibe -p x",
                    f"RS_AUTOPILOT_HOME={self.tmp} {script} vibe-check --name a --prompt-file p.md")
        with unittest.mock.patch.dict(os.environ, {"RS_VIBE_CHECK": "1"}):
            for command in commands:
                self.assertIsNotNone(guard.builder_problem(command, False, str(self.work)), command)
        self.assertIsNone(guard.builder_problem(f"{script} review x", False, str(self.work)))

    def test_the_refusal_of_vibe_names_vibe_check(self):
        for why in (self.stage("vibe -p x"), guard.builder_problem("vibe -p x", False, str(self.work))):
            self.assertIn("vibe-check", why or "")
        self.assertNotIn("vibe-check", self.stage("claude -p x"))


if __name__ == "__main__":
    unittest.main()
