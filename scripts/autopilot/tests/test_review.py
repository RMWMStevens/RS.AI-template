"""Tests of `autopilot.py review`: where a review round of an RS.AI branch runs, and the fallback when a place cannot take
it. `claude` and `vibe` are stand-ins (fake_claude.py, fake_vibe.py), `gh` is faked, and the git repos are temporary."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import test_autopilot as base
import test_vibe_run as vibe_base
from git_fixture import remove_tree

ap = base.ap
tearDownModule = base.tearDownModule  # importing test_autopilot made its temp folders
git = vibe_base.git
REPORT = "# Review of feature at abc1234\n\nby Vibe"
TEXT = [("M", "README.md")]
CODE = [("M", "scripts/statusline.py")]
ACCOUNT = ap.review_name(ap.PRIMARY)  # what a report calls the primary account: an add-on may name it differently


class PlaceTests(unittest.TestCase):
    """Which places a round tries, in which order."""

    def test_round_one_goes_by_the_kind_of_change(self):
        vibe, me = ap.VIBE, ap.PRIMARY
        self.assertEqual(ap.review_places(TEXT, 1)[0], [vibe, me])
        for changed in (CODE, [("A", "docs/new.md")], [("D", "docs/old.md")], [("R", "a.md"), ("R", "b.md")],
                        TEXT + [("M", "commands/x.py")]):
            self.assertEqual(ap.review_places(changed, 1)[0], [vibe, me], changed)
        places, why = ap.review_places(TEXT, 1, research="it needs the docs of Vibe")
        self.assertEqual(places, [vibe, me])
        self.assertIn("it needs the docs of Vibe", why)

    def test_the_important_list_keeps_claude_before_vibe(self):
        order = [ap.PRIMARY, ap.VIBE]
        for path in ("hooks/check-write-edit.py", "hooks/allow-shell-commands.py", "hooks/me-sync.py", "vibe/pre-tool.py",
                     "scripts/autopilot/hooks/guard.py", "scripts/run_tree.py", "setup.py", "addons/x/setup.py",
                     "settings/github-owner.txt"):
            places, why = ap.review_places([("M", "README.md"), ("M", path)], 1)
            self.assertEqual(places, order, path)
            self.assertIn(path, why)
        self.assertEqual(ap.review_places([("R", "setup.py"), ("R", "install.py")], 1)[0], order)  # renamed away
        self.assertEqual(ap.review_places(TEXT, 1, important="the user asked for Claude")[0], order)
        for path in ("hooks/tests/test_me_sync.py", "scripts/autopilot/autopilot.py", "setup.ps1"):
            self.assertNotEqual(ap.review_places([("M", path)], 1)[0], order, path)

    def test_fix_rounds_start_on_vibe_whatever_changed(self):
        for round_no in (2, 3):
            places, _ = ap.review_places([("M", "setup.py")], round_no, important="merge code")
            self.assertEqual(places, [ap.VIBE, ap.PRIMARY])

    def test_fix_rounds_start_on_claude_while_the_builds_are_balanced_to_it(self):
        line = "runs on Claude, balancing: Vibe 70% used at 57% of its week, account 10%, target today 20%"
        for round_no in (2, 3):
            places, why = ap.review_places(TEXT, round_no, balanced=line)
            self.assertEqual(places, [ap.PRIMARY, ap.VIBE])
            self.assertEqual(why, f"round {round_no} checks fixes, and it {line}")
        self.assertEqual(ap.review_places(CODE, 1, balanced=line), ap.review_places(CODE, 1))
        self.assertEqual(ap.review_places(TEXT, 1, balanced=line)[0], [ap.VIBE, ap.PRIMARY])

    def test_claude_takes_sonnet_for_fixes_and_docs_and_opus_for_the_rest(self):
        docs = [("M", "README.md"), ("M", "docs/autopilot.md"), ("A", "projects/x/README.md")]
        self.assertEqual(ap.review_model(docs, 1, False), "sonnet")
        self.assertEqual(ap.review_model(docs, 1, True), "opus")  # --claude or --important
        for path in ("rules/core.md", "commands/review.md", "AGENTS.md", "scripts/x.py"):
            self.assertEqual(ap.review_model([("M", path)], 1, False), "opus", path)
        self.assertEqual(ap.review_model(CODE, 2, True), "sonnet")


class AvailabilityTests(unittest.TestCase):
    def test_a_pause_at_the_usage_limit_rules_the_account_out(self):
        self.addCleanup(lambda: base.exists(ap.STATE) and base.forget(ap.STATE))
        self.assertEqual(ap.review_unavailable(ap.load(), ap.PRIMARY), "")
        ap.DISK.write(ap.STATE, json.dumps({"limitHit": ap.now_iso()}))
        self.assertIn("usage limit", ap.review_unavailable(ap.load(), ap.PRIMARY))

    def test_vibe_needs_to_be_installed(self):
        with unittest.mock.patch.dict(os.environ, {"VIBE_BIN": "", "PATH": ""}):
            self.assertIn("not on PATH", ap.review_unavailable(ap.load(), ap.VIBE))


class Run(unittest.TestCase):
    """What the tests of `review <branch>` share: a repo with a branch and stand-ins for the reviewers. The worker runs in
    this process. It holds no test, so another module can subclass it."""

    def setUp(self):
        os.makedirs(ap.HOME, exist_ok=True)  # test_autopilot's tearDownModule removes it when its tests ended first
        self.addCleanup(lambda: base.exists(ap.STATE) and base.forget(ap.STATE))
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-review-"))
        self.addCleanup(remove_tree, self.tmp)
        self.addCleanup(remove_tree, os.path.join(ap.HOME, "reviews"))
        self.clone = vibe_base.make_clone(self.tmp)
        (self.clone / "README.md").write_text("one\n")
        git(self.clone, "add", ".")
        git(self.clone, "commit", "-q", "-m", "readme")
        git(self.clone, "push", "-q", "origin", "HEAD:main")
        self.work = self.tmp / "repo.worktrees" / "feature"
        git(self.clone, "worktree", "add", "-q", "-b", "feature", str(self.work), "origin/main")
        self.note = self.tmp / "note.md"
        self.note.write_text("# Note\n")
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        (bin_dir / "claude.cmd").write_text(f'@"{sys.executable}" "{vibe_base.HERE / "fake_claude.py"}" %*\r\n')
        self.claude_log, self.vibe_log = self.tmp / "claude.log", self.tmp / "vibe.log"
        env = unittest.mock.patch.dict(os.environ, {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "VIBE_BIN": str(vibe_base.fake_bin(self.tmp)),
            "FAKE_CLAUDE_LOG": str(self.claude_log), "FAKE_VIBE_LOG": str(self.vibe_log), "FAKE_VIBE_FINAL": REPORT,
            "VIBE_HOME": str(self.tmp / "vibe-home")})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)  # patch.dict puts it back
        self.real_run, self.pr = ap.run, None
        for name, fake in (("run", self.run_fake), ("spawn_detached", self.spawn)):
            patch = unittest.mock.patch.object(ap, name, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def run_fake(self, args, timeout=120, cwd=None, env=None):
        if args[0] == "gh":
            return (0, json.dumps(self.pr), "") if self.pr else (1, "", 'no pull requests found for branch "feature"')
        return self.real_run(args, timeout, cwd, env)

    def spawn(self, args, log_file, stdout=None, env=None, cwd=None):
        ap.review_run(args[-1])
        return "0:0", False

    def commit(self, name, text):
        (self.work / name).write_text(text)
        git(self.work, "add", ".")
        git(self.work, "commit", "-q", "-m", f"change {name}")
        return git(self.work, "rev-parse", "HEAD")

    def review(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ap.cmd_review("feature", ["review", "feature", "--repo", str(self.clone), *args])
        return out.getvalue()

    def runs(self, log):
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


class RunTests(Run):
    """`review <branch>` from start to the printed report."""

    def test_a_text_change_runs_on_vibe_read_only_with_the_note_and_the_pr_text(self):
        self.commit("README.md", "two\n")
        self.pr = {"url": "https://github.com/o/r/pull/5", "body": "What and why.", "baseRefName": "main"}
        out = self.review("--note", str(self.note))
        self.assertIn("Reviewed by: Vibe (mistral-5-flash, max thinking)", out)
        self.assertIn("$0.", out)
        report = Path(out.split("Report: ")[1].splitlines()[0])
        self.assertEqual(report.read_text(encoding="utf-8"), REPORT)
        argv = self.runs(self.vibe_log)[0]["argv"]
        self.assertEqual(argv[argv.index("--thinking") + 1], "max")
        prompt = (report.parent / "prompt.md").read_text(encoding="utf-8")
        for text in ("# Reviewer", "the whole branch", "note.md", "pr-body.md", "pull/5"):
            self.assertIn(text, prompt)
        self.assertEqual((report.parent / "pr-body.md").read_text(encoding="utf-8"), "What and why.")
        self.assertEqual(self.runs(self.claude_log), [])

    def test_a_code_change_runs_on_vibe_first(self):
        self.commit("a.txt", "b\n")
        out = self.review()
        self.assertIn("Reviewed by: Vibe", out)
        self.assertEqual(self.runs(self.claude_log), [])

    def test_an_important_change_runs_as_opus_on_the_account_with_the_brief_on_stdin(self):
        self.commit("a.txt", "b\n")
        out = self.review("--important", "synthetic: the merge code")
        self.assertIn(f"Reviewed by: {ACCOUNT} (Claude Opus)", out)
        self.assertIn("$1.23 at list price", out)
        (run,) = self.runs(self.claude_log)
        self.assertEqual(run["account"], "primary")
        self.assertEqual(run["cacheTtl"], "5m")
        self.assertEqual(run["argv"][run["argv"].index("--model") + 1], "opus")
        self.assertEqual(run["argv"][run["argv"].index("--agent") + 1], "rs-reviewer")
        self.assertIn("Review branch `feature`", run["brief"])
        self.assertIn("/repo.worktrees/feature`)", run["brief"])  # forward slashes: Git Bash drops backslashes

    def test_a_failed_place_goes_to_the_next_and_is_named(self):
        self.commit("a.txt", "b\n")
        with unittest.mock.patch.dict(os.environ, {"FAKE_VIBE_MODE": "signin"}):
            out = self.review()
        self.assertIn(f"Reviewed by: {ACCOUNT} (Claude Opus)", out)
        self.assertIn("Not used: Vibe (mistral-5-flash, max thinking): signin", out)
        with unittest.mock.patch.dict(os.environ, {"FAKE_CLAUDE_PRIMARY": "limit"}):
            out = self.review("--important", "synthetic: the merge code")
        self.assertIn("Reviewed by: Vibe", out)
        self.assertIn(f"Not used: {ACCOUNT}: You've hit your 5-hour limit", out)

    def test_a_place_that_takes_too_long_is_named_so(self):
        self.commit("a.txt", "b\n")
        real = ap.review_on

        def review_on(place, job, folder):
            if place == ap.PRIMARY:
                raise subprocess.TimeoutExpired(["claude", "x" * 500], ap.REVIEW_TIMEOUT)
            return real(place, job, folder)

        with unittest.mock.patch.object(ap, "review_on", review_on):
            out = self.review("--important", "synthetic: the merge code")
        self.assertIn(f"Not used: {ACCOUNT}: no answer within 60 minutes", out)
        self.assertIn("Reviewed by: Vibe", out)

    def test_a_vibe_run_that_hangs_is_named_with_its_own_wait(self):
        self.commit("README.md", "two\n")
        real = ap.review_on

        def review_on(place, job, folder):
            if place == ap.VIBE:  # its outer wait is 10 minutes longer than a Claude run's
                raise subprocess.TimeoutExpired(["vibe_run.py"], ap.REVIEW_TIMEOUT + 600)
            return real(place, job, folder)

        with unittest.mock.patch.object(ap, "review_on", review_on):
            out = self.review()
        self.assertIn("Not used: Vibe (mistral-5-flash, max thinking): no answer within 70 minutes", out)
        self.assertIn(f"Reviewed by: {ACCOUNT}", out)

    def test_since_needs_a_commit_of_the_branch(self):
        self.commit("a.txt", "b\n")
        for args in (["--since"], ["--since", "0123456789"]):
            with self.assertRaises(SystemExit) as cm:
                self.review(*args)
            self.assertIn("--since: no commit", str(cm.exception.code))
        self.assertEqual(self.runs(self.claude_log) + self.runs(self.vibe_log), [])

    def test_a_fix_that_did_not_hold_gets_rounds_4_and_5_and_no_more(self):
        since = self.commit("a.txt", "b\n")
        self.commit("a.txt", "c\n")
        for n in ("4", "5"):
            self.assertIn(f"round {n}", self.review("--since", since, "--round", n, "--previous", str(self.note)))
        with self.assertRaises(SystemExit) as cm:
            self.review("--since", since, "--round", "6")
        self.assertIn("--round takes 1 to 5", str(cm.exception.code))

    def test_a_paused_account_is_skipped(self):
        ap.DISK.write(ap.STATE, json.dumps({"limitHit": ap.now_iso()}))
        self.commit("a.txt", "b\n")
        out = self.review("--important", "synthetic: the merge code")
        self.assertIn("Reviewed by: Vibe", out)
        self.assertIn("paused at its usage limit", out)
        self.assertEqual(self.runs(self.claude_log), [])

    def test_with_no_place_left_it_fails_and_reports_no_review(self):
        self.commit("a.txt", "b\n")
        with unittest.mock.patch.dict(os.environ, {"FAKE_CLAUDE_PRIMARY": "limit", "FAKE_VIBE_MODE": "crash"}), \
                self.assertRaises(SystemExit) as cm:
            self.review()
        self.assertIn("NO REVIEW: no place could review it", str(cm.exception.code))
        self.assertIn(ACCOUNT, str(cm.exception.code))

    def test_a_review_that_changes_the_worktree_is_an_error(self):
        self.commit("a.txt", "b\n")
        with unittest.mock.patch.dict(os.environ, {"FAKE_CLAUDE_PRIMARY": "write"}), self.assertRaises(SystemExit) as cm:
            self.review("--important", "synthetic: the merge code")
        self.assertIn("changed the repo", str(cm.exception.code))
        self.assertEqual([r["account"] for r in self.runs(self.claude_log)], ["primary"])
        self.assertEqual(self.runs(self.vibe_log), [])

    def test_a_fix_round_runs_on_vibe_with_only_the_fix_commits_and_the_earlier_findings(self):
        since = self.commit("a.txt", "b\n")
        self.commit("a.txt", "c\n")
        out = self.review("--since", since, "--previous", str(self.note))
        self.assertIn("round 2", out)
        self.assertIn("Reviewed by: Vibe", out)
        prompt = (Path(out.split("Report: ")[1].splitlines()[0]).parent / "prompt.md").read_text(encoding="utf-8")
        self.assertIn(f"only the commits after `{since}`", prompt)
        self.assertIn("The findings of earlier rounds are in", prompt)

    def test_a_fix_round_runs_on_claude_while_the_builds_are_balanced_to_it(self):
        since = self.commit("a.txt", "b\n")
        self.commit("a.txt", "c\n")
        line = "runs on Claude, balancing: Vibe 70% used at 57% of its week, account 10%, target today 20%"
        with unittest.mock.patch.object(ap, "balance_readings", lambda state: line):
            out = self.review("--since", since)
        self.assertIn("Why this order: round 2 checks fixes, and it runs on Claude, balancing", out)
        self.assertIn(f"Reviewed by: {ACCOUNT} (Claude Sonnet)", out)
        self.assertEqual(self.runs(self.vibe_log), [])

    def test_a_branch_in_no_worktree_and_a_branch_with_no_change_say_what_to_do(self):
        git(self.clone, "branch", "other", "origin/main")
        with self.assertRaises(SystemExit) as cm:
            ap.cmd_review("other", ["review", "other", "--repo", str(self.clone)])
        self.assertIn("worktree add", str(cm.exception.code))
        self.assertIn('( local )/worktrees/repo/other" other', str(cm.exception.code))
        with self.assertRaises(SystemExit) as cm:
            self.review()
        self.assertIn("nothing to review", str(cm.exception.code))

    def test_a_review_that_still_runs_says_how_to_wait_for_it(self):
        self.commit("README.md", "two\n")
        out = io.StringIO()
        with unittest.mock.patch.object(ap, "spawn_detached", lambda args, log_file: (ap.proc_token(os.getpid()), False)), \
                unittest.mock.patch.object(ap, "REVIEW_WAIT", 0), contextlib.redirect_stdout(out), \
                self.assertRaises(SystemExit) as cm:
            ap.cmd_review("feature", ["review", "feature", "--repo", str(self.clone)])
        self.assertEqual(cm.exception.code, 3)
        self.assertIn("review --wait", out.getvalue())
        folder = out.getvalue().rsplit('review --wait "', 1)[1].split('"')[0]
        ap.write(os.path.join(folder, "pid"), "999999:1")  # the worker is gone and left no result
        with self.assertRaises(SystemExit) as cm:
            ap.cmd_review(None, ["review", "--wait", folder])
        with self.assertRaises(SystemExit) as bare:
            ap.cmd_review(None, ["review", "--wait"])
        self.assertIn("needs the folder", str(bare.exception.code))
        self.assertIn("ended without a result", str(cm.exception.code))


if __name__ == "__main__":
    unittest.main()
