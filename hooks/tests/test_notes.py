"""Tests for scripts/notes.py: the search over a project's notes, the repo's docs and the optional clone READMEs, with
made-up notes in a temp RS.AI folder and temp git repos. Run from the RS.AI folder: python hooks/tests/run_parallel.py
"""
import own_home  # noqa: F401  (first: the empty home of this run)

import collections
import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "tests"))
from git_fixture import load, remove_tree, turn_off_git_maintenance  # noqa: E402

turn_off_git_maintenance()
notes = load("notes_under_test", ROOT / "scripts" / "notes.py")


def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def repo(folder):
    """A git repo with one commit, so worktrees and ls-files work."""
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.email", "test@example.test")
    git(folder, "config", "user.name", "Jane Example")


def commit(folder):
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "init")


class NotesTests(unittest.TestCase):
    """A temp RS.AI folder (projects/demo and projects/many, linked to the repos `Demo` and `Many`) and temp repos."""

    @classmethod
    def setUpClass(cls):
        cls.top = Path(tempfile.mkdtemp(prefix="notes-test-")).resolve()
        cls.rs = cls.top / "setup"
        (cls.rs / "hooks").mkdir(parents=True)
        shutil.copy(ROOT / "hooks" / "sync-rules.py", cls.rs / "hooks" / "sync-rules.py")
        cls.demo = cls.rs / "projects" / "demo"
        cls.many = cls.rs / "projects" / "many"
        cls.demo.mkdir(parents=True)
        cls.many.mkdir(parents=True)
        write(cls.demo / "README.md", "Lokale map: `Demo`, `RS`\n")
        write(cls.many / "README.md", "Lokale map: `Many`\n")
        # The base notes: `alpha` holds "zebra" in its title, `beta` only in its text
        write(cls.demo / "20260101-alpha.md",
              "# Alpha zebra\nAbout zebra planning. See [#12 (Fix)](https://github.com/o/r/pull/12).\n"
              "Files: docs/a.py, docs/a.py, docs/b.py, docs/c.py, docs/d.py, docs/e.py.\n")
        write(cls.demo / "20260102-beta.md",
              "# Beta cooking\nA zebra in the text. See /commit/abc1234567890 for the fix.\n")
        write(cls.demo / "20260103-gamma.md", "# Gamma\nrecipe recipe recipe\n")
        write(cls.demo / "20260104-delta.md", "# Delta\nNothing relevant here.\n")
        write(cls.demo / "plainnotes.md", "# Plain\nzebra\n")  # no dated name: no note
        (cls.demo / "20260101-alpha").mkdir()  # a dated subfolder: run logs, never a note
        write(cls.demo / "20260101-alpha" / "log.md", "zebra zebra zebra\n")
        write(cls.demo / "work" / "20260106-scratch.md", "zebra\n")  # a work folder: never a note
        for n in range(25):  # projects/many: enough notes to fill the 20 lines
            write(cls.many / f"202601{n:02d}-note{n}.md", f"# Note {n}\nzebra\n")
        # The repos: `Demo` and `Many` (linked), `Unlinked` (no project folder)
        for name in ("Demo", "Many", "Unlinked"):
            repo(cls.top / name)
        write(cls.top / "Demo" / "docs" / "features" / "shopping.md", "# Shopping\nA zebra list.\n")
        write(cls.top / "Demo" / "docs" / "decisions" / "20260107-shopping.md", "# Shopping decision\nzebra\n")
        write(cls.top / "Demo" / "notes" / "20260108-own.md", "# Own note\nzebra\n")
        write(cls.top / "Demo" / "readme.txt", "not markdown\n")
        write(cls.top / "Many" / "docs" / "one.md", "# One\nzebra\n")
        write(cls.top / "Unlinked" / "docs" / "solo.md", "# Solo\nzebra\n")
        write(cls.top / "Unlinked" / "notes" / "20260109-own.md", "# Own\nzebra\n")
        for name in ("Demo", "Many", "Unlinked"):
            commit(cls.top / name)
        # The RS folder itself as a repo: its projects/ are notes, not docs
        write(cls.rs / "docs" / "guide.md", "# Guide\nzebra\n")
        repo(cls.rs)
        commit(cls.rs)
        cls.old_rs = notes.RS
        notes.RS = cls.rs

    @classmethod
    def tearDownClass(cls):
        notes.RS = cls.old_rs
        remove_tree(cls.top)

    def search(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = notes.main(["notes.py", *args])
        return code, out.getvalue(), err.getvalue()

    def make_clone(self, name, files):
        clone = self.top / name
        repo(clone)
        for relative, text in files.items():
            write(clone / relative, text)
        commit(clone)
        self.addCleanup(remove_tree, clone)
        return clone

    def test_find_prints_the_notes_best_first_with_path_title_link_and_files(self):
        code, out, _ = self.search("find", "zebra", "--repo", str(self.top / "Demo"))
        self.assertEqual(code, 0)
        part = out.split("Repo docs,")[0]
        lines = [l for l in part.splitlines() if l]
        self.assertEqual(lines[0], '2 of 4 notes match "zebra":')
        self.assertEqual(len(lines), 3)  # the count line and the 2 matching notes
        first = lines[1]
        self.assertIn("projects/demo/20260101-alpha.md", first)
        self.assertIn("Alpha zebra", first)
        self.assertIn("#12", first)  # the first PR it links
        self.assertIn("docs/a.py, docs/b.py, docs/c.py, docs/d.py", first)  # the 4 files named most
        self.assertNotIn("docs/e.py", first)
        self.assertLessEqual(len(first), 170)  # one line stays within the budget
        self.assertIn("commit abc1234", lines[2])  # beta links a commit

    def test_only_dated_notes_directly_in_the_project_folder_count(self):
        code, out, _ = self.search("find", "zebra", "--repo", str(self.top / "Demo"))
        self.assertEqual(code, 0)
        self.assertNotIn("plainnotes.md", out)  # no dated name
        self.assertNotIn("log.md", out)  # a dated subfolder holds run logs
        self.assertNotIn("scratch.md", out)  # a work folder
        self.assertIn("2 of 4 notes match", out.splitlines()[0])  # alpha, beta, gamma, delta

    def test_at_most_twenty_note_lines(self):
        code, out, _ = self.search("find", "zebra", "--repo", str(self.top / "Many"))
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("25 of 25 notes match"), lines[0])
        self.assertEqual(len([l for l in lines if l.startswith("projects/many/")]), 20)

    def test_title_words_count_extra(self):
        code, out, _ = self.search("find", "zebra", "--repo", str(self.top / "Demo"))
        self.assertEqual(code, 0)
        lines = [l for l in out.splitlines() if l.startswith("projects/demo/")]
        self.assertIn("20260101-alpha.md", lines[0])  # zebra in the title
        self.assertIn("20260102-beta.md", lines[1])  # zebra only in the text

    def test_the_docs_part_lists_tracked_markdown_under_its_own_heading(self):
        code, out, _ = self.search("find", "zebra", "--repo", str(self.top / "Demo"))
        self.assertEqual(code, 0)
        self.assertIn("Repo docs, 3 of 3 match:", out)
        docs = out.split("Repo docs,")[1]
        self.assertIn("docs/features/shopping.md", docs)
        self.assertIn("docs/decisions/20260107-shopping.md", docs)
        self.assertIn("notes/20260108-own.md", docs)  # the repo's own notes are docs too
        self.assertNotIn("readme.txt", docs)

    def test_at_most_ten_doc_lines(self):
        solo = self.top / "Solo"
        repo(solo)
        for n in range(15):
            write(solo / "docs" / f"extra{n}.md", f"# Extra {n}\nzebra\n")
        commit(solo)
        code, out, _ = self.search("find", "zebra", "--repo", str(solo))
        self.assertEqual(code, 0)
        self.assertIn("Repo docs, 15 of 15 match:", out)
        docs = out.split("Repo docs,")[1]
        self.assertEqual(len([l for l in docs.splitlines() if l.startswith("docs/")]), 10)

    def test_rs_repo_leaves_projects_out_of_the_docs(self):
        code, out, _ = self.search("find", "zebra", "--repo", str(self.rs))
        self.assertEqual(code, 0)
        docs = out.split("Repo docs,")[1]
        self.assertIn("docs/guide.md", docs)
        self.assertNotIn("projects/", docs)

    def test_a_repo_with_no_project_folder_gets_only_the_docs_part(self):
        code, out, _ = self.search("find", "zebra", "--repo", str(self.top / "Unlinked"))
        self.assertEqual(code, 0)
        self.assertNotIn("notes match", out)
        self.assertIn("Repo docs, 2 of 2 match:", out)
        self.assertIn("notes/20260109-own.md", out)

    def test_it_works_from_a_worktree(self):
        tree = self.top / "worktrees" / "Demo" / "feature"
        git(self.top / "Demo", "worktree", "add", "-q", "-b", "feature", str(tree))
        try:
            code, out, _ = self.search("find", "zebra", "--repo", str(tree))
            self.assertEqual(code, 0)
            self.assertIn("projects/demo/20260101-alpha.md", out)
            self.assertIn("docs/features/shopping.md", out)
        finally:
            git(self.top / "Demo", "worktree", "remove", "--force", str(tree))

    def test_find_searches_only_the_linked_projects_gallery_and_ref_readmes(self):
        gallery = self.make_clone("setup.Gallery", {
            "README.md": "# Gallery root\nquokka\n",
            "demo/feature/README.md": "# Nested gallery\nquokka\n",
            "many/feature/README.md": "# Other project\nquokka\n",
            "demo/feature/decoy.md": "# Not a README\nquokka\n",
        })
        ref = self.make_clone("setup.Ref", {
            "README.md": "# Reference root\nquokka\n",
            "demo/reference/README.md": "# Reference\nquokka\n",
        })
        clones = (gallery, ref)
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns)
                  for clone in clones for path in clone.rglob("*") if path.is_file() and ".git" not in path.parts}
        with mock.patch.object(Path, "cwd", return_value=self.top / "Demo"):
            code, out, err = self.search("find", "quokka")
        self.assertEqual(code, 0, err)
        self.assertIn("Repo docs and clone READMEs", out)
        self.assertNotIn(str(gallery / "README.md"), out)
        self.assertIn(str(gallery / "demo" / "feature" / "README.md"), out)
        self.assertNotIn(str(gallery / "many" / "feature" / "README.md"), out)
        self.assertNotIn(str(ref / "README.md"), out)
        self.assertIn(str(ref / "demo" / "reference" / "README.md"), out)
        self.assertNotIn("decoy.md", out)
        after = {path: (path.read_bytes(), path.stat().st_mtime_ns)
                 for clone in clones for path in clone.rglob("*") if path.is_file() and ".git" not in path.parts}
        self.assertEqual(after, before)  # no index, state or other file is written

    def test_a_clone_readme_path_longer_than_the_line_budget_stays_whole(self):
        relative = "demo/feature/README.md"  # short: a long one passes Windows' 260-character path limit
        gallery = self.make_clone("setup.Gallery", {relative: "# Clone\nquokka\n"})
        path = str(gallery / relative)
        with mock.patch.object(notes, "MAX_LINE", 40):
            self.assertGreater(len(path), notes.MAX_LINE)
            code, out, err = self.search("find", "quokka", "--repo", str(self.top / "Demo"))
        self.assertEqual(code, 0, err)
        self.assertIn(path, out.splitlines())

    def test_searching_a_clone_lists_its_readmes_once(self):
        gallery = self.make_clone("setup.Gallery", {"demo/feature/README.md": "# Clone\nquokka\n"})
        tree = self.top / "worktrees" / "setup.Gallery" / "feature"
        git(gallery, "worktree", "add", "-q", "-b", "feature", str(tree))
        try:
            for repo in (gallery, tree):
                with self.subTest(repo=repo.name):
                    code, out, err = self.search("find", "quokka", "--repo", str(repo))
                    self.assertEqual(code, 0, err)
                    self.assertEqual(out.count("README.md"), 1, out)
        finally:
            git(gallery, "worktree", "remove", "--force", str(tree))

    def test_each_clone_is_optional_and_no_clone_leaves_output_unchanged(self):
        args = ("find", "quokka", "--repo", str(self.top / "Demo"))
        baseline = self.search(*args)
        for name in ("setup.Gallery", "setup.Ref"):
            with self.subTest(clone=name):
                clone = self.make_clone(name, {"demo/feature/README.md": "# Clone\nquokka\n"})
                try:
                    code, out, err = self.search(*args)
                    self.assertEqual(code, 0, err)
                    self.assertIn(str(clone / "demo" / "feature" / "README.md"), out)
                finally:
                    remove_tree(clone)
                self.assertEqual(self.search(*args), baseline)

    def test_an_unlinked_repo_keeps_all_clone_readmes(self):
        gallery = self.make_clone("setup.Gallery", {
            "README.md": "# Gallery root\nquokka\n",
            "many/feature/README.md": "# Other project\nquokka\n",
        })
        code, out, err = self.search("find", "quokka", "--repo", str(self.top / "Unlinked"))
        self.assertEqual(code, 0, err)
        self.assertIn(str(gallery / "README.md"), out)
        self.assertIn(str(gallery / "many" / "feature" / "README.md"), out)

    def test_no_projects_folder_keeps_clone_readmes_searchable(self):
        setup = self.top / "no-projects"
        (setup / "hooks").mkdir(parents=True)
        shutil.copy(ROOT / "hooks" / "sync-rules.py", setup / "hooks" / "sync-rules.py")
        self.addCleanup(remove_tree, setup)
        gallery = self.make_clone("no-projects.Gallery", {
            "README.md": "# Gallery root\nquokka\n",
            "demo/feature/README.md": "# Nested gallery\nquokka\n",
        })
        with mock.patch.object(notes, "RS", setup):
            code, out, err = self.search("find", "quokka", "--repo", str(self.top / "Unlinked"))
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertIn(str(gallery / "README.md"), out)
        self.assertIn(str(gallery / "demo" / "feature" / "README.md"), out)
        self.assertNotIn("project link discovery failed", out)

    def test_a_broken_clone_is_named_and_does_not_stop_the_other_results(self):
        broken = self.top / "setup.Gallery"
        broken.mkdir()
        self.addCleanup(remove_tree, broken)
        good = self.make_clone("setup.Ref", {"demo/feature/README.md": "# Reference\nzebra\n"})
        code, out, err = self.search("find", "zebra", "--repo", str(self.top / "Demo"))
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertIn("projects/demo/20260101-alpha.md", out)
        self.assertIn("docs/features/shopping.md", out)
        self.assertIn(str(good / "demo" / "feature" / "README.md"), out)
        self.assertIn(f"Clone {broken} was not searched:", out)
        self.assertIn("fatal: not a git repository", out)
        self.assertEqual(len([line for line in out.splitlines() if line.startswith("Clone ")]), 1)

    def test_a_setup_worktree_finds_clones_beside_the_main_setup(self):
        gallery = self.make_clone("setup.Gallery", {"demo/feature/README.md": "# Gallery\nquokka\n"})
        tree = self.top / "worktrees" / "rs" / "feature"
        git(self.rs, "worktree", "add", "-q", "-b", "notes-clone-test", str(tree))
        try:
            with mock.patch.object(notes, "RS", tree):
                code, out, err = self.search("find", "quokka", "--repo", str(self.top / "Demo"))
            self.assertEqual(code, 0, err)
            self.assertIn(str(gallery / "demo" / "feature" / "README.md"), out)
        finally:
            git(self.rs, "worktree", "remove", "--force", str(tree))

    def test_a_separate_git_dir_without_clones_leaves_output_unchanged(self):
        setup = self.top / "separate"
        shutil.copytree(self.rs, setup, ignore=shutil.ignore_patterns(".git"))
        git_dir = self.top / "separate-git"
        git(setup, "init", "-q", "-b", "main", "--separate-git-dir", str(git_dir))
        self.addCleanup(remove_tree, setup)
        self.addCleanup(remove_tree, git_dir)
        args = ("find", "zebra", "--repo", str(self.top / "Demo"))
        baseline = self.search(*args)
        with mock.patch.object(notes, "RS", setup):
            self.assertEqual(self.search(*args), baseline)

    def test_a_worktree_with_an_unsupported_common_dir_exits_2(self):
        setup = self.top / "separate-worktree"
        shutil.copytree(self.rs, setup, ignore=shutil.ignore_patterns(".git"))
        git_dir = self.top / "separate-worktree-git"
        git(setup, "init", "-q", "-b", "main", "--separate-git-dir", str(git_dir))
        git(setup, "config", "user.email", "test@example.test")
        git(setup, "config", "user.name", "Jane Example")
        commit(setup)
        self.addCleanup(remove_tree, setup)
        self.addCleanup(remove_tree, git_dir)
        tree = self.top / "worktrees" / "separate-worktree" / "feature"
        git(setup, "worktree", "add", "-q", "-b", "unsupported-layout", str(tree))
        try:
            with mock.patch.object(notes, "RS", tree):
                code, out, err = self.search("find", "zebra", "--repo", str(self.top / "Demo"))
            self.assertEqual(code, 2)
            self.assertEqual(err, "")
            self.assertIn("cannot derive the setup folder", out)
            self.assertNotIn("notes match", out)
        finally:
            git(setup, "worktree", "remove", "--force", str(tree))

    def test_without_leaves_out_the_named_note(self):
        code, out, _ = self.search("find", "zebra", "--repo", str(self.top / "Demo"),
                                   "--without", "20260101-alpha.md")
        self.assertEqual(code, 0)
        self.assertNotIn("20260101-alpha.md", out)
        self.assertIn("20260102-beta.md", out)

    def test_without_leaves_the_note_out_of_the_docs_of_an_unlinked_repo(self):
        code, out, _ = self.search("find", "zebra", "--repo", str(self.top / "Unlinked"),
                                   "--without", "20260109-own.md")
        self.assertEqual(code, 0)
        self.assertNotIn("20260109-own.md", out)
        self.assertIn("docs/solo.md", out)

    def test_a_git_failure_is_said_and_not_an_empty_result(self):
        real = subprocess.run

        def run(args, **kw):
            if "ls-files" in args:
                return subprocess.CompletedProcess(args, 128, "", "fatal: index file\ncorrupt\n")
            return real(args, **kw)

        with mock.patch.object(notes.subprocess, "run", run):
            code, out, _ = self.search("find", "zebra", "--repo", str(self.top / "Demo"))
        self.assertEqual(code, 2)
        self.assertIn("git failed", out)
        self.assertIn("index file corrupt", out)
        self.assertNotIn("no git repo", out)
        self.assertEqual(len(out.strip().splitlines()), 1)

    def test_a_repo_that_goes_away_after_it_was_found_is_not_called_no_repo(self):
        real = subprocess.run

        def run(args, **kw):
            if "ls-files" in args:
                return subprocess.CompletedProcess(args, 128, "", "fatal: not a git repository: gone\n")
            return real(args, **kw)

        with mock.patch.object(notes.subprocess, "run", run):
            code, out, _ = self.search("find", "zebra", "--repo", str(self.top / "Demo"))
        self.assertEqual(code, 2)
        self.assertIn("git failed", out)
        self.assertNotIn("no git repo", out)

    def test_a_repo_git_refuses_is_not_called_no_repo(self):
        def run(args, **kw):
            return subprocess.CompletedProcess(args, 128, "", "fatal: detected dubious ownership\n")

        with mock.patch.object(notes.subprocess, "run", run):
            code, out, _ = self.search("find", "zebra", "--repo", str(self.top / "Demo"))
        self.assertEqual(code, 2)
        self.assertIn("git failed", out)
        self.assertIn("dubious ownership", out)
        self.assertNotIn("no git repo", out)

    def test_an_unreadable_readme_is_skipped_and_named(self):
        real = Path.read_text

        def reading(path, *a, **k):
            if path == self.many / "README.md":
                raise OSError("no permission")
            return real(path, *a, **k)

        with mock.patch.object(Path, "read_text", reading):
            code, out, err = self.search("find", "zebra", "--repo", str(self.top / "Demo"))
        self.assertEqual(code, 0)
        self.assertIn("skipped", err)
        self.assertIn("README.md", err)
        self.assertIn("20260101-alpha.md", out)

    def test_an_unreadable_searched_project_readme_skips_clone_readmes(self):
        gallery = self.make_clone("setup.Gallery", {
            "demo/feature/README.md": "# Demo clone\nzebra\n",
            "many/feature/README.md": "# Other project\nzebra\n",
        })
        real = Path.read_text

        def reading(path, *a, **k):
            if path == self.demo / "README.md":
                raise OSError("no permission")
            return real(path, *a, **k)

        with mock.patch.object(Path, "read_text", reading):
            code, out, err = self.search("find", "zebra", "--repo", str(self.top / "Demo"))
        self.assertEqual(code, 0)
        self.assertIn("skipped", err)
        self.assertIn(str(self.demo / "README.md"), err)
        self.assertIn("Clone READMEs were not searched: project link discovery failed.", out)
        self.assertIn("Repo docs, 3 of 3 match:", out)
        self.assertIn("docs/features/shopping.md", out)
        self.assertNotIn(str(gallery / "demo" / "feature" / "README.md"), out)
        self.assertNotIn(str(gallery / "many" / "feature" / "README.md"), out)

    def test_an_unreadable_project_folder_skips_clone_readmes(self):
        gallery = self.make_clone("setup.Gallery", {
            "demo/feature/README.md": "# Demo clone\nzebra\n",
            "many/feature/README.md": "# Other project\nzebra\n",
        })
        real = notes.os.scandir

        def scanning(path):
            if Path(path) == self.demo:
                raise PermissionError(13, "no permission", str(path))
            return real(path)

        with mock.patch.object(notes.os, "scandir", scanning):
            code, out, err = self.search("find", "zebra", "--repo", str(self.top / "Demo"))
        self.assertEqual(code, 0)
        self.assertIn("skipped", err)
        self.assertIn(str(self.demo), err)
        self.assertIn("Clone READMEs were not searched: project link discovery failed.", out)
        self.assertIn("Repo docs, 3 of 3 match:", out)
        self.assertIn("docs/features/shopping.md", out)
        self.assertNotIn(str(gallery / "demo" / "feature" / "README.md"), out)
        self.assertNotIn(str(gallery / "many" / "feature" / "README.md"), out)

    def test_no_search_words_exits_2_with_a_line(self):
        for args in ([], ["find"], ["find", "  "], ["find", "the and"], ["find", "zebra", "--bogus"],
                     ["find", "zebra", "--repo"], ["find", "zebra", "--without"]):
            code, out, _ = self.search(*args)
            self.assertEqual(code, 2, args)
            self.assertEqual(len(out.strip().splitlines()), 1, args)

    def test_a_folder_that_is_no_git_repo_exits_2_with_a_line(self):
        plain = self.top / "plain"
        plain.mkdir()
        code, out, _ = self.search("find", "zebra", "--repo", str(plain))
        self.assertEqual(code, 2)
        self.assertIn("no git repo", out)
        self.assertEqual(len(out.strip().splitlines()), 1)

    def test_nothing_found_exits_0_with_a_line(self):
        code, out, _ = self.search("find", "quux", "--repo", str(self.top / "Demo"))
        self.assertEqual(code, 0)
        self.assertIn("Nothing matches", out)
        self.assertEqual(len(out.strip().splitlines()), 1)

    def test_an_unreadable_file_is_skipped_and_named(self):
        real = Path.read_text

        def reading(path, *a, **k):
            if path.name == "20260102-beta.md":
                raise OSError("no permission")
            return real(path, *a, **k)

        with mock.patch.object(Path, "read_text", reading):
            code, out, err = self.search("find", "zebra", "--repo", str(self.top / "Demo"))
        self.assertEqual(code, 0)
        self.assertIn("20260102-beta.md", err)  # named on stderr
        self.assertIn("skipped", err)
        self.assertIn("20260101-alpha.md", out)  # the rest still searches
        self.assertNotIn("20260102-beta.md", out)


class RoadmapNoteTests(unittest.TestCase):
    """Note selection for dated notes and the living `roadmap.md` name."""

    def setUp(self):
        self.top = Path(tempfile.mkdtemp(prefix="notes-roadmap-test-"))
        self.folder = self.top / "project"
        self.folder.mkdir()

    def tearDown(self):
        remove_tree(self.top)

    def names(self):
        return [Path(record["path"]).name for record in notes.note_records([self.folder], None)]

    def test_note_records_with_roadmap_includes_it(self):
        write(self.folder / "roadmap.md", "# Roadmap\n")
        write(self.folder / "plainnotes.md", "# Plain\n")
        self.assertEqual(self.names(), ["roadmap.md"])

    def test_note_records_with_roadmap_keeps_ordinary_dated_notes(self):
        write(self.folder / "roadmap.md", "# Roadmap\n")
        write(self.folder / "20260102-feature.md", "# Feature\n")
        self.assertEqual(self.names(), ["20260102-feature.md", "roadmap.md"])


class RankTests(unittest.TestCase):
    """The ranking itself, on made-up records: bm25 over the text plus twice the idf of the title words."""

    def rec(self, name, full, head=()):
        return {"path": name, "title": name, "text": "", "full": collections.Counter(full), "head": set(head)}

    def test_rare_words_weigh_more_than_common_ones(self):
        common = [self.rec(f"n{i}", {"common": 1}) for i in range(5)]
        rare = self.rec("rare", {"common": 1, "quokka": 1})
        ranked = notes.rank([*common, rare], ["common", "quokka"])
        self.assertEqual(ranked[0]["path"], "rare")

    def test_title_words_count_extra(self):
        plain = self.rec("plain", {"zebra": 1})
        titled = self.rec("titled", {"zebra": 1}, head={"zebra"})
        ranked = notes.rank([plain, titled], ["zebra"])
        self.assertEqual(ranked[0]["path"], "titled")

    def test_more_mentions_rank_higher(self):
        once = self.rec("once", {"zebra": 1})
        often = self.rec("often", {"zebra": 5})
        ranked = notes.rank([once, often], ["zebra"])
        self.assertEqual(ranked[0]["path"], "often")

    def test_a_note_without_a_query_word_does_not_match(self):
        self.assertEqual(notes.rank([self.rec("a", {"zebra": 1})], ["quokka"]), [])
        self.assertEqual(notes.rank([self.rec("a", {"zebra": 1})], []), [])


if __name__ == "__main__":
    unittest.main()
