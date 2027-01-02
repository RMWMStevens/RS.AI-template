"""Tests for addons/windows-test/runner.py: what it tests, what the sandbox gets, what is read from it, and what goes
to GitHub. GitHub, Windows and the sandbox are faked; git runs for real on throwaway repos.
Run from the RS.AI folder: python hooks/tests/run_parallel.py
"""
import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import subprocess
import sys
import tempfile
import time
import types
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "hooks" / "tests"))
from git_fixture import copy_repos, load, remove_tree, turn_off_git_maintenance  # noqa: E402

turn_off_git_maintenance()
os.environ.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
                  GIT_COMMITTER_EMAIL="t@example.invalid")
runner = load("windows_runner", ROOT / "addons" / "windows-test" / "runner.py")

NOTE_FILE = "projects/claude-improvement/20260101-note.md"
MAIN_FILES = {
    "hooks/tests/test_a.py": "a = 1\n",
    "hooks/tests/test_b.py": "b = 1\n",
    "hooks/tests/run_pii_fixtures.py": "pii = 1\n",
    "addons/windows-test/inside.ps1": "# inside\n",
    "addons/windows-test/installers.json": "{}\n",
    "projects/README.md": "projects\n",
    "scripts/main_check.py": (ROOT / "scripts" / "main_check.py").read_text(encoding="utf-8"),
    NOTE_FILE: "a note\n",
}


def run_git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, text=True).stdout.strip()


def commit_files(folder, files, message="change"):
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    run_git(folder, "add", "-A")
    run_git(folder, "commit", "-qm", message)
    return run_git(folder, "rev-parse", "HEAD")


def temp(case, prefix="rs-wt-"):
    folder = Path(tempfile.mkdtemp(prefix=prefix))
    case.addCleanup(remove_tree, folder)
    return folder


def patch(case, owner, name, value):
    patcher = mock.patch.object(owner, name, value)
    patcher.start()
    case.addCleanup(patcher.stop)
    return value


class Clock:
    """The `time` of runner.py: sleeping moves it on at once."""

    def __init__(self):
        self.now = 0

    def fake(self):
        return types.SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep, time=time.time,
                                     strftime=time.strftime)

    def sleep(self, seconds):
        self.now += seconds


class Repo(unittest.TestCase):
    """A throwaway RS.AI with a bare origin, main pushed, and runner.WORK in a throwaway folder."""

    @classmethod
    def setUpClass(cls):
        """The repo and its origin, built once: each test gets a copy."""
        cls.template = Path(tempfile.mkdtemp(prefix="rs-wt-template-"))
        cls.addClassCleanup(remove_tree, cls.template)
        origin, rs = cls.template / "origin.git", cls.template / "rs"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(rs)], check=True)
        cls.main = commit_files(rs, MAIN_FILES, "main")
        run_git(rs, "remote", "add", "origin", origin.as_posix())
        run_git(rs, "push", "-q", "origin", "main")
        run_git(rs, "fetch", "-q", "origin")

    def setUp(self):
        self.tmp = temp(self)
        self.origin, self.rs = self.tmp / "origin.git", self.tmp / "rs"
        copy_repos(self.template, self.tmp)
        self.work = self.tmp / "work"
        self.patch("WORK", self.work)
        self.patch("CHECKED", "refs/remotes/origin/main")  # as the task's start: a folder origin passes the check

    def patch(self, name, value):
        return patch(self, runner, name, value)

    def branch(self, files, number=1):
        """A PR's head on origin, from main; the checkout goes back to main."""
        run_git(self.rs, "checkout", "-qb", f"pr{number}", self.main)
        head = commit_files(self.rs, files)
        run_git(self.rs, "push", "-q", "origin", f"{head}:refs/pull/{number}/head")
        run_git(self.rs, "checkout", "-q", "main")
        return head

    def push_main(self, files):
        self.main = commit_files(self.rs, files)
        run_git(self.rs, "push", "-q", "origin", "main")

    def refs(self):
        return [line.split("\t")[1] for line in run_git(self.rs, "ls-remote", "origin", "refs/windows-test/*").splitlines()]

    def outside(self):
        """Every reference of the origin that is not a saved output."""
        return [line for line in run_git(self.rs, "ls-remote", "origin").splitlines() if "refs/windows-test/" not in line]


def pr(number, head, files=("hooks/tests/test_a.py",), labels=(), state=None, **extra):
    rollup = [{"context": "Windows test", "state": state}] if state else []
    return {"number": number, "headRefOid": head, "baseRefName": "main", "isDraft": False, "isCrossRepository": False,
            "author": {"login": "O"}, "labels": [{"name": name} for name in labels],
            "files": [{"path": path} for path in files], "statusCheckRollup": rollup, **extra}


def answer(out, suite=0, pii=0, secrets=0, lines="173 of 173 runs passed\n"):
    """What inside.ps1 leaves in `out` after a full test."""
    (out / "suite.txt").write_text(lines, encoding="utf-8")
    (out / "steps.txt").write_text("done\n", encoding="utf-8")
    (out / "result.json").write_text(json.dumps({"suite": suite, "pii": pii, "secrets": secrets, "seconds": 312}),
                                     encoding="utf-8")


FAILED = "FAILED in hooks\\tests: test_a.ATests.test_x\nTraceback\n\n172 of 173 runs passed\n"


# What a rerun of only the failed files writes when a test fails again
RERUN_FAILED = ("FAIL: test_x (test_a.ATests.test_x)\nTraceback (most recent call last):\nAssertionError: 1 != 2\n"
                "ERROR: test_y (test_a.ATests.test_y)\nFAILED (failures=1, errors=1)\n")


class Sandbox:
    """A stand-in for `wsb` and for inside.ps1. Each test takes the next of `plan`: "pass" or "fail", with "-game" when a
    full-screen program opens during it; "game" (one opens, no answer), "gone" (the sandbox disappears), "silent" (no
    answer), "dirty" (something is left) or "no-clean" (no answer about the clean-up)."""

    def __init__(self):
        self.running, self.calls, self.tests, self.plan, self.lines = [], [], [], [], FAILED
        # tests: (sandbox, number in it, files or None) of each test so far
        self.made, self.game, self.answering, self.sticks, self.setup_fails = 0, False, True, False, False
        self.on_test = lambda: None

    def wsb(self, *args):
        self.calls.append(args[0])
        if args[0] == "list":
            return json.dumps({"WindowsSandboxEnvironments": [{"Id": name} for name in self.running]})
        if args[0] == "start":
            self.made += 1
            self.running.append(f"S{self.made}")
            return json.dumps({"Id": f"S{self.made}"})
        if self.sticks:
            raise RuntimeError("wsb stop failed")
        self.running.remove(args[2])
        return ""

    def program(self):
        return mock.Mock(poll=lambda: None)

    def command(self, sandbox, line):
        if self.answering:
            (runner.WORK / "out" / line.rsplit("\\", 1)[-1]).write_text("ok", encoding="utf-8")
        return self.program()

    def start_in(self, sandbox, number, step, token):
        out, source = runner.WORK / "out" / str(number), runner.WORK / "in" / str(number)
        if step == "Setup":
            failed = {"failed": "secedit: exit code 1"} if self.setup_fails else {}
            (out / "done.json").write_text(json.dumps({"token": token, **failed}), encoding="utf-8")
            return self.program()
        files = (source / "files.txt").read_text(encoding="utf-8").split() if (source / "files.txt").is_file() else None
        assert (source / "code.bundle").is_file() and (source / "inside.ps1").is_file()
        self.tests.append((sandbox, number, files))
        how = self.plan.pop(0)
        self.on_test()
        how, game = how.removesuffix("-game"), how.endswith("game")
        self.game = self.game or game
        if how == "gone":
            self.running.remove(sandbox)
        if how in ("game", "gone", "silent"):
            return self.program()
        if files is None:
            answer(out) if how != "fail" else answer(out, suite=1, lines=self.lines)
        else:
            (out / "suite.txt").write_text(RERUN_FAILED if how == "fail" else "OK\n", encoding="utf-8")
            (out / "result.json").write_text(json.dumps({"ran": len(files), "failed": int(how == "fail"), "seconds": 1}),
                                             encoding="utf-8")
        (out / "done.json").write_text(json.dumps({"token": token}), encoding="utf-8")
        if how != "no-clean":
            (out / "clean.json").write_text(json.dumps(
                {"token": token, "removed": {"programs": 1, "tasks": 1, "files": 2},
                 "left": ["C:\\ProgramData\\x"] if how == "dirty" else []}), encoding="utf-8")
        return self.program()

    def use(self, case):
        """Puts this stand-in in the place of the sandbox and of what the runner reads of the PC."""
        self.clock, self.written = Clock(), 0

        def bytes_written():
            self.written += 100 * 2**20
            return self.written

        for name, value in (("wsb", self.wsb), ("command", self.command), ("start_in", self.start_in),
                            ("sandbox_memory", lambda: 900), ("cpu_times", lambda: (0, 0)),
                            ("bytes_written", bytes_written), ("open_handles", lambda: 5000),
                            ("time", self.clock.fake())):
            patch(case, runner, name, value)


class CandidateTests(unittest.TestCase):
    """Which PRs need a test."""

    def test_a_published_pr_of_the_owner_on_main_that_changes_more_than_docs(self):
        self.assertTrue(runner.wants_test(pr(1, "h"), "o"))
        self.assertTrue(runner.wants_test(pr(1, "h", state="PENDING"), "o"))
        self.assertTrue(runner.wants_test(pr(1, "h", files=["a.md"] * 100), "o"))  # gh lists 100 files at most

    def test_every_other_pr_is_left(self):
        for other in (pr(1, "h", files=["docs/a.md", "B.MD"]), pr(1, "h", isDraft=True), pr(1, "h", baseRefName="x"),
                      pr(1, "h", isCrossRepository=True), pr(1, "h", author={"login": "someone"}),
                      pr(1, "h", state="SUCCESS"), pr(1, "h", state="FAILURE"), pr(1, "h", state="ERROR")):
            self.assertFalse(runner.wants_test(other, "o"), other)

    def test_the_label_asks_for_a_new_test_of_a_head_with_a_result(self):
        self.assertTrue(runner.wants_test(pr(1, "h", state="FAILURE", labels=[runner.LABEL]), "o"))
        self.assertTrue(runner.wants_test(pr(1, "h", files=["x.md"], labels=[runner.LABEL]), "o"))  # renamed to .md
        self.assertTrue(runner.wants_test(pr(1, "h", files=["x.md"], state="PENDING"), "o"))  # the label is off by now

    def test_only_a_repo_of_the_owner(self):
        with mock.patch.object(runner, "show", return_value=b"Owner\n"):
            with mock.patch.object(runner, "git", return_value="https://github.com/owner/RS.AI.git"):
                self.assertEqual(runner.repo_of("rs"), ("owner/RS.AI", "Owner"))
            with mock.patch.object(runner, "git", return_value="https://github.com/other/RS.AI.git"):
                self.assertRaises(RuntimeError, runner.repo_of, "rs")


class PublishedTests(unittest.TestCase):
    def test_a_pr_was_published_when_it_last_left_draft_else_when_it_was_opened(self):
        nodes = [{"number": 1, "createdAt": "1970-01-01T00:01:00Z", "timelineItems": {"nodes": []}},
                 {"number": 2, "createdAt": "1970-01-01T00:01:00Z",
                  "timelineItems": {"nodes": [{"createdAt": "1970-01-01T00:05:00Z"}]}}]
        data = json.dumps({"data": {"repository": {"pullRequests": {"nodes": nodes}}}})
        with mock.patch.object(runner, "gh", return_value=data) as gh:
            self.assertEqual(runner.published_times("o/r"), {1: 60, 2: 300})
        self.assertEqual(gh.call_args.args[-4:], ("-f", "owner=o", "-f", "name=r"))


class CodeTests(Repo):
    """What the sandbox gets."""

    def test_the_bundle_holds_main_and_the_test_without_notes_or_history_and_no_checkout_changes(self):
        head = self.branch({"hooks/tests/test_a.py": "a = 2\n", NOTE_FILE: "another\n"})
        before = run_git(self.rs, "status", "--porcelain"), run_git(self.rs, "rev-parse", "HEAD")
        tree = runner.merged_tree(self.rs, self.main, head)
        self.work.mkdir(exist_ok=True)
        runner.bundle(self.rs, self.main, tree, self.work / "code.bundle")

        self.assertEqual((run_git(self.rs, "status", "--porcelain"), run_git(self.rs, "rev-parse", "HEAD")), before)
        self.assertEqual(run_git(self.rs, "for-each-ref", "refs/windows-test-work"), "")
        sandbox = self.tmp / "sandbox"
        subprocess.run(["git", "init", "-q", str(sandbox)], check=True)
        run_git(sandbox, "fetch", "-q", str(self.work / "code.bundle"), "refs/windows-test-work/head:refs/heads/suite")
        self.assertEqual(run_git(sandbox, "rev-list", "--count", "suite"), "2")
        self.assertEqual(run_git(sandbox, "show", "suite:hooks/tests/test_a.py"), "a = 2")
        self.assertEqual(run_git(sandbox, "show", "suite~1:hooks/tests/test_a.py"), "a = 1")
        files = run_git(sandbox, "ls-tree", "-r", "--name-only", "suite").splitlines()
        self.assertIn("projects/README.md", files)
        self.assertNotIn(NOTE_FILE, files)

    def test_code_over_the_limit_is_refused(self):
        self.patch("CODE_LIMIT", 5)
        self.assertRaises(runner.Stop, runner.small_tree, self.rs, f"{self.main}^{{tree}}")

    def test_this_repo_stays_under_the_limit(self):
        listing = subprocess.run(["git", "-C", str(ROOT), "ls-tree", "-r", "-z", "-l", "HEAD"], check=True,
                                 capture_output=True).stdout.split(b"\0")
        size = sum(int(line.split()[3]) for line in listing
                   if line and runner.goes_along(line.split(b"\t", 1)[1].decode()) and line.split()[3] != b"-")
        self.assertLess(size, runner.CODE_LIMIT)

    def test_the_sandbox_has_no_network_clipboard_or_graphics_and_one_writable_folder(self):
        tools = {"git": "C:/a & b/git-1", "python": "C:/a & b/python-1"}
        config = ET.fromstring(runner.sandbox_config("C:/a & b/in", "C:/a & b/out", tools))
        for name in ("Networking", "ClipboardRedirection", "PrinterRedirection", "AudioInput", "VGpu"):
            self.assertEqual(config.findtext(name), "Disable", name)
        folders = [(f.findtext("HostFolder"), f.findtext("SandboxFolder"), f.findtext("ReadOnly"))
                   for f in config.iter("MappedFolder")]
        self.assertEqual(folders, [("C:/a & b/in", "C:\\in", "true"), ("C:/a & b/out", "C:\\out", "false"),
                                   ("C:/a & b/git-1", "C:\\git", "true"), ("C:/a & b/python-1", "C:\\python", "true")])
        self.assertEqual(config.findtext("MemoryInMB"), "4096")

    def test_a_step_in_the_sandbox_runs_8_tests_at_a_time(self):
        with mock.patch.object(runner, "command") as command:
            runner.start_in("S1", 1, "Start", "token")
        self.assertIn(" -Runs 8 ", command.call_args.args[1])


class ResultTests(Repo):
    """What comes out of the sandbox is data."""

    def setUp(self):
        super().setUp()
        self.out = self.tmp / "out"
        self.out.mkdir()

    def results(self, written=None):
        return runner.results(self.rs, self.out, self.main, written)[:2]

    def test_a_pass_needs_all_runs_and_both_fixtures(self):
        answer(self.out)
        self.assertEqual(self.results(), ("success", "passed: 173 of 173 runs in 312 s"))
        self.assertEqual(self.results(850)[1], "passed: 173 of 173 runs in 312 s, 850 MB written")

    def test_a_failure_names_only_test_files_of_the_tested_commit(self):
        answer(self.out, suite=1, pii=1,
               lines=f"FAILED in hooks\\tests: test_nothing.T.t\nFAILED in ..\\..: x\nFAILED in a&b: y\n{FAILED}")
        state, text, names = runner.results(self.rs, self.out, self.main, 7)
        self.assertEqual((state, text), ("failure", "failed: 172 of 173 runs, 7 MB written; "
                                                    "hooks/tests/run_pii_fixtures.py, hooks/tests/test_a.py"))
        self.assertEqual(names, ["hooks/tests/run_pii_fixtures.py", "hooks/tests/test_a.py"])

    def test_a_long_list_of_names_is_cut(self):
        names = {f"hooks/tests/test_{'long' * 8}_{n}.py": "x\n" for n in range(9)}
        self.main = commit_files(self.rs, names)
        stems = " ".join(Path(name).stem for name in names)
        answer(self.out, suite=1, lines=f"FAILED in hooks/tests: {stems}\n164 of 173 runs passed\n")
        state, text = self.results(123456)
        self.assertEqual(state, "failure")
        self.assertLessEqual(len(text + "; main fails too"), 140)
        self.assertRegex(text, r"\(\+\d+ more\)$")

    def test_an_answer_that_does_not_fit_is_an_error_never_a_pass(self):
        unusable = ("error", "the sandbox gave no usable answer")
        self.assertEqual(self.results(), unusable)  # nothing there
        for result in ("not json", "[]", '{"suite": 0}', '{"suite": "0", "pii": 0, "secrets": 0, "seconds": 1}',
                       '{"suite": false, "pii": 0, "secrets": 0, "seconds": 1}'):
            answer(self.out)
            (self.out / "result.json").write_text(result, encoding="utf-8")
            self.assertEqual(self.results(), unusable, result)
        for suite, lines in ((0, "172 of 173 runs passed"), (1, "173 of 173 runs passed"), (0, "0 of 0 runs passed"),
                             (0, "175 of 173 runs passed"), (0, "173 of 173 runs passed\nand more"), (0, "")):
            answer(self.out, suite=suite, lines=lines)
            self.assertEqual(self.results(), unusable, lines)

    def test_a_test_of_some_files_needs_an_answer_for_each(self):
        for result, state in (('{"ran": 2, "failed": 0}', "success"), ('{"ran": 2, "failed": 1}', "failure"),
                              ('{"ran": 1, "failed": 0}', "error"), ('{"stopped": "x"}', "error"), ("[]", "error")):
            (self.out / "result.json").write_text(result, encoding="utf-8")
            self.assertEqual(runner.files_result(self.out, 2), state, result)

    def test_a_stopped_run_is_an_error_without_its_text(self):
        (self.out / "result.json").write_text('{"stopped": "secret text"}', encoding="utf-8")
        self.assertEqual(self.results(), ("error", "the sandbox stopped before the tests ran"))

    def test_an_answer_of_the_sandbox_counts_only_with_the_token(self):
        for text in ('{"token": "other"}', "{}", "[]", "not json"):
            (self.out / "done.json").write_text(text, encoding="utf-8")
            self.assertIsNone(runner.from_system(self.out, "done.json", "mine"), text)
        (self.out / "done.json").write_text('{"token": "mine"}', encoding="utf-8-sig")
        self.assertEqual(runner.from_system(self.out, "done.json", "mine"), {"token": "mine"})

    def test_a_file_over_the_limit_is_not_read_and_saved_output_is_cut(self):
        self.patch("READ_LIMIT", 100)
        answer(self.out, lines="x" * 200 + "\n173 of 173 runs passed\n")
        self.assertEqual(self.results()[0], "error")
        self.patch("KEEP_HEAD", 10)
        self.patch("KEEP_TAIL", 25)
        cut = runner.read_out(self.out, "suite.txt", cut=True)
        self.assertTrue(cut.startswith(b"x" * 10 + b"\n[cut]\n") and cut.endswith(b"runs passed" + os.linesep.encode()))

    def link(self, target, name):
        try:
            os.symlink(target, name)
        except (OSError, NotImplementedError):
            self.skipTest("this computer may not make a link")

    def test_a_link_is_never_read(self):
        other = self.tmp / "other.txt"
        other.write_text('{"suite": 0, "pii": 0, "secrets": 0, "seconds": 1}', encoding="utf-8")
        answer(self.out)
        (self.out / "result.json").unlink()
        self.link(other, self.out / "result.json")
        self.assertIsNone(runner.read_out(self.out, "result.json"))
        self.assertEqual(self.results()[0], "error")

    def test_clearing_out_follows_no_link(self):
        keep = self.tmp / "keep"
        keep.mkdir()
        (keep / "file.txt").write_text("stays", encoding="utf-8")
        self.link(keep, self.out / "inside")
        runner.clear(self.out)
        self.assertEqual(list(self.out.iterdir()), [])
        self.out.rmdir()
        self.link(keep, self.out)
        runner.clear(self.out)
        self.assertFalse(self.out.is_symlink())
        self.assertEqual((keep / "file.txt").read_text(encoding="utf-8"), "stays")

    @unittest.skipUnless(os.name == "nt", "a junction exists on Windows only")
    def test_clearing_out_follows_no_junction(self):
        import _winapi
        keep = self.tmp / "keep"
        keep.mkdir()
        (keep / "file.txt").write_text("stays", encoding="utf-8")
        _winapi.CreateJunction(str(keep), str(self.out / "inside"))
        self.assertIsNone(runner.read_out(self.out, "inside"))
        runner.clear(self.out)
        _winapi.CreateJunction(str(keep), str(self.tmp / "junction"))
        runner.clear(self.tmp / "junction")
        self.assertEqual((keep / "file.txt").read_text(encoding="utf-8"), "stays")


def window(**changes):
    return {"class": "Game", "visible": True, "cloaked": False, "style": 0x80000000, "exstyle": 0, "pid": 1,
            "front": False, "rect": (0, 0, 2560, 1440), "screen": (0, 0, 2560, 1440), **changes}


def stand_in_pc(signal=lambda: 5):
    """pc.py as `sighting` reads it: Windows' signal and the program of a process."""
    return mock.Mock(notification_state=signal, FULL_SCREEN=(2, 3, 4),
                     _image_path=lambda pid: {1: "C:\\Games\\game.exe", 2: "C:\\Apps\\dimmer.exe"}.get(pid, ""))


class FullScreenTests(unittest.TestCase):
    """A window that covers its screen without a title bar."""

    def test_a_borderless_window_over_a_whole_screen(self):
        self.assertTrue(runner.covers_screen(window()))
        self.assertTrue(runner.covers_screen(window(rect=(-1920, 0, 0, 1080), screen=(-1920, 0, 0, 1080))))

    def test_what_does_not_count(self):
        for other in (window(visible=False), window(cloaked=True), window(**{"class": "Progman"}),
                      window(**{"class": "WorkerW"}), window(style=0x14CF0000),  # maximised, with a title bar
                      window(exstyle=0x00000020), window(exstyle=0x00080000), window(exstyle=0x08000000),
                      window(rect=(0, 0, 2560, 1400))):
            self.assertFalse(runner.covers_screen(other), other)

    def test_any_such_window_counts_also_behind_another(self):
        with mock.patch.object(runner, "pc", stand_in_pc()), \
                mock.patch.object(runner, "windows_now", return_value=[window(rect=(0, 0, 10, 10)), window()]):
            self.assertIsNotNone(runner.sighting())

    def test_the_line_names_the_signal_the_window_in_front_and_each_that_covers_a_screen(self):
        windows = [window(**{"class": "Notepad"}, front=True, pid=3, rect=(0, 0, 800, 600)),
                   window(**{"class": "Flash"}, pid=2, exstyle=0x00080000), window()]
        with mock.patch.object(runner, "pc", stand_in_pc(lambda: 2)), \
                mock.patch.object(runner, "windows_now", return_value=windows):
            line = runner.sighting()[1]
        self.assertEqual(line, "Windows signal 2 (busy: a full-screen program or presentation settings); in front: Notepad "
                         "unknown program 800x600 (not counted: does not cover its screen); covering a screen: Flash "
                         "dimmer.exe 2560x1440 (not counted: an overlay); Game game.exe 2560x1440 (counts)")

    def test_a_signal_alone_and_an_overlay_alone(self):
        overlay = window(**{"class": "Flash"}, pid=2, exstyle=0x00080000)
        with mock.patch.object(runner, "windows_now", return_value=[overlay]):
            with mock.patch.object(runner, "pc", stand_in_pc()):
                self.assertIsNone(runner.sighting())  # an overlay is no full-screen program
            with mock.patch.object(runner, "pc", stand_in_pc(lambda: 3)):
                self.assertIn("Windows signal 3 (a Direct3D full-screen program); in front: none", runner.sighting()[1])

    @unittest.skipUnless(os.name == "nt", "needs Windows")
    def test_the_windows_of_this_pc_can_be_read(self):
        module = load("rs_pc_for_test", ROOT / "scripts" / "autopilot" / "pc.py")
        with mock.patch.object(runner, "pc", module):
            for found in runner.windows_now():
                self.assertIsInstance(runner.covers_screen(found), bool)


class GraceTests(unittest.TestCase):
    """A flash is no full-screen program: something counts only when it is still there 10 s after it was first seen."""

    def setUp(self):
        self.work, self.clock, self.until = temp(self), Clock(), 7
        for name, value in (("WORK", self.work), ("pc", stand_in_pc()), ("time", self.clock.fake()),
                            ("windows_now", lambda: [window()] if self.clock.now < self.until else [])):
            patch(self, runner, name, value)

    def seen(self):
        return [line.split(" ", 2)[2] for line in (self.work / "log.txt").read_text(encoding="utf-8").splitlines()
                if "full screen" in line]

    def waiting(self, games=True, ready=lambda: False):
        return runner.wait_for(ready, "S1", mock.Mock(poll=lambda: None), 20, {}, games=games)

    def test_before_a_test_what_is_gone_after_7_seconds_stops_nothing(self):
        state = {}
        self.assertFalse(runner.game_open(state))
        self.assertEqual(len(self.seen()), 1)
        self.assertTrue(self.seen()[0].startswith("full screen, gone within 10 s: Windows signal 5 (no full screen)"))
        self.assertNotIn("seen", state)

    def test_before_a_test_what_stays_is_logged_once_per_sighting(self):
        self.until, state = 60, {}
        self.assertTrue(runner.game_open(state))
        self.assertEqual(self.clock.now, 10)
        self.assertTrue(runner.game_open(state))  # the next look of the task
        self.assertEqual(len(self.seen()), 1)
        self.assertTrue(self.seen()[0].startswith("full screen, still there after 10 s: "))
        self.clock.now = 100
        self.assertFalse(runner.game_open(state))  # closed, so the next one is logged again
        self.until = 200
        self.assertTrue(runner.game_open(state))
        self.assertEqual(len(self.seen()), 2)

    def test_during_a_test_with_stop_for_games_what_stays_counts_within_15_seconds(self):
        self.until = 60
        self.assertEqual(self.waiting()[0], "late")  # without the file the test goes on
        self.clock.now = 0
        (self.work / runner.STOP_FOR_GAMES).write_text("", encoding="utf-8")
        self.assertEqual(self.waiting()[0], "game")
        self.assertLessEqual(self.clock.now, 15)
        self.clock.now = 0
        self.assertEqual(self.waiting(games=False)[0], "late")  # the clean-up after a test is not stopped

    def test_during_a_test_a_flash_of_7_seconds_goes_on(self):
        (self.work / runner.STOP_FOR_GAMES).write_text("", encoding="utf-8")
        with mock.patch.object(runner, "listed", return_value=True):
            self.assertEqual(self.waiting()[0], "late")

    def test_an_answer_that_arrives_during_the_wait_counts(self):
        self.until = 60
        (self.work / runner.STOP_FOR_GAMES).write_text("", encoding="utf-8")
        self.assertEqual(self.waiting(ready=lambda: self.clock.now >= 10)[0], "done")


class ToolTests(unittest.TestCase):
    """Git and Python are unpacked once per version, after their checksum."""

    def setUp(self):
        self.folder = temp(self)
        self.downloads, self.unpacked, self.content, self.works = [], [], b"archive", True
        self.listed = {"git": {"version": "1.2", "url": "https://example.invalid/PortableGit-1.2.7z.exe",
                               "sha256": runner.hashlib.sha256(b"archive").hexdigest()}}
        for name, value in (("WORK", self.folder), ("show", lambda rs, path: json.dumps(self.listed).encode()),
                            ("download", self.download), ("unpack", self.unpack)):
            patch(self, runner, name, value)
        self.tool = self.folder / "tools" / "git-1.2"

    def download(self, url, path):
        self.downloads.append(url)
        path.write_bytes(self.content)

    def unpack(self, archive, folder):
        self.unpacked.append(archive.name)
        folder.mkdir()
        (folder / "git.exe").write_text("new", encoding="utf-8")
        return self.works

    def tools(self):
        return runner.ensure_tools("rs")

    def test_the_second_run_unpacks_and_downloads_nothing(self):
        self.assertEqual(self.tools(), {"git": self.tool})
        self.assertEqual(self.tools(), {"git": self.tool})
        self.assertEqual((len(self.downloads), self.unpacked), (1, ["PortableGit-1.2.7z.exe"]))
        self.assertEqual(sorted(path.name for path in (self.folder / "tools").iterdir()), ["git-1.2"])

    def test_a_half_unpacked_folder_is_unpacked_again(self):
        self.tool.mkdir(parents=True)
        half = self.tool / "half"
        half.write_text("x", encoding="utf-8")
        half.chmod(0o400)  # as Git's files are
        self.tools()
        self.assertEqual(sorted(path.name for path in self.tool.iterdir()), [runner.UNPACKED, "git.exe"])

    def test_a_wrong_checksum_is_not_unpacked_and_not_downloaded_again_at_once(self):
        self.content = b"something else"
        for _ in range(2):
            with self.assertRaisesRegex(runner.Stop, "the checksum of the downloaded PortableGit-1.2.7z.exe is wrong"):
                self.tools()
        self.assertEqual((len(self.downloads), self.unpacked), (1, []))
        self.content = b"archive"
        self.listed["git"]["url"] = "https://example.invalid/again/PortableGit-1.2.7z.exe"  # a new list: tried at once
        self.tools()

    def test_an_archive_that_does_not_unpack_stops_and_is_not_tried_again_at_once(self):
        self.works = False
        for _ in range(2):
            self.assertRaisesRegex(runner.Stop, "cannot be unpacked", self.tools)
        self.assertEqual(len(self.unpacked), 1)
        self.assertFalse((self.tool / runner.UNPACKED).exists())

    def test_a_download_that_fails_stops(self):
        with mock.patch.object(runner, "download", side_effect=OSError("offline")):
            self.assertRaisesRegex(runner.Stop, "cannot be downloaded", self.tools)


class UnpackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp(self)
        self.commands, self.codes = [], []
        patch(self, runner, "WORK", self.tmp)
        patch(self, runner, "run", self.run_program)

    def run_program(self, args, timeout=120, env=None, data=None):
        self.commands.append([Path(args[0]).name, *args[1:]])
        if "compileall" in args:
            cache = Path(args[-1]) / "__pycache__"
            cache.mkdir()
            (cache / "os.cpython-314.pyc").write_bytes(b"")
        return self.codes.pop(0) if self.codes else 0, b"", ""

    def test_python_is_unzipped_and_its_library_compiled(self):
        archive = self.tmp / "python.zip"
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr("python.exe", "x")
            zipped.writestr("Lib/os.py", "x = 1\n")
        self.assertTrue(runner.unpack(archive, self.tmp / "python-1"))
        self.assertTrue((self.tmp / "python-1" / "Lib" / "os.py").is_file())
        self.assertEqual(self.commands, [["python.exe", "-I", "-m", "compileall", "-q", "--invalidation-mode",
                                          "unchecked-hash", str(self.tmp / "python-1" / "Lib")]])

    def test_git_unpacks_itself_and_must_then_work(self):
        archive, folder = self.tmp / "PortableGit.7z.exe", self.tmp / "git-1"
        self.assertTrue(runner.unpack(archive, folder))
        self.assertEqual(self.commands, [["PortableGit.7z.exe", "-y", f"-o{folder}"],
                                         ["bash.exe", "-c", "git --version"]])
        self.codes = [0, 127]  # the archive says 0 also when its own last step failed
        self.assertFalse(runner.unpack(archive, folder))


class RunTests(Repo):
    """One run of the task, from the PR list to the status."""

    def setUp(self):
        super().setUp()
        self.prs, self.posts, self.gh_calls = [], [], []
        self.sandbox = Sandbox()
        self.sandbox.use(self)
        self.tools = {"git": self.work / "tools" / "git-1", "python": self.work / "tools" / "python-1"}
        self.patch("repo_of", lambda rs: ("o/r", "o"))
        self.patch("open_prs", lambda slug: self.prs)
        self.published = {}  # {number: when published}; without one, long ago and in the order of the numbers
        self.patch("published_times", lambda slug: {p["number"]: self.published.get(p["number"], p["number"])
                                                    for p in self.prs})
        self.start = "refs/remotes/origin/main"
        self.lagging = False  # whether GitHub's list still misses the statuses that were posted
        self.patch("post", self.post)
        self.patch("gh", lambda *args: self.gh_calls.append(args) or "")
        self.patch("game_open", lambda state: self.sandbox.game)
        self.patch("ensure_tools", lambda rs: self.tools)

    def post(self, slug, sha, state, text, url=None):
        self.posts.append((sha, state, text, url))
        for found in self.prs:
            if found["headRefOid"] == sha and not self.lagging:
                found["statusCheckRollup"] = [{"context": "Windows test", "state": state.upper()}]

    def look(self, *tests):
        """One run of the task with these tests; returns the statuses it posted."""
        self.sandbox.plan, self.posts = list(tests), []
        runner.CHECKED = self.start  # each run of the task is a new process, with the commit that the start gives it
        runner.look(self.rs)
        self.assertEqual(self.sandbox.plan, [], "a test that did not happen")
        return [(sha, state, text) for sha, state, text, _ in self.posts]

    def final(self):
        """The statuses of the last run that are a result."""
        return [(sha, state, text) for sha, state, text, _ in self.posts if state != "pending"]

    def state(self):
        return runner.load_state()

    def log_text(self):
        return (self.work / "log.txt").read_text(encoding="utf-8")

    def one_pr(self, files=None, number=1):
        head = self.branch(files or {f"pr{number}.py": "1\n"}, number)
        self.prs.append(pr(number, head))
        return head

    def stop_for_games(self):
        self.work.mkdir(exist_ok=True)
        (self.work / runner.STOP_FOR_GAMES).write_text("", encoding="utf-8")

    # --- main, the queue and the one sandbox

    def test_main_is_tested_first_and_once(self):
        posts = self.look("pass")
        self.assertEqual(posts[-1], (self.main, "success", "passed: 173 of 173 runs in 312 s, 100 MB written"))
        before = (self.work / "log.txt").read_bytes()
        self.push_main({"hooks/tests/test_b.py": "b = 2\n"})
        calls = len(self.sandbox.calls)
        self.assertEqual(self.look(), [])
        self.assertEqual((self.work / "log.txt").read_bytes(), before)  # nothing to test: nothing written
        self.assertEqual(len(self.sandbox.calls), calls)

    def test_three_waiting_prs_run_the_longest_published_first_in_one_sandbox_that_stays_on(self):
        self.look("pass")
        heads = [self.one_pr(number=number) for number in (3, 1, 2)]
        self.published = {1: 300, 2: 200, 3: 100}
        posts = self.look("pass", "pass", "pass")
        self.assertEqual([sha for sha, state, _ in posts if state == "success"], [heads[0], heads[2], heads[1]])
        self.assertEqual(self.sandbox.tests, [("S1", 1, None), ("S1", 2, None), ("S1", 3, None), ("S1", 4, None)])
        self.assertEqual(self.sandbox.running, ["S1"])
        self.assertNotIn("stop", self.sandbox.calls)
        self.assertEqual(self.log_text().count("sandbox set-up:"), 1)

    def test_a_head_is_tested_once_in_a_run_while_githubs_list_still_lags(self):
        self.look("pass")
        self.lagging = True
        self.one_pr(number=1), self.one_pr(number=2)
        self.look("pass", "pass")

    def test_the_next_run_leaves_a_new_result_alone_while_githubs_list_still_lags(self):
        self.look("pass")
        self.lagging = True
        self.one_pr()
        self.look("pass")
        self.assertEqual(self.look(), [])
        self.prs[0]["labels"] = [{"name": runner.LABEL}]  # a new test that is asked for does not wait
        self.look("pass")
        self.prs[0]["labels"] = []
        with mock.patch.object(runner, "POSTED_FOR", 0):
            self.look("pass")

    def test_the_log_has_the_time_disk_memory_processor_and_handles_of_each(self):
        self.look("pass")
        log = self.log_text()
        self.assertRegex(log, r"sandbox set-up: \d+ s; the sandbox took \d+ MB at most; processor \d+% busy and "
                              r"100 MB written on the whole PC\n")
        self.assertRegex(log, r"sandbox: test 1 \(main \w{12}\): \d+ s; the sandbox took \d+ MB at most; processor "
                              r"\d+% busy and 100 MB written on the whole PC; 5000 handles open on the PC; clean-up "
                              r"removed 1 programs, 1 tasks, 2 files\n")

    def test_a_sandbox_is_used_only_when_it_is_ours_answers_has_the_same_set_up_and_is_clean(self):
        self.look("pass")
        cases = [("it does not answer", lambda: setattr(self.sandbox, "answering", False)),
                 ("it was stopped by hand", lambda: self.sandbox.running.clear()),
                 ("the tools changed", lambda: self.tools.update(git=self.work / "tools" / "git-2")),
                 ("the memory changed", lambda: self.patch("MEMORY_MB", 8192)),
                 ("the script changed", lambda: self.push_main({"addons/windows-test/inside.ps1": "# new\n"}))]
        for number, (case, change) in enumerate(cases, 1):
            change()
            self.one_pr(number=number)
            self.look("pass")
            self.sandbox.answering = True
            self.assertEqual(self.sandbox.tests[-1][:2], (f"S{number + 1}", 1), case)
            self.assertEqual(self.sandbox.running, [f"S{number + 1}"], case)

    def test_something_left_after_a_test_or_no_answer_about_it_means_a_new_sandbox(self):
        self.look("dirty")
        self.assertEqual(self.sandbox.running, [])
        self.assertIn(r"left: ['C:\\ProgramData\\x']", self.log_text())
        self.one_pr()
        self.look("no-clean")
        self.assertEqual(self.sandbox.running, [])
        self.assertIn("the clean-up gave no answer", self.log_text())
        self.assertEqual(self.posts[-1][1], "success")

    def test_a_new_sandbox_drops_old_tools_and_old_installers(self):
        for path in (self.work / "tools" / "git-0" / "x", self.work / "tools" / "git-1" / "x",
                     self.work / "tools" / "python.bad", self.work / "in" / "git.exe"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x", encoding="utf-8")
        self.look("pass")
        self.assertEqual(sorted(path.name for path in (self.work / "tools").iterdir()), ["git-1", "python.bad"])
        self.assertFalse((self.work / "in" / "git.exe").exists())

    def test_a_sandbox_that_does_not_stop_gets_no_second_one_beside_it(self):
        self.look("dirty")
        self.sandbox.running = []
        self.one_pr()
        self.sandbox.sticks = True
        self.look("dirty")
        self.one_pr(number=2)
        posts = self.look()
        self.assertIn("broke off (the old sandbox did not stop)", posts[-1][2])
        self.assertEqual(self.sandbox.running, ["S2"])

    def test_a_set_up_that_fails_is_told(self):
        self.sandbox.setup_fails = True
        self.assertEqual(self.look()[-1][2], "broke off (the set-up of the sandbox failed); it tries again")
        self.assertIn("secedit: exit code 1", self.log_text())

    def test_the_state_of_the_runner_before_this_one_loads(self):
        runner.save_state({"sandbox": "old", "main": {"tree": "x", "passed": True}, "held": {"head": "h"}})
        self.sandbox.running = ["old"]
        self.one_pr()
        self.look("pass")
        self.assertEqual(self.sandbox.tests, [("S1", 1, None)])
        self.assertEqual(self.sandbox.running, ["S1"])

    # --- when a run starts nothing more

    def test_no_new_test_after_60_minutes(self):
        self.look("pass")
        one, two, three = (self.one_pr(number=number) for number in (1, 2, 3))
        self.sandbox.on_test = lambda: self.sandbox.clock.sleep(50 * 60)
        self.look("pass", "pass")  # the second starts after 50 minutes, the third would after 100
        self.assertEqual([sha for sha, _, _ in self.final()], [one, two])
        self.look("pass")
        self.assertEqual([sha for sha, _, _ in self.final()], [three])

    def test_a_pr_published_less_than_2_minutes_ago_waits_for_a_later_turn(self):
        self.look("pass")
        young, old = self.one_pr(number=1), self.one_pr(number=2)
        self.published = {1: time.time() - 60, 2: time.time() - 180}
        self.look("pass")
        self.assertEqual([sha for sha, _, _ in self.final()], [old])
        self.assertEqual(self.look(), [])  # no status either
        self.published[1] = time.time() - 121
        self.look("pass")
        self.assertEqual([sha for sha, _, _ in self.final()], [young])

    def test_a_pr_that_the_publish_times_miss_waits(self):
        self.look("pass")
        self.one_pr()
        self.patch("published_times", lambda slug: {})
        self.assertEqual(self.look(), [])

    def test_no_new_test_when_main_brought_a_new_version_of_the_add_on(self):
        self.look("pass")
        self.one_pr(number=1), self.one_pr(number=2)
        self.sandbox.on_test = lambda: self.push_main({"addons/windows-test/runner.py": "new\n"})
        self.look("pass")

    def test_a_game_that_opens_during_a_test_lets_it_finish_and_starts_nothing(self):
        self.look("pass")
        one, two = self.one_pr(number=1), self.one_pr(number=2)
        posts = self.look("pass-game")
        self.assertEqual(posts[-1], (two, "pending", "waits: a full-screen program is open"))
        self.assertEqual(self.final(), [(one, "success", "passed: 173 of 173 runs in 312 s, 100 MB written")])
        self.assertEqual(self.sandbox.running, ["S1"])

    def test_the_check_of_main_waits_for_the_end_of_a_game(self):
        self.look("pass")
        head = self.one_pr({"one.py": "1\n"})
        self.sandbox.running = []  # the PR is the first test of its sandbox
        posts = self.look("fail-game")
        self.assertEqual(posts[1:], [(head, "pending", "failed; testing main too"),
                                     (head, "pending", "waits: a full-screen program is open")])
        self.assertEqual(self.look(), [])
        self.sandbox.game = False
        posts = self.look("pass")
        self.assertEqual(posts[0], (head, "pending", "failed; testing main too"))
        self.assertEqual(posts[-1], (head, "failure", "failed: 172 of 173 runs, 100 MB written; hooks/tests/test_a.py"))

    def test_with_stop_for_games_a_game_stops_the_sandbox_and_costs_no_try(self):
        self.look("pass")
        head = self.one_pr()
        self.stop_for_games()
        for _ in range(4):
            self.assertEqual(self.look("game")[-1], (head, "pending", "waits: a full-screen program is open"))
            self.assertEqual(self.sandbox.running, [])
            self.sandbox.game = False
        self.assertEqual(self.state()["tries"].get(head), 0)
        self.assertEqual(self.look("pass")[-1][1], "success")

    def test_an_idle_sandbox_stops_for_a_game_only_with_stop_for_games(self):
        self.look("pass")
        self.sandbox.game = True
        self.assertEqual(self.look(), [])
        self.assertEqual(self.sandbox.running, ["S1"])
        self.stop_for_games()
        self.look()
        self.assertEqual(self.sandbox.running, [])
        self.assertNotIn("box", self.state())

    def test_a_game_or_an_open_sandbox_means_later_and_is_told_once(self):
        self.look("pass")
        head = self.one_pr()
        self.sandbox.game = True
        self.assertEqual(self.look(), [(head, "pending", "waits: a full-screen program is open")])
        self.assertEqual(self.look(), [])
        self.sandbox.game, self.sandbox.running = False, ["theirs"]  # ours was stopped, theirs opened
        self.assertEqual(self.look(), [(head, "pending", "waits: a sandbox is open")])
        self.assertEqual(self.sandbox.running, ["theirs"])
        self.assertNotIn("stop", self.sandbox.calls)
        self.sandbox.running = []
        self.assertEqual(self.look("pass")[-1][1], "success")

    # --- a PR that fails

    def fresh_failure(self, *tests, files=None):
        """A PR as the first test of its sandbox, after main has its test."""
        self.look("pass")
        head = self.one_pr(files)
        self.sandbox.running = []
        self.look("fail", *tests)
        return head

    def test_only_the_failed_files_run_on_main_and_a_failure_there_is_named(self):
        head = self.fresh_failure("fail")
        self.assertEqual(self.sandbox.tests[-1], ("S2", 2, ["hooks/tests/test_a.py"]))
        self.assertEqual(self.final(), [(head, "failure", "failed: 172 of 173 runs, 100 MB written; "
                                                          "hooks/tests/test_a.py; main fails too")])
        self.assertIn("/o/r/commit/", self.posts[-1][3])

    def test_a_failure_on_the_pr_only(self):
        head = self.fresh_failure("pass")
        self.assertEqual(self.final(), [(head, "failure", "failed: 172 of 173 runs, 100 MB written; "
                                                          "hooks/tests/test_a.py")])

    def test_a_file_that_main_does_not_have_does_not_fail_there(self):
        self.sandbox.lines = FAILED.replace("test_a", "test_new")
        head = self.fresh_failure(files={"hooks/tests/test_new.py": "x\n"})
        self.assertEqual(self.final(), [(head, "failure", "failed: 172 of 173 runs, 100 MB written; "
                                                          "hooks/tests/test_new.py")])

    def used_failure(self, *tests):
        """A PR that fails on the PR and on main in a sandbox that another test used."""
        self.look("pass")
        head = self.one_pr()
        self.look("fail", "fail", *tests)
        return head

    def test_main_fails_too_in_a_used_sandbox_is_checked_again_in_a_new_one(self):
        head = self.used_failure("fail", "fail")
        files = ["hooks/tests/test_a.py"]
        self.assertEqual(self.sandbox.tests[1:], [("S1", 2, None), ("S1", 3, files), ("S2", 1, files), ("S2", 2, files)])
        self.assertTrue(self.final()[0][2].endswith("; main fails too"))
        self.assertEqual(self.final()[0][:2], (head, "failure"))
        self.assertNotIn("held", self.state())

    def test_a_pass_in_the_new_sandbox_comes_from_one_full_run(self):
        head = self.used_failure("pass", "pass")
        self.assertEqual(self.sandbox.tests[-2:], [("S2", 1, ["hooks/tests/test_a.py"]), ("S2", 2, None)])
        self.assertEqual(self.final(), [(head, "success", "passed: 173 of 173 runs in 312 s, 100 MB written")])

    def test_a_full_run_that_fails_again_is_not_repeated_without_end(self):
        self.used_failure("pass", "fail", "fail")
        self.assertEqual(len(self.sandbox.tests), 6)  # main; fail, main; new sandbox: again, full, main
        self.assertTrue(self.final()[0][2].endswith("; main fails too"))

    def test_fails_on_the_pr_only_in_the_new_sandbox(self):
        self.used_failure("fail", "pass")
        self.assertNotIn("main fails too", self.final()[0][2])

    def test_the_output_of_a_failure_goes_to_a_reference_of_its_own_until_the_pr_closes(self):
        outside = self.outside()
        head = self.fresh_failure("fail")
        saved = [ref for ref in self.refs() if "/pr-1/" in ref]
        self.assertEqual(len(saved), 2, saved)  # the full run, and the failed files on main
        own, = (ref for ref in saved if ref.endswith(head[:12]))
        rerun, = (ref for ref in saved if ref.endswith(f"{head[:12]}-main"))
        self.assertEqual([line for line in self.outside() if "refs/pull/" not in line], outside)
        for ref, text in ((own, "172 of 173"), (rerun, "test_x (test_a.ATests.test_x)")):
            run_git(self.rs, "fetch", "-q", "origin", ref)
            self.assertIn(text, run_git(self.rs, "show", "FETCH_HEAD:suite.txt"))
        self.assertIn(f"test main {head[:12]}: 1 test files: failure; failed: test_x (test_a.ATests.test_x), "
                      "test_y (test_a.ATests.test_y)\n", (self.work / "log.txt").read_text(encoding="utf-8"))
        self.prs = []  # the PR closed: the next test removes its output
        self.one_pr(number=2)
        self.look("pass")
        self.assertEqual(self.refs(), [])

    def test_a_rerun_that_passes_saves_no_output(self):
        head = self.fresh_failure("pass")
        saved = [ref for ref in self.refs() if "/pr-1/" in ref]
        self.assertEqual([ref.endswith(head[:12]) for ref in saved], [True], saved)

    def test_each_failed_rerun_in_a_used_and_a_new_sandbox_saves_its_output(self):
        head = self.used_failure("fail", "fail")
        steps = sorted(ref.rsplit(head[:12], 1)[1] for ref in self.refs() if "/pr-1/" in ref)
        self.assertEqual(steps, ["", "-again", "-again-main", "-main"])

    def test_the_output_push_writes_no_other_reference(self):
        for spec in ("a:refs/heads/main", ":refs/heads/main", "+a:refs/windows-test/x"):
            self.assertRaises(ValueError, runner.push, self.rs, spec)

    # --- what goes wrong

    def test_a_conflict_with_main_is_an_error(self):
        self.look("pass")
        head = self.one_pr({"hooks/tests/test_a.py": "a = 2\n"})
        self.push_main({"hooks/tests/test_a.py": "a = 3\n"})
        self.assertEqual(self.look(), [(head, "error", "does not merge with main")])

    def test_a_run_stays_5_minutes_after_a_try_that_broke_off(self):
        self.look("pass")
        self.one_pr()
        before = self.sandbox.clock.now
        self.look("gone")  # a held start runs when this run ends: not at once
        self.assertGreaterEqual(self.sandbox.clock.now - before, runner.RETRY_AFTER)
        before = self.sandbox.clock.now
        self.look("pass")
        self.assertLess(self.sandbox.clock.now - before, runner.RETRY_AFTER)

    def test_a_run_stays_5_minutes_after_an_error(self):
        before = self.sandbox.clock.now
        with mock.patch.object(runner, "load_pc", side_effect=RuntimeError("broken")):
            self.assertEqual(runner.main([str(self.rs)]), 1)
        self.assertEqual(self.sandbox.clock.now - before, runner.RETRY_AFTER)

    def test_a_git_that_fails_leaves_the_label_on(self):
        self.look("pass")
        self.one_pr()
        self.prs[0]["labels"] = [{"name": runner.LABEL}]
        real = runner.git

        def git(rs, *args, **kwargs):
            if args == ("rev-parse", runner.CHECKED):
                raise RuntimeError("git rev-parse failed")
            return real(rs, *args, **kwargs)

        with mock.patch.object(runner, "git", git):
            self.assertRaises(RuntimeError, self.look)
        self.assertEqual((self.gh_calls, self.posts), ([], []))

    def test_a_new_test_that_was_asked_for_and_breaks_off_is_due_again(self):
        self.look("pass")
        self.one_pr()
        self.look("pass")
        self.prs[0]["labels"] = [{"name": runner.LABEL}]
        self.look("gone")
        self.prs[0]["labels"] = []
        self.look("pass")

    def test_three_runs_that_broke_off_end_in_an_error(self):
        self.look("pass")
        head = self.one_pr()
        for _ in range(2):
            self.assertEqual(self.look("gone")[-1], (head, "pending", "broke off (the sandbox is gone); it tries again"))
        self.assertEqual(self.look("gone")[-1], (head, "error", "the run broke off 3 times: the sandbox is gone"))

    def test_a_test_without_a_result_after_40_minutes_stops_the_sandbox(self):
        self.look("pass")
        head = self.one_pr()
        self.assertEqual(self.look("silent")[-1],
                         (head, "pending", "broke off (no answer after 40 minutes); it tries again"))
        self.assertGreaterEqual(self.sandbox.clock.now, 40 * 60)
        self.assertEqual(self.sandbox.running, [])

    def test_a_run_that_is_ended_counts_too(self):
        self.look("pass")
        head = self.one_pr()
        with mock.patch.object(runner, "run_sandbox", side_effect=KeyboardInterrupt):  # the PC goes off
            for _ in range(3):
                self.assertRaises(KeyboardInterrupt, runner.look, self.rs)
        self.assertEqual(self.look()[-1], (head, "error", "the run broke off 3 times"))

    def test_the_label_asks_for_a_new_test_and_is_taken_off(self):
        self.look("pass")
        head = self.branch({"one.py": "1\n"})
        self.prs = [pr(1, head, state="FAILURE", labels=[runner.LABEL])]
        posts = self.look("pass")
        self.assertEqual(posts[0], (head, "pending", "a new test was asked for"))
        self.assertEqual(posts[-1][1], "success")
        self.assertEqual(self.gh_calls, [("api", "-X", "DELETE", f"repos/o/r/issues/1/labels/{runner.LABEL}")])

    def test_what_did_not_pass_the_check_of_main_is_not_tested_as_main(self):
        other = self.tmp / "other"
        subprocess.run(["git", "clone", "-q", self.origin.as_posix(), str(other)], check=True)
        commit_files(other, {"hooks/tests/test_c.py": "c = 1\n"})
        run_git(other, "push", "-q", "origin", "main")
        self.patch("checked", lambda rs: self.main)  # the newer commit did not pass
        self.start = self.main

        self.assertEqual([(sha, state) for sha, state, _ in self.look("pass") if state != "pending"],
                         [(self.main, "success")])

    def test_a_task_without_a_checked_commit_runs_nothing(self):
        self.patch("CHECKED", "")
        with mock.patch.object(runner, "load_pc") as load_pc:
            self.assertEqual(runner.main([str(self.rs)]), 1)
        load_pc.assert_not_called()
        self.assertIn("python setup.py", self.log_text())

    def test_a_problem_goes_to_the_log_and_the_log_stays_small(self):
        with mock.patch.object(runner, "load_pc", side_effect=RuntimeError("broken")):
            self.assertEqual(runner.main([str(self.rs)]), 1)
        self.assertIn("broken", self.log_text())
        self.patch("LOG_LIMIT", 1000)
        with mock.patch.object(runner, "time", time):
            for _ in range(100):
                runner.log("x" * 100)
        self.assertLess((self.work / "log.txt").stat().st_size, 1200)


class ListTests(unittest.TestCase):
    def test_the_list_in_the_repo_names_both_with_a_version_and_a_checksum(self):
        listed = json.loads((ROOT / "addons" / "windows-test" / "installers.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(listed), ["git", "python"])
        for item in listed.values():
            self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
            self.assertRegex(item["url"], r"^https://(github\.com/git-for-windows|www\.python\.org)/")
            self.assertIn(item["version"], item["url"].rsplit("/", 1)[-1])
        self.assertTrue(listed["python"]["url"].endswith(".zip"))


if __name__ == "__main__":
    unittest.main()
