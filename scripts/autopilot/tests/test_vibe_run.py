"""Tests of scripts/vibe_run.py: the launcher the autopilot loop, `autopilot.py review` and /rs:maintain share. A fake `vibe`
(fake_vibe.py) stands in for the CLI; the git repos are temporary and synthetic."""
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
from git_fixture import copy_repos, remove_tree, turn_off_git_maintenance  # noqa: E402

turn_off_git_maintenance()
SCRIPT = HERE.parent.parent / "vibe_run.py"
spec = importlib.util.spec_from_file_location("vibe_run", SCRIPT)
vibe_run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vibe_run)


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
    path = tmp / ("vibe.cmd" if os.name == "nt" else "vibe")
    fake = str(HERE / "fake_vibe.py")
    if os.name == "nt":
        path.write_text(f'@"{sys.executable}" "{fake}" %*\r\n')
    else:
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake}" "$@"\n')
        path.chmod(0o755)
    return path


def notice(notice_id, created_ms, tool="edit"):
    """A guard denial as Vibe 3.2.7 writes it, with the tool named in `message` and in `detail.content`."""
    return {"id": notice_id, "type": "notice", "createdAt": created_ms, "message": f"Denied tool '{tool}'",
            "detail": {"kind": "hook_completed", "scope": "pre_tool", "status": "error", "content": f"Denied tool '{tool}'"}}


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

    def test_the_run_may_write_in_its_worktree_run_and_prompt_folders_the_temp_folder_and_each_allow(self):
        extra = self.tmp / "item"
        self.run_vibe("--allow", str(extra), "--allow", str(self.tmp / "notes"))
        allow = json.loads(self.log.read_text().splitlines()[0])["allow"].split(os.pathsep)
        want = [self.work, self.tmp / "run1", self.tmp, Path(tempfile.gettempdir()), extra, self.tmp / "notes"]
        self.assertEqual([os.path.normcase(a) for a in allow], [os.path.normcase(str(w.resolve())) for w in want])
        self.assertEqual(vibe_run.vibe_env({})["RS_VIBE_ALLOW"], "", "no folders: vibe/pre-tool.py denies every write")
        self.assertEqual(vibe_run.vibe_env({})["MSBUILDDISABLENODEREUSE"], "1")

    def test_a_run_compacts_earlier_than_vibe_does_by_itself(self):
        models = json.loads(vibe_run.vibe_env({})["VIBE_MODELS"])
        self.assertEqual([(m["alias"], m["auto_compact_threshold"]) for m in models], [("mistral-5-0-flash", 250_000)])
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
            "    subprocess.run([sys.executable, '-c', 'x = bytearray(300 * 2**20)'], check=True)\n"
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
                    vibe_run, "load", lambda n: Broken if patched and n == "autopilot/pc" else real(n)):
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

    def test_a_new_tag_and_a_sync_commit_on_main_are_not_a_mismatch(self):
        """A fetch by another feature brings tags in, and hooks/me-sync.py commits `Sync …` on the default branch."""
        self.setUp_branch_reset()
        sync = (f'git -C "{self.clone}" commit -q --allow-empty -m "Sync projects/" && git tag v1'
                f' && git -C "{self.clone}" rebase -q --force-rebase HEAD~1')
        code, exit_json, _ = self.run_vibe(env={"FAKE_VIBE_SH": sync})
        self.assertEqual((code, exit_json["problems"]), (0, []))

    def test_checks_that_hang_are_ended_with_their_whole_tree(self):
        self.addCleanup(setattr, vibe_run, "CHECKS_LIMIT", vibe_run.CHECKS_LIMIT)
        vibe_run.CHECKS_LIMIT = 1
        began = time.time()
        result = vibe_run.run_checks(str(self.tmp), f'"{sys.executable}" -c "import time; time.sleep(30)"')
        self.assertFalse(result["ok"])
        self.assertLess(time.time() - began, 15)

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
