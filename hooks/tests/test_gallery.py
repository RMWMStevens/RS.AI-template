"""Tests for scripts/gallery.py, all in temporary folders with their own origins and clones. Picture tests use
Pillow and skip with the install command when it is absent; Ref and optional-clone tests run without Pillow."""
import own_home  # noqa: F401  (first: the empty home of this run)

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from git_fixture import copy_repos, remove_tree  # noqa: E402

RS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(RS, "scripts", "gallery.py")

spec = importlib.util.spec_from_file_location("gallery_under_test", SCRIPT)
gallery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gallery)

try:
    from PIL import Image
except ImportError:
    Image = None

SKIP = unittest.skipIf(Image is None, "Pillow is not installed: python -m pip install Pillow")


def git(folder, *args, check=True):
    r = subprocess.run(["git", "-C", folder, *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode:
        raise AssertionError(f"git {' '.join(args)} failed: {r.stderr}{r.stdout}")
    return r


def at(hour, minute):
    """A fixed mtime, so the gallery file names are predictable in any time zone."""
    return datetime(2026, 12, 27, hour, minute).timestamp()


def make_clones(home):
    """The gallery and reference clones, each with its bare origin, under `home`."""
    for name in ("", "ref-"):
        origin, clone = os.path.join(home, f"{name}origin.git"), os.path.join(home, f"{name}clone")
        subprocess.run(["git", "init", "--bare", "-b", "main", origin], capture_output=True, check=True)
        subprocess.run(["git", "clone", origin, clone], capture_output=True, check=True)
        git(clone, "symbolic-ref", "HEAD", "refs/heads/main")
        git(clone, "config", "user.email", "test@example.test")
        git(clone, "config", "user.name", "Test")


def template_folder(cls):
    """A folder for the repos that all tests of `cls` copy, removed after the class."""
    folder = tempfile.mkdtemp(prefix="rs-gallery-template-")
    cls.addClassCleanup(remove_tree, folder)
    return folder


@SKIP
class GalleryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """The clones, built once: each test gets a copy."""
        cls.template = template_folder(cls)
        make_clones(cls.template)

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="rs-gallery-test-")
        self.addCleanup(remove_tree, self.home)
        self.items = os.path.join(self.home, "items")
        self.projects = os.path.join(self.home, "projects")
        self.state = os.path.join(self.home, "state")
        self.origin = os.path.join(self.home, "origin.git")
        self.clone = os.path.join(self.home, "clone")
        self.ref_origin = os.path.join(self.home, "ref-origin.git")
        self.ref_clone = os.path.join(self.home, "ref-clone")
        for folder in (self.items, self.projects, self.state):
            os.makedirs(folder)
        copy_repos(self.template, self.home)
        self.write(os.path.join(self.projects, "claude-improvement", "README.md"), "# RS.AI work\n\nLokale map: `RS.AI`\n")
        self.write(os.path.join(self.projects, "claude-improvement", "20261228-feature-x.md"), "# Feature X\n\n## Feature\n")
        self.write(os.path.join(self.projects, "example-project", "README.md"), "# ExampleProject\n\nLokale map: `ExampleProject`\n")
        self.item("item-a", {"key": "item-a", "title": "Item A", "repo": "C:/Dev/RS.AI",
                             "note": self.projects.replace(os.sep, "/") + "/claude-improvement/20261228-feature-x.md"})
        self.item("item-b", {"key": "item-b", "title": "Item B", "repo": "C:/Dev/ExampleProject", "note": None})
        self.pic("item-a/built-top.png", at(14, 31), (200, 30, 30))
        self.pic("item-a/images/ask.png", at(14, 32), (30, 200, 30))
        self.pic("item-a/before/snap.png", at(14, 32), (1, 2, 3))
        self.pic("item-a/work/scan.png", at(14, 32), (4, 5, 6))
        self.pic("item-b/p1.png", at(14, 35), (30, 30, 200))
        self.pic("projects/claude-improvement/20261228-feature-x/png/m1.png", at(14, 33), (200, 200, 30))
        self.pic("projects/example-project/design/img/d1.png", at(14, 34), (200, 30, 200))
        self.write(os.path.join(self.items, "item-a", "screens.json"), json.dumps({
            "head": "abc", "screens": [{"name": "Top screen",
                                        "mockup": self.projects.replace(os.sep, "/") + "/claude-improvement/20261228-feature-x/png/m1.png",
                                        "built": self.items.replace(os.sep, "/") + "/item-a/built-top.png",
                                        "verdict": "matches"}]}))

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def item(self, key, info):
        self.write(os.path.join(self.items, key, "item.json"), json.dumps(info))

    def pic(self, rel, mtime, color):
        path = os.path.join(self.projects, rel[len("projects/"):]) if rel.startswith("projects/") \
            else os.path.join(self.items, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Image.new("RGB", (40, 30), color).save(path, "PNG")
        os.utime(path, (mtime, mtime))
        return path

    def run_gallery(self, clone=None, ref_clone=None):
        command = [sys.executable, SCRIPT, "--clone", clone or self.clone, "--items", self.items,
                   "--projects", self.projects, "--folder", self.state]
        if ref_clone:
            command += ["--ref-clone", ref_clone]
        r = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
        return r.returncode, r.stdout + r.stderr

    def result(self, name="gallery.json"):
        with open(os.path.join(self.state, name), encoding="utf-8") as f:
            return json.load(f)

    def webp(self, *parts):
        return os.path.join(self.clone, *parts)

    def ref(self, *parts):
        return os.path.join(self.ref_clone, *parts)

    def name(self, mtime, kind, screen, feature=None):
        feature_part = f"-{feature}" if feature else ""
        separator = "--" if feature else "-"
        return f"{datetime.fromtimestamp(mtime):%Y%m%d-%H%M}-{kind}{feature_part}{separator}{screen}.webp"

    def test_pictures_land_in_the_layout(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        folder = ("claude-improvement", "20261228-feature-x")
        self.assertTrue(os.path.isfile(self.webp(*folder, self.name(at(14, 31), "built", "top-screen"))))
        self.assertTrue(os.path.isfile(self.webp(*folder, self.name(at(14, 32), "shot", "ask"))))
        self.assertTrue(os.path.isfile(self.webp(*folder, self.name(at(14, 33), "mockup", "top-screen"))))
        self.assertTrue(os.path.isfile(self.webp("example-project", "small-changes", self.name(at(14, 34), "mockup", "d1", "design"))))
        self.assertTrue(os.path.isfile(self.webp("example-project", "small-changes", self.name(at(14, 35), "shot", "p1", "item-b"))))
        found = [p for p in Path(self.clone).rglob("*.webp")]
        self.assertEqual(len(found), 5, f"before/ and work/ must be skipped: {found}")

    def test_the_webp_keeps_the_size_of_the_source(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        with Image.open(self.webp("example-project", "small-changes", self.name(at(14, 34), "mockup", "d1", "design"))) as img:
            self.assertEqual(img.format, "WEBP")
            self.assertEqual(img.size, (40, 30))

    def test_the_readme_shows_the_pictures_newest_first(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        text = Path(self.webp("claude-improvement", "20261228-feature-x", "README.md")).read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Feature X\n"), text)
        newest = self.name(at(14, 33), "mockup", "top-screen")
        middle = self.name(at(14, 32), "shot", "ask")
        oldest = self.name(at(14, 31), "built", "top-screen")
        self.assertLess(text.index(newest), text.index(middle))
        self.assertLess(text.index(middle), text.index(oldest))
        self.assertIn(f"![{os.path.splitext(newest)[0]}]({newest})", text)

    def test_an_exact_duplicate_is_kept_once(self):
        source = os.path.join(self.items, "item-a", "built-top.png")
        duplicate = os.path.join(self.items, "item-a", "images", "copy.png")
        with open(source, "rb") as f:
            data = f.read()
        with open(duplicate, "wb") as f:
            f.write(data)
        os.utime(duplicate, (at(14, 36), at(14, 36)))
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertEqual(len(list(Path(self.clone).rglob("*.webp"))), 5)
        self.assertEqual(self.result()["added"], 5)

    def test_a_second_run_adds_nothing(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.result()["added"], 0)
        log = git(self.clone, "log", "--oneline").stdout.strip().splitlines()
        self.assertEqual(len(log), 1, log)

    def test_the_run_never_deletes_from_the_clone(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        keep = self.webp("example-project", "design", "keep.txt")
        self.write(keep, "hand work\n")
        git(self.clone, "add", "--", "example-project/design/keep.txt")
        git(self.clone, "commit", "-m", "hand work")
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.isfile(keep))

    def test_a_dirty_clone_fails_loud(self):
        self.write(self.webp("hand.txt"), "not committed\n")
        code, out = self.run_gallery()
        self.assertEqual(code, 1, out)
        self.assertIn("uncommitted changes", self.result()["problems"]["clone"])
        self.assertEqual(len(list(Path(self.clone).rglob("*.webp"))), 0)

    def test_a_run_with_one_folder_commits_and_names_the_folder(self):
        # Only item-a's two pictures are left, so they land in claude-improvement/small-changes. One folder: the message
        # must name it without indexing a set (`folders` is a set, so `folders[0]` raises TypeError).
        remove_tree(os.path.join(self.items, "item-b"))
        remove_tree(os.path.join(self.projects, "example-project"))
        remove_tree(os.path.join(self.projects, "claude-improvement", "20261228-feature-x"))
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.result()["added"], 2)
        message = "Add 2 pictures in claude-improvement/small-changes"
        self.assertIn(message, git(self.clone, "log", "--oneline").stdout)
        origin = subprocess.run(["git", "--git-dir", self.origin, "log", "--oneline"],
                                capture_output=True, text=True).stdout
        self.assertIn(message, origin)
        self.assertFalse(os.path.exists(os.path.join(self.state, "gallery-staged.json")))

    def test_a_crash_after_staging_is_finished_by_the_next_run(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.pic("item-a/new.png", at(14, 40), (12, 34, 56))
        args = argparse.Namespace(clone=self.clone, ref_clone=None, items=self.items,
                                  projects=self.projects, folder=self.state)
        real_git = gallery.git

        def crashing_git(clone, *args, **kwargs):
            if args and args[0] == "commit":
                raise TypeError("simulated crash after staging")
            return real_git(clone, *args, **kwargs)

        gallery.git = crashing_git
        try:
            with self.assertRaises(TypeError):
                gallery.run(args)
        finally:
            gallery.git = real_git
        self.assertTrue(os.path.isfile(os.path.join(self.state, "gallery-staged.json")))
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.result()["problems"], {})
        self.assertEqual(self.result()["added"], 0)  # the leftover was committed, not placed again
        origin = subprocess.run(["git", "--git-dir", self.origin, "log", "--oneline"],
                                capture_output=True, text=True).stdout
        self.assertIn("left staged", origin)
        self.assertTrue(os.path.isfile(self.webp("claude-improvement", "20261228-feature-x",
                                                 self.name(at(14, 40), "shot", "new"))))
        self.assertFalse(os.path.exists(os.path.join(self.state, "gallery-staged.json")))

    def test_a_crash_on_the_first_run_is_finished_by_the_next_run(self):
        # A fresh clone of an empty gallery repo: the first run ever crashes after staging. The next run must commit
        # the leftovers and push them, also while the clone has no upstream yet.
        args = argparse.Namespace(clone=self.clone, ref_clone=None, items=self.items,
                                  projects=self.projects, folder=self.state)
        real_git = gallery.git

        def crashing_git(clone, *args, **kwargs):
            if args and args[0] == "commit":
                raise TypeError("simulated crash after staging")
            return real_git(clone, *args, **kwargs)

        gallery.git = crashing_git
        try:
            with self.assertRaises(TypeError):
                gallery.run(args)
        finally:
            gallery.git = real_git
        self.assertTrue(os.path.isfile(os.path.join(self.state, "gallery-staged.json")))
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.result()["problems"], {})
        origin = subprocess.run(["git", "--git-dir", self.origin, "log", "--oneline"],
                                capture_output=True, text=True).stdout
        self.assertIn("left staged", origin)
        self.assertEqual(len(list(Path(self.clone).rglob("*.webp"))), 5)
        self.assertFalse(os.path.exists(os.path.join(self.state, "gallery-staged.json")))

    def test_a_failed_commit_does_not_block_the_next_run(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.pic("item-a/new.png", at(14, 40), (12, 34, 56))
        git(self.clone, "config", "user.name", "")  # git commit now fails, after the pictures are staged
        code, out = self.run_gallery()
        self.assertEqual(code, 1, out)
        self.assertIn("git", self.result()["problems"])
        git(self.clone, "config", "user.name", "Test")
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.result()["problems"], {})
        origin = subprocess.run(["git", "--git-dir", self.origin, "log", "--oneline"],
                                capture_output=True, text=True).stdout
        self.assertIn("left staged", origin)

    def test_staged_hand_work_still_fails_loud(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.write(self.webp("hand.txt"), "hand work\n")
        git(self.clone, "add", "--", "hand.txt")
        code, out = self.run_gallery()
        self.assertEqual(code, 1, out)
        self.assertIn("uncommitted changes", self.result()["problems"]["clone"])

    def test_hand_work_on_top_of_a_failed_run_still_fails_loud(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.pic("item-a/new.png", at(14, 40), (12, 34, 56))
        git(self.clone, "config", "user.name", "")
        code, out = self.run_gallery()
        self.assertEqual(code, 1, out)
        git(self.clone, "config", "user.name", "Test")
        self.write(self.webp("hand.txt"), "hand work\n")
        git(self.clone, "add", "--", "hand.txt")  # beside the failed run's own staged files
        code, out = self.run_gallery()
        self.assertEqual(code, 1, out)
        self.assertIn("uncommitted changes", self.result()["problems"]["clone"])
        self.assertNotIn("hand.txt", git(self.clone, "log", "--oneline").stdout)

    def test_a_missing_clone_fails_loud(self):
        code, out = self.run_gallery(clone=os.path.join(self.home, "no-clone"))
        self.assertEqual(code, 1, out)
        self.assertIn("no clone", self.result()["problems"]["clone"])

    def test_a_name_collision_keeps_both_pictures(self):
        self.pic("item-a/a/top.png", at(14, 36), (10, 20, 30))
        self.pic("item-a/b/top.png", at(14, 36), (40, 50, 60))
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        folder = self.webp("claude-improvement", "20261228-feature-x")
        self.assertTrue(os.path.isfile(os.path.join(folder, self.name(at(14, 36), "shot", "top"))))
        self.assertTrue(os.path.isfile(os.path.join(folder, self.name(at(14, 36), "shot", "top")[:-5] + "-2.webp")))

    def test_an_item_without_a_project_is_a_problem_and_the_rest_goes_on(self):
        self.item("item-c", {"key": "item-c", "title": "Item C", "repo": "C:/Dev/Nowhere", "note": None})
        self.pic("item-c/c1.png", at(14, 37), (70, 80, 90))
        code, out = self.run_gallery()
        self.assertEqual(code, 1, out)
        self.assertIn("item:item-c", self.result()["problems"])
        self.assertIn("Lokale map", self.result()["problems"]["item:item-c"])
        self.assertEqual(self.result()["added"], 5)

    def test_an_item_without_pictures_needs_no_project(self):
        self.write(os.path.join(self.items, "item-d", "note.txt"), "no pictures here\n")
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertNotIn("item:item-d", self.result()["problems"])

    def test_a_picture_over_the_webp_limit_is_kept_once_and_stays_removed(self):
        huge = os.path.join(self.items, "item-a", "huge.png")
        Image.new("RGB", (16384, 8), (90, 90, 90)).save(huge, "PNG")  # WebP allows at most 16383 pixels
        os.utime(huge, (at(14, 38), at(14, 38)))
        code, out = self.run_gallery()
        self.assertEqual(code, 1, out)
        kept = self.webp("claude-improvement", "20261228-feature-x", self.name(at(14, 38), "shot", "huge")[:-5] + ".png")
        self.assertTrue(os.path.isfile(kept), out)
        with open(huge, "rb") as f:
            self.assertEqual(Path(kept).read_bytes(), f.read())
        self.assertIn("16383", self.result()["problems"][f"picture:{huge}"])
        self.assertEqual(self.result()["added"], 6)
        text = Path(self.webp("claude-improvement", "20261228-feature-x", "README.md")).read_text(encoding="utf-8")
        self.assertIn(os.path.basename(kept), text)

        os.remove(kept)
        git(self.clone, "add", "-u")
        git(self.clone, "commit", "-m", "remove the huge picture")
        git(self.clone, "push")
        os.remove(os.path.join(self.state, "gallery.json"))
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.result()["added"], 0)
        self.assertEqual(self.result()["problems"], {})
        self.assertEqual(self.result()["sources"][gallery.sha256(huge)], "")
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.result()["added"], 0)
        self.assertEqual(self.result()["problems"], {})

    def test_the_run_commits_and_pushes(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        log = subprocess.run(["git", "--git-dir", self.origin, "log", "--oneline"], capture_output=True, text=True)
        self.assertEqual(log.returncode, 0, log.stderr)
        self.assertIn("Add 5 pictures in 2 folders", log.stdout)

    def test_the_clone_pulls_before_it_writes(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        other = os.path.join(self.home, "other")
        subprocess.run(["git", "clone", self.origin, other], capture_output=True, check=True)
        git(other, "config", "user.email", "test@example.test")
        git(other, "config", "user.name", "Test")
        self.write(os.path.join(other, "elsewhere.md"), "from another clone\n")
        git(other, "add", "--", "elsewhere.md")
        git(other, "commit", "-m", "other work")
        git(other, "push")
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.isfile(os.path.join(self.clone, "elsewhere.md")))

    def test_a_pull_that_hangs_is_a_problem_in_the_result(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        args = argparse.Namespace(clone=self.clone, ref_clone=None, items=self.items,
                                  projects=self.projects, folder=self.state)
        real_run = subprocess.run

        def hanging_pull(command, *a, **kwargs):
            if "pull" in command:
                raise subprocess.TimeoutExpired(command, kwargs.get("timeout"))
            return real_run(command, *a, **kwargs)

        with mock.patch.object(gallery.subprocess, "run", hanging_pull), mock.patch.object(gallery, "log"):
            gallery.run(args)
        self.assertIn("took longer than 300 s", self.result()["problems"]["clone"])

    def test_a_pull_conflict_leaves_no_rebase_open(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        other = os.path.join(self.home, "other")
        subprocess.run(["git", "clone", self.origin, other], capture_output=True, check=True)
        git(other, "config", "user.email", "test@example.test")
        git(other, "config", "user.name", "Test")
        readme = ("claude-improvement", "20261228-feature-x", "README.md")
        for folder, text in ((other, "# from the other computer\n"), (self.clone, "# from this computer\n")):
            self.write(os.path.join(folder, *readme), text)
            git(folder, "add", "--", "/".join(readme))
            git(folder, "commit", "-m", "readme")
        git(other, "push")
        for _ in range(2):  # every run names the pull, not hand work
            code, out = self.run_gallery()
            self.assertEqual(code, 1, out)
            self.assertIn("pull --rebase", self.result()["problems"]["clone"])
        self.assertEqual(git(self.clone, "status", "--porcelain").stdout, "")
        self.assertNotEqual(git(self.clone, "symbolic-ref", "-q", "HEAD", check=False).stdout, "")

    def test_a_manifest_pull_conflict_unions_removed_and_rebuilds_present(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        other = os.path.join(self.home, "other")
        subprocess.run(["git", "clone", self.origin, other], capture_output=True, check=True)
        git(other, "config", "user.email", "test@example.test")
        git(other, "config", "user.name", "Test")
        victims = (
            (self.clone, f"example-project/small-changes/{self.name(at(14, 35), 'shot', 'p1', 'item-b')}", "from-a.webp"),
            (other, f"example-project/small-changes/{self.name(at(14, 34), 'mockup', 'd1', 'design')}", "from-b.webp"),
        )
        removed = []
        for folder, victim, new_name in victims:
            blob = git(folder, "rev-parse", f"HEAD:{victim}").stdout.strip()
            removed.append(blob)
            os.remove(os.path.join(folder, *victim.split("/")))
            new_rel = f"claude-improvement/20261228-feature-x/{new_name}"
            self.write(os.path.join(folder, *new_rel.split("/")), new_name + "\n")
            new_blob = git(folder, "hash-object", new_rel).stdout.strip()
            manifest_path = os.path.join(folder, gallery.MANIFEST)
            with open(manifest_path, encoding="utf-8") as f:
                manifest = json.load(f)
            manifest["present"] = sorted((set(manifest["present"]) - {blob}) | {new_blob})
            manifest["removed"] = sorted(set(manifest["removed"]) | {blob})
            self.write(manifest_path, json.dumps(manifest, indent=1) + "\n")
            git(folder, "add", "-A", "--", victim, new_rel, gallery.MANIFEST)
            git(folder, "commit", "-m", f"change pictures on {new_name}")
        git(other, "push")
        os.remove(os.path.join(self.state, "gallery.json"))

        code, out = self.run_gallery()
        self.assertEqual(code, 0, out + str(self.result()))
        with open(os.path.join(self.clone, gallery.MANIFEST), encoding="utf-8") as f:
            manifest = json.load(f)
        self.assertTrue(set(removed).issubset(manifest["removed"]), manifest)
        self.assertEqual(set(manifest["present"]), set(gallery.head_picture_blobs(self.clone).values()))
        for folder, victim, new_name in victims:
            self.assertFalse(os.path.exists(os.path.join(self.clone, *victim.split("/"))))
            self.assertTrue(os.path.isfile(os.path.join(self.clone, "claude-improvement", "20261228-feature-x", new_name)))
        self.assertEqual(git(self.clone, "status", "--porcelain").stdout, "")
        self.assertEqual(git(self.clone, "rev-list", "--count", "@{u}..HEAD").stdout.strip(), "0")

    def test_a_manifest_conflict_in_each_of_several_unpushed_commits_is_resolved(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        other = os.path.join(self.home, "other")
        subprocess.run(["git", "clone", self.origin, other], capture_output=True, check=True)
        git(other, "config", "user.email", "test@example.test")
        git(other, "config", "user.name", "Test")
        added = []
        for folder, digit in ((self.clone, "1"), (self.clone, "2"), (other, "3")):
            path = os.path.join(folder, gallery.MANIFEST)
            with open(path, encoding="utf-8") as f:
                manifest = json.load(f)
            added.append(digit * 40)
            manifest["removed"] = sorted(set(manifest["removed"]) | {digit * 40})
            self.write(path, json.dumps(manifest, indent=1) + "\n")
            git(folder, "add", "--", gallery.MANIFEST)
            git(folder, "commit", "-m", f"remove {digit}")
        git(other, "push")
        real_run_git = gallery.run_git

        def failing_continue(clone, args, timeout):
            if "--continue" in args:
                return subprocess.CompletedProcess(args, 1, "", "no committer identity")
            return real_run_git(clone, args, timeout)

        args = argparse.Namespace(clone=self.clone, ref_clone=None, items=self.items,
                                  projects=self.projects, folder=self.state)
        with mock.patch.object(gallery, "run_git", failing_continue), mock.patch.object(gallery, "log"):
            gallery.run(args)  # in this process: a patch does not reach the script's own process
        self.assertIn("no committer identity", self.result()["problems"]["clone"])

        code, out = self.run_gallery()
        self.assertEqual(code, 0, out + str(self.result()))
        with open(os.path.join(self.clone, gallery.MANIFEST), encoding="utf-8") as f:
            self.assertTrue(set(added).issubset(json.load(f)["removed"]))
        self.assertEqual(git(self.clone, "status", "--porcelain").stdout, "")
        self.assertEqual(git(self.clone, "rev-list", "--count", "@{u}..HEAD").stdout.strip(), "0")

    def test_a_utf16_project_readme_still_links_its_repo(self):
        # PowerShell 5.1 `>` writes UTF-16; project_links strips the NULs, and gallery reads the lines through it
        with open(os.path.join(self.projects, "example-project", "README.md"), "w", encoding="utf-16") as f:
            f.write("# ExampleProject\n\nLokale map: `ExampleProject`\n")
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.isfile(self.webp("example-project", "small-changes", self.name(at(14, 35), "shot", "p1", "item-b"))))

    def test_a_readme_in_a_nested_folder_does_not_link_a_repo(self):
        self.write(os.path.join(self.projects, "example-project", "design", "README.md"),
                   "# Design\n\nLokale map: `NestedOnly`\n")
        self.item("item-e", {"key": "item-e", "title": "Item E", "repo": "C:/Dev/NestedOnly", "note": None})
        self.pic("item-e/e1.png", at(14, 39), (10, 100, 100))
        code, out = self.run_gallery()
        self.assertEqual(code, 1, out)
        self.assertIn("item:item-e", self.result()["problems"])

    def test_empty_state_and_a_new_name_do_not_duplicate_head_bytes(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        before = git(self.clone, "rev-list", "--count", "HEAD").stdout
        os.remove(os.path.join(self.state, "gallery.json"))
        source = os.path.join(self.items, "item-b", "p1.png")
        renamed = os.path.join(self.items, "item-b", "renamed.png")
        os.rename(source, renamed)
        os.utime(renamed, (at(14, 41), at(14, 41)))
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.result()["added"], 0)
        self.assertEqual(git(self.clone, "rev-list", "--count", "HEAD").stdout, before)

    def test_a_removed_blob_stays_removed_with_empty_state(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        victim = self.webp("example-project", "small-changes", self.name(at(14, 35), "shot", "p1", "item-b"))
        os.remove(victim)
        git(self.clone, "add", "-u")
        git(self.clone, "commit", "-m", "remove a picture")
        git(self.clone, "push")
        code, out = self.run_gallery()  # records the deletion in the clone's manifest
        self.assertEqual(code, 0, out)
        with open(os.path.join(self.clone, ".gallery-state.json"), encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)["removed"]), 1)
        os.remove(os.path.join(self.state, "gallery.json"))
        source = os.path.join(self.items, "item-b", "p1.png")
        renamed = os.path.join(self.items, "item-b", "reappear.png")
        os.rename(source, renamed)
        os.utime(renamed, (at(14, 42), at(14, 42)))
        before = git(self.clone, "rev-list", "--count", "HEAD").stdout
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.result()["added"], 0)
        self.assertEqual(git(self.clone, "rev-list", "--count", "HEAD").stdout, before)
        self.assertFalse(list(Path(self.clone).rglob("*reappear*")))
        self.assertEqual(self.result()["sources"][gallery.sha256(renamed)], "")

    def test_git_ignored_project_pictures_are_skipped(self):
        subprocess.run(["git", "init", "-b", "main", self.home], capture_output=True, check=True)
        self.write(os.path.join(self.projects, "example-project", "design", ".gitignore"), "scans/\n")
        self.pic("projects/example-project/design/scans/ignored.png", at(14, 43), (1, 20, 30))
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.result()["added"], 5)
        self.assertFalse(list(Path(self.clone).rglob("*ignored*")))

    def test_aliases_merge_new_copies_without_moving_existing_files(self):
        self.write(os.path.join(self.projects, "example-project", "design.md"), "# Canonical Design\n")
        self.write(self.webp(".gallery-folders.json"), json.dumps({"example-project/item-b": "example-project/design"}))
        old = self.webp("example-project", "item-b", "keep.webp")
        self.write(old, "existing bytes\n")
        git(self.clone, "add", "--", ".gallery-folders.json", "example-project/item-b/keep.webp")
        git(self.clone, "commit", "-m", "alias and existing picture")
        self.pic("item-b/extra.png", at(14, 44), (20, 40, 60))
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        folder = self.webp("example-project", "design")
        self.assertTrue(os.path.isfile(os.path.join(folder, self.name(at(14, 34), "mockup", "d1"))))
        self.assertTrue(os.path.isfile(os.path.join(folder, self.name(at(14, 35), "shot", "p1"))))
        self.assertTrue(os.path.isfile(os.path.join(folder, self.name(at(14, 44), "shot", "extra"))))
        self.assertEqual(Path(old).read_text(encoding="utf-8"), "existing bytes\n")
        readme = Path(folder, "README.md").read_text(encoding="utf-8")
        self.assertTrue(readme.startswith("# Canonical Design\n"), readme)

    def test_a_bad_alias_or_manifest_stops_the_run_before_it_writes(self):
        broken = (
            ("unsafe alias", gallery.ALIASES, json.dumps({"example-project/item-b": "../../outside"})),
            ("alias that is no string", gallery.ALIASES, json.dumps({"example-project/item-b": 1})),
            ("manifest that is no object", gallery.MANIFEST, "[]"),
            ("manifest without its lists", gallery.MANIFEST, "{}"),
            ("manifest with falsy values", gallery.MANIFEST, json.dumps({"present": "", "removed": {}})),
            ("alias with a drive", gallery.ALIASES, json.dumps({"example-project/item-b": "C:/outside"})),
        )
        for label, name, text in broken:
            with self.subTest(label):
                self.write(self.webp(name), text)
                git(self.clone, "add", "--", name)
                git(self.clone, "commit", "-m", label)
                code, out = self.run_gallery()
                self.assertEqual(code, 1, out)
                self.assertIn(name, self.result()["problems"]["run"])
                self.assertEqual(self.result()["added"], 0)
                self.assertEqual(git(self.clone, "status", "--porcelain").stdout, "")
                git(self.clone, "rm", "-q", "--", name)
                git(self.clone, "commit", "-m", f"remove {label}")

    @unittest.skipIf(os.name == "nt", "making a symlink needs a right Windows does not give by default")
    def test_a_linked_manifest_is_refused_and_its_target_is_not_written(self):
        target = os.path.join(self.home, "outside.json")
        os.symlink(target, self.webp(gallery.MANIFEST))  # broken: the target does not exist
        git(self.clone, "add", "--", gallery.MANIFEST)
        git(self.clone, "commit", "-m", "link")
        code, out = self.run_gallery()
        self.assertEqual(code, 1, out)
        self.assertIn("is a link", self.result()["problems"]["run"])
        self.assertFalse(os.path.exists(target))

    def test_a_conflict_with_a_manifest_without_removed_is_left_to_hand_work(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        other = os.path.join(self.home, "other")
        subprocess.run(["git", "clone", self.origin, other], capture_output=True, check=True)
        git(other, "config", "user.email", "test@example.test")
        git(other, "config", "user.name", "Test")
        for folder, text in ((self.clone, '{"present": [], "removed": []}\n'), (other, "{}\n")):
            self.write(os.path.join(folder, gallery.MANIFEST), text)
            git(folder, "add", "--", gallery.MANIFEST)
            git(folder, "commit", "-m", "manifest")
        git(other, "push")
        code, out = self.run_gallery()
        self.assertEqual(code, 1, out)
        self.assertIn("invalid removed list", self.result()["problems"]["clone"])
        self.assertEqual(git(self.clone, "status", "--porcelain").stdout, "")
        self.assertNotEqual(git(self.clone, "symbolic-ref", "-q", "HEAD", check=False).stdout, "")

    @unittest.skipIf(os.name == "nt", "making a symlink needs a right Windows does not give by default")
    def test_a_linked_feature_folder_is_reported_and_the_rest_is_copied(self):
        target = os.path.join(self.home, "elsewhere")
        os.makedirs(target)
        link = os.path.join(self.projects, "example-project", "20270101-linked")
        os.symlink(target, link)
        self.pic("projects/example-project/20270101-linked/shot.png", at(14, 45), (9, 9, 9))
        code, out = self.run_gallery()
        self.assertEqual(code, 1, out)
        self.assertEqual(list(self.result()["problems"]), [f"projects:{link}"])
        self.assertEqual(self.result()["added"], 5)

    def test_small_changes_share_a_readme_and_existing_files_stay(self):
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        small = self.webp("example-project", "small-changes")
        first = self.name(at(14, 34), "mockup", "d1", "design")
        other = self.name(at(14, 35), "shot", "p1", "item-b")
        text = Path(small, "README.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Small changes\n"), text)
        self.assertIn(first, text)
        self.assertIn(other, text)
        self.pic("projects/example-project/design/second.png", at(14, 45), (2, 30, 40))
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        second = self.name(at(14, 45), "mockup", "second", "design")
        self.assertTrue(os.path.isfile(os.path.join(small, second)))
        self.pic("projects/example-project/design/third.png", at(14, 46), (3, 40, 50))
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        third = self.name(at(14, 46), "mockup", "third")
        self.assertTrue(os.path.isfile(self.webp("example-project", "design", third)))
        self.assertTrue(os.path.isfile(os.path.join(small, first)))
        self.assertTrue(os.path.isfile(os.path.join(small, second)))

    def test_a_feature_with_its_own_folder_keeps_getting_its_pictures_there(self):
        self.pic("projects/example-project/design/second.png", at(14, 45), (2, 30, 40))
        self.pic("projects/example-project/design/third.png", at(14, 46), (3, 40, 50))
        self.assertEqual(self.run_gallery()[0], 0)
        own = self.webp("example-project", "design")
        for name in sorted(n for n in os.listdir(own) if n.endswith(".webp"))[1:]:  # leave one picture there
            git(self.clone, "rm", "-q", "--", f"example-project/design/{name}")
        self.assertEqual(len([n for n in os.listdir(own) if n.endswith(".webp")]), 1)
        git(self.clone, "commit", "-q", "-m", "keep one picture")
        self.pic("projects/example-project/design/later.png", at(14, 47), (4, 50, 60))
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        later = self.name(at(14, 47), "mockup", "later")
        self.assertTrue(os.path.isfile(self.webp("example-project", "design", later)), out)

    def test_small_change_feature_names_do_not_match_prefixes(self):
        head = {
            "claude-improvement/small-changes/20261223-1200-shot-20261223-progress-page--one.webp": "own",
            "claude-improvement/small-changes/20261223-1201-shot-20261223-progress-page-plain-and-small--two.webp": "other",
        }
        short = gallery.existing_feature_blobs(head, "claude-improvement", "20261223-progress-page", {})
        long = gallery.existing_feature_blobs(head, "claude-improvement", "20261223-progress-page-plain-and-small", {})
        self.assertEqual(short, {"own"})
        self.assertEqual(long, {"other"})

    def test_gallery_skips_ref_files(self):
        self.pic("projects/claude-improvement/20261228-feature-x/ref/picture.png", at(14, 47), (4, 50, 60))
        self.write(os.path.join(self.projects, "claude-improvement", "20261228-feature-x", "ref", "README.md"),
                   "# Reference\n\nSource: https://example.test\nLicence: CC0-1.0\n")
        code, out = self.run_gallery()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.result()["added"], 5)
        self.assertFalse([p for p in Path(self.clone).rglob("*") if "ref" in p.parts])

    def test_a_dirty_ref_clone_does_not_block_the_gallery(self):
        self.write(self.ref("hand.txt"), "hand work\n")
        code, out = self.run_gallery(ref_clone=self.ref_clone)
        self.assertEqual(code, 1, out)
        self.assertEqual(self.result()["added"], 5)
        self.assertEqual(self.result()["problems"], {})
        self.assertIn("clone", self.result("ref.json")["problems"])
        origin = subprocess.run(["git", "--git-dir", self.origin, "log", "--oneline"],
                                capture_output=True, text=True).stdout
        self.assertIn("Add 5 pictures", origin)


class RefTests(unittest.TestCase):
    """Reference copying needs no Pillow and never uses the real projects or clones."""

    @classmethod
    def setUpClass(cls):
        """The repo around the projects and the clones in it, built once: each test gets a copy."""
        cls.template = template_folder(cls)
        subprocess.run(["git", "init", "-b", "main", cls.template], capture_output=True, check=True)
        make_clones(cls.template)

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="rs-ref-test-")
        self.addCleanup(remove_tree, self.home)
        self.items = os.path.join(self.home, "items")
        self.projects = os.path.join(self.home, "projects")
        self.state = os.path.join(self.home, "state")
        for folder in (self.items, self.projects, self.state):
            os.makedirs(folder)
        copy_repos(self.template, self.home)
        self.write(os.path.join(self.home, ".gitignore"), "projects/**/ref/\n")
        self.origin = os.path.join(self.home, "origin.git")
        self.clone = os.path.join(self.home, "clone")
        self.ref_origin = os.path.join(self.home, "ref-origin.git")
        self.ref_clone = os.path.join(self.home, "ref-clone")
        self.feature = "20261228-feature-x"
        self.source = os.path.join(self.projects, "claude-improvement", self.feature, "ref")
        self.write(os.path.join(self.source, "README.md"),
                   "# Reference\n\nSource: https://example.test/source\nLicence: CC0-1.0\nFetch: fetch.py\n")
        self.write(os.path.join(self.source, "notes.txt"), "plain reference\n")
        self.write(os.path.join(self.source, "fetch.py"), "print('fetch')\n")
        with open(os.path.join(self.source, "binary.dat"), "wb") as f:
            f.write(b"\x00\xff\x10binary")

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def run_ref(self, clone=None, ref_clone=None):
        args = argparse.Namespace(clone=clone, ref_clone=ref_clone or self.ref_clone, items=self.items,
                                  projects=self.projects, folder=self.state)
        return gallery.run(args)

    def result(self):
        with open(os.path.join(self.state, "ref.json"), encoding="utf-8") as f:
            return json.load(f)

    def destination(self, name):
        return self.ref("claude-improvement", self.feature, name)

    def ref(self, *parts):
        return os.path.join(self.ref_clone, *parts)

    def deny_scan(self, path):
        real_scandir = os.scandir

        def scandir(candidate):
            if os.fspath(candidate) == path:
                raise PermissionError(13, "Permission denied", path)
            return real_scandir(candidate)

        return mock.patch.object(gallery.os, "scandir", side_effect=scandir)

    def test_an_unreadable_project_folder_is_reported_and_siblings_continue(self):
        denied = os.path.join(self.projects, "claude-improvement")
        other = os.path.join(self.projects, "other", "20270101-other", "ref")
        self.write(os.path.join(other, "README.md"), "# Reference\n")
        self.write(os.path.join(other, "data.txt"), "readable sibling\n")
        with self.deny_scan(denied):
            added, _ = self.run_ref()
        self.assertEqual(added, 2)
        problems = self.result()["problems"]
        self.assertIn("Permission denied", problems[f"ref:{denied}"])
        self.assertTrue(os.path.isfile(self.ref("other", "20270101-other", "data.txt")))
        self.assertFalse(os.path.exists(self.ref("claude-improvement")))

    def test_an_unreadable_ref_folder_is_reported_and_siblings_continue(self):
        denied = os.path.join(self.source, "denied")
        self.write(os.path.join(denied, "hidden.txt"), "unreadable\n")
        self.write(os.path.join(self.source, "valid", "kept.txt"), "readable sibling\n")
        with self.deny_scan(denied):
            added, _ = self.run_ref()
        self.assertEqual(added, 5)
        problems = self.result()["problems"]
        self.assertIn("Permission denied", problems[f"ref:{denied}"])
        self.assertTrue(os.path.isfile(self.destination("valid/kept.txt")))
        self.assertFalse(os.path.exists(self.destination("denied")))

    def test_collect_ref_unreadable_root_reports_error_and_continues_siblings(self):
        other = os.path.join(self.projects, "other", "20270101-other", "ref")
        self.write(os.path.join(other, "README.md"), "# Reference\n")
        self.write(os.path.join(other, "data.txt"), "readable sibling\n")
        real_stat = os.stat

        def stat(candidate, *args, **kwargs):
            if os.fspath(candidate).startswith(self.source + os.sep):
                raise PermissionError(13, "Permission denied", candidate)
            return real_stat(candidate, *args, **kwargs)

        with self.deny_scan(self.source), mock.patch.object(gallery.os, "stat", side_effect=stat):
            added, _ = self.run_ref()
        self.assertEqual(added, 2)
        problems = self.result()["problems"]
        self.assertIn("Permission denied", problems[f"ref:{self.source}"])
        self.assertNotIn("no README.md", problems[f"ref:{self.source}"])
        self.assertTrue(os.path.isfile(self.ref("other", "20270101-other", "data.txt")))
        self.assertFalse(os.path.exists(self.ref("claude-improvement", self.feature)))

    def test_collect_ref_readme_stat_error_reports_error_and_continues_siblings(self):
        other = os.path.join(self.projects, "other", "20270101-other", "ref")
        self.write(os.path.join(other, "README.md"), "# Reference\n")
        self.write(os.path.join(other, "data.txt"), "readable sibling\n")
        readme = os.path.join(self.source, "README.md")
        real_stat = os.stat

        def stat(candidate, *args, **kwargs):
            if os.fspath(candidate) == readme:
                raise PermissionError(13, "Permission denied", candidate)
            return real_stat(candidate, *args, **kwargs)

        with mock.patch.object(gallery.os, "stat", side_effect=stat):
            added, _ = self.run_ref()
        self.assertEqual(added, 2)
        problems = self.result()["problems"]
        self.assertIn("Permission denied", problems[f"ref:{self.source}"])
        self.assertIn(self.source, problems[f"ref:{self.source}"])
        self.assertNotIn("no README.md", problems[f"ref:{self.source}"])
        self.assertTrue(os.path.isfile(self.ref("other", "20270101-other", "data.txt")))
        self.assertFalse(os.path.exists(self.ref("claude-improvement", self.feature)))

    @unittest.skipIf(os.name == "nt", "making a symlink needs a right Windows does not give by default")
    def test_a_linked_folder_in_ref_is_reported(self):
        target = os.path.join(self.home, "elsewhere")
        self.write(os.path.join(target, "data.txt"), "linked\n")
        link = os.path.join(self.source, "linked")
        os.symlink(target, link)
        _, problems = self.run_ref()
        self.assertIn("was not copied", self.result()["problems"][f"ref:{link}"])
        self.assertFalse(os.path.exists(self.destination("linked")))

    @unittest.skipIf(os.name == "nt", "making a symlink needs a right Windows does not give by default")
    def test_a_linked_file_in_ref_is_reported(self):
        target = os.path.join(self.home, "outside.bin")
        self.write(target, "outside\n")
        link = os.path.join(self.source, "linked.bin")
        os.symlink(target, link)
        self.run_ref()
        self.assertIn("was not copied", self.result()["problems"][f"ref:{link}"])
        self.assertFalse(os.path.exists(self.destination("linked.bin")))

    @unittest.skipIf(os.name == "nt", "making a symlink needs a right Windows does not give by default")
    def test_a_linked_ref_folder_is_reported(self):
        target = os.path.join(self.home, "elsewhere")
        os.rename(self.source, target)
        os.symlink(target, self.source)
        added, _ = self.run_ref()
        self.assertEqual(added, 0)
        self.assertIn("was not copied", self.result()["problems"][f"ref:{self.source}"])

    def test_a_file_that_git_does_not_stage_is_reported(self):
        real_git = gallery.git

        def git_without_add(clone, *args, **kwargs):
            return "" if args[0] == "add" else real_git(clone, *args, **kwargs)

        with mock.patch.object(gallery, "git", git_without_add):
            self.run_ref()
        rel = f"claude-improvement/{self.feature}/notes.txt"
        self.assertIn("did not stage", self.result()["problems"][f"ref:{rel}"])

    def test_ignored_ref_files_copy_unchanged(self):
        added, problems = self.run_ref()
        self.assertEqual(problems, {})
        self.assertEqual(added, 4)
        for name in ("README.md", "notes.txt", "fetch.py", "binary.dat"):
            with open(os.path.join(self.source, name), "rb") as f:
                expected = f.read()
            with open(self.destination(name), "rb") as f:
                self.assertEqual(f.read(), expected, name)
        ignored = git(self.projects, "check-ignore", "-q", "--",
                      f"claude-improvement/{self.feature}/ref/notes.txt", check=False)
        self.assertEqual(ignored.returncode, 0, "the fixture must prove that ref/ is ignored")
        log = subprocess.run(["git", "--git-dir", self.ref_origin, "log", "--oneline"],
                             capture_output=True, text=True).stdout
        self.assertIn(f"Add 4 reference files in claude-improvement/{self.feature}", log)
        self.assertEqual(self.result()["added"], 4)
        self.assertNotIn("sources", self.result())

    def test_ignored_ref_files_are_forced_into_the_commit(self):
        self.write(os.path.join(self.source, ".gitignore"), "data/\n")
        self.write(os.path.join(self.source, "data", "big.txt"), "reference data\n")
        added, problems = self.run_ref()
        self.assertEqual(problems, {})
        self.assertEqual(added, 6)
        rel = f"claude-improvement/{self.feature}/data/big.txt"
        self.assertEqual(git(self.ref_clone, "ls-tree", "-r", "--name-only", "HEAD", "--", rel).stdout.strip(), rel)
        self.assertEqual(Path(self.destination("data/big.txt")).read_text(encoding="utf-8"), "reference data\n")

    def test_nested_git_data_is_reported_and_its_files_are_ordinary_blobs(self):
        dataset = os.path.join(self.source, "set")
        self.write(os.path.join(dataset, ".git", "config"), "[core]\n\trepositoryformatversion = 0\n")
        self.write(os.path.join(dataset, "data.txt"), "dataset\n")
        added, _ = self.run_ref()
        self.assertEqual(added, 5)
        problems = self.result()["problems"]
        self.assertIn(f"ref:{os.path.join(dataset, '.git')}", problems)
        self.assertIn("Git data", problems[f"ref:{os.path.join(dataset, '.git')}"])
        self.assertFalse(os.path.exists(self.destination("set/.git")))
        tree = git(self.ref_clone, "ls-tree", "-r", "HEAD").stdout
        self.assertIn("100644 blob", tree)
        self.assertIn(f"claude-improvement/{self.feature}/set/data.txt", tree)
        self.assertNotIn("160000 commit", tree)

    def test_a_ref_folder_without_readme_is_not_published(self):
        os.remove(os.path.join(self.source, "README.md"))
        added, problems = self.run_ref()
        self.assertEqual(added, 0)
        self.assertIn("no README.md", " ".join(problems.values()))
        self.assertFalse(os.path.exists(self.ref("claude-improvement", self.feature)))

    def test_line_ends_are_kept_with_autocrlf_on(self):
        git(self.ref_clone, "config", "core.autocrlf", "true")
        self.write(os.path.join(self.ref_clone, ".gitattributes"), "* text=auto eol=crlf ident\n")  # made by hand
        git(self.ref_clone, "add", "--", ".gitattributes")
        git(self.ref_clone, "commit", "-m", "hand-made attributes")
        files = {"crlf.csv": b"a;b\r\n1;2\r\n", "lf.csv": b"a;b\n1;2\n", "ident.txt": b"$Id$\n"}
        for name, data in files.items():
            with open(os.path.join(self.source, name), "wb") as f:
                f.write(data)
        self.write(os.path.join(self.source, ".gitattributes"), "*.csv text eol=crlf\n")
        _, problems = self.run_ref()
        self.assertEqual(list(problems), [f"ref:ref:{os.path.join(self.source, '.gitattributes')}"])
        fresh = os.path.join(self.home, "fresh")
        subprocess.run(["git", "clone", "-c", "core.autocrlf=true", self.ref_origin, fresh],
                       capture_output=True, check=True)
        for name, data in files.items():
            self.assertEqual(Path(fresh, "claude-improvement", self.feature, name).read_bytes(), data, name)

    def test_attributes_below_the_root_of_the_ref_clone_stop_the_copy(self):
        self.write(self.destination(".gitattributes"), "*.txt text eol=crlf\n")
        git(self.ref_clone, "add", "--", f"claude-improvement/{self.feature}/.gitattributes")
        git(self.ref_clone, "commit", "-m", "hand-made attributes")
        added, problems = self.run_ref()
        self.assertEqual(added, 0)
        self.assertIn(f"claude-improvement/{self.feature}/.gitattributes", problems["ref:run"])
        self.assertFalse(os.path.exists(self.destination("notes.txt")))

    def test_a_root_line_added_later_by_hand_is_overruled(self):
        self.assertEqual(self.run_ref()[1], {})
        with open(self.ref(".gitattributes"), "a", encoding="utf-8") as f:
            f.write("* text eol=crlf\n")
        git(self.ref_clone, "commit", "-am", "hand-made attributes")
        self.assertEqual(self.run_ref(), (0, {}))
        committed = git(self.ref_clone, "show", "HEAD:.gitattributes").stdout
        self.assertEqual(committed.rstrip().split("\n")[-1], gallery.KEEP_BYTES)

    def test_text_that_is_not_utf8_is_scanned(self):
        files = {"key.txt": ("-----BEGIN " + "PRIVATE KEY-----\n").encode("utf-16"),
                 "statement.csv": "Café; GB82 WEST 1234 5698 7654 32\n".encode("cp1252")}
        for name, data in files.items():
            with open(os.path.join(self.source, name), "wb") as f:
                f.write(data)
        added, problems = self.run_ref()
        self.assertEqual(added, 4)
        for name in files:
            self.assertFalse(os.path.exists(self.destination(name)), name)
        self.assertEqual(len(problems), 2, problems)

    def test_a_copied_file_is_not_scanned_again(self):
        self.assertEqual(self.run_ref()[1], {})
        with mock.patch.object(gallery, "ref_text_problem") as scan:
            self.assertEqual(self.run_ref(), (0, {}))
        scan.assert_not_called()

    def test_a_ref_folder_in_scratch_or_a_snapshot_is_left_alone(self):
        for folder in ("work", "before", "after", ".cache"):
            self.write(os.path.join(self.projects, "p", "20270101-x", folder, "clone", "ref", "data.txt"), "data\n")
        added, problems = self.run_ref()
        self.assertEqual((added, problems), (4, {}))

    def test_ref_folders_outside_the_supported_layout_are_reported(self):
        undated = os.path.join(self.projects, "p", "undated", "ref")
        deeper = os.path.join(self.projects, "vps", "site", "20270103-z", "ref")
        for ref in (undated, deeper):
            self.write(os.path.join(ref, "README.md"), "# Reference\n")
            self.write(os.path.join(ref, "data.txt"), "data\n")
        added, _ = self.run_ref()
        self.assertEqual(added, 4)
        problems = self.result()["problems"]
        self.assertIn("projects/p/{yyyyMMdd}-{slug}/ref/", problems[f"ref:{undated}"])
        self.assertIn("projects/vps/20270103-z/ref/", problems[f"ref:{deeper}"])
        self.assertFalse(os.path.exists(self.ref("p")))
        self.assertFalse(os.path.exists(self.ref("vps")))

    def test_secret_and_bank_text_is_rejected_without_logging_values(self):
        self.write(os.path.join(self.source, "secret.txt"), "-----BEGIN " + "PRIVATE KEY-----\n")
        self.write(os.path.join(self.source, "statement.csv"),
                   "Example identifier: GB82 WEST 1234 5698 7654 32\n")
        statements = {
            "statement-eur.csv": "Example identifier: GB82WEST12345698765432 EUR 100\n",
            "statement-date.csv": "Example identifier: GB82WEST12345698765432 2027-01-01 12,50\n",
            "statement-lower.csv": "Example identifier: gb82west12345698765432\n",
        }
        for name, line in statements.items():
            self.write(os.path.join(self.source, name), line)
        self.write(os.path.join(self.source, "account.csv"), "Rekening: 123456789\n")
        added, problems = self.run_ref()
        self.assertEqual(added, 4)
        for name in ("secret.txt", "statement.csv", "account.csv", *statements):
            self.assertFalse(os.path.exists(self.destination(name)), name)
        text = " ".join(problems.values())
        self.assertIn("possible secret", text)
        self.assertIn("possible bank data", text)
        self.assertNotIn("GB82", text)
        self.assertTrue(os.path.isfile(self.destination("notes.txt")))

    def test_ref_uses_the_sync_secret_scan(self):
        self.write(os.path.join(self.source, "table.md"), "| password | Zomer4821kast |\n")
        self.write(os.path.join(self.source, "bold.md"), "**Password:** Zomer4821kast\n")
        self.write(os.path.join(self.source, "fetch_expression.py"), "token = get_token()\n")
        added, problems = self.run_ref()
        self.assertEqual(added, 5)
        self.assertFalse(os.path.exists(self.destination("table.md")))
        self.assertFalse(os.path.exists(self.destination("bold.md")))
        self.assertTrue(os.path.isfile(self.destination("fetch_expression.py")))
        self.assertEqual(sum("possible secret" in text for text in problems.values()), 2, problems)

    def test_a_file_over_the_github_limit_is_rejected_before_copying(self):
        with open(os.path.join(self.source, "huge.bin"), "wb") as f:
            f.truncate(gallery.MAX_REF_BYTES + 1)
        added, problems = self.run_ref()
        self.assertEqual(added, 4)
        self.assertIn("100 MB", " ".join(problems.values()))
        self.assertFalse(os.path.exists(self.destination("huge.bin")))

    def test_a_destination_collision_is_not_overwritten(self):
        destination = self.destination("notes.txt")
        self.write(destination, "different bytes\n")
        git(self.ref_clone, "add", "--", f"claude-improvement/{self.feature}/notes.txt")
        git(self.ref_clone, "commit", "-m", "hand work")
        added, problems = self.run_ref()
        self.assertEqual(added, 3)
        self.assertIn("different bytes", " ".join(problems.values()))
        self.assertEqual(Path(destination).read_text(encoding="utf-8"), "different bytes\n")
        self.assertTrue(os.path.isfile(self.destination("binary.dat")))

    def test_a_dirty_gallery_does_not_block_ref(self):
        self.write(os.path.join(self.clone, "hand.txt"), "hand work\n")
        added, problems = self.run_ref(clone=self.clone)
        self.assertEqual(added, 4)
        self.assertIn("gallery:clone", problems)
        log = subprocess.run(["git", "--git-dir", self.ref_origin, "log", "--oneline"],
                             capture_output=True, text=True).stdout
        self.assertIn("Add 4 reference files", log)

    def test_a_manifest_pull_conflict_is_not_resolved_for_ref(self):
        manifest = os.path.join(self.ref_clone, gallery.MANIFEST)
        self.write(manifest, json.dumps({"hand": "base", "shared": "base"}, indent=1) + "\n")
        git(self.ref_clone, "add", "--", gallery.MANIFEST)
        git(self.ref_clone, "commit", "-m", "hand-written Ref data")
        git(self.ref_clone, "push", "-u", "origin", "main")
        other = os.path.join(self.home, "other-ref")
        subprocess.run(["git", "clone", self.ref_origin, other], capture_output=True, check=True)
        git(other, "config", "user.email", "test@example.test")
        git(other, "config", "user.name", "Test")
        local = {"hand": "local", "localOnly": "keep me", "shared": "local"}
        remote = {"hand": "remote", "remoteOnly": "keep me too", "shared": "remote"}
        for folder, data, message in ((self.ref_clone, local, "local Ref data"), (other, remote, "remote Ref data")):
            self.write(os.path.join(folder, gallery.MANIFEST), json.dumps(data, indent=1) + "\n")
            git(folder, "add", "--", gallery.MANIFEST)
            git(folder, "commit", "-m", message)
        git(other, "push")

        added, problems = self.run_ref()
        self.assertEqual(added, 0)
        self.assertIn("pull --rebase", problems["ref:clone"])
        with open(manifest, encoding="utf-8") as f:
            self.assertEqual(json.load(f), local)
        self.assertEqual(git(self.ref_clone, "status", "--porcelain").stdout, "")
        self.assertNotEqual(git(self.ref_clone, "symbolic-ref", "-q", "HEAD", check=False).stdout, "")

    def test_an_explicit_missing_ref_clone_fails_loud(self):
        added, problems = self.run_ref(ref_clone=os.path.join(self.home, "missing"))
        self.assertEqual(added, 0)
        self.assertIn("ref:clone", problems)
        self.assertIn("no clone", problems["ref:clone"])


class TextScanTests(unittest.TestCase):
    """CPU-time limits exclude descheduling by the parallel test runner."""

    def test_bank_field_does_not_scan_blank_lines_quadratically(self):
        text = "\n" * 20000 + "Rekening: 123456789\n"
        started = time.process_time()
        match = gallery.BANK_FIELD.search(text)
        elapsed = time.process_time() - started
        self.assertIsNotNone(match)
        self.assertLess(elapsed, 2.0)

    def test_iban_search_does_not_copy_the_rest_of_the_text_at_each_match(self):
        text = "NL3603;x\n" * 350000  # the start of an IBAN, over and over
        started = time.process_time()
        found = gallery.valid_iban(text)
        elapsed = time.process_time() - started
        self.assertFalse(found)
        self.assertLess(elapsed, 2.0)

    def test_iban_needs_a_known_country_and_its_length(self):
        body = "ABNA0417164300"
        check = 98 - int("".join(str(int(char, 36)) for char in body + "ZZ00")) % 97
        self.assertFalse(gallery.valid_iban(f"ZZ{check:02d}{body}"))  # right check digits, no such country
        self.assertTrue(gallery.valid_iban("NL91ABNA0417164300TAIL"))  # text stuck to the end
        self.assertTrue(gallery.valid_iban("nl91 abna 0417 1643 00"))
        longer = body + "1"  # a Dutch IBAN has 18 characters, this candidate 19
        check = 98 - int("".join(str(int(char, 36)) for char in longer + "NL00")) % 97
        self.assertFalse(gallery.valid_iban(f"NL{check:02d}{longer}"))


class OptionalCloneTests(unittest.TestCase):
    def test_default_names_come_from_the_setup_folder(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.object(gallery, "RS_ROOT", os.path.join(home, "MySetup")):
            self.assertEqual(gallery.default_clone(), os.path.join(home, "MySetup.Gallery"))
            self.assertEqual(gallery.default_ref_clone(), os.path.join(home, "MySetup.Ref"))

    def test_no_default_clone_is_a_quiet_noop(self):
        with tempfile.TemporaryDirectory() as home:
            missing_gallery = os.path.join(home, "none.Gallery")
            missing_ref = os.path.join(home, "none.Ref")
            argv = ["gallery.py", "--folder", os.path.join(home, "state")]
            with mock.patch.object(gallery, "default_clone", return_value=missing_gallery), \
                    mock.patch.object(gallery, "default_ref_clone", return_value=missing_ref), \
                    mock.patch.object(sys, "argv", argv):
                self.assertEqual(gallery.main(), 0)
            self.assertFalse(os.path.exists(os.path.join(home, "state", "gallery.json")))
            self.assertFalse(os.path.exists(os.path.join(home, "state", "ref.json")))


if __name__ == "__main__":
    unittest.main()
