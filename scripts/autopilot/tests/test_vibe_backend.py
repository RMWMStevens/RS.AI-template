"""Tests of the autopilot's Vibe builder (R24 to R32): the loop drives a fake `vibe` (fake_vibe.py) in a real temporary git
repo, with `gh` and the Claude review faked. Every file and name is synthetic."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import csv
import fnmatch
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
import unittest.mock
from pathlib import Path

import test_autopilot as base
from test_vibe_run import fake_bin, git, make_clone, write_guard  # it also puts hooks/tests on the path and turns git maintenance off
from git_fixture import copy_repos, remove_tree  # noqa: E402

ap = base.ap
tearDownModule = base.tearDownModule  # importing test_autopilot made its temp folders, and setUp makes them again
HERE = Path(__file__).resolve().parent
STEP = HERE / "step.py"
PY = sys.executable
FINDING = "# Review of feature at abc\n## Findings\n### 1. 🔴 · reliability · `a.txt:1` · introduced: yes\nIt can fail → catch it.\n"
CLEAN = "# Review of feature at abc\n## Requirements\nR1: implemented\n"
SEEN = ("# Review of feature at abc\n## Findings\n### 1. 🟡 · simplicity · `old.txt:2` · introduced: no · size: small\nOld code.\n"
        "## Seen nearby\n- `x.txt:9` stale comment\n")


def step(*args):
    return " ".join(f'"{a}"' for a in (PY, STEP, *args))


class VibeBackendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """The origin and its clone, built once: each test gets a copy of its own."""
        cls.template = Path(tempfile.mkdtemp(prefix="vibe-backend-template-"))
        cls.addClassCleanup(remove_tree, cls.template)
        make_clone(cls.template)

    def fresh(self):
        """A second run within one test, on new repos and state."""
        self.doCleanups()
        self.setUp()

    def setUp(self):
        base.make_folders()
        self.tmp = Path(tempfile.mkdtemp(prefix="vibe-backend-"))
        copy_repos(self.template, self.tmp)
        self.clone = self.tmp / "repo"
        self.repo = os.path.normpath(str(self.clone))
        self.readme = self.tmp / "README.md"
        self.readme.write_text("Lokale map: `repo`\n\nBuilder checks: exit 0\n", encoding="utf-8")
        self.seen = self.tmp / "20261220-seen-nearby.md"
        self.fake = base.Fake()
        self.title = "PR 5 of Flash builder: builder backend"
        self.key = ap.key_of(self.repo, self.title)
        self.note = Path(base.NOTES) / f"{self.key}.md"
        self.note.write_text("# Note\n\nReview: opus: round 1 on Claude for these tests\n\n## Progress\n- started\n\n## Decisions\n- one\n", encoding="utf-8")
        self.plan_file, self.log = self.tmp / "plan.json", self.tmp / "fake.log"
        self.spawned, self.gh, self.claude_reports, self.account_problem = [], [], [], None
        saved = {n: getattr(ap, n) for n in ("gh_pr", "end_process", "prechecks", "need_tools", "spawn_loop", "spawn_detached", "run",
                                             "notes_readme", "own_repo", "seen_file", "costs_dir", "INBOX", "transcript_facts",
                                             "global_checks", "keep_peak")}
        for n, v in saved.items():
            self.addCleanup(setattr, ap, n, v)
        self.real_end_process, self.real_keep_peak = saved["end_process"], saved["keep_peak"]
        ap.keep_peak = lambda state, item, ex: None  # it writes the README and a NOTE: one test below keeps it
        ap.gh_pr, ap.end_process = self.fake.gh_pr, self.fake.end_process
        ap.prechecks = lambda state, repo, acct=ap.PRIMARY: (None, repo)
        ap.need_tools = lambda: None
        ap.global_checks = lambda state, acct=ap.PRIMARY: self.account_problem
        ap.spawn_loop = lambda state: (ap.save(state), "loop faked")[1]
        ap.spawn_detached = self.spawn
        self.real_run = saved["run"]
        ap.run = self.run_fake
        ap.notes_readme, ap.own_repo, ap.seen_file = (lambda repo: str(self.readme)), (lambda repo: True), (lambda repo: str(self.seen).replace("\\", "/"))
        ap.costs_dir = lambda: str(self.tmp / "costs")
        ap.INBOX = str(self.tmp / "inbox.md")
        Path(ap.INBOX).write_text("Last run: never\nPC: testpc\n", encoding="utf-8")
        env = patch_env = {"VIBE_BIN": str(fake_bin(self.tmp)), "FAKE_VIBE_LOG": str(self.log), "FAKE_VIBE_PLAN": str(self.plan_file),
                           "MISTRAL_API_KEY": "synthetic-key", "VIBE_HOME": str(self.tmp / "vibe-home")}
        write_guard(self.tmp / "vibe-home")
        p = unittest.mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(remove_tree, self.tmp)
        self.addCleanup(remove_tree, ap.item_file(self.key, ""))
        self.addCleanup(self.note.unlink)
        self.fake.prs["https://github.com/o/r/pull/7"] = {"state": "OPEN", "url": "https://github.com/o/r/pull/7", "isDraft": False,
                                                          "headRefName": ap.slug(self.title, 40), "baseRefName": "main"}
        self.dir = ap.item_file(self.key, "").rstrip("\\/")

    # --- fakes ---

    def spawn(self, args, log_file, stdout=None, env=None, cwd=None):
        """Runs the step at once: a detached process that has ended by the next tick."""
        self.spawned.append({"args": args, "env": env, "cwd": cwd})
        if args[0] == "claude":
            Path(stdout).write_text(json.dumps(self.claude_reports.pop(0)), encoding="utf-8")
        else:
            subprocess.run(args, check=False, capture_output=True)
        return "0:0", False

    def run_fake(self, args, timeout=120, cwd=None, env=None):
        if args[0] == "gh":
            self.gh.append(args)
            if args[1:3] == ["pr", "create"] and getattr(self, "create_error", None):
                return 1, "", self.create_error
            if args[1:4] == ["api", "-X", "PATCH"] and getattr(self, "edit_fails", 0) > 0:
                self.edit_fails -= 1
                return 1, "", "HTTP 502"
            return (0, "https://github.com/o/r/pull/7", "") if args[1:3] == ["pr", "create"] else (0, "", "")
        return self.real_run(args, timeout, cwd, env)

    def plan(self, *entries):
        self.plan_file.write_text(json.dumps(entries), encoding="utf-8")

    def report(self, text, usd=1.5):
        """A round-1 review result with all token fields and a duration, whose kinds add up to its own $ (opus-5-5 at
        4/20/0.20 per million: new text $0.54, re-read $0.06, output $0.90)."""
        self.claude_reports.append({"result": text, "total_cost_usd": usd, "duration_ms": 120_000, "modelUsage": {
            "claude-opus-5-5": {"costUSD": usd, "inputTokens": 100_000, "cacheReadInputTokens": 300_000,
                                "outputTokens": 45_000, "cacheCreationEphemeral5mInputTokens": 20_000,
                                "cacheCreationEphemeral1hInputTokens": 5_000, "thinkingTokens": 5_000}}})

    def build_step(self, **claims):
        return {"sh": step("commit", "a.txt") + " && " + step("result", self.dir, *[f"{k}={v}" for k, v in claims.items()])}

    def start(self, **extra):
        state = {"items": {}, "pending": [], "reported": {}, "inbox": []}
        state["pending"].append({"key": self.key, "title": self.title, "repo": self.repo, "note": str(self.note), "from": "build", **extra})
        ap.start_next(state)
        return state

    def drive(self, state, first=False, limit=20):
        for _ in range(limit):
            item = state["items"].get(self.key)
            if not item or item["stage"] not in ap.ACTIVE or item.get("asking") or item.get("held"):
                break
            ap.vibe_check(state, item, first)
            first = False
        return state["items"].get(self.key)

    def kinds(self, state):
        return [e["kind"] for e in state["inbox"]]

    def cost_rows(self):
        with open(self.tmp / "costs" / "autopilot-costs-testpc.csv", encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    # --- resolution: R24 ---

    def test_a_repo_with_a_checks_line_builds_on_vibe_by_default_and_a_builder_claude_line_opts_it_out(self):
        state = {"items": {}, "pending": [], "reported": {}, "inbox": []}
        item = {"key": "k", "title": "t", "repo": self.repo}
        self.assertEqual(ap.builder_of(state, item, "build"), "vibe")
        self.assertEqual(ap.builder_of(state, item, "change"), "vibe")
        self.readme.write_text("Lokale map: `repo`\n\nBuilder: claude: RS.AI is mainly a Claude repo, so its builds stay on Claude "
                               ".\nBuilder checks: exit 0\n", encoding="utf-8")
        self.assertEqual(ap.builder_of(state, item, "build"), "claude")
        self.assertEqual(ap.builder_of(state, item, "change"), "claude")
        self.assertEqual(ap.builder_of(state, {**item, "builder": "vibe"}, "build"), "vibe", "--builder vibe overrides the line")
        self.assertEqual(state["inbox"], [])

    def test_without_a_github_account_no_vibe_run_trusts_a_repo(self):
        state = {"items": {}, "pending": [], "reported": {}, "inbox": []}
        item = {"key": "k", "title": "t", "repo": self.repo}
        with unittest.mock.patch.object(ap, "github_owner", lambda: ""):
            self.assertEqual(ap.builder_of(state, item, "build"), "claude")
            self.assertEqual(ap.builder_of(state, {**item, "builder": "vibe"}, "build"), "claude")
            for asked in (item, {**item, "builder": "vibe"}):
                self.assertEqual(ap.claude_build_cause(state, asked, "build"), ap.rs_setup().NO_OWNER)
            # A repo that would not build on Vibe by itself: only an asked Vibe build has a cause
            self.readme.write_text("Lokale map: `repo`\n\nno checks line\n", encoding="utf-8")
            self.assertIsNone(ap.claude_build_cause(state, item, "build"))
            self.assertEqual(ap.claude_build_cause(state, {**item, "builder": "vibe"}, "build"), ap.rs_setup().NO_OWNER)

    def test_a_note_that_is_not_utf8_holds_only_its_own_item_until_it_is_fixed(self):
        good = self.note.read_bytes()
        self.note.write_bytes("Builder: claude: caf\u00e9\n".encode("cp1252"))
        state = {"items": {}, "pending": [], "reported": {}, "inbox": []}
        state["pending"].append({"key": self.key, "title": self.title, "repo": self.repo, "note": str(self.note), "from": "build"})
        state["pending"].append({"key": "other", "title": "Other", "repo": self.repo, "question": "why?"})
        self.addCleanup(remove_tree, ap.item_file("other", ""))
        started = []

        def start_stage(state, item, stage):
            started.append((item["key"], stage))
            return True

        with unittest.mock.patch.object(ap, "start_stage", start_stage):
            ap.start_next(state)
            ap.start_next(state)
            self.assertEqual(started, [("other", "ask")])
            self.assertEqual([p["key"] for p in state["pending"]], [self.key])
            self.assertEqual(self.kinds(state), ["NOTE"])  # told once
            self.assertIn(f"{self.note} is not UTF-8", state["inbox"][0]["text"])
            ap.save(state)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                ap.cmd_status()
            self.assertIn(f"from build, waits: {self.note} is not UTF-8", out.getvalue())
            self.note.write_bytes(good)
            ap.start_next(state)
        self.assertEqual(started[1:], [(self.key, "build")])
        self.assertEqual(state["reported"], {})

    def test_a_note_that_has_no_say_in_who_builds_holds_nothing_when_it_is_not_utf8(self):
        self.note.write_bytes("caf\u00e9\n".encode("cp1252"))
        item = {"key": "k", "title": "t", "repo": self.repo, "note": str(self.note)}
        self.assertIn(self.note.name, ap.encoding_problem(item, "build"))
        self.assertIn(self.note.name, ap.encoding_problem({**item, "builder": "vibe"}, "build"))
        self.assertIsNone(ap.encoding_problem({**item, "builder": "claude"}, "build"))  # also every failover
        for readme in ("Builder checks: exit 0\nBuilder: claude: a Claude repo\n", "no checks line\n"):
            self.readme.write_text(readme, encoding="utf-8")
            self.assertIsNone(ap.encoding_problem(item, "build"))
            self.assertEqual(ap.builder_of({"reported": {}, "inbox": []}, item, "build"), "claude")

    def test_a_work_repo_with_a_readme_that_is_not_utf8_builds_on_claude(self):
        self.readme.write_bytes("caf\u00e9\n".encode("cp1252"))
        ap.own_repo = lambda repo: False
        item = {"key": "k", "title": "t", "repo": self.repo}
        self.assertIsNone(ap.encoding_problem(item, "build"))
        self.assertEqual(ap.builder_of({}, item, "build"), "claude")
        self.assertIsNone(ap.claude_build_cause({}, item, "build"))
        self.assertIsNone(ap.builder_checks(self.repo))

    def test_a_merge_with_a_notes_readme_that_is_not_utf8_says_why_no_deploy_watch_starts(self):
        self.readme.write_bytes("## After a merge\ncaf\u00e9\n".encode("cp1252"))
        state = {"items": {}, "pending": [], "reported": {}, "inbox": []}
        item = {"key": "k", "title": "t", "repo": self.repo}
        ap.start_watch(state, item, "merge", "a" * 40, "url", ap.now_iso())
        self.assertNotIn("watch", item)
        self.assertIn("README.md is not UTF-8", state["inbox"][0]["text"])

    def test_a_utf16_readme_still_links_its_repo(self):
        folder = self.tmp / "projects" / "one"
        folder.mkdir(parents=True)
        (folder / "README.md").write_text("# One\n\nLokale map: `repo`\n", encoding="utf-16")
        links = ap.load_module("sync_rules", ap.SYNC_RULES).project_links(self.tmp / "projects")
        self.assertEqual(links, {"repo": [folder]})

    def test_a_notes_readme_that_is_not_utf8_holds_the_builds_of_its_repo_and_no_ask_or_update(self):
        self.readme.write_bytes("caf\u00e9\n".encode("cp1252"))
        item = {"key": "k", "title": "t", "repo": self.repo}
        for stage in ("build", "change"):
            for builder in ({}, {"builder": "vibe"}, {"builder": "claude"}):
                self.assertIn("README.md is not UTF-8", ap.encoding_problem({**item, **builder}, stage))
        self.assertIsNone(ap.encoding_problem(item, "ask"))
        update = {**item, "from": "change", "update": True}
        self.assertIsNone(ap.encoding_problem(update, "change"))
        self.assertIsNone(ap.claude_build_cause({}, update, "change"))  # read after its chat started: it must not raise

    def test_a_change_in_line_whose_note_is_not_utf8_does_not_fail_the_check_of_another_pr(self):
        self.note.write_bytes("caf\u00e9\n".encode("cp1252"))
        waits = {"key": self.key, "title": self.title, "repo": self.repo, "note": str(self.note), "from": "change"}
        state = {"items": {}, "pending": [waits], "reported": {}, "inbox": []}
        with unittest.mock.patch.object(ap, "pause_on", lambda state, acct: True):  # ends it after the count of the line
            self.assertFalse(ap.offer_update(state, {"key": "other", "title": "Other", "repo": self.repo, "pr": "url"},
                                             {"baseRefName": "main", "headRefName": "b"}))

    def test_a_design_whose_note_is_not_utf8_builds_by_itself_once_it_is_fixed(self):
        good = self.note.read_bytes()
        self.note.write_bytes("caf\u00e9\n".encode("cp1252"))
        state = {"items": {}, "pending": [], "reported": {}, "inbox": []}
        item = {"key": self.key, "title": self.title, "repo": self.repo, "stage": "design", "history": [],
                "chat": {"id": "c1", "stage": "design"}}
        ap.write(ap.item_file(self.key, "result.json"), json.dumps({"stage": "design", "note": str(self.note)}))
        state["items"][self.key] = item

        def status():
            ap.save(state)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                ap.cmd_status()
            base.forget(ap.STATE)
            return out.getvalue()

        item.update(buildWait=ap.now_iso(), note=str(self.note))  # changed after the design: status says why, before a hold
        self.assertIn(f"{self.note} is not UTF-8", status())
        for _ in range(2):
            ap.finish_stage(state, item)
        self.assertIn(f"{self.note} is not UTF-8", item["held"])
        self.assertIn(f"held: {self.note} is not UTF-8", status())
        self.assertEqual(self.kinds(state), ["NOTE"])  # told once
        self.assertIn("starts by itself", state["inbox"][0]["text"])
        self.assertNotIn("answer", state["inbox"][0]["text"])
        self.note.write_bytes(good)
        ap.finish_stage(state, item)
        ap.start_next(state)
        self.assertEqual((item["stage"], item["chat"].get("vibe")), ("build", True))
        self.assertNotIn("held", item)

    def test_a_failover_goes_on_when_its_note_is_not_utf8(self):
        state = {"items": {}, "pending": [], "reported": {}, "inbox": []}
        bad = "caf\u00e9\n".encode("cp1252")
        self.note.write_bytes(bad)
        item = {"key": self.key, "title": self.title, "repo": self.repo, "note": str(self.note), "stage": "build", "history": []}
        state["items"][self.key] = item
        ap.vibe_failover(state, item, "build", "setup", "no worktree")
        self.assertEqual([p["key"] for p in state["pending"]], [self.key])
        self.assertIsNone(ap.encoding_problem(state["pending"][0], "build"))  # and starts on Claude
        self.assertEqual(self.note.read_bytes(), bad)

    def test_a_flash_line_is_no_longer_read(self):
        self.readme.write_text("Lokale map: `repo`\n\nBuilder: flash\nBuilder checks: exit 0\n", encoding="utf-8")
        state = {"items": {}, "pending": [], "reported": {}, "inbox": []}
        self.assertEqual(ap.builder_of(state, {"key": "k", "title": "t", "repo": self.repo}, "build"), "vibe")
        self.readme.write_text("Builder: flash\n", encoding="utf-8")
        self.assertEqual(ap.builder_of(state, {"key": "k", "title": "t", "repo": self.repo}, "build"), "claude")

    def test_the_flag_the_item_line_from_my_answer_and_an_update_each_send_a_build_to_claude_and_a_flag_overrides(self):
        state = {"items": {}, "pending": [], "reported": {}, "inbox": []}
        self.assertEqual(ap.builder_of(state, {"key": "k", "title": "t", "repo": self.repo, "builder": "claude"}, "build"), "claude")
        self.note.write_text("# N\n\nBuilder: claude: a data migration\n", encoding="utf-8")
        self.assertEqual(ap.builder_of(state, {"key": "k", "title": "t", "repo": self.repo, "note": str(self.note)}, "build"), "claude")
        self.assertEqual(ap.builder_of(state, {"key": "k", "title": "t", "repo": self.repo, "note": str(self.note), "builder": "vibe"},
                                       "build"), "vibe")
        update = {"key": "k", "title": "t", "repo": self.repo, "update": True, "from": "change"}
        self.assertEqual(ap.builder_of(state, update, "change"), "claude")
        self.assertEqual(ap.builder_of(state, {**update, "builder": "vibe"}, "change"), "claude")  # a `--builder vibe` item too
        self.assertEqual(ap.builder_of(state, {"key": "k", "title": "t", "repo": self.repo}, "design"), "claude")

    def test_a_repo_with_no_checks_line_stays_on_claude_and_says_so_once(self):
        self.readme.write_text("Lokale map: `repo`\n", encoding="utf-8")
        state = {"items": {}, "pending": [], "reported": {}, "inbox": []}
        item = {"key": "k", "title": "t", "repo": self.repo}
        self.assertEqual(ap.builder_of(state, item, "build"), "claude")
        self.assertEqual(ap.builder_of(state, item, "build"), "claude")
        self.assertEqual(self.kinds(state), ["NOTE"])
        self.assertIn("Builder checks", state["inbox"][0]["text"])
        self.assertIn("next design", state["inbox"][0]["text"])

    def test_a_build_that_starts_on_claude_in_a_vibe_repo_logs_its_sonnet_build_line_with_the_cause(self):
        state = {"items": {}, "pending": [], "reported": {}, "inbox": [], "vibe": {}}
        base_item = {"key": "k", "title": "t", "repo": self.repo, "note": str(self.note)}
        os.makedirs(os.path.dirname(ap.item_file("k", "item.json")), exist_ok=True)
        failover = {"kind": "limit", "phase": "build", "why": "x", "branch": "", "worktree": ""}
        paused = {"vibe": {self.repo: {"paused": "2026-12-20T07:00:00Z"}}}
        cases = [({**base_item, "builder": "claude"}, {}, "add --builder claude"),
                 ({**base_item, "builder": "claude", "builderWhy": "an earlier Vibe failover (crash, at fix)"}, {},
                  "the build runs on Claude, not Vibe: an earlier Vibe failover (crash, at fix)"),
                 ({**base_item, "builder": "claude", "failover": failover}, {}, "Vibe failed over (limit, at build)"),
                 (base_item, {}, "design stage or the `/rs:autopilot` chat"),
                 (base_item, paused, "paused")]
        self.note.write_text("# N\n\nBuilder: claude: a data migration\n", encoding="utf-8")
        for item, extra, text in cases:
            state["inbox"].clear()
            state["reported"].clear()
            state.update({"vibe": {}, **extra})
            logged = base.MEMORY.read(ap.LOG) or ""
            with unittest.mock.patch.object(ap, "claude_bg", return_value={"id": "c1"}):
                self.assertTrue(ap.start_stage(state, dict(item), "build"))
            self.assertEqual(self.kinds(state), [], text)
            line = (base.MEMORY.read(ap.LOG) or "")[len(logged):]
            self.assertIn(f"REPORT SONNET BUILD {ap.label(base_item)}: the build runs on Claude, not Vibe: ", line)
            self.assertIn(text, line)
        state["inbox"].clear()
        state["vibe"] = {}
        update = {**base_item, "update": True, "from": "change", "builder": "claude"}  # an update carries `builder` from its entry
        for item, stage in ((base_item, "design"), (update, "change")):  # not a Vibe stage, an update
            self.assertIsNone(ap.claude_build_cause(state, item, stage))
        self.readme.write_text("Lokale map: `repo`\n", encoding="utf-8")
        self.assertIsNone(ap.claude_build_cause(state, {**base_item, "builder": "claude"}, "build"), "no checks line: its own NOTE")
        self.readme.write_text("Lokale map: `repo`\n\nBuilder: claude: mainly Claude\nBuilder checks: exit 0\n", encoding="utf-8")
        self.assertIsNone(ap.claude_build_cause(state, {**base_item, "builder": "claude"}, "build"), "the repo's own line is no warning")
        self.assertIn("failed over", ap.claude_build_cause(state, {**base_item, "builder": "claude", "failover": failover}, "build"))
        self.readme.write_text("Lokale map: `repo`\n\nBuilder checks: exit 0\n", encoding="utf-8")
        self.assertIsNone(ap.claude_build_cause(state, {**base_item, "builder": "vibe"}, "build"), "a Vibe build is no warning")

    def test_a_paused_repo_builds_on_claude_unless_the_flag_says_vibe(self):
        state = {"items": {}, "pending": [], "reported": {}, "inbox": [], "vibe": {self.repo: {"failovers": 3, "paused": "2026-12-20T07:00:00Z"}}}
        item = {"key": "k", "title": "t", "repo": self.repo}
        self.assertEqual(ap.builder_of(state, item, "build"), "claude")
        self.assertEqual(ap.builder_of(state, {**item, "builder": "vibe"}, "build"), "vibe")

    def test_a_run_with_no_note_may_write_in_the_item_folder_and_a_projects_notes_folder_only(self):
        item = {"key": "k1", "title": "t", "repo": self.repo}
        self.assertEqual(ap.vibe_write_folders(item), [os.path.dirname(ap.item_file("k1", "x"))])  # the README is outside projects/
        ap.notes_readme = lambda repo: os.path.join(ap.NOTES, "repo", "README.md")
        self.assertEqual(ap.vibe_write_folders(item), [os.path.dirname(ap.item_file("k1", "x")), os.path.join(ap.NOTES, "repo")])

    def test_a_run_may_write_in_the_folder_of_its_note_in_projects(self):
        ap.notes_readme = lambda repo: os.path.join(ap.NOTES, "repo", "README.md")
        item = {"key": "k1", "title": "t", "repo": self.repo}
        own = [os.path.dirname(ap.item_file("k1", "x")), os.path.join(ap.NOTES, "repo")]
        other = os.path.join(ap.NOTES, "other")
        self.assertEqual(ap.vibe_write_folders({**item, "note": os.path.join(other, "n.md")}), [*own, other])
        for note in (os.path.join(ap.NOTES, "repo", "n.md"),  # the repo's own notes folder, also written with `/`
                     os.path.join(ap.NOTES, "repo", "n.md").replace("\\", "/"),
                     os.path.join(self.repo, "notes", "n.md"),  # a repo's note is part of the branch: the worktree has it
                     os.path.join(ap.NOTES, "n.md"),  # its folder would open every project's notes
                     os.path.join(ap.NOTES, "..", "elsewhere", "n.md"), "", None):
            with self.subTest(note=note):
                self.assertEqual(ap.vibe_write_folders({**item, "note": note}), own)

    def test_a_started_run_gets_the_folder_of_its_note(self):
        folder = Path(ap.NOTES) / f"{self.key}-project"
        folder.mkdir()
        self.addCleanup(remove_tree, folder)
        note = folder / "n.md"
        note.write_bytes(self.note.read_bytes())
        self.plan(self.build_step())
        self.start(note=str(note))
        allowed = json.loads(self.log.read_text(encoding="utf-8").splitlines()[0])["allow"].split(os.pathsep)
        self.assertIn(str(folder.resolve()), allowed)

    def test_a_work_repo_never_builds_on_vibe_by_its_own_readme(self):
        ap.own_repo = lambda repo: False
        state = {"items": {}, "pending": [], "reported": {}, "inbox": []}
        self.assertEqual(ap.builder_of(state, {"key": "k", "title": "t", "repo": self.repo}, "build"), "claude")

    # --- the happy path: R25, R26, R28, R31 ---

    def test_a_build_takes_over_the_pr_that_an_earlier_try_opened(self):
        self.create_error = 'a pull request for branch "x" into branch "main" already exists:\nhttps://github.com/o/r/pull/7'
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": CLEAN})
        self.report(FINDING)
        state = self.start()
        item = self.drive(state)
        self.assertEqual(item["stage"], "ready", state["inbox"])
        self.assertEqual(item["vibe"]["pr"], "https://github.com/o/r/pull/7")
        edits = [a for a in self.gh if a[1:4] == ["api", "-X", "PATCH"]]  # the text is made current
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0][4], "repos/o/r/pulls/7")
        self.assertTrue(f"title={self.title}" in edits[0] and edits[0][-1].endswith("pr-body.md"), edits[0])
        self.assertIn("took over the draft PR", base.MEMORY.read(ap.LOG))

    def test_a_failed_text_edit_of_a_taken_over_pr_is_tried_again(self):
        self.create_error = 'a pull request for branch "x" into branch "main" already exists:\nhttps://github.com/o/r/pull/7'
        self.edit_fails = 1
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": CLEAN})
        self.report(FINDING)
        state = self.start()
        item = self.drive(state)
        self.assertEqual(item["stage"], "ready", state["inbox"])
        self.assertEqual(len([a for a in self.gh if a[1:4] == ["api", "-X", "PATCH"]]), 2)  # the failed one and the retry
        self.assertEqual(item["vibe"]["pr"], "https://github.com/o/r/pull/7")

    def test_a_build_goes_through_review_rounds_and_ends_published_with_the_result_the_merge_rule_reads(self):
        self.plan(self.build_step(),                                              # the build
                  {"sh": step("commit", "b.txt")},                                # fix 1
                  {"final": CLEAN})                                               # review round 2: nothing
        self.report(FINDING)                                                      # round 1, Claude Opus: one finding
        state = self.start()
        item = self.drive(state)
        self.assertEqual(item["stage"], "ready", state["inbox"])
        res = json.loads(Path(ap.item_file(self.key, "result.json")).read_text())
        head = git(Path(item["vibe"]["worktree"]), "rev-parse", "HEAD")
        self.assertEqual((res["stage"], res["published"], res["reviewClean"], res["reviewFindings"], res["draftBecause"]),
                         ("build", True, head, 1, ""))
        self.assertEqual(res["watchOut"], ["Check X"])
        self.assertEqual(res["afterMerge"], ["run Y"])
        self.assertEqual(res["pr"], "https://github.com/o/r/pull/7")
        self.assertEqual(git(self.clone, "rev-parse", f"origin/{res['branch']}"), head, "the loop pushed the branch")
        calls = [" ".join(a[1:3]) for a in self.gh]
        self.assertEqual(calls, ["pr create", "pr ready"])
        self.assertIn("--draft", self.gh[0])

    def refuse_screens(self, *answers):
        """The screen check gives these answers in turn, then passes."""
        left = list(answers)
        p = unittest.mock.patch.object(ap, "screens_refusal", lambda *a: left.pop(0) if left else "")
        p.start()
        self.addCleanup(p.stop)

    def test_a_screen_refusal_before_round_1_gives_vibe_one_more_run_and_then_holds(self):
        self.refuse_screens("no pictures")
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")})
        self.report(CLEAN)
        item = self.drive(self.start())
        self.assertEqual(item["stage"], "ready")
        prompts = [json.loads(line)["argv"] for line in self.log.read_text().splitlines()]
        self.assertEqual(len(prompts), 2, "the build and the one screens run")
        self.fresh()
        self.refuse_screens("no pictures", "no pictures")
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")})
        state = self.start()
        item = self.drive(state)
        self.assertEqual(item["held"], "no pictures")
        self.assertNotIn("pr ready", [" ".join(a[1:3]) for a in self.gh])

    def test_a_screen_refusal_before_publishing_gives_vibe_one_more_run_and_then_holds(self):
        self.refuse_screens("", "stale pictures")
        self.plan(self.build_step(), {"final": "made the pictures"})
        self.report(CLEAN)
        item = self.drive(self.start())
        self.assertEqual(item["stage"], "ready")
        self.assertEqual([" ".join(a[1:3]) for a in self.gh], ["pr create", "pr ready"])
        self.fresh()
        self.refuse_screens("", "stale pictures", "stale pictures")
        self.plan(self.build_step(), {"final": "made nothing"})
        self.report(CLEAN)
        state = self.start()
        item = self.drive(state)
        self.assertEqual(item["held"], "stale pictures")
        self.assertNotIn("pr ready", [" ".join(a[1:3]) for a in self.gh])

    def test_a_screens_run_that_cannot_start_is_tried_again(self):
        self.refuse_screens("no pictures", "no pictures")
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")})
        self.report(CLEAN)
        state, real, failed = self.start(), ap.vibe_next, []

        def fail_once(*a):
            if not failed:
                failed.append(a)
                raise OSError("cannot start")
            return real(*a)

        with unittest.mock.patch.object(ap, "vibe_next", fail_once):
            item = self.drive(state)
        self.assertEqual(item["stage"], "ready", state["inbox"])
        self.assertEqual(len(self.log.read_text().splitlines()), 2, "the build and the one screens run")

    def test_a_vibe_check_without_a_good_run_gives_vibe_one_more_run_and_then_holds_until_it_is_left_out(self):
        path = ap.vibe_checks().path(ap.HOME, self.key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        ap.save_json(path, {"runs": [{"name": "live", "refused": "the week is used up"}]})
        self.addCleanup(ap.forget_checks, self.key)
        self.plan(self.build_step(), {"final": "cannot run it"}, {"final": "left it out"})
        self.report(CLEAN)
        state = self.start()
        item = self.drive(state)
        self.assertIn("no good run of the Vibe check `live`", item["held"])
        self.assertNotIn("pr ready", [" ".join(a[1:3]) for a in self.gh])
        data = ap.vibe_checks().load(ap.HOME, self.key)
        data["runs"].append({"name": "live", "skip": True})
        ap.save_json(path, data)
        item.pop("held")
        self.assertTrue(ap.vibe_resume(state, item, "leave it out"))
        item = self.drive(state)
        self.assertEqual(item["stage"], "ready", state["inbox"])
        self.assertIn("pr ready", [" ".join(a[1:3]) for a in self.gh])

    def test_a_vibe_check_after_a_review_that_ended_on_its_last_fix_starts_no_new_review(self):
        path = ap.vibe_checks().path(ap.HOME, self.key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        ap.save_json(path, {"runs": [{"name": "live", "refused": "the week is used up"}]})
        self.addCleanup(ap.forget_checks, self.key)
        second ="# Review of feature at abc\n## Findings\n" + self.finding("\U0001f535")
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": second}, {"sh": step("commit", "c.txt")},
                  {"final": "cannot run it"})
        self.report(FINDING)
        item = self.drive(self.start())
        self.assertIn("no good run of the Vibe check `live`", item.get("held") or "")
        self.assertEqual(item["vibe"]["round"], 2)

    def test_an_answer_to_a_hold_before_publishing_gives_vibe_one_more_run_with_it(self):
        self.refuse_screens("", "stale pictures", "stale pictures")
        self.plan(self.build_step(), {"final": "made nothing"}, {"final": "made the pictures"})
        self.report(CLEAN)
        state = self.start()
        item = self.drive(state)
        self.assertEqual(item["held"], "stale pictures")
        item.pop("held")
        item["vibe"]["phase"] = "checks"  # as when the publish came after a checks run
        self.assertTrue(ap.vibe_resume(state, item, "the phone is unlocked now"))
        self.assertEqual(item["vibe"]["phase"], "fix1")
        item = self.drive(state)
        self.assertEqual(item["stage"], "ready", state["inbox"])
        self.assertEqual([p.read_text() for p in Path(ap.vibe_dir(item)).glob("answers-*.md")], ["the phone is unlocked now"])

    def test_an_answer_to_a_hold_before_round_1_gives_vibe_one_more_build_run_with_it(self):
        self.refuse_screens("no pictures", "no pictures")
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"sh": step("commit", "c.txt")})
        self.report(CLEAN)
        state = self.start()
        item = self.drive(state)
        self.assertEqual(item["held"], "no pictures")
        item.pop("held")
        self.assertTrue(ap.vibe_resume(state, item, "the pictures are in images/ now"))
        self.assertEqual(item["vibe"]["phase"], "build")
        item = self.drive(state)
        self.assertEqual(item["stage"], "ready", state["inbox"])
        self.assertEqual([p.read_text() for p in Path(ap.vibe_dir(item)).glob("answers-*.md")], ["the pictures are in images/ now"])

    def test_vibe_runs_get_no_api_key_the_builder_marker_and_thinking_levels_per_step(self):
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": CLEAN})
        self.report(FINDING)
        self.drive(self.start())
        runs = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual(len(runs), 3)
        for r in runs:
            self.assertFalse(r["key"])
            self.assertEqual(r["builder"], "1")
            self.assertTrue(Path(r["cwd"]).as_posix().endswith(f"( local )/worktrees/repo/{ap.slug(self.title, 40)}"), r["cwd"])
        thinking = [r["argv"][r["argv"].index("--thinking") + 1] for r in runs]
        self.assertEqual(thinking, ["high", "high", "max"])  # build, fix, review round 2
        self.assertIn("--readonly", self.spawned[-2]["args"])  # the last step is the loop's own checks
        self.assertNotIn("--readonly", self.spawned[0]["args"])
        self.assertIn("--checks", self.spawned[0]["args"])

    def test_round_1_is_a_claude_opus_review_with_the_reviewer_agent_that_only_reports(self):
        self.plan(self.build_step())
        self.report(CLEAN)
        item = self.drive(self.start())
        claude = next(s for s in self.spawned if s["args"][0] == "claude")
        a = claude["args"]
        self.assertEqual(claude["env"]["CLAUDE_CODE_PROMPT_CACHE_TTL"], "5m")
        # a background command that ends after the report would replace it in the run's result
        self.assertEqual(claude["env"]["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"], "1")
        for pair in (("--agent", "rs-reviewer"), ("--model", "opus"), ("--effort", "high"), ("--output-format", "json")):
            self.assertEqual(a[a.index(pair[0]) + 1], pair[1])
        self.assertIn("-p", a)
        self.assertIn("Round 1 of 3", a[1])
        self.assertIn("change no file", a[1])
        self.assertEqual(item["stage"], "ready")

    def test_a_stage_keeps_the_vibe_it_started_with_also_after_an_update(self):
        first = os.environ["VIBE_BIN"]
        self.note.write_text("# Note\n\n## Progress\n- started\n", encoding="utf-8")  # round 1 on Vibe
        self.plan(self.build_step(), {"final": CLEAN})
        state = self.start()
        os.environ["VIBE_BIN"] = first + ".newer"  # a newer version is in use from now; patch.dict restores it
        ap.vibe_check(state, state["items"][self.key], False)
        launched = [s["env"]["VIBE_BIN"] for s in self.spawned if "run" in s["args"]]
        self.assertEqual(launched, [first, first])

    def test_round_1_runs_on_vibe_with_thinking_max_when_the_note_has_no_opus_mark(self):
        self.note.write_text("# Note\n\n## Progress\n- started\n", encoding="utf-8")
        self.plan(self.build_step(), {"final": CLEAN})
        item = self.drive(self.start())
        self.assertEqual([s["args"][0] == "claude" for s in self.spawned].count(True), 0, "no Claude chat")
        self.assertEqual(len(self.log.read_text().splitlines()), 2)  # the build and the Vibe review of round 1
        self.assertEqual((item["stage"], item["vibe"]["round"]), ("ready", 1))
        thinking = [a[a.index("--thinking") + 1] for a in (s["args"] for s in self.spawned) if "--thinking" in a]
        self.assertEqual(thinking[-1], "max")

    def test_round_1_is_a_claude_review_only_with_the_opus_mark(self):
        item = {"key": "k", "title": "t", "repo": self.repo, "note": str(self.note)}  # the note holds the mark
        self.assertFalse(ap.review1_on_vibe(item))
        self.note.write_text("# Note\n", encoding="utf-8")
        self.assertTrue(ap.review1_on_vibe(item))

    def test_a_clean_round_1_finishes_without_a_fix_run(self):
        self.plan(self.build_step())
        self.report(CLEAN)
        item = self.drive(self.start())
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        self.assertEqual(json.loads(Path(ap.item_file(self.key, "result.json")).read_text())["reviewFindings"], 0)
        self.assertEqual(item["stage"], "ready")

    def test_a_round_with_only_seen_nearby_lines_adds_them_and_publishes_without_a_fix_run(self):
        self.seen.write_text("- old line · `x.txt:9` stale comment", encoding="utf-8")
        self.plan(self.build_step())
        self.report(SEEN)
        item = self.drive(self.start())
        self.assertEqual(item["stage"], "ready")
        self.assertEqual(len(self.log.read_text().splitlines()), 1, "only the build ran on Vibe")
        lines = self.seen.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2, "the line the file held already is not added again")
        self.assertTrue(lines[1].endswith("`old.txt:2` · Old code. · small"), lines[1])
        self.assertIn("review round 1 found nothing to fix", self.note.read_text(encoding="utf-8"))

    def test_a_seen_nearby_file_that_is_not_utf8_holds_no_review(self):
        old = "- caf\u00e9 \u00b7 `x.txt:9` stale comment\n".encode("cp1252")
        self.seen.write_bytes(old)
        self.plan(self.build_step())
        self.report(SEEN)
        item = self.drive(self.start())
        self.assertEqual(item["stage"], "ready")
        new = self.seen.read_bytes()
        self.assertTrue(new.startswith(old), "the lines of others stay as they are")
        self.assertEqual(new.count(b"stale comment"), 1, "the line the file held already is not added again")
        self.assertIn("`old.txt:2`".encode(), new)

    def test_only_the_last_fix_runs_the_full_checks_and_a_clean_round_after_a_fix_runs_them_once(self):
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": CLEAN})
        self.report(FINDING)
        item = self.drive(self.start())
        fix, checks = self.spawned[2]["args"], self.spawned[-1]["args"]
        self.assertNotIn("--checks", fix)
        prompt = Path(fix[fix.index("--prompt-file") + 1]).read_text(encoding="utf-8")
        self.assertIn("only the tests of the code your fixes touch", prompt)
        self.assertEqual(checks[3], "checks")
        self.assertEqual([s["args"][3] for s in self.spawned if s["args"][0] != "claude"].count("checks"), 1)
        self.assertEqual(item["stage"], "ready")

    def failing_checks_after_the_review(self, checks):
        """The checks pass for the build and fail once fix 1 committed b.txt; the last fix run commits c.txt."""
        self.readme.write_text(f"Builder checks: {checks}\n", encoding="utf-8")
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": CLEAN}, {"sh": step("commit", "c.txt")})
        self.report(FINDING)
        item = self.drive(self.start())
        args = self.spawned[-1]["args"]
        self.assertIn("--checks", args)
        self.assertIn("the repo's checks fail", Path(args[args.index("--prompt-file") + 1]).read_text(encoding="utf-8"))
        return item

    def test_checks_that_fail_after_the_last_round_go_to_one_fix_run(self):
        item = self.failing_checks_after_the_review("git cat-file -e HEAD:c.txt || git diff --quiet origin/main HEAD -- b.txt")
        self.assertEqual(item["stage"], "ready", item.get("reason"))

    def test_checks_that_still_fail_after_that_fix_run_stop_the_stage(self):
        item = self.failing_checks_after_the_review("git diff --quiet origin/main HEAD -- b.txt")
        self.assertEqual(item["stage"], "stopped")
        self.assertIn("checks fail", item["reason"])

    def test_a_build_with_no_commit_holds_and_says_why(self):
        self.plan({"sh": step("result", self.dir)})
        item = self.drive(self.start())
        self.assertIn("made no commit", item["held"])
        self.assertEqual(self.gh, [], "nothing pushed, no PR")

    @unittest.skipIf(os.name == "nt", "ensure-dotnet runs only on Linux")
    def test_a_post_vibe_install_failure_retries_only_checks_and_processes_the_saved_commit(self):
        installer = self.tmp / "ensure-dotnet"
        installer.write_text("""#!/bin/bash
        count=$(cat "$COUNT" 2>/dev/null || echo 0)
        count=$((count + 1)); echo "$count" >"$COUNT"
        echo "ensure $count $(git -C "$1" rev-parse HEAD)" >>"$ORDER"
        if [ "$count" -eq 2 ]; then echo boom >&2; exit 1; fi
        """, encoding="utf-8")
        installer.chmod(0o755)
        count, order = self.tmp / "count.txt", self.tmp / "order.txt"
        self.plan(self.build_step())
        self.report(CLEAN)
        with unittest.mock.patch.object(ap, "vibe_dotnet_args", lambda item: ["--ensure-dotnet", str(installer)]), \
                unittest.mock.patch.dict(os.environ, {"COUNT": str(count), "ORDER": str(order)}):
            state = self.start()
            item = self.drive(state)
            self.assertIn("the SDK its global.json pins could not be installed", item["held"])
            build_run = item["vibe"]["run"]
            copies = Path(build_run)
            self.assertTrue((copies / "session").is_dir(), "the failed installer kept the output copies")
            (copies / "subagents").mkdir()
            head = git(item["vibe"]["worktree"], "rev-parse", "HEAD")
            self.assertEqual(git(item["vibe"]["worktree"], "log", "-1", "--format=%s"), "add a.txt")
            self.assertEqual(len(self.log.read_text().splitlines()), 1, "the build ran once")
            item.pop("held")
            self.assertTrue(ap.vibe_resume(state, item, "retry"))
            item = self.drive(state)
        self.assertEqual(item["stage"], "ready", item.get("reason") or item.get("held"))
        self.assertEqual(len(self.log.read_text().splitlines()), 1, "the retry started no second Vibe session")
        self.assertEqual(count.read_text(encoding="utf-8").strip(), "3")
        lines = order.read_text(encoding="utf-8").splitlines()
        self.assertEqual([line.split()[1] for line in lines], ["1", "2", "3"])
        self.assertEqual([line.split()[2] for line in lines[1:]], [head, head], "the retry added no commit")
        self.assertNotEqual(lines[0].split()[2], head, "the first installer ran before Vibe committed")
        self.assertEqual(self.spawned[1]["args"][3], "checks")
        saved = json.loads(Path(build_run, "exit.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["kind"], saved["exit"], saved["checks"]["ok"]), ("ok", 0, True))
        self.assertTrue(Path(build_run, "final.md").is_file())
        self.assertFalse((copies / "session").exists())
        self.assertFalse((copies / "subagents").exists())

    def test_a_fix_run_that_writes_its_own_watch_out_keeps_the_builds_before_the_merge_step(self):
        fix = {"sh": step("commit", "b.txt") + " && " + step("watch", self.dir, "new one")}
        self.plan(self.build_step(hold=1), fix, {"final": CLEAN})
        self.report(FINDING)
        item = self.drive(self.start())
        self.assertEqual(item["vibe"]["claims"]["watchOut"], ["Before the merge: set X", "new one"])

    def test_a_step_of_yours_leaves_the_pr_a_draft(self):
        self.fake.prs["https://github.com/o/r/pull/7"]["isDraft"] = True  # as the loop opened it
        self.plan(self.build_step(hold=1), {"final": CLEAN})
        self.report(CLEAN)
        item = self.drive(self.start())
        res = json.loads(ap.read(ap.item_file(self.key, "result.json")))
        self.assertEqual((item["stage"], res["published"], res["heldDraft"]), ("ready", False, True))
        self.assertEqual([a for a in self.gh if a[1:3] == ["pr", "ready"]], [])

    def test_a_fix_run_with_no_commit_runs_once_more_then_holds_and_an_answer_goes_on(self):
        self.plan(self.build_step(), {}, {}, {})
        self.report(FINDING)
        state = self.start()
        item = self.drive(state)
        self.assertIn("committed nothing twice", item["held"])
        again = self.spawned[3]["args"]
        self.assertIn("ended with no commit", Path(again[again.index("--prompt-file") + 1]).read_text(encoding="utf-8"))
        self.assertEqual([a[1:3] for a in self.gh if a[1:3] == ["pr", "ready"]], [], "not published")
        item.pop("held")
        self.assertTrue(ap.vibe_resume(state, item, "- drop it"))
        self.assertEqual(self.drive(state)["stage"], "ready")
        self.assertEqual(item["vibe"]["round"], 1, "the answer settles the finding: no round on an empty diff")

    def test_a_dropped_comment_finding_needs_no_commit_and_holds_nothing(self):
        self.plan(self.build_step(), {})
        self.report("# Review of feature at abc\n## Findings\n### 1. 🔵 · Comments and docs · `a.txt:1` · introduced: yes\nLong.\n")
        item = self.drive(self.start())
        self.assertEqual((item["stage"], item.get("held"), item["vibe"]["round"]), ("ready", None, 1))

    def test_a_fix_run_whose_finding_lives_outside_the_repo_goes_on_without_a_commit(self):
        """A screens reason in the item's screens.json is fixed outside the repo: the run commits nothing and holds nothing."""
        self.plan(self.build_step(), {}, {})
        screens = str(Path(self.dir) / "screens.json").replace("\\", "/")
        self.report(f"# Review of feature at abc\n## Findings\n### 1. 🟡 · Screens · `{screens}:1` · introduced: yes\nThe reason is not true → correct it.\n")
        item = self.drive(self.start())
        self.assertEqual((item["stage"], item.get("held"), item["vibe"]["round"]), ("ready", None, 1))
        self.assertFalse(item["vibe"]["fixChecks"])  # the run commits nothing, so it runs no checks of its own

    def test_a_code_finding_at_an_absolute_path_inside_the_worktree_still_holds_without_a_commit(self):
        """An absolute path inside the worktree is a code finding: a run that commits nothing still holds."""
        self.plan(self.build_step(), {}, {})
        state = self.start()
        tree = state["items"][self.key]["vibe"]["worktree"].replace("\\", "/")
        self.report(f"# Review of feature at abc\n## Findings\n### 1. 🔴 · Reliability · `{tree}/a.txt:1` · introduced: yes\nIt can fail → catch it.\n")
        item = self.drive(state)
        self.assertIn("committed nothing twice", item["held"])

    PR_BODY = "# Review of feature at abc\n## Findings\n### 1. 🟡 · PR text · `pr-body.md:23` · introduced: yes\nWrong word.\n"

    def published_after_one_fix_run(self, item, round_number, runs):
        res = json.loads(Path(ap.item_file(self.key, "result.json")).read_text())
        self.assertEqual((item["stage"], item.get("held"), item["vibe"]["round"], res["published"]),
                         ("ready", None, round_number, True))
        self.assertEqual(len(self.log.read_text().splitlines()), runs)

    def test_a_pr_text_finding_at_pr_body_in_round_1_needs_no_commit_and_holds_nothing(self):
        self.plan(self.build_step(), {})
        self.report(self.PR_BODY)
        self.published_after_one_fix_run(self.drive(self.start()), 1, 2)  # build, fix1

    def test_a_pr_text_finding_at_pr_body_in_a_later_round_needs_no_commit_and_holds_nothing(self):
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": self.PR_BODY}, {})
        self.report(FINDING)
        self.published_after_one_fix_run(self.drive(self.start()), 2, 4)  # build, fix1, review2, fix2

    def test_checks_that_end_with_no_result_run_once_more_then_hold_and_an_answer_tries_again(self):
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": CLEAN})
        self.report(FINDING)
        real, lost = ap.spawn_detached, [True, True]
        ap.spawn_detached = lambda args, log_file, **k: (
            ("0:0", False) if "checks" in args[3:4] and lost and lost.pop() else real(args, log_file, **k))
        state = self.start()
        item = self.drive(state)
        self.assertIn("no result", item["held"])
        item.pop("held")
        self.assertTrue(ap.vibe_resume(state, item, "again"))
        self.assertEqual(self.drive(state)["stage"], "ready")

    def test_a_failed_text_edit_of_a_change_is_tried_again(self):
        url = "https://github.com/o/r/pull/7"
        self.plan(self.build_step())
        self.report(CLEAN)
        state = self.start()
        item = state["items"][self.key]
        item["pr"], self.edit_fails = url, 1  # the PR was there before the run wrote its text
        item = self.drive(state)
        self.assertEqual(item["stage"], "ready", state["inbox"])
        self.assertEqual([a[1:3] for a in self.gh], [["api", "-X"], ["api", "-X"], ["pr", "ready"]])

    def test_a_change_sets_the_pr_text_only_when_the_run_changed_it(self):
        url = "https://github.com/o/r/pull/7"
        item = {"key": self.key, "vibe": {"pr": url, "bodyHash": None}}
        ap.write(ap.item_file(self.key, "pr-body.md"), "Old text.")
        item["vibe"]["bodyHash"] = ap.text_hash(ap.item_file(self.key, "pr-body.md"))
        ap.push_body(item)
        self.assertEqual(self.gh, [])
        ap.write(ap.item_file(self.key, "pr-body.md"), "New text.")
        ap.push_body(item)
        self.assertEqual(self.gh, [["gh", "api", "-X", "PATCH", "repos/o/r/pulls/7", "-F",
                                    f"body=@{ap.item_file(self.key, 'pr-body.md')}"]])

    def test_the_reviewer_gets_the_pr_text_as_a_file_and_a_vibe_review_is_told_not_to_run_gh(self):
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": CLEAN})
        self.report(FINDING)
        self.drive(self.start())
        claude = next(s for s in self.spawned if s["args"][0] == "claude")["args"][1]
        vibe = next(s["args"] for s in self.spawned if "--readonly" in s["args"])
        brief = Path(vibe[vibe.index("--prompt-file") + 1]).read_text(encoding="utf-8")
        self.assertIn("/pr-body.md`: review it as the PR text", claude)  # round 1
        self.assertIn("The PR's text is not part of this round", brief)  # round 2
        self.assertNotIn("pr-body.md", brief)
        for text in (claude, brief):
            self.assertIn("end each Seen nearby item with ` · small` or ` · major`", text)
        for text in ("Do not run `gh`", "Do not run the full build or all tests", "do not open those files, unless this branch", "## Few calls"):
            self.assertIn(text, brief)
            self.assertNotIn(text, claude)

    def test_the_review_brief_names_the_note_with_forward_slashes(self):
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": CLEAN})
        self.report(FINDING)
        self.drive(self.start())
        briefs = [Path(s["args"][s["args"].index("--prompt-file") + 1]).read_text(encoding="utf-8")
                  for s in self.spawned if "--readonly" in s["args"] and "--prompt-file" in s["args"]]
        brief = next(b for b in briefs if "Round 2 of" in b)
        self.assertIn(str(self.note).replace("\\", "/"), brief)
        if "\\" in str(self.note):  # on Windows the note path has backslashes: none may reach the brief
            self.assertNotIn(str(self.note), brief)
            self.assertNotIn("\\", brief)

    def test_build_and_fix_runs_are_told_to_keep_their_calls_few(self):
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": CLEAN})
        self.report(FINDING)
        self.drive(self.start())
        runs = [s["args"] for s in self.spawned if "--prompt-file" in s["args"] and "--readonly" not in s["args"]]
        self.assertGreaterEqual(len(runs), 2)
        for args in runs:
            self.assertIn("## Few calls", Path(args[args.index("--prompt-file") + 1]).read_text(encoding="utf-8"))

    def test_findings_get_a_fresh_fix_run_with_a_handover_and_seen_nearby_lines_go_to_the_projects_file(self):
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": CLEAN})
        self.report(SEEN.replace("## Findings\n", "## Findings\n### 2. 🟡 · Comments and PR text · `PR text` · introduced: yes\nWrong word.\n"))
        self.drive(self.start())
        fix = Path(self.spawned[2]["args"][self.spawned[2]["args"].index("--prompt-file") + 1]).read_text(encoding="utf-8")
        self.assertIn("No code finding to fix.", fix)
        self.assertIn(str(self.seen).replace("\\", "/"), fix)
        self.assertIn("old.txt", fix)
        self.assertIn("x.txt:9", fix)
        self.assertIn("Progress and Decisions", fix)
        session = lambda i: self.spawned[i]["args"][self.spawned[i]["args"].index("--session-id") + 1]
        self.assertNotEqual(session(0), session(2), "a fix run is a fresh session")

    def fix_prompt_of(self, report):
        """The fix prompt of a report, parsed as the loop parses it, for an item whose worktree is the test clone."""
        v = {"worktree": str(self.clone), "branch": "held-fix", "base": "main", "round": 2}
        item = {"key": self.key, "title": self.title, "repo": self.repo, "note": str(self.note), "vibe": v}
        return ap.fix_prompt(item, v, ap.load_module("vibe_run", ap.VIBE_RUN).findings(report))

    def test_a_fix_prompt_whose_findings_all_live_outside_the_repo_drops_the_commit_order(self):
        """No in-repo finding: the run commits nothing, so neither the FIX template nor the shared rules order a commit
        (an empty commit would launch a review round over an empty diff). The rest of the rules stays."""
        outside = str(Path(self.dir) / "screens.json").replace("\\", "/")
        report = (f"# Review of feature at abc\n## Findings\n"
                  f"### 1. 🟡 · Screens · `{outside}:1` · introduced: yes\nThe reason is not true → correct it.\n"
                  "### 2. 🟡 · PR text · `pr-body.md:23` · introduced: yes\nWrong word.\n")
        prompt = self.fix_prompt_of(report)
        self.assertIn("No code finding to fix.", prompt)
        self.assertIn("Findings outside the repo:", prompt)
        self.assertIn("PR text findings:", prompt)
        self.assertNotIn("commit each fix", prompt)
        self.assertNotIn("Commit there with", prompt)
        self.assertIn("Never push", prompt)

    def test_fix_prompt_splits_code_outside_and_pr_text_findings_under_their_own_headers(self):
        """One finding of each kind: each lands under its own header, and the outside one is not under 'Findings to fix:'."""
        outside = str(Path(self.dir) / "screens.json").replace("\\", "/")
        report = ("# Review of feature at abc\n## Findings\n"
                  "### 1. 🔴 · Reliability · `a.txt:1` · introduced: yes\nIt can fail → catch it.\n"
                  f"### 2. 🟡 · Screens · `{outside}:1` · introduced: yes\nThe reason is not true → correct it.\n"
                  "### 3. 🟡 · PR text · `pr-body.md:23` · introduced: yes\nWrong word.\n")
        prompt = self.fix_prompt_of(report)
        code = prompt.split("Findings to fix:\n", 1)[1].split("\n\n", 1)[0]
        self.assertIn("`a.txt`", code)
        self.assertNotIn("screens.json", code)
        self.assertNotIn("pr-body.md", code)
        outside_block = prompt.split("Findings outside the repo:", 1)[1].split("\n\n", 1)[0]
        self.assertIn("screens.json", outside_block)
        self.assertNotIn("a.txt", outside_block)
        text_block = prompt.split("PR text findings:", 1)[1].split("\n\n", 1)[0]
        self.assertIn("pr-body.md", text_block)
        self.assertIn("Wrong word", text_block)
        self.assertIn("commit each fix", prompt)  # an in-repo finding: the run commits
        self.assertIn("Commit there with", prompt)  # and the shared rules order the commit too

    def test_three_rounds_at_most_and_the_last_fix_is_not_reviewed_again(self):
        other = "# Review of feature at abc\n## Findings\n### 1. 🔴 · simplicity · `b.txt:1` · introduced: yes\nToo much.\n"
        third = "# Review of feature at abc\n## Findings\n### 1. 🔴 · rules · `c.txt:1` · introduced: yes\nWrong.\n"
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": other}, {"sh": step("commit", "c.txt")},
                  {"final": third}, {"sh": step("commit", "d.txt")})
        self.report(FINDING)
        item = self.drive(self.start())
        self.assertEqual(len(self.log.read_text().splitlines()), 6)  # build, fix1, review2, fix2, review3, fix3
        res = json.loads(Path(ap.item_file(self.key, "result.json")).read_text())
        self.assertEqual((item["stage"], res["published"], res["reviewClean"]), ("ready", True, git(Path(item["vibe"]["worktree"]), "rev-parse", "HEAD")))

    AGAIN = FINDING.replace("introduced: yes", "introduced: yes \u00b7 again: yes")

    def rounds(self, *reports):
        """Round 1 gets `reports[0]` from Claude, each later round the next one from Vibe; every fix run commits a file."""
        plan = [self.build_step(), {"sh": step("commit", "b.txt")}]
        for n, text in enumerate(reports[1:]):
            plan += [{"final": text}, {"sh": step("commit", f"c{n}.txt")}]
        self.plan(*plan)
        self.report(reports[0])
        state = self.start()
        item = self.drive(state)
        self.assertEqual(item["stage"], "ready", item.get("reason") or item.get("held"))
        res = json.loads(Path(ap.item_file(self.key, "result.json")).read_text())
        head = git(Path(item["vibe"]["worktree"]), "rev-parse", "HEAD")
        self.assertEqual(res["reviewClean"], head, "the review ended at this head")
        return item["vibe"]["round"], res

    def test_a_finding_still_open_in_round_3_gets_round_4_and_a_clean_one_publishes(self):
        rounds, res = self.rounds(FINDING, self.AGAIN, self.AGAIN, CLEAN)
        self.assertEqual((rounds, res["published"], res["draftBecause"]), (4, True, ""))

    def test_a_docs_named_finding_in_an_instruction_file_marked_again_in_round_3_gets_round_4(self):
        second = "# Review of feature at abc\n## Findings\n" + self.finding("🔴", file="b.txt")
        third = "# Review of feature at abc\n## Findings\n" + self.finding("🟡", file="commands/review.md", section="Docs", again=True)
        rounds, res = self.rounds(FINDING, second, third, CLEAN)
        self.assertEqual((rounds, res["published"], res["draftBecause"]), (4, True, ""))

    def test_a_finding_still_open_after_round_5_goes_to_a_claude_change_chat(self):
        plan = [self.build_step(hold=1), {"sh": step("commit", "b.txt")}]
        for n in range(3):
            plan += [{"final": self.AGAIN}, {"sh": step("commit", f"c{n}.txt")}]
        self.plan(*plan, {"final": self.AGAIN})
        self.report(FINDING)
        state = self.start()
        self.assertIsNone(self.drive(state), "the item left the loop's Vibe stages")
        entry = state["pending"][0]
        self.assertEqual((entry["key"], entry["from"], entry["builder"]), (self.key, "change", "claude"))
        self.assertIn("/pull/", entry["pr"])
        self.assertIn("review round 5 still found a fault", entry["request"])
        findings = ap.read(ap.item_file(self.key, "open-findings.md"))
        for text in ("`a.txt:1`", "Before the merge: set X", "- run Y"):  # the build's steps go to the new chat
            self.assertIn(text, findings)
        read_to = json.loads(ap.read(ap.item_file(self.key, "result.old.json")))["reviewedTo"]
        self.assertIn(read_to[:12], entry["request"], "the new chat is told what the last Vibe round read")
        self.assertNotIn("pr ready", [" ".join(a[1:3]) for a in self.gh])

    def test_a_finding_that_came_back_in_round_2_and_is_gone_in_round_3_publishes_the_pr(self):
        rounds, res = self.rounds(FINDING, self.AGAIN, CLEAN)
        self.assertEqual((rounds, res["published"], res["draftBecause"]), (3, True, ""))

    def test_a_finding_at_the_same_place_without_the_again_mark_never_leaves_the_pr_a_draft(self):
        rounds, res = self.rounds(FINDING, FINDING, FINDING)
        self.assertEqual((rounds, res["published"], res["draftBecause"]), (3, True, ""))

    def test_the_brief_of_a_later_round_lists_the_findings_of_all_earlier_rounds(self):
        other = "# Review of feature at abc\n## Findings\n### 1. 🔴 · simplicity · `b.txt:1` · introduced: yes\nToo much.\n"
        rounds, res = self.rounds(FINDING, other, self.AGAIN, CLEAN)
        self.assertEqual((rounds, res["published"]), (4, True))
        briefs = [Path(s["args"][s["args"].index("--prompt-file") + 1]).read_text(encoding="utf-8")
                  for s in self.spawned if "--readonly" in s["args"] and "--prompt-file" in s["args"]]
        round3 = next(b for b in briefs if "Round 3 of" in b)
        self.assertIn("round 1", round3)
        self.assertIn("It can fail", round3)
        self.assertIn("round 2", round3)
        self.assertIn("Too much", round3)

    def test_the_brief_reads_an_earlier_finding_that_has_no_round_number(self):
        """A state.json written before findings got a `round` key holds plain parser dicts without it."""
        item = {"key": self.key, "note": None}
        v = {"worktree": str(self.clone), "branch": "b", "base": "main", "pr": None}  # a real repo: the brief lists the range's files
        old = {"n": 1, "sev": "🟡", "section": "Reliability", "file": "a.py", "line": 1,
               "introduced": True, "size": "small", "text": "It can fail", "again": False}
        brief = ap.review_brief(item, v, 2, git(self.clone, "rev-parse", "HEAD"), previous=[old])
        self.assertIn("round ?", brief)
        self.assertIn("It can fail", brief)

    def finding(self, severity, file="a.txt", section="reliability", again=False):
        return (f"### 1. {severity} \u00b7 {section} \u00b7 `{file}:1` \u00b7 introduced: yes"
                f"{' \u00b7 again: yes' if again else ''}\nIt can fail \u2192 catch it.\n")

    def round_2(self, *findings):
        """The rounds a review takes when round 2 finds these."""
        second = "# Review of feature at abc\n## Findings\n" + "".join(findings)
        return self.rounds(FINDING, second, *([CLEAN] if self.gets_round_3 else []))[0]

    def test_round_3_follows_a_red_or_yellow_code_finding_of_round_2(self):
        for severity in ("\U0001f534", "\U0001f7e1"):
            with self.subTest(severity):
                self.fresh()
                self.gets_round_3 = True
                self.assertEqual(self.round_2(self.finding(severity)), 3)

    def test_round_3_follows_when_one_of_round_2s_findings_is_serious(self):
        self.gets_round_3 = True
        self.assertEqual(self.round_2(self.finding("\U0001f535"), self.finding("\U0001f7e1", file="b.txt")), 3)

    def test_round_3_follows_a_code_finding_whose_severity_cannot_be_read(self):
        self.gets_round_3 = True
        self.assertEqual(self.round_2(self.finding("major")), 3)

    def test_round_3_follows_a_yellow_finding_in_an_instruction_file(self):
        self.gets_round_3 = True
        self.assertEqual(self.round_2(self.finding("\U0001f7e1", file="rules/x.md")), 3)

    def test_a_round_2_with_only_blue_code_findings_ends_the_review_after_their_fix_and_checks(self):
        self.gets_round_3 = False
        self.assertEqual(self.round_2(self.finding("\U0001f535"), self.finding("\U0001f535", again=True)), 2)
        self.assertIn("--checks", self.spawned[-1]["args"])

    def test_a_round_2_with_only_text_findings_ends_the_review_after_their_fix_and_checks(self):
        self.gets_round_3 = False
        self.assertEqual(self.round_2(self.finding("\U0001f534", file="docs/x.md", section="Comments and docs")), 2)
        self.assertIn("--checks", self.spawned[-1]["args"])

    DOC = "# Review of feature at abc\n## Findings\n### 1. 🟡 · Comments and docs · `docs/x.md:7` · introduced: yes\nStale line.\n"

    def test_the_same_docs_finding_in_two_rounds_does_not_hold_the_pr(self):
        near = self.DOC.replace(":7`", ":8`")
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": near}, {"sh": step("commit", "c.txt")}, {"final": CLEAN})
        self.report(self.DOC)
        item = self.drive(self.start())
        res = json.loads(Path(ap.item_file(self.key, "result.json")).read_text())
        self.assertEqual((item["stage"], res["published"], res["draftBecause"]), ("ready", True, ""))
        self.assertIn("pr ready", [" ".join(a[1:3]) for a in self.gh])

    def ended_without_a_new_round(self, item, round_number, runs, checks=1):
        self.published_after_one_fix_run(item, round_number, runs)
        head = git(Path(item["vibe"]["worktree"]), "rev-parse", "HEAD")
        self.assertEqual(json.loads(Path(ap.item_file(self.key, "result.json")).read_text())["reviewClean"], head)
        self.assertEqual([s["args"][3] for s in self.spawned if s["args"][0] != "claude"].count("checks"), checks, "checks at the new head")

    def test_text_findings_fixed_in_docs_alone_start_no_new_round(self):
        self.plan(self.build_step(), {"sh": step("commit", "docs/x.md")})
        self.report(self.DOC)
        self.ended_without_a_new_round(self.drive(self.start()), 1, 2)  # build, fix1
        self.assertIn("no new round", self.note.read_text(encoding="utf-8"))

    def test_text_findings_of_round_2_fixed_in_docs_alone_start_no_round_3(self):
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": self.DOC}, {"sh": step("commit", "docs/x.md")})
        self.report(FINDING)
        # build, fix1, review2, fix2: that last fix run runs the checks itself
        self.ended_without_a_new_round(self.drive(self.start()), 2, 4, checks=0)

    def next_round_runs(self, finding, *fix):
        """A round with `finding` whose fix commits the files `fix` gets another round."""
        self.plan(self.build_step(), {"sh": " && ".join(step("commit", f) for f in fix)}, {"final": CLEAN})
        self.report(finding)
        item = self.drive(self.start())
        self.assertEqual((item["stage"], item["vibe"]["round"]), ("ready", 2))

    def test_a_text_fix_that_also_changes_a_code_file_gets_the_next_round(self):
        self.next_round_runs(self.DOC, "docs/x.md", "b.txt")

    def test_a_text_fix_that_changes_an_instruction_file_gets_the_next_round(self):
        self.next_round_runs(self.DOC, "rules/x.md")

    def test_a_code_finding_fixed_in_docs_alone_gets_the_next_round(self):
        self.next_round_runs(FINDING, "docs/x.md")

    def test_a_code_finding_settled_by_an_answer_still_gets_the_next_round_after_a_docs_only_fix(self):
        self.plan(self.build_step(), {}, {}, {"sh": step("commit", "docs/x.md")}, {"final": CLEAN})
        self.report(FINDING)
        state = self.start()
        item = self.drive(state)
        item.pop("held")
        self.assertTrue(ap.vibe_resume(state, item, "- say it in the docs"))
        self.assertEqual((self.drive(state)["stage"], item["vibe"]["round"]), ("ready", 2))

    def test_checks_that_fail_after_a_docs_only_text_fix_go_to_one_fix_run(self):
        self.readme.write_text("Builder checks: git cat-file -e HEAD:c.txt || git diff --quiet origin/main HEAD -- docs\n",
                               encoding="utf-8")
        self.plan(self.build_step(), {"sh": step("commit", "docs/x.md")}, {"sh": step("commit", "c.txt")})
        self.report(self.DOC)
        item = self.drive(self.start())
        self.assertEqual((item["stage"], item["vibe"]["round"]), ("ready", 1), item.get("reason"))
        args = self.spawned[-1]["args"]
        self.assertIn("--checks", args)
        self.assertIn("the repo's checks fail", Path(args[args.index("--prompt-file") + 1]).read_text(encoding="utf-8"))

    def test_only_a_change_of_docs_alone_counts_as_docs_only(self):
        def commit(*args):
            git(self.clone, *args)
            git(self.clone, "commit", "-q", "-m", "x")
            return git(self.clone, "rev-parse", "HEAD")

        def put(name):
            (self.clone / name).parent.mkdir(parents=True, exist_ok=True)
            (self.clone / name).write_text(f"{name}\n", encoding="utf-8")
            return commit("add", name)

        start = git(self.clone, "rev-parse", "HEAD")
        code = put("src/x.py")
        docs = put("docs/é x.md")
        self.assertTrue(ap.docs_only(self.repo, code, docs))
        self.assertFalse(ap.docs_only(self.repo, start, docs), "a code file together with a doc")
        renamed = commit("mv", "src/x.py", "src/x.md")
        self.assertFalse(ap.docs_only(self.repo, docs, renamed), "a code file renamed to .md")
        deleted = commit("rm", "-q", "a.txt")
        self.assertFalse(ap.docs_only(self.repo, renamed, deleted), "a deleted code file")
        for name in ("rules/x.md", "scripts/autopilot/chat/x.md", "CLAUDE.md"):
            before = git(self.clone, "rev-parse", "HEAD")
            self.assertFalse(ap.docs_only(self.repo, before, put(name)), name)

    def test_a_pr_that_merged_while_its_review_ran_is_reported_merged_not_held(self):
        url = "https://github.com/o/r/pull/7"
        self.plan(self.build_step())
        self.report(CLEAN)
        run = ap.run

        def run_merged(args, timeout=120, cwd=None, env=None):
            if args[:3] == ["gh", "pr", "ready"]:
                self.fake.prs[url] = {"state": "MERGED", "url": url, "headRefName": "feature", "baseRefName": "other",
                                      "mergeCommit": {"oid": "f" * 40}}
                return 1, "", "pull request is closed"
            return run(args, timeout, cwd, env)
        ap.run = run_merged
        state = self.start()
        item = self.drive(state)
        self.assertEqual(item["stage"], "merged", state["inbox"])
        self.assertEqual(self.kinds(state)[-1], "MERGED")
        self.assertEqual(item["mergeCommit"], "f" * 40)

    def test_a_pr_text_finding_changes_the_pr_text_and_ends_the_review(self):
        text = "# Review of feature at abc\n## Findings\n### 1. 🟡 · comments and PR text · `PR text` · introduced: yes\nWrong word.\n"
        edit = f'"{PY}" -c "open(r\'{self.dir}/pr-body.md\', \'w\').write(\'New text.\')"'
        self.plan(self.build_step(), {"sh": edit})
        self.report(text)
        item = self.drive(self.start())
        self.assertEqual(len(self.log.read_text().splitlines()), 2)
        self.assertEqual([" ".join(a[1:3]) for a in self.gh], ["pr create", "api -X", "pr ready"])
        self.assertEqual(item["stage"], "ready")

    # --- cost: R31 ---

    def test_the_stage_gets_one_vibe_cost_row_with_tokens_and_a_list_price_estimate(self):
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": CLEAN})
        self.report(FINDING)
        item = self.drive(self.start())
        vibe = next(c for c in item["costs"] if c.get("estimate"))
        self.assertEqual((vibe["account"], vibe["stage"]), ("vibe", "build"))
        self.assertEqual(vibe["tokens"], {"input": 3_000_000, "cached": 2_400_000, "output": 300_000})
        rows = self.cost_rows()
        row = next(r for r in rows if r["account"] == "vibe")
        self.assertEqual((row["basis"], row["in_m"], row["cached_m"], row["out_m"], row["stage"], row["findings"]),
                         ("list-price estimate", "3.00", "2.40", "0.30", "build", "1"))
        review = next(r for r in rows if r["stage"] == "review")
        self.assertEqual((review["usd"], review["account"]), ("1.50", "primary"))
        self.assertEqual({k: review[k] for k in ("in_m", "cached_m", "out_m", "cache5m_m", "cache1h_m", "thinking_m",
                                                 "minutes", "new_usd", "reread_usd", "out_usd")},
                         {"in_m": "0.100000", "cached_m": "0.300000", "out_m": "0.045000", "cache5m_m": "0.020000",
                          "cache1h_m": "0.005000", "thinking_m": "0.005000", "minutes": "2.0", "new_usd": "0.54",
                          "reread_usd": "0.06", "out_usd": "0.90"})

    def test_old_cost_lines_still_parse_and_a_file_with_no_vibe_row_keeps_its_columns(self):
        line = "2026-12-01 10:00:00 repo-x: chat abcd1234 cost build $5.00 (claude-sonnet-5-5 $5.00 1.00M out), 4 findings in its first review"
        row = ap.cost_row(line, "testpc", {})
        self.assertEqual(row["findings"], "4")
        self.assertNotIn("basis", row)
        ap.upsert_costs([row], "testpc")
        header = (self.tmp / "costs" / "autopilot-costs-testpc.csv").read_text(encoding="utf-8").splitlines()[0]
        self.assertEqual(header, ",".join(ap.COST_FIELDS))
        again = ap.upsert_costs([row], "testpc")
        self.assertEqual(again, (0, 0), "a second import changes nothing")

    # --- failover: R29, R30 ---

    def test_each_failure_kind_queues_the_stage_again_at_the_front_on_claude(self):
        for mode, kind in (("signin", "signin"), ("402", "402"), ("limit", "limit"), ("crash", "crash")):
            with self.subTest(mode):
                self.setUp_again()
                self.plan({"mode": mode})
                logged = base.MEMORY.read(ap.LOG) or ""
                state = self.start()
                other = {"key": "other", "title": "Other", "repo": self.repo}
                state["pending"].append(other)
                self.drive(state)
                self.assertNotIn(self.key, state["items"])
                first = state["pending"][0]
                self.assertEqual((first["key"], first["builder"], first["from"]), (self.key, "claude", "build"))
                self.assertEqual(first["failover"]["kind"], kind)
                self.assertEqual(state["pending"][1]["key"], "other")
                self.assertEqual(self.kinds(state), [])
                line = (base.MEMORY.read(ap.LOG) or "")[len(logged):]
                self.assertIn("REPORT FAILOVER", line)
                self.assertIn(f"({kind}:", line)
                self.assertEqual(state["vibe"][self.repo]["failovers"], 1)
                self.assertIn("RS Autopilot: Vibe failed at build", self.note.read_text(encoding="utf-8"))

    def test_a_step_refused_for_the_repos_vibe_files_goes_to_claude_and_is_no_step_to_the_pause(self):
        build = self.build_step()
        build["sh"] += " && " + step("plant", ".vibe/config.toml")  # ignored by git, so the build run itself ends well
        self.plan(build)
        self.report(FINDING)
        logged = base.MEMORY.read(ap.LOG) or ""
        state = self.start()
        self.drive(state)
        entry = state["pending"][0]
        self.assertEqual((entry["builder"], entry["from"], entry["failover"]["kind"]), ("claude", "change", "project-files"))
        self.assertIn("fix1", entry["request"])
        self.assertIn("(project-files:", (base.MEMORY.read(ap.LOG) or "")[len(logged):])
        self.assertEqual(state["vibe"][self.repo].get("failovers", 0), 0)

    def test_a_step_at_its_price_limit_is_held_and_an_answer_lets_the_same_run_go_on(self):
        self.plan({"mode": "price"}, self.build_step())
        state = self.start()
        item = self.drive(state)
        self.assertEqual((state["pending"], self.kinds(state)), ([], ["HELD"]))
        self.assertIn("the build step reached its price limit ($0.12 at list price", item["held"])
        self.assertNotIn(self.repo, state.get("vibe") or {}, "no failover")
        session = item["vibe"]["session"]
        item.pop("held")
        self.assertTrue(ap.vibe_resume(state, item, "Go on, five songs at most."))
        argv = json.loads(self.log.read_text(encoding="utf-8").splitlines()[1])["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], session)
        self.assertIn("--max-price", argv)

    def test_after_a_price_limit_in_a_fix_run_the_findings_stay_open(self):
        self.plan(self.build_step(), {"mode": "price"}, {}, {})  # the resumed run and the one after it commit nothing
        self.report(FINDING)
        state = self.start()
        item = self.drive(state)
        self.assertIn("the fix1 step reached its price limit", item["held"])
        item.pop("held")
        with unittest.mock.patch.object(ap, "vibe_launch", side_effect=OSError("synthetic")):
            self.assertFalse(ap.vibe_resume(state, item, "Go on."))
        self.assertTrue(ap.vibe_resume(state, item, "Go on."), "the second answer still knows the hold")
        self.assertTrue(item["vibe"]["fixFrom"])
        self.assertNotIn("priceHold", item["vibe"], "the start of the run ends it")
        item = self.drive(state)
        self.assertIn("committed nothing twice", item["held"])
        self.assertEqual([a[1:3] for a in self.gh if a[1:3] == ["pr", "ready"]], [], "not published")
        last = self.spawned[-1]["args"]
        self.assertEqual(last[last.index("--resume") + 1], item["vibe"]["session"], "the run after it goes on in the same session")

    def test_a_review_that_went_on_after_a_price_limit_runs_again_in_the_same_session(self):
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"mode": "price"}, {"final": "no report"}, {"final": CLEAN})
        self.report(FINDING)
        state = self.start()
        item = self.drive(state)
        self.assertIn("the review2 step reached its price limit", item["held"])
        item.pop("held")
        self.assertTrue(ap.vibe_resume(state, item, "Go on."))
        session = item["vibe"]["session"]
        item = self.drive(state)
        self.assertEqual(item["stage"], "ready")
        runs = [s["args"] for s in self.spawned if "--resume" in s["args"]]
        self.assertEqual([a[a.index("--resume") + 1] for a in runs], [session, session])

    def test_damage_of_a_run_at_its_price_limit_stops_the_item(self):
        self.plan({"mode": "price", "sh": "git tag -d old"})
        git(self.clone, "tag", "old")
        state = self.start()
        self.drive(state)
        self.assertEqual(self.kinds(state), ["STOPPED"])
        self.assertIn("old", state["inbox"][0]["text"])

    def test_a_used_up_week_fails_over_and_does_not_count_toward_the_pause(self):
        usage, real = os.path.join(ap.HOME, "usage.vibe.json"), ap.load_module
        self.addCleanup(lambda: os.path.exists(usage) and os.remove(usage))
        for percent, failovers in ((100, 0), (90, 1)):  # 90: the reading does not agree, so it counts as any failure
            with self.subTest(percent=percent):
                self.setUp_again()
                if os.path.exists(usage):
                    os.remove(usage)
                fresh = {"at": time.time(), "week": {"percent": percent, "resets": time.time() + 3600}}
                plan = types.SimpleNamespace(read_usage=lambda folder: ap.write(usage, json.dumps(fresh)))
                self.plan({"mode": "week"})
                logged = base.MEMORY.read(ap.LOG) or ""
                state = self.start()
                with unittest.mock.patch.object(ap, "load_module", lambda n, p: plan if n == "vibe_plan" else real(n, p)):
                    self.drive(state)
                self.assertEqual(self.kinds(state), [])
                self.assertIn("REPORT FAILOVER", (base.MEMORY.read(ap.LOG) or "")[len(logged):])
                self.assertEqual(state["vibe"][self.repo].get("failovers", 0), failovers)

    def setUp_again(self):
        remove_tree(ap.item_file(self.key, ""))
        tree = self.tmp / "( local )" / "worktrees" / "repo" / ap.slug(self.title, 40)
        if tree.exists():
            git(self.clone, "worktree", "remove", "--force", str(tree))
            git(self.clone, "branch", "-D", ap.slug(self.title, 40))
        if self.log.exists():
            self.log.unlink()
        self.note.write_text("# Note\n\nReview: opus: round 1 on Claude for these tests\n\n## Progress\n- started\n\n## Decisions\n- one\n", encoding="utf-8")

    def test_a_missing_vibe_fails_over_before_anything_is_made(self):
        with unittest.mock.patch.dict(os.environ, {"VIBE_BIN": ""}), unittest.mock.patch.object(shutil, "which", lambda name: None):
            state = self.start()
        entry = state["pending"][0]
        self.assertEqual(entry["failover"]["kind"], "missing")
        self.assertFalse((self.tmp / "( local )" / "worktrees" / "repo" / ap.slug(self.title, 40)).exists())
        self.assertIsNone(entry.get("request"), "there is no branch to go on from")
        self.assertNotIn("failed over", ap.stage_prompt({**entry, "stage": "build"}, "build"))

    def test_the_failover_prompt_tells_the_claude_chat_about_the_partial_work(self):
        self.plan({"mode": "limit"})
        state = self.start()
        self.drive(state)
        entry = state["pending"][0]
        text = ap.stage_prompt({**entry, "stage": "build"}, "build")
        self.assertIn("failed over (limit, at build)", text)
        self.assertIn(entry["failover"]["branch"], text)

    def test_a_failover_after_the_pr_exists_continues_as_a_change_on_that_pr(self):
        self.plan(self.build_step(), {"mode": "limit"})
        self.report(FINDING)
        state = self.start()
        old = ap.item_file(self.key, "result.old.json")
        ap.save_json(old, {"reviewedTo": "a1b2c3d4"})  # of the stage before this one
        self.drive(state)
        entry = state["pending"][0]
        self.assertEqual((entry["from"], entry["pr"], entry["builder"]), ("change", "https://github.com/o/r/pull/7", "claude"))
        self.assertFalse(os.path.exists(old), "Vibe's rounds read further: the new chat is not told an older head")
        self.assertIn("fix1", entry["request"])
        self.assertIn("Vibe failed at fix1", self.note.read_text(encoding="utf-8"))
        rows = self.cost_rows()
        self.assertEqual([r["failover"] for r in rows if r["account"] == "vibe"], ["limit"])

    def test_three_failovers_in_a_row_pause_vibe_in_the_repo_and_a_good_stage_resets_the_count(self):
        state = {"items": {}, "pending": [], "reported": {}, "inbox": [], "vibe": {self.repo: {"failovers": 2}}}
        self.plan({"mode": "crash"})
        state["pending"].append({"key": self.key, "title": self.title, "repo": self.repo, "note": str(self.note), "from": "build"})
        ap.start_next(state)
        logged = base.MEMORY.read(ap.LOG) or ""
        self.drive(state)
        self.assertTrue(state["vibe"][self.repo]["paused"])
        self.assertEqual(self.kinds(state), ["PAUSED"])
        self.assertIn("REPORT FAILOVER", (base.MEMORY.read(ap.LOG) or "")[len(logged):])
        item = {"key": "k", "title": "t", "repo": self.repo}
        self.assertEqual(ap.builder_of(state, item, "build"), "claude")
        # a stage that ends well resets the count
        self.setUp_again()
        state = {"items": {}, "pending": [], "reported": {}, "inbox": [], "vibe": {self.repo: {"failovers": 2}}}
        self.plan(self.build_step())
        self.report(CLEAN)
        state["pending"].append({"key": self.key, "title": self.title, "repo": self.repo, "note": str(self.note), "from": "build"})
        ap.start_next(state)
        self.drive(state)
        self.assertEqual(state["vibe"][self.repo]["failovers"], 0)

    def test_vibe_resume_ends_the_pause(self):
        state = {"items": {}, "pending": [], "reported": {"vibe-paused:" + self.repo: "x"}, "inbox": [],
                 "vibe": {self.repo: {"failovers": 3, "paused": "2026-12-20T07:00:00Z"}}}
        ap.save(state)
        with contextlib.redirect_stdout(io.StringIO()):
            ap.cmd_vibe_resume(self.repo)
        got = ap.load()
        self.assertEqual(got["vibe"][self.repo], {"failovers": 0})
        self.assertNotIn("vibe-paused:" + self.repo, got["reported"])

    def test_a_run_that_ended_with_no_exit_json_after_a_restart_runs_once_more_then_fails_over(self):
        self.plan(self.build_step())
        state = self.start()
        item = state["items"][self.key]
        os.remove(os.path.join(item["vibe"]["run"], "exit.json"))
        ap.vibe_check(state, item, True)
        self.assertEqual(len(self.spawned), 2, "the step runs again once")
        self.assertIn(self.key, state["items"])
        os.remove(os.path.join(item["vibe"]["run"], "exit.json"))
        ap.vibe_check(state, item, True)
        self.assertEqual(state["pending"][0]["failover"]["kind"], "crash")
        self.assertIn("an earlier Vibe failover (crash, at ", ap.entry_of(state["pending"][0])["builderWhy"])

    # --- the check: R27 ---

    def test_a_commit_on_main_stops_the_stage_and_is_not_a_failover(self):
        sneaky = f'git -C "{self.clone}" commit -q --allow-empty -m sneaky'
        self.plan({"sh": sneaky + " && " + step("commit", "a.txt")})
        state = self.start()
        item = self.drive(state)
        self.assertEqual(item["stage"], "stopped")
        self.assertIn("did not do what it says", item["reason"])
        self.assertIn("moved by something other than a pull", item["reason"])
        self.assertEqual(state["pending"], [])

    def prompt_of(self, spawned):
        args = spawned["args"]
        return Path(args[args.index("--prompt-file") + 1]).read_text(encoding="utf-8")

    def test_a_title_in_vibe_result_is_the_title_of_the_pr(self):
        self.plan(self.build_step(title="A better title"))
        self.report(CLEAN)
        self.drive(self.start())
        create = next(a for a in self.gh if a[1:3] == ["pr", "create"])
        self.assertEqual(create[create.index("--title") + 1], "A better title")

    def test_the_peak_of_the_checks_after_the_build_reaches_the_notes_readme(self):
        ap.keep_peak = self.real_keep_peak
        self.plan(self.build_step())
        self.report(CLEAN)
        state = self.start()
        self.drive(state)
        self.assertRegex(self.readme.read_text(encoding="utf-8"), r"Builder checks: exit 0\nTest memory: 0\.\d GB \(measured ")
        self.assertEqual([k for k in self.kinds(state) if k == "NOTE"], ["NOTE"])
        self.assertNotIn("rs-measure-", git(self.clone, "worktree", "list"))

    def test_checks_that_fail_after_the_build_go_to_one_fix_run_that_gets_their_output(self):
        self.readme.write_text("Builder checks: git cat-file -e HEAD:c.txt\n", encoding="utf-8")
        self.plan(self.build_step(), {"sh": step("commit", "c.txt")})
        self.report(CLEAN)
        item = self.drive(self.start())
        self.assertEqual(item["stage"], "ready", item.get("reason"))
        self.assertIn("the repo's checks fail after the build run", self.prompt_of(self.spawned[1]))

    def test_checks_that_still_fail_after_the_build_and_its_fix_run_stop_the_stage(self):
        self.readme.write_text("Builder checks: exit 1\n", encoding="utf-8")
        self.plan(self.build_step(), {})
        item = self.drive(self.start())
        self.assertEqual(item["stage"], "stopped")
        self.assertIn("checks fail", item["reason"])
        self.assertEqual(len(self.spawned), 2)

    def test_a_finished_step_with_an_empty_questions_file_is_not_asking_and_goes_on(self):
        self.plan({"sh": step("ask-empty", self.dir) + " && " + step("commit", "a.txt") + " && " + step("result", self.dir)}, self.build_step())
        self.report(CLEAN)
        state = self.start()
        item = self.drive(state)
        self.assertFalse(item.get("asking"))
        self.assertNotIn("QUESTIONS", self.kinds(state))
        self.assertFalse(os.path.exists(ap.item_file(self.key, "questions.json")))

    def test_an_item_stuck_asking_on_an_empty_questions_file_goes_on(self):
        self.plan(self.build_step())
        self.report(CLEAN)
        state = self.start()
        item = state["items"][self.key]
        ap.write(ap.item_file(self.key, "questions.json"), "[]")
        item["asking"] = ap.now_iso()
        ap.vibe_check(state, item, False)  # one tick drops the stale asking; drive stops at an item that asks
        self.assertFalse(item.get("asking"))
        item = self.drive(state)
        self.assertNotEqual(item["stage"], "stopped")

    def test_vibe_claiming_a_pr_is_a_mismatch(self):
        self.plan(self.build_step(pr="https://github.com/o/r/pull/1"))
        item = self.drive(self.start())
        self.assertEqual(item["stage"], "stopped")
        self.assertIn("only the loop", item["reason"])

    # --- questions and answers: R32 ---

    def test_a_question_waits_for_the_answer_and_the_answer_resumes_the_vibe_session(self):
        self.plan({"sh": step("ask", self.dir)}, self.build_step())
        self.report(CLEAN)
        state = self.start()
        item = self.drive(state)
        self.assertTrue(item.get("asking"))
        self.assertEqual(self.kinds(state), ["QUESTIONS"])
        session = item["vibe"]["session"]
        os.remove(ap.item_file(self.key, "questions.json"))
        item.pop("asking")
        self.assertTrue(ap.resume(state, item, "A, because it is simpler.", counted=False))
        args = self.spawned[-1]["args"]
        self.assertEqual(args[args.index("--resume") + 1], session)
        self.assertNotIn("--session-id", args)
        prompt = Path(args[args.index("--prompt-file") + 1]).read_text(encoding="utf-8")
        answers = Path(prompt.split("`")[1])
        self.assertTrue(answers.name.startswith("answers-"))
        self.assertEqual(answers.read_text(encoding="utf-8"), "A, because it is simpler.")
        item = self.drive(state)
        self.assertEqual(item["stage"], "ready")

    def test_the_prompt_forbids_the_ask_tool_and_the_push_and_names_the_files(self):
        self.plan({"mode": "crash"})
        self.start()
        prompt = Path(self.spawned[0]["args"][self.spawned[0]["args"].index("--prompt-file") + 1]).read_text(encoding="utf-8")
        self.assertIn("no ask tool", prompt)
        self.assertIn("Never push, never run `gh`", prompt)
        self.assertIn(f"{self.dir.replace(chr(92), '/')}/questions.json", prompt)
        self.assertIn("vibe-result.json", prompt)
        self.assertIn(self.title, prompt)

    # --- the rest of the loop ---

    def test_drop_ends_the_vibe_run_by_its_pid_and_status_names_the_step(self):
        self.plan(self.build_step())
        state = self.start()
        item = state["items"][self.key]
        self.assertTrue(ap.vibe_item(item))
        killed = []
        with unittest.mock.patch.object(ap, "kill_tree", lambda tok: killed.append(tok)):
            self.assertEqual(self.real_end_process(item["chat"]), (0, "", ""))
        self.assertEqual(killed, [item["chat"]["pid"]])
        with unittest.mock.patch.object(ap, "DISK", base.MEMORY.real):  # `status` runs as a process: it reads the disk
            ap.save(state)
        self.addCleanup(lambda: [os.path.exists(p) and os.remove(p) for p in (ap.STATE, ap.FINISHED, ap.TICKS)])
        out = subprocess.run([PY, "-I", str(HERE.parent / "autopilot.py"), "status"], capture_output=True, text=True, encoding="utf-8",
                             env={**os.environ, "RS_AUTOPILOT_HOME": ap.HOME}).stdout
        self.assertIn("build on Vibe, step build", out)

    def test_the_builder_flag_is_kept_in_the_entry_and_checked(self):
        with unittest.mock.patch.object(sys, "argv", ["autopilot.py", "add", "--repo", self.repo, "--title", "t", "--builder", "gpt"]):
            with self.assertRaises(SystemExit) as e:
                ap.main()
        self.assertIn("claude or vibe", str(e.exception))
        entry = ap.entry_of({"key": "k", "title": "t", "repo": "r", "builder": "vibe"}, "build")
        self.assertEqual(entry["builder"], "vibe")

    def test_builder_vibe_is_refused_for_a_repo_with_no_opt_in_lines(self):
        self.readme.write_text("Lokale map: `repo`\n", encoding="utf-8")
        with unittest.mock.patch.object(sys, "argv", ["autopilot.py", "add", "--repo", self.repo, "--title", "t", "--builder", "vibe"]):
            with self.assertRaises(SystemExit) as e:
                ap.main()
        self.assertIn("Builder checks", str(e.exception))

    # --- guard, review and retry behaviour ---

    def test_a_code_comment_finding_is_a_code_fix_and_a_pr_text_location_or_section_is_pr_text(self):
        comment = {"section": "Comments and PR text", "file": "src/x.py", "line": 12}
        text = {"section": "Comments and PR text", "file": "PR text", "line": None}
        self.assertEqual((ap.is_pr_text(comment), ap.is_pr_text(text)), (False, True))
        self.assertFalse(ap.is_pr_text({**comment, "file": "pr/x.py"}))
        for section, file in (("PR text", "pr-body.md"), ("PR text (checklist 7)", "pr-body.md"),
                              ("Comments and PR text (PR text)", "pr-body.md"), ("Reliability", "items\\x\\pr-body.md"),
                              ("PR text", "src/x.py")):
            self.assertTrue(ap.is_pr_text({"section": section, "file": file, "line": 7}), (section, file))

    def test_a_docs_comment_or_pr_text_finding_still_open_in_round_3_does_not_hold_the_pr(self):
        for section, file in (("Comments and docs", "docs/x.md"), ("PR text", "PR text")):
            with self.subTest(section):
                self.fresh()
                text = self.finding("\U0001f7e1", file=file, section=section, again=True)
                _, res = self.rounds(FINDING, "# Review of feature at abc\n## Findings\n" + self.finding("\U0001f534", file="b.txt"),
                                     "# Review of feature at abc\n## Findings\n" + text)
                self.assertEqual((res["published"], res["draftBecause"]), (True, ""))

    def test_a_docs_finding_is_named_by_its_section_or_sits_in_a_docs_file(self):
        for section in ("Comments", "7 Comments", "Comments, docs (item 7)", "Docs text (checklist 7)",
                        "Checklist 7, fact in new text", "Facts hold at head (checklist 7)"):
            self.assertTrue(ap.docs_finding({"section": section, "file": "src/x.py", "line": 1}), section)
        for section in ("Reliability (checklist 4)", "Rules (testing)", "Docker", "70 percent"):
            self.assertFalse(ap.docs_finding({"section": section, "file": "src/x.py", "line": 1}), section)
        for file in ("docs/README.md", "README.MD", "docs\\decisions\\x.md", "rules-overview.md"):
            self.assertTrue(ap.docs_finding({"section": "Rules", "file": file, "line": 1}), file)
        for file in ("commands/review.md", "AGENTS.md", "sub/CLAUDE.md", ".claude/x.md", "agents/reviewer.md",
                     "guardrails/a.md", "prompts/a.md", "scripts\\autopilot\\rules\\a.md", "skills/a/SKILL.md",
                     "me/personality.md", "context/conventions.md", "context/merging.md"):
            self.assertFalse(ap.docs_finding({"section": "Rules", "file": file, "line": 1}), file)

    def test_a_finding_in_an_instruction_file_is_never_a_docs_finding(self):
        for file in ("commands/review.md", "AGENTS.md"):
            for section in ("Comments and PR text", "Docs"):
                self.assertFalse(ap.docs_finding({"section": section, "file": file, "line": 1}), (file, section))
        for file in ("src/x.py", "docs/x.md"):
            for section in ("Comments and PR text", "Docs"):
                self.assertTrue(ap.docs_finding({"section": section, "file": file, "line": 1}), (file, section))
        self.assertTrue(ap.docs_finding({"section": "Rules", "file": "PR text", "line": 1}))
        self.assertTrue(ap.docs_finding({"section": "PR text", "file": "commands/review.md", "line": 1}))

    def test_a_new_finding_in_the_same_file_and_section_far_away_does_not_leave_the_pr_a_draft(self):
        first = FINDING.replace("`a.txt:1`", "`a.txt:5`")
        second = FINDING.replace("`a.txt:1`", "`a.txt:90`")
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": second}, {"sh": step("commit", "c.txt")}, {"final": CLEAN})
        self.report(first)
        item = self.drive(self.start())
        self.assertEqual(json.loads(Path(ap.item_file(self.key, "result.json")).read_text())["draftBecause"], "")
        self.assertEqual(item["stage"], "ready")

    def test_a_vibe_check_asks_for_the_head_once(self):
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": CLEAN})
        self.report(FINDING)
        state = self.start()
        real_git, asked, per_check = ap.git, [], []

        def counted_git(repo, *args, **kwargs):
            if args == ("rev-parse", "HEAD"):
                asked.append(repo)
            return real_git(repo, *args, **kwargs)

        with unittest.mock.patch.object(ap, "git", counted_git):
            for _ in range(20):
                item = state["items"][self.key]
                if item["stage"] not in ap.ACTIVE:
                    break
                asked.clear()
                ap.vibe_check(state, item, False)
                per_check.append(len(asked))
        self.assertEqual(state["items"][self.key]["stage"], "ready")
        self.assertEqual(max(per_check), 1, per_check)
        self.assertIsNone(ap._heads)  # outside a check, each call asks git

    def test_a_git_failure_in_vibe_fixed_retries_the_step_and_not_the_publish(self):
        """The prompt is built before the state changes: when its git call fails, the next tick starts the review."""
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": CLEAN})
        self.report(FINDING)
        state = self.start()
        item = state["items"][self.key]
        for _ in range(10):  # the ticks to the ended fix run: the build, round 1 on Claude, the fix run itself
            if item["vibe"]["phase"].startswith("fix"):
                break
            ap.vibe_check(state, item, False)
        v = item["vibe"]
        self.assertEqual(v["phase"], "fix1")
        reviewed, round_before = v["reviewed"], v["round"]
        real_git, calls = ap.git, []

        def flaky_git(repo, *args, **kwargs):
            if args[:2] == ("diff", "--name-only"):
                calls.append(args)
                if len(calls) == 1:
                    return 1, "", "synthetic git failure"
            return real_git(repo, *args, **kwargs)

        with unittest.mock.patch.object(ap, "git", flaky_git):
            ap.vibe_check(state, item, False)  # vibe_fixed: the brief's git call fails inside reviewer_prompt
        self.assertEqual(len(calls), 1)
        self.assertEqual((v["round"], v["reviewed"], v["phase"]), (round_before, reviewed, "fix1"))
        self.assertNotEqual(item.get("stage"), "ready")  # the unreviewed head is not published
        ap.vibe_check(state, item, False)  # the next tick: git works again, the review starts
        self.assertEqual((v["phase"], v["round"]), ("review2", 2))
        self.assertEqual(v["reviewed"], git(v["worktree"], "rev-parse", "HEAD"))
        item = self.drive(state)
        self.assertEqual(item["stage"], "ready")
        result = json.loads(Path(ap.item_file(self.key, "result.json")).read_text(encoding="utf-8"))
        self.assertEqual(result["reviewClean"], v["reviewed"])  # the published head is the reviewed one

    def test_a_run_that_stops_to_ask_with_failing_checks_asks_instead_of_stopping(self):
        self.readme.write_text("Lokale map: `repo`\n\nBuilder checks: exit 1\n", encoding="utf-8")
        self.plan({"sh": step("ask", self.dir)})
        state = self.start()
        item = self.drive(state)
        self.assertTrue(item.get("asking"))
        self.assertEqual(self.kinds(state), ["QUESTIONS"])

    def github_body(self):
        """GitHub holds the PR text the loop last wrote, unless a test sets another body."""
        real = self.fake.gh_pr
        ap.gh_pr = lambda url, fields=None: {"body": ap.read(ap.item_file(self.key, "pr-body.md")), **real(url, fields)}

    def prompts(self):
        return [Path(s["args"][s["args"].index("--prompt-file") + 1]).read_text(encoding="utf-8")
                for s in self.spawned if "--readonly" in s["args"] and "--prompt-file" in s["args"]]

    def test_the_pr_text_check_runs_after_the_last_round_and_its_findings_are_fixed_once(self):
        self.github_body()
        both = self.PR_BODY + self.finding("🔴", file="b.txt")
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": CLEAN}, {"final": both}, {})
        self.report(FINDING)
        item = self.drive(self.start())
        res = json.loads(Path(ap.item_file(self.key, "result.json")).read_text(encoding="utf-8"))
        self.assertEqual((item["stage"], item["vibe"]["round"]), ("ready", 2), item.get("held"))
        self.assertEqual(len(self.log.read_text().splitlines()), 5)  # build, fix1, review2, the check, its fix
        self.assertEqual(sum("PR text check, after the last round" in p for p in self.prompts()), 1)
        self.assertIn("b.txt"," ".join(res["watchOut"]), "a code finding of the check is for me: no run follows it")

    def test_the_pr_text_check_is_skipped_when_neither_head_nor_text_changed(self):
        self.github_body()
        self.plan(self.build_step())
        self.report(CLEAN)
        item = self.drive(self.start())
        self.assertEqual(item["stage"], "ready", item.get("held"))
        self.assertTrue(ap.read(ap.item_file(self.key, "pr-body.md")).strip(), "a PR with no text would be skipped anyway")
        self.assertFalse([p for p in self.prompts() if "PR text check, after the last round" in p])

    def test_the_pr_text_check_runs_when_only_the_text_changed(self):
        self.fake.prs["https://github.com/o/r/pull/7"]["body"] = "Edited on GitHub."
        self.plan(self.build_step(), {"final": CLEAN})
        self.report(CLEAN)
        item = self.drive(self.start())
        self.assertEqual(item["stage"], "ready", item.get("held"))
        self.assertEqual(sum("PR text check, after the last round" in p for p in self.prompts()), 1)

    def push_fails(self, err):
        real_git, pushes = ap.git, []

        def git_(repo, *args, **kwargs):
            if args[:1] == ("push",):
                pushes.append(args)
                return 1, "", err
            return real_git(repo, *args, **kwargs)

        patch = unittest.mock.patch.object(ap, "git", git_)
        patch.start()
        self.addCleanup(patch.stop)
        return pushes

    def test_a_push_refused_over_a_workflow_file_stops_the_stage_at_the_first_try(self):
        pushes = self.push_fails(" ! [remote rejected] x -> x (refusing to allow a Personal Access Token to create or update "
                                 "workflow `.github/workflows/ci.yml` without `workflow` scope)")
        self.plan(self.build_step())
        item = self.drive(self.start())
        self.assertEqual((item["stage"], len(pushes)), ("stopped", 1))
        self.assertIn(f"{self.note.stem}.patch", item["reason"])

    def test_another_push_error_still_gets_three_tries(self):
        pushes = self.push_fails("remote: Internal Server Error")
        self.plan(self.build_step())
        item = self.drive(self.start())
        self.assertEqual((item["stage"] != "stopped", bool(item.get("held")), len(pushes)), (True, True, 3))

    def test_the_checks_line_is_read_again_and_the_stored_one_kept_when_it_is_gone(self):
        item = {"repo": self.repo, "vibe": {"checks": "exit 0"}}
        self.readme.write_text("Lokale map: `repo`\n\nBuilder checks: exit 5\n", encoding="utf-8")
        self.assertEqual(ap.launch_checks(item), "exit 5")
        self.readme.write_text("Lokale map: `repo`\n", encoding="utf-8")
        self.assertEqual(ap.launch_checks(item), "exit 0")

    def test_a_run_gets_the_checks_line_as_it_is_now(self):
        self.plan(self.build_step(), {"sh": step("commit", "b.txt")}, {"final": CLEAN})
        self.report(FINDING)
        state = self.start()
        self.readme.write_text("Lokale map: `repo`\n\nBuilder checks: exit 0 && echo new\n", encoding="utf-8")
        self.drive(state)
        passed = [s["args"][s["args"].index("--checks") + 1] for s in self.spawned if "--checks" in s["args"]]
        self.assertEqual((passed[0], passed[-1]), ("exit 0", "exit 0 && echo new"))

    def commit_lines(self, name, n, first="0"):
        (self.clone / name).write_text("".join(f"{line}\n" for line in [first, *range(1, n)]), encoding="utf-8")
        git(self.clone, "add", name)
        git(self.clone, "commit", "-q", "-m", f"change {name}")
        return git(self.clone, "rev-parse", "HEAD")

    def late_branch(self):
        """A branch with one reviewed commit that changed `shared.txt`, a file `main` has too. Returns that commit."""
        self.commit_lines("shared.txt", 20)
        git(self.clone, "push", "-q", "origin", "HEAD:main")  # `first_round` fetches
        git(self.clone, "switch", "-q", "-c", "late")
        return self.commit_lines("shared.txt", 20, first="branch")

    def first_round(self, since, stage="change"):
        item = {"chat": {"stage": stage}, "earlierReview": {"head": since},
                "vibe": {"worktree": str(self.clone), "base": "main"}}
        return ap.first_round(item, git(self.clone, "rev-parse", "HEAD"))

    def main_moves(self, name, n, first="0"):
        """A commit on `main` that the branch then merges."""
        git(self.clone, "switch", "-q", "main")
        self.commit_lines(name, n, first=first)
        git(self.clone, "push", "-q", "origin", "HEAD:main")
        git(self.clone, "switch", "-q", "late")

    def test_a_late_change_starts_at_round_2_and_over_100_lines_is_big(self):
        since = self.late_branch()
        self.commit_lines("new.txt", 100)
        self.assertEqual(self.first_round(since), (2, since, False))
        git(self.clone, "reset", "-q", "--hard", since)
        self.commit_lines("new.txt", 101)
        self.assertEqual(self.first_round(since), (2, since, True))
        self.assertEqual(self.first_round(since, stage="build"), (1, None, False))
        self.assertEqual(self.first_round(None), (1, None, False), "no finished review is known")

    def test_a_late_change_whose_reviewed_head_left_the_history_starts_at_round_1(self):
        since = self.late_branch()
        git(self.clone, "commit", "-q", "--amend", "-m", "rewritten")
        self.assertEqual(self.first_round(since), (1, None, False))

    def test_a_clean_merge_of_main_adds_no_lines_and_no_round_1(self):
        since = self.late_branch()
        self.main_moves("other.txt", 500)
        git(self.clone, "merge", "-q", "--no-edit", "main")
        self.commit_lines("new.txt", 3)
        self.assertEqual(self.first_round(since), (2, since, False))

    def test_a_merge_with_over_100_lines_in_the_branchs_files_starts_at_round_1(self):
        for added, expected in ((100, 2), (101, 1)):
            with self.subTest(added=added):
                self.fresh()
                since = self.late_branch()
                self.main_moves("shared.txt", 20 + added)
                git(self.clone, "merge", "-q", "--no-edit", "main")
                self.assertEqual(self.first_round(since)[0], expected)

    def test_a_merge_with_a_conflict_starts_at_round_1(self):
        since = self.late_branch()
        self.main_moves("shared.txt", 20, first="main")
        subprocess.run(["git", "-C", str(self.clone), "merge", "-q", "main"], capture_output=True, check=False)
        self.commit_lines("shared.txt", 20, first="both")
        self.assertEqual(self.first_round(since), (1, None, False))

    def late_review(self, since):
        """What `vibe_first_review` starts for a change stage whose last review finished at `since`."""
        item = {"key": self.key, "chat": {"stage": "change"}, "earlierReview": {"head": since, "findings": 3},
                "vibe": {"worktree": str(self.clone), "base": "main", "round": 0}}
        calls = []
        with unittest.mock.patch.multiple(
                ap, review_hold=lambda *a: None, note_line=lambda *a: None,
                reviewer_prompt=lambda item, v, n, head, since=None, previous=None: f"since {since}",
                vibe_launch=lambda item, phase, prompt, **k: calls.append((phase, prompt)),
                claude_review_launch=lambda state, item, head: calls.append(("claude", head)),
                vibe_end_review=lambda state, item: calls.append(("end", item["vibe"]["reviewed"]))):
            ap.vibe_first_review({}, item)
        return calls, item["vibe"]

    def test_a_small_late_change_is_reviewed_on_vibe_and_a_big_one_on_claude(self):
        since = self.late_branch()
        self.commit_lines("new.txt", 5)
        calls, v = self.late_review(since)
        self.assertEqual((calls, v["round"]), ([("review2", f"since {since}")], 2))
        head = self.commit_lines("big.txt", 101)
        self.assertEqual(self.late_review(since)[0], [("claude", head)])

    def test_a_conflict_that_main_resolved_in_its_own_merge_is_not_the_branchs(self):
        since = self.late_branch()
        git(self.clone, "switch", "-q", "main")
        git(self.clone, "switch", "-q", "-c", "theirs")
        self.commit_lines("other.txt", 5, first="theirs")
        git(self.clone, "switch", "-q", "main")
        self.commit_lines("other.txt", 5, first="main")
        subprocess.run(["git", "-C", str(self.clone), "merge", "-q", "theirs"], capture_output=True, check=False)
        self.commit_lines("other.txt", 5, first="both")
        git(self.clone, "push", "-q", "origin", "HEAD:main")
        git(self.clone, "switch", "-q", "late")
        git(self.clone, "merge", "-q", "--no-edit", "main")
        self.commit_lines("new.txt", 3)
        self.assertEqual(self.first_round(since), (2, since, False))

    def test_a_file_with_a_letter_outside_ascii_counts_too(self):
        self.commit_lines("caf\u00e9.txt", 20)
        git(self.clone, "push", "-q", "origin", "HEAD:main")
        git(self.clone, "switch", "-q", "-c", "late")
        since = self.commit_lines("caf\u00e9.txt", 20, first="branch")
        self.main_moves("caf\u00e9.txt", 121)
        git(self.clone, "merge", "-q", "--no-edit", "main")
        self.assertEqual(self.first_round(since)[0], 1)

    def test_a_git_failure_is_not_read_as_no_commit_of_its_own(self):
        since = self.late_branch()
        self.commit_lines("new.txt", 5)
        real_git = ap.git

        def broken(repo, *args, **kwargs):
            if args[:2] == ("rev-list", "--no-merges"):
                return 128, "", "synthetic git failure"
            return real_git(repo, *args, **kwargs)

        with unittest.mock.patch.object(ap, "git", broken), self.assertRaises(RuntimeError):
            self.late_review(since)

    def test_a_big_late_change_runs_its_round_2_as_a_claude_review(self):
        since = self.late_branch()
        head = self.commit_lines("big.txt", 101)
        item = {"key": self.key, "title": self.title, "chat": {"stage": "change"}, "earlierReview": {"head": since},
                "vibe": {"worktree": str(self.clone), "base": "main", "branch": "late", "runs": 0,
                         "pr": "https://github.com/o/r/pull/7"}}
        self.report(CLEAN)
        ap.claude_review_launch({}, item, head)
        v = item["vibe"]
        self.assertEqual((v["phase"], v["round"], v["reviewed"]), ("review2", 2, head))
        brief = self.spawned[-1]["args"][1]
        self.assertIn("Round 2 of 3", brief)
        self.assertIn(since, brief)
        self.assertNotIn("textRead", v, "the PR text is not read in a later round")

    def text_fix_fails(self, step_):
        """A PR text check that names a finding, then a fix run that goes as `step_` says."""
        self.fake.prs["https://github.com/o/r/pull/7"]["body"] = "Edited on GitHub."
        self.plan(self.build_step(), {"final": self.PR_BODY}, step_)
        self.report(CLEAN)
        state = self.start()
        return state, self.drive(state)

    def test_a_failed_fix_of_the_pr_text_publishes_and_names_what_is_open(self):
        state, item = self.text_fix_fails({"mode": "crash"})
        res = json.loads(Path(ap.item_file(self.key, "result.json")).read_text(encoding="utf-8"))
        self.assertEqual((item["stage"], item.get("held"), res["published"]), ("ready", None, True), state["inbox"])
        said = " ".join(res["watchOut"])
        self.assertIn("The fix of the PR text did not finish", said)
        self.assertIn("`pr-body.md:23`: Wrong word.", said)

    def test_a_long_open_finding_of_the_pr_text_is_named_whole(self):
        self.PR_BODY = self.PR_BODY + "Why. " * 100 + "The proposed fix, at the end.\n"
        self.text_fix_fails({"mode": "crash"})
        res = json.loads(Path(ap.item_file(self.key, "result.json")).read_text(encoding="utf-8"))
        self.assertIn("The proposed fix, at the end.", " ".join(res["watchOut"]))
        whole = ap.named([{"sev": "\U0001f7e1", "file": "PR text", "line": None, "text": "Two\nlines."}])
        self.assertEqual(whole, "\U0001f7e1 `PR text`: Two lines.")

    def test_a_failed_fix_of_the_pr_text_that_left_changes_fails_over(self):
        for sh in ("echo x > loose.txt", step("commit", "unread.txt")):
            with self.subTest(sh=sh):
                self.fresh()
                state, _ = self.text_fix_fails({"mode": "crash", "sh": sh})
                self.assertEqual(state["pending"][0]["failover"]["kind"], "crash", state["inbox"])

    def test_a_fix_of_the_pr_text_that_committed_code_is_not_published(self):
        state, item = self.text_fix_fails({"sh": step("commit", "unread.txt")})  # a run that ends well
        self.assertEqual(item["stage"], "stopped", state["inbox"])
        self.assertIn("no review read", item["reason"])
        self.assertFalse(os.path.exists(ap.item_file(self.key, "result.json")))
        self.assert_not_published()

    def assert_not_published(self):
        self.assertEqual([a[1:3] for a in self.gh if a[1:3] == ["pr", "ready"]], [], "not published")

    def test_a_failed_git_status_is_not_read_as_changed_code(self):
        self.fake.prs["https://github.com/o/r/pull/7"]["body"] = "Edited on GitHub."
        self.plan(self.build_step(), {"final": CLEAN})
        self.report(CLEAN)
        state = self.start()
        item = state["items"][self.key]
        for _ in range(10):
            if item["vibe"]["phase"] == "reviewtext":
                break
            ap.vibe_check(state, item, False)
        real_git = ap.git

        def broken(repo, *args, **kwargs):
            if args[:2] == ("status", "--porcelain"):
                return 128, "", "index file corrupt"
            return real_git(repo, *args, **kwargs)

        with unittest.mock.patch.object(ap, "git", broken):
            ap.vibe_check(state, item, False)
        self.assertNotIn(item["stage"], ("stopped", "ready"), item.get("reason"))
        self.assert_not_published()

    def test_a_commit_before_a_restart_is_seen_after_the_step_ran_again(self):
        self.fake.prs["https://github.com/o/r/pull/7"]["body"] = "Edited on GitHub."
        self.plan(self.build_step(), {"final": CLEAN}, {"final": CLEAN})
        self.report(CLEAN)
        state = self.start()
        item = state["items"][self.key]
        for _ in range(10):
            if item["vibe"]["phase"] == "reviewtext":
                break
            ap.vibe_check(state, item, False)
        worktree = Path(item["vibe"]["worktree"])
        (worktree / "unread.txt").write_text("x\n", encoding="utf-8")
        git(worktree, "add", "unread.txt")
        git(worktree, "commit", "-q", "-m", "unread")
        os.remove(os.path.join(item["vibe"]["run"], "exit.json"))
        ap.vibe_check(state, item, True)  # the PC restarted: the same step once more, which ends well
        self.drive(state)
        self.assertEqual(item["stage"], "stopped", state["inbox"])
        self.assert_not_published()

    def test_a_pr_text_step_with_no_exit_json_holds_nothing_only_when_it_left_the_code(self):
        for phase, changed in ((p, c) for p in ("reviewtext", "fixtext") for c in (None, "file", "commit")):
            with self.subTest(phase=phase, changed=changed):
                self.fresh()
                self.fake.prs["https://github.com/o/r/pull/7"]["body"] = "Edited on GitHub."
                self.plan(self.build_step(), {"final": self.PR_BODY if phase == "fixtext" else CLEAN}, {})
                self.report(CLEAN)
                state = self.start()
                item = state["items"][self.key]
                for _ in range(10):
                    if item["vibe"]["phase"] == phase:
                        break
                    ap.vibe_check(state, item, False)
                if changed:
                    worktree = Path(item["vibe"]["worktree"])
                    (worktree / "loose.txt").write_text("x\n", encoding="utf-8")
                    if changed == "commit":
                        git(worktree, "add", "loose.txt")
                        git(worktree, "commit", "-q", "-m", "unread")
                os.remove(os.path.join(item["vibe"]["run"], "exit.json"))
                ap.vibe_check(state, item, False)
                if changed:
                    self.assertEqual(state["pending"][0]["failover"]["kind"], "crash", state["inbox"])
                    self.assert_not_published()
                else:
                    self.assertEqual((item["stage"], item.get("held")), ("ready", None), state["inbox"])

    def test_a_pr_text_check_that_does_not_finish_holds_nothing(self):
        for steps in ([{"mode": "crash"}], [{"mode": "402"}], [{"final": "no report"}, {"final": "still none"}]):
            with self.subTest(steps=steps):
                self.fresh()
                self.fake.prs["https://github.com/o/r/pull/7"]["body"] = "Edited on GitHub."
                self.plan(self.build_step(), *steps)
                self.report(CLEAN)
                state = self.start()
                item = self.drive(state)
                res = json.loads(Path(ap.item_file(self.key, "result.json")).read_text(encoding="utf-8"))
                self.assertEqual((item["stage"], item.get("held"), res["published"]), ("ready", None, True), state["inbox"])
                self.assertIn("PR text did not finish", " ".join(res["watchOut"]))
                self.assertFalse(state["pending"], "no Claude chat over the PR text")

    def test_a_change_with_no_commit_of_its_own_runs_no_round_and_keeps_the_findings(self):
        since = self.late_branch()
        calls, v = self.late_review(since)
        self.assertEqual((calls, v["firstFindings"]), ([("end", since)], 3))

    def test_a_build_that_leaves_changes_uncommitted_is_stopped(self):
        self.plan({"sh": "echo x > loose.txt && " + step("result", self.dir)})
        state = self.start()
        item = self.drive(state)
        self.assertEqual(item["stage"], "stopped")
        self.assertIn("not committed", item["reason"])

    def test_answering_a_retry_hold_runs_the_review_again(self):
        self.plan(self.build_step())
        self.report("no report")
        self.report("still no report")
        state = self.start()
        item = self.drive(state)
        self.assertTrue(item.get("held"), state["inbox"])
        before = len(self.spawned)
        self.report(CLEAN)
        item.pop("held")
        self.assertTrue(ap.resume(state, item, "retry", counted=False))
        self.assertEqual(len(self.spawned), before + 1)
        self.assertNotIn("reviewFails", item["vibe"])
        item = self.drive(state)
        self.assertEqual(item["stage"], "ready")

    def test_an_early_tick_leaves_a_review_without_a_report_for_the_normal_one(self):
        item = {"key": "k", "vibe": {"run": self.dir, "round": 1, "last": {"claude": True}}}  # no claude.json there
        with unittest.mock.patch.dict(ap._tick, {"early": True}):
            ap.claude_review_done({}, item)
        self.assertEqual((item["vibe"].get("reviewFails"), self.spawned), (None, []))

    def test_an_early_tick_leaves_a_failed_vibe_run_for_the_normal_one(self):
        fixing = {"run": self.dir, "round": 1, "fixFrom": "abc", "worktree": self.dir}
        checking = {"run": self.dir, "round": 1}  # no exit.json there
        reviewing = {"run": self.dir, "round": 1}
        with unittest.mock.patch.dict(ap._tick, {"early": True}), unittest.mock.patch.object(ap, "head_of", lambda item: "abc"):
            ap.vibe_reviewed({}, {"key": "k", "vibe": reviewing}, "no report")
            ap.vibe_checked({}, {"key": "k", "vibe": checking})
            ap.vibe_fixed({}, {"key": "k", "vibe": fixing})
        counted = [k for v in (reviewing, checking, fixing) for k in ("badReports", "checksAgain", "fixAgain") if k in v]
        self.assertEqual((counted, self.spawned), ([], []))

    def test_round_1_waits_while_the_claude_account_is_limited_and_starts_after(self):
        self.plan(self.build_step())
        self.report(CLEAN)
        self.account_problem = ("limit", "a chat hit the usage limit")
        state = self.start()
        steps = []
        real_step = ap.vibe_step
        with unittest.mock.patch.object(ap, "vibe_step", lambda *a: (steps.append(1), real_step(*a))[1]):
            item = self.drive(state, limit=4)
        self.assertEqual(len(steps), 1, "the wait does not push or read the build's result again every tick")
        self.assertEqual([s["args"][0] == "claude" for s in self.spawned].count(True), 0)
        self.assertEqual(item["vibe"]["reviewWait"], "limit")
        self.account_problem = None
        item = self.drive(state)
        self.assertEqual(item["stage"], "ready")

    def test_round_1_of_a_self_queued_build_waits_at_the_usage_stop_and_an_asked_one_does_not(self):
        self.plan(self.build_step())
        self.report(CLEAN)
        ap.write(ap.usage_file(), json.dumps({"at": time.time() - 60,
                                              "fiveHour": {"percent": 85, "resetsAt": time.time() + 3600}}))
        self.addCleanup(os.remove, ap.usage_file())
        state = self.start()
        (item,) = state["items"].values()
        item["selfQueued"] = True
        item = self.drive(state, limit=4)
        self.assertEqual((item["vibe"]["reviewWait"], self.claude_runs()), ("usage", 0))
        del item["selfQueued"]
        item = self.drive(state)
        self.assertEqual((item["stage"], self.claude_runs()), ("ready", 1), state["inbox"])

    def hit_a_limit(self, message="You've hit your 5-hour limit · resets 3pm"):
        """A build whose round 1 (Claude) ends at the usage limit, with the loop's real pause deciding what may start."""
        ap.global_checks = lambda state, acct=ap.PRIMARY: ("limit", "a chat hit the usage limit") if ap.pause_on(state, acct) else None
        self.plan(self.build_step())
        self.claude_reports.append({"is_error": True, "result": message})
        self.report(CLEAN)

    def claude_runs(self):
        return [s["args"][0] == "claude" for s in self.spawned].count(True)

    def test_a_usage_limit_in_round_1_pauses_the_account_and_a_new_review_starts_after_the_reset(self):
        self.hit_a_limit()
        state = self.start()
        item = self.drive(state, limit=6)
        self.assertEqual(self.claude_runs(), 1, "no retry while the pause holds")
        self.assertIn("PAUSED", self.kinds(state))
        self.assertTrue(state["limitUntil"])
        self.assertEqual((item["vibe"]["reviewWait"], item["vibe"].get("reviewFails"), item.get("held"), item.get("limited")),
                         ("limit", None, None, None))
        state["limitUntil"] = "2000-01-01T00:00:00Z"  # the reset has passed
        ap.limit_check(state)
        item = self.drive(state)
        self.assertEqual((item["stage"], self.claude_runs()), ("ready", 2), state["inbox"])

    def test_a_limit_in_round_1_with_no_reset_time_tries_a_new_review_after_the_probe_time(self):
        self.hit_a_limit("You've hit your 5-hour limit · resets soon")
        state = self.start()
        self.drive(state, limit=4)
        self.assertEqual((self.claude_runs(), state["limitUntil"]), (1, None))
        state["limitProbeAt"] = "2000-01-01T00:00:00Z"
        ap.limit_check(state)
        item = self.drive(state)
        self.assertEqual((item["stage"], self.claude_runs()), ("ready", 2), state["inbox"])

    def test_a_limit_in_round_1_whose_reset_has_passed_starts_the_review_again_at_once(self):
        self.hit_a_limit()
        state = self.start()
        item = self.drive(state, limit=1)  # the build's step: round 1 starts
        old = time.time() - 3 * 86400
        os.utime(os.path.join(item["vibe"]["run"], "claude.json"), (old, old))
        item = self.drive(state)
        self.assertEqual((item["stage"], self.claude_runs()), ("ready", 2), state["inbox"])
        self.assertNotIn("PAUSED", self.kinds(state))

    def test_a_build_whose_branch_on_origin_is_ahead_fails_over_before_vibe_starts(self):
        branch = ap.slug(self.title, 40)
        git(self.clone, "checkout", "-q", "-b", branch)
        (self.clone / "p.txt").write_text("p\n")
        git(self.clone, "add", "p.txt")
        git(self.clone, "commit", "-q", "-m", "only on origin")
        git(self.clone, "push", "-q", "origin", branch)
        git(self.clone, "checkout", "-q", "main")
        git(self.clone, "branch", "-q", "-D", branch)
        state = self.start()
        self.assertEqual((state["pending"][0]["failover"]["kind"], state["pending"][0]["builder"]), ("setup", "claude"))
        self.assertIn(f"origin/{branch} holds 1 commit(s)", state["pending"][0]["failover"]["why"])
        self.assertEqual(self.spawned, [], "Vibe never started")
        self.assertFalse((self.tmp / "( local )" / "worktrees" / "repo" / branch).exists())

    def test_a_branch_on_origin_that_the_worktree_holds_or_main_merged_or_that_is_gone_needs_no_failover(self):
        branch = ap.slug(self.title, 40)
        git(self.clone, "checkout", "-q", "-b", branch)
        (self.clone / "p.txt").write_text("p\n")
        git(self.clone, "add", "p.txt")
        git(self.clone, "commit", "-q", "-m", "pushed")
        git(self.clone, "push", "-q", "origin", branch)
        sha = git(self.clone, "rev-parse", "HEAD")
        git(self.clone, "checkout", "-q", "main")
        ap.check_origin_branch(self.repo, branch, f"refs/heads/{branch}", "main")  # the local branch holds it
        git(self.clone, "push", "-q", "origin", "--delete", branch)
        git(self.clone, "update-ref", f"refs/remotes/origin/{branch}", sha)  # a tracking ref that outlived its branch
        ap.check_origin_branch(self.repo, branch, "origin/main", "main")
        git(self.clone, "push", "-q", "origin", branch)
        with self.assertRaises(ap.VibeFailure):
            ap.check_origin_branch(self.repo, branch, "origin/main", "main")
        git(self.clone, "merge", "-q", "--no-ff", "-m", "merge", branch)
        git(self.clone, "push", "-q", "origin", "main")
        ap.check_origin_branch(self.repo, branch, "HEAD~1", "main")  # merged into origin/main

    def test_a_stopped_vibe_stage_still_gets_its_cost_row(self):
        self.plan(self.build_step())
        self.report(FINDING)
        state = self.start()
        item = state["items"][self.key]
        ap.vibe_check(state, item, False)
        self.assertTrue(item["vibe"]["tokens"]["input"])
        ap.stop_item(state, item, "stopped for the test")
        self.assertTrue(any(c.get("estimate") for c in item["costs"]))

    def test_a_setup_failure_fails_over_but_does_not_count_toward_the_pause(self):
        self.readme.write_text("Lokale map: `repo`\n", encoding="utf-8")
        state = self.start(builder="vibe")
        self.assertEqual(state["pending"][0]["failover"]["kind"], "setup")
        self.assertEqual(state["vibe"][self.repo].get("failovers", 0), 0)

    def test_the_review_of_round_1_may_read_and_nothing_else(self):
        self.plan(self.build_step())
        self.report(CLEAN)
        self.drive(self.start())
        args = next(s["args"] for s in self.spawned if s["args"][0] == "claude")
        allowed = args[args.index("--allowedTools") + 1]
        for banned in ("Bash(git:*)", "Bash(gh:*)", "gh pr merge", "git push", "Write", "Edit"):
            self.assertNotIn(banned, allowed)

    def test_a_change_keeps_the_commits_of_a_local_branch_that_was_never_pushed(self):
        branch = ap.slug(self.title, 40)
        git(self.clone, "checkout", "-q", "-b", branch)
        (self.clone / "p.txt").write_text("p\n")
        git(self.clone, "add", "p.txt")
        git(self.clone, "commit", "-q", "-m", "pushed")
        git(self.clone, "push", "-q", "origin", branch)
        (self.clone / "q.txt").write_text("q\n")
        git(self.clone, "add", "q.txt")
        git(self.clone, "commit", "-q", "-m", "local only")
        git(self.clone, "checkout", "-q", "main")
        item = {"key": self.key, "title": self.title, "repo": self.repo, "pr": "https://github.com/o/r/pull/7", "note": str(self.note)}
        v = ap.vibe_setup(item, "change")
        self.assertIn("local only", git(Path(v["worktree"]), "log", "--format=%s", "-3"))

    def test_a_build_handed_back_keeps_the_branch_and_worktree_of_its_earlier_run(self):
        item = {"key": self.key, "title": self.title, "repo": self.repo, "note": str(self.note)}
        v = ap.vibe_setup(item, "build")
        tree = Path(v["worktree"])
        (tree / "kept.txt").write_text("k\n")
        git(tree, "add", "kept.txt")
        git(tree, "commit", "-q", "-m", "earlier run")
        again = ap.vibe_setup(item, "build")  # the worktree is there and clean
        self.assertEqual(again["worktree"], v["worktree"])
        self.assertIn("earlier run", git(Path(again["worktree"]), "log", "--format=%s", "-2"))
        git(self.clone, "worktree", "remove", "--force", str(tree))  # only the branch is left
        third = ap.vibe_setup(item, "build")
        self.assertIn("earlier run", git(Path(third["worktree"]), "log", "--format=%s", "-2"))
        (Path(third["worktree"]) / "dirty.txt").write_text("d\n")  # an unclean worktree is refused, loud
        with self.assertRaises(ap.VibeFailure) as cm:
            ap.vibe_setup(item, "build")
        self.assertIn("uncommitted changes", str(cm.exception))
        prompt = ap.vibe_build_prompt({**item, "title": self.title}, third, "build")
        self.assertIn("already holds commits of an earlier run", prompt)

    def old_worktree(self, branch):
        """A worktree of `branch` in the older `{repo}.worktrees/` folder."""
        tree = self.tmp / "repo.worktrees" / branch
        git(self.clone, "worktree", "add", "-q", "-b", branch, str(tree), "origin/main")
        return tree

    def test_a_build_and_a_change_use_the_worktree_of_the_branch_in_the_older_folder(self):
        branch = ap.slug(self.title, 40)
        tree = self.old_worktree(branch)
        git(tree, "push", "-q", "origin", branch)
        item = {"key": self.key, "title": self.title, "repo": self.repo, "note": str(self.note),
                "pr": "https://github.com/o/r/pull/7"}
        for stage in ("build", "change"):
            v = ap.vibe_setup(item, stage)
            self.assertEqual(Path(v["worktree"]).resolve(), tree.resolve(), stage)
        self.assertFalse((self.tmp / "( local )").exists())

    def test_a_branch_that_the_main_checkout_has_out_fails_the_setup(self):
        git(self.clone, "checkout", "-q", "-b", ap.slug(self.title, 40))
        with self.assertRaises(ap.VibeFailure):
            ap.vibe_setup({"key": self.key, "title": self.title, "repo": self.repo, "note": str(self.note)}, "build")

    def test_run_numbers_go_on_across_stages_and_the_claims_of_an_earlier_stage_go(self):
        for d in ("01-build", "02-review1"):
            os.makedirs(os.path.join(ap.item_file(self.key, "vibe"), d))
        Path(ap.item_file(self.key, "vibe-result.json")).write_text("{}", encoding="utf-8")
        v = ap.vibe_setup({"key": self.key, "title": self.title, "repo": self.repo, "note": str(self.note)}, "build")
        self.assertEqual(v["runs"], 2)
        self.assertFalse(os.path.exists(ap.item_file(self.key, "vibe-result.json")))

    def test_the_review_flags_deny_every_spelling_that_writes_or_starts_a_program(self):
        flags = ap.claude_review_flags("opus", self.repo)
        # A `claude.cmd` on Windows runs through cmd.exe, which breaks an argument with a quote at its `|`
        self.assertFalse([f for f in flags if '"' in f])
        rules = flags[flags.index("--disallowedTools") + 1].split(",")
        denied = lambda c: any(fnmatch.fnmatchcase(c, r[len("Bash("):-1]) for r in rules)
        for c in ("git diff HEAD --output=f", "git log --out=f", "git show HEAD --output=f"):
            self.assertTrue(denied(c), c)
        for c in ("git grep -n TODO", "git grep def X-Original", "git diff HEAD~1"):
            self.assertFalse(denied(c), c)
        # `git grep -O` is the shell hook's, which comes with the flags and is on by the review's environment
        settings = json.loads(Path(flags[flags.index("--settings") + 1]).read_text(encoding="utf-8"))
        self.assertEqual(settings["hooks"]["PreToolUse"], [ap.check_hook("Bash|PowerShell", "shell")])
        self.assertEqual(ap.review_env(ap.PRIMARY)["RS_REVIEW_RUN"], "1")


if __name__ == "__main__":
    unittest.main()
