"""Runs hooks/check-fork-size.py the way Claude Code starts it, against throwaway transcripts."""
import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "check-fork-size.py")


def assistant(context):
    """A transcript entry for one request whose context is `context` tokens."""
    return {"type": "assistant",
            "message": {"usage": {"input_tokens": 10, "cache_creation_input_tokens": 990,
                                  "cache_read_input_tokens": context - 1000, "output_tokens": 500}}}


class ForkSizeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rs-fork-size-test-")
        self.transcript = os.path.join(self.tmp, "chat.jsonl")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, *entries):
        with open(self.transcript, "w", encoding="utf-8") as f:
            for entry in entries:
                f.write(json.dumps(entry) + "\n")

    def hook(self, subagent_type="fork", transcript=None):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Agent",
                   "transcript_path": transcript or self.transcript,
                   "tool_input": {"description": "x", "prompt": "x", "subagent_type": subagent_type}}
        return subprocess.run([sys.executable, "-I", HOOK], input=json.dumps(payload),
                              capture_output=True, text=True, encoding="utf-8")

    def test_blocks_a_fork_from_a_chat_above_100k(self):
        self.write({"type": "user", "message": {"content": "hi"}}, assistant(150_000))

        result = self.hook()

        self.assertEqual(result.returncode, 2)
        self.assertIn("150K", result.stderr)
        self.assertIn("fresh subagent", result.stderr)

    def test_allows_a_fork_from_a_chat_at_100k(self):
        self.write(assistant(100_000))

        self.assertEqual(self.hook().returncode, 0)

    def test_allows_a_fresh_subagent_from_a_big_chat(self):
        self.write(assistant(400_000))

        self.assertEqual(self.hook(subagent_type="general-purpose").returncode, 0)

    def test_reads_only_the_last_request(self):
        self.write(assistant(400_000), {"type": "system", "subtype": "compact_boundary"}, assistant(40_000))

        self.assertEqual(self.hook().returncode, 0)

    def test_an_api_error_entry_does_not_hide_a_big_chat(self):
        error = {"type": "assistant", "message": {"model": "<synthetic>", "usage": {"input_tokens": 0, "output_tokens": 0}}}
        self.write(assistant(150_000), error)

        self.assertEqual(self.hook().returncode, 2)

    def test_finds_the_last_request_behind_a_long_tool_result(self):
        long_result = {"type": "user", "message": {"content": [{"type": "tool_result", "content": "x" * 700_000}]}}
        self.write(assistant(150_000), long_result)

        self.assertEqual(self.hook().returncode, 2)

    def test_allows_when_the_transcript_is_missing(self):
        self.assertEqual(self.hook(transcript=os.path.join(self.tmp, "none.jsonl")).returncode, 0)


if __name__ == "__main__":
    unittest.main()
