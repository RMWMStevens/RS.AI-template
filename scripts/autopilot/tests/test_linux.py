"""Tests of the autopilot's process, lock and memory calls on Linux (pc_linux.py, and the Linux side of autopilot_body.py), on
processes that each test starts itself. Windows skips them: its side has test_priority.py, test_run_tree.py and the rest."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

import test_autopilot as base
from git_fixture import remove_tree

ap = base.ap
tearDownModule = base.tearDownModule
WAIT = "import sys; sys.stdin.read()"
# Prints its pid and that of a child in a session of its own, as run_tree starts one, then waits
FAMILY = ("import os, subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
          "start_new_session=True); print(os.getpid(), p.pid, flush=True); time.sleep(60)")


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux only")
class LinuxTests(unittest.TestCase):
    def setUp(self):
        os.makedirs(ap.HOME, exist_ok=True)
        self.pc = base.load("pc_linux", ap.PC_FILE)
        self.folder = tempfile.mkdtemp(prefix="rs-linux-test-")
        self.addCleanup(remove_tree, self.folder)

    def start(self, code=WAIT):
        p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(p.communicate)
        self.addCleanup(p.kill)
        return p

    def wait_until(self, check, what):
        end = time.monotonic() + 10
        while not check():
            self.assertLess(time.monotonic(), end, what)
            time.sleep(0.05)

    def test_a_token_is_of_one_process_of_one_boot(self):
        p = self.start()
        tok = ap.proc_token(p.pid)
        self.assertEqual(ap.token_pid(tok), p.pid)
        self.assertEqual(tok, ap.proc_token(p.pid))
        self.assertTrue(ap.pid_alive(tok))
        self.assertTrue(ap.pid_alive(str(p.pid)))
        start = tok.partition(":")[2].partition("-")[0]
        self.assertFalse(ap.pid_alive(f"{p.pid}:{start}-00000000"), "the same pid and time in another boot")
        p.communicate("")
        self.assertFalse(ap.pid_alive(tok))

    def test_a_process_that_nobody_waited_for_does_not_run(self):
        p = self.start("")
        os.waitid(os.P_PID, p.pid, os.WEXITED | os.WNOWAIT)  # it ended, and stays a zombie
        self.assertTrue(os.path.exists(f"/proc/{p.pid}"))
        self.assertFalse(ap.pid_alive(str(p.pid)))

    def test_a_name_with_spaces_and_brackets_is_read_past(self):
        program = os.path.join(self.folder, "a) R 1 (b")
        os.symlink("/bin/sleep", program)
        p = subprocess.Popen([program, "60"])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        self.wait_until(lambda: "a) R 1 (b" in Path(f"/proc/{p.pid}/stat").read_text(), "the program did not start")
        self.assertEqual(int(self.pc._stat(p.pid)[self.pc.PARENT]), os.getpid())
        self.assertTrue(ap.pid_alive(ap.proc_token(p.pid)))

    def test_kill_tree_ends_a_child_in_a_session_of_its_own_and_nothing_else(self):
        other, p = self.start(), self.start(FAMILY)
        parent, child = p.stdout.readline().split()
        self.assertEqual(int(parent), p.pid)
        tok = ap.proc_token(int(child))
        ap.kill_tree(ap.proc_token(p.pid))
        self.wait_until(lambda: not ap.pid_alive(tok) and not ap.pid_alive(parent), "a process of the tree still runs")
        self.assertTrue(ap.pid_alive(str(other.pid)))

    def test_kill_tree_leaves_a_process_that_took_the_pid_over(self):
        p = self.start()
        ap.kill_tree(f"{p.pid}:1-00000000")
        self.assertIsNone(p.poll())

    def test_kill_tree_gives_this_process_the_signal_last(self):
        p, sent = self.start(), []
        with unittest.mock.patch.object(self.pc, "_signal", lambda pid, number: sent.append((pid, number))):
            self.pc.kill_tree(os.getpid())
        self.assertNotIn((os.getpid(), signal.SIGSTOP), sent)
        self.assertIn((p.pid, signal.SIGKILL), sent)
        self.assertEqual(sent[-1], (os.getpid(), signal.SIGKILL))

    def test_a_detached_process_has_its_own_session_and_outlives_its_starter(self):
        out, err = os.path.join(self.folder, "out"), os.path.join(self.folder, "err")
        show = "import os, sys; print(os.getpid(), os.getsid(0), os.getcwd()); print('e', file=sys.stderr)"
        tok, left = ap.spawn_detached([sys.executable, "-c", show], err, stdout=out, cwd=self.folder)
        self.assertTrue(left)
        self.wait_until(lambda: not ap.pid_alive(tok), "it did not end")
        pid = str(ap.token_pid(tok))
        self.assertEqual(ap.read(out).split(), [pid, pid, os.path.realpath(self.folder)])
        self.assertEqual(ap.read(err), "e\n")
        both = os.path.join(self.folder, "both")
        tok, _ = ap.spawn_detached([sys.executable, "-c", show], both, cwd=self.folder)
        self.wait_until(lambda: not ap.pid_alive(tok), "it did not end")
        self.assertIn("e\n", ap.read(both))
        # A starter that ends at once, as `autopilot.py start` does: what it started goes on
        code = ("import importlib.util, sys; spec = importlib.util.spec_from_file_location('ap', sys.argv[1]); "
                "ap = importlib.util.module_from_spec(spec); spec.loader.exec_module(ap); "
                "print(ap.spawn_detached([sys.executable, '-c', 'import time; time.sleep(60)'], sys.argv[2])[0])")
        tok = subprocess.run([sys.executable, "-c", code, ap.SELF, err], capture_output=True, text=True, check=True).stdout.strip()
        self.addCleanup(ap.kill_tree, tok)
        self.assertTrue(ap.pid_alive(tok))

    def test_a_detached_process_that_ended_is_cleaned_up_at_a_later_start(self):
        tok, _ = ap.spawn_detached([sys.executable, "-c", ""], os.path.join(self.folder, "err"))
        self.wait_until(lambda: not ap.pid_alive(tok), "it did not end")
        subprocess.run(["true"], check=True)
        self.assertFalse(os.path.exists(f"/proc/{ap.token_pid(tok)}"))

    def test_the_lock_is_one_process_at_a_time_and_ends_with_its_process(self):
        path = os.path.join(self.folder, "state.lock")
        disk, now = ap.Disk(), [0.0]
        release = disk.lock(path)
        clock = unittest.mock.patch.multiple(ap.time, time=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + 60))
        with clock:
            self.assertIsNone(disk.lock(path), "a second one got the lock")
        release()
        disk.lock(path)()
        p = self.start(f"import fcntl, time; f = open({path!r}, 'a+b'); fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); "
                       "time.sleep(60)")
        self.assertEqual(p.stdout.readline(), "held\n")
        with clock:
            self.assertIsNone(disk.lock(path), "it took the lock of another process")
        p.kill()
        p.wait()
        disk.lock(path)()

    def test_temp_redirect_falls_back_when_temp_is_empty_or_unset(self):
        rules = Path(ap.RS) / "scripts" / "autopilot" / "rules" / "vibe-calls.md"
        match = re.search(r"`([^`]*\{command\}[^`]*)`", rules.read_text(encoding="utf-8"))
        self.assertIsNotNone(match, "vibe-calls.md has no command redirect")
        command = match.group(1)
        own = Path(self.folder)
        cases = [({"TEMP": ""}, "/tmp"), ({}, "/tmp"), ({"TMPDIR": "", "TEMP": str(own)}, own), ({"TMPDIR": str(own)}, own)]
        for number, (variables, folder) in enumerate(cases):
            name = f"rs-vibe-calls-{os.getpid()}-{number}"
            path = Path(folder) / f"{name}-test.txt"
            env = {k: v for k, v in os.environ.items() if k not in ("TMPDIR", "TEMP")} | variables
            try:
                run = command.replace("{command}", "printf ok").replace("{branch}", name)
                subprocess.run(["bash", "-c", f"set -e; {run}"],
                               env=env, check=True, capture_output=True, text=True)
                self.assertEqual(path.read_text(encoding="utf-8"), "ok")
            finally:
                path.unlink(missing_ok=True)

    def test_memory_is_what_is_available_plus_the_free_swap(self):
        ram, commit = self.pc.memory()
        self.assertTrue(0 < ram <= commit)
        self.assertLess(ram, os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") + 1)
        os.mkdir(os.path.join(self.folder, "proc"))
        Path(self.folder, "proc", "meminfo").write_text("MemTotal: 9 kB\nMemAvailable:   2048 kB\nHugePages_Total: 0\nSwapFree: 1024 kB\n")
        with unittest.mock.patch.object(self.pc, "PROC", os.path.join(self.folder, "proc")):
            self.assertEqual(self.pc.memory(), (2048 * 1024, 3072 * 1024))
            Path(self.folder, "proc", "meminfo").write_text("MemTotal: 9 kB\n")
            with self.assertRaises(OSError):  # the tick tells it and goes on
                self.pc.memory()

    def test_the_space_is_read_only_of_a_file_system_of_its_own(self):
        self.assertIsNone(self.pc.temp_space(self.folder))
        used, total = self.pc.temp_space("/")
        self.assertTrue(0 < used <= total)
        endless = unittest.mock.Mock(f_blocks=0, f_bfree=0, f_frsize=4096)  # in memory, mounted with size=0
        with unittest.mock.patch.object(self.pc.os, "statvfs", return_value=endless):
            self.assertIsNone(self.pc.temp_space("/"))

    def test_the_numbers_for_the_memory_log(self):
        proc = Path(self.folder, "proc")
        (proc / "sys" / "kernel" / "random").mkdir(parents=True)
        (proc / "sys" / "kernel" / "random" / "boot_id").write_text("12345678-9abc\n")
        (proc / "meminfo").write_text("MemTotal: 16 kB\nMemAvailable: 9 kB\nCommitted_AS: 20 kB\n")
        (proc / "vmstat").write_text("pgfault 5\noom_kill 3\n")
        with unittest.mock.patch.object(self.pc, "PROC", str(proc)):
            numbers = self.pc.memory_numbers(self.folder)
            self.assertGreater(numbers.pop("disk_free"), 0)
            numbers.pop("tmp")  # of the real /tmp
            self.assertEqual(numbers, {"given": 16 * 1024, "used": 7 * 1024, "reserved": 20 * 1024, "boot": "12345678", "kills": 3})
            (proc / "vmstat").write_text("pgfault 5\n")
            with self.assertRaises(OSError):
                self.pc.memory_numbers(self.folder)

    def test_the_sizes_follow_no_link_and_count_a_hard_link_once(self):
        outside = tempfile.mkdtemp(prefix="rs-linux-test-outside-")
        self.addCleanup(remove_tree, outside)
        Path(outside, "big.bin").write_bytes(b"x" * 8_000_000)
        big = Path(self.folder, "big")
        (big / "inner").mkdir(parents=True)
        (big / "inner" / "file.bin").write_bytes(b"x" * 2_000_000)
        (big / "inner" / "to-outside").symlink_to(outside)
        (big / "inner" / "to-file").symlink_to(Path(outside, "big.bin"))
        os.link(big / "inner" / "file.bin", Path(self.folder, "again.bin"))
        Path(self.folder, "one.bin").write_bytes(b"x" * 500_000)
        os.symlink(outside, os.path.join(self.folder, "link"))
        locked = Path(self.folder, "locked")
        locked.mkdir()
        (locked / "hidden.bin").write_bytes(b"x" * 1_000_000)
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o700)
        before = sorted((str(p), p.lstat().st_mode, p.lstat().st_mtime_ns) for p in Path(self.folder).iterdir())
        sizes = dict(self.pc.temp_sizes(self.folder))
        self.assertEqual(sorted(sizes), ["again.bin", "big", "link", "locked", "one.bin"])
        self.assertTrue(2_000_000 <= sizes["big"] + sizes["again.bin"] < 2_100_000, sizes)  # the hard link once
        self.assertTrue(500_000 <= sizes["one.bin"] < 600_000, sizes)
        self.assertLess(sizes["link"], 100_000)
        if os.getuid():  # root reads it
            self.assertLess(sizes["locked"], 100_000)
        self.assertEqual(sorted((str(p), p.lstat().st_mode, p.lstat().st_mtime_ns) for p in Path(self.folder).iterdir()), before)

    def test_low_memory_without_a_desktop_closes_nothing(self):
        state = {"items": {}, "pending": [], "reported": {}, "inbox": []}
        with unittest.mock.patch.multiple(ap, pc=lambda: self.pc, log=lambda text: text, LOW_RAM=2**60):
            ap.watch_memory(state)
            ap.watch_memory(state)
        self.assertTrue(state["memory"]["low"])
        self.assertEqual(state["inbox"], [])

    def test_the_priority_stays_as_it_is(self):
        p = self.start()
        before = os.getpriority(os.PRIO_PROCESS, p.pid)
        self.pc.lower_priority(p.pid)
        self.assertEqual(os.getpriority(os.PRIO_PROCESS, p.pid), before)
        self.assertFalse(self.pc.runs_higher(p.pid))
        with unittest.mock.patch.object(ap, "run_tree", lambda args, timeout, **kw: subprocess.CompletedProcess(args, kw["creationflags"], "", "")):
            self.assertEqual(ap.run_claude(["claude", "agents"], ap.PRIMARY)[0], 0)

    def test_nobody_counts_as_away_without_a_presence_file(self):
        with unittest.mock.patch.dict(os.environ, {"CLAUDE_CLIENT_PRESENCE_FILE": os.path.join(self.folder, "gone")}):
            self.assertTrue(ap.away(), "test_autopilot.py sets KNOWS_AWAY")
            with unittest.mock.patch.object(ap, "KNOWS_AWAY", base.load("autopilot_as_it_is", ap.SELF).KNOWS_AWAY):
                self.assertFalse(ap.away())

    def test_the_images_hold_the_libraries_of_a_program(self):
        library = os.path.join(self.folder, "tool", "lib.bin")  # stands for a library in the folder of a uv tool
        os.mkdir(os.path.dirname(library))
        Path(library).write_bytes(b"x" * 4096)
        p = self.start(f"import mmap; f = open({library!r}, 'rb'); m = mmap.mmap(f.fileno(), 0, prot=mmap.PROT_READ); "
                       "print('mapped', flush=True); input()")
        self.assertEqual(p.stdout.readline(), "mapped\n")
        images = self.pc.process_images()
        self.assertIn(os.path.realpath(library), images)
        self.assertIn(os.path.realpath(sys.executable), images)

    def test_the_command_line_runs_here(self):
        with contextlib.redirect_stdout(io.TextIOWrapper(io.BytesIO(), encoding="utf-8")) as out, \
                unittest.mock.patch.object(sys, "argv", ["autopilot.py", "--help"]):
            ap.main()
            out.flush()
            self.assertIn("python autopilot.py add", out.buffer.getvalue().decode())
        with unittest.mock.patch.object(sys, "argv", ["autopilot.py", "status"]), \
                unittest.mock.patch.object(ap.sys, "platform", "darwin"), \
                contextlib.redirect_stdout(io.TextIOWrapper(io.BytesIO(), encoding="utf-8")), \
                self.assertRaises(SystemExit) as stop:
            ap.main()
        self.assertIn("Windows and Linux only", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
