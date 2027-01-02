"""Runs the time-context.sh commands of settings/settings.template.json the way Claude Code starts them and checks
their output."""
import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from git_fixture import hook_commands, hook_shell  # noqa: E402

SHELL = hook_shell()


def run_hook(command, payload):
    out = subprocess.run([*SHELL, command], input=json.dumps(payload), capture_output=True,
                         text=True, encoding="utf-8", timeout=30, check=True).stdout
    return json.loads(out)["hookSpecificOutput"]


@unittest.skipUnless(SHELL, "needs Git's bash on Windows")
class TimeContextTests(unittest.TestCase):
    def test_an_autopilot_prompt_names_the_chat_rs_autopilot(self):
        [command] = hook_commands("UserPromptSubmit", "time-context.sh")
        out = run_hook(command, {"prompt": "/rs:autopilot work on the bug list"})
        self.assertEqual(out["sessionTitle"], "RS Autopilot")
        self.assertTrue(out["additionalContext"].startswith("Message sent at local time "))

    def test_other_prompts_and_events_leave_the_name_alone(self):
        [prompt_command] = hook_commands("UserPromptSubmit", "time-context.sh")
        [tool_command] = hook_commands("PostToolBatch", "time-context.sh")
        self.assertNotIn("sessionTitle", run_hook(prompt_command, {"cwd": r"C:\Dev\Widget", "prompt": "status"}))
        self.assertNotIn("sessionTitle", run_hook(
            prompt_command, {"cwd": r"C:\Dev\Widget", "prompt": "what does /rs:autopilot do?"}))
        out = run_hook(tool_command, {"cwd": r"C:\Dev\Widget", "prompt": "/rs:autopilot status"})
        self.assertNotIn("sessionTitle", out)
        self.assertEqual(out["hookEventName"], "PostToolBatch")
        self.assertTrue(out["additionalContext"].startswith("Current local time "))

    def test_settings_that_still_call_it_without_an_event_answer_as_post_tool_use(self):
        [command] = hook_commands("PostToolBatch", "time-context.sh")
        old = command.replace(" PostToolBatch", "")

        self.assertEqual(run_hook(old, {})["hookEventName"], "PostToolUse")


if __name__ == "__main__":
    unittest.main()
