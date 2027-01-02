"""Tests of time_hooks.py: what it copies into its temp folder, and that the folder goes: after a normal end, an error or a
stop, and, when a run was killed, at the next start. Only its own folders: each condition of that has a test where the
folder that fails it keeps its files. Also git_fixture.remove_tree, which the removal uses."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import os
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

from git_fixture import load, remove_tree

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "time_hooks.py"
th = load("time_hooks", SCRIPT)
LINUX = sys.platform.startswith("linux")
NOT_ROOT = LINUX and os.getuid() != 0  # root may do all, whatever the mode says


def mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


class Folders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rs-time-hooks-test-")
        self.addCleanup(remove_tree, self.tmp)
        self.outside = os.path.join(self.tmp, "outside")
        os.makedirs(self.outside)
        self.precious = os.path.join(self.outside, "precious.txt")
        Path(self.precious).write_text("keep me")

    def leftover(self, name="rs-ai-timing-old", mark=True, age=120):
        """A folder as a killed run leaves it: a file, a subfolder with a file and the mark, last changed `age` s ago."""
        folder = os.path.join(self.tmp, name)
        os.makedirs(os.path.join(folder, "rs"))
        Path(folder, "keep.txt").write_text("x")
        Path(folder, "rs", "file.txt").write_text("x")
        if mark:
            Path(folder, th.MARK).write_bytes(b"")
        self.age(folder, age)
        return folder

    def age(self, path, seconds):
        then = time.time() - seconds
        os.utime(path, (then, then), follow_symlinks=os.utime not in os.supports_follow_symlinks)

    def clean(self):
        th.remove_leftovers([self.tmp])

    def assert_whole(self, folder):
        self.assertTrue(os.path.isfile(os.path.join(folder, "keep.txt")), folder)
        self.assertTrue(os.path.isfile(os.path.join(folder, "rs", "file.txt")), folder)


class LeftoverTests(Folders):
    def test_a_leftover_of_a_run_is_removed(self):
        folder = self.leftover()
        self.clean()
        self.assertFalse(os.path.lexists(folder))

    def test_a_folder_with_another_name_stays(self):
        folder = self.leftover("rs-ai-other")
        self.clean()
        self.assert_whole(folder)
        os.rename(folder, folder + "-not")
        os.rename(folder + "-not", os.path.join(self.tmp, "rs-ai-timing-now"))
        self.clean()
        self.assertFalse(os.path.lexists(os.path.join(self.tmp, "rs-ai-timing-now")))

    @unittest.skipUnless(LINUX, "a symlink needs rights on Windows: the junction test covers it there")
    def test_a_link_to_a_folder_stays_and_keeps_its_files(self):
        target = self.leftover("somewhere-else")
        link = os.path.join(self.tmp, "rs-ai-timing-link")
        os.symlink(target, link)
        self.age(link, 120)
        self.clean()
        self.assert_whole(target)
        self.assertTrue(os.path.islink(link))

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_a_junction_stays_and_keeps_its_files(self):
        import _winapi
        target = self.leftover("somewhere-else")
        link = os.path.join(self.tmp, "rs-ai-timing-junction")
        _winapi.CreateJunction(target, link)
        with unittest.mock.patch.object(th, "MIN_AGE", -1):
            self.clean()
        self.assert_whole(target)

    @unittest.skipUnless(LINUX, "Windows has no owner to compare")
    def test_a_folder_of_another_user_stays(self):
        folder, me = self.leftover(), os.getuid()
        with unittest.mock.patch.object(os, "getuid", lambda: me + 1):
            self.clean()
        self.assert_whole(folder)
        self.clean()
        self.assertFalse(os.path.lexists(folder))

    def test_a_folder_without_the_mark_stays(self):
        folder = self.leftover(mark=False)
        self.clean()
        self.assert_whole(folder)

    def test_a_mark_that_is_a_folder_does_not_count(self):
        folder = self.leftover(mark=False)
        os.mkdir(os.path.join(folder, th.MARK))
        self.age(folder, 120)
        self.clean()
        self.assert_whole(folder)

    @unittest.skipUnless(LINUX, "a symlink needs rights on Windows")
    def test_a_mark_that_is_a_link_does_not_count(self):
        folder = self.leftover(mark=False)
        os.symlink(self.precious, os.path.join(folder, th.MARK))
        self.age(folder, 120)
        self.clean()
        self.assert_whole(folder)

    def test_a_folder_of_a_run_that_still_holds_its_mark_stays(self):
        folder = self.leftover()
        held = th.take_mark(folder)
        self.assertIsNotNone(held)
        try:
            self.clean()
            self.assert_whole(folder)
        finally:
            th.release_mark(held)
        self.clean()
        self.assertFalse(os.path.lexists(folder))

    def test_a_folder_under_a_minute_old_stays(self):
        folder = self.leftover(age=30)
        self.clean()
        self.assert_whole(folder)
        self.age(folder, 61)
        self.clean()
        self.assertFalse(os.path.lexists(folder))

    @unittest.skipUnless(LINUX, "a symlink needs rights on Windows")
    def test_what_a_link_in_a_leftover_points_to_keeps_its_files_and_its_mode(self):
        os.chmod(self.precious, 0o400)
        os.chmod(self.outside, 0o500)
        self.addCleanup(os.chmod, self.outside, 0o700)
        folder = self.leftover()
        locked = os.path.join(folder, "rs")
        for parent in (folder, locked):  # the second in a folder that only lets a removal through after a change of mode
            os.symlink(self.outside, os.path.join(parent, "to-folder"))
            os.symlink(self.precious, os.path.join(parent, "to-file"))
        os.chmod(locked, 0o500)
        self.age(folder, 120)
        self.clean()
        self.assertFalse(os.path.lexists(folder))
        self.assertEqual((Path(self.precious).read_text(), mode(self.precious), mode(self.outside)), ("keep me", 0o400, 0o500))

    def test_a_leftover_that_cannot_be_removed_gives_one_line_and_the_rest_goes_on(self):
        stuck, other = self.leftover("rs-ai-timing-stuck"), self.leftover("rs-ai-timing-other")

        def refuse(path):
            if "stuck" in str(path):
                raise PermissionError("nope, not this one")
            remove_tree(path)

        errors = io.StringIO()
        with unittest.mock.patch.object(th, "remove_tree", refuse), contextlib.redirect_stderr(errors):
            self.clean()
        self.assertEqual(len(errors.getvalue().splitlines()), 1, errors.getvalue())
        self.assertIn(stuck, errors.getvalue())
        self.assertIn("nope, not this one", errors.getvalue())
        self.assertFalse(os.path.lexists(other))
        self.assertTrue(os.path.isfile(os.path.join(stuck, th.MARK)), "the next start must still know it")

    def test_each_temp_folder_is_looked_in_once(self):
        with unittest.mock.patch.dict(os.environ, {"TMPDIR": self.tmp, "TEMP": self.tmp, "TMP": self.outside}), \
                unittest.mock.patch.object(tempfile, "tempdir", self.tmp):
            found = th.temp_folders()
        expected = [os.path.realpath(self.tmp), os.path.realpath(self.outside)] + ([os.path.realpath("/tmp")] if LINUX else [])
        self.assertEqual(sorted(found), sorted(set(expected)))


class CopyTests(Folders):
    def git(self, *args):
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=T", "-c", "user.email=t@example.invalid", *args],
                       check=True, capture_output=True)

    def put(self, name, text="x"):
        path = Path(self.repo, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def test_only_tracked_files_are_copied_as_they_are_on_disk(self):
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.repo)
        self.git("init", "-q", "-b", "main")
        self.put(".gitignore", "work/\n")
        self.put("projects/a/README.md", "committed")
        self.put("projects/a/gone.md")
        self.put("projects/a/20261230-note/log.txt")
        self.put("me/café.md")
        self.put("other/not-asked.md")
        if LINUX:
            os.symlink(self.precious, os.path.join(self.repo, "projects", "a", "link.md"))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "seed")
        self.put("projects/a/README.md", "changed on disk")
        self.put("projects/a/work/big.bin")
        self.put("projects/a/untracked.md")
        os.unlink(os.path.join(self.repo, "projects", "a", "gone.md"))
        target = os.path.join(self.tmp, "copy")
        th.copy_tracked(self.repo, target, ("me", "projects"))
        copied = sorted(p.relative_to(target).as_posix() for p in Path(target).rglob("*") if not p.is_dir())
        self.assertEqual(copied, ["me/café.md", "projects/a/README.md"])
        self.assertEqual(Path(target, "projects", "a", "README.md").read_text(), "changed on disk")

    def test_without_a_git_clone_it_stops_and_says_so(self):
        os.makedirs(os.path.join(self.outside, "me"))
        with self.assertRaises(SystemExit) as stopped:
            th.copy_tracked(self.outside, os.path.join(self.tmp, "copy"), ("me",))
        self.assertIn("git clone of RS.AI", str(stopped.exception))


class RunTests(Folders):
    def left(self):
        return [n for n in os.listdir(self.tmp) if n.startswith(th.PREFIX)]

    def test_an_error_halfway_the_copy_leaves_no_folder(self):
        copy, copied = th.shutil.copy2, []

        def full(source, target):
            if len(copied) == 3:
                raise OSError(28, "No space left on device")
            copied.append(copy(source, target))

        handler = signal.getsignal(signal.SIGTERM)
        with unittest.mock.patch.object(tempfile, "tempdir", self.tmp), \
                unittest.mock.patch.object(th, "temp_folders", lambda: [self.tmp]), \
                unittest.mock.patch.object(th.shutil, "copy2", full), self.assertRaisesRegex(OSError, "No space"):
            th.main(["1"])
        self.assertEqual((len(copied), self.left()), (3, []))
        self.assertEqual(signal.getsignal(signal.SIGTERM), handler)

    def start(self):
        """A real run of the script with its temp folders in `self.tmp`, once its first time is printed."""
        env = dict(os.environ, TMPDIR=self.tmp, TEMP=self.tmp, TMP=self.tmp)
        run = subprocess.Popen([sys.executable, "-u", str(SCRIPT), "5"], env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
        self.addCleanup(run.communicate)
        self.addCleanup(run.kill)
        first = run.stdout.readline()
        self.assertIn("median", first, first or run.stderr.read())
        return run

    @unittest.skipUnless(LINUX, "Windows stops a process without a signal")
    def test_a_stopped_run_removes_its_folder_and_says_it_failed(self):
        for stop in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(stop=stop.name):
                run = self.start()
                self.assertEqual(len(self.left()), 1)
                run.send_signal(stop)
                run.communicate(timeout=90)
                self.assertNotEqual(run.returncode, 0)
                self.assertEqual(self.left(), [])

    @unittest.skipUnless(LINUX, "Windows stops a process without a signal")
    def test_the_next_start_removes_the_folder_of_a_killed_run(self):
        run = self.start()
        run.kill()
        run.communicate(timeout=90)
        [old] = self.left()
        self.age(os.path.join(self.tmp, old), 120)
        run = self.start()
        self.assertNotIn(old, self.left())
        run.send_signal(signal.SIGTERM)
        run.communicate(timeout=90)
        self.assertEqual(self.left(), [])


@unittest.skipUnless(NOT_ROOT, "Linux, not as root: the mode must be able to refuse")
class RemoveTreeTests(Folders):
    def tree(self):
        top = os.path.join(self.tmp, "tree")
        os.makedirs(os.path.join(top, "sub"))
        Path(top, "sub", "file.txt").write_text("x")
        return top

    def test_a_folder_that_refuses_the_removal_is_removed(self):
        for where, bits in (("sub", 0o500), ("sub", 0o200), ("sub", 0o000), ("", 0o500), ("", 0o200)):
            with self.subTest(where=where, mode=oct(bits)):
                top = self.tree()
                os.chmod(os.path.join(top, where), bits)
                around = mode(self.tmp)
                remove_tree(top)
                self.assertFalse(os.path.lexists(top))
                self.assertEqual(mode(self.tmp), around)

    def test_the_mode_of_a_links_target_stays(self):
        os.chmod(self.precious, 0o400)
        top = self.tree()
        os.symlink(self.precious, os.path.join(top, "sub", "to-file"))
        os.chmod(os.path.join(top, "sub"), 0o500)
        remove_tree(top)
        self.assertFalse(os.path.lexists(top))
        self.assertEqual(mode(self.precious), 0o400)


class RemoveTreeHeldFileTests(unittest.TestCase):
    """A stand-in for the folder removal says that another process holds a file, as Windows does, with a mocked clock."""

    def remove(self, held: int):
        """Runs remove_tree on a folder whose removal is refused `held` times, on a clock that moves 4 s at each reading.
        Sets `tries` and `sleeps` to their numbers."""
        top = tempfile.mkdtemp()
        self.addCleanup(lambda: os.path.isdir(top) and os.rmdir(top))
        self.tries = 0

        def removal(path, **kwargs):
            self.tries += 1
            if self.tries <= held:
                error = PermissionError("held")
                error.winerror = 32
                raise error
            os.rmdir(path)

        with unittest.mock.patch("shutil.rmtree", removal), unittest.mock.patch("time.sleep") as sleep, \
                unittest.mock.patch("time.monotonic", side_effect=range(0, 1000, 4)):
            try:
                remove_tree(top)
            finally:
                self.sleeps = sleep.call_count
        self.assertFalse(os.path.lexists(top))

    def test_a_held_file_is_tried_again(self):
        self.remove(held=1)
        self.assertEqual((self.tries, self.sleeps), (2, 1))

    def test_a_file_that_stays_held_raises_after_10_seconds(self):
        with self.assertRaises(PermissionError):
            self.remove(held=100)
        self.assertEqual((self.tries, self.sleeps), (3, 2))


if __name__ == "__main__":
    unittest.main()
