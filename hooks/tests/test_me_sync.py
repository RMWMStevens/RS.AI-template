"""Tests for hooks/me-sync.py: two clones of one bare repo play two PCs, each with its own home folder.

ME_SYNC_HOOKS may name another folder with me-sync.py and sync-rules.py, to run these tests
against an older version of the scripts.
"""

import own_home  # noqa: F401  (first: the empty home of this run)

import hashlib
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
from own_home import unmarked  # noqa: E402

turn_off_git_maintenance()
HOOKS = Path(os.environ.get("ME_SYNC_HOOKS") or Path(__file__).resolve().parent.parent)
SECRETS_HOOK = Path(__file__).resolve().parent.parent / "check-hardcoded-secrets.py"
ABOUT = "# About me\n\n- Line one.\n- Line two.\n"
PLAN = "# Plan\n\n- Move the site.\n"
# Built from pieces, like run_secrets_fixtures.py, so no scanner takes this file for a leak.
PASSWORD_LINE = "- Password: q7Zk2LmP" + "9xRtW3vN\n"
BIG_IMAGE = b"\xff\xd8\xff" + b"\0" * 1_000_000


def png(size: int) -> bytes:
    """A PNG of `size` bytes: the NUL bytes keep git from changing its line endings."""
    header = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    return header + b"\0" * (size - len(header))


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
        for script in ("run_tree.py", "main_check.py"):
            shutil.copy2(HOOKS.parent / "scripts" / script, repo / "scripts" / script)
        shutil.copy2(HOOKS.parent / ".gitattributes", repo / ".gitattributes")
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
        git(repo, "config", "filter.test.clean", unmarked(command))  # these run: each names a file of this throwaway repo
        git(repo, "config", "filter.test.required", "true")

    def test_temp_file_gone_during_add_does_not_stop_the_sync(self):
        self.edit(self.a, "me/a.md", "# A\n")
        self.edit(self.a, "projects/z.md.tmp.1.ab", "half written\n")
        self.clean_filter(self.a, "a.md", "cat && DELETE-rm -f projects/z.md.tmp.1.ab")
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(git(self.origin, "show", "main:me/a.md"), "# A")
        self.assertNotIn("z.md.tmp", self.origin_history())

    def test_temp_file_as_only_change_gone_before_the_commit_makes_no_commit(self):
        self.edit(self.a, "projects/z.md.tmp.1.ab", "half written\n")
        self.clean_filter(self.a, "*.tmp.*", "cat && DELETE-rm -f %f")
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
                          "cat && if [ -e projects/b.md ]; then DELETE-rm -f projects/b.md; else DELETE-rm -f %f; fi")
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(self.origin_head(), before)

    def test_add_that_keeps_failing_is_reported_after_three_tries(self):
        tries = self.tmp / "tries"
        self.edit(self.a, "me/a.md", "# A\n")
        # The padding makes git's message longer than the sync keeps: the cause at its end must survive. The path is
        # relative (git runs a filter at the top of the work tree), so a long temp folder adds nothing to the message.
        self.clean_filter(self.a, "a.md", f'echo x >> ../tries && false # {"x" * 300}')
        self.assert_stopped(self.a, self.home_a, "`git add -A", "clean filter 'test' failed")
        self.assertEqual(tries.read_text().split(), ["x"] * 3)

    def test_file_that_appears_between_tries_is_skipped_when_it_fails_the_check(self):
        self.terms(self.home_a, "Acme Corp\n")
        self.edit(self.a, "me/a.md", "# A\n")
        self.edit(self.a, "projects/z.md.tmp.1.ab", "half written\n")
        self.clean_filter(self.a, "a.md",
                          "cat && DELETE-rm -f projects/z.md.tmp.1.ab && echo Acme Corp > projects/late.md")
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

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "needs a file mode that stops this user")
    def test_a_file_that_cannot_be_read_is_skipped_and_stays_on_origin(self):
        self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
        self.edit(self.a, "projects/site/plan.md", PLAN)
        self.assert_synced(self.a, self.home_a)
        changed, new = self.a / "me" / "about.md", self.a / "projects" / "new.md"
        self.edit(self.a, "me/about.md", ABOUT + "- Line four.\n")
        self.edit(self.a, "projects/new.md", "# New\n")
        self.edit(self.a, "projects/site/plan.md", PLAN + "- More.\n")
        closed = self.a / "projects" / "site"  # a folder that cannot be entered: its file is not taken as deleted
        for path, mode in ((changed, 0), (new, 0), (closed, 0o600)):
            self.addCleanup(os.chmod, path, path.stat().st_mode)
            os.chmod(path, mode)
        self.assert_skipped(self.a, self.home_a, "me/about.md cannot be read", "projects/new.md cannot be read",
                            "projects/site/plan.md cannot be read")
        self.assertIn("- Line three.", git(self.origin, "show", "main:me/about.md"))
        self.assertEqual(git(self.origin, "show", "main:projects/site/plan.md"), PLAN.strip())
        self.assertNotIn("projects/new.md", self.origin_files())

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

    def merged(self, path: str, text: str) -> None:
        """PC a pushes a commit outside the synced folders, as a merged PR puts one on origin/main."""
        self.edit(self.a, path, text)
        self.commit_all(self.a, "Merged PR")
        git(self.a, "push", "-q", "origin", "main")

    def mark_time(self, home: Path, name: str) -> float:
        path = home / ".rs-ai" / f"me-sync-{name}"
        return float(path.read_text(encoding="utf-8")) if path.is_file() else 0

    def test_merged_code_arrives_without_a_pull_by_hand(self):
        self.merged("hooks/extra.py", "print('new code')\n")
        self.edit(self.b, "me/about.md", ABOUT + "- From B.\n")
        before = time.time()
        self.assert_synced(self.b, self.home_b)
        self.assertEqual((self.b / "hooks" / "extra.py").read_text(encoding="utf-8"), "print('new code')\n")
        self.assertIn("- From B.", git(self.origin, "show", "main:me/about.md"))
        self.assertEqual(git(self.origin, "show", "--name-only", "--format=", "main"), "me/about.md")
        self.assertGreaterEqual(self.mark_time(self.home_b, "fetched"), before)
        self.assertGreaterEqual(self.mark_time(self.home_b, "pulled"), before)

    def test_what_did_not_pass_the_check_of_main_is_not_pulled(self):
        self.merged("hooks/extra.py", "print('new code')\n")
        source = (self.b / "scripts" / "main_check.py").read_text(encoding="utf-8")
        # A folder origin passes by itself: without that, this origin is one that cannot be checked
        self.edit(self.b, "scripts/main_check.py", source.replace("if self.is_folder(url):", "if False:"))
        before = git(self.b, "rev-parse", "HEAD")
        self.assert_stopped(self.b, self.home_b, "waits", "nothing new is taken from origin/main", "pull --rebase")
        self.assertEqual(git(self.b, "rev-parse", "HEAD"), before)
        self.assertFalse((self.b / "hooks" / "extra.py").exists())

    def test_marks_no_pull_when_origin_has_nothing_new(self):
        self.assert_synced(self.b, self.home_b)
        self.assertGreater(self.mark_time(self.home_b, "fetched"), 0)
        self.assertEqual(self.mark_time(self.home_b, "pulled"), 0)

    def test_fetches_on_another_branch_without_moving_it(self):
        self.merged("hooks/extra.py", "print('new code')\n")
        git(self.b, "switch", "-q", "-c", "feature")
        before = git(self.b, "rev-parse", "HEAD")
        self.assert_synced(self.b, self.home_b)
        self.assertEqual(git(self.b, "rev-parse", "HEAD"), before)
        self.assertEqual(git(self.b, "rev-parse", "origin/main"), self.origin_head())
        self.assertGreater(self.mark_time(self.home_b, "fetched"), 0)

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

    def test_staged_changes_outside_the_synced_folders_wait(self):
        self.edit(self.b, "hooks/local.py", "print('local')\n")
        git(self.b, "add", "hooks/local.py")
        self.edit(self.b, "projects/site/plan.md", PLAN)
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
        self.assert_stopped(self.a, self.home_a, "waits", "projects/site/.claude/settings.json", "stays unpushed",
                            "pull --rebase")
        self.assertNotEqual(git(self.a, "rev-parse", "origin/main"), git(self.a, "rev-parse", "HEAD"))
        self.assertEqual(git(self.a, "log", "-1", "--format=%s"), "Sync me/")

    def test_a_claude_folder_in_capitals_is_not_synced(self):
        self.edit(self.a, "projects/site/plan.md", PLAN)
        self.edit(self.a, "projects/site/.Claude/settings.json", "{}\n")
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(git(self.origin, "show", "--name-only", "--format=", "main"), "projects/site/plan.md")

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

    def test_merge_pull_by_hand_still_syncs(self):
        self.merged("hooks/extra.py", "print('new code')\n")
        self.edit(self.b, "me/about.md", ABOUT + "- From B.\n")
        self.commit_all(self.b, "Sync me/")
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
        hook.chmod(0o755)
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

    def test_a_png_up_to_the_limit_is_pushed(self):
        self.write(self.a, "projects/site/icon.png", png(49_016))
        self.write(self.a, "projects/site/edge.png", png(50_000))
        self.assert_synced(self.a, self.home_a)
        self.assertIn("projects/site/icon.png", self.origin_files())
        self.assertIn("projects/site/edge.png", self.origin_files())

    def test_a_new_big_png_is_skipped_and_the_webp_beside_it_is_pushed(self):
        self.write(self.a, "projects/site/new.png", png(60_016))
        self.write(self.a, "projects/site/new.webp", b"RIFF\x24\x00\x00\x00WEBPVP8 \x00")
        status = self.assert_skipped(self.a, self.home_a, "projects/site/new.png is a PNG of 60,016 bytes",
                                     "save it as WebP at quality 85 and remove the PNG")
        self.assertNotIn("new.webp", status)
        self.assertNotIn("projects/site/new.png", self.origin_files())
        self.assertIn("projects/site/new.webp", self.origin_files())

    def test_a_png_that_origin_has_may_change_and_move(self):
        self.write(self.a, "projects/site/old.png", png(1_016))
        self.assert_synced(self.a, self.home_a)
        self.write(self.a, "projects/site/old.png", png(70_016))
        self.assert_synced(self.a, self.home_a)
        (self.a / "projects" / "site" / "old.png").rename(self.a / "projects" / "site" / "moved.png")
        self.assert_synced(self.a, self.home_a)
        self.assertIn("projects/site/moved.png", self.origin_files())
        self.assertNotIn("projects/site/old.png", self.origin_files())

    def test_a_big_png_in_an_unpushed_commit_stops_the_push(self):
        self.write(self.a, "projects/site/new.png", png(60_016))
        self.commit_all(self.a, "A screenshot")
        self.assert_stopped(self.a, self.home_a, "projects/site/new.png in unpushed commit",
                            "save it as WebP at quality 85 and remove the PNG", "reset --soft")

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
        self.assertEqual(self.origin_files(), [".gitattributes", ".gitignore", "README.md",
                                               "hooks/check-hardcoded-secrets.py", "hooks/me-sync.py",
                                               "hooks/sync-rules.py", "me/about.md",
                                               "projects/beside.md", "scripts/main_check.py", "scripts/run_tree.py"])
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
            result = self.sync(self.a, self.home_a)
            self.assertEqual(result.returncode, 1)
            self.assertIn("another run held the lock", result.stderr)
            self.assertIn("run` again", result.stderr)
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
            return "process"

        with mock.patch.object(me_sync.subprocess, "Popen", fake_popen):
            self.assertEqual(me_sync.start_run(), "process")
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


    def full_setup(self, home: Path) -> None:
        (home / ".claude" / "rules" / "rs-ai").mkdir(parents=True, exist_ok=True)

    def write_inbox(self, home: Path, text: str) -> None:
        (home / ".rs-ai" / "inbox.md").write_text(text, encoding="utf-8", newline="")

    def read_inbox(self, home: Path) -> str:
        with (home / ".rs-ai" / "inbox.md").open("r", encoding="utf-8", newline="") as file:
            return file.read()

    def add_project(self, name: str = "own-project", link: str = None) -> None:
        self.edit(self.a, f"projects/{name}/README.md", f"# Test project\n\nLokale map: `{link or name}`\n")
        self.commit_all(self.a, "Add test project")
        git(self.a, "push", "-q", "origin", "main")
        git(self.b, "pull", "-q", "--rebase", "origin", "main")

    def inbox_module(self, repo: Path, home: Path):
        module = load_me_sync()
        module.RS = repo
        module.INBOX = home / ".rs-ai" / "inbox.md"
        module.CLAUDE_HOME = home / ".claude"
        module.STATE_HOME = home / ".rs-ai"
        return module

    def inbox_files(self, repo: Path) -> list:
        folder = repo / "projects" / "claude-improvement" / "inbox"
        return sorted(folder.glob("*.md")) if folder.is_dir() else []

    def item_name(self, block: str, pc: str) -> str:
        canonical = block.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n") + "\n"
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
        return f"{block[2:12].replace('-', '')}-{pc}-{digest}.md"

    def test_item_destination_last_line_without_newline_has_same_name(self):
        module = self.inbox_module(self.a, self.home_a)
        block = "- 2026-12-30 · own-project · last line · no newline"
        plain = module.item_destination(block, "test-pc", {"own-project"})
        newline = module.item_destination(block + "\n", "test-pc", {"own-project"})
        self.assertEqual(plain, newline)
        self.assertEqual(plain[1], block + "\n")
        self.assertEqual(plain[0].name, self.item_name(block, "test-pc"))

    def seed_inbox_file(self, relative: str, text: str) -> None:
        self.edit(self.a, relative, text)
        self.commit_all(self.a, "Seed shared inbox item")
        git(self.a, "push", "-q", "origin", "main")
        git(self.b, "pull", "-q", "--rebase", "origin", "main")

    def test_move_inbox_own_project_item_reaches_other_pc(self):
        self.add_project()
        self.full_setup(self.home_a)
        prefix = "Last run: never\nPC: test-pc\n"
        block = "- 2026-12-30 · own-project · first item · fix it\n  with a continuation\n"
        local = "- 2026-12-30 · unknown-work · stay · local\n"
        self.write_inbox(self.home_a, prefix + block + local + "Tail: keep\n")
        self.assert_synced(self.a, self.home_a)
        files = self.inbox_files(self.a)
        self.assertEqual([path.name for path in files], [self.item_name(block, "test-pc")])
        self.assertEqual(files[0].read_bytes(), block.encode("utf-8"))
        self.assertEqual(self.read_inbox(self.home_a), prefix + local + "Tail: keep\n")
        relative = files[0].relative_to(self.a).as_posix()
        self.assertEqual(git(self.origin, "show", f"main:{relative}"), block.rstrip("\n"))
        self.assert_synced(self.b, self.home_b)
        self.assertEqual((self.b / relative).read_bytes(), block.encode("utf-8"))

    def test_move_inbox_unicode_line_break_in_item_does_not_split_it(self):
        self.add_project()
        self.full_setup(self.home_a)
        module = self.inbox_module(self.a, self.home_a)
        block = "- 2026-12-30 · own-project · pasted\u2028text\x85and\x0cmore · the fix\n"
        self.write_inbox(self.home_a, "PC: test-pc\n" + block)
        module.move_inbox()
        self.assertEqual(self.read_inbox(self.home_a), "PC: test-pc\n")
        self.assertEqual([path.read_bytes() for path in self.inbox_files(self.a)], [block.encode("utf-8")])

    def test_move_inbox_cr_only_line_endings_keep_other_lines_local(self):
        self.add_project()
        self.full_setup(self.home_a)
        module = self.inbox_module(self.a, self.home_a)
        own = "- 2026-12-30 · own-project · move · me\r"
        local = "- 2026-12-30 · unknown-work · stay · local\r"
        prefix = "Last run: never\rPC: test-pc\r"
        self.write_inbox(self.home_a, prefix + own + local)
        module.move_inbox()
        self.assertEqual(self.read_inbox(self.home_a), prefix + local)
        self.assertEqual([path.name for path in self.inbox_files(self.a)], [self.item_name(own, "test-pc")])

    def test_move_inbox_blank_link_name_keeps_blank_project_local(self):
        self.add_project(link=" ")
        self.full_setup(self.home_a)
        module = self.inbox_module(self.a, self.home_a)
        text = "PC: test-pc\n- 2026-12-30 ·   · blank · stays\n"
        self.write_inbox(self.home_a, text)
        module.move_inbox()
        self.assertEqual(self.read_inbox(self.home_a), text)
        self.assertEqual(self.inbox_files(self.a), [])

    def test_move_inbox_stop_after_write_retries_without_duplicate(self):
        self.add_project()
        self.full_setup(self.home_a)
        module = self.inbox_module(self.a, self.home_a)
        prefix = "PC: test-pc\n"
        block = "- 2026-12-30 · own-project · retry · once\n"
        self.write_inbox(self.home_a, prefix + block)
        original_write = module.write_whole

        def stop(path: Path, text: str, newline: str = None) -> None:
            if path == module.INBOX:
                raise KeyboardInterrupt()
            original_write(path, text, newline=newline)

        with mock.patch.object(module, "write_whole", new=stop):
            with self.assertRaises(KeyboardInterrupt):
                module.move_inbox()
        self.assertEqual(self.read_inbox(self.home_a), prefix + block)
        self.assertEqual(len(self.inbox_files(self.a)), 1)
        module.move_inbox()
        self.assertEqual(self.read_inbox(self.home_a), prefix)
        files = self.inbox_files(self.a)
        self.assertEqual([path.name for path in files], [self.item_name(block, "test-pc")])
        self.assertEqual(files[0].read_bytes(), block.encode("utf-8"))

    def test_move_inbox_line_added_during_move_stays_for_next_run(self):
        self.add_project()
        self.full_setup(self.home_a)
        module = self.inbox_module(self.a, self.home_a)
        prefix = "PC: test-pc\n"
        first = "- 2026-12-30 · own-project · first · move\n"
        late = "- 2026-12-30 · own-project · late · next run\n"
        self.write_inbox(self.home_a, prefix + first)
        original_write = module.write_whole
        added = []

        def add_late(path: Path, text: str, newline: str = None) -> None:
            original_write(path, text, newline=newline)
            if path != module.INBOX and not added:
                with module.INBOX.open("a", encoding="utf-8", newline="") as file:
                    file.write(late)
                added.append(True)

        with mock.patch.object(module, "write_whole", new=add_late):
            module.move_inbox()
        self.assertEqual(self.read_inbox(self.home_a), prefix + late)
        self.assertEqual(len(self.inbox_files(self.a)), 1)
        module.move_inbox()
        self.assertEqual(self.read_inbox(self.home_a), prefix)
        self.assertEqual({path.read_bytes() for path in self.inbox_files(self.a)},
                         {first.encode("utf-8"), late.encode("utf-8")})

    def test_move_inbox_destination_collision_preserves_both_versions(self):
        self.add_project()
        self.full_setup(self.home_a)
        module = self.inbox_module(self.a, self.home_a)
        prefix = "PC: test-pc\n"
        block = "- 2026-12-30 · own-project · collision · keep both\n"
        self.write_inbox(self.home_a, prefix + block)
        destination = self.a / "projects" / "claude-improvement" / "inbox" / self.item_name(block, "test-pc")
        destination.parent.mkdir(parents=True)
        destination.write_bytes(b"different\n")
        with self.assertRaises(module.Stop):
            module.move_inbox()
        self.assertEqual(self.read_inbox(self.home_a), prefix + block)
        self.assertEqual(destination.read_bytes(), b"different\n")

    def test_sync_add_while_other_clears_converges(self):
        self.add_project()
        old = "projects/claude-improvement/inbox/20261229-pc-a-old.md"
        self.seed_inbox_file(old, "- 2026-12-29 · own-project · old · clear\n")
        self.full_setup(self.home_a)
        self.full_setup(self.home_b)
        (self.a / old).unlink()
        block_a = "- 2026-12-30 · own-project · from A · add\n"
        block_b = "- 2026-12-30 · own-project · from B · add\n"
        self.write_inbox(self.home_a, "PC: pc-a\n" + block_a)
        self.write_inbox(self.home_b, "PC: pc-b\n" + block_b)
        self.assert_synced(self.a, self.home_a)
        self.assert_synced(self.b, self.home_b)
        self.assert_synced(self.a, self.home_a)
        origin = sorted(path for path in self.origin_files() if "/inbox/" in path)
        self.assertEqual(len(origin), 2)
        self.assertNotIn(old, origin)
        for repo in (self.a, self.b):
            local = sorted(path.relative_to(repo).as_posix() for path in self.inbox_files(repo))
            self.assertEqual(local, origin)

    def test_sync_two_pcs_clear_same_item_converges(self):
        self.add_project()
        old = "projects/claude-improvement/inbox/20261229-pc-a-old.md"
        self.seed_inbox_file(old, "- 2026-12-29 · own-project · old · clear\n")
        (self.a / old).unlink()
        (self.b / old).unlink()
        self.assert_synced(self.a, self.home_a)
        self.assert_synced(self.b, self.home_b)
        self.assertNotIn(old, self.origin_files())
        self.assert_synced(self.a, self.home_a)
        self.assertFalse((self.a / old).exists())
        self.assertFalse((self.b / old).exists())

    def test_move_inbox_without_full_setup_stays_local(self):
        self.add_project()
        text = "PC: test-pc\n- 2026-12-30 · own-project · local · stays\n"
        self.write_inbox(self.home_a, text)
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(self.read_inbox(self.home_a), text)
        self.assertEqual(self.inbox_files(self.a), [])

    def test_move_inbox_with_sync_off_stays_local(self):
        self.add_project()
        self.full_setup(self.home_a)
        text = "PC: test-pc\n- 2026-12-30 · own-project · local · stays\n"
        self.write_inbox(self.home_a, text)
        self.edit(self.a, "settings/me-sync.off", "off\n")
        result = self.sync(self.a, self.home_a)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("is off", result.stdout)
        self.assertEqual(self.read_inbox(self.home_a), text)
        self.assertEqual(self.inbox_files(self.a), [])

    def test_move_inbox_off_main_stays_local(self):
        self.add_project()
        self.full_setup(self.home_a)
        text = "PC: test-pc\n- 2026-12-30 · own-project · local · stays\n"
        self.write_inbox(self.home_a, text)
        git(self.a, "switch", "-q", "-c", "feature")
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(self.read_inbox(self.home_a), text)
        self.assertEqual(self.inbox_files(self.a), [])

    def test_move_inbox_in_worktree_stays_local(self):
        self.add_project()
        self.full_setup(self.home_a)
        text = "PC: test-pc\n- 2026-12-30 · own-project · local · stays\n"
        self.write_inbox(self.home_a, text)
        worktree = self.tmp / "inbox-worktree"
        git(self.a, "switch", "-q", "-c", "feature")
        git(self.a, "worktree", "add", "-q", str(worktree), "main")  # on main, so only the worktree stops it
        result = self.sync(worktree, self.home_a)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read_inbox(self.home_a), text)
        self.assertEqual(self.inbox_files(worktree), [])

    def test_move_inbox_not_utf8_names_the_inbox_and_moves_nothing(self):
        self.add_project()
        self.full_setup(self.home_a)
        inbox = self.home_a / ".rs-ai" / "inbox.md"
        data = "PC: test-pc\n- 2026-12-30 · own-project · bad encoding · stays\n".encode("cp1252")
        inbox.write_bytes(data)
        self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
        result = self.sync(self.a, self.home_a)
        self.assertEqual(result.returncode, 1, result.stderr)
        for text in (inbox.as_posix(), "is not UTF-8 text", "no inbox item was moved", "save that file as UTF-8"):
            self.assertIn(text, self.status(self.home_a))
        self.assertIn("- Line three.", git(self.origin, "show", "main:me/about.md"))  # the rest still syncs
        self.assertEqual(inbox.read_bytes(), data)
        self.assertEqual(self.inbox_files(self.a), [])

    def test_move_inbox_collision_later_item_leaves_no_line_both_moved_and_local(self):
        self.add_project()
        self.full_setup(self.home_a)
        prefix = "PC: pc-a\n"
        first = "- 2026-12-30 · own-project · first · moves\n"
        collides = "- 2026-12-30 · own-project · second · stays\n"
        folder = "projects/claude-improvement/inbox/"
        moved = folder + self.item_name(first, "pc-a")
        self.edit(self.a, folder + self.item_name(collides, "pc-a"), "different\n")
        self.edit(self.a, "me/about.md", ABOUT + "- Line three.\n")
        self.write_inbox(self.home_a, prefix + first + collides)
        result = self.sync(self.a, self.home_a)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("already has different text", self.status(self.home_a))
        self.assertEqual(self.read_inbox(self.home_a), prefix + collides)
        self.assertIn(moved, self.origin_files())
        self.assertIn("- Line three.", git(self.origin, "show", "main:me/about.md"))
        self.assert_synced(self.b, self.home_b)
        (self.b / moved).unlink()  # the other PC handles it
        self.assert_synced(self.b, self.home_b)
        self.sync(self.a, self.home_a)
        self.assertNotIn(moved, self.origin_files())
        self.assertFalse((self.a / moved).exists())

    def test_move_inbox_failure_and_a_later_failure_are_both_reported(self):
        self.full_setup(self.home_a)
        (self.home_a / ".rs-ai" / "inbox.md").write_bytes("- caf\u00e9\n".encode("cp1252"))
        self.edit(self.a, "hooks/local.py", "# local\n")
        self.commit_all(self.a, "A commit outside the synced folders")
        self.assert_stopped(self.a, self.home_a, "hooks/local.py", "Moving the inbox also failed", "is not UTF-8 text")

    def test_inbox_pc_without_pc_name_uses_the_computer_name(self):
        module = self.inbox_module(self.a, self.home_a)
        with mock.patch("socket.gethostname", return_value="host-name"):
            self.assertEqual(module.inbox_pc("Last run: never\n"), "host-name")
            self.assertEqual(module.inbox_pc("PC:\nLast run: never\n"), "host-name")  # not the next line's word

    def test_inbox_pc_unsafe_characters_become_dashes(self):
        module = self.inbox_module(self.a, self.home_a)
        self.assertEqual(module.inbox_pc("PC: my/pc:one\n"), "my-pc-one")
        self.assertEqual(module.inbox_pc("PC: ..\n"), "pc")

    def test_move_inbox_project_matching_moves_only_own_projects(self):
        self.add_project("own-project", "Linked Project")
        self.full_setup(self.home_a)
        prefix = "PC: test-pc\n"
        moved = [
            "- 2026-12-30 · OWN-PROJECT · one · move\n",
            "- 2026-12-30 · own-project autopilot · two · move\n",
            "- 2026-12-30 · linked project · three · move\n",
            "- 2026-12-30 · LINKED PROJECT autopilot · four · move\n",
        ]
        local = [
            "- 2026-12-30 · unknown-work · stay · local\n",
            "- 2026-12-30 · own-project2 · stay · local\n",
            "- 2026-12-30 · not-own-project · stay · local\n",
            "- 2026-12-30 · malformed\n",
        ]
        self.write_inbox(self.home_a, prefix + "".join(moved + local))
        self.assert_synced(self.a, self.home_a)
        self.assertEqual(len(self.inbox_files(self.a)), 4)
        self.assertEqual({path.read_text(encoding="utf-8") for path in self.inbox_files(self.a)}, set(moved))
        self.assertEqual(self.read_inbox(self.home_a), prefix + "".join(local))

    def test_move_inbox_private_term_is_not_pushed(self):
        self.add_project()
        self.full_setup(self.home_a)
        self.terms(self.home_a, "Acme Corp\n")
        prefix = "PC: test-pc\n"
        block = "- 2026-12-30 · own-project · Acme Corp · private\n"
        self.write_inbox(self.home_a, prefix + block)
        status = self.assert_skipped(self.a, self.home_a, "projects/claude-improvement/inbox/", "Acme Corp")
        self.assertIn("skipped 1 file", status)
        self.assertEqual(self.read_inbox(self.home_a), prefix)
        files = self.inbox_files(self.a)
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].read_bytes(), block.encode("utf-8"))
        self.assertNotIn("Acme Corp", self.origin_history())

    def test_move_inbox_secret_is_not_pushed(self):
        self.add_project()
        self.full_setup(self.home_a)
        prefix = "PC: test-pc\n"
        block = ("- 2026-12-30 · own-project · secret item · keep local\n"
                 + PASSWORD_LINE.replace("- Password:", "  Password:"))
        self.write_inbox(self.home_a, prefix + block)
        self.assert_skipped(self.a, self.home_a, "projects/claude-improvement/inbox/", "looks like a secret")
        self.assertEqual(self.read_inbox(self.home_a), prefix)
        files = self.inbox_files(self.a)
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].read_bytes(), block.encode("utf-8"))
        self.assertNotIn("q7Zk2LmP", self.origin_history())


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

    def test_an_expression_in_a_python_file_is_no_secret(self):
        for line in ("token = source(x)", "token = token_reader.read()", "password = getpass.getpass()",
                     "    token = self.read()", 'token = environ.get("TOKEN")'):
            with self.subTest(line=line):
                self.assertEqual(self.me_sync.secret_lines("projects/server/tool.py", f"# tool\n{line}\n"), [])

    def test_a_quoted_secret_or_a_note_line_in_a_python_file_is_flagged(self):
        name = "token"  # in the source, no secret word stands before a quote: the template scan reads this file
        for line in (f'{name} = "{self.VALUE}"', f'{name} = f("{self.VALUE}")', f'TOKEN=b"{self.VALUE}"',
                     f"- **Wachtwoord:** {self.VALUE}", f"| Password | {self.VALUE} |", f"Geheim: {self.VALUE}",
                     f"token = {self.TOKEN}", f'wachtwoord = "{self.VALUE}"', f'geheim = "{self.VALUE}"'):
            with self.subTest(line=line):
                found = self.me_sync.secret_lines("projects/server/tool.py", f"# tool\n{line}\n")
                self.assertEqual([number for number, _ in found], [2])

    def test_claude_folder_is_outside_the_synced_folders(self):
        self.assertTrue(self.me_sync.in_synced("projects/server/notes.md"))
        for path in ("projects/server/.claude/settings.json", "projects/server/.Claude/settings.json",
                     "me/.CLAUDE/hooks/a.py"):
            self.assertFalse(self.me_sync.in_synced(path), path)


class HangingRebaseTests(unittest.TestCase):
    """A rebase that git() ends at its timeout: no repos needed."""

    def test_a_rebase_that_hangs_is_undone(self):
        me_sync = load_me_sync()
        hung = me_sync.Stop("failed", "`git rebase` took longer than 120 s", "run it by hand", passing=True)
        calls = []

        def git(*args, **kwargs):
            calls.append(args)
            if args[0] == "rebase" and args[1] != "--abort":
                raise hung

        with mock.patch.multiple(me_sync, git=git, out=lambda *args: "1", paths=lambda *args: [],
                                 secrets_hook=lambda: None, checked_main=lambda: "abc123",
                                 stop_for_operation=lambda git_dir: None):
            with self.assertRaises(me_sync.Stop) as stopped:
                me_sync.rebase_on_origin(Path(".git"), {})
        self.assertIs(stopped.exception, hung)
        self.assertEqual(calls, [("rebase", "--no-autostash", "abc123"), ("rebase", "--abort")])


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
