"""Tests of scripts/vibe_update.py, which keeps Vibe up to date for the autopilot, and of the loop's call of it. A stand-in
takes the place of uv and of the programs it installs: nothing is downloaded or started. Every version is synthetic."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import json
import os
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

import test_autopilot as base
from git_fixture import remove_tree  # noqa: E402  test_autopilot put hooks/tests on the path

ap = base.ap
tearDownModule = base.tearDownModule  # importing test_autopilot made its temp folders
SCRIPTS = Path(__file__).resolve().parents[2]
up = base.load("vibe_update_under_test", str(SCRIPTS / "vibe_update.py"))


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="vibe-update-"))
        self.addCleanup(remove_tree, self.tmp)
        self.folder = str(self.tmp / "autopilot")
        os.makedirs(self.folder)
        self.own_dir, self.own_bin = self.tmp / "uv-tools", self.tmp / "own-bin"
        self.newest, self.offline, self.install_fails, self.upgrade = "3.3.0", False, False, "ok"
        self.checks_fail, self.images, self.calls, self.checked = "", [], [], []
        self.said = []
        saved = {n: getattr(up, n) for n in ("run", "version_of", "live_checks", "process_images", "log")}
        for n, v in saved.items():
            self.addCleanup(setattr, up, n, v)
        up.run, up.process_images, up.log = self.uv, lambda: self.images, self.said.append
        up.version_of = lambda program: Path(program).read_text(encoding="utf-8") if os.path.isfile(program) else None
        up.live_checks = lambda folder, version: self.checked.append(version) or self.checks_fail
        env = unittest.mock.patch.dict(os.environ, {"VIBE_UV_BIN": "uv", "RS_AUTOPILOT_HOME": self.folder})
        env.start()
        self.addCleanup(env.stop)

    # --- the stand-in for uv ---

    def uv(self, args, timeout=120, env=None, cwd=None, stdin=None):
        self.calls.append(args[1:])
        what = " ".join(args[1:3])
        if what == "pip compile":
            return (2, "", "error: network unreachable") if self.offline else (0, f"mistral-vibe=={self.newest}", "")
        if what == "tool dir":
            return 0, str(self.own_dir), ""
        version = args[-1].partition("==")[2]
        if "--reinstall" in args:
            (self.own_bin / "vibe.exe").write_text(self.newest, encoding="utf-8")
            return 0, "", ""
        if what == "tool install":
            if self.install_fails:
                return 1, "", "error: no space left"
            folder = Path(env["UV_TOOL_BIN_DIR"])
            folder.mkdir(parents=True)
            for name in ("vibe", "vibe-acp"):
                (folder / (name + up.EXE)).write_text(version, encoding="utf-8")
            return 0, "", ""
        assert what == "tool upgrade", args
        if self.upgrade == "locked":  # what uv 0.14.0 did with vibe-acp.exe running: exit 2, and no vibe.exe left
            (self.own_bin / "vibe.exe").unlink()
            return 2, "", "error: Failed to install entrypoint: the file is being used by another process"
        if self.upgrade == "offline":
            return 2, "", "error: network unreachable"
        (self.own_bin / "vibe.exe").write_text(self.newest, encoding="utf-8")
        return 0, "", ""

    def own(self, version):
        """Your own install, as uv leaves it: a receipt and the programs in the bin folder."""
        tool = self.own_dir / "mistral-vibe"
        tool.mkdir(parents=True)
        self.own_bin.mkdir()
        entries = ", ".join(f'{{ name = "{n}", install-path = "{(self.own_bin / (n + ".exe")).as_posix()}" }}'
                            for n in ("vibe", "vibe-acp"))
        (tool / "uv-receipt.toml").write_text(f'[tool]\nrequirements = [{{ name = "mistral-vibe" }}]\nentrypoints = [{entries}]\n',
                                              encoding="utf-8")
        for name in ("vibe.exe", "vibe-acp.exe"):
            (self.own_bin / name).write_text(version, encoding="utf-8")

    def own_version(self):
        return up.version_of(str(self.own_bin / "vibe.exe"))

    def commands(self, word):
        return [c for c in self.calls if word in c]

    def versions(self):
        return sorted(p.name for p in Path(self.folder, "vibe").iterdir() if p.is_dir())

    def stage(self, program, stage="build"):
        Path(self.folder, "state.json").write_text(json.dumps({"items": {"k": {"stage": stage, "vibe": {"bin": program}}}}),
                                                   encoding="utf-8")

    # --- the versions ---

    def test_a_new_release_is_installed_beside_the_one_in_use_and_used_after_its_checks(self):
        self.newest = "3.2.9"
        up.update(self.folder)
        first = up.current(folder=self.folder)
        self.newest = "3.3.0"
        state = up.update(self.folder)
        self.assertEqual((state["version"], state["previous"], state.get("problem")), ("3.3.0", "3.2.9", None))
        self.assertEqual(self.checked, ["3.2.9", "3.3.0"])
        self.assertEqual(up.current(folder=self.folder), up.exe(self.folder, "3.3.0"))
        self.assertEqual(up.current("vibe-acp", self.folder), up.exe(self.folder, "3.3.0", "vibe-acp"))
        self.assertTrue(os.path.isfile(first))  # the one before the newest stays
        self.newest = "3.3.1"
        up.update(self.folder)
        self.assertEqual(self.versions(), ["3.3.0", "3.3.1"])

    def test_nothing_is_installed_or_checked_when_the_release_is_in_use(self):
        up.update(self.folder)
        self.calls.clear()
        up.update(self.folder)
        self.assertEqual((self.commands("install"), self.checked), ([], ["3.3.0"]))

    def test_failed_checks_keep_the_version_in_use_and_try_again_without_a_new_install(self):
        self.newest = "3.2.9"
        up.update(self.folder)
        self.newest, self.checks_fail = "3.3.0", "the guard checks failed: FAIL write bound"
        for _ in range(2):
            state = up.update(self.folder)
            self.assertEqual((state["version"], state["problem"]["key"]), ("3.2.9", "checks:3.3.0"))
        self.assertIn("stay on 3.2.9: the guard checks failed", state["problem"]["text"])
        self.assertEqual(up.current(folder=self.folder), up.exe(self.folder, "3.2.9"))
        self.assertEqual(len([c for c in self.commands("install") if "mistral-vibe==3.3.0" in c]), 1)
        self.checks_fail = ""  # for example a spent allowance that is back
        state = up.update(self.folder)
        self.assertEqual((state["version"], state.get("problem")), ("3.3.0", None))

    def test_offline_or_without_uv_the_version_in_use_stays(self):
        up.update(self.folder)
        self.offline = True
        state = up.update(self.folder)
        self.assertEqual((state["version"], state["problem"]["key"]), ("3.3.0", "lookup"))
        with unittest.mock.patch.dict(os.environ, {"VIBE_UV_BIN": ""}), unittest.mock.patch.object(up.shutil, "which", lambda n: None):
            state = up.update(self.folder)
        self.assertEqual((state["version"], state["problem"]["key"]), ("3.3.0", "uv"))
        self.assertIn("winget install --id astral-sh.uv" if os.name == "nt" else "astral.sh/uv/install.sh", state["problem"]["text"])

    def test_an_install_that_fails_is_tried_again_from_nothing(self):
        self.install_fails = True
        state = up.update(self.folder)
        self.assertEqual((state.get("version"), state["problem"]["key"]), (None, "install:3.3.0"))
        self.assertIsNone(up.current(folder=self.folder))
        Path(self.folder, "vibe", "3.3.0", "half").mkdir(parents=True)  # what an install that stopped halfway leaves
        self.install_fails = False
        self.assertEqual(up.update(self.folder)["version"], "3.3.0")
        self.assertFalse(Path(self.folder, "vibe", "3.3.0", "half").exists())

    def test_a_folder_a_stage_or_a_process_uses_stays(self):
        for self.newest in ("3.0.0", "3.1.0"):
            up.update(self.folder)
        self.stage(up.exe(self.folder, "3.0.0"))
        self.newest = "3.2.0"
        up.update(self.folder)
        self.images = [up.exe(self.folder, "3.1.0")]  # a review that started on it
        self.newest = "3.3.0"
        up.update(self.folder)
        self.assertEqual(self.versions(), ["3.0.0", "3.1.0", "3.2.0", "3.3.0"])
        self.images = []
        self.stage(up.exe(self.folder, "3.0.0"), stage="ready")  # its build ended
        up.update(self.folder)
        self.assertEqual(self.versions(), ["3.2.0", "3.3.0"])

    def test_an_unreadable_state_removes_and_upgrades_nothing(self):
        for self.newest in ("3.0.0", "3.1.0"):
            up.update(self.folder)
        self.own("3.0.0")
        Path(self.folder, "state.json").write_text("{half", encoding="utf-8")
        self.newest = "3.2.0"
        with unittest.mock.patch.object(up.time, "sleep"):
            state = up.update(self.folder)
        self.assertEqual((state["version"], state.get("problem")), ("3.2.0", None))
        self.assertEqual(self.versions(), ["3.0.0", "3.1.0", "3.2.0"])
        self.assertEqual(self.own_version(), "3.0.0")
        self.assertIn("state.json could not be read", " ".join(self.said))

    def test_a_result_that_cannot_be_saved_is_logged(self):
        def refused(folder, state):
            raise PermissionError("synthetic: update.json is locked")

        with unittest.mock.patch.object(up, "save_state", refused):
            up.update(self.folder)
        self.assertIn("could not be saved", self.said[-1])

    def test_an_error_of_any_kind_is_kept_for_the_loop_to_tell(self):
        def broken():
            raise OSError("synthetic: access denied")

        up.process_images = broken
        state = up.update(self.folder)
        self.assertEqual((state["problem"]["key"], state["version"]), ("error:OSError", "3.3.0"))
        self.assertIn("synthetic: access denied", state["problem"]["text"])
        self.assertEqual(up.read_state(self.folder)["problem"], state["problem"])

    def test_a_program_that_cannot_be_put_back_counts_as_a_broken_install(self):
        self.own("3.2.7")
        self.upgrade = "locked"
        real = Path.write_bytes

        def refused(path, data):
            if path.name == "vibe.exe":
                raise PermissionError("synthetic: locked")
            return real(path, data)

        with unittest.mock.patch.object(Path, "write_bytes", refused):
            state = up.update(self.folder)
        self.assertEqual((state["problem"]["key"], state["ownBroken"]), ("own-broken", True))

    def test_no_current_version_without_its_program(self):
        up.update(self.folder)
        os.remove(up.exe(self.folder, "3.3.0"))
        self.assertIsNone(up.current(folder=self.folder))
        up.update(self.folder)  # installed again
        self.assertEqual(up.current(folder=self.folder), up.exe(self.folder, "3.3.0"))

    # --- your own install ---

    def test_your_own_install_is_upgraded_only_while_nothing_runs_from_it(self):
        self.own("3.2.7")
        for image in (self.own_dir / "mistral-vibe" / "Scripts" / "python.exe", self.own_bin / "vibe-acp.exe"):
            self.images = [str(image)]
            self.assertIsNone(up.update(self.folder).get("problem"))
        self.assertEqual((self.commands("upgrade"), self.own_version()), ([], "3.2.7"))
        self.images = [str(self.tmp / "other.exe")]
        self.assertIsNone(up.update(self.folder).get("problem"))
        self.assertEqual(self.own_version(), "3.3.0")
        self.calls.clear()
        up.update(self.folder)
        self.assertEqual(self.commands("upgrade"), [])

    def test_your_own_install_stays_while_a_stage_started_on_it(self):
        self.own("3.2.7")
        self.stage(str(self.own_bin / "vibe.exe"))
        up.update(self.folder)
        self.assertEqual(self.own_version(), "3.2.7")

    def test_your_own_install_is_not_upgraded_before_the_release_passed_the_checks(self):
        self.own("3.2.7")
        self.checks_fail = "the build run failed"
        up.update(self.folder)
        self.assertEqual((self.commands("upgrade"), self.own_version()), ([], "3.2.7"))

    def test_a_failed_upgrade_leaves_your_own_install_working(self):
        self.own("3.2.7")
        self.upgrade = "locked"  # a Vibe started between the look at the processes and the upgrade
        state = up.update(self.folder)
        self.assertEqual((state["problem"]["key"], self.own_version()), ("own-upgrade", "3.2.7"))
        self.assertEqual(self.commands("--reinstall"), [])

    def test_a_broken_own_install_is_reinstalled_while_nothing_runs_from_it(self):
        self.own("3.2.7")
        (self.own_bin / "vibe.exe").unlink()
        state = up.update(self.folder)
        self.assertEqual((state.get("problem"), self.own_version()), (None, "3.3.0"))
        self.assertEqual(self.commands("--reinstall"), [["tool", "install", "--reinstall", "--python", "3.14", "mistral-vibe"]])

    def test_a_broken_install_is_left_alone_while_something_runs_from_it_and_told(self):
        self.own("3.2.7")
        (self.own_bin / "vibe.exe").unlink()
        self.images = [str(self.own_bin / "vibe-acp.exe")]
        state = up.update(self.folder)
        self.assertEqual((state["problem"]["key"], state["ownBroken"]), ("own-broken", True))
        self.assertIn("uv tool install --reinstall", state["problem"]["text"])
        self.assertEqual(self.commands("--reinstall"), [])
        self.images = []
        state = up.update(self.folder)
        self.assertEqual((state.get("problem"), state.get("ownBroken"), self.own_version()), (None, None, "3.3.0"))

    def test_an_upgrade_that_fails_and_leaves_it_working_is_told(self):
        self.own("3.2.7")
        self.upgrade = "offline"
        state = up.update(self.folder)
        self.assertEqual((state["problem"]["key"], state["ownBroken"], self.own_version()), ("own-upgrade", False, "3.2.7"))
        self.assertEqual(self.commands("--reinstall"), [])


class LiveCheckTests(unittest.TestCase):
    """live_checks: what it runs, with what environment. The commands themselves are faked."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="vibe-update-"))
        self.addCleanup(remove_tree, self.tmp)
        saved = up.run
        self.addCleanup(setattr, up, "run", saved)
        up.run = self.fake
        self.calls, self.fail, self.warns = [], "", 0
        env = unittest.mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "synthetic-key", "RS_VIBE_BUILDER": "1",
                                                    "VIBE_HOME": str(self.tmp / "vibe-home")})  # never the real ~/.vibe
        env.start()
        self.addCleanup(env.stop)

    def fake(self, args, timeout=120, env=None, cwd=None, stdin=None):
        self.calls.append((args, env))
        script = next((Path(a).name for a in args if a.endswith(".py")), None)
        if script == "run_vibe_guards.py":
            self.leftover_at_guards = (self.tmp / "vibe-home" / "logs" / "session" / "plugins" / "tmp" / "blob-old").exists()
        if script and script == self.fail:
            return 1, "PASS    a\nFAIL    write bound, the write outside was not denied\n--- some checks failed", ""
        if script == "run_vibe_guards.py" and self.warns:
            self.warns -= 1
            return 0, "PASS    a\nWARN    user guard: the write was not tried, so this is not proven. Run again", ""
        return 0, "vibe 3.3.0" if args[-1] == "--version" else "", ""

    def test_the_new_version_is_first_on_path_and_no_key_goes_along(self):
        self.assertEqual(up.live_checks(str(self.tmp), "3.3.0"), "")
        bin_dir = os.path.dirname(up.exe(str(self.tmp), "3.3.0"))
        names = [Path(a).name for args, _ in self.calls for a in args if a.endswith(".py")]
        self.assertEqual(names, ["run_vibe_guards.py", "vibe_run.py"])
        for _, env in self.calls:
            self.assertEqual(env["PATH"].split(os.pathsep)[0], bin_dir)
            self.assertEqual(env["VIBE_BIN"], up.exe(str(self.tmp), "3.3.0"))
            self.assertNotIn("MISTRAL_API_KEY", env)
            self.assertNotIn("RS_VIBE_BUILDER", env)

    def test_live_checks_OldLeftover_IsRemovedBeforeTheGuardChecks(self):
        file = self.tmp / "vibe-home" / "logs" / "session" / "plugins" / "tmp" / "blob-old"
        file.parent.mkdir(parents=True)
        file.write_text("x")
        os.utime(file, (0, 0))
        os.chmod(file, 0o400)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(up.live_checks(str(self.tmp), "3.3.0"), "")
        self.assertEqual((self.leftover_at_guards, file.exists()), (False, False))

    def test_a_failed_check_is_named(self):
        self.fail = "run_vibe_guards.py"
        self.assertIn("the guard checks failed: FAIL    write bound", up.live_checks(str(self.tmp), "3.3.0"))
        self.fail = "vibe_run.py"
        why = up.live_checks(str(self.tmp), "3.3.0")
        self.assertIn("the build run failed", why)
        remove_tree(why.rsplit("(kept in ", 1)[1].rstrip(")"))

    def test_a_guard_check_that_proves_nothing_is_run_once_more_and_then_fails(self):
        def guard_runs():
            return sum(1 for args, _ in self.calls if args[-1].endswith("run_vibe_guards.py"))

        self.warns = 1
        self.assertEqual(up.live_checks(str(self.tmp), "3.3.0"), "")
        self.assertEqual(guard_runs(), 2)
        self.calls, self.warns = [], 2
        self.assertIn("the guard checks were not proven: WARN    user guard", up.live_checks(str(self.tmp), "3.3.0"))
        self.assertEqual(guard_runs(), 2)

    def test_another_version_than_asked_for_fails(self):
        self.assertIn("`vibe --version` gave: vibe 3.3.0", up.live_checks(str(self.tmp), "3.4.0"))


class LoopTests(unittest.TestCase):
    def setUp(self):
        os.makedirs(ap.HOME, exist_ok=True)
        self.addCleanup(remove_tree, os.path.join(ap.HOME, "vibe"))
        self.spawned, self.running = [], False
        saved = {n: getattr(ap, n) for n in ("spawn_detached", "pid_alive")}
        for n, v in saved.items():
            self.addCleanup(setattr, ap, n, v)
        ap.spawn_detached = lambda args, log_file: (self.spawned.append(args), ("7:1", True))[1]
        ap.pid_alive = lambda tok: bool(tok) and self.running
        env = unittest.mock.patch.dict(os.environ, {"VIBE_BIN": "vibe"})
        env.start()
        self.addCleanup(env.stop)
        self.state = {"items": {}, "pending": [], "reported": {}, "inbox": []}

    def write(self, **found):
        os.makedirs(os.path.join(ap.HOME, "vibe"), exist_ok=True)
        with open(os.path.join(ap.HOME, "vibe", "update.json"), "w", encoding="utf-8") as f:
            json.dump(found, f)

    def later(self, seconds):
        self.state["vibeUpdate"]["at"] -= seconds
        base.UPDATE_VIBE(self.state)

    def test_once_a_day_and_not_while_one_runs(self):
        base.UPDATE_VIBE(self.state)
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.spawned[0][2:], [ap.VIBE_UPDATE, "--folder", ap.HOME])
        self.later(23 * 3600)
        self.assertEqual(len(self.spawned), 1)
        self.running = True
        self.later(2 * 3600)
        self.assertEqual(len(self.spawned), 1)
        self.running = False
        base.UPDATE_VIBE(self.state)
        self.assertEqual(len(self.spawned), 2)

    def test_a_problem_is_told_once_and_again_after_a_good_run(self):
        problem = {"key": "lookup", "text": "the newest Vibe release could not be looked up"}
        self.write(version="3.3.0", problem=problem)
        base.UPDATE_VIBE(self.state)
        self.later(25 * 3600)
        self.assertEqual([(line["kind"], line["text"]) for line in self.state["inbox"]], [("NOTE", problem["text"])])
        self.assertIn("NOTE", ap.HELD_KINDS)  # it does not wake me
        self.write(version="3.3.0")
        self.later(25 * 3600)
        self.write(version="3.3.0", problem=problem)
        self.later(25 * 3600)
        self.assertEqual(len(self.state["inbox"]), 2)

    def test_a_broken_own_install_is_tried_again_within_the_hour(self):
        self.write(version="3.3.0", ownBroken=True, problem={"key": "own-broken", "text": "broken"})
        base.UPDATE_VIBE(self.state)
        self.later(3601)
        self.assertEqual(len(self.spawned), 2)

    def test_a_pc_without_vibe_installs_none(self):
        with unittest.mock.patch.dict(os.environ, {"VIBE_BIN": ""}), unittest.mock.patch("shutil.which", lambda name: None):
            base.UPDATE_VIBE(self.state)
        self.assertEqual(self.spawned, [])

    def test_the_runner_and_the_reader_use_the_version_in_use(self):
        program = Path(up.exe(ap.HOME, "3.3.0"))
        program.parent.mkdir(parents=True)
        for name in ("vibe", "vibe-acp"):
            (program.parent / (name + up.EXE)).write_text("", encoding="utf-8")
        self.write(version="3.3.0")
        with unittest.mock.patch.dict(os.environ, {"VIBE_BIN": "", "VIBE_ACP_BIN": ""}):
            self.assertEqual(ap.load_module("vibe_run", ap.VIBE_RUN).vibe_command(), str(program))
            self.assertEqual(ap.load_module("vibe_plan", ap.VIBE_PLAN).acp_command(), up.exe(ap.HOME, "3.3.0", "vibe-acp"))


class ProcessListTests(unittest.TestCase):
    def test_the_programs_that_run_include_python(self):
        names = {os.path.basename(path).lower() for path in up.process_images()}
        self.assertTrue(any(name.startswith("python") for name in names), sorted(names)[:20])


if __name__ == "__main__":
    unittest.main()
