"""Tests for hooks/me-sync.py: two clones of one bare repo play two PCs, each with its own home folder.

ME_SYNC_HOOKS may name another folder with me-sync.py and sync-rules.py, to run these tests
against an older version of the scripts.
"""

import http.server
import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from git_fixture import copy_repos, remove_tree, turn_off_git_maintenance  # noqa: E402

turn_off_git_maintenance()
HOOKS = Path(os.environ.get("ME_SYNC_HOOKS") or Path(__file__).resolve().parent.parent)
SECRETS_HOOK = Path(__file__).resolve().parent.parent / "check-hardcoded-secrets.py"
ABOUT = "# About me\n\n- Line one.\n- Line two.\n"
PLAN = "# Plan\n\n- Move the site.\n"
# Built from pieces, like run_secrets_fixtures.py, so no scanner takes this file for a leak.
PASSWORD_LINE = "- Password: q7Zk2LmP" + "9xRtW3vN\n"
BIG_IMAGE = b"\xff\xd8\xff" + b"\0" * 1_000_000


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout.strip()


def load_me_sync():
    spec = importlib.util.spec_from_file_location("me_sync_under_test", HOOKS / "me-sync.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.OFF_SWITCH = HOOKS / "no-off-switch"  # the tests run also where this checkout has the sync turned off
    return module


class Unauthorized(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="test"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


class MeSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """The origin, its two clones and their home folders, built once: each test gets a copy of its own."""
        cls.template = Path(tempfile.mkdtemp(prefix="rs-me-sync-template-"))
        cls.addClassCleanup(remove_tree, cls.template)
        origin = cls.template / "origin.git"
        git(cls.template, "init", "-q", "--bare", "-b", "main", str(origin))
        seed = cls.new_repo(cls.template, "seed")
        git(seed, "remote", "add", "origin", str(origin))
        git(seed, "push", "-q", "-u", "origin", "main")
        remove_tree(seed)
        for name in ("a", "b"):
            repo = cls.template / name
            git(cls.template, "clone", "-q", str(origin), str(repo))
            cls.identity(repo)
            (cls.template / f"home-{name}" / ".claude").mkdir(parents=True)
            (cls.template / f"home-{name}" / ".rs-ai").mkdir()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-me-sync-test-"))
        self.addCleanup(remove_tree, self.tmp)
        copy_repos(self.template, self.tmp)
        self.origin = self.tmp / "origin.git"
        self.a, self.home_a = self.tmp / "a", self.tmp / "home-a"
        self.b, self.home_b = self.tmp / "b", self.tmp / "home-b"

    @classmethod
    def new_repo(cls, folder: Path, name: str) -> Path:
        repo = folder / name
        git(folder, "init", "-q", "-b", "main", str(repo))
        cls.identity(repo)
        (repo / "hooks").mkdir()
        for script in ("me-sync.py", "sync-rules.py"):
            shutil.copy2(HOOKS / script, repo / "hooks" / script)
        shutil.copy2(SECRETS_HOOK, repo / "hooks" / SECRETS_HOOK.name)
        (repo / "scripts").mkdir()
        shutil.copy2(HOOKS.parent / "scripts" / "run_tree.py", repo / "scripts" / "run_tree.py")
        cls.edit(repo, "me/about.md", ABOUT)
        cls.edit(repo, "README.md", "Read me.\n")
        cls.edit(repo, ".gitignore", "__pycache__/\n")
        cls.commit_all(repo, "Seed")
        return repo

    @staticmethod
    def identity(repo: Path) -> None:
        git(repo, "config", "user.name", "Test")
        git(repo, "config", "user.email", "test@example.invalid")

    @staticmethod
    def commit_all(repo: Path, message: str) -> None:
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", message)

    def env(self, home: Path, **extra) -> dict:
        own = {k: v for k, v in os.environ.items() if k not in ("VIBE_HOME", "CLAUDE_CONFIG_DIR")}  # this chat's folders
        return dict(own, HOME=str(home), USERPROFILE=str(home), **extra)

    def sync(self, repo: Path, home: Path, **extra) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-I", str(repo / "hooks" / "me-sync.py"), "run"],
                              capture_output=True, text=True, env=self.env(home, **extra), timeout=120)

    @staticmethod
    def status(home: Path) -> str:
        try:  # not is_file() first: a background run may delete the file in between
            return (home / ".rs-ai" / "me-sync.txt").read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""
        except PermissionError:  # Windows: the run is deleting or writing it right now
            return "(being written)"

    @staticmethod
    def terms(home: Path, text: str, encoding: str = "utf-8") -> None:
        (home / ".rs-ai" / "private-terms.txt").write_text(text, encoding=encoding)

    @staticmethod
    def edit(repo: Path, path: str, text: str) -> None:
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8", newline="\n")

    def origin_head(self) -> str:
        return git(self.origin, "rev-parse", "main")

    def origin_history(self) -> str:
        return git(self.origin, "log", "-p", "--all")

    def assert_synced(self, repo: Path, home: Path) -> None:
        result = self.sync(repo, home)
        self.assertEqual(result.returncode, 0, self.status(home) + result.stderr)
        self.assertEqual(self.status(home), "")

    def assert_stopped(self, repo: Path, home: Path, *texts: str) -> str:
        before = self.origin_head()
        result = self.sync(repo, home)
        status = self.status(home)
        self.assertEqual(result.returncode, 1, status + result.stderr)
        for text in texts:
            self.assertIn(text, status)
        self.assertEqual(self.origin_head(), before)
        return status

    def assert_skipped(self, repo: Path, home: Path, *texts: str) -> str:
        """The run succeeds, syncs a note written beside, and reports the skipped file."""
        beside = f"Beside {time.monotonic_ns()}"
        self.edit(repo, "projects/beside.md", beside + "\n")
        result = self.sync(repo, home)
        status = self.status(home)
        self.assertEqual(result.returncode, 0, status + result.stderr)
        self.assertEqual(git(self.origin, "show", "main:projects/beside.md"), beside)
        for text in ("skipped", "Everything else did sync", *texts):
            self.assertIn(text, status)
        self.assertNotIn("nothing was pushed", status)
        return status

    def write(self, repo: Path, path: str, data: bytes) -> Path:
        file = repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        return file

    def origin_files(self) -> list:
        return git(self.origin, "-c", "core.quotePath=false", "ls-tree", "-r", "--name-only", "main").splitlines()

    def script_with(self, repo: Path, old: str, new: str) -> None:
        """Change a setting in the clone's copy of me-sync.py."""
        script = repo / "hooks" / "me-sync.py"
        source = script.read_text(encoding="utf-8")
        self.assertIn(old, source)
        script.write_text(source.replace(old, new), encoding="utf-8", newline="\n")

    def test_with_the_off_switch_nothing_syncs(self):
        self.edit(self.a, "settings/me-sync.off", "off\n")
        self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
        result = self.sync(self.a, self.home_a)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("is off", result.stdout)
        self.assertEqual(git(self.origin, "show", "main:me/about.md"), ABOUT.strip())
        self.assertIn("me/about.md", git(self.a, "status", "--porcelain"))

    def test_with_the_off_switch_a_chat_start_says_nothing_of_an_old_problem(self):
        me_sync = load_me_sync()
        me_sync.OFF_SWITCH = self.a / "me" / "about.md"  # any file that is there
        me_sync.STATUS = self.home_a / "me-sync.txt"
        me_sync.STATUS.write_text("an old problem\n", encoding="utf-8")
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            me_sync.report_and_start()
        self.assertEqual(out.getvalue(), "")

    def test_change_reaches_the_other_pc(self):
        self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
        self.edit(self.a, "me/new.md", "# New\n")
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", "main"), "Sync me/")
        self.assert_synced(self.b, self.home_b)
        self.assertIn("- Line three.", (self.b / "me" / "about.md").read_text(encoding="utf-8"))
        self.assertTrue((self.b / "me" / "new.md").is_file())

    def test_commits_only_me(self):
        self.edit(self.a, "README.md", "Changed by hand.\n")
        self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(git(self.a, "show", "--name-only", "--format=", "HEAD"), "me/about.md")
        self.assertEqual(git(self.a, "status", "--porcelain"), "M README.md")

    def test_nothing_changed_pushes_nothing(self):
        before = self.origin_head()
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(self.origin_head(), before)

    def test_private_term_skips_the_file(self):
        self.terms(self.home_a, "Acme Corp\nZED\n")
        self.edit(self.a, "me/about.md", ABOUT + "- I like reading about seized ships.\n")
        self.assert_synced(self.a, self.home_a)
        self.edit(self.a, "me/about.md", ABOUT + "- I like reading about seized ships.\n- I worked at ACME  corp.\n")
        self.assert_skipped(self.a, self.home_a, "me/about.md:6", '"Acme Corp"')
        self.assertNotIn("ACME", self.origin_history())
        self.assertIn("ACME", (self.a / "me" / "about.md").read_text(encoding="utf-8"))

    def test_term_matching(self):
        me_sync = load_me_sync()
        terms = self.tmp / "terms.txt"
        terms.write_text("ZED\nCorp.\nnight shift\n\n", encoding="utf-8")
        me_sync.PRIVATE_TERMS = terms
        patterns = [pattern for _, pattern in me_sync.term_patterns()]

        def hits(text: str) -> bool:
            return any(pattern.search(text) for pattern in patterns)

        self.assertTrue(hits("the zed site"))
        self.assertFalse(hits("a seized ship"))
        self.assertTrue(hits("Corp.Internal repo"))
        self.assertFalse(hits("XCorp.transform"))
        self.assertTrue(hits("a Night  Shift number"))
        self.assertTrue(hits("a night\n  shift, wrapped"))
        self.assertFalse(hits("midnight shifts"))

    def test_waits_when_not_on_main_with_me_changes(self):
        git(self.a, "switch", "-q", "-c", "feature")
        self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
        before = git(self.a, "rev-parse", "HEAD")
        self.assert_stopped(self.a, self.home_a, "waits", "on branch feature")
        self.assertEqual(git(self.a, "rev-parse", "HEAD"), before)

    def test_quiet_on_another_branch_without_me_changes(self):
        git(self.a, "switch", "-q", "-c", "feature")
        self.assert_synced(self.a, self.home_a)

    @staticmethod
    def clean_filter(repo: Path, pattern: str, command: str) -> None:
        """git runs `command` on each file that matches `pattern` while it reads it, so a test can
        change the files at exactly that moment."""
        (repo / ".git" / "info" / "attributes").write_text(f"{pattern} filter=test\n", encoding="utf-8")
        git(repo, "config", "filter.test.clean", command)
        git(repo, "config", "filter.test.required", "true")

    def test_temp_file_gone_during_add_does_not_stop_the_sync(self):
        self.edit(self.a, "me/a.md", "# A\n")
        self.edit(self.a, "projects/z.md.tmp.1.ab", "half written\n")
        self.clean_filter(self.a, "a.md", "cat && rm -f projects/z.md.tmp.1.ab")
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(git(self.origin, "show", "main:me/a.md"), "# A")
        self.assertNotIn("z.md.tmp", self.origin_history())

    def test_temp_file_as_only_change_gone_before_the_commit_makes_no_commit(self):
        self.edit(self.a, "projects/z.md.tmp.1.ab", "half written\n")
        self.clean_filter(self.a, "*.tmp.*", "cat && rm -f %f")
        before = self.origin_head()
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(self.origin_head(), before)
        self.assertEqual(git(self.a, "rev-parse", "HEAD"), before)

    def test_two_temp_files_gone_in_one_run_do_not_stop_the_sync(self):
        self.edit(self.a, "projects/plan.md", PLAN)
        self.assert_synced(self.a, self.home_a)
        before = self.origin_head()
        self.edit(self.a, "projects/a.tmp.1", "half written\n")
        self.edit(self.a, "projects/b.md", "# B\n")
        # b.md goes during the first try, the temp file before the commit of the second.
        self.clean_filter(self.a, "*.tmp.*",
                          "cat && if [ -e projects/b.md ]; then rm -f projects/b.md; else rm -f %f; fi")
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(self.origin_head(), before)

    def test_add_that_keeps_failing_is_reported_after_three_tries(self):
        tries = self.tmp / "tries"
        self.edit(self.a, "me/a.md", "# A\n")
        self.clean_filter(self.a, "a.md", f'echo x >> "{tries.as_posix()}" && false')
        self.assert_stopped(self.a, self.home_a, "`git add -A", "clean filter 'test' failed")
        self.assertEqual(tries.read_text().split(), ["x"] * 3)

    def test_file_that_appears_between_tries_is_skipped_when_it_fails_the_check(self):
        self.terms(self.home_a, "Acme Corp\n")
        self.edit(self.a, "me/a.md", "# A\n")
        self.edit(self.a, "projects/z.md.tmp.1.ab", "half written\n")
        self.clean_filter(self.a, "a.md",
                          "cat && rm -f projects/z.md.tmp.1.ab && echo Acme Corp > projects/late.md")
        result = self.sync(self.a, self.home_a)
        self.assertEqual(result.returncode, 0, self.status(self.home_a) + result.stderr)
        self.assertIn("projects/late.md:1", self.status(self.home_a))
        self.assertEqual(git(self.origin, "show", "main:me/a.md"), "# A")
        self.assertNotIn("Acme", self.origin_history())

    def test_file_gone_before_the_content_check_reads_it_is_passed_over(self):
        me_sync = load_me_sync()
        me_sync.RS = self.a
        self.edit(self.a, "me/gone.md", "# Gone\n")
        self.write(self.a, "projects/binary.md", b"\xff")
        read_bytes = Path.read_bytes

        def read(file: Path) -> bytes:
            if file.name == "gone.md":
                raise FileNotFoundError(file)
            return read_bytes(file)

        with mock.patch.object(Path, "read_bytes", read):
            skipped = me_sync.check_working_tree([])
        self.assertEqual(list(skipped), ["projects/binary.md"])

    def test_rebase_conflict_is_undone(self):
        self.edit(self.a, "me/about.md", ABOUT.replace("Line one.", "Line one from A."))
        self.assert_synced(self.a, self.home_a)
        self.edit(self.b, "me/about.md", ABOUT.replace("Line one.", "Line one from B."))
        self.assert_stopped(self.b, self.home_b, "conflicts", "me/about.md")
        self.assertFalse((self.b / ".git" / "rebase-merge").exists())
        self.assertFalse((self.b / ".git" / "rebase-apply").exists())
        self.assertEqual(git(self.b, "log", "-1", "--format=%s"), "Sync me/")
        self.assertIn("from B", (self.b / "me" / "about.md").read_text(encoding="utf-8"))

    def test_rebases_on_the_other_pc(self):
        self.edit(self.a, "me/about.md", ABOUT + "- From A.\n")
        self.assert_synced(self.a, self.home_a)
        self.edit(self.b, "me/other.md", "# From B\n")
        self.assert_synced(self.b, self.home_b)
        self.assertIn("- From A.", (self.b / "me" / "about.md").read_text(encoding="utf-8"))
        self.assertEqual(git(self.origin, "show", "main:me/other.md"), "# From B")

    def test_never_pulls_changes_outside_me(self):
        self.edit(self.a, "hooks/extra.py", "print('new code')\n")
        self.commit_all(self.a, "Merged PR")
        git(self.a, "push", "-q", "origin", "main")
        self.edit(self.b, "me/about.md", ABOUT + "- From B.\n")
        self.assert_stopped(self.b, self.home_b, "outside me/ and projects/ (1 file, for example hooks/extra.py)",
                            "stays unpushed", "pull --rebase")
        self.assertFalse((self.b / "hooks" / "extra.py").exists())
        self.assertEqual(git(self.b, "log", "-1", "--format=%s"), "Sync me/")
        git(self.b, "pull", "-q", "--rebase", "origin", "main")
        self.assert_synced(self.b, self.home_b)
        self.assertIn("- From B.", git(self.origin, "show", "main:me/about.md"))

    def test_projects_change_reaches_the_other_pc(self):
        self.edit(self.a, "projects/site/plan.md", PLAN)
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", "main"), "Sync projects/")
        self.edit(self.a, "projects/site/plan.md", PLAN + "- Then the mail.\n")
        self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", "main"), "Sync me/ and projects/")
        self.assertEqual(git(self.origin, "show", "--name-only", "--format=", "main"),
                         "me/about.md\nprojects/site/plan.md")
        self.assert_synced(self.b, self.home_b)
        self.assertIn("- Then the mail.", (self.b / "projects" / "site" / "plan.md").read_text(encoding="utf-8"))

    def test_projects_change_never_brings_in_hooks(self):
        self.edit(self.a, "hooks/extra.py", "print('new code')\n")
        self.commit_all(self.a, "Merged PR")
        git(self.a, "push", "-q", "origin", "main")
        self.edit(self.b, "projects/site/plan.md", PLAN)
        self.assert_stopped(self.b, self.home_b, "waits", "hooks/extra.py", "stays unpushed")
        self.assertFalse((self.b / "hooks" / "extra.py").exists())
        self.assertEqual(git(self.b, "log", "-1", "--format=%s"), "Sync projects/")
        self.edit(self.b, "hooks/local.py", "print('local')\n")
        git(self.b, "add", "hooks/local.py")
        self.assert_stopped(self.b, self.home_b, "waits", "staged changes", "hooks/local.py")

    def test_claude_folder_in_projects_is_not_synced(self):
        self.edit(self.a, "projects/site/plan.md", PLAN)
        self.edit(self.a, "projects/site/.claude/settings.json", "{}\n")
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(git(self.origin, "show", "--name-only", "--format=", "main"), "projects/site/plan.md")
        git(self.b, "pull", "-q", "--rebase", "origin", "main")
        self.edit(self.b, "projects/site/.claude/settings.json", "{}\n")
        self.commit_all(self.b, "By hand")
        git(self.b, "push", "-q", "origin", "main")
        self.edit(self.a, "me/about.md", ABOUT + "- From A.\n")
        self.assert_stopped(self.a, self.home_a, "waits", "projects/site/.claude/settings.json")

    def test_term_in_projects_is_skipped(self):
        self.terms(self.home_a, "Acme Corp\n")
        self.edit(self.a, "projects/site/plan.md", PLAN + "- Ask Acme Corp for the DNS.\n")
        self.assert_skipped(self.a, self.home_a, "projects/site/plan.md:4", '"Acme Corp"')
        self.assertNotIn("Acme Corp", self.origin_history())

    def test_secret_in_a_synced_file_is_skipped(self):
        for path in ("projects/site/plan.md", "me/about.md"):
            with self.subTest(path=path):
                text = (self.a / path).read_text(encoding="utf-8") if (self.a / path).is_file() else PLAN
                self.edit(self.a, path, text + PASSWORD_LINE)
                self.assert_skipped(self.a, self.home_a, f"{path}:", "looks like a secret", "secret-ok")
                self.edit(self.a, path, text)
        self.assertNotIn("q7Zk2LmP", self.origin_history())
        self.edit(self.a, "projects/site/plan.md", PLAN + "- Password: in the manager\n")
        self.assert_skipped(self.a, self.home_a, "projects/site/plan.md:4")
        self.edit(self.a, "projects/site/plan.md", PLAN + "- Password: in the manager  secret-ok: a hint\n")
        self.assert_synced(self.a, self.home_a)
        self.assertIn("a hint", git(self.origin, "show", "main:projects/site/plan.md"))

    def test_secret_already_on_origin_does_not_block_other_lines(self):
        self.edit(self.b, "projects/site/plan.md", PLAN + PASSWORD_LINE)
        self.commit_all(self.b, "By hand")
        git(self.b, "push", "-q", "origin", "main")
        self.assert_synced(self.a, self.home_a)
        self.edit(self.a, "projects/site/plan.md", PLAN + PASSWORD_LINE + "- Then the mail.\n")
        self.assert_synced(self.a, self.home_a)
        self.assertIn("- Then the mail.", git(self.origin, "show", "main:projects/site/plan.md"))

    def test_incoming_rename_into_me_is_not_pulled(self):
        self.edit(self.a, "hooks/guard.py", "print('guard')\n")
        self.commit_all(self.a, "Add guard")
        git(self.a, "push", "-q", "origin", "main")
        git(self.b, "pull", "-q", "--rebase", "origin", "main")
        git(self.a, "mv", "hooks/guard.py", "me/guard.py")
        git(self.a, "commit", "-q", "-m", "Move guard")
        git(self.a, "push", "-q", "origin", "main")
        self.edit(self.b, "me/about.md", ABOUT + "- From B.\n")
        self.assert_stopped(self.b, self.home_b, "waits", "hooks/guard.py")
        self.assertTrue((self.b / "hooks" / "guard.py").is_file())

    def test_uncommitted_file_blocks_the_pull(self):
        self.edit(self.a, "me/about.md", ABOUT + "- From A.\n")
        self.assert_synced(self.a, self.home_a)
        self.edit(self.b, "README.md", "Changed by hand.\n")
        self.assert_stopped(self.b, self.home_b, "waits", "README.md")
        self.assertNotIn("From A", (self.b / "me" / "about.md").read_text(encoding="utf-8"))

    def test_never_pushes_local_commits_outside_me(self):
        self.edit(self.a, "hooks/extra.py", "print('local work')\n")
        self.commit_all(self.a, "Local hook work on main")
        self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
        self.assert_stopped(self.a, self.home_a, "waits", "unpushed commits on main", "hooks/extra.py")
        self.assertNotIn("local work", self.origin_history())

    def test_never_makes_the_first_push(self):
        empty = self.tmp / "empty.git"
        git(self.tmp, "init", "-q", "--bare", "-b", "main", str(empty))
        repo = self.new_repo(self.tmp, "fresh")
        git(repo, "remote", "add", "origin", str(empty))
        self.edit(repo, "me/about.md", ABOUT + "- Line three.\n")
        result = self.sync(repo, self.home_a)
        self.assertEqual(result.returncode, 1)
        self.assertIn("never makes the first push", self.status(self.home_a))
        self.assertEqual(git(empty, "branch", "--list"), "")

    def test_unrelated_histories_get_a_clear_line(self):
        other = self.tmp / "other.git"
        git(self.tmp, "init", "-q", "--bare", "-b", "main", str(other))
        readme_only = self.tmp / "readme-only"
        git(self.tmp, "init", "-q", "-b", "main", str(readme_only))
        self.identity(readme_only)
        self.edit(readme_only, "README.md", "Made on GitHub.\n")
        self.commit_all(readme_only, "Initial commit")
        git(readme_only, "push", "-q", str(other), "main")
        git(self.a, "remote", "set-url", "origin", str(other))
        result = self.sync(self.a, self.home_a)
        self.assertEqual(result.returncode, 1)
        self.assertIn("waits", self.status(self.home_a))
        self.assertIn("share no history", self.status(self.home_a))

    def test_term_in_an_unpushed_commit_blocks_the_push(self):
        self.edit(self.a, "me/about.md", ABOUT + "- I work at Acme Corp.\n")
        git(self.a, "commit", "-q", "-am", "By hand")
        self.terms(self.home_a, "Acme Corp\n")
        self.edit(self.a, "me/about.md", ABOUT + "- I work at a company.\n")
        commit = git(self.a, "rev-parse", "--short=7", "HEAD")
        base = git(self.a, "merge-base", "HEAD", "origin/main")
        self.assert_stopped(self.a, self.home_a, "blocked", f"me/about.md:5 in unpushed commit {commit} ",
                            f"reset --soft {base}`")
        self.assertNotIn("Acme Corp", self.origin_history())

    def test_blocked_term_fix_keeps_the_other_pcs_changes(self):
        self.edit(self.b, "me/other.md", "# From B\n")
        self.assert_synced(self.b, self.home_b)
        self.edit(self.a, "me/about.md", ABOUT + "- I work at Acme Corp.\n")
        git(self.a, "commit", "-q", "-am", "By hand")
        self.terms(self.home_a, "Acme Corp\n")
        status = self.assert_stopped(self.a, self.home_a, "blocked")
        fix = re.search(r"`git -C \"[^\"]+\" (reset --soft [0-9a-f]{40})`", status)
        self.assertIsNotNone(fix, status)
        git(self.a, *fix.group(1).split())
        self.edit(self.a, "me/about.md", ABOUT + "- I work at a company.\n")
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(git(self.origin, "show", "main:me/other.md"), "# From B")
        self.assertIn("a company", git(self.origin, "show", "main:me/about.md"))
        self.assertNotIn("Acme Corp", self.origin_history())

    def test_merge_pull_after_a_wait_still_syncs(self):
        self.edit(self.a, "hooks/extra.py", "print('new code')\n")
        self.commit_all(self.a, "Merged PR")
        git(self.a, "push", "-q", "origin", "main")
        self.edit(self.b, "me/about.md", ABOUT + "- From B.\n")
        self.assert_stopped(self.b, self.home_b, "outside me/")
        git(self.b, "-c", "pull.rebase=false", "pull", "-q", "--no-edit", "origin", "main")
        self.assertEqual(git(self.b, "rev-list", "--count", "--merges", "origin/main..HEAD"), "1")
        self.assert_synced(self.b, self.home_b)
        self.assertIn("- From B.", git(self.origin, "show", "main:me/about.md"))
        self.assertEqual(git(self.origin, "show", "main:hooks/extra.py"), "print('new code')")

    def test_term_added_while_syncing_is_not_pushed(self):
        self.terms(self.home_a, "Acme Corp\n")
        hook = self.a / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\necho '- I work at Acme Corp.' >> me/about.md\ngit add me/about.md\n",
                        newline="\n")
        self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
        self.assert_stopped(self.a, self.home_a, "blocked", '"Acme Corp"', "in unpushed commit")
        self.assertIn("Acme Corp", git(self.a, "show", "HEAD:me/about.md"))
        self.assertNotIn("Acme Corp", self.origin_history())

    def test_term_already_on_origin_is_told_once(self):
        self.edit(self.b, "me/about.md", ABOUT + "- I work at Acme Corp.\n")
        self.assert_synced(self.b, self.home_b)
        self.terms(self.home_a, "Acme Corp\n")
        self.assert_synced(self.a, self.home_a)
        self.edit(self.a, "me/about.md", ABOUT + "- I worked at Acme Corp for years.\n")
        self.assert_synced(self.a, self.home_a)
        note = 'the private term "Acme Corp" is already on GitHub in me/about.md'
        first = self.chat_start(self.a, self.home_a, "- Line three.")
        self.assertIn(note, first)
        second = self.chat_start(self.a, self.home_a, "- Line four.")
        self.assertNotIn("already on GitHub", second)

    def chat_start(self, repo: Path, home: Path, line: str) -> str:
        """Run the chat-start step, then wait until its background run pushed `line`."""
        text = (repo / "me" / "about.md").read_text(encoding="utf-8")
        self.edit(repo, "me/about.md", text + line + "\n")
        result = subprocess.run([sys.executable, "-I", str(repo / "hooks" / "me-sync.py")],
                                capture_output=True, env=self.env(home), timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.wait_for_background_run(home, lambda: line in git(self.origin, "show", "main:me/about.md"))
        return result.stdout.decode("utf-8")

    def wait_for_background_run(self, home: Path, done) -> None:
        me_sync = load_me_sync()
        me_sync.LOCK = home / ".rs-ai" / "me-sync.lock"
        deadline = time.time() + 60
        while time.time() < deadline and not done():
            time.sleep(0.2)
        while time.time() < deadline and me_sync.run_in_progress():
            time.sleep(0.2)
        self.assertTrue(done(), self.status(home))

    def test_chat_end_pushes_quietly_and_keeps_the_note_for_the_chat_start(self):
        note = self.home_a / ".rs-ai" / "me-sync-note.txt"
        note.write_text("A note for the next chat start.\n", encoding="utf-8")
        self.edit(self.a, "me/about.md", ABOUT + "- From the chat end.\n")
        result = subprocess.run([sys.executable, "-I", str(self.a / "hooks" / "me-sync.py"), "start"],
                                capture_output=True, env=self.env(self.home_a), timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.wait_for_background_run(
            self.home_a, lambda: "- From the chat end." in git(self.origin, "show", "main:me/about.md"))
        self.assertTrue(note.is_file())

    def test_status_with_any_character_reaches_the_chat(self):
        (self.home_a / ".rs-ai" / "me-sync.txt").write_text("Problem in Łódź, café.\n", encoding="utf-8")
        result = subprocess.run([sys.executable, "-I", str(self.a / "hooks" / "sync-rules.py")],
                                stdin=subprocess.DEVNULL, capture_output=True, env=self.env(self.home_a), timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Problem in Łódź, café.", result.stdout.decode("utf-8"))
        self.wait_for_background_run(self.home_a, lambda: not self.status(self.home_a))

    def test_quiet_during_a_rebase_on_another_branch(self):
        git(self.a, "switch", "-q", "-c", "other")
        self.edit(self.a, "README.md", "From other.\n")
        self.commit_all(self.a, "Other")
        git(self.a, "switch", "-q", "-c", "feature", "main")
        self.edit(self.a, "README.md", "From feature.\n")
        self.commit_all(self.a, "Feature")
        subprocess.run(["git", "-C", str(self.a), "rebase", "-q", "other"], capture_output=True)
        self.assertTrue((self.a / ".git" / "rebase-merge").exists())
        self.assert_synced(self.a, self.home_a)

    def test_askpass_is_never_used(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Unauthorized)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            git(self.a, "remote", "set-url", "origin", f"http://127.0.0.1:{server.server_port}/rs.git")
            git(self.a, "config", "credential.helper", "")
            marker = self.tmp / "askpass-used.txt"
            askpass = self.tmp / "askpass.sh"
            askpass.write_text(f"#!/bin/sh\necho used > '{marker.as_posix()}'\necho secret\n", newline="\n")
            result = self.sync(self.a, self.home_a, GIT_ASKPASS=str(askpass))
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertFalse(marker.exists())
            self.assertIn("sign in", self.status(self.home_a))
        finally:
            server.shutdown()
            server.server_close()

    def test_git_runs_without_prompts_or_optional_locks(self):
        env = load_me_sync().GIT_ENV
        self.assertEqual((env["GIT_ASKPASS"], env["SSH_ASKPASS"], env["GIT_TERMINAL_PROMPT"]), ("", "", "0"))
        self.assertEqual(env["GIT_OPTIONAL_LOCKS"], "0")
        self.assertEqual(env.get("GIT_SSH_COMMAND"), os.environ.get("GIT_SSH_COMMAND"))

    def test_non_ascii_paths_are_checked(self):
        self.edit(self.a, "me/één.md", "# Een\n")
        self.assert_synced(self.a, self.home_a)
        self.terms(self.home_a, "Acme Corp\n")
        self.edit(self.a, "me/één.md", "# Een\n- I work at Acme Corp.\n")
        self.assert_skipped(self.a, self.home_a, "me/één.md:2")
        (self.a / "me" / "één.md").unlink()
        self.edit(self.a, "me/naïve.md", "- I work at Acme Corp.\n")
        self.assert_skipped(self.a, self.home_a, "me/naïve.md:1")
        self.assertNotIn("Acme Corp", self.origin_history())

    def test_terms_file_with_a_bom_still_works(self):
        self.terms(self.home_a, "Acme Corp\n", encoding="utf-8-sig")
        self.edit(self.a, "me/about.md", ABOUT + "- I work at Acme Corp.\n")
        self.assert_skipped(self.a, self.home_a, '"Acme Corp"')

    def test_terms_file_not_in_utf8_blocks_with_a_line(self):
        self.terms(self.home_a, "Acme Corp\n", encoding="utf-16")
        self.edit(self.a, "me/about.md", ABOUT + "- I work at Acme Corp.\n")
        self.assert_stopped(self.a, self.home_a, "blocked", "is not UTF-8", "save that file as UTF-8")

    def test_binary_or_utf16_me_file_is_skipped(self):
        (self.a / "me" / "notes.md").write_text("- I work at Acme Corp.\n", encoding="utf-16")
        self.assert_skipped(self.a, self.home_a, "me/notes.md is not plain UTF-8 text")
        (self.a / "me" / "notes.md").unlink()
        self.write(self.a, "me/picture.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        self.assert_skipped(self.a, self.home_a, "me/picture.png is not plain UTF-8 text")
        self.assertNotIn("me/picture.png", self.origin_files())

    def test_image_under_projects_is_pushed(self):
        png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        (self.a / "projects" / "site").mkdir(parents=True)
        (self.a / "projects" / "site" / "screen.png").write_bytes(png)
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(git(self.origin, "show", "--name-only", "--format=", "main"), "projects/site/screen.png")

    def test_image_over_the_size_limit_is_skipped(self):
        self.write(self.a, "projects/site/screen.jpg", BIG_IMAGE)
        self.assert_skipped(self.a, self.home_a, "projects/site/screen.jpg is an image of 1,000,003 bytes")
        self.assertNotIn("projects/site/screen.jpg", self.origin_files())

    def test_webp_image_is_pushed_and_other_riff_file_is_skipped(self):
        sound = self.write(self.a, "projects/site/sound.webp", b"RIFF\x24\x00\x00\x00WAVEfmt \x00")
        self.assert_skipped(self.a, self.home_a, "projects/site/sound.webp is not plain UTF-8 text")
        sound.unlink()
        self.write(self.a, "projects/site/screen.webp", b"RIFF\x24\x00\x00\x00WEBPVP8 \x00")
        self.assert_synced(self.a, self.home_a)

    def test_file_named_as_image_but_not_one_is_skipped(self):
        (self.a / "projects" / "site").mkdir(parents=True)
        (self.a / "projects" / "site" / "screen.png").write_text("- I work at Acme Corp.\n", encoding="utf-16")
        self.assert_skipped(self.a, self.home_a, "projects/site/screen.png is not plain UTF-8 text")

    def test_every_form_the_sync_cannot_take_is_skipped_alone(self):
        self.script_with(self.a, "MAX_TEXT_BYTES = 50_000_000 ", "MAX_TEXT_BYTES = 100 ")
        self.write(self.a, "projects/site/screen.jpg", BIG_IMAGE)
        self.write(self.a, "projects/site/font.woff2", b"wOF2\x00\x01\x00\x00")
        self.edit(self.a, "projects/site/dump.md", "x\n" * 60)
        repo = self.a / "projects" / "site" / "kit"
        git(self.a, "init", "-q", str(repo))
        self.identity(repo)
        self.edit(repo, "run.py", "print('kit')\n")
        self.commit_all(repo, "Kit")
        empty = self.a / "projects" / "site" / "empty-repo"
        git(self.a, "init", "-q", str(empty))
        self.edit(empty, "run.py", "print('kit')\n")
        self.assert_skipped(self.a, self.home_a, "screen.jpg is an image of", "font.woff2 is not plain UTF-8 text",
                            "dump.md is 120 bytes, over the 100", "kit/ is a git repo of its own",
                            "empty-repo/ is a git repo of its own")
        self.assertEqual(self.origin_files(), [".gitignore", "README.md", "hooks/check-hardcoded-secrets.py",
                                               "hooks/me-sync.py", "hooks/sync-rules.py", "me/about.md",
                                               "projects/beside.md", "scripts/run_tree.py"])
        self.assert_skipped(self.a, self.home_a, "kit/ is a git repo of its own")  # and the next run still works

    def test_skipped_names_are_not_read_as_patterns(self):
        names = ("big [1].jpg", "big é 2.jpg")
        for name in names:
            self.write(self.a, f"projects/site/{name}", BIG_IMAGE)
        self.write(self.a, "projects/site/big 1.jpg", b"\xff\xd8\xff")
        self.assert_skipped(self.a, self.home_a, *names)
        self.assertIn("projects/site/big 1.jpg", self.origin_files())
        for name in names:
            self.assertNotIn(f"projects/site/{name}", self.origin_files())
            self.assertEqual((self.a / "projects" / "site" / name).read_bytes(), BIG_IMAGE)

    def test_a_skipped_file_in_a_folder_that_is_ignored_later_does_not_stop_the_sync(self):
        self.edit(self.a, "projects/site/scans/page [1].txt", "A page.\n")
        self.assert_synced(self.a, self.home_a)
        self.edit(self.a, "projects/site/.gitignore", "scans/\n")
        self.write(self.a, "projects/site/scans/page [1].txt", b"\0")
        self.edit(self.a, "projects/site/plan.md", PLAN)
        self.assert_skipped(self.a, self.home_a, "page [1].txt is not plain UTF-8 text")
        self.assertIn("projects/site/plan.md", self.origin_files())
        self.assertEqual(git(self.origin, "show", "main:projects/site/scans/page [1].txt"), "A page.")

    def test_a_skipped_file_that_is_staged_is_not_committed(self):
        self.write(self.a, "projects/site/screen.jpg", BIG_IMAGE)
        git(self.a, "add", "projects/site/screen.jpg")
        self.assert_skipped(self.a, self.home_a, "screen.jpg is an image of")
        self.assertNotIn("projects/site/screen.jpg", self.origin_files())

    def test_many_skipped_files_name_five_and_count_the_rest(self):
        for number in range(400):  # their pathspecs together are too long for a Windows command line
            self.write(self.a, f"projects/site/env/{'library' * 8}-{number:03}.bin", b"\0")
        status = self.assert_skipped(self.a, self.home_a, "400 files", "(5) ", "And 395 more.", "Fix: ")
        self.assertNotIn("(6) ", status)

    def test_moved_file_that_is_skipped_says_it_loses_its_old_path(self):
        self.edit(self.a, "projects/site/plan.md", PLAN)
        self.assert_synced(self.a, self.home_a)
        (self.a / "projects" / "site" / "plan.md").unlink()
        self.edit(self.a, "projects/site/plan2.md", PLAN + PASSWORD_LINE)
        self.assert_skipped(self.a, self.home_a, "projects/site/plan2.md:4", "moved or renamed", "loses its old path")
        self.assertNotIn("projects/site/plan.md", self.origin_files())

    def test_only_a_skipped_file_makes_no_commit(self):
        self.write(self.a, "projects/site/screen.jpg", BIG_IMAGE)
        before = self.origin_head()
        result = self.sync(self.a, self.home_a)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("skipped 1 file", self.status(self.home_a))
        self.assertEqual((self.origin_head(), git(self.a, "rev-parse", "HEAD")), (before, before))

    def test_report_goes_once_the_file_is_fixed(self):
        image = self.write(self.a, "projects/site/screen.jpg", BIG_IMAGE)
        fixes = (lambda: image.write_bytes(b"\xff\xd8\xff"), lambda: image.replace(self.tmp / "screen.jpg"),
                 image.unlink)
        for fix in fixes:
            image.write_bytes(BIG_IMAGE)
            self.assert_skipped(self.a, self.home_a, "screen.jpg")
            fix()
            self.assert_synced(self.a, self.home_a)

    def test_conflict_and_skipped_file_are_both_reported(self):
        self.edit(self.a, "me/about.md", ABOUT.replace("Line one.", "Line one from A."))
        self.assert_synced(self.a, self.home_a)
        self.edit(self.b, "me/about.md", ABOUT.replace("Line one.", "Line one from B."))
        self.write(self.b, "projects/site/screen.jpg", BIG_IMAGE)
        status = self.assert_stopped(self.b, self.home_b, "conflicts", "It also skipped 1 file", "screen.jpg")
        self.assertNotIn("Everything else did sync", status)

    def test_no_network_and_skipped_file_are_both_reported_at_once(self):
        git(self.a, "remote", "set-url", "origin", str(self.tmp / "missing.git"))
        self.write(self.a, "projects/site/screen.jpg", BIG_IMAGE)
        self.assertEqual(self.sync(self.a, self.home_a).returncode, 1)
        for text in ("fetch origin", "It also skipped 1 file", "screen.jpg", "When the rest syncs"):
            self.assertIn(text, self.status(self.home_a))

    def test_blocked_pull_and_skipped_file_are_both_reported(self):
        self.edit(self.a, "me/about.md", ABOUT + "- From A.\n")
        self.assert_synced(self.a, self.home_a)
        self.edit(self.b, "README.md", "Changed by hand.\n")
        self.write(self.b, "projects/site/screen.jpg", BIG_IMAGE)
        self.assert_stopped(self.b, self.home_b, "README.md", "commit or discard those changes",
                            "It also skipped 1 file", "screen.jpg")

    def test_skipped_change_to_a_file_on_origin_is_never_to_be_committed(self):
        self.edit(self.a, "projects/site/plan.md", PLAN)
        self.assert_synced(self.a, self.home_a)
        self.assert_synced(self.b, self.home_b)
        self.edit(self.a, "me/about.md", ABOUT + "- From A.\n")
        self.assert_synced(self.a, self.home_a)
        self.edit(self.b, "projects/site/plan.md", PLAN + PASSWORD_LINE)
        status = self.assert_stopped(self.b, self.home_b, "block the pull", "fix each skipped file",
                                     "projects/site/plan.md:4")
        self.assertNotIn("commit or discard those changes", status)

    def test_refused_file_in_an_unpushed_commit_still_blocks_the_push(self):
        self.write(self.a, "projects/site/screen.jpg", BIG_IMAGE)
        git(self.a, "add", "projects/site/screen.jpg")
        git(self.a, "commit", "-q", "-m", "By hand")
        base = git(self.a, "merge-base", "HEAD", "origin/main")
        self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
        self.assert_stopped(self.a, self.home_a, "blocked", "screen.jpg in unpushed commit", "nothing was pushed",
                            f"reset --soft {base}`")

    def test_every_chat_start_reports_a_skipped_file(self):
        self.write(self.a, "projects/site/screen.jpg", BIG_IMAGE)
        self.chat_start(self.a, self.home_a, "- Line three.")
        for line in ("- Line four.", "- Line five."):
            self.assertIn("projects/site/screen.jpg is an image of", self.chat_start(self.a, self.home_a, line))

    def test_terms_across_line_separators_are_found(self):
        self.terms(self.home_a, "Acme Corp\n")
        for text in ("- I worked at Acme\n  Corp for years.\n", "- Note I work at Acme Corp.\n",
                     "- Old\rnote: Acme Corp.\n"):
            with self.subTest(text=text):
                self.edit(self.a, "me/about.md", ABOUT + text)
                self.assert_skipped(self.a, self.home_a, '"Acme Corp"')
        self.assertNotIn("Acme", self.origin_history())

    def test_waits_during_a_merge(self):
        self.edit(self.a, "me/about.md", ABOUT.replace("Line one.", "From A."))
        git(self.a, "commit", "-q", "-am", "A")
        git(self.a, "push", "-q", "origin", "main")
        self.edit(self.b, "me/about.md", ABOUT.replace("Line one.", "From B."))
        git(self.b, "commit", "-q", "-am", "B")
        subprocess.run(["git", "-C", str(self.b), "pull", "-q", "--no-rebase", "origin", "main"], capture_output=True)
        self.assert_stopped(self.b, self.home_b, "waits", "a merge is in progress")
        self.assertNotEqual(git(self.b, "ls-files", "-u"), "")

    def test_leftover_rebase_gets_the_right_fix(self):
        self.edit(self.a, "me/about.md", ABOUT.replace("Line one.", "From A."))
        git(self.a, "commit", "-q", "-am", "A")
        git(self.a, "push", "-q", "origin", "main")
        self.edit(self.b, "me/about.md", ABOUT.replace("Line one.", "From B."))
        git(self.b, "commit", "-q", "-am", "B")
        subprocess.run(["git", "-C", str(self.b), "pull", "-q", "--rebase", "origin", "main"], capture_output=True)
        self.assertTrue((self.b / ".git" / "rebase-merge").exists())
        self.assert_stopped(self.b, self.home_b, "a rebase is in progress", "rebase --abort")

    def test_staged_move_out_of_me_waits(self):
        (self.a / "docs").mkdir()
        git(self.a, "mv", "me/about.md", "docs/about.md")
        self.assert_stopped(self.a, self.home_a, "waits", "staged changes", "docs/about.md")
        self.assertEqual(git(self.origin, "show", "main:me/about.md"), ABOUT.strip())

    def test_not_a_git_clone_gets_its_own_line(self):
        plain = self.tmp / "plain"
        shutil.copytree(self.a / "hooks", plain / "hooks")
        shutil.copytree(self.a / "scripts", plain / "scripts")
        shutil.copytree(self.a / "me", plain / "me")
        self.assertEqual(self.sync(plain, self.home_a).returncode, 1)
        self.assertIn("is not a git clone", self.status(self.home_a))

    def assert_gone(self, pid: str) -> None:
        self.assertTrue(pid.isdigit(), f"the child gave no pid: {pid!r}")
        for _ in range(50):
            listed = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
            if pid not in listed.split():
                return
            time.sleep(0.1)
        self.fail(f"the child {pid} still runs")

    @unittest.skipUnless(os.name == "nt", "reads tasklist")
    def test_a_git_that_hangs_in_a_child_ends_at_its_timeout(self):
        sync = load_me_sync()
        sync.RS, sync.GIT_TIMEOUT_SECONDS = self.a, 4
        child = f'"{Path(sys.executable).as_posix()}" -c "import os, time; print(os.getpid(), flush=True); time.sleep(60)"'
        git(self.a, "config", "alias.hang", "!" + child)
        with self.assertRaises(sync.Stop) as cm:
            sync.git("hang")
        self.assertIn("took longer than 4 s", str(cm.exception))
        self.assert_gone(cm.exception.__context__.stdout.decode().strip())

    def test_a_worktree_is_skipped(self):
        worktree = self.tmp / "a-worktree"
        git(self.a, "worktree", "add", "-q", "-b", "feature", str(worktree))
        self.edit(worktree, "me/about.md", ABOUT + "- Line three.\n")
        self.assertEqual(self.sync(worktree, self.home_a).returncode, 0)
        self.assertEqual(self.status(self.home_a), "")

    def test_network_problem_is_reported_on_the_second_run(self):
        git(self.a, "remote", "set-url", "origin", str(self.tmp / "missing.git"))
        self.assertEqual(self.sync(self.a, self.home_a).returncode, 1)
        self.assertEqual(self.status(self.home_a), "")
        self.assertEqual(self.sync(self.a, self.home_a).returncode, 1)
        self.assertIn("fetch origin", self.status(self.home_a))
        git(self.a, "remote", "set-url", "origin", str(self.origin))
        self.assert_synced(self.a, self.home_a)
        self.assertFalse((self.home_a / ".rs-ai" / "me-sync-pending.txt").exists())

    def test_leftover_lock_file_does_not_block(self):
        (self.home_a / ".rs-ai" / "me-sync.lock").write_text("left over\n")
        self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
        self.assert_synced(self.a, self.home_a)
        self.assertIn("Line three", git(self.origin, "show", "main:me/about.md"))

    def test_held_lock_makes_the_run_wait_then_sync(self):
        me_sync = load_me_sync()
        me_sync.LOCK = self.home_a / ".rs-ai" / "me-sync.lock"
        handle = me_sync.take_lock()
        self.assertIsNotNone(handle)
        self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
        before = self.origin_head()
        waiting = subprocess.Popen([sys.executable, "-I", str(self.a / "hooks" / "me-sync.py"), "run"],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env(self.home_a))
        try:
            time.sleep(3)
            self.assertIsNone(waiting.poll())
            self.assertEqual(self.origin_head(), before)
        except BaseException:
            waiting.kill()
            waiting.communicate()
            raise
        finally:
            me_sync.release(handle)
        _, stderr = waiting.communicate(timeout=60)
        self.assertEqual(waiting.returncode, 0, stderr)
        self.assertIn("Line three", git(self.origin, "show", "main:me/about.md"))
        self.assertEqual(self.status(self.home_a), "")

    def test_held_lock_ends_the_run_after_the_wait(self):
        script = self.a / "hooks" / "me-sync.py"
        source = script.read_text(encoding="utf-8")
        self.assertIn("LOCK_WAIT_SECONDS = 60\n", source)
        script.write_text(source.replace("LOCK_WAIT_SECONDS = 60\n", "LOCK_WAIT_SECONDS = 1\n"),
                          encoding="utf-8", newline="\n")
        me_sync = load_me_sync()
        me_sync.LOCK = self.home_a / ".rs-ai" / "me-sync.lock"
        handle = me_sync.take_lock()
        self.assertIsNotNone(handle)
        try:
            self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
            before = self.origin_head()
            self.assertEqual(self.sync(self.a, self.home_a).returncode, 0)
            self.assertEqual(self.origin_head(), before)
            self.assertTrue(me_sync.run_in_progress())
        finally:
            me_sync.release(handle)
            script.write_text(source, encoding="utf-8", newline="\n")
        self.assertFalse(me_sync.run_in_progress())

    @unittest.skipUnless(os.name == "nt", "the job breakaway exists on Windows only")
    def test_start_without_breakaway_leaves_one_note(self):
        me_sync = load_me_sync()
        state = self.home_a / ".rs-ai"
        me_sync.NOTICE = state / "me-sync-note.txt"
        me_sync.TOLD = state / "me-sync-told.txt"
        me_sync.LOCK = state / "me-sync.lock"
        started = []

        def fake_popen(command, creationflags=0, **kwargs):
            if creationflags & subprocess.CREATE_BREAKAWAY_FROM_JOB:
                raise PermissionError(5, "Access is denied")
            started.append(command)

        with mock.patch.object(me_sync.subprocess, "Popen", fake_popen):
            me_sync.start_run()
            me_sync.start_run()
        self.assertEqual(len(started), 2)
        notes = me_sync.NOTICE.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(notes), 1, notes)
        self.assertIn("did not let the sync start outside", notes[0])
        self.assertIn("Fix:", notes[0])

    def test_chat_start_reports_and_syncs_in_the_background(self):
        (self.home_a / ".rs-ai" / "me-sync.txt").write_text("Last problem line.\n", encoding="utf-8")
        hook = self.a / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\nsleep 4\n", newline="\n")
        self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
        result = subprocess.run([sys.executable, "-I", str(self.a / "hooks" / "sync-rules.py")],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                                env=self.env(self.home_a), timeout=60)
        self.assertNotIn("Line three", git(self.origin, "show", "main:me/about.md"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("The last sync run reported: Last problem line. A new sync run is under way", result.stdout)
        self.assertTrue((self.home_a / ".claude" / "rules" / "rs-me" / "about.md").is_file())
        deadline = time.time() + 60
        while time.time() < deadline and "Line three" not in git(self.origin, "show", "main:me/about.md"):
            time.sleep(0.2)
        while time.time() < deadline and self.status(self.home_a):
            time.sleep(0.2)
        self.assertIn("Line three", git(self.origin, "show", "main:me/about.md"))
        self.assertEqual(self.status(self.home_a), "")

    def test_copy_only_starts_no_sync(self):
        self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
        before = self.origin_head()
        result = subprocess.run([sys.executable, "-I", str(self.a / "hooks" / "sync-rules.py"), "--copy-only"],
                                capture_output=True, text=True, encoding="utf-8", env=self.env(self.home_a), timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home_a / ".claude" / "rules" / "rs-me" / "about.md").is_file())
        time.sleep(5)
        self.assertEqual(self.origin_head(), before)


class SecretLinesTests(unittest.TestCase):
    """secret_lines on a note: no git, so these run in a moment."""

    # Built from pieces, like PASSWORD_LINE.
    VALUE = "q7Zk2Lm" + "P9xR"
    TOKEN = "ghp" + "_" + "a1B2" * 9

    def setUp(self):
        self.me_sync = load_me_sync()

    def flagged(self, text: str) -> list:
        return [number for number, _ in self.me_sync.secret_lines("projects/server/notes.md", text)]

    def test_note_lines_with_a_secret_are_flagged(self):
        for line in (f"Wachtwoord: {self.VALUE}", f"- **Wachtwoord:** {self.VALUE}",
                     f"**Password**: {self.VALUE}", f"- Root password: {self.VALUE}",
                     f"Admin-wachtwoord: `{self.VALUE}`", f"API-sleutel: {self.VALUE}",
                     f"| wachtwoord | {self.VALUE} |", f"| Password | {self.VALUE} |",
                     f"Geheim: {self.VALUE}", f"De token is {self.TOKEN}"):
            with self.subTest(line=line):
                self.assertEqual(self.flagged(f"# Notes\n{line}\n"), [2])

    def test_note_lines_that_only_name_a_secret_pass(self):
        for line in ("- Wachtwoord: in de password manager", "| Wachtwoord | staat in de kluis |",
                     "- The root password is in the password manager.",
                     f"Wachtwoord: {self.VALUE}  secret-ok: an example",
                     f"De token is {self.TOKEN}  secret-ok: an example"):
            with self.subTest(line=line):
                self.assertEqual(self.flagged(f"# Notes\n{line}\n"), [])
        self.assertEqual(self.flagged(f"secret-ok: an example\nWachtwoord: {self.VALUE}\n"), [])

    def test_claude_folder_is_outside_the_synced_folders(self):
        self.assertTrue(self.me_sync.in_synced("projects/server/notes.md"))
        self.assertFalse(self.me_sync.in_synced("projects/server/.claude/settings.json"))


class StatusFileInUseTests(unittest.TestCase):
    """A chat start or a test that reads the status file must not make the run's delete or replace of it fail."""

    def setUp(self):
        self.me_sync = load_me_sync()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.me_sync.STATUS = Path(folder.name) / "me-sync.txt"
        self.me_sync.STATUS.write_text("Old problem.\n", encoding="utf-8")

    def read_briefly(self) -> None:
        """Hold the status file open for a reader for 0.15 seconds, from another thread."""
        reader = open(self.me_sync.STATUS, encoding="utf-8")
        threading.Timer(0.15, reader.close).start()

    def test_delete_waits_for_a_reader(self):
        self.read_briefly()
        self.me_sync.remove(self.me_sync.STATUS)
        self.assertEqual(self.me_sync.last_status(), "")

    def test_write_waits_for_a_reader(self):
        self.read_briefly()
        self.me_sync.write_whole(self.me_sync.STATUS, "New problem.\n")
        self.assertEqual(self.me_sync.last_status(), "New problem.")

    def test_a_file_that_stays_in_use_still_fails_loudly(self):
        def busy():
            raise PermissionError(32, "in use")
        with self.assertRaises(PermissionError):
            self.me_sync.while_busy(busy, pause=0)


if __name__ == "__main__":
    unittest.main()
