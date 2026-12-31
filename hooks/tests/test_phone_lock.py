"""The lock on the test phone (scripts/phone_lock.py) and its guard in hooks/check-destructive-git.py. Every test uses a
home folder of its own, so it never reads or takes the real lock."""
import own_home  # noqa: F401  (first: the empty home of this run)

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from git_fixture import load, remove_tree  # noqa: E402

RS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(RS, "scripts", "phone_lock.py")
HOOK = os.path.join(RS, "hooks", "check-destructive-git.py")


lock = load("phone_lock_under_test", SCRIPT)
hook = load("check_destructive_git_for_phone", HOOK)


def gone_pid():
    p = subprocess.Popen([sys.executable, "-c", ""])
    p.wait()
    return p.pid


class PhoneTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="rs-phone-test-")
        self.addCleanup(remove_tree, self.home)
        self.folder = os.path.join(self.home, ".test-phone.lock")

    def env(self, session, pid=None):
        env = dict(os.environ, HOME=self.home, USERPROFILE=self.home, CLAUDE_CODE_SESSION_ID=session,
                   CLAUDE_PID=str(os.getpid() if pid is None else pid))
        return {k: v for k, v in env.items() if v}

    def run_lock(self, session, *args, pid=None):
        r = subprocess.run([sys.executable, "-I", SCRIPT, *args], capture_output=True, text=True, env=self.env(session, pid))
        return r.returncode, r.stdout + r.stderr

    def hold(self, line):
        os.mkdir(self.folder)
        if line is not None:
            with open(os.path.join(self.folder, "holder"), "w", encoding="utf-8") as f:
                f.write(line + "\n")

    def holder(self):
        return lock.holder(self.folder)


class LockTests(PhoneTests):
    def test_take_names_the_chat_and_its_process_and_only_that_chat_releases(self):
        self.assertIn("free", self.run_lock("chat-a", "status")[1])
        self.assertEqual(self.run_lock("chat-a", "take", "--what", "a test")[0], 0)
        self.assertRegex(self.holder(), rf"^chat chat-a pid {os.getpid()}:\d+(-\w+)? in .+ since \d{{4}}-.+: a test$")
        self.assertEqual(self.run_lock("chat-a", "take")[0], 0, "its own lock")
        for command in ("take", "release"):
            code, out = self.run_lock("chat-b", command)
            self.assertEqual(code, 1, command)
            self.assertIn("chat chat-a", out)
        self.assertEqual(self.run_lock("chat-a", "release")[0], 0)
        self.assertIsNone(self.holder())

    def test_take_with_an_unidentifiable_process_fails_without_creating_a_lock(self):
        with unittest.mock.patch.object(lock, "LOCK", self.folder), \
                unittest.mock.patch.object(lock, "autopilot") as ap, \
                unittest.mock.patch.dict(os.environ, self.env("chat-a", pid=4242)), \
                unittest.mock.patch.object(lock.sys, "stdout", new_callable=io.StringIO), \
                unittest.mock.patch.object(lock.sys, "stderr", new_callable=io.StringIO) as err:
            ap.return_value.proc_token.return_value = "4242"
            self.assertEqual(lock.main(["take"]), 1)
            self.assertIn("not running or its creation time cannot be read", err.getvalue())
        self.assertIsNone(self.holder())

    def test_a_lock_whose_process_is_gone_is_taken_over(self):
        self.hold(f"chat chat-a pid {gone_pid()}:1 in C:/x since now")
        self.assertIn("process is gone", self.run_lock("chat-b", "status")[1])
        code, out = self.run_lock("chat-b", "take")
        self.assertEqual(code, 0, out)
        self.assertIn("chat chat-b ", self.holder())
        self.assertEqual(os.listdir(self.home), [".test-phone.lock"], "nothing left aside")

    def test_a_lock_whose_process_ended_after_the_take_is_taken_over(self):
        chat = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
        self.addCleanup(chat.communicate)
        self.assertEqual(self.run_lock("chat-a", "take", pid=chat.pid)[0], 0)
        self.assertEqual(self.run_lock("chat-b", "take")[0], 1)
        chat.communicate(b"\n")
        self.assertEqual(self.run_lock("chat-b", "take")[0], 0)

    @unittest.skipIf(os.name == "nt", "the next test has the pids of Windows")
    def test_a_lock_of_a_script_that_ended_is_gone(self):
        self.assertTrue(lock.gone(f"{gone_pid()} chat x in /srv/x since now"))

    def test_a_reused_pid_does_not_keep_the_phone(self):
        self.hold(f"chat chat-a pid {os.getpid()}:1 in C:/x since now")  # this pid, of a process that started before
        self.assertEqual(self.run_lock("chat-b", "take")[0], 0)

    def test_a_lock_of_a_script_or_with_words_or_no_line_keeps_the_phone(self):
        for line in (f"{os.getpid()} chat chat-a in C:/x since now", "the user uses the phone", None):
            with self.subTest(line=line):
                self.hold(line)
                self.assertEqual(self.run_lock("chat-b", "take")[0], 1)
                remove_tree(self.folder)

    def test_a_take_that_waits_gets_the_phone_once_it_is_free(self):
        self.hold(f"chat chat-a pid {os.getpid()} in C:/x since now")
        waiter = subprocess.Popen([sys.executable, "-I", SCRIPT, "take", "--wait"], env=self.env("chat-b"),
                                  stdout=subprocess.PIPE, text=True)
        self.addCleanup(waiter.stdout.close)
        self.assertIn("Waiting for the phone, held by: chat chat-a", waiter.stdout.readline())
        remove_tree(self.folder)
        self.assertEqual(waiter.wait(timeout=60), 0)
        self.assertIn("chat chat-b ", self.holder())

    def test_without_a_chat_to_name_take_fails_and_says_how_to_fix_it(self):
        code, out = self.run_lock("", "take")
        self.assertEqual(code, 1)
        self.assertIn("CLAUDE_CODE_SESSION_ID", out)
        self.assertIsNone(self.holder())

    @unittest.skipUnless(os.name == "nt" and lock.git_bash(), "Git Bash on Windows")
    def test_the_pid_of_a_running_git_bash_script_is_not_gone(self):
        script = subprocess.Popen([lock.git_bash(), "-c", "echo $$; read line"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(script.stdout.close)
        pid = int(script.stdout.readline())
        self.assertFalse(lock.gone(f"{pid} chat x in /c/x since now"))
        script.stdin.close()
        script.wait(timeout=30)
        self.assertTrue(lock.gone(f"{pid} chat x in /c/x since now"))

    def test_the_git_bash_probe_does_not_accept_its_own_or_an_unreadable_pid(self):
        with unittest.mock.patch.object(lock.os, "name", "nt"), \
                unittest.mock.patch.object(lock, "git_bash", return_value="bash"), \
                unittest.mock.patch.object(lock, "autopilot") as ap, \
                unittest.mock.patch.object(lock.subprocess, "run") as run:
            ap.return_value.pid_alive.return_value = False
            for stdout, returncode, expected in (("4242\n", 0, True), ("4243\n", 0, False),
                                                 ("4243\n", 1, True), ("unreadable\n", 0, False)):
                with self.subTest(stdout=stdout, returncode=returncode):
                    run.return_value = subprocess.CompletedProcess([], returncode, stdout=stdout)
                    self.assertEqual(lock.gone("4242 chat x in C:/x since now"), expected)


class ReadTests(unittest.TestCase):
    """Which commands change what is on the phone."""

    def test_install_uninstall_and_a_broadcast_count_also_behind_options_and_wrappers(self):
        for command, powershell in (
                ("adb install -r app.apk", False), ("adb.exe -s emulator-5554 uninstall com.example", False),
                ("adb -d shell am broadcast -a com.example.PING", False), ('adb shell "am broadcast -a x"', False),
                ("MSYS_NO_PATHCONV=1 timeout 60 adb install-multiple a.apk b.apk", False), ('"$ADB" install -r a.apk', False),
                ('A="C:/x/platform-tools/adb.exe"; "$A" install -r a.apk', False), ('A=$(which adb) && ${A} uninstall x.y', False),
                ("$a = 'C:/x/adb.exe'; & $a install a.apk", True),
                ("cd /c/x && '/c/Program Files/adb.exe' install a.apk", False), ("python x.py take; adb install a.apk", False),
                ('bash -c "adb install a.apk"', False), ("bash <<EOF\nadb uninstall com.example\nEOF", False),
                ("for s in a b; do adb -s $s install x.apk; done", False),
                ('& "C:\\Android\\adb.exe" install app.apk', True), ("$out = & $adb shell am broadcast -a x", True),
                ('powershell -Command "adb install a.apk"', False)):
            with self.subTest(command=command):
                self.assertTrue(hook.phone_change(command, powershell))

    def test_reads_and_text_that_only_names_them_do_not(self):
        for command in ("adb devices", "adb logcat -d", "adb shell dumpsys package com.example", "adb shell am start -n a/.B",
                        "grep -rn 'adb install' docs", 'git commit -m "block adb install"', "echo adb install",
                        "cat > note.md <<'EOF'\nadb install a.apk\nEOF"):
            with self.subTest(command=command):
                self.assertIsNone(hook.phone_change(command))


class GuardTests(PhoneTests):
    def run_hook(self, command, session="chat-b", tool="Bash", vibe=False):
        sent = {} if vibe else {"session_id": session}  # vibe/pre-tool.py sends none
        payload = json.dumps({"tool_name": tool, "tool_input": {"command": command}, **sent})
        r = subprocess.run([sys.executable, "-I", HOOK], input=payload, capture_output=True, text=True, env=self.env(session))
        return r.returncode, r.stderr

    def test_another_chats_lock_blocks_and_says_who_holds_it_and_how_to_wait(self):
        self.assertEqual(self.run_hook("adb install a.apk")[0], 0, "free")
        self.assertEqual(self.run_lock("chat-a", "take")[0], 0)
        for tool in ("Bash", "PowerShell"):
            code, out = self.run_hook("adb install a.apk", tool=tool)
            self.assertEqual(code, 2, tool)
            self.assertIn("holds the test phone: chat chat-a ", out)
            self.assertIn("take --wait", out)
        # A take that fails and an install in the same call: the install does not slip through
        self.assertEqual(self.run_hook("python phone_lock.py take; adb install a.apk")[0], 2)
        self.assertEqual(self.run_hook("adb devices")[0], 0)
        self.assertEqual(self.run_hook("adb install a.apk", session="chat-a")[0], 0, "the holder")

    def test_a_vibe_run_passes_on_its_own_lock_and_not_on_another(self):
        env = load("vibe_run_for_phone", os.path.join(RS, "scripts", "vibe_run.py")).vibe_env({"CLAUDE_CODE_SESSION_ID": "loop-chat"})
        run = env["CLAUDE_CODE_SESSION_ID"]
        self.assertEqual((run, env["CLAUDE_PID"]), (f"vibe-{os.getpid()}", str(os.getpid())))
        self.assertEqual(self.run_lock(run, "take")[0], 0)
        self.assertEqual(self.run_hook("adb install a.apk", session=run, vibe=True)[0], 0)
        self.assertEqual(self.run_hook("adb install a.apk", session="vibe-1", vibe=True)[0], 2)

    def test_a_script_lock_of_this_chat_and_a_stale_lock_do_not_block(self):
        self.hold(f"{os.getpid()} chat chat-b in C:/x since now")
        self.assertEqual(self.run_hook("adb install a.apk")[0], 0)
        remove_tree(self.folder)
        self.hold(f"chat chat-a pid {gone_pid()}:1 in C:/x since now")
        self.assertEqual(self.run_hook("adb install a.apk")[0], 0)
        self.assertTrue(os.path.isdir(self.folder), "the guard changes nothing")


if __name__ == "__main__":
    unittest.main()
