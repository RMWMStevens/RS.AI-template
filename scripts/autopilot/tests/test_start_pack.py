"""Tests for the start pack of a design chat (autopilot.py write_start_pack) and for the guards letting the notes
search and the outline run (scripts/notes.py, scripts/outline.py). Run from the RS.AI folder: python hooks/tests/run_parallel.py
"""
import own_home  # noqa: F401  (first: the empty home of this run)

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(KIT)).replace("\\", "/")
HOME = tempfile.mkdtemp(prefix="rs-start-pack-test-")
os.environ["RS_AUTOPILOT_HOME"] = HOME


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


with mock.patch.dict(os.environ, {"USERPROFILE": HOME, "HOME": HOME}):  # no path set at load is this PC's own
    ap = load("autopilot_start_pack_test", os.path.join(KIT, "autopilot.py"))
guard = load("guard_start_pack_test", os.path.join(KIT, "hooks", "guard.py"))
ADAPTER = os.path.join(ROOT, "vibe", "pre-tool.py")


def tearDownModule():
    import shutil
    shutil.rmtree(HOME, ignore_errors=True)


class StartPackTests(unittest.TestCase):
    """The pack a design chat gets: the search, the last commits and the open PRs, each fail-soft."""

    def setUp(self):
        self.item_dir = ap.item_file("k1", "")
        os.makedirs(self.item_dir, exist_ok=True)
        self.repo = os.path.join(HOME, "repo")
        os.makedirs(self.repo, exist_ok=True)
        self.note = os.path.join(HOME, "20261230-feature-x.md")
        self.item = {"key": "k1", "title": "Feature X", "repo": self.repo, "note": self.note}
        self.pack = ap.item_file("k1", "start-pack.md")
        if os.path.exists(self.pack):
            os.remove(self.pack)  # each test starts with no pack

    def read_pack(self):
        with open(self.pack, encoding="utf-8") as f:
            return f.read()

    def fake_run(self, search_out="SEARCH OUTPUT", search_code=0, log_code=0, prs=()):
        """A run that answers the search, the default branch, the log and the PR list; anything else is a test bug."""
        def run(args, timeout=120, cwd=None, env=None, flags=0):
            if any("notes.py" in str(a) for a in args):
                return search_code, search_out, ""
            if args[0] == "gh":
                return 0, json.dumps(list(prs)), ""
            if "symbolic-ref" in args:
                return 0, "origin/main", ""
            if "log" in args:
                return log_code, ("abc1234 2026-12-30 a subject" if log_code == 0 else ""), ("git failed" if log_code else "")
            raise AssertionError(f"unexpected call: {args}")
        return run

    def prs(self):
        return [{"number": 1, "title": "Own PR", "headRefName": "feature", "baseRefName": "main",
                 "isCrossRepository": False, "files": [{"path": f"f{i}.py"} for i in range(20)]},
                {"number": 2, "title": "Fork PR", "headRefName": "patch", "baseRefName": "main",
                 "isCrossRepository": True, "files": [{"path": "x.py"}]}]

    def test_the_pack_holds_the_search_the_commits_and_the_open_prs(self):
        with mock.patch.object(ap, "run", self.fake_run(prs=self.prs())):
            ap.write_start_pack(self.item)
        text = self.read_pack()
        self.assertIn("SEARCH OUTPUT", text)
        self.assertIn("## Last 15 commits of origin/main", text)
        self.assertIn("abc1234 2026-12-30 a subject", text)
        self.assertIn("#1 Own PR (feature -> main)", text)
        self.assertNotIn("Fork PR", text)  # a fork PR stays out: its text comes from outsiders
        self.assertEqual(text.count("f1.py"), 1)
        self.assertIn("f14.py", text)
        self.assertNotIn("f15.py", text)  # at most 15 files a PR

    def test_the_search_leaves_out_the_features_own_note(self):
        seen = []

        def run(args, timeout=120, cwd=None, env=None, flags=0):
            seen.append(args)
            return self.fake_run()(args, timeout, cwd, env, flags)

        with mock.patch.object(ap, "run", run):
            ap.write_start_pack(self.item)
        search = next(a for a in seen if any("notes.py" in str(x) for x in a))
        self.assertIn("--without", search)
        self.assertIn("20261230-feature-x.md", search)
        self.assertIn("Feature X", search)
        self.assertIn("--repo", search)

    def test_a_part_that_fails_says_so_in_one_line_and_the_pack_is_still_written(self):
        with mock.patch.object(ap, "run", mock.Mock(side_effect=subprocess.TimeoutExpired("python", 30))):
            ap.write_start_pack(self.item)
        text = self.read_pack()
        self.assertIn("The search failed or took over 30 s", text)
        self.assertIn("Git failed or took over 30 s", text)
        self.assertIn("GitHub failed or took over 30 s", text)

    def test_a_search_that_exits_nonzero_says_so(self):
        with mock.patch.object(ap, "run", self.fake_run(search_out="no git repo", search_code=2)):
            ap.write_start_pack(self.item)
        self.assertIn("The search did not run (exit 2): no git repo", self.read_pack())

    def test_a_git_log_that_fails_says_so_while_the_other_parts_are_there(self):
        with mock.patch.object(ap, "run", self.fake_run(log_code=1, prs=self.prs())):
            ap.write_start_pack(self.item)
        text = self.read_pack()
        self.assertIn("Git failed", text)
        self.assertIn("SEARCH OUTPUT", text)  # the search part is still there
        self.assertIn("#1 Own PR", text)  # the PR part is still there

    def test_an_earlier_pack_is_never_left_in_place(self):
        with open(self.pack, "w", encoding="utf-8") as f:
            f.write("STALE MARKER\n")
        with mock.patch.object(ap, "run", mock.Mock(side_effect=OSError("no python"))):
            ap.write_start_pack(self.item)
        self.assertNotIn("STALE MARKER", self.read_pack())

    def test_an_unset_origin_head_says_so_and_names_no_guessed_branch(self):
        def run(args, timeout=120, cwd=None, env=None, flags=0):
            if "symbolic-ref" in args:
                return 1, "", "fatal: ref refs/remotes/origin/HEAD\nis not a symbolic ref\n"
            return self.fake_run()(args, timeout, cwd, env, flags)

        with mock.patch.object(ap, "run", run):
            ap.write_start_pack(self.item)
        text = self.read_pack()
        self.assertIn("is not a symbolic ref", text)
        self.assertNotIn("Last 15 commits", text)

    def test_a_failure_text_of_many_lines_becomes_one_line(self):
        def run(args, timeout=120, cwd=None, env=None, flags=0):
            if any("notes.py" in str(a) for a in args):
                return 2, "", "search\nbroke\n"
            if "log" in args:
                return 1, "", "git\nbroke\n"
            if args[0] == "gh":
                return 1, "", "gh\nbroke\n"
            return self.fake_run()(args, timeout, cwd, env, flags)

        with mock.patch.object(ap, "run", run):
            ap.write_start_pack(self.item)
        text = self.read_pack()
        for said in ("search broke", "git broke", "gh broke"):
            self.assertIn(said, text)

    def test_a_pack_that_cannot_be_removed_or_written_is_logged_and_not_named(self):
        for name in ("os.remove", "builtins.open"):
            logged = []
            with mock.patch.object(ap, "run", self.fake_run()), \
                    mock.patch.object(ap, "log", logged.append), \
                    mock.patch(name, mock.Mock(side_effect=PermissionError("held open"))):
                self.assertIs(ap.design_pack(self.item, "design"), False, name)
            self.assertIn("held open", logged[0])

    def test_the_two_git_calls_share_one_time_limit(self):
        clock, limits = [1000.0], {}

        def run(args, timeout=120, cwd=None, env=None, flags=0):
            for call in ("symbolic-ref", "log"):
                if call in args:
                    limits[call] = timeout
            if "symbolic-ref" in args:
                clock[0] += 20
            return self.fake_run()(args, timeout, cwd, env, flags)

        with mock.patch.object(ap, "run", run), mock.patch.object(ap.time, "monotonic", lambda: clock[0]):
            ap.write_start_pack(self.item)
        self.assertEqual(limits, {"symbolic-ref": ap.PACK_SECONDS, "log": ap.PACK_SECONDS - 20})

    def test_git_that_ends_after_the_time_limit_is_said_to_have_failed(self):
        for first, second in ((29.5, 0.6), (30.5, 0)):
            clock, limits = [1000.0], []

            def run(args, timeout=120, cwd=None, env=None, flags=0):
                for call, takes in (("symbolic-ref", first), ("log", second)):
                    if call in args:
                        limits.append(timeout)
                        clock[0] += takes
                return self.fake_run()(args, timeout, cwd, env, flags)

            with mock.patch.object(ap, "run", run), mock.patch.object(ap.time, "monotonic", lambda: clock[0]):
                ap.write_start_pack(self.item)
            text = self.read_pack()
            self.assertIn("over the time limit", text, first)
            self.assertNotIn("Last 15 commits", text, first)
            self.assertEqual(limits[1:], [0.5] if second else [], first)  # never more time than is left

    def test_git_is_not_called_again_once_no_time_is_left(self):
        # the clock's readings: the limit is set, the first call starts and ends in time, then the time is up
        clock = iter([1000.0, 1000.0, 1029.9, 1030.0, 1030.0])
        asked = []

        def run(args, timeout=120, cwd=None, env=None, flags=0):
            asked.extend(c for c in ("symbolic-ref", "log") if c in args)
            return self.fake_run()(args, timeout, cwd, env, flags)

        with mock.patch.object(ap, "run", run), mock.patch.object(ap.time, "monotonic", lambda: next(clock)):
            ap.write_start_pack(self.item)
        self.assertEqual(asked, ["symbolic-ref"])
        self.assertIn("over the time limit", self.read_pack())
        self.assertNotIn("Last 15 commits", self.read_pack())

    def test_the_design_prompt_names_the_pack_only_when_it_exists(self):
        item = dict(self.item)
        with mock.patch.object(ap, "limits", lambda acct: {"planDoc": True}):
            self.assertNotIn("start-pack.md", ap.stage_prompt(item, "design"))
            with open(self.pack, "w", encoding="utf-8") as f:
                f.write("pack\n")
            prompt = ap.stage_prompt(item, "design")
            self.assertIn("start-pack.md", prompt)
            self.assertTrue(prompt.startswith("/rs:design "))  # the slash command stays first
            # when this start could not write the pack, the prompt does not name the stale file
            self.assertNotIn("start-pack.md", ap.stage_prompt(item, "design", pack_written=False))

    def test_start_stage_writes_the_pack_for_a_design_and_not_for_a_build(self):
        written = []
        chat = {"id": "c1", "cwd": self.repo}
        with mock.patch.multiple(ap, write_item_json=lambda i: None, builder_of=lambda *a: "claude",
                                 trust_clone=lambda *a: "", claude_bg=lambda *a: dict(chat),
                                 stage_prompt=lambda *a, **kw: "go", usage_note=lambda *a: None,
                                 claude_build_cause=lambda *a: None, lower_chat=lambda *a: None,
                                 check_cwd=lambda *a: None, report=lambda *a: None, log=lambda *a: None,
                                 write_start_pack=lambda item: written.append(item["key"]) or True):
            self.assertTrue(ap.start_stage({}, dict(self.item), "design"))
            self.assertEqual(written, ["k1"])
            self.assertTrue(ap.start_stage({}, dict(self.item), "build"))
            self.assertEqual(written, ["k1"])  # a build gets no pack

    def test_start_stage_still_starts_when_the_pack_cannot_be_written(self):
        chat = {"id": "c1", "cwd": self.repo}
        with mock.patch.multiple(ap, write_item_json=lambda i: None, builder_of=lambda *a: "claude",
                                 trust_clone=lambda *a: "", claude_bg=lambda *a: dict(chat),
                                 stage_prompt=lambda *a, **kw: "go", usage_note=lambda *a: None,
                                 claude_build_cause=lambda *a: None, lower_chat=lambda *a: None,
                                 check_cwd=lambda *a: None, report=lambda *a: None, log=lambda *a: None,
                                 write_start_pack=mock.Mock(side_effect=OSError("file held open"))):
            self.assertTrue(ap.start_stage({}, dict(self.item), "design"))


class SearchScriptGuardTests(unittest.TestCase):
    """Both new commands pass the autopilot's guard in every stage and the Vibe adapter as a builder run (R15)."""

    @classmethod
    def setUpClass(cls):
        cls.top = tempfile.mkdtemp(prefix="rs-guard-scripts-test-").replace("\\", "/")
        cls.item = os.path.join(cls.top, "home", "items", "k")
        cls.repo = os.path.join(cls.top, "repo")
        os.makedirs(cls.item)
        os.makedirs(cls.repo)
        subprocess.run(["git", "init", "-q", "-b", "main", cls.repo], check=True)
        cls.commands = [f'python "{ROOT}/scripts/notes.py" find "shopping list" --repo "{cls.repo}"',
                        f'python "{ROOT}/scripts/outline.py" "{ROOT}/scripts/autopilot/autopilot.py" --show stage_prompt',
                        f'python "{ROOT}/scripts/outline.py" "{ROOT}/scripts/autopilot/autopilot.py"']

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls.top, ignore_errors=True)

    def test_the_guard_lets_both_commands_run_in_every_stage(self):
        for stage in ("design", "build", "change", "ask"):
            for command in self.commands:
                why = guard.check("Bash", {"command": command}, self.item, self.repo, stage)
                self.assertIsNone(why, f"{stage}: {command}: {why}")

    def test_the_vibe_adapter_lets_both_commands_run_as_a_builder(self):
        for command in self.commands:
            env = {k: v for k, v in os.environ.items() if k != "RS_VIBE_BUILDER"}
            env["RS_VIBE_BUILDER"] = "1"
            data = {"tool_name": "git_bash", "tool_input": {"command": command}, "cwd": ROOT}
            p = subprocess.run([sys.executable, "-I", ADAPTER], input=json.dumps(data), env=env,
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(p.stdout.strip(), "", f"{command}: {p.stdout}")


if __name__ == "__main__":
    unittest.main()
