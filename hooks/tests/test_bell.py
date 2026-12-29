"""Runs hooks/bell.sh the way the settings start it (`. bell.sh`) and checks its output."""
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from git_fixture import load  # noqa: E402

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bell.sh").replace("\\", "/")
RS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# Git's own bash by its full path: a bare `bash` can be WSL's bash.exe, which Windows finds in System32 before PATH.
BASH = load("phone_lock_for_bell_test", os.path.join(RS, "scripts", "phone_lock.py")).git_bash()


def run_hook(stdin_text):
    return subprocess.run([BASH, "-c", f'. "{HOOK}"'], input=stdin_text, capture_output=True,
                          text=True, encoding="utf-8", timeout=30)


@unittest.skipUnless(BASH, "needs Git's bash")
class BellTests(unittest.TestCase):
    def test_prints_the_bell_as_terminal_sequence_and_exits_0(self):
        result = run_hook(json.dumps({"hook_event_name": "Stop"}))

        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {"terminalSequence": "\x07"})

    def test_rings_for_empty_input_and_for_a_notification(self):
        for stdin_text in ("", "{}", json.dumps({"hook_event_name": "Notification", "notification_type": "permission_prompt"})):
            with self.subTest(stdin_text=stdin_text):
                result = run_hook(stdin_text)

                self.assertEqual(result.returncode, 0)
                self.assertEqual(json.loads(result.stdout), {"terminalSequence": "\x07"})

    def test_reads_a_large_input_to_the_end(self):
        result = run_hook(json.dumps({"hook_event_name": "Stop", "last_assistant_message": "x" * 2_000_000}))

        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {"terminalSequence": "\x07"})

    def test_stop_stays_quiet_while_background_work_runs(self):
        shell = {"id": "b9h6h6kuo", "type": "shell", "status": "running", "description": "Sleep", "command": "sleep 20"}
        agent = {"id": "a1", "type": "subagent", "status": "running", "description": "Research", "agent_type": "Explore"}
        cases = ([shell], [agent], [{"id": "m1", "type": "monitor", "status": "running", "description": "Watch"}],
                 [{"id": "w1", "type": "workflow", "status": "running", "description": "Review"}], [agent, shell])
        for i, tasks in enumerate(cases):
            with self.subTest(tasks=[task["type"] for task in tasks]):
                stop = {"hook_event_name": "Stop", "last_assistant_message": "x" * 2_000_000 if i == 0 else "done",
                        "background_tasks": tasks, "session_crons": []}
                result = run_hook(json.dumps(stop, separators=(",", ":")))  # compact, as Claude Code sends it

                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")

    def test_stop_rings_when_nothing_runs_also_with_a_scheduled_wake_up(self):
        cron = {"id": "c", "schedule": "*/5 * * * *", "recurring": True, "prompt": "x"}
        self.assert_rings({"hook_event_name": "Stop", "background_tasks": [], "session_crons": []},
                          {"hook_event_name": "Stop", "background_tasks": [], "session_crons": [cron]})

    def test_stop_rings_when_the_pattern_is_only_inside_a_message(self):
        message = 'quoted "background_tasks":[{"id":"x"}] in a reply'
        self.assert_rings({"hook_event_name": "Stop", "last_assistant_message": message, "background_tasks": []})

    def test_a_notification_rings_while_background_work_runs(self):
        task = {"id": "a1", "type": "subagent", "status": "running", "description": "Research"}
        self.assert_rings({"hook_event_name": "Notification", "notification_type": "permission_prompt",
                           "background_tasks": [task]})

    def assert_rings(self, *cases):
        for stdin in cases:
            with self.subTest(stdin=stdin):
                result = run_hook(json.dumps(stdin, separators=(",", ":")))

                self.assertEqual(result.returncode, 0)
                self.assertEqual(json.loads(result.stdout), {"terminalSequence": "\x07"})


if __name__ == "__main__":
    unittest.main()
