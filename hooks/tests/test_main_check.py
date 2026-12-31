"""Tests for scripts/main_check.py: which commit of origin/main a computer may take. GitHub's activity list is faked;
git runs for real on a throwaway repo. Refusals come first: taking a commit that did not pass is the fault that matters.
"""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from git_fixture import load, remove_tree, turn_off_git_maintenance

turn_off_git_maintenance()
os.environ.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
                  GIT_COMMITTER_EMAIL="t@example.invalid")
ROOT = Path(__file__).resolve().parents[2]
check = load("rs_main_check", ROOT / "scripts" / "main_check.py")


def entry(after, before, kind="push", who="Owner"):
    return {"activity_type": kind, "before": before, "after": after, "actor": {"login": who}}


class Repo(unittest.TestCase):
    """A local main at `base`; each test moves origin/main to a commit that builds on it."""

    @classmethod
    def git(cls, *args):
        return subprocess.run(["git", "-C", str(cls.rs), *args], check=True, capture_output=True,
                              text=True).stdout.strip()

    @classmethod
    def commit(cls, parent, path, text="x"):
        """A commit on `parent` that writes `path`; local main stays where it is."""
        cls.git("checkout", "-q", "--detach", parent)
        (cls.rs / path).parent.mkdir(parents=True, exist_ok=True)
        (cls.rs / path).write_text(text, encoding="utf-8")
        cls.git("add", "-A")
        cls.git("commit", "-qm", path)
        sha = cls.git("rev-parse", "HEAD")
        cls.git("checkout", "-q", "main")
        return sha

    @classmethod
    def setUpClass(cls):
        cls.rs = Path(tempfile.mkdtemp(prefix="rs-main-check-"))
        cls.addClassCleanup(remove_tree, cls.rs)
        subprocess.run(["git", "init", "-q", "-b", "main", str(cls.rs)], check=True)
        (cls.rs / "settings").mkdir()
        (cls.rs / "settings" / "github-owner.txt").write_text("Owner\n", encoding="utf-8")
        cls.git("add", "-A")
        cls.git("commit", "-qm", "base")
        cls.base = cls.git("rev-parse", "HEAD")
        cls.git("remote", "add", "origin", "https://github.com/Owner/RS.AI.git")

    def setUp(self):
        self.asked = []  # (url, token) of each page read

    def origin(self, sha):
        self.git("update-ref", "refs/remotes/origin/main", sha)

    def run_git(self, args, timeout, data=b"", **options):
        if "credential" in args:  # never the computer's own sign-in
            return subprocess.CompletedProcess(args, 0, b"username=x\npassword=made-up\n", b"")
        return check.run_program(args, timeout, data, **options)

    def page(self, *pages):
        def read(url, token):
            self.asked.append((url, token))
            number = len(self.asked) - 1
            found = pages[number]
            if isinstance(found, BaseException):
                raise found
            return found, f"{check.API}next" if number + 1 < len(pages) else ""
        return read

    def newest(self, *pages):
        return check.newest_checked(self.rs, self.run_git, self.page(*pages))

    def refused(self, *pages):
        with self.assertRaises(check.Refused) as caught:
            self.newest(*pages)
        return caught.exception


class RefusalTests(Repo):
    def test_a_commit_of_another_account_is_named_with_the_command_that_takes_it(self):
        head = self.commit(self.base, "me/note.md")
        self.origin(head)
        for kind in ("push", "pr_merge"):
            self.asked = []
            refused = self.refused([entry(head, self.base, kind, who="Someone")])
            self.assertIn(f"commit {head[:12]} on main was put there by Someone", refused.problem)
            self.assertIn(f"pull --rebase", refused.fix)
            self.assertFalse(refused.passing)

    def test_an_older_commit_of_another_account_stops_what_came_after_it_too(self):
        first = self.commit(self.base, "hooks/a.py")
        second = self.commit(first, "me/note.md")
        self.origin(second)
        refused = self.refused([entry(second, first), entry(first, self.base, "pr_merge", who="Someone")])
        self.assertIn(first[:12], refused.problem)

    def test_code_in_a_push_is_refused(self):
        for path in ("hooks/a.py", "settings/x.json", "projects/.Claude/settings.json", "me/.claude/hooks/a.py",
                     "mean/a.md"):
            with self.subTest(path=path):
                head = self.commit(self.base, path)
                self.origin(head)
                self.asked = []
                refused = self.refused([entry(head, self.base)])
                self.assertIn(f"without a PR and changes {path}", refused.problem)

    def test_an_unknown_kind_of_entry_is_refused(self):
        head = self.commit(self.base, "me/note.md", "kind")
        self.origin(head)
        for kind in ("force_push", "branch_creation", "merge_queue_merge", "anything"):
            with self.subTest(kind=kind):
                self.asked = []
                self.assertIn(f"`{kind}`", self.refused([entry(head, self.base, kind)]).problem)

    def test_an_entry_that_does_not_build_on_the_one_before_it_is_refused(self):
        head = self.commit(self.base, "me/note.md", "one side")
        other = self.commit(self.base, "me/note.md", "other side")
        self.origin(head)
        self.assertIn("does not build on", self.refused([entry(head, other)]).problem)

    def test_no_answer_takes_nothing_and_the_next_check_tries_again(self):
        head = self.commit(self.base, "me/note.md", "no answer")
        self.origin(head)
        for error in (urllib.error.URLError("no network"), TimeoutError(), ValueError("not JSON"),
                      urllib.error.HTTPError("u", 403, "no", {}, None), {"message": "Not Found"}):
            with self.subTest(error=error):
                self.asked = []
                refused = self.refused(error)
                self.assertTrue(refused.passing)
                self.assertIn("GitHub", refused.problem)

    def test_a_gap_in_the_list_takes_nothing(self):
        first = self.commit(self.base, "me/a.md")
        second = self.commit(first, "me/b.md")
        third = self.commit(second, "me/c.md")
        self.origin(third)
        for entries in ([entry(third, second), entry(first, self.base)],  # one is missing
                        [entry(third, second), entry(second, first)],     # ends before this computer's commit
                        [entry(second, first), entry(first, self.base)],  # the newest is not listed yet
                        []):
            with self.subTest(entries=len(entries)):
                self.asked = []
                refused = self.refused(entries)
                self.assertIn("does not lead from", refused.problem)
                self.assertTrue(refused.passing)

    def test_an_entry_that_cannot_be_read_takes_nothing(self):
        head = self.commit(self.base, "me/note.md", "unreadable")
        self.origin(head)
        for found in ([{"after": head}], ["text"], [{"after": head, "before": None, "activity_type": "push",
                                                     "actor": {"login": "Owner"}}]):
            with self.subTest(found=found):
                self.asked = []
                self.assertRaises(check.Refused, self.newest, found)
        self.asked = []
        self.assertIn("an unknown account", self.refused([dict(entry(head, self.base), actor=None)]).problem)

    def test_an_origin_that_is_no_github_repo_takes_nothing(self):
        head = self.commit(self.base, "me/note.md", "elsewhere")
        self.origin(head)
        self.addCleanup(self.git, "remote", "set-url", "origin", "https://github.com/Owner/RS.AI.git")
        for url in ("https://example.invalid/Owner/RS.AI.git", "ssh://evilgithub.com/Owner/RS.AI.git",
                    "https://github.com.example.invalid/Owner/RS.AI.git", "nas:repos/rs.git", "no-such-folder"):
            with self.subTest(url=url):
                self.git("remote", "set-url", "origin", url)
                self.assertIn("not a GitHub repo", self.refused().problem)
        self.assertEqual(self.asked, [])

    def test_without_the_owners_name_nothing_is_taken(self):
        head = self.commit(self.base, "me/note.md", "no owner")
        self.origin(head)
        file = self.rs / "settings" / "github-owner.txt"
        self.addCleanup(file.write_text, "Owner\n", encoding="utf-8")
        file.write_text("\n", encoding="utf-8")
        self.assertIn("names no GitHub account", self.refused().problem)


class TakenTests(Repo):
    def test_a_pr_merge_of_the_owner_and_a_push_of_notes(self):
        merged = self.commit(self.base, "hooks/a.py", "merged")
        notes = self.commit(merged, "projects/a/note.md")
        self.origin(notes)
        found = self.newest([entry(notes, merged), entry(merged, self.base, "pr_merge", who="owner")])
        self.assertEqual(found, notes)
        self.assertEqual(self.asked, [(f"{check.API}repos/Owner/RS.AI/activity?ref=refs/heads/main&per_page=100",
                                       "made-up")])

    def test_the_list_is_read_over_its_pages_and_past_what_is_newer_than_the_last_fetch(self):
        first = self.commit(self.base, "me/1.md")
        second = self.commit(first, "me/2.md")
        newer = self.commit(second, "hooks/newer.py")
        self.origin(second)
        found = self.newest([entry(newer, second, "pr_merge", who="Someone"), entry(second, first)],
                            [entry(first, self.base)])
        self.assertEqual((found, len(self.asked)), (second, 2))

    def test_nothing_new_asks_github_nothing(self):
        self.origin(self.base)
        self.assertEqual(self.newest(), self.base)
        self.assertEqual(self.asked, [])

    def test_a_pull_by_hand_accepts_what_the_check_refused(self):
        head = self.commit(self.base, "hooks/a.py", "by hand")
        self.origin(head)
        self.git("update-ref", "refs/heads/main", head)
        self.addCleanup(self.git, "reset", "-q", "--hard", self.base)
        self.assertEqual(self.newest(), head)
        self.assertEqual(self.asked, [])

    def test_an_origin_in_a_folder_of_this_computer_passes(self):
        head = self.commit(self.base, "hooks/a.py", "folder")
        self.origin(head)
        self.addCleanup(self.git, "remote", "set-url", "origin", "https://github.com/Owner/RS.AI.git")
        for url in (str(self.rs), self.rs.as_uri()):
            self.git("remote", "set-url", "origin", url)
            self.assertEqual(self.newest(), head)
        self.assertEqual(self.asked, [])

    def test_the_windows_task_gets_the_last_commit_that_passed(self):
        head = self.commit(self.base, "hooks/a.py", "not passed")
        self.origin(head)
        page = self.page([entry(head, self.base, who="Someone")])
        self.assertEqual(check.newest_or_last(self.rs, self.run_git, page), self.base)

    def test_the_command_prints_the_commit_or_why_not(self):
        self.origin(self.base)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(check.main([str(self.rs)]), 0)
        self.assertEqual(out.getvalue().strip(), self.base)
        with mock.patch.object(check, "newest_checked", side_effect=check.Refused("why", "how")), \
                contextlib.redirect_stderr(err):
            self.assertEqual(check.main([str(self.rs)]), 1)
        self.assertIn("why. Fix: how", err.getvalue())


class PageTests(unittest.TestCase):
    def read(self, link, token):
        class Answer(io.BytesIO):
            headers = {"Link": link}

        with mock.patch.object(check.urllib.request, "urlopen", return_value=Answer(json.dumps([]).encode())) as opened:
            found = check.read_page(f"{check.API}x", token)
        return found, opened.call_args[0][0]

    def test_the_next_page_is_followed_only_on_github(self):
        following = f"{check.API}repositories/1/activity?after=abc"
        self.assertEqual(self.read(f'<{following}>; rel="next", <{check.API}x>; rel="prev"', "t")[0], ([], following))
        self.assertEqual(self.read('<https://example.invalid/x>; rel="next"', "t")[0], ([], ""))

    def test_the_sign_in_is_not_sent_on_to_another_address(self):
        request = self.read("", "made-up")[1]
        self.assertEqual(request.unredirected_hdrs.get("Authorization"), "Bearer made-up")
        self.assertNotIn("Authorization", request.headers)
        self.assertNotIn("Authorization", self.read("", "")[1].unredirected_hdrs)


if __name__ == "__main__":
    unittest.main()
