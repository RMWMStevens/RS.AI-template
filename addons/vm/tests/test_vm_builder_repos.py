"""Tests for addons/vm/builder-repos.sh: a fake ~/dev/RS.AI with projects/ fixtures, and stand-ins for gh and
ensure-dotnet, so nothing is really cloned or installed."""
import own_home  # noqa: F401  (first: the empty home of this run)

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ADDON = Path(__file__).resolve().parents[1]

GH = """#!/bin/bash
echo "gh $*" >>"$T/calls"
if [ "$1 $2" = "api user" ]; then echo testowner; exit 0; fi
if [ "$1 $2" = "repo clone" ]; then
    if [ -n "${GALLERY_FAILS:-}" ] && [ "$3" = testowner/RS.AI.Gallery ]; then
        echo "fake gh: no access to $3" >&2; exit 1
    fi
    case "$3" in
        testowner/AppOne|testowner/AppTwo) mkdir -p "$4"; printf '{}\\n' >"$4/global.json"; exit 0;;
        testowner/RS.AI.Gallery|testowner/RS.AI.Ref) mkdir -p "$4"; exit 0;;
        *) echo "fake gh: no access to $3" >&2; exit 1;;
    esac
fi
exit 0
"""

ENSURE = """#!/bin/bash
echo "ensure-dotnet $*" >>"$T/calls"
if [ -n "${ENSURE_FAILS:-}" ]; then
    case "$1" in
        *AppOne) exit 1;;
    esac
fi
"""


@unittest.skipIf(os.name == "nt", "this script runs in the Linux VM")
class BuilderReposTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name)
        self.home = self.temp / "home"
        self.rs = self.home / "dev" / "RS.AI"
        (self.rs / "projects").mkdir(parents=True)
        (self.temp / "bin").mkdir()
        for name, body in (("gh", GH), ("ensure-dotnet", ENSURE)):
            path = self.temp / "bin" / name
            path.write_text(body, encoding="utf-8")
            path.chmod(0o755)

    def project(self, folder, maps, checks=None, workloads=None):
        extra = ""
        if checks:
            extra += f"Builder checks: {checks}\n"
        if workloads:
            extra += f"Builder workloads: {workloads}\n"
        readme = self.rs / "projects" / folder
        readme.mkdir(parents=True, exist_ok=True)
        (readme / "README.md").write_text(f"# {folder}\nLokale map: {maps}\n{extra}", encoding="utf-8")

    def run_script(self, **env):
        calls = self.temp / "calls"
        calls.unlink(missing_ok=True)
        done = subprocess.run(["bash", str(ADDON / "builder-repos.sh")], capture_output=True, text=True, timeout=60,
                              env={**os.environ, "HOME": str(self.home), "T": str(self.temp),
                                   "PATH": f"{self.temp / 'bin'}:{os.environ['PATH']}", **env})
        return done, (calls.read_text(encoding="utf-8").splitlines() if calls.exists() else [])

    def test_it_clones_the_builder_repos(self):
        self.project("app-one", "`AppOne`", checks="dotnet test", workloads="wasm-tools")
        self.project("my-setup", "`OldName`, `RS.AI`", checks="python hooks/tests/run_parallel.py")
        self.project("app-two", "`AppTwo`", checks="dotnet test")
        self.project("windows-app", "`WindowsApp`", checks='"C:/Program Files/MSBuild.exe" WindowsApp.sln')
        self.project("vps", "`vps`")  # no checks line: not a repo the autopilot builds in
        done, calls = self.run_script()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.home / "dev" / "AppOne").is_dir())
        self.assertTrue((self.home / "dev" / "AppTwo").is_dir())
        self.assertFalse((self.home / "dev" / "WindowsApp").exists())
        self.assertIn("skip windows-app", done.stdout)
        self.assertFalse(any("testowner/vps" in c for c in calls), calls)
        # RS.AI was there already: left alone, and no clone of its other name is tried either
        clones = sorted(c.split()[3] for c in calls if c.startswith("gh repo clone "))
        self.assertEqual(clones, ["testowner/AppOne", "testowner/AppTwo"], calls)
        self.assertIn(f"ensure-dotnet {self.home}/dev/AppOne wasm-tools", calls)
        self.assertIn(f"ensure-dotnet {self.home}/dev/AppTwo", calls)
        self.assertIn(f"ensure-dotnet {self.home}/dev/RS.AI", calls)
        for name in ("AppOne", "AppTwo"):
            installs = [c for c in calls if c.startswith(f"ensure-dotnet {self.home}/dev/{name}")]
            self.assertEqual(len(installs), 1, calls)

    def test_a_repo_it_cannot_clone_is_named_with_the_last_error_and_passed_over(self):
        self.project("gone", "`GoneRepo`", checks="dotnet test")
        done, _ = self.run_script()
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("could not clone gone", done.stdout)
        self.assertIn("fake gh: no access to testowner/GoneRepo", done.stdout)  # the reason of the last try

    def test_a_checks_line_without_a_lokale_map_line_names_the_missing_line(self):
        readme = self.rs / "projects" / "nameless"
        readme.mkdir(parents=True)
        (readme / "README.md").write_text("# nameless\nBuilder checks: dotnet test\n", encoding="utf-8")
        done, calls = self.run_script()
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn('nameless has no name in a "Lokale map:" line', done.stdout)
        self.assertFalse([c for c in calls if c.startswith("gh repo clone ")], calls)

    def test_a_second_name_is_cloned_when_the_first_cannot_be(self):
        self.project("two", "`GoneRepo`, `AppOne`", checks="dotnet test")
        done, calls = self.run_script()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.home / "dev" / "AppOne").is_dir())
        clones = [c.split()[3] for c in calls if c.startswith("gh repo clone ")]
        self.assertEqual(clones, ["testowner/GoneRepo", "testowner/AppOne"], calls)

    def test_a_repo_cloned_by_hand_gets_its_pinned_sdk(self):
        hand = self.home / "dev" / "HandCloned"
        hand.mkdir(parents=True)
        (hand / "global.json").write_text("{}\n", encoding="utf-8")
        done, calls = self.run_script()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(f"ensure-dotnet {hand}", calls)

    def test_failed_clones_and_sdk_installs_are_the_last_lines(self):
        self.project("app-one", "`AppOne`", checks="dotnet test")
        self.project("gone", "`GoneRepo`", checks="dotnet test")
        done, _ = self.run_script(ENSURE_FAILS="1")
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertEqual(done.stdout.splitlines()[-3:], [
            "builder-repos: failed: AppOne",
            "builder-repos: failed: gone",
            "builder-repos: run first-steps again.",
        ])

    def first_steps(self, main_check=0, **env):
        """Runs first-steps.sh with stand-ins: builder-repos fails, and main_check.py exits with `main_check`."""
        stand_ins = {
            "claude": "#!/bin/bash\nexit 0\n",
            "builder-repos": "#!/bin/bash\necho builder-repos >>\"$T/calls\"\nexit 1\n",
            "git": """#!/bin/bash
        if [ "$1 $2 $3" = "config --global user.name" ]; then echo "Test User"; fi
        if [ "$1" = "-C" ] && [ "$3" = "branch" ]; then echo main; fi
        if [ "$1" = "-C" ] && [ "$3" = "remote" ]; then echo https://github.com/testowner/RS.AI.git; fi
        if [ "$1" = "-C" ]; then echo "git $3 ${5:-}" >>"$T/calls"; fi
        exit 0
        """,
            "python": f"""#!/bin/bash
        [ "$1" != "-I" ] || exit 2
        case "$1" in *main_check.py) echo abc123; exit {main_check};; esac
        exit 0
        """,
        }
        for name, body in stand_ins.items():
            path = self.temp / "bin" / name
            path.write_text(body, encoding="utf-8")
            path.chmod(0o755)
        (self.home / ".vibe").mkdir()
        (self.home / ".vibe/auth_mechanism.json").write_text("{}\n", encoding="utf-8")
        (self.home / ".rs-ai").mkdir()
        (self.home / ".rs-ai/inbox.md").write_text("Last run: never\n", encoding="utf-8")
        (self.rs / "hooks").mkdir()
        (self.rs / "hooks/check-deletes.py").write_text("", encoding="utf-8")
        return subprocess.run(["bash", str(ADDON / "first-steps.sh")], capture_output=True, text=True, timeout=60,
                              env={**os.environ, "HOME": str(self.home), "T": str(self.temp),
                                   "PATH": f"{self.temp / 'bin'}:{os.environ['PATH']}", **env})

    def test_first_steps_stops_without_done_when_builder_repos_fails(self):
        done = self.first_steps()
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("STOPPED: the repos could not be prepared", done.stdout)
        self.assertNotIn("Done.", done.stdout)
        self.assertIn("git rebase abc123", (self.temp / "calls").read_text(encoding="utf-8"))

    def test_first_steps_takes_nothing_when_main_check_refuses(self):
        done = self.first_steps(main_check=1)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("STOPPED: RS.AI was not updated.", done.stdout)
        self.assertNotIn("git rebase", (self.temp / "calls").read_text(encoding="utf-8"))

    def test_first_steps_clones_both_optional_repos(self):
        done = self.first_steps()
        self.assertEqual(done.returncode, 1, done.stderr)  # the stand-in builder-repos still stops the run
        self.assertTrue((self.home / "dev/RS.AI.Gallery").is_dir())
        self.assertTrue((self.home / "dev/RS.AI.Ref").is_dir())

    def test_first_steps_optional_clone_failure_is_independent(self):
        done = self.first_steps(GALLERY_FAILS="1")
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("No RS.AI.Gallery: create it, or give the token access to it, to turn on this optional copy.",
                      done.stdout)
        self.assertFalse((self.home / "dev/RS.AI.Gallery").exists())
        self.assertTrue((self.home / "dev/RS.AI.Ref").is_dir())
        calls = (self.temp / "calls").read_text(encoding="utf-8")
        self.assertIn("builder-repos", calls)


if __name__ == "__main__":
    unittest.main()
