"""Tests of the priority of the autopilot's work (docs/autopilot.md → Priority): the loop, its chats and runs run below
normal, `claude` starts normal, and `status` names what does not."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

import test_autopilot as base
from fake_pc import FakePC
from git_fixture import remove_tree

ap = base.ap
tearDownModule = base.tearDownModule
pc = base.load("pc", ap.PC_FILE)  # the real one, on processes this test starts itself
WINDOWS = unittest.skipUnless(os.name == "nt", "Linux sets no priority (test_linux.py)")
BELOW, NORMAL = 0x4000, 0x20
SHOW = ("import ctypes; k = ctypes.windll.kernel32; k.GetCurrentProcess.restype = ctypes.c_void_p; "
        "k.GetPriorityClass.argtypes = [ctypes.c_void_p]; print(k.GetPriorityClass(k.GetCurrentProcess()))")


class PriorityTests(unittest.TestCase):
    def setUp(self):
        for folder in (ap.HOME, ap.ITEMS, ap.NOTES):  # test_autopilot's tearDownModule removes them when its tests ended first
            os.makedirs(folder, exist_ok=True)
        self.pc, self.logged = FakePC(), []
        patch = unittest.mock.patch.multiple(ap, pc=lambda: self.pc, log=self.logged.append)
        patch.start()
        self.addCleanup(patch.stop)
        self.repo = tempfile.mkdtemp(prefix="repo-")
        self.addCleanup(remove_tree, self.repo)

    def item(self, **extra):
        return {"key": "k", "title": "T", "repo": self.repo, "history": [], **extra}

    def state(self, *items):
        return {"items": {f"i{n}": i for n, i in enumerate(items)}, "pending": [], "reported": {}, "inbox": []}

    def test_the_loop_sets_itself_below_normal_at_its_start(self):
        with unittest.mock.patch.object(ap, "tick", lambda *a: None), contextlib.redirect_stdout(io.StringIO()), \
                unittest.mock.patch.multiple(ap, has_work=lambda s: False, read_vibe_plan=lambda s: None,
                                             update_vibe=lambda s: None):
            ap.save(self.state())
            ap.cmd_loop()
            self.assertEqual(self.pc.lowered, [os.getpid()])
            self.pc.priority_error = PermissionError(5, "Access is denied")
            ap.save(self.state())
            ap.cmd_loop()  # it goes on, and says so
        self.assertIn("loop: could not be set to below-normal priority: [Errno 5] Access is denied", self.logged)
        self.assertEqual(self.logged[-1], "loop: nothing left, the loop ends")

    @WINDOWS
    def test_a_detached_process_and_its_child_run_below_normal(self):
        out = os.path.join(self.repo, "out")
        show = f"import subprocess, sys; {SHOW}; sys.stdout.flush(); subprocess.run([sys.executable, '-c', {SHOW!r}])"
        token, _ = ap.spawn_detached([sys.executable, "-c", show], os.path.join(self.repo, "err"), stdout=out, cwd=self.repo)
        for _ in range(200):
            if not ap.pid_alive(token):
                break
            time.sleep(0.1)
        self.assertEqual(ap.read(out).split(), [str(BELOW)] * 2)

    @WINDOWS
    def test_a_claude_call_starts_at_normal_priority_from_a_loop_below_normal(self):
        flags = []

        def fake(args, timeout, **kwargs):
            flags.append(kwargs["creationflags"])
            return subprocess.CompletedProcess(args, 0, "", "")

        with unittest.mock.patch.object(ap, "run_tree", fake):
            ap.run_claude(["claude", "agents"], ap.PRIMARY)
            ap.run(["git", "status"])
        self.assertEqual([f & NORMAL for f in flags], [NORMAL, 0])

    @WINDOWS
    def test_the_real_calls_set_and_read_the_class_of_a_process(self):
        p = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE,
                             creationflags=NORMAL)
        try:
            self.assertTrue(pc.runs_higher(p.pid))
            pc.lower_priority(p.pid)
            self.assertFalse(pc.runs_higher(p.pid))
        finally:
            p.communicate()
        self.assertFalse(pc.runs_higher(p.pid))  # gone
        with self.assertRaises(OSError):
            pc.lower_priority(0)  # pid 0 cannot be opened

    def test_a_chat_is_set_after_its_start_its_resume_and_on_a_tick(self):
        chat = {"id": "0a1b2c3d", "sessionId": "s-1", "cwd": self.repo}
        item = self.item(stage="build")
        with unittest.mock.patch.multiple(ap, claude_bg=lambda *a: {**chat, "osPid": 11}, write_item_json=lambda i: None,
                                          builder_of=lambda *a: "claude", trust_clone=lambda *a: "", stage_prompt=lambda *a, **kw: "go",
                                          claude_build_cause=lambda *a: None, check_cwd=lambda *a: None):
            self.assertTrue(ap.start_stage(self.state(), item, "build"))
        with unittest.mock.patch.multiple(ap, claude_bg=lambda *a: {**chat, "osPid": 12}, write_item_json=lambda i: None):
            self.assertTrue(ap.resume(self.state(), item, "Carry on.", False))
        rows = {"0a1b2c3d": {"id": "0a1b2c3d", "pid": 13, "state": "working", "status": "busy"}}
        ap._tick.update(early=False)
        with unittest.mock.patch.multiple(ap, seen_chats=lambda accts: rows, check_chat=lambda *a: None,
                                          **{n: lambda *a: None for n in (
                                              "track_away", "watch_deploys", "remind_due", "account_checks", "usage_pauses",
                                              "watch_memory", "stop_replaced", "limit_check", "start_next", "start_progress")}):
            ap.tick(self.state(item), False, {})
        self.assertEqual(self.pc.lowered, [11, 12, 13])
        self.assertEqual(ap.token_pid(item["chat"]["proc"]), 13)
        self.assertNotIn("osPid", item["chat"])  # the state holds the token only

    def test_a_priority_that_cannot_be_set_is_logged_once_per_chat_and_goes_on(self):
        self.pc.priority_error = PermissionError(5, "Access is denied")
        item = self.item()
        first, second = {"id": "a"}, {"id": "b"}
        for chat in (first, first, second):
            ap.lower_chat(item, chat, 7)
        self.assertEqual(len(self.logged), 2)
        self.assertIn("chat a could not be set to below-normal priority", self.logged[0])
        ap.lower_chat(item, {"id": "c"}, None)  # no process yet: nothing to set
        self.assertEqual(len(self.logged), 2)

    def test_status_counts_the_chats_and_runs_that_are_not_below_normal(self):
        def process():
            p = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
            self.addCleanup(p.communicate)
            return p.pid

        working, over, run, gone = process(), process(), process(), process()
        chat = self.item(stage="build", chat={"id": "a", "proc": ap.proc_token(working)})
        stopped = self.item(stage="design", chat={"id": "b", "proc": ap.proc_token(over), "stopped": ap.now_iso()})
        done = self.item(stage="ready", chat={"id": "c", "proc": ap.proc_token(over)})
        ended = self.item(stage="build", chat={"id": "d", "proc": f"{gone}:1"})  # its pid now is another process's
        vibe = self.item(stage="build", chat={"id": "v", "vibe": True}, vibe={"pid": ap.proc_token(run)})
        state = self.state(chat, stopped, done, ended, vibe)
        self.assertEqual(ap.not_lowered(state), 0)
        self.pc.higher = {working, over, run, gone}
        self.assertEqual(ap.not_lowered(state), 2)  # the working chat and the Vibe run
        for higher, told in ((set(), False), ({working}, True)):
            self.pc.higher = higher
            ap.save(self.state(chat))
            with contextlib.redirect_stdout(io.StringIO()) as out, unittest.mock.patch.object(ap, "usage_line", lambda *a: ""):
                ap.cmd_status()
            self.assertEqual("Priority: not below normal for 1 of" in out.getvalue(), told)


if __name__ == "__main__":
    unittest.main()
