"""Runs hooks/compaction.py the way Claude Code starts it, against throwaway transcripts and a throwaway temp folder."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent
HOOK = HOOKS / "compaction.py"
STATUSLINE = HOOKS.parent / "scripts" / "statusline.py"

# What a subagent's own compaction adds to the hook input (test run on Claude Code 2.1.358, 24 Dec 2026)
SUBAGENT = {"agent_id": "a1", "agent_type": "general-purpose"}


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def assistant(context, model="claude-opus-5-6"):
    """A transcript entry for one request whose context is `context` tokens."""
    return {"type": "assistant", "message": {"model": model, "usage": {
        "input_tokens": 10, "cache_creation_input_tokens": 990, "cache_read_input_tokens": context - 1000,
        "output_tokens": 500}}}


class CompactionHookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rs-compaction-test-")
        self.transcript = os.path.join(self.tmp, "chat.jsonl")
        self.env = dict(os.environ, TMP=self.tmp, TEMP=self.tmp, TMPDIR=self.tmp)
        self.state = os.path.join(self.tmp, "rs-ai-compaction")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, *entries):
        with open(self.transcript, "w", encoding="utf-8") as f:
            for entry in entries:
                f.write((entry if isinstance(entry, str) else json.dumps(entry)) + "\n")

    def run_hook(self, mode, payload):
        result = subprocess.run([sys.executable, "-I", str(HOOK), mode], input=json.dumps(payload),
                                capture_output=True, text=True, encoding="utf-8", env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def size(self, session="s-1", event="PostToolBatch", **extra):
        payload = {"hook_event_name": event, "session_id": session, "transcript_path": self.transcript,
                   "tool_calls": [{"tool_name": "Bash", "tool_response": "x"}], **extra}
        out = self.run_hook("size", payload).stdout.strip()
        if not out:
            return None
        answer = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(answer["hookEventName"], event)  # Claude Code drops an answer for another event
        return answer["additionalContext"]

    def test_summary_asks_for_each_handover_part_and_the_own_compact_instructions(self):
        out = self.run_hook("summary", {"hook_event_name": "PreCompact", "trigger": "auto"}).stdout

        for part in ("note", "Plan step", "commits", "PR link", "Next", "review findings", "Decisions not yet",
                     "not yet passed on", "autopilot.py answer", "What still runs", "read on demand"):
            self.assertIn(part, out)
        own = (HOOKS.parent / "me" / "preferences.md").read_text(encoding="utf-8")
        first_line = own.split("## Compact instructions\n", 1)[1].splitlines()[0]
        self.assertIn(first_line, out)
        self.assertNotIn("## Compact instructions", out)
        self.assertNotIn("missing", out)

    def test_summary_stays_under_the_10000_character_limit(self):
        out = self.run_hook("summary", {"hook_event_name": "PreCompact", "trigger": "manual"}).stdout
        self.assertLess(len(out), 10_000)

    def test_summary_without_the_preferences_part_still_asks_for_the_handover_and_says_so(self):
        module = load(HOOK, "compaction_missing")
        module.PREFERENCES = os.path.join(self.tmp, "gone.md")
        with self.assertRaises(OSError):
            module.compact_instructions()
        Path(module.PREFERENCES).write_text("# Prefs\n\n## Time\nx\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            module.compact_instructions()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            module.summary()
        self.assertIn("Plan step", out.getvalue())
        self.assertIn("missing", out.getvalue())
        self.assertIn("me/preferences.md", err.getvalue())
        self.assertIn("Tell the user once", module.reorient())
        self.assertIn("gone.md", module.reorient())

    def test_a_subagent_gets_a_summary_text_about_its_own_task(self):
        out = self.run_hook("summary", {"hook_event_name": "PreCompact", "trigger": "auto", **SUBAGENT}).stdout

        for part in ("Your task", "word for word", "Done", "file and line", "Left", "report"):
            self.assertIn(part, out)
        for part in ("its note", "/rs:autopilot", "the user's own compact instructions"):
            self.assertNotIn(part, out, "that is for the chat that started it")

    def test_after_its_compaction_a_subagent_goes_on_with_its_task(self):
        out = self.run_hook("reorient", {"hook_event_name": "SessionStart", "source": "compact", **SUBAGENT}).stdout
        text = json.loads(out)["hookSpecificOutput"]["additionalContext"]

        self.assertIn("go on with your task", text)
        self.assertNotIn("\n", text)
        for part in ("## Progress", "git status", "autopilot"):
            self.assertNotIn(part, text, "that is for the chat that started it")

    def test_an_agent_type_without_an_agent_id_is_a_chat(self):
        """A chat started with `--agent` has an agent_type but no agent_id (docs: hooks): it gets the chat's texts."""
        for mode, event in (("summary", "PreCompact"), ("reorient", "SessionStart")):
            chat = {"hook_event_name": event}
            self.assertEqual(self.run_hook(mode, {**chat, "agent_type": "general-purpose"}).stdout,
                             self.run_hook(mode, chat).stdout)

    def test_reorient_names_the_note_parts_git_and_the_autopilot_command(self):
        out = json.loads(self.run_hook("reorient", {"hook_event_name": "SessionStart", "source": "compact"}).stdout)
        text = out["hookSpecificOutput"]["additionalContext"]

        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
        for part in ("## Progress", "## Decisions", "git status", "git log", "/rs:autopilot",
                     "commands/autopilot.md", "scripts/autopilot/chat/", "autopilot.py status", "read on demand"):
            self.assertIn(part, text)
        self.assertTrue((HOOKS.parent / "commands" / "autopilot.md").is_file())
        self.assertTrue((HOOKS.parent / "scripts" / "autopilot" / "chat").is_dir())
        self.assertNotIn("Tell the user", text)

    def test_an_entry_of_no_request_does_not_hide_the_last_one(self):
        self.write(assistant(300_000), assistant(0))
        self.assertIsNotNone(self.size(), "an API error entry counts 0 tokens")

    def test_no_warning_below_300k(self):
        self.write(assistant(299_999))
        self.assertIsNone(self.size())

    def test_warns_once_from_300k(self):
        self.write(assistant(300_000))
        text = self.size()
        self.assertIn("300K", text)
        self.assertIn("compacts it near 367K", text)
        self.assertIn("## Progress", text)
        self.assertIn("don't mention", text)
        self.assertIn("A `/rs:autopilot` chat or an ask chat writes nothing", text)

        self.write(assistant(300_000), assistant(320_000))
        self.assertIsNone(self.size())

    def test_a_sonnet_chat_is_warned_from_215k(self):
        self.write(assistant(214_999, "claude-sonnet-5-6"))
        self.assertIsNone(self.size())
        self.write(assistant(215_000, "claude-sonnet-5-6"))
        text = self.size()
        self.assertIn("215K", text)
        self.assertIn("compacts it near 250K", text)

    def test_warns_again_after_the_chat_shrank_and_grew_back(self):
        self.write(assistant(310_000))
        self.assertIsNotNone(self.size())
        self.write(assistant(310_000), assistant(30_000))
        self.assertIsNone(self.size())
        self.write(assistant(310_000), assistant(30_000), assistant(305_000))
        self.assertIsNotNone(self.size())

    def test_each_chat_is_warned_on_its_own(self):
        self.write(assistant(300_000))
        self.assertIsNotNone(self.size("s-1"))
        self.assertIsNotNone(self.size("s-2"))

    def test_a_subagent_is_never_warned(self):
        self.write(assistant(400_000))
        self.assertIsNone(self.size(agent_id="a-1"))

    def test_reads_the_last_request_behind_a_tool_result_bigger_than_the_tail(self):
        big = json.dumps({"type": "user", "message": {"content": "x" * (5 * 1024 * 1024)}})
        self.write(assistant(350_000), big)
        self.assertIn("350K", self.size())

    def test_a_chat_without_a_request_yet_is_not_warned(self):
        self.write({"type": "user", "message": {"content": "hi"}}, "not json", '["assistant", "usage"]')
        self.assertIsNone(self.size())

    def test_a_big_transcript_without_a_known_request_is_reported_once(self):
        self.write({"type": "user", "message": {"content": "x" * 1_100_000}}, {"type": "reply", "usage": {}})
        self.assertIn("format may have changed", self.size())
        self.assertIsNone(self.size())

    def test_a_marker_made_by_a_parallel_call_stops_a_second_warning(self):
        module = load(HOOK, "compaction_race")
        module.STATE = self.state
        path = module.marker("s-1")
        self.assertTrue(module.mark(path))
        self.assertFalse(module.mark(path))

    def test_an_unreadable_transcript_is_reported_once(self):
        self.transcript = os.path.join(self.tmp, "missing.jsonl")
        text = self.size()
        self.assertIn("can't read this chat's size", text)
        self.assertIsNone(self.size())

    def test_old_markers_are_removed_when_a_new_one_is_made(self):
        os.makedirs(self.state)
        old = os.path.join(self.state, "old.warned")
        open(old, "w").close()
        week_ago = time.time() - 8 * 86400
        os.utime(old, (week_ago, week_ago))
        self.write(assistant(300_000))
        self.size()
        self.assertFalse(os.path.exists(old))

    def test_the_warning_point_equals_where_the_status_line_turns_yellow(self):
        hook, status = load(HOOK, "compaction_warn"), load(STATUSLINE, "statusline_takeover")
        self.assertEqual((hook.WARN_TOKENS, hook.SONNET_WARN_TOKENS), (status.SIZE_WARN, status.SONNET_SIZE_WARN))


if __name__ == "__main__":
    unittest.main()
