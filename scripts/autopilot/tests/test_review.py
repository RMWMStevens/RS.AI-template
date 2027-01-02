"""Tests of `autopilot.py review`: where a review round of an RS.AI branch runs, and the fallback when a place cannot take
it. `claude` and `vibe` are stand-ins (fake_claude.py, fake_vibe.py), `gh` is faked, and the git repos are temporary."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import test_autopilot as base
import test_vibe_run as vibe_base
from git_fixture import copy_repos, remove_tree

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
        self.assertEqual(places, [me])
        self.assertIn("it needs the docs of Vibe", why)

    def test_the_important_list_keeps_claude_before_vibe(self):
        order = [ap.PRIMARY, ap.VIBE]
        for path in ("hooks/check-write-edit.py", "hooks/allow-shell-commands.py", "hooks/me-sync.py", "vibe/pre-tool.py",
                     "scripts/autopilot/hooks/guard.py", "scripts/run_tree.py", "scripts/unattended.py", "addons/x/unattended.py", "setup.py", "addons/x/setup.py",
                     "settings/github-owner.txt"):
            places, why = ap.review_places([("M", "README.md"), ("M", path)], 1)
            self.assertEqual(places, order, path)
            self.assertIn(path, why)
        self.assertEqual(ap.review_places([("R", "setup.py"), ("R", "install.py")], 1)[0], order)  # renamed away
        for path in ("hooks/tests/test_me_sync.py", "scripts/autopilot/autopilot.py", "setup.ps1"):
            self.assertNotEqual(ap.review_places([("M", path)], 1)[0], order, path)

    def test_a_review_asked_for_on_claude_never_goes_to_vibe(self):
        for round_no in (1, 2, 3):
            for asked in ({"important": "the user asked for Claude"}, {"research": "it needs Claude"}):
                self.assertEqual(ap.review_places(TEXT, round_no, balanced="a line", **asked)[0], [ap.PRIMARY])

    def test_fix_rounds_start_on_vibe_whatever_changed(self):
        for round_no in (2, 3):
            places, _ = ap.review_places([("M", "setup.py")], round_no)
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

    @classmethod
    def setUpClass(cls):
        """The clone and its worktree on `feature`, built once: each test gets a copy."""
        cls.template = Path(tempfile.mkdtemp(prefix="rs-review-template-"))
        cls.addClassCleanup(remove_tree, cls.template)
        clone = vibe_base.make_clone(cls.template)
        (clone / "README.md").write_text("one\n")
        git(clone, "add", ".")
        git(clone, "commit", "-q", "-m", "readme")
        git(clone, "push", "-q", "origin", "HEAD:main")
        git(clone, "worktree", "add", "-q", "-b", "feature", str(cls.template / "repo.worktrees" / "feature"),
            "origin/main")

    def setUp(self):
        os.makedirs(ap.HOME, exist_ok=True)  # test_autopilot's tearDownModule removes it when its tests ended first
        self.addCleanup(lambda: base.exists(ap.STATE) and base.forget(ap.STATE))
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-review-"))
        self.addCleanup(remove_tree, self.tmp)
        self.addCleanup(remove_tree, os.path.join(ap.HOME, "reviews"))
        copy_repos(self.template, self.tmp)
        self.clone, self.work = self.tmp / "repo", self.tmp / "repo.worktrees" / "feature"
        self.note = self.tmp / "note.md"
        self.note.write_text("# Note\n")
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        vibe_base.launcher(bin_dir / "claude", "fake_claude.py")
        self.claude_log, self.vibe_log = self.tmp / "claude.log", self.tmp / "vibe.log"
        env = unittest.mock.patch.dict(os.environ, {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "VIBE_BIN": str(vibe_base.fake_bin(self.tmp)),
            "FAKE_CLAUDE_LOG": str(self.claude_log), "FAKE_VIBE_LOG": str(self.vibe_log), "FAKE_VIBE_FINAL": REPORT,
            "VIBE_HOME": str(self.tmp / "vibe-home")})
        vibe_base.write_guard(self.tmp / "vibe-home")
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

    def test_a_later_round_leaves_the_pr_text_alone_and_text_checks_only_that(self):
        first = self.commit("a.txt", "b\n")
        self.commit("a.txt", "c\n")
        self.pr = {"url": "https://github.com/o/r/pull/5", "body": "What and why.", "baseRefName": "main"}
        prompt = lambda out: (Path(out.split("Report: ")[1].splitlines()[0]).parent / "prompt.md").read_text(encoding="utf-8")
        later = prompt(self.review("--since", first))
        self.assertIn("The PR's text is not part of this round", later)
        self.assertNotIn("pr-body.md", later)
        out = self.review("--text")
        self.assertIn(", PR text check.", out)
        for text in ("PR text check, after the last round", "pr-body.md"):
            self.assertIn(text, prompt(out))

    def test_a_text_check_of_a_pr_without_text_ends_at_once(self):
        self.commit("a.txt", "b\n")
        with self.assertRaises(SystemExit) as cm:
            self.review("--text")
        self.assertIn("no PR text to check", str(cm.exception.code))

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
        self.commit("setup.py", "b\n")  # on the important list: Claude first, then Vibe
        with unittest.mock.patch.dict(os.environ, {"FAKE_CLAUDE_PRIMARY": "limit"}):
            out = self.review()
        self.assertIn("Reviewed by: Vibe", out)
        self.assertIn(f"Not used: {ACCOUNT}: You've hit your 5-hour limit", out)

    def test_a_place_that_takes_too_long_is_named_so(self):
        self.commit("setup.py", "b\n")
        real = ap.review_on

        def review_on(place, job, folder):
            if place == ap.PRIMARY:
                raise subprocess.TimeoutExpired(["claude", "x" * 500], ap.REVIEW_TIMEOUT)
            return real(place, job, folder)

        with unittest.mock.patch.object(ap, "review_on", review_on):
            out = self.review()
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
        elsewhere = git(self.work, "commit-tree", "HEAD^{tree}", "-p", "HEAD~1", "-m", "not on the branch")
        with self.assertRaises(SystemExit) as cm:
            self.review("--since", elsewhere)
        self.assertIn(f"--since: `{elsewhere}` is no ancestor of the head", str(cm.exception.code))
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
        self.commit("setup.py", "b\n")
        out = self.review()
        self.assertIn("Reviewed by: Vibe", out)
        self.assertIn("paused at its usage limit", out)
        self.assertEqual(self.runs(self.claude_log), [])

    def test_a_review_asked_for_on_claude_fails_when_the_account_is_paused(self):
        ap.DISK.write(ap.STATE, json.dumps({"limitHit": ap.now_iso()}))
        self.commit("a.txt", "b\n")
        with self.assertRaises(SystemExit) as cm:
            self.review("--important", "synthetic: the merge code")
        self.assertIn("NO REVIEW: no place could review it", str(cm.exception.code))
        self.assertEqual(self.runs(self.claude_log) + self.runs(self.vibe_log), [])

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
        second = self.tmp / "round-2.md"
        second.write_text("# Review\n")
        out = self.review("--since", since, "--previous", str(self.note), "--previous", str(second))
        self.assertIn("round 2", out)
        self.assertIn("Reviewed by: Vibe", out)
        prompt = (Path(out.split("Report: ")[1].splitlines()[0]).parent / "prompt.md").read_text(encoding="utf-8")
        self.assertIn(f"only the commits after `{since}`", prompt)
        named = ", ".join(f"`{p.as_posix()}`" for p in (self.note, second))
        self.assertIn(f"The findings of earlier rounds are in {named}:", prompt)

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


class CostRowTests(Run):
    """The cost file's rows of `review` runs."""

    def setUp(self):
        super().setUp()
        for name, value in (("INBOX", str(self.tmp / "inbox.md")), ("LOG", str(self.tmp / "autopilot.log")),
                            ("NOTES", str(self.tmp / "projects")), ("STAGE_ITEM", None),
                            ("project_links", lambda: {"widget": [Path("projects/widget")]})):
            patch = unittest.mock.patch.object(ap, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        Path(ap.INBOX).write_text("PC: desktop\n")

    def rows(self):
        return ap.read_costs()[0]

    def import_costs(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ap.cmd_costs_import()
        return out.getvalue()

    def saved(self, branch, repo="Widget", **files):
        """The folder of a finished round, its result files as given."""
        folder = Path(ap.HOME, "reviews", f"20261230-1000-{branch}-r1-abc{len(branch)}")
        (folder / "vibe").mkdir(parents=True)
        job = {"worktree": str(self.tmp / "worktrees" / repo / branch), "branch": branch,
               "places": [ap.VIBE, ap.PRIMARY]}
        (folder / "job.json").write_text(json.dumps(job))
        for name, data in files.items():
            path = folder / "vibe" / "exit.json" if name == "vibe" else folder / f"{name}.json"
            path.write_text(json.dumps(data))
        return str(folder)

    CLAUDE = {"total_cost_usd": 1.5, "duration_ms": 120_000, "modelUsage": {"claude-opus-5-6": {
        "inputTokens": 10, "outputTokens": 100_000, "cacheReadInputTokens": 500_000, "costUSD": 1.5}}}
    VIBE_EXIT = {"started": "2026-12-30T09:00:00Z", "ended": "2026-12-30T09:03:00Z", "usd": 0.062,
                 "usage": {"model": "mistral-5-0-flash", "input": 970_000, "cached": 840_000, "output": 22_000}}

    def test_each_place_that_spent_gets_a_row(self):
        folder = self.saved("tabs", vibe=self.VIBE_EXIT, primary=self.CLAUDE)
        vibe, claude = ap.review_rows(folder, "desktop", ap.project_links(), {})
        self.assertEqual({k: vibe[k] for k in ("project", "feature", "stage", "account", "basis", "usd", "minutes",
                                               "in_m", "out_m", "findings")},
                         {"project": "widget", "feature": "tabs", "stage": "review", "account": ap.VIBE,
                          "basis": "list-price estimate", "usd": "0.06", "minutes": "3.0", "in_m": "0.97",
                          "out_m": "0.02", "findings": ""})
        self.assertEqual({k: claude[k] for k in ("usd", "models", "minutes", "cached_m", "out_m")},
                         {"usd": "1.50", "models": "claude-opus-5-6:1.50", "minutes": "2.0", "cached_m": "0.500000",
                          "out_m": "0.100000"})
        self.assertNotIn("account", claude)
        self.assertNotEqual(vibe["chat"], claude["chat"])

    def test_a_place_that_spent_nothing_gets_no_row(self):
        folder = self.saved("tabs", vibe={"kind": "signin", "usd": None}, primary={"is_error": True, "total_cost_usd": 0})
        self.assertEqual(ap.review_rows(folder, "desktop", ap.project_links(), {}), [])

    def test_the_row_names_the_feature_of_the_branch(self):
        folder = self.saved("short", primary=self.CLAUDE)
        items = {"widget-long-title": {"branch": "short", "repo": str(self.tmp / "Widget")}}
        (row,) = ap.review_rows(folder, "desktop", ap.project_links(), items)
        self.assertEqual(row["feature"], "long-title")
        (row,) = ap.review_rows(self.saved("work-branch", repo="Secret", primary=self.CLAUDE), "desktop",
                                ap.project_links(), {})
        self.assertEqual(row["project"], "work")
        self.assertNotIn("work-branch", json.dumps(row))

    def test_the_import_adds_the_runs_once_and_keeps_a_row_that_is_there(self):
        self.saved("tabs", vibe=self.VIBE_EXIT, primary=self.CLAUDE)
        self.assertIn("2 added", self.import_costs())
        first = self.rows()
        self.assertIn(": 0 added", self.import_costs().splitlines()[-1])
        self.assertEqual(self.rows(), first)
        known = ap.review_rows(self.saved("tabs-2", primary=self.CLAUDE), "desktop", ap.project_links(), {})
        ap.upsert_costs([{**known[0], "feature": "known-then"}], "desktop")
        self.import_costs()
        self.assertIn("known-then", [r["feature"] for r in self.rows()])

    def test_a_review_run_adds_its_rows(self):
        self.commit("README.md", "two\n")
        with unittest.mock.patch.object(ap, "STAGE_ITEM", str(self.tmp / "items" / "widget-from-the-chat")):
            self.review()
        (row,) = self.rows()
        self.assertEqual((row["project"], row["feature"], row["stage"], row["account"]),
                         ("widget", "from-the-chat", "review", ap.VIBE))

    def test_a_cost_row_that_fails_does_not_stop_the_review(self):
        self.commit("README.md", "two\n")
        with unittest.mock.patch.object(ap, "upsert_costs", side_effect=OSError("disk full")):
            self.assertIn("Reviewed by: Vibe", self.review())


class GeneratedFilesTests(unittest.TestCase):
    """The brief leaves the generated EF Core files beside a migration out of the diff it tells the reviewer to read."""

    @classmethod
    def setUpClass(cls):
        """A repo with `origin/main`, built once: each test gets a copy."""
        cls.template = Path(tempfile.mkdtemp(prefix="rs-brief-template-"))
        cls.addClassCleanup(remove_tree, cls.template)
        git(cls.template, "init", "-q", "-b", "main")
        for k, v in (("user.name", "t"), ("user.email", "t@example.com")):
            git(cls.template, "config", k, v)
        (cls.template / "start.txt").write_text("x\n", encoding="utf-8")
        git(cls.template, "add", "-A")
        git(cls.template, "commit", "-q", "-m", "start.txt")
        git(cls.template, "update-ref", "refs/remotes/origin/main", "HEAD")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-brief-"))
        self.addCleanup(remove_tree, self.tmp)
        self.repo = self.tmp / "app"
        copy_repos(self.template, self.repo)

    def commit(self, name, text="x\n"):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", name)
        return git(self.repo, "rev-parse", "HEAD")

    def brief(self, head, since=None, n=1, worktree=None):
        v = {"worktree": str(worktree or self.repo), "branch": "b", "base": "main", "pr": None}
        return ap.review_brief({"note": None}, v, n, head, since=since, body=str(self.tmp / "no-body.md"))

    def diff_files(self, rev, *pathspecs):
        out = subprocess.run(["git", "-C", str(self.repo), "diff", "--name-only", rev, "--", *pathspecs],
                             capture_output=True, text=True, check=True)
        return out.stdout.split()

    def migration(self):
        """Commits that change a migration beside its two generated files, and a normal file. Returns the head."""
        self.commit("Dal/Migrations/20260101_Add.cs", "migration\n")
        self.commit("Dal/Migrations/20260101_Add.Designer.cs", "generated\n")
        self.commit("Dal/Migrations/AppDbContextModelSnapshot.cs", "generated\n")
        return self.commit("a.txt", "a\n")

    def test_round_1_leaves_the_generated_files_out_of_the_command_and_names_them(self):
        head = self.migration()
        brief = self.brief(head)
        self.assertIn(f"git diff origin/main...{head} -- ':(exclude,glob)Dal/Migrations/*.Designer.cs' ':(exclude,glob)Dal/Migrations/*ModelSnapshot.cs'", brief)
        self.assertIn("`Dal/Migrations/20260101_Add.Designer.cs`", brief)
        self.assertIn("`Dal/Migrations/AppDbContextModelSnapshot.cs`", brief)
        self.assertIn("you may open each file", brief)
        files = self.diff_files(f"origin/main...{head}", ":(exclude,glob)Dal/Migrations/*.Designer.cs", ":(exclude,glob)Dal/Migrations/*ModelSnapshot.cs")
        self.assertIn("Dal/Migrations/20260101_Add.cs", files)  # the migration itself stays in
        self.assertIn("a.txt", files)
        self.assertNotIn("Dal/Migrations/20260101_Add.Designer.cs", files)
        self.assertNotIn("Dal/Migrations/AppDbContextModelSnapshot.cs", files)

    def test_a_later_round_leaves_the_generated_files_out_too(self):
        since = self.commit("base.txt", "b\n")
        head = self.migration()
        brief = self.brief(head, since=since, n=2)
        self.assertIn(f"only the commits after `{since}` (`git diff {since}..{head} -- ':(exclude,glob)Dal/Migrations/*.Designer.cs' "
                      f"':(exclude,glob)Dal/Migrations/*ModelSnapshot.cs'`) and how they interact with the code around them", brief)
        self.assertIn("`Dal/Migrations/20260101_Add.Designer.cs`", brief)
        self.assertIn("`Dal/Migrations/AppDbContextModelSnapshot.cs`", brief)

    def test_no_migration_keeps_the_brief_word_for_word(self):
        head = self.commit("a.txt", "a\n")
        brief = self.brief(head)
        self.assertIn(f"the whole branch (`git diff origin/main...{head}`)", brief)
        self.assertNotIn(":(exclude", brief)
        self.assertNotIn("Left out", brief)

    def test_a_designer_file_outside_migrations_keeps_the_brief_word_for_word(self):
        head = self.commit("Scripts/Thing.Designer.cs", "hand written\n")
        brief = self.brief(head)
        self.assertIn(f"the whole branch (`git diff origin/main...{head}`)", brief)
        self.assertNotIn(":(exclude", brief)
        self.assertNotIn("Left out", brief)

    def test_a_snapshot_with_no_migration_beside_it_stays_in(self):
        head = self.commit("Dal/Migrations/AppDbContextModelSnapshot.cs", "a merge changed it\n")
        brief = self.brief(head)
        self.assertIn(f"the whole branch (`git diff origin/main...{head}`)", brief)
        self.assertNotIn(":(exclude", brief)
        self.assertNotIn("Left out", brief)
        self.assertIn("Dal/Migrations/AppDbContextModelSnapshot.cs", self.diff_files(f"origin/main...{head}"))

    def test_only_the_folder_with_a_migration_loses_its_generated_files(self):
        self.commit("Dal/Migrations/20260101_Add.cs", "migration\n")
        self.commit("Dal/Migrations/20260101_Add.Designer.cs", "generated\n")
        self.commit("Other/Migrations/O.Designer.cs", "hand changed\n")
        head = self.commit("a.txt", "a\n")
        brief = self.brief(head)
        self.assertIn("':(exclude,glob)Dal/Migrations/*.Designer.cs'", brief)
        self.assertNotIn("Other/Migrations", brief)
        files = self.diff_files(f"origin/main...{head}", ":(exclude,glob)Dal/Migrations/*.Designer.cs", ":(exclude,glob)Dal/Migrations/*ModelSnapshot.cs")
        self.assertIn("Other/Migrations/O.Designer.cs", files)

    def test_a_subfolder_of_the_migrations_folder_keeps_its_files(self):
        """Without `glob` in the pathspec `*` also matches `/`, and a subfolder's files would leave the diff unnamed."""
        self.commit("Dal/Migrations/20260101_Add.cs", "migration\n")
        self.commit("Dal/Migrations/20260101_Add.Designer.cs", "generated\n")
        self.commit("Dal/Migrations/Old/X.Designer.cs", "hand changed\n")
        self.commit("Dal/Migrations/Old/YModelSnapshot.cs", "hand changed\n")
        head = self.commit("a.txt", "a\n")
        brief = self.brief(head)
        self.assertIn("`Dal/Migrations/20260101_Add.Designer.cs`", brief)
        self.assertNotIn("Old/X.Designer.cs", brief)  # not left out, so not named
        files = self.diff_files(f"origin/main...{head}", *re.findall(r"'([^']+)'", brief))  # the brief's own pathspecs
        self.assertIn("Dal/Migrations/20260101_Add.cs", files)  # the migration itself stays in
        self.assertNotIn("Dal/Migrations/20260101_Add.Designer.cs", files)
        self.assertIn("Dal/Migrations/Old/X.Designer.cs", files)
        self.assertIn("Dal/Migrations/Old/YModelSnapshot.cs", files)

    def test_git_that_cannot_list_the_files_raises_with_its_message(self):
        for worktree in (None, self.tmp / "not-a-repo"):
            with self.subTest(worktree=worktree), self.assertRaises(RuntimeError) as ctx:
                self.brief("a" * 40, worktree=worktree)
            self.assertIn("git diff --name-only failed", str(ctx.exception))

    def test_the_reviewer_agent_holds_the_same_rule_and_the_same_two_paths(self):
        text = Path(ap.REVIEWER).read_text(encoding="utf-8")
        for pattern in ap.GENERATED_BESIDE_MIGRATION:
            self.assertIn(pattern, text)
        self.assertIn("Migrations/", text)
        self.assertIn("You may open each file you leave out", text)
        self.assertIn("are the exception", text.split("## A maintenance pass")[1])


if __name__ == "__main__":
    unittest.main()
