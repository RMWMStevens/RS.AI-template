"""Tests for scripts/vibe-usage.py: tokens, cache share and list-price cost per Vibe session or run."""

import own_home  # noqa: F401  (first: the empty home of this run)

import csv
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vibe_store_fixture import DAY_MS, make_export, make_session, message  # noqa: E402

TODAY = date.today().isoformat()

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "vibe-usage.py"


class VibeUsageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def run_script(self, *args):
        env = {k: v for k, v in os.environ.items() if k not in ("VIBE_HOME", "RS_AUTOPILOT_HOME")}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home))
        return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], capture_output=True, text=True,
                              encoding="utf-8", env=env)

    def report(self, *args):
        result = self.run_script("report", "--since", "2025-01-15", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_cost_is_priced_from_uncached_cached_and_output_tokens(self):
        # 1,000,000 in (800,000 cached), 100,000 out: 200,000 x 0.21 + 800,000 x 0.025 + 100,000 x 0.60 per million
        make_session(self.home, "aaaaaaaa-1", tokens=(1_000_000, 800_000, 100_000))
        out = self.report()
        self.assertIn("$0.12", out)  # 0.042 + 0.020 + 0.060 = 0.122
        self.assertIn("80%", out)  # cache share
        self.assertIn("1,000,000", out)
        self.assertIn("list-price estimate", out)

    def test_days_models_and_the_since_date(self):
        make_session(self.home, "aaaaaaaa-1", end="2025-01-15T11:00:00+00:00")
        make_session(self.home, "bbbbbbbb-1", end="2025-01-14T11:00:00+00:00")
        out = self.report()
        self.assertEqual(out.count("mistral-5-0-flash"), 1)
        self.assertIn("2025-01-15", out)
        self.assertNotIn("2025-01-14", out)

    def test_skips_subagent_folders_and_sessions_without_model_calls(self):
        make_session(self.home, "child-cccc", tokens=(5, 5, 5), meta=False)
        make_session(self.home, "dddddddd-1", tokens=None)
        make_session(self.home, "eeeeeeee-1", parent="aaaaaaaa-1", tokens=(7, 7, 7))
        self.assertIn("No Vibe sessions with model calls", self.report())

    def test_unknown_model_price_is_n_a_and_said_loudly(self):
        make_session(self.home, "aaaaaaaa-1", model="some-new-model")
        result = self.run_script("report", "--since", "2025-01-15")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("n/a", result.stdout)
        self.assertIn("no list price for some-new-model", result.stdout)

    def test_an_export_gives_exit_code_and_stop_reason_and_replaces_its_session(self):
        make_session(self.home, "aaaaaaaa-1", tokens=(2000, 1000, 200))
        runs = self.home / "runs"
        make_export(runs / "build", "aaaaaaaa-1", usage=(1000, 500, 100), stop_reason="time_limit", exit_code=3)
        make_export(runs / "fix1", "aaaaaaaa-1", usage=(900, 400, 90))
        out = self.report("--runs", str(runs))
        self.assertIn("time_limit", out)
        self.assertIn("| 3 |", out)
        self.assertIn("| 2 |", out)  # two runs, and the session row is not counted again
        self.assertNotIn("2,000", out)
        self.assertIn("1,900", out)

    def test_export_prices_come_from_the_export(self):
        runs = self.home / "runs"
        make_export(runs / "one", "ffffffff-1", usage=(1_000_000, 0, 0), model="other-model", prices=(1.0, 0.5, 2.0))
        self.assertIn("$1.00", self.report("--runs", str(runs)))

    def test_an_export_price_of_zero_is_unknown_not_free(self):
        runs = self.home / "runs"
        make_export(runs / "one", "ffffffff-1", model="big-model", prices=(0.0, 0.0, 0.0))
        out = self.report("--runs", str(runs))
        self.assertIn("n/a", out)
        self.assertIn("no list price for big-model", out)

    def test_a_subagent_that_stopped_before_its_first_model_call_counts_nothing(self):
        make_session(self.home, "aaaaaaaa-1", tokens=(1000, 800, 100))
        make_session(self.home, "child-cccc", parent="aaaaaaaa-1", tokens=(5, 5, 5), meta=False)
        summary = next((self.home / ".vibe").rglob("child-cccc/listing-summary.json"))
        data = json.loads(summary.read_text(encoding="utf-8"))

        def stop_early(value):
            if isinstance(value, dict):
                if "tokenUsage" in value:
                    value["tokenUsage"] = None
                for inner in value.values():
                    stop_early(inner)

        stop_early(data)
        summary.write_text(json.dumps(data), encoding="utf-8")
        self.assertIn("1,000", self.report())

    def test_subagent_tokens_are_added_to_their_root_chat(self):
        make_session(self.home, "aaaaaaaa-1", tokens=(1000, 800, 100))
        make_session(self.home, "child-cccc", tokens=(500, 400, 50), meta=False, parent="aaaaaaaa-1")
        out = self.report()
        self.assertIn("| total |  | 1 | 1,500 | 1,200 | 150 |", out)
        self.assertIn("Subagent chats added to their root chat's row: 1.", out)
        self.assertNotIn("Not added", out)

    def test_a_subagent_without_its_root_chat_is_said_and_not_added(self):
        make_session(self.home, "aaaaaaaa-1")
        make_session(self.home, "child-cccc", tokens=(500, 400, 50), meta=False, parent="gone-1")
        make_session(self.home, "child-old", tokens=(500, 400, 50), meta=False, parent="gone-2",
                     updated_ms=DAY_MS - 3 * 86_400_000)
        make_session(self.home, "child-none", tokens=None, meta=False, parent="gone-3")
        out = self.report()
        self.assertIn("| total |  | 1 | 1,000 |", out)
        self.assertIn("Not added: 1 subagent chat(s) with 500 input tokens", out)

    def test_an_export_adds_its_subagents(self):
        make_session(self.home, "aaaaaaaa-1", tokens=(1000, 800, 100))
        make_export(self.home / "runs" / "one", "aaaaaaaa-1", usage=(1000, 800, 100), subagents=[(500, 400, 50)])
        out = self.report("--runs", str(self.home / "runs"))
        self.assertIn("| total |  | 1 | 1,500 | 1,200 | 150 |", out)

    def test_a_malformed_subagent_summary_fails_loudly(self):
        make_session(self.home, "aaaaaaaa-1")
        child = make_session(self.home, "child-bad", tokens=(1, 1, 1), meta=False)
        (child / "listing-summary.json").write_text('{"entry": {}}', encoding="utf-8")
        result = self.run_script("report", "--since", "2025-01-15")
        self.assertEqual(result.returncode, 1)
        self.assertIn("listing-summary.json", result.stderr)

    def test_a_chat_without_meta_tokens_is_counted_from_its_listing_summary(self):
        make_session(self.home, "aaaaaaaa-1", tokens=None, listing_tokens=(1000, 800, 100))
        out = self.report()
        self.assertIn("| total |  | 1 | 1,000 |", out)

    def test_a_meta_token_total_without_a_key_fails_loudly(self):
        folder = make_session(self.home, "aaaaaaaa-1")
        (folder / "meta.json").write_text(
            '{"start_time": "2025-01-15T10:00:00+00:00", "config": {"active_model": "m"}, "token_usage": {"input_tokens": 5}}',
            encoding="utf-8")
        result = self.run_script("report", "--since", "2025-01-15")
        self.assertEqual(result.returncode, 1)
        self.assertIn("meta.json", result.stderr)

    def test_an_export_with_zero_prices_uses_the_table_for_a_known_model(self):
        runs = self.home / "runs"
        make_export(runs / "one", "ffffffff-1", usage=(1_000_000, 800_000, 100_000), prices=(0.0, 0.0, 0.0))
        self.assertIn("$0.12", self.report("--runs", str(runs)))

    def test_since_must_be_a_full_date(self):
        result = self.run_script("report", "--since", "2025-1-5")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--since", result.stderr)

    def test_unknown_export_schema_fails_loudly(self):
        runs = self.home / "runs"
        make_export(runs / "one", "aaaaaaaa-1", schema_version=2)
        result = self.run_script("report", "--since", "2025-01-15", "--runs", str(runs))
        self.assertEqual(result.returncode, 1)
        self.assertIn("schema_version", result.stderr)

    def test_unknown_store_format_fails_loudly(self):
        make_session(self.home, "aaaaaaaa-1", store_format="mistral.vibe.unified-session-store/v2")
        result = self.run_script("report", "--since", "2025-01-15")
        self.assertEqual(result.returncode, 1)
        self.assertIn("store format", result.stderr)

    def history(self):
        path = self.home / "history" / "vibe-history-desktop.csv"
        return list(csv.DictReader(path.read_text(encoding="utf-8").splitlines()))

    def write_history(self):
        self.report("--device", "desktop", "--history-dir", str(self.home / "history"))

    def test_history_has_no_names(self):
        make_session(self.home, "aaaaaaaa-1", cwd="C:\\Dev\\Client Acme Corp", title="Secret title for jdoe@example.test",
                     entries=[message("rs-1", "user", "Mail jane@example.test", DAY_MS)])
        self.write_history()
        text = (self.home / "history" / "vibe-history-desktop.csv").read_text(encoding="utf-8")
        for name in ("Acme", "Secret title", "example.test", "ExampleProject", "jane"):
            self.assertNotIn(name, text)
        self.assertEqual([(r["date"], r["pc"], r["model"], r["runs"]) for r in self.history()],
                         [("2025-01-15", "desktop", "mistral-5-0-flash", "1")])

    def test_history_row_keeps_the_higher_total_and_takes_a_higher_one(self):
        first = make_session(self.home, "aaaaaaaa-1", tokens=(1000, 800, 100))
        make_session(self.home, "bbbbbbbb-1", tokens=(2000, 1600, 200))
        self.write_history()
        self.assertEqual([(r["runs"], r["input"]) for r in self.history()], [("2", "3000")])
        for path in sorted(first.rglob("*"), reverse=True):  # Vibe's chat folder is gone: a lower total must not replace the row
            path.unlink() if path.is_file() else path.rmdir()
        first.rmdir()
        self.write_history()
        self.assertEqual([(r["runs"], r["input"]) for r in self.history()], [("2", "3000")])
        make_session(self.home, "cccccccc-1", tokens=(5000, 4000, 500))  # more tokens that day: the row is replaced
        self.write_history()
        self.assertEqual([(r["runs"], r["input"]) for r in self.history()], [("2", "7000")])

    def test_a_resumed_chat_stays_on_the_day_it_started_and_its_row_only_grows(self):
        make_session(self.home, "aaaaaaaa-1", tokens=(1000, 800, 100))
        self.write_history()
        make_session(self.home, "bbbbbbbb-1", tokens=(2000, 1600, 200), end="2025-01-17T11:00:00+00:00")  # resumed two days later
        self.write_history()
        self.assertEqual([(r["date"], r["runs"], r["input"]) for r in self.history()], [("2025-01-15", "2", "3000")])

    def test_a_chat_from_before_since_that_went_on_after_it_is_shown_and_its_day_is_written_whole(self):
        make_session(self.home, "aaaaaaaa-1", start="2025-01-13T10:00:00+00:00", end="2025-01-15T11:00:00+00:00")
        make_session(self.home, "bbbbbbbb-1", start="2025-01-13T10:00:00+00:00", end="2025-01-13T11:00:00+00:00")
        make_session(self.home, "cccccccc-1", start="2025-01-12T10:00:00+00:00", end="2025-01-12T11:00:00+00:00")
        out = self.report("--device", "desktop", "--history-dir", str(self.home / "history"))
        self.assertIn("| 2025-01-13 | mistral-5-0-flash | 1 |", out)  # only the chat still active since --since
        self.assertEqual([(r["date"], r["runs"], r["input"]) for r in self.history()], [("2025-01-13", "2", "2000")])

    def test_an_export_counts_on_the_day_its_run_started(self):
        runs = self.home / "runs"
        make_export(runs / "one", "ffffffff-1", ended="2025-01-17T11:30:00Z")
        self.assertIn("| 2025-01-15 | mistral-5-0-flash | 1 |", self.report("--runs", str(runs)))

    def test_history_needs_a_device_name(self):
        result = self.run_script("report", "--since", "2025-01-15", "--history-dir", str(self.home))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--device", result.stderr)

    def test_no_vibe_folder_says_so_and_succeeds(self):
        result = self.run_script("report", "--since", "2025-01-15")
        self.assertEqual(result.returncode, 0)
        self.assertIn("No Vibe chats on this PC", result.stdout)

    def journal(self, folder, *statuses):
        """A journal line per status, shaped like the error of a failed turn."""
        (folder / "journal").mkdir()
        lines = [json.dumps({"turn": {"outcome": {"error": {"code": "x", "details": {"httpStatus": s, "model": "m"}}}}}) for s in statuses]
        (folder / "journal" / "0000000000000001.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_limit_hits_count_429_and_402_per_day_and_failover_rows_per_kind(self):
        self.journal(make_session(self.home, "aaaaaaaa-1"), 429, 429, 403, 402)  # 403 is not a limit
        self.journal(make_session(self.home, "bbbbbbbb-1", end="2025-01-10T11:00:00+00:00"), 429)  # before --since
        history = self.home / "history"
        history.mkdir()
        (history / "autopilot-costs-desktop.csv").write_text(
            "time,pc,project,feature,stage,chat,usd,models,findings,account,basis,in_m,cached_m,out_m,failover\n"
            "2025-01-15 10:00:00,desktop,p,f,build,c1,1.0,m,,primary,,,,,402\n"
            "2025-01-15 11:00:00,desktop,p,f,build,c2,1.0,m,,primary,,,,,limit\n"
            "2025-01-15 12:00:00,desktop,p,f,build,c3,1.0,m,,primary,,,,,\n", encoding="utf-8")
        out = self.report("--device", "desktop", "--history-dir", str(history))
        self.assertIn("Limit hits since 2025-01-15: HTTP 429 x2, HTTP 402 x1 (2025-01-15: 429 x2 402 x1); "
                      "RS Autopilot failover rows: 402 x1, limit x1.", out)

    def test_a_chat_with_a_journal_and_no_record_does_not_stop_the_report(self):
        make_session(self.home, "aaaaaaaa-1")
        self.journal(make_session(self.home, "child-bbbbbbbb", meta=False, tokens=None), 429)
        self.assertIn("Limit hits since 2025-01-15: HTTP 429 x0", self.report())

    def test_no_limit_hits_says_zero(self):
        make_session(self.home, "aaaaaaaa-1")
        self.assertIn("Limit hits since 2025-01-15: HTTP 429 x0, HTTP 402 x0; RS Autopilot failover rows: none.", self.report())

    def test_clean_removes_old_chats_and_keeps_todays_and_the_autopilots(self):
        old = time.time() - 3 * 86400
        for name, parent in (("old", None), ("child-old", "old"), ("needed", None), ("child-needed", "needed"),
                             ("today", None), ("root", None), ("child-today", "root")):
            folder = make_session(self.home, name, parent=parent)
            if name not in ("today", "child-today"):
                for path in [*folder.rglob("*"), folder]:
                    os.utime(path, (old, old))
        store = self.home / ".vibe" / "logs" / "session"
        (store / "continue-pointers").mkdir()
        for name in ("old", "today"):
            (store / "continue-pointers" / f"p-{name}").write_text(name + "\n", encoding="utf-8")
        (self.home / ".vibe" / "config.toml").write_text("x", encoding="utf-8")
        (self.home / ".rs-autopilot").mkdir()
        (self.home / ".rs-autopilot" / "state.json").write_text('{"items": [{"vibe": {"session": "needed"}}]}', encoding="utf-8")
        chats = lambda: sorted(p.name for p in (store / "unified").iterdir())  # noqa: E731
        every = chats()
        dry = self.run_script("clean", "--before", TODAY, "--dry-run")
        self.assertIn("Would remove 2 Vibe chats", dry.stdout, dry.stderr)
        self.assertEqual(chats(), every)
        done = self.run_script("clean", "--before", TODAY)
        self.assertIn("Removed 2 Vibe chats", done.stdout, done.stderr)
        self.assertEqual(chats(), ["child-needed", "child-today", "needed", "root", "today"])
        self.assertEqual([p.name for p in (store / "continue-pointers").iterdir()], ["p-today"])
        self.assertTrue((self.home / ".vibe" / "config.toml").is_file())

    def test_clean_removes_nothing_when_the_autopilots_state_cannot_be_read(self):
        folder = make_session(self.home, "old")
        for path in [*folder.rglob("*"), folder]:
            os.utime(path, (1, 1))
        (self.home / ".rs-autopilot").mkdir()
        (self.home / ".rs-autopilot" / "state.json").write_text('{"items": [', encoding="utf-8")
        self.assertNotEqual(self.run_script("clean", "--before", TODAY).returncode, 0)
        self.assertTrue(folder.is_dir())
        (self.home / ".rs-autopilot" / "state.json").unlink()  # an autopilot that never ran here
        self.assertEqual(self.run_script("clean", "--before", TODAY).returncode, 0)
        self.assertFalse(folder.is_dir())

    def test_clean_keeps_what_changed_since_the_day_the_chats_were_read(self):
        now, day = time.time(), 86400
        for name, age in (("read", 3), ("not-read", 1)):
            folder = make_session(self.home, name)
            for path in [*folder.rglob("*"), folder]:
                os.utime(path, (now - age * day, now - age * day))
        done = self.run_script("clean", "--before", (date.today() - timedelta(days=1)).isoformat())
        self.assertIn("Removed 1 Vibe chats", done.stdout, done.stderr)
        self.assertEqual([p.name for p in (self.home / ".vibe" / "logs" / "session" / "unified").iterdir()], ["not-read"])
        self.assertNotEqual(self.run_script("clean", "--before", (date.today() + timedelta(days=1)).isoformat()).returncode, 0)

    def test_clean_keeps_a_chat_that_is_open(self):
        folder = make_session(self.home, "idle")
        for path in [*folder.rglob("*"), folder]:
            os.utime(path, (1, 1))
        locks = self.home / ".vibe" / "logs" / "session" / "active"
        locks.mkdir()
        (locks / "idle.lock.json").write_text("{}", encoding="utf-8")
        self.assertIn("Removed 0 Vibe chats", self.run_script("clean", "--before", TODAY).stdout)
        self.assertTrue(folder.is_dir())


if __name__ == "__main__":
    unittest.main()
