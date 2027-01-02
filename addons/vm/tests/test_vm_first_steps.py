"""Tests for the clone step of addons/vm/first-steps.sh: it asks for your own copy of this setup on GitHub and clones it into
~/dev/RS.AI. gh, git, Claude Code, python and builder-repos are stand-ins, so nothing is signed in, cloned or set up."""
import own_home  # noqa: F401  (first: the empty home of this run)

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "first-steps.sh"
COPY = "jane-doe/my-setup"  # the setup repository; the stand-in also allows its two optional repositories

STAND_INS = {
    "gh": f"""echo "gh $*" >>"$T/calls"
if [ "$1 $2" = "api user" ]; then echo jane-doe; exit 0; fi
if [ "$1 $2" = "repo clone" ]; then
    case "$3" in
        "{COPY}") mkdir -p "$4/hooks" && : >"$4/hooks/check-deletes.py";;
        "{COPY}.Gallery"|"{COPY}.Ref")
            if [ -n "${{GALLERY_FAILS:-}}" ] && [ "$3" = "{COPY}.Gallery" ]; then
                echo "fake gh: no access to $3" >&2; exit 1
            fi
            mkdir -p "$4";;
        *) echo "fake gh: no access to $3" >&2; exit 1;;
    esac
fi""",
    "git": f"""if [ "$1 $2 $3" = "config --global user.name" ]; then echo "Test User"; fi
if [ "$1" = "-C" ] && [ "$3" = "branch" ]; then echo main; fi
if [ "$1" = "-C" ] && [ "$3" = "remote" ]; then echo "https://github.com/{COPY}.git"; fi""",
    "claude": "",
    # Exit code 2 is what the delete check gives when it blocks
    "python": '[ "$1" != "-I" ] || exit 2',
    "builder-repos": 'echo builder-repos >>"$T/calls"',
}


@unittest.skipIf(os.name == "nt", "this script runs in the Linux VM")
class CloneStepTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name)
        self.home = self.temp / "home"
        self.checkout = self.home / "dev" / "RS.AI"
        (self.home / ".vibe").mkdir(parents=True)
        (self.home / ".vibe" / "auth_mechanism.json").write_text("{}\n", encoding="utf-8")
        (self.temp / "bin").mkdir()
        for name, body in STAND_INS.items():
            path = self.temp / "bin" / name
            path.write_text(f"#!/bin/bash\n{body}\nexit 0\n", encoding="utf-8")
            path.chmod(0o755)

    def run_script(self, typed="", **env):
        """Runs first-steps with `typed` as what the user types. Returns the finished run and what was asked of gh."""
        calls = self.temp / "calls"
        calls.unlink(missing_ok=True)
        done = subprocess.run(["bash", str(SCRIPT)], input=typed, capture_output=True, text=True, timeout=60,
                              env={**os.environ, "HOME": str(self.home), "T": str(self.temp),
                                   "PATH": f"{self.temp / 'bin'}:{os.environ['PATH']}", **env})
        return done, (calls.read_text(encoding="utf-8").splitlines() if calls.exists() else [])

    def clones(self, calls):
        return [call for call in calls if call.startswith("gh repo clone ")]

    def assert_stopped(self, done, calls):
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("STOPPED:", done.stdout)
        self.assertNotIn("Done.", done.stdout)
        self.assertNotIn("builder-repos", calls)
        self.assertFalse(self.checkout.exists())

    def test_the_address_and_optional_repos_are_cloned(self):
        done, calls = self.run_script(f"{COPY}\n")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.clones(calls), [
            f"gh repo clone {COPY} {self.home}/dev/RS.AI",
            f"gh repo clone {COPY}.Gallery {self.home}/dev/RS.AI.Gallery",
            f"gh repo clone {COPY}.Ref {self.home}/dev/RS.AI.Ref",
        ])
        self.assertIn("builder-repos", calls)
        self.assertIn("Done.", done.stdout)

    def test_an_optional_clone_failure_does_not_stop_the_other_or_setup(self):
        done, calls = self.run_script(f"{COPY}\n", GALLERY_FAILS="1")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("No my-setup.Gallery: create it, or give the token access to it, to turn on this optional copy.",
                      done.stdout)
        self.assertFalse((self.home / "dev/RS.AI.Gallery").exists())
        self.assertTrue((self.home / "dev/RS.AI.Ref").is_dir())
        self.assertIn("builder-repos", calls)
        self.assertIn("Done.", done.stdout)

    def test_no_address_or_a_wrong_one_clones_nothing(self):
        for typed in ("", "\n", "my-setup\n", "--upload-pack=x/y\n", "jane-doe/my-setup extra\n"):
            with self.subTest(typed=typed):
                done, calls = self.run_script(typed)
                self.assert_stopped(done, calls)
                self.assertEqual(self.clones(calls), [])

    def test_a_clone_that_fails_stops_with_the_address(self):
        done, calls = self.run_script("jane-doe/other\n")
        self.assert_stopped(done, calls)
        self.assertIn("jane-doe/other could not be cloned", done.stdout)

    def test_a_second_run_does_not_ask(self):
        first, _ = self.run_script(f"{COPY}\n")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        done, calls = self.run_script()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.clones(calls), [])
        self.assertNotIn("your own copy of this setup", done.stdout)


if __name__ == "__main__":
    unittest.main()
