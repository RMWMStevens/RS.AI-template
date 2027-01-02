"""Tests for scripts/mine-chats.py, on made-up transcripts in a temporary home."""
import own_home  # noqa: F401  (first: the empty home of this run)

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "mine-chats.py"
# Midday UTC gives the same local date in common time zones.
DAY = "2026-03-10"
SINCE = "2026-03-01"
PROJECT = "C--Code-tide-tables"


def user(content, minute, day=DAY, **extra):
    """Returns a transcript entry of the user."""
    return {"type": "user", "timestamp": f"{day}T12:{minute:02d}:00.000Z", "isSidechain": False,
            "message": {"role": "user", "content": content}, **extra}


class MineChatsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)

    def write_chat(self, name, entries, config=None, project=PROJECT):
        path = (config or self.home / ".claude") / "projects" / project / f"{name}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(entry) + "\n" for entry in entries), encoding="utf-8")

    def mine(self, *args, config=None):
        env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home))
        env.pop("CLAUDE_CONFIG_DIR", None)  # else the script reads the real chats
        if config:
            env["CLAUDE_CONFIG_DIR"] = str(config)
        result = subprocess.run([sys.executable, "-I", str(SCRIPT), *args], env=env,
                                capture_output=True, encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def test_prints_only_what_a_person_typed(self):
        markers = ["Another Claude session sent word about the bassoon",
                   "This session is being continued: the chat about the lantern",
                   "[SYSTEM NOTIFICATION] the kettle job ended",
                   "Caveat: the lines below mention a pelican",
                   "[Request interrupted by user while painting the fence]",
                   "<task-notification> the flamingo build ended",
                   "<command-name>/walrus</command-name> <command-args>trombone</command-args>"]
        entries = [
            user("Rename the humidity column", 1, origin={"kind": "human"}),
            user("Why is the tide chart empty?", 2),
            user([{"type": "text", "text": "Add a dark theme to the recipe page"}, {"type": "image"}], 3),
            user("Read this <pasted_content id='7'>\nquokka stack trace\n</pasted_content> first", 4),
            user("marmalade tool output", 5, toolUseResult={"stdout": ""}),
            user("<system-reminder>\nremember the lighthouse\n</system-reminder>", 6),
            user("relayed note on the harpsichord", 7, origin={"kind": "peer"}),
            user("summary that names the gondola", 8, isCompactSummary=True),
            user("meta text on the abacus", 9, isMeta=True),
            {**user("side question on the cactus", 10), "isSidechain": True},
            {"type": "assistant", "timestamp": f"{DAY}T12:11:00.000Z",
             "message": {"role": "assistant", "content": "answer about the otter, not the user"}},
        ]
        entries += [user(text, 20 + number) for number, text in enumerate(markers)]
        self.write_chat("first", entries)
        self.write_chat("agent-1", [user("subagent brief on the narwhal", 12)],
                        project=f"{PROJECT}/first/subagents")

        result = self.mine(SINCE)

        for kept in ("Rename the humidity column", "Why is the tide chart empty?",
                     "Add a dark theme to the recipe page", "Read this [pasted] first"):
            self.assertIn(f"- {DAY}: {kept}", result.stdout)
        for dropped in ("quokka", "marmalade", "lighthouse", "harpsichord", "gondola", "abacus", "cactus",
                        "otter", "narwhal", "bassoon", "lantern", "kettle", "pelican", "fence",
                        "flamingo", "walrus", "trombone"):
            self.assertNotIn(dropped, result.stdout)
        self.assertIn(f"## {DAY[:4]}", result.stdout)
        self.assertIn(PROJECT, result.stdout)
        self.assertIn(f"4 messages in 1 chats since {SINCE}", result.stderr)
        self.assertNotIn("repeats", result.stderr)

    def test_leaves_out_the_prompts_of_the_autopilot(self):
        stages = ("design", "build", "change", "ask", "fix", "screens")
        prompts = [f"Autopilot, Tide chart ({stage}): work on the walrus" for stage in stages]
        prompts.append("  Review branch `tide-chart` (worktree `C:/walrus`), head abc")
        typed = ["Autopilot, please pause the tide chart", "Autopilot, Tide chart (paint): a new idea",
                 "Review branch `tide-chart` for me", "Why did it say Autopilot, Tide chart (fix): twice?"]
        self.write_chat("only", [user(text, number) for number, text in enumerate(prompts + typed)])

        result = self.mine(SINCE)

        self.assertNotIn("walrus", result.stdout)
        for text in typed:
            self.assertIn(f"- {DAY}: {text}", result.stdout)
        self.assertIn("4 messages in 1 chats", result.stderr)

    def test_leaves_out_sdk_and_typed_test_prompts(self):
        kept = ("Keep a missing field.", "Keep another source.", "Reply with OK. Really?",
                "Please First run this Bash command later.", "Please Load the PushNotification later.")
        dropped = ("Drop the SDK prompt.", "Reply with OK.", "First run this Bash command now",
                   "Load the PushNotification now")
        entries = [user(kept[0], 1), user(kept[1], 2, promptSource="human"), user(dropped[0], 3, promptSource="sdk")]
        entries += [user(text, number) for number, text in enumerate((*kept[2:], *dropped[1:]), 4)]
        self.write_chat("only", entries)

        result = self.mine(SINCE)

        lines = result.stdout.splitlines()
        for text in kept:
            self.assertIn(f"- {DAY}: {text}", lines)
        for text in dropped:
            self.assertNotIn(f"- {DAY}: {text}", lines)
        self.assertIn("5 messages in 1 chats", result.stderr)

    def test_prints_a_repeated_message_once(self):
        question = user("Where do the backup logs go?", 1)
        self.write_chat("a-original", [question])
        self.write_chat("b-resumed", [question, user("Now rotate them weekly", 5)])
        self.write_chat("c-forked", [question])

        result = self.mine(SINCE)

        self.assertEqual(result.stdout.count("Where do the backup logs go?"), 1)
        self.assertEqual(result.stdout.count("Now rotate them weekly"), 1)
        self.assertEqual(result.stdout.count("## "), 2)
        self.assertIn("2 messages in 2 chats", result.stderr)
        self.assertIn("2 repeats", result.stderr)

    def test_title_is_the_date_and_the_project_folder(self):
        self.write_chat("only", [user("Sort the seed list by sowing month", 1)])

        self.assertIn(f"## {DAY} {PROJECT}\n", self.mine(SINCE).stdout)

    def test_starts_at_the_last_run_in_the_inbox(self):
        inbox = self.home / ".rs-ai" / "inbox.md"
        inbox.parent.mkdir()
        inbox.write_bytes(b"- caf\xe9 note that is not UTF-8\nLast run: 2026-03-10\n")
        self.write_chat("only", [user("Old request about the compass", 1, day="2026-03-05"),
                                 user("New request about the sextant", 2, day="2026-03-15")])

        result = self.mine()

        self.assertIn("sextant", result.stdout)
        self.assertNotIn("compass", result.stdout)
        self.assertIn("since 2026-03-10", result.stderr)

    def test_reads_the_folder_claude_config_dir_names(self):
        other = self.home / "other-config"
        self.write_chat("default", [user("Question about the windmill", 1)])
        self.write_chat("moved", [user("Question about the viaduct", 2)], config=other)

        output = self.mine(SINCE, config=other).stdout

        self.assertIn("viaduct", output)
        self.assertNotIn("windmill", output)

    def test_clean_when_another_script_imports_it(self):
        spec = importlib.util.spec_from_file_location("mine_chats", SCRIPT)
        miner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(miner)

        self.assertEqual(miner.clean("a" * 100, 80), "a" * 80 + " …")
        self.assertEqual(miner.clean("<Paste>\nmany lines\n</Paste>"), "[pasted]")
        self.assertEqual(miner.clean("  one   two\n\n\n\nthree  "), "one two\n\nthree")


if __name__ == "__main__":
    unittest.main()
