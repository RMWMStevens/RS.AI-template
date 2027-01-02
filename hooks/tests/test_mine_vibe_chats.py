"""Tests for scripts/mine-vibe-chats.py: it keeps what a person typed in Vibe chats and how each chat ended."""

import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vibe_store_fixture import DAY_MS, denial, make_session, message  # noqa: E402

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "mine-vibe-chats.py"
DAY = "2025-01-15"


class MineVibeChatsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def run_script(self, *args, since=DAY):
        env = {k: v for k, v in os.environ.items() if k not in ("VIBE_HOME", "RS_AUTOPILOT_HOME")}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home))
        return subprocess.run([sys.executable, "-I", str(SCRIPT), *([since] if since else []), *args],
                              capture_output=True, text=True, encoding="utf-8", env=env)

    def chat(self, sid="aaaaaaaa-1", **kwargs):
        return make_session(self.home, sid, entries=[
            message("rs-1", "user", "Please answer one by one.", DAY_MS),
            message("assistant-1", "assistant", "First answer.", DAY_MS + 1000),
            message("rs-2", "user", "Look at <pasted_content id='x'>secret log line</pasted_content> now",
                    DAY_MS + 2000, source="turn_steer"),
            denial(DAY_MS + 3000),
            message("assistant-2", "assistant", "Final answer: done.", DAY_MS + 4000)], **kwargs)

    def test_keeps_typed_messages_and_the_outcome(self):
        self.chat()
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Please answer one by one.", result.stdout)
        self.assertIn("[pasted]", result.stdout)
        self.assertNotIn("secret log line", result.stdout)
        self.assertIn("Final answer: done.", result.stdout)
        self.assertNotIn("First answer.", result.stdout)
        self.assertIn("1 tool call denied by a hook", result.stdout)
        self.assertIn("2 messages in 1 Vibe chats since", result.stderr)

    def test_only_a_pre_tool_hook_error_counts_as_a_denial(self):
        make_session(self.home, "ffffffff-1", entries=[
            message("rs-1", "user", "Hello", DAY_MS), denial(DAY_MS + 1000, scope="post_tool")])
        self.assertNotIn("denied", self.run_script().stdout)

    def test_drops_prompts_of_headless_runs_subagents_and_context(self):
        make_session(self.home, "bbbbbbbb-1", entries=[
            message("message-1", "user", "Autopilot build prompt text", DAY_MS)])
        make_session(self.home, "child-cccc", entries=[
            message("user-child-1", "user", "Explore the repository", DAY_MS)], meta=False)
        make_session(self.home, "dddddddd-1", parent="bbbbbbbb-1", entries=[
            message("rs-9", "user", "Typed in a subagent record", DAY_MS)])
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        for text in ("Autopilot build prompt text", "Explore the repository", "Typed in a subagent record",
                     "CONTEXT-ONLY"):
            self.assertNotIn(text, result.stdout)
        self.assertIn("0 messages in 0 Vibe chats", result.stderr)
        self.assertIn("1 prompt of a `vibe -p` run", result.stderr)

    def test_what_is_left_out_counts_from_the_start_date(self):
        make_session(self.home, "bbbbbbbb-1", entries=[
            message("message-1", "user", "Autopilot build prompt text", DAY_MS),
            message("zz-1", "user", "Strange id text", DAY_MS)])
        self.assertNotIn("left out", self.run_script(since="2025-01-16").stderr)

    def test_since_date_and_no_files_written(self):
        self.chat()
        before = sorted(p for p in self.home.rglob("*"))
        self.assertIn("0 messages", self.run_script(since="2025-01-16").stderr)
        self.assertEqual(sorted(p for p in self.home.rglob("*")), before)

    def test_start_date_defaults_to_the_inbox_last_run_line(self):
        self.chat()
        inbox = self.home / ".rs-ai" / "inbox.md"
        inbox.parent.mkdir()
        inbox.write_text("Last run: 2025-01-16\nPC: desktop\n", encoding="utf-8")
        self.assertIn("since 2025-01-16", self.run_script(since=None).stderr)
        inbox.write_text("Last run: 2025-01-16\n- caf\u00e9\n", encoding="cp1252")
        self.assertIn("since 2025-01-16", self.run_script(since=None).stderr)

    def test_no_vibe_folder_says_so_and_succeeds(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0)
        self.assertIn("No Vibe chats on this PC", result.stderr)

    def test_unknown_store_format_fails_loudly(self):
        self.chat(store_format="mistral.vibe.unified-session-store/v2")
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn("store format", result.stderr)
        self.assertIn("mine-vibe-chats.py", result.stderr)

    def test_unknown_message_id_kind_is_counted_not_printed(self):
        make_session(self.home, "eeeeeeee-1", entries=[message("zz-1", "user", "Strange id text", DAY_MS)])
        result = self.run_script()
        self.assertNotIn("Strange id text", result.stdout)
        self.assertIn("1 message with an unknown id kind", result.stderr)


    def autopilot_run(self, key, step, *, kind="ok", exit_code=0, final="Build stage done.", denied=1, answers=False,
                      hour=10):
        """One step folder of the autopilot's Vibe builder, as scripts/vibe_run.py writes it (made-up content)."""
        folder = self.home / ".rs-autopilot" / "items" / key / "vibe" / step
        folder.mkdir(parents=True)
        (folder / "exit.json").write_text(json.dumps({
            "kind": kind, "exit": exit_code, "started": f"2025-01-15T{hour}:00:00Z", "ended": f"2025-01-15T{hour}:30:00Z",
            "problems": [], "denied": ["bash"] * denied, "checks": {"ran": True, "ok": True},
            "outcome": "completed" if kind == "ok" else "deadline", "stop_reason": None if kind == "ok" else "interrupted",
            "usd": 0.1}), encoding="utf-8")
        (folder / "out.json").write_text(json.dumps(
            [{"id": "e1", "type": "effect", "detail": {"kind": "shell"}}, {"id": "e2", "type": "effect", "detail": {"kind": "file_read"}}]
            + [{"id": f"n{n}", "type": "notice", "message": "Denied tool 'bash'",
                "detail": {"kind": "hook_completed", "scope": "pre_tool", "status": "error"}} for n in range(denied)]),
            encoding="utf-8")
        (folder / "final.md").write_text(final, encoding="utf-8")
        if answers:
            (folder.parent / f"answers-{int(step[:2]) + 1}.md").write_text("- Scope: small", encoding="utf-8")
        return folder

    def test_autopilot_vibe_runs_and_claude_stage_chats(self):
        self.chat()
        key = "zz-made-up-work-key"
        self.autopilot_run(key, "01-build", kind="limit", exit_code=3, final="Secret work reply text", answers=True)
        self.autopilot_run(key, "02-build", hour=14)
        (self.home / ".rs-autopilot" / "autopilot.log").write_text("\n".join([
            f"2025-01-15 13:00:00 REPORT FAILOVER {key} (x): Vibe failed at build (limit: deadline)",
            f"2025-01-15 11:00:00 {key}: started the design chat aaaa1111",
            f"2025-01-15 11:05:00 REPORT QUESTIONS {key} design q.json x",
            f"2025-01-15 11:10:00 {key}: the resume started a copy bbbb2222 of chat aaaa1111",
            f"2025-01-15 11:20:00 {key}: stopped the design chat bbbb2222",
            f"2025-01-15 11:20:00 {key}: chat bbbb2222 cost design $1.50 (claude-opus-5-5 $1.50 0.02M out)",
            f"2025-01-15 11:20:01 REPORT STOPPED {key} secret work reason"]) + "\n", encoding="utf-8")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        out = result.stdout
        self.assertIn("## RS Autopilot Vibe runs since", out)
        self.assertIn("01-build · 30 min · 2 tool calls · 1 denied (bash) · limit exit 3, deadline, interrupted", out)
        self.assertIn("asked questions", out)
        self.assertIn("FAILOVER followed", out)
        self.assertNotIn("Secret work reply text", out)  # a work repo's reply stays out
        self.assertIn("2 runs, median 30 min, total 1.0 h", out)
        self.assertIn("failovers 1", out)
        self.assertIn("design · claude-opus-5-5 · $1.50 · 1 resumes · 1 QUESTIONS · ended: STOPPED", out)
        self.assertNotIn("secret work reason", out)
        self.assertIn("2 RS Autopilot Vibe runs and 1 Claude stage chats", result.stderr)

    def test_a_new_cost_line_keeps_its_findings_count(self):
        """A cost line with the new columns: the findings come from the named group, not a fixed group number."""
        self.chat()
        key = "zz-made-up-key"
        (self.home / ".rs-autopilot" / "items").mkdir(parents=True)
        (self.home / ".rs-autopilot" / "autopilot.log").write_text("\n".join([
            f"2025-01-15 11:00:00 {key}: started the build chat aaaa1111",
            f"2025-01-15 11:20:00 {key}: chat aaaa1111 cost build $16.70 (claude-opus-5-5 $16.70 0.30M out), "
            f"2.000000M in 1.000000M cached 0.300000M out 0.500000M cache 5m, 42.5 min, 5h 42%, week 18%, "
            f"new text $10.50, re-read $0.20, output $6.00, 3 findings in its first review"]) + "\n", encoding="utf-8")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("3 first-round findings", result.stdout)
        self.assertIn("first-round findings median 3", result.stdout)

    def test_a_checks_only_step_is_no_run_and_a_chat_without_an_end_is_still_open(self):
        self.chat()
        key = "zz-made-up-key"
        self.autopilot_run(key, "01-build", denied=0)
        checks = self.autopilot_run(key, "02-checks", denied=0, hour=14)
        data = json.loads((checks / "exit.json").read_text(encoding="utf-8"))
        data["checks"] = {"ran": True, "ok": False}
        (checks / "exit.json").write_text(json.dumps(data), encoding="utf-8")
        (self.home / ".rs-autopilot" / "autopilot.log").write_text(
            f"2025-01-15 11:00:00 {key}: started the design chat aaaa1111\n", encoding="utf-8")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1 runs, median 30 min, total 0.5 h", result.stdout)
        self.assertIn("checks failed 1", result.stdout)
        self.assertIn("ended: ok x1; time per step: build 1x median 30 min, checks 1x median 30 min", result.stdout)
        self.assertIn("ended: still open x1", result.stdout)

    def test_a_claude_review_step_counts_its_cost_apart(self):
        self.chat()
        folder = self.home / ".rs-autopilot" / "items" / "zz-made-up-key" / "vibe" / "02-review1"
        folder.mkdir(parents=True)
        (folder / "claude.json").write_text(json.dumps({"duration_ms": 60000, "is_error": False, "total_cost_usd": 0.5,
                                                        "num_turns": 3, "result": "No findings."}), encoding="utf-8")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Vibe $0.00 list price, Claude reviews $0.50", result.stdout)

    def test_an_empty_json_file_counts_as_absent(self):
        """A run that has not written its output yet, or died before it did, leaves a 0-byte file."""
        self.chat()
        items = self.home / ".rs-autopilot" / "items"
        review = items / "zz-made-up-key" / "vibe" / "02-review1"
        review.mkdir(parents=True)
        (review / "claude.json").write_bytes(b"")
        (review / "prompt.md").write_text("Review it.", encoding="utf-8")
        os.utime(review / "prompt.md", (DAY_MS / 1000, DAY_MS / 1000))
        build = self.autopilot_run("zz-made-up-key", "01-build", denied=0)
        (build / "export.json").write_bytes(b"")
        (self.home / ".rs-autopilot" / "autopilot.log").write_text(
            "2025-01-15 11:00:00 zz-made-up-key: started the design chat aaaa1111\n", encoding="utf-8")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("02-review1 · ", result.stdout)
        self.assertIn("running or never ended", result.stdout)
        self.assertIn("## RS Autopilot Claude stage chats", result.stdout)
        self.assertIn("2 RS Autopilot Vibe runs and 1 Claude stage chats", result.stderr)

    def test_a_resumed_run_counts_only_its_own_entries(self):
        self.chat()
        folder = self.autopilot_run("zz-made-up-key", "02-fix", denied=0)
        started_ms = int(datetime(2025, 1, 15, 10, tzinfo=timezone.utc).timestamp() * 1000)
        own = [{"id": "e1", "type": "effect", "createdAt": started_ms + 1000, "detail": {"kind": "shell"}},
               {"id": "n1", "type": "notice", "createdAt": started_ms + 2000, "message": "Denied tool 'edit'",
                "detail": {"kind": "hook_completed", "scope": "pre_tool", "status": "error", "content": "Denied tool 'edit'"}}]
        earlier = [{"id": f"old{n}", "type": "effect", "createdAt": started_ms - 60000, "detail": {"kind": "shell"}}
                   for n in range(5)] + [{"id": "n0", "type": "notice", "createdAt": started_ms - 1000,
                                          "message": "Denied tool 'bash'",
                                          "detail": {"kind": "hook_completed", "scope": "pre_tool", "status": "error"}}]
        (folder / "out.json").write_text(json.dumps(earlier + own), encoding="utf-8")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("02-fix · 30 min · 1 tool calls · 1 denied (edit)", result.stdout)

    def test_no_autopilot_folder_says_so(self):
        self.chat()
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No RS Autopilot runs on this PC", result.stderr)


if __name__ == "__main__":
    unittest.main()
