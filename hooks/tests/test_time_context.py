"""Runs hooks/time-context.sh the way the settings start it (`. time-context.sh {event}`) and checks its output."""
import json
import os
import shutil
import subprocess
import unittest

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "time-context.sh").replace("\\", "/")


def run_hook(event, payload):
    out = subprocess.run(["bash", "-c", f'. "{HOOK}" {event}'], input=json.dumps(payload), capture_output=True,
                         text=True, encoding="utf-8", timeout=30, check=True).stdout
    return json.loads(out)["hookSpecificOutput"]


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class TimeContextTests(unittest.TestCase):
    def test_an_autopilot_prompt_names_the_chat_autopilot(self):
        out = run_hook("UserPromptSubmit", {"prompt": "/rs:autopilot work on the bug list"})
        self.assertEqual(out["sessionTitle"], "Autopilot")
        self.assertTrue(out["additionalContext"].startswith("Message sent at local time "))

    def test_other_prompts_and_events_leave_the_name_alone(self):
        self.assertNotIn("sessionTitle", run_hook("UserPromptSubmit", {"cwd": r"C:\Dev\Widget", "prompt": "status"}))
        self.assertNotIn("sessionTitle", run_hook(
            "UserPromptSubmit", {"cwd": r"C:\Dev\Widget", "prompt": "what does /rs:autopilot do?"}))
        out = run_hook("PostToolUse", {"cwd": r"C:\Dev\Widget", "prompt": "/rs:autopilot status"})
        self.assertNotIn("sessionTitle", out)
        self.assertTrue(out["additionalContext"].startswith("Current local time "))


if __name__ == "__main__":
    unittest.main()
