"""Tests of scripts/vibe_run.py: the launcher the autopilot loop, `autopilot.py review` and /rs:maintain share. A fake `vibe`
(fake_vibe.py) stands in for the CLI; the git repos are temporary and synthetic."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "hooks" / "tests"))
from git_fixture import copy_repos, load, remove_tree, turn_off_git_maintenance  # noqa: E402

turn_off_git_maintenance()
SCRIPT = HERE.parent.parent / "vibe_run.py"
spec = importlib.util.spec_from_file_location("vibe_run", SCRIPT)
vibe_run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vibe_run)


# The guard hook as setup.py writes it: no run starts without it
HOOKS = f"""[[hooks]]
name = "rs-ai-guard"
type = "pre_tool"
command = "python -I '{(HERE.parents[2] / 'vibe' / 'pre-tool.py').as_posix()}'"
strict = true
timeout = 30
"""


def write_guard(vibe_home):
    vibe_home.mkdir(parents=True, exist_ok=True)
    (vibe_home / "hooks.toml").write_text(HOOKS, encoding="utf-8")


def git(cwd, *args):
    p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)
    return p.stdout.strip()


def make_clone(tmp):
    """A bare origin with one commit on main, and a clone of it in `repo`. Returns the clone."""
    origin, clone = tmp / "origin.git", tmp / "repo"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True, capture_output=True)
    git(clone, "config", "user.email", "t@example.com")
    git(clone, "config", "user.name", "T")
    (clone / "a.txt").write_text("a\n")
    git(clone, "add", ".")
    git(clone, "commit", "-q", "-m", "first")
    git(clone, "push", "-q", "origin", "HEAD:main")
    git(clone, "fetch", "-q", "origin")
    git(clone, "remote", "set-head", "origin", "main")
    return clone


def make_repo(tmp):
    """A clone with a worktree on branch `feature`. Returns (clone, worktree)."""
    clone, work = make_clone(tmp), tmp / "repo.worktrees" / "feature"
    git(clone, "worktree", "add", "-q", "-b", "feature", str(work), "origin/main")
    return clone, work


def fake_bin(tmp):
    """A `vibe` launcher file that runs fake_vibe.py."""
    return launcher(tmp / "vibe", "fake_vibe.py")


def launcher(path, fake):
    """A program at `path` (on Windows with `.cmd` after it) that runs the stand-in `fake` of this folder."""
    fake = str(HERE / fake)
    if os.name == "nt":
        path = path.with_suffix(".cmd")
        path.write_text(f'@"{sys.executable}" "{fake}" %*\r\n')
    else:
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake}" "$@"\n')
        path.chmod(0o755)
    return path


def notice(notice_id, created_ms, tool="edit"):
    """A guard denial as Vibe 3.2.7 writes it, with the tool named in `message` and in `detail.content`."""
    return {"id": notice_id, "type": "notice", "createdAt": created_ms, "message": f"Denied tool '{tool}'",
            "detail": {"kind": "hook_completed", "scope": "pre_tool", "status": "error", "content": f"Denied tool '{tool}'"}}


class ImportTests(unittest.TestCase):
    """What a repo's AGENTS.md imports reaches Vibe."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.repo = self.tmp / "repo"
        self.write("AGENTS.md", "# Repo\n\n@.claude/guardrails/security.md\nSee (@docs/a.md).\n\nMail me@example.com, "
                                "`@code/span.md`, ping @someone.\n\n```\n@code/block.md\n```\n")
        self.write(".claude/guardrails/security.md", "# Security\n\nRule SEC-1.\n@../shared.md\n")
        self.write(".claude/shared.md", "Shared rule. @guardrails/security.md\n")
        self.write("docs/a.md", "Doc A.\n")
        for name in ("code/span.md", "code/block.md"):
            self.write(name, "NOT IMPORTED\n")

    def write(self, rel, text, root=None):
        path = (root or self.repo) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def prompt(self):
        """The prompt file that a new session gets, and what was said about it."""
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            path = vibe_run.with_imports(self.repo, self.write("prompt.md", "Build it.\n", self.tmp), self.tmp)
        return Path(path).read_text(encoding="utf-8"), said.getvalue()

    def test_every_imported_file_once_under_its_path_then_the_prompt(self):
        names = [name for name, _ in vibe_run.repo_imports(self.repo)[0]]
        self.assertEqual(names, [".claude/guardrails/security.md", "docs/a.md", ".claude/shared.md"])
        text, said = self.prompt()
        self.assertIn("are already here", text)
        self.assertIn("## .claude/guardrails/security.md\n\n# Security\n\nRule SEC-1.", text)
        self.assertNotIn("NOT IMPORTED", text)
        self.assertTrue(text.endswith("---\n\nBuild it.\n"))
        self.assertEqual(said, "")

    def test_a_file_outside_the_repo_is_never_read_also_through_a_link(self):
        for name in ("up.md", "full.md", "linked.md", "elsewhere/deep.md"):
            self.write(name, "SECRET\n", self.tmp)
        full = (self.tmp / "full.md").as_posix()
        self.write("AGENTS.md", f"@../up.md @{full} @link.md @folder/deep.md @gone.md @gone.txt\n")
        try:
            os.symlink(self.tmp / "linked.md", self.repo / "link.md")
            os.symlink(self.tmp / "elsewhere", self.repo / "folder", target_is_directory=True)
        except OSError:
            self.skipTest("this account may make no links")
        text, said = self.prompt()
        self.assertNotIn("SECRET", text)
        for name in ("../up.md", full, "link.md", "folder/deep.md", "gone.md"):
            self.assertIn(f"`{name}`: imported, but missing or outside the repo", text)
            self.assertIn(f"AGENTS.md imports {name}, which is missing", said)
        self.assertNotIn("gone.txt", text + said)

    def test_an_agents_md_that_links_outside_the_repo_is_not_read(self):
        outside = self.write("AGENTS.md", "@docs/a.md\n", self.tmp)
        (self.repo / "AGENTS.md").unlink()
        try:
            os.symlink(outside, self.repo / "AGENTS.md")
        except OSError:
            self.skipTest("this account may make no links")
        self.assertEqual(vibe_run.repo_imports(self.repo), ([], []))

    def test_a_repo_without_imports_gets_its_prompt_as_it_is(self):
        self.write("AGENTS.md", "# Repo\n\nNo import here: `@x.md`.\n")
        prompt = self.tmp / "prompt.md"
        self.assertEqual(vibe_run.with_imports(self.repo, prompt, self.tmp), prompt)
        (self.repo / "AGENTS.md").unlink()
        self.assertEqual(vibe_run.with_imports(self.repo, prompt, self.tmp), prompt)


class ClassifyTests(unittest.TestCase):
    def test_a_spent_week_is_a_limit_not_a_crash_or_a_payment_problem(self):
        text = "You\u2019ve used your weekly included Vibe usage. It resets Monday."  # synthetic, as Billing words it
        for code, stderr, export in ((1, text, None), (2, "", {"error": {"message": text, "code": 402}}),
                                     (3, "You've used your weekly included Vibe usage.", None)):
            with self.subTest(code=code):
                self.assertEqual(vibe_run.classify(code, stderr, export), "limit")
        self.assertEqual(vibe_run.classify(1, "something else broke", None), "crash")

    def test_a_reached_price_limit_has_its_own_kind_and_each_run_gets_the_limit(self):
        self.assertEqual(vibe_run.classify(3, "", {"outcome": "price_limit"}), "price")
        for more in ({"session_id": "s"}, {"resume": "s"}):
            cmd = vibe_run.command("vibe", "p.md", "out", "m", "high", **more)
            self.assertEqual(cmd[cmd.index("--max-price") + 1], "5")


class DenialTests(unittest.TestCase):
    """vibe_run.denials on output folders shaped like real runs (synthetic notices)."""
    START = "2026-12-21T06:13:41Z"
    START_MS = 1797833621000  # the same moment in ms

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.out = Path(self.dir.name)
        (self.out / "session" / "journal").mkdir(parents=True)

    def tearDown(self):
        self.dir.cleanup()

    def journal(self, *entries):
        lines = [{"type": "core_input", "sequence": 1, "payload": {}}]
        lines += [{"type": "projection_delta", "sequence": n + 2, "payload": {"delta": [{"entry": e}]}} for n, e in enumerate(entries)]
        (self.out / "session" / "journal" / "0000000000002690.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")

    def test_denials_NoticeOnlyInTheStream_CountsOnce(self):
        self.journal()  # a long run: the journal in the output folder lacks the early records
        self.assertEqual(vibe_run.denials(self.out, json.dumps([notice("n1", self.START_MS + 5000)]), self.START), (["edit"], None))

    def test_denials_NoticeInJournalAndStream_CountsOnce(self):
        self.journal(notice("n1", self.START_MS + 5000))
        self.assertEqual(vibe_run.denials(self.out, json.dumps([notice("n1", self.START_MS + 5000)]), self.START)[0], ["edit"])

    def test_denials_ResumedRunStreamsAnEarlierRunsNotice_LeavesItOut(self):
        self.journal()
        stream = [notice("old", self.START_MS - 60_000), notice("new", self.START_MS + 1000, "bash")]
        self.assertEqual(vibe_run.denials(self.out, json.dumps(stream), self.START)[0], ["bash"])

    def test_denials_TextThatQuotesADenial_IsNoDenial(self):
        quoted = {"type": "message", "role": "assistant", "content": [{"type": "text", "text": "DENIED = Denied tool '([^']+)', see \"hook_completed\""}]}
        other_hook = {**notice("post", self.START_MS + 10), "detail": {"kind": "hook_completed", "scope": "post_tool", "status": "error",
                                                                      "content": "Denied tool '...'"}}
        self.journal(quoted, other_hook, notice("n1", self.START_MS + 20))
        self.assertEqual(vibe_run.denials(self.out, "not json", self.START)[0], ["edit"])

    def raw_journal(self, text):
        (self.out / "session" / "journal" / "0000000000000001.jsonl").write_text(text, encoding="utf-8")

    def test_denials_LineSeparatorInAString_ReadsTheJournal(self):
        # Vibe writes these characters as they are, which JSON allows inside a string
        quoted = {"type": "projection_delta", "payload": {"text": "a\u2028b\u2029c\x85d"}}
        denial = {"type": "projection_delta", "payload": {"delta": [{"entry": notice("n1", self.START_MS + 20)}]}}
        self.raw_journal("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in (quoted, denial)))
        self.assertEqual(vibe_run.denials(self.out, "[]", self.START), (["edit"], None))

    def test_denials_LastLineCutOff_SaysCutOff(self):
        self.raw_journal('{"type": "core_input"}\n{"type": "projec')
        self.assertIn("line 2 is cut off", vibe_run.denials(self.out, "[]", self.START)[1])

    def test_denials_LineThatIsNoJson_NamesTheLineAndTheError(self):
        self.raw_journal('{"type": "core_input"}\nnot json\n')
        self.assertIn("line 2 is not JSON (Expecting value", vibe_run.denials(self.out, "[]", self.START)[1])


class RunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """The repo and its worktree, built once: each test gets a copy of its own."""
        cls.template = Path(tempfile.mkdtemp(prefix="vibe-run-template-"))
        cls.addClassCleanup(remove_tree, cls.template)
        make_repo(cls.template)

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.dir.name)
        copy_repos(self.template, self.tmp)
        self.clone, self.work = self.tmp / "repo", self.tmp / "repo.worktrees" / "feature"
        self.log = self.tmp / "fake.log"
        self.leftovers = self.tmp / "vibe-home" / "logs" / "session" / "plugins" / "tmp"
        self.env = {**os.environ, "VIBE_BIN": str(fake_bin(self.tmp)), "FAKE_VIBE_LOG": str(self.log),
                    "MISTRAL_API_KEY": "synthetic-key", "VIBE_HOME": str(self.tmp / "vibe-home")}  # never the real ~/.vibe
        for k in [k for k in self.env if k.startswith("FAKE_VIBE_") and k != "FAKE_VIBE_LOG"]:
            del self.env[k]
        write_guard(self.tmp / "vibe-home")
        (self.tmp / "prompt.md").write_text("Build it.\n")
        self.n = 0

    def tearDown(self):
        self.dir.cleanup()

    def run_vibe(self, *extra, env=None, branch=True, resume=None):
        """Runs `vibe_run.py run`. Returns (exit code, exit.json)."""
        self.n += 1
        out = self.tmp / f"run{self.n}"
        args = [sys.executable, "-I", str(SCRIPT), "run", "--cwd", str(self.work), "--prompt-file", str(self.tmp / "prompt.md"),
                "--out", str(out), "--resume" if resume else "--session-id", resume or "11111111-aaaa"]
        if branch:
            args += ["--branch", "feature"]
        p = subprocess.run(args + list(extra), env={**self.env, **(env or {})}, capture_output=True, text=True)
        self.stderr = p.stderr
        return p.returncode, json.loads((out / "exit.json").read_text(encoding="utf-8")), out

    def prompt_of(self, out):
        argv = json.loads(self.log.read_text().splitlines()[-1])["argv"]
        return Path(argv[argv.index("--prompt-file") + 1])

    def test_a_new_build_or_review_gets_the_imports_a_resumed_session_does_not(self):
        (self.work / "AGENTS.md").write_text("@rules.md\n", encoding="utf-8")
        (self.work / "rules.md").write_text("Rule R-1.\n", encoding="utf-8")
        git(self.work, "add", ".")
        git(self.work, "commit", "-q", "-m", "rules")
        for extra in ((), ("--readonly",)):
            code, _, out = self.run_vibe(*extra)
            self.assertEqual((code, self.prompt_of(out)), (0, out / "prompt-with-imports.md"))
            self.assertIn("Rule R-1.", self.prompt_of(out).read_text(encoding="utf-8"))
        _, _, out = self.run_vibe(resume="11111111-aaaa")
        self.assertEqual(self.prompt_of(out), self.tmp / "prompt.md")

    def dotnet_installer(self, body):
        path = self.tmp / "ensure-dotnet"
        path.write_text("#!/bin/bash\n" + body, encoding="utf-8")
        path.chmod(0o755)
        return path

    def test_a_good_run_never_gets_the_api_key_and_runs_with_the_flags_of_a_build(self):
        code, exit_json, out = self.run_vibe(env={"FAKE_VIBE_FINAL": "All done."})
        self.assertEqual((code, exit_json["kind"], exit_json["problems"]), (0, "ok", []))
        seen = json.loads(self.log.read_text().splitlines()[0])
        self.assertFalse(seen["key"], "MISTRAL_API_KEY reached vibe")
        self.assertEqual(seen["builder"], "1")
        argv = seen["argv"]
        for flag in ("-p", "--prompt-file", "--trust", "--auto-approve", "--output", "--output-dir", "--session-id"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--model") + 1], "mistral-5-flash")
        self.assertEqual((out / "final.md").read_text(), "All done.")

    def test_a_build_does_not_start_without_our_guard(self):
        (self.tmp / "vibe-home" / "hooks.toml").unlink()
        code, exit_json, _ = self.run_vibe()
        self.assertEqual((code, exit_json["kind"], self.log.exists()), (1, "guard", False))

    def vibe_file(self, rel, text="x\n", folder=None):
        path = (folder or self.work) / ".vibe" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def commit_vibe(self, rel, text="x\n"):
        self.vibe_file(rel, text)
        git(self.work, "add", "-f", ".vibe")
        git(self.work, "commit", "-q", "-m", rel)

    def on_main(self, rel, text="x\n"):
        """`.vibe/{rel}` on the default branch, and in the worktree."""
        self.commit_vibe(rel, text)
        git(self.work, "push", "-q", "origin", "HEAD:main")
        git(self.work, "fetch", "-q", "origin")

    def assert_project_files_refused(self, *extra, **how):
        code, exit_json, _ = self.run_vibe(*extra, **how)
        self.assertEqual((code, exit_json["kind"]), (1, "project-files"), exit_json)
        self.assertIn(".vibe", exit_json["error"])
        self.assertFalse(self.log.exists(), "Vibe was started")

    def test_a_folder_without_vibe_files_costs_no_git_call(self):
        with unittest.mock.patch.object(vibe_run, "git", side_effect=AssertionError("git ran")):
            self.assertEqual(vibe_run.project_files_problem([str(self.work), str(self.tmp)]), "")

    def test_the_vibe_files_of_the_default_branch_do_not_stop_a_run(self):
        self.on_main("agents/default.toml")
        for extra in ((), ("--readonly",)):
            code, exit_json, _ = self.run_vibe(*extra)
            self.assertEqual((code, exit_json["kind"]), (0, "ok"), exit_json)

    def test_no_run_starts_with_a_vibe_file_that_is_not_committed(self):
        self.vibe_file("agents/default.toml")
        for extra, how in (((), {}), (("--readonly",), {}), ((), {"resume": "11111111-aaaa"})):
            with self.subTest(extra=extra, how=how):
                self.assert_project_files_refused(*extra, **how)

    def test_no_run_starts_with_a_vibe_file_that_git_ignores(self):
        exclude = self.work / git(self.work, "rev-parse", "--git-path", "info/exclude")
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text(".vibe/\n", encoding="utf-8")
        self.vibe_file("agents/default.toml")
        self.assertEqual(git(self.work, "status", "--porcelain"), "")
        self.assert_project_files_refused()

    def test_no_run_starts_with_a_vibe_file_committed_on_the_branch_alone(self):
        self.commit_vibe("hooks.toml", HOOKS.replace("rs-ai-guard", "other"))
        for extra, how in (((), {}), (("--readonly",), {}), ((), {"resume": "11111111-aaaa"})):
            with self.subTest(extra=extra, how=how):
                self.assert_project_files_refused(*extra, **how)

    def test_no_run_starts_with_a_changed_vibe_file_that_git_status_is_told_to_pass_over(self):
        for flag in ("--assume-unchanged", "--skip-worktree"):
            with self.subTest(flag):
                if flag == "--assume-unchanged":
                    self.on_main("config.toml")
                else:
                    git(self.work, "update-index", "--no-assume-unchanged", ".vibe/config.toml")
                git(self.work, "update-index", flag, ".vibe/config.toml")
                self.vibe_file("config.toml", "active_model = 'other'\n")
                self.assertEqual(git(self.work, "status", "--porcelain"), "")
                self.assert_project_files_refused()

    @unittest.skipIf(os.name == "nt", "a link needs a right on Windows")
    def test_no_run_starts_with_a_link_among_the_vibe_files_also_one_of_the_default_branch(self):
        """Git sees the link, not what it points at: a run can change that, unseen."""
        (self.work / ".vibe").mkdir()
        (self.work / ".vibe" / "agents").symlink_to(self.tmp / "elsewhere")
        git(self.work, "add", ".vibe")
        git(self.work, "commit", "-q", "-m", "link")
        git(self.work, "push", "-q", "origin", "HEAD:main")
        git(self.work, "fetch", "-q", "origin")
        self.assert_project_files_refused()

    def test_no_run_starts_with_vibe_files_where_git_cannot_compare_them(self):
        folder = self.tmp / "no-repo"
        self.vibe_file("prompts/x.md", folder=folder)
        self.assert_project_files_refused("--add-dir", str(folder))

    def test_the_run_may_write_in_its_worktree_run_and_prompt_folders_the_temp_folder_and_each_allow(self):
        extra = self.tmp / "item"
        self.run_vibe("--allow", str(extra), "--allow", str(self.tmp / "notes"))
        allow = json.loads(self.log.read_text().splitlines()[0])["allow"].split(os.pathsep)
        want = [self.work, self.tmp / "run1", self.tmp, Path(tempfile.gettempdir()), extra, self.tmp / "notes"]
        self.assertEqual([os.path.normcase(a) for a in allow], [os.path.normcase(str(w.resolve())) for w in want])
        self.assertEqual(vibe_run.vibe_env({})["RS_VIBE_ALLOW"], "", "no folders: vibe/pre-tool.py denies every write")
        self.assertEqual(vibe_run.vibe_env({})["MSBUILDDISABLENODEREUSE"], "1")
        self.assertEqual(json.loads(vibe_run.vibe_env({})["VIBE_DISABLED_TOOLS"]), ["unified_harness_scratchpad"])

    def test_a_run_compacts_earlier_and_passes_the_list_prices(self):
        models = json.loads(vibe_run.vibe_env({})["VIBE_MODELS"])
        self.assertEqual([(m["alias"], m["auto_compact_threshold"]) for m in models], [("mistral-5-0-flash", 250_000)])
        self.assertEqual([(m["input_price"], m["cached_input_price"], m["output_price"]) for m in models],
                         [vibe_run.load("vibe-usage").PRICES[m["alias"]] for m in models])
        self.assertTrue(all(m["name"] and m["provider"] for m in models), "Vibe ignores an entry without them")

    def test_the_checks_build_without_reusable_helper_processes(self):
        check = f'"{sys.executable}" -c "import os,sys; sys.exit(os.environ.get(\'MSBUILDDISABLENODEREUSE\') != \'1\')"'
        with unittest.mock.patch.dict(os.environ, {"MSBUILDDISABLENODEREUSE": "0"}):
            self.assertTrue(vibe_run.run_checks(str(self.tmp), check)["ok"])

    def test_only_the_measured_run_starts_its_own_compiler_and_gradle_daemon(self):
        log = (self.tmp / "env.log").as_posix()
        check = (f'"{sys.executable}" -c "import os; open(\'{log}\', \'a\').write(\'%s %s\\n\' % (os.environ.get('
                 f'\'UseSharedCompilation\'), \'-Dorg.gradle.daemon=false\' in os.environ.get(\'GRADLE_OPTS\', \'\')))"')
        with unittest.mock.patch.dict(os.environ, {"GRADLE_OPTS": "-Xmx1g"}):
            os.environ.pop("UseSharedCompilation", None)
            self.assertTrue(vibe_run.run_checks(str(self.work), check, True)["ok"])
        self.assertEqual((self.tmp / "env.log").read_text().splitlines(), ["None False", "false True"])

    def test_the_peak_is_of_a_clean_copy_and_holds_a_childs_child(self):
        # As a build tool does: the work is skipped where its output exists already. `built.txt` is in no commit
        (self.work / "check.py").write_text(
            "import os, subprocess, sys\n"
            "if not os.path.exists('built.txt'):\n"
            "    subprocess.run([sys.executable, '-c', 'import time; x = bytearray(300 * 2**20); time.sleep(0.5)'], check=True)\n"
            "    open('built.txt', 'w').close()\n", encoding="utf-8")
        git(self.work, "add", "check.py")
        git(self.work, "commit", "-qm", "check")
        for _ in range(2):  # the second time the worktree is built already
            result = vibe_run.run_checks(str(self.work), f'"{sys.executable}" check.py', True)
            self.assertTrue(result["ok"], result["tail"])
            self.assertGreaterEqual(result["peakGb"], 0.4)  # 300 MB and two Pythons, rounded up to 0.1
            self.assertLess(result["peakGb"], 1)
            self.assertEqual(result["peakGb"], round(result["peakGb"], 1))
        self.assertNotIn("rs-measure-", git(self.work, "worktree", "list"))

    def test_failed_checks_and_a_failed_measure_give_no_peak(self):
        self.assertEqual(set(vibe_run.run_checks(str(self.work), "exit 1", True)), {"ran", "ok", "tail"})
        (self.work / "local.txt").write_text("in no commit", encoding="utf-8")
        needs = f'"{sys.executable}" -c "import os,sys; sys.exit(not os.path.exists(\'local.txt\'))"'
        real = vibe_run.load

        class Broken:
            @staticmethod
            def peak_meter():
                raise OSError("synthetic")

        for name, folder, check, patched, why in (
                ("a clean copy fails", self.work, needs, False, "the checks fail in a clean copy"),
                ("not a git folder", self.tmp, "exit 0", False, "worktree"),
                ("no meter", self.work, "exit 0", True, "synthetic")):
            with self.subTest(name), unittest.mock.patch.object(
                    vibe_run, "load", lambda n: Broken if patched and n.startswith("autopilot/pc") else real(n)):
                result = vibe_run.run_checks(str(folder), check, True)
                self.assertEqual((result["ok"], "peakGb" in result), (True, False))
                self.assertIn(why, result["peakError"])
        self.assertNotIn("rs-measure-", git(self.work, "worktree", "list"))

    def test_a_resume_goes_on_with_the_session_and_no_new_session_id(self):
        code, _, _ = self.run_vibe(resume="11111111-aaaa")
        argv = json.loads(self.log.read_text().splitlines()[0])["argv"]
        self.assertEqual(code, 0)
        self.assertEqual(argv[argv.index("--resume") + 1], "11111111-aaaa")
        self.assertNotIn("--session-id", argv)
        self.assertNotIn("--model", argv, "Vibe refuses --model on a resumed session")
        self.assertNotIn("--thinking", argv, "Vibe refuses --thinking on a resumed session")

    def test_the_fake_vibe_refuses_model_and_thinking_on_a_resume_like_vibe_3_2_7(self):
        for flag, value in (("--model", "mistral-5-flash"), ("--thinking", "high")):
            out = self.tmp / f"fake{flag}"
            p = subprocess.run([self.env["VIBE_BIN"], "-p", "--resume", "11111111-aaaa", flag, value, "--output-dir", str(out)],
                               env=self.env, capture_output=True, text=True)
            self.assertEqual(p.returncode, 1)
            self.assertIn(f"{flag} only applies to a new session", p.stderr)

    def test_tokens_and_a_list_price_estimate(self):
        _, exit_json, _ = self.run_vibe()
        self.assertEqual(exit_json["usage"], {"model": "mistral-5-0-flash", "input": 1_000_000, "cached": 800_000, "output": 100_000})
        self.assertAlmostEqual(exit_json["usd"], 0.2 * 0.21 + 0.8 * 0.025 + 0.1 * 0.6, places=4)
        self.assertEqual(exit_json["estimate"], "list price")

    def test_each_infrastructure_failure_has_its_kind_and_exit_code_1(self):
        for mode, kind in (("signin", "signin"), ("402", "402"), ("limit", "limit"), ("crash", "crash")):
            code, exit_json, _ = self.run_vibe(env={"FAKE_VIBE_MODE": mode})
            self.assertEqual((code, exit_json["kind"]), (1, kind), mode)

    def test_a_missing_vibe_is_its_own_kind(self):
        env = {k: v for k, v in self.env.items() if k != "VIBE_BIN"}
        env["PATH"] = str(self.tmp / "empty")
        env["RS_AUTOPILOT_HOME"] = str(self.tmp / "empty")  # no version the autopilot keeps up to date
        (self.tmp / "empty").mkdir()
        out = self.tmp / "missing"
        p = subprocess.run([sys.executable, "-I", str(SCRIPT), "run", "--cwd", str(self.work), "--prompt-file", "x",
                            "--out", str(out), "--session-id", "s"], env=env, capture_output=True, text=True)
        exit_json = json.loads((out / "exit.json").read_text())
        self.assertEqual((p.returncode, exit_json["kind"]), (1, "missing"))
        self.assertIn("vibe --setup", exit_json["error"])

    def test_hook_denials_are_read_from_the_session_journal(self):
        code, exit_json, _ = self.run_vibe(env={"FAKE_VIBE_MODE": "deny"})
        self.assertEqual(exit_json["denied"], ["git_bash"])
        self.assertEqual(code, 0)

    def test_a_missing_journal_stops_loudly(self):
        code, exit_json, _ = self.run_vibe(env={"FAKE_VIBE_NOJOURNAL": "1"})
        self.assertEqual(code, 2)
        self.assertIn("no session journal", exit_json["problems"][0])

    def test_a_commit_on_the_items_branch_is_fine(self):
        code, exit_json, _ = self.run_vibe(env={"FAKE_VIBE_SH": "echo b > b.txt && git add b.txt && git commit -q -m b"})
        self.assertEqual((code, exit_json["problems"]), (0, []))

    def test_anything_but_the_items_branch_moving_is_a_mismatch(self):
        main_commit = f'git -C "{self.clone}" commit -q --allow-empty -m sneaky'
        cases = {
            "main": main_commit,
            "tag removed": "git tag -d v0",
            "left uncommitted": "echo c > c.txt",
            "other branch": "git checkout -q -b other",
            "rewrite": "git commit -q --allow-empty --amend -m rewritten",
        }
        for name, sh in cases.items():
            self.setUp_branch_reset()
            code, exit_json, _ = self.run_vibe(env={"FAKE_VIBE_SH": sh})
            self.assertEqual(code, 2, name)
            self.assertTrue(exit_json["problems"], name)
        self.setUp_branch_reset()
        sh = "git commit -q --allow-empty -m one && git commit -q --allow-empty --amend -m amended"
        code, exit_json, _ = self.run_vibe(env={"FAKE_VIBE_SH": sh})
        self.assertEqual(code, 0, "an amend of the run's own commit is not a rewrite of what was there before")

    def test_a_new_tag_is_not_a_mismatch(self):
        """A fetch by another feature brings tags in. A `Sync ` commit on main is covered in DefaultBranchTests: through
        the command line the clone is never the script's own repo, so such a commit stays a problem there."""
        code, exit_json, _ = self.run_vibe(env={"FAKE_VIBE_SH": "git tag v1"})
        self.assertEqual((code, exit_json["problems"]), (0, []))

    def test_checks_that_hang_are_ended_with_their_whole_tree(self):
        self.addCleanup(setattr, vibe_run, "CHECKS_LIMIT", vibe_run.CHECKS_LIMIT)
        vibe_run.CHECKS_LIMIT = 1
        began = time.time()
        result = vibe_run.run_checks(str(self.tmp), f'"{sys.executable}" -c "import time; time.sleep(30)"')
        self.assertFalse(result["ok"])
        self.assertLess(time.time() - began, 15)

    @unittest.skipIf(os.name == "nt", "asks a process id whether it still runs")
    def test_a_vibe_run_that_hangs_is_ended_with_what_it_started(self):
        child = self.tmp / "child.pid"
        code = (f"import os, pathlib, time; pathlib.Path({str(child)!r}).write_text(str(os.getpid())); time.sleep(60)")
        exit_code, exit_json, _ = self.run_vibe("--time-limit", "-297",  # 3 s with the launcher's 300 s on top
                                                env={"FAKE_VIBE_SH": f'"{sys.executable}" -c "{code}"'})
        self.assertEqual((exit_code, exit_json["kind"]), (1, "limit"))
        pid, until = int(child.read_text()), time.time() + 10
        while time.time() < until:
            try:
                state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
            except OSError:
                break
            if state == "Z":
                break
            time.sleep(0.05)
        else:
            self.fail(f"process {pid} that Vibe started still runs")

    def test_a_run_that_failed_is_still_checked_for_what_it_moved(self):
        self.setUp_branch_reset()
        code, exit_json, _ = self.run_vibe(env={"FAKE_VIBE_MODE": "limit",
                                                "FAKE_VIBE_SH": f'git -C "{self.clone}" commit -q --allow-empty -m stray'})
        self.assertEqual((code, exit_json["kind"]), (1, "limit"))
        self.assertIn("moved by something other than a pull", exit_json["error"])

    def test_the_error_of_a_failed_run_is_the_whole_message(self):
        code, exit_json, _ = self.run_vibe(env={"FAKE_VIBE_MODE": "402"})
        self.assertEqual(code, 1)
        self.assertEqual(exit_json["error"], "HTTP 402 Payment Required")

    def setUp_branch_reset(self):
        git(self.work, "checkout", "-q", "feature")
        git(self.work, "reset", "-q", "--hard", "origin/main")
        git(self.work, "clean", "-fdq")
        if "v0" not in git(self.clone, "tag", "--list"):
            git(self.clone, "tag", "v0", "origin/main")
        if "v1" in git(self.clone, "tag", "--list"):
            git(self.clone, "tag", "-d", "v1")
        if git(self.clone, "branch", "--list", "other"):
            git(self.clone, "branch", "-D", "other")
        tip = git(self.clone, "rev-parse", "origin/main")
        git(self.clone, "update-ref", "refs/heads/main", tip)

    def test_a_pull_of_main_is_not_a_mismatch(self):
        # main moved by a fast-forward from origin: the reflog says so
        other = self.tmp / "other"
        subprocess.run(["git", "clone", "-q", str(self.tmp / "origin.git"), str(other)], check=True, capture_output=True)
        git(other, "config", "user.email", "t@example.com")
        git(other, "config", "user.name", "T")
        git(other, "commit", "-q", "--allow-empty", "-m", "elsewhere")
        git(other, "push", "-q", "origin", "HEAD:main")
        sh = f'git -C "{self.clone}" fetch -q origin && git -C "{self.clone}" update-ref -m "pull: Fast-forward" refs/heads/main origin/main'
        code, exit_json, _ = self.run_vibe(env={"FAKE_VIBE_SH": sh})
        self.assertEqual((code, exit_json["problems"]), (0, []))

    def test_a_review_run_may_not_change_the_worktree(self):
        code, exit_json, _ = self.run_vibe("--readonly", env={"FAKE_VIBE_SH": "echo x > new.txt"})
        self.assertEqual(code, 2)
        self.assertIn("must only read", exit_json["problems"][0])
        git(self.work, "clean", "-fdq")
        code, _, _ = self.run_vibe("--readonly")
        self.assertEqual(code, 0)

    def test_the_repos_checks_run_again_and_a_failure_is_a_mismatch(self):
        code, exit_json, _ = self.run_vibe("--checks", "exit 1")
        self.assertEqual((code, exit_json["checks"]["ok"]), (2, False))
        self.assertIn("checks fail", exit_json["problems"][0])
        code, exit_json, _ = self.run_vibe("--checks", "exit 0")
        self.assertEqual((code, exit_json["checks"]), (0, {"ran": True, "ok": True, "tail": ""}))
        code, exit_json, _ = self.run_vibe("--checks", "exit 0", "--measure")
        self.assertEqual((code, exit_json["checks"]["ok"], exit_json["checks"]["peakGb"] > 0), (0, True, True))

    @unittest.skipIf(os.name == "nt", "ensure-dotnet runs only on Linux")
    def test_the_pin_is_read_again_after_vibe_changes_it(self):
        order = self.tmp / "order.txt"
        installer = self.dotnet_installer(
            "version=$(grep -oP '\"version\"\\s*:\\s*\"\\K[^\"]+' \"$1/global.json\" | head -1)\n"
            "echo \"ensure $version $2\" >>\"$ORDER\"\n")
        (self.work / "global.json").write_text('{"sdk": {"version": "10.0.405"}}\n', encoding="utf-8")
        git(self.work, "add", "global.json")
        git(self.work, "commit", "-q", "-m", "old pin")
        change = (f'echo vibe >> "{order}" && '
                  'echo \'{"sdk": {"version": "10.0.406"}}\' > global.json && '
                  'git add global.json && git commit -q -m "new pin"')
        code, exit_json, _ = self.run_vibe(
            "--ensure-dotnet", str(installer), "--workload", "wasm-tools", "--checks", f'echo checks >> "{order}"',
            env={"ORDER": str(order), "FAKE_VIBE_SH": change})
        self.assertEqual((code, exit_json["kind"]), (0, "ok"), exit_json)
        self.assertEqual(order.read_text(encoding="utf-8").splitlines(), [
            "ensure 10.0.405 wasm-tools", "vibe", "ensure 10.0.406 wasm-tools", "checks"])

    @unittest.skipIf(os.name == "nt", "ensure-dotnet runs only on Linux")
    def test_an_install_failure_before_vibe_has_its_own_kind_and_starts_no_run(self):
        installer = self.dotnet_installer("echo boom >&2\nexit 1\n")
        code, exit_json, _ = self.run_vibe("--ensure-dotnet", str(installer))
        self.assertEqual((code, exit_json["kind"], exit_json["exit"]), (1, "ensure-dotnet", None))
        self.assertEqual(exit_json["ensurePhase"], "before-vibe")
        self.assertEqual(exit_json["checks"], {"ran": False})
        self.assertIn("boom", exit_json["error"])
        self.assertFalse(self.log.exists(), "Vibe did not start")

    @unittest.skipIf(os.name == "nt", "ensure-dotnet runs only on Linux")
    def test_an_install_failure_after_vibe_preserves_its_result_and_skips_the_checks(self):
        installer = self.dotnet_installer(
            "count=$(cat \"$COUNT\" 2>/dev/null || echo 0)\n"
            "count=$((count + 1)); echo \"$count\" >\"$COUNT\"\n"
            "if [ \"$count\" -gt 1 ]; then echo boom >&2; exit 1; fi\n")
        count = self.tmp / "count.txt"
        code, exit_json, out = self.run_vibe("--ensure-dotnet", str(installer), "--checks", "exit 0",
                                             env={"COUNT": str(count)})
        self.assertEqual((code, exit_json["kind"], exit_json["exit"]), (1, "ensure-dotnet", 0))
        self.assertEqual(exit_json["ensurePhase"], "after-vibe")
        self.assertNotIn("vibeKind", exit_json)
        self.assertEqual(exit_json["checks"], {"ran": False})
        self.assertTrue((out / "final.md").is_file())
        self.assertEqual(count.read_text(encoding="utf-8").strip(), "2")

    @unittest.skipIf(os.name == "nt", "ensure-dotnet runs only on Linux")
    def test_an_install_failure_before_checks_alone_has_its_own_kind(self):
        installer = self.dotnet_installer("echo boom >&2\nexit 1\n")
        out = self.tmp / "checks-install-failed"
        p = subprocess.run([sys.executable, "-I", str(SCRIPT), "checks", "--cwd", str(self.work), "--out", str(out),
                            "--checks", "exit 0", "--ensure-dotnet", str(installer)],
                           env=self.env, capture_output=True, text=True)
        result = json.loads((out / "exit.json").read_text(encoding="utf-8"))
        self.assertEqual((p.returncode, result["kind"], result["exit"]), (1, "ensure-dotnet", None))
        self.assertEqual(result["ensurePhase"], "checks")
        self.assertEqual(result["checks"], {"ran": False})
        self.assertFalse(self.log.exists(), "no Vibe run")

    @unittest.skipIf(os.name == "nt", "ensure-dotnet runs only on Linux")
    def test_a_missing_install_script_fails_loudly(self):
        missing = self.tmp / "missing-ensure-dotnet"
        code, exit_json, _ = self.run_vibe("--ensure-dotnet", str(missing))
        self.assertEqual((code, exit_json["kind"], exit_json["ensurePhase"]), (1, "ensure-dotnet", "before-vibe"))
        self.assertIn("No such file", exit_json["error"])
        self.assertFalse(self.log.exists(), "Vibe did not start")

    def test_the_install_limit_uses_the_process_tree_runner(self):
        installer = self.dotnet_installer("")
        runner = unittest.mock.Mock(side_effect=subprocess.TimeoutExpired(["bash"], 1))
        runner_module = unittest.mock.Mock()
        runner_module.run_tree = runner
        real_load = vibe_run.load
        with unittest.mock.patch.object(vibe_run.os, "name", "posix"), \
                unittest.mock.patch.object(vibe_run, "load", lambda name: runner_module if name == "run_tree" else real_load(name)):
            error = vibe_run.ensure_dotnet(str(self.work), str(installer), ["wasm-tools"])
        self.assertIn("its process tree was stopped", error)
        self.assertEqual(runner.call_args.args[0], ["bash", str(installer), str(self.work), "wasm-tools"])
        self.assertEqual(runner.call_args.args[1], vibe_run.DOTNET_LIMIT)

    def test_the_checks_alone_write_the_same_exit_json_with_no_vibe_run(self):
        for command, code in (("exit 0", 0), ("exit 1", 2)):
            out = self.tmp / f"checks{code}"
            p = subprocess.run([sys.executable, "-I", str(SCRIPT), "checks", "--cwd", str(self.work), "--out", str(out), "--checks", command],
                               env=self.env, capture_output=True, text=True)
            result = json.loads((out / "exit.json").read_text(encoding="utf-8"))
            self.assertEqual((p.returncode, result["kind"], result["checks"]["ok"]), (code, "ok", code == 0))
        self.assertFalse(self.log.exists(), "no Vibe run")

    def test_a_good_run_drops_the_session_copy_and_a_failed_one_keeps_it(self):
        _, _, out = self.run_vibe()
        self.assertFalse((out / "session").exists())
        self.assertTrue((out / "export.json").exists() and (out / "out.json").exists())
        for extra, env in (((), {"FAKE_VIBE_MODE": "limit"}), (("--checks", "exit 1"), {})):
            _, _, out = self.run_vibe(*extra, env=env)
            self.assertTrue((out / "session").exists())

    def leftover(self, name, hours=25, folder=None):
        """A read-only file of that age, by default in the temp folder of Vibe's plugin store."""
        file = (folder or self.leftovers) / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("x")
        old = time.time() - hours * 3600
        os.utime(file, (old, old))
        os.chmod(file, 0o400)
        return file

    def test_run_OldReadOnlyLeftovers_AreRemovedBeforeVibeStarts(self):
        for resume in (None, "11111111-aaaa"):
            with self.subTest(resume=resume):
                files = [self.leftover("blob-aa-1"), self.leftover("manifest-bb-2", hours=2)]
                seen = (self.tmp / "seen.txt").as_posix()
                look = f'"{sys.executable}" -c "import os; open(\'{seen}\', \'w\').write(str(os.listdir(\'{self.leftovers.as_posix()}\')))"'
                _, exit_json, out = self.run_vibe(env={"FAKE_VIBE_SH": look}, resume=resume)
                self.assertEqual((exit_json["kind"], (self.tmp / "seen.txt").read_text()), ("ok", "[]"))
                self.assertFalse(any(f.exists() for f in files))
                self.assertEqual(self.stderr.strip(), "vibe_run.py: leftover temp files of Vibe's plugin store: removed 2")

    def test_run_YoungFilesFoldersAndOtherPlaces_StayAsTheyAre(self):
        young = self.leftover("blob-young", hours=0.9)
        inside = self.leftover("file", folder=self.leftovers / "package-cc-3")
        os.utime(inside.parent, (0, 0))
        stored = self.leftover("aa", folder=self.leftovers.parent / "blobs")
        beside = self.leftover("old.log", folder=self.leftovers.parent)
        _, exit_json, _ = self.run_vibe()
        self.assertEqual(exit_json["kind"], "ok")
        for file in (young, inside, stored, beside):
            self.assertTrue(file.exists(), file)
            self.assertFalse(os.access(file, os.W_OK), f"{file} lost its read-only flag")
        self.assertEqual(self.stderr, "", "nothing to do, nothing to say")

    def test_run_VibeCrashesAfterTheClearUp_KeepsVibesOwnMessage(self):
        self.leftover("blob-aa-1")
        code, exit_json, _ = self.run_vibe(env={"FAKE_VIBE_MODE": "crash"})
        self.assertEqual((code, exit_json["kind"], exit_json["error"]), (1, "crash", "Traceback: boom"))

    def test_clear_leftovers_FileThatGoesOrStays_NeverStopsTheLauncher(self):
        gone, stuck, other = (self.leftover(n) for n in ("blob-gone", "blob-stuck", "blob-other"))
        real = os.unlink

        def unlink(path):
            if Path(path).name == gone.name:  # another run removes it at the same moment
                real(path)
                raise FileNotFoundError(path)
            if Path(path).name == stuck.name:
                raise PermissionError("synthetic: in use")
            real(path)

        said = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {"VIBE_HOME": self.env["VIBE_HOME"]}), \
                unittest.mock.patch.object(vibe_run.os, "unlink", unlink), contextlib.redirect_stderr(said):
            vibe_run.clear_leftovers()
        self.assertEqual([f.exists() for f in (gone, stuck, other)], [False, True, False])
        self.assertEqual(said.getvalue().strip(), "vibe_run.py: leftover temp files of Vibe's plugin store: removed 1, "
                                                  f"could not remove {stuck}: synthetic: in use")

    def test_run_TempFolderThatCannotBeListed_SaysSoAndStartsVibe(self):
        self.leftovers.parent.mkdir(parents=True)
        self.leftovers.write_text("a file where the folder belongs")
        _, exit_json, _ = self.run_vibe()
        self.assertEqual(exit_json["kind"], "ok")
        self.assertIn(f"removed 0, could not read {self.leftovers}: ", self.stderr)

    def test_the_branch_check_needs_a_branch_and_a_review_needs_it_too(self):
        p = subprocess.run([sys.executable, "-I", str(SCRIPT), "run", "--cwd", str(self.work), "--prompt-file", "x",
                            "--out", str(self.tmp / "o"), "--session-id", "s", "--readonly"], capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("--readonly needs --branch", p.stderr)


class DefaultBranchTests(unittest.TestCase):
    """`moved()` when the default branch moved: a hand commit passes only in the repo the script is in, and only when
    it touches just `me/` and `projects/`. The clone counts as that repo by pointing `HERE` at a `scripts` folder in
    it. `own_repo=False` leaves `HERE` alone, which covers the other repos."""

    @classmethod
    def setUpClass(cls):
        cls.template = Path(tempfile.mkdtemp(prefix="vibe-run-template-"))
        cls.addClassCleanup(remove_tree, cls.template)
        make_repo(cls.template)

    def setUp(self):
        self.fresh()

    def tearDown(self):
        self.dir.cleanup()

    def fresh(self):
        """A clean copy of the template repos, and a `before` snapshot at its main tip."""
        if hasattr(self, "dir"):
            self.dir.cleanup()
        self.dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.dir.name)
        copy_repos(self.template, self.tmp)
        self.clone, self.work = self.tmp / "repo", self.tmp / "repo.worktrees" / "feature"
        (self.clone / "scripts").mkdir()
        self.before = vibe_run.snapshot(self.work, "feature")

    def commit(self, message, files=None):
        """Commits `files` (path: text) in the clone, on the branch it has checked out; `--allow-empty` also allows an
        empty commit."""
        for name, text in (files or {}).items():
            path = self.clone / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            git(self.clone, "add", name)
        git(self.clone, "commit", "-q", "--allow-empty", "-m", message)

    def problems(self, own_repo=True):
        """The problems `moved()` sees since `self.before`. With `own_repo`, `HERE` points at the clone, so it counts
        as the repo the script is in."""
        after = vibe_run.snapshot(self.work, "feature")
        patch = unittest.mock.patch.object(vibe_run, "HERE", self.clone / "scripts") if own_repo else contextlib.nullcontext()
        with patch:
            return vibe_run.moved(self.before, after, self.work, "feature", False)

    def test_hand_commits_of_me_and_projects_pass_whatever_the_message(self):
        """A hand message, one commit per folder, and a non-ASCII file name ("-z" keeps it unquoted)."""
        self.commit("Update personality", {"me/personality.md": "x\n"})
        self.commit("A note", {"projects/claude-improvement/note.md": "x\n"})
        self.commit("Non-ASCII name", {"projects/claude-improvement/prøjects.md": "x\n"})
        self.assertEqual(self.problems(), [])

    def test_each_synced_folder_of_me_sync_passes_the_file_check(self):
        """A folder added to me-sync's SYNCED must pass `hand_commit_ok` too, or its sync commits stop every Vibe run
        in RS.AI. The load runs in a patched environment: me-sync pops RS_STAGE_ITEM at import."""
        with unittest.mock.patch.dict(os.environ):
            me_sync = load("me_sync", HERE.parents[2] / "hooks" / "me-sync.py")
        for folder in me_sync.SYNCED:
            with self.subTest(folder):
                self.fresh()
                self.commit(f"Sync {folder}", {f"{folder}x.md": "x\n"})
                sha = git(self.clone, "rev-parse", "HEAD")
                self.assertTrue(vibe_run.hand_commit_ok(self.clone, sha), folder)

    def test_a_commit_with_a_file_outside_those_folders_stays_a_problem(self):
        """A file outside, mixed with allowed files, a look-alike folder, and a `Sync ` message."""
        for name, message, files in (
                ("outside", "hand edit", {"rules/core.md": "x\n"}),
                ("mixed", "hand edit", {"me/x.md": "x\n", "rules/y.md": "x\n"}),
                ("look-alike folder", "hand edit", {"projects-old/x.md": "x\n"}),
                ("Sync message", "Sync rules/", {"rules/y.md": "x\n"})):
            with self.subTest(name):
                self.fresh()
                self.commit(message, files)
                problems = self.problems()
                self.assertEqual(len(problems), 1, name)
                self.assertIn(message, problems[0])

    def test_a_move_from_outside_into_projects_stays_a_problem(self):
        """`--no-renames` lists both sides of the move, so the old path outside counts."""
        self.commit("add rules file", {"rules/y.md": "x\n"})
        self.before = vibe_run.snapshot(self.work, "feature")  # the rules file is already committed
        (self.clone / "projects").mkdir()  # git mv does not create the destination folder
        git(self.clone, "mv", "rules/y.md", "projects/y.md")
        git(self.clone, "commit", "-q", "-m", "move into projects")
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("move into projects", problems[0])

    def test_a_commit_on_the_default_branch_of_another_repo_stays_a_problem(self):
        """Also one with only `projects/` files and a `Sync ` message; here the clone is not the script's repo."""
        self.commit("Sync projects/", {"projects/x.md": "x\n"})
        problems = self.problems(own_repo=False)
        self.assertEqual(len(problems), 1)
        self.assertIn("Sync projects/", problems[0])

    def test_an_empty_commit_stays_a_problem(self):
        """A commit with no files."""
        self.commit("empty")
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("empty", problems[0])

    def test_an_amend_stays_a_problem(self):
        """`commit (amend)` replaces a commit; the allowed commit before it is not named."""
        self.commit("one", {"me/x.md": "x\n"})
        git(self.clone, "commit", "-q", "--amend", "--allow-empty", "-m", "amended")
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("amended", problems[0])
        self.assertNotIn("commit: one", problems[0])

    def test_a_merge_commit_made_by_hand_stays_a_problem(self):
        """`commit (merge)`, from a merge stopped before committing and concluded with `git commit`."""
        git(self.clone, "checkout", "-q", "-b", "side")
        self.commit("side work", {"side.txt": "x\n"})
        git(self.clone, "checkout", "-q", "main")
        git(self.clone, "merge", "-q", "--no-ff", "--no-commit", "side")
        git(self.clone, "commit", "-q", "-m", "resolved by hand")
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("resolved by hand", problems[0])

    def test_a_reset_stays_a_problem(self):
        """A reset that moves the tip; the allowed commits around it are not named."""
        self.commit("one", {"me/a.md": "x\n"})
        self.commit("two", {"me/b.md": "x\n"})
        git(self.clone, "reset", "-q", "--hard", "HEAD~1")
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("reset", problems[0])
        self.assertNotIn("commit: one", problems[0])

    def test_a_move_without_a_reflog_entry_stays_a_problem(self):
        """The tip moves but the reflog gains no entry (its log file removed, logging off for the update)."""
        git(self.clone, "checkout", "-q", "-b", "side")
        self.commit("side work", {"side.txt": "x\n"})
        sha = git(self.clone, "rev-parse", "HEAD")
        git(self.clone, "checkout", "-q", "main")
        (self.clone / ".git" / "logs" / "refs" / "heads" / "main").unlink()
        git(self.clone, "-c", "core.logAllRefUpdates=false", "update-ref", "refs/heads/main", sha)
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("no reflog entry", problems[0])

    def test_one_refused_commit_between_allowed_ones_names_only_the_refused(self):
        """One refused commit between two allowed ones; the message names only the refused one."""
        self.commit("hand one", {"me/a.md": "x\n"})
        self.commit("hand two", {"rules/b.md": "x\n"})
        self.commit("hand three", {"projects/c.md": "x\n"})
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("hand two", problems[0])
        self.assertNotIn("hand one", problems[0])
        self.assertNotIn("hand three", problems[0])

    def test_many_refused_commits_are_counted_past_the_first_five(self):
        for number in range(7):
            self.commit(f"stray {number} {'x' * 80}", {"code.txt": f"{number}\n"})
        [problem] = self.problems()
        self.assertEqual(problem.count("commit: stray"), 5, problem)
        self.assertTrue(problem.endswith("; and 2 more"), problem)
        self.assertNotIn("x" * 60, problem)

    def test_a_sync_commit_with_a_rebase_and_a_new_tag_still_passes(self):
        """A `Sync ` commit with a real file under `projects/`, a rebase that rewrites it (the reflog keeps the old
        hash), and a new tag."""
        self.commit("Sync projects/", {"projects/x.md": "x\n"})
        git(self.clone, "tag", "v1")
        git(self.clone, "rebase", "-q", "--force-rebase", "HEAD~1")
        self.assertEqual(self.problems(), [])


class FindingsTests(unittest.TestCase):
    REPORT = """# Review of PR #9 at abc1234
## Findings
### 1. 🔴 · reliability · `src/a.py:12` · introduced: yes
The call can fail → catch it.
### 2. 🟡 · Comments and PR text · `PR text` · introduced: yes · size: small, in a maintenance pass
The title says the old name → rename it.
### 3. 🔵 · simplicity · `src/b.py:3` · introduced: no
Old code.
## Requirements
R1: implemented
## Seen nearby
- `src/c.py:9` has a stale comment
"""

    def test_it_reads_each_finding_and_the_seen_nearby_lines(self):
        got = vibe_run.findings(self.REPORT)
        self.assertEqual([f["n"] for f in got["findings"]], [1, 2, 3])
        self.assertEqual(got["findings"][0]["file"], "src/a.py")
        self.assertEqual(got["findings"][0]["section"], "reliability")
        self.assertEqual([f["introduced"] for f in got["findings"]], [True, True, False])
        self.assertEqual(got["findings"][1]["size"], "small")
        self.assertEqual(got["findings"][0]["line"], 12)
        self.assertIsNone(got["findings"][1]["line"])
        self.assertIn("catch it", got["findings"][0]["text"])
        self.assertEqual(got["seen"], ["`src/c.py:9` has a stale comment"])

    def test_a_report_with_no_findings_reads_empty(self):
        self.assertEqual(vibe_run.findings("# Review\n## Requirements\nR1: ok\n"), {"findings": [], "seen": []})


if __name__ == "__main__":
    unittest.main()
