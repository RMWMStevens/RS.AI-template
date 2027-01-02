"""Tests for scripts/claude-usage.py.

Each test runs `collect` the way /rs:improve does, on a throwaway home with synthetic transcripts, and reads the
files it writes. Nothing reads this PC's ~/.claude.
"""

import own_home  # noqa: F401  (first: the empty home of this run)

import csv
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vibe_store_fixture import make_session  # noqa: E402

SCRIPT = Path(__file__).resolve().parent.parent.parent / "scripts" / "claude-usage.py"
EMAIL, ORG = "jane@example.test", "Acme Synthetic Org"
PRIMARY_UUID, OLD_UUID = "uuid-primary-0001", "uuid-old-login-0003"


def reply(sid, n, **extra):
    """One model reply of chat `sid`, as Claude Code writes it, at the current time."""
    return {"type": "assistant", "sessionId": sid, "requestId": f"req-{sid}-{n}", "uuid": f"u-{sid}-{n}",
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), "cwd": "C:/Dev/project",
            "message": {"id": f"m-{sid}-{n}", "model": "claude-sonnet-5-5", "usage": {
                "input_tokens": 10, "output_tokens": 1000, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 50}},
            **extra}


def owner(sid, uuid):
    return {"type": "session-owner", "sessionId": sid, "accountUuid": uuid, "organizationUuid": "org-" + uuid}


NOON = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0)


def at(seconds):
    """A transcript stamp `seconds` after noon today (local time), in UTC as Claude Code writes it."""
    return (NOON + timedelta(seconds=seconds)).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def step(kind, sid, name, seconds, **extra):
    """A line of a chat at `seconds` after noon: `user` (typed prompt; `text`), `result` (tool result of tool id `tool`),
    `reply` (model reply; `model`, `blocks`) or a hook line (`attachment`)."""
    base = {"sessionId": sid, "uuid": f"{sid}-{name}", "timestamp": at(seconds), "cwd": "C:/Dev/project"}
    if kind == "user":
        return {"type": "user", "message": {"role": "user", "content": extra.pop("text")}, **base, **extra}
    if kind == "result":
        return {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": extra.pop("tool"), "content": "ok"}]}, **base, **extra}
    if kind == "attachment":
        return {"type": "attachment", "attachment": {"type": "hook_success", "hookEvent": "SessionStart",
                                                     "stdout": extra.pop("text")}, **base}
    return {**reply(sid, name, **extra.pop("agent", {})), **base, "message": {
        "id": f"m-{sid}-{name}", "model": extra.pop("model", "claude-sonnet-5-5"),
        "content": extra.pop("blocks", []), "usage": {"input_tokens": 10, "output_tokens": 1000,
                                                      "cache_read_input_tokens": 100, "cache_creation_input_tokens": 50}}}


def load_script():
    """Returns claude-usage.py as a module, to call its classes without running `collect`."""
    spec = importlib.util.spec_from_file_location("claude_usage", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def tool_use(tool_id, name="Bash"):
    return {"type": "tool_use", "id": tool_id, "name": name, "input": {}}


class UsageCase(unittest.TestCase):
    """A throwaway home with transcripts, and `collect` run on it. No tests of its own."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="rs-usage-test-"))
        self.out, self.hist = self.home / "out", self.home / "hist"
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)

    def login(self, config_file: Path, uuid: str):
        config_file.parent.mkdir(parents=True, exist_ok=True)
        config_file.write_text(json.dumps({"oauthAccount": {
            "accountUuid": uuid, "emailAddress": EMAIL, "organizationName": ORG, "organizationUuid": "org-" + uuid}}),
            encoding="utf-8")

    def chat(self, folder: Path, sid: str, records: list, sub: str = None):
        base = folder / "projects" / "C--Dev-project"
        path = base / (f"{sid}/subagents/{sub}.jsonl" if sub else f"{sid}.jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(r, separators=(",", ":")) for r in records) + "\n", encoding="utf-8")  # compact, as Claude Code writes it

    def run_collect(self):
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "VIBE_HOME", "RS_AUTOPILOT_HOME")}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home))
        return subprocess.run([sys.executable, "-I", str(SCRIPT), "collect", "--device", "desk", "--out-dir", str(self.out),
                               "--days", "1", "--history-dir", str(self.hist)],
                              env=env, capture_output=True, text=True, encoding="utf-8")

    def collect(self):
        result = self.run_collect()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.stdout = result.stdout
        report = json.loads(next(self.out.glob("*-desk.json")).read_text(encoding="utf-8"))
        with (self.hist / "history-desk.csv").open(encoding="utf-8", newline="") as fh:
            return report, list(csv.DictReader(fh))


class ClaudeUsageTests(UsageCase):
    def test_a_full_report_goes_after_60_days_and_nothing_else_does(self):
        self.login(self.home / ".claude.json", PRIMARY_UUID)
        self.chat(self.home / ".claude", "a", [owner("a", PRIMARY_UUID), reply("a", 1)])
        self.out.mkdir(parents=True, exist_ok=True)
        recent = f"{datetime.now() - timedelta(days=30):%Y%m%d}-desk.md"
        for name in ("20250101-desk.md", "20250101-desk.json", "20250101-laptop.md", "20250101-desk-summary.json", "notes-desk.md", recent):
            (self.out / name).write_text("{}", encoding="utf-8")
        self.assertEqual(self.run_collect().returncode, 0)
        today = f"{datetime.now():%Y%m%d}-desk"
        self.assertEqual({p.name for p in self.out.iterdir()},
                         {"20250101-laptop.md", "20250101-desk-summary.json", "notes-desk.md", recent, f"{today}.json", f"{today}.md"})

    def test_with_one_account_the_history_row_is_as_it_always_was(self):
        primary = self.home / ".claude"
        self.login(self.home / ".claude.json", PRIMARY_UUID)
        self.chat(primary, "a", [owner("a", PRIMARY_UUID), reply("a", 1)])

        report, rows = self.collect()
        _, rows_again = self.collect()

        (day,) = report["per_day"].values()
        self.assertEqual(list(day["by_account"]), ["primary"])
        self.assertEqual(len(rows), 1)
        self.assertNotIn("account_hash", rows[0])  # no new column for a PC with one account
        self.assertEqual(rows[0]["account"], " ".join(report["account"]))  # the hash, as before
        self.assertEqual(rows, rows_again)  # a second run changes nothing

    def test_with_one_folder_a_day_with_two_logins_stays_one_row(self):
        self.login(self.home / ".claude.json", PRIMARY_UUID)
        self.chat(self.home / ".claude", "p", [owner("p", PRIMARY_UUID), reply("p", 1)])
        self.chat(self.home / ".claude", "old", [owner("old", OLD_UUID), reply("old", 1)])  # a login switched by hand

        report, rows = self.collect()

        self.assertFalse(report["split_accounts"])
        self.assertEqual(len(rows), 1)
        self.assertNotIn("account_hash", rows[0])

    def test_opus_and_sonnet_5_6_have_their_own_prices_standard_and_fast(self):
        usage = {"input_tokens": 1_000_000, "output_tokens": 1_000_000, "cache_read_input_tokens": 1_000_000,
                 "cache_creation_input_tokens": 2_000_000,
                 "cache_creation": {"ephemeral_5m_input_tokens": 1_000_000, "ephemeral_1h_input_tokens": 1_000_000}}
        usd = load_script().usd
        # input + output + cache read + 5-minute write + 1-hour write
        for model, price in (("claude-opus-5-6", 4 + 20 + 0.20 + 5 + 8), ("claude-sonnet-5-6", 2 + 10 + 0.10 + 2.5 + 4)):
            self.assertAlmostEqual(usd(model, usage, "standard"), price)
            self.assertAlmostEqual(usd(model, usage, "fast"), 2 * price)

    def test_a_price_is_for_the_exact_model_name_with_or_without_a_date(self):
        price_for = load_script().price_for
        self.assertEqual(price_for("claude-haiku-4-5-20251001", 10), (1.00, 5.00, 0.10))
        self.assertEqual(price_for("claude-haiku-5-5-20261001", 100_001), (0.50, 2.50, 0.05))
        for model in ("claude-opus-5-7", "claude-sonnet-5-10", "claude-opus-5-6[1m]"):
            self.assertIsNone(price_for(model, 10), model)

    def test_a_model_without_a_price_stops_the_run_and_nothing_is_written(self):
        primary = self.home / ".claude"
        self.login(self.home / ".claude.json", PRIMARY_UUID)
        self.chat(primary, "a", [reply("a", 1)])
        self.collect()
        files = lambda: {p: p.read_bytes() for d in (self.out, self.hist) for p in d.rglob("*") if p.is_file()}
        before = files()
        self.chat(primary, "b", [step("reply", "b", n, 0, model="claude-opus-5-7") for n in ("r1", "r2")])

        result = self.run_collect()

        self.assertNotEqual(result.returncode, 0)
        for part in ("claude-opus-5-7 (2 replies)", "PRICES", "about-claude/pricing", "run it again"):
            self.assertIn(part, result.stderr)
        self.assertEqual(files(), before)

    def test_a_days_rows_are_replaced_at_a_lower_cost_and_kept_at_fewer_requests(self):
        self.login(self.home / ".claude.json", PRIMARY_UUID)
        self.chat(self.home / ".claude", "p", [owner("p", PRIMARY_UUID), reply("p", 1), reply("p", 2)])
        _, (row,) = self.collect()
        path = self.hist / "history-desk.csv"

        def stored(*rows):
            with path.open("w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, list(row))
                writer.writeheader()
                writer.writerows({**row, **r} for r in rows)
            return self.collect()[1]

        for old in ([{"api_usd": "9.00"}],  # the same requests at a higher price: a price went down since
                    [{"api_usd": "9.00", "requests": "1", "account": name} for name in ("primary", "second")]):
            self.assertEqual(stored(*old), [row], old)
        for old in ([{"api_usd": "0.00", "requests": "3"}],  # transcripts of that day were deleted since
                    [{"requests": "2", "account": name} for name in ("primary", "second")]):
            self.assertEqual(stored(*old), [{**row, **r} for r in old], old)

    def shares(self, report):
        """{kind: {model: (usd, seconds)}} of the one day a report holds."""
        (day,) = report["per_day"].values()
        return {kind: {m: (b["usd"], b["seconds"]) for m, b in models.items()} for kind, models in day["shares"].items()}

    def test_every_chat_gets_a_kind_and_its_work_time_goes_to_the_model_that_worked(self):
        primary = self.home / ".claude"
        self.login(self.home / ".claude.json", PRIMARY_UUID)
        hook = '{"additionalContext": "RS Autopilot: this chat works the feature \\"My Secret Feature\\" unattended, stage build. Follow"}'
        self.chat(primary, "st", [
            step("attachment", "st", "hook", 0, text=hook),
            step("user", "st", "p", 0, text="Autopilot, My Secret Feature (build): plan, build, verify"),
            step("reply", "st", "r1", 10, blocks=[tool_use("t1")]),  # 10 s of the model
            step("result", "st", "x1", 40, tool="t1"),  # 30 s of the tool, counted for the model that called it
            step("reply", "st", "r2", 50, blocks=[tool_use("t2", "AskUserQuestion")]),  # 10 s
            step("result", "st", "x2", 5000, tool="t2"),  # the wait for my answer: not work
            step("reply", "st", "r3", 5020, model="claude-opus-5-5"),  # 20 s of Opus
            step("reply", "st", "r4", 5020 + 601, model="claude-opus-5-5"),  # a gap over 10 minutes is a break
        ])
        self.chat(primary, "own", [
            step("user", "own", "p", 0, text="<command-message>rs:design</command-message>\n<command-name>/rs:design</command-name>"),
            step("reply", "own", "r1", 10), step("reply", "own", "r2", 30)])
        self.chat(primary, "own", [step("reply", "own", "s1", 100, agent={"attributionAgent": "rs-reviewer", "isSidechain": True, "agentId": "r"}),
                                   step("reply", "own", "s2", 125, agent={"attributionAgent": "rs-reviewer", "isSidechain": True, "agentId": "r"})],
                  sub="agent-r")  # a reviewer subagent: review, not the design chat that started it
        plain = [step("user", "plain", "p", 0, text="hello"), step("reply", "plain", "r1", 5)]
        self.chat(primary, "plain", plain)
        self.chat(primary, "plain", [step("reply", "plain", "e1", 200, agent={"attributionAgent": "Explore", "isSidechain": True, "agentId": "e"}),
                                     step("reply", "plain", "e2", 230, agent={"attributionAgent": "Explore", "isSidechain": True, "agentId": "e"})],
                  sub="agent-e")  # another subagent: its parent's kind
        self.chat(primary, "copy", plain)  # a fork copies lines into another file: counted once
        self.chat(primary, "resumed", [step("user", "resumed", "p", 0, text="Autopilot, Another Feature (design): carry on where you stopped."),
                                       step("reply", "resumed", "r1", 8)])  # no hook line: the first message says the stage
        self.chat(primary, "headless", [step("user", "headless", "p", 0, text="Review branch `x` (worktree `y`), head abc"),
                                        step("reply", "headless", "r1", 6)])

        report, _ = self.collect()

        shares = self.shares(report)
        seconds = {kind: {m: round(s) for m, (_, s) in models.items()} for kind, models in shares.items()}
        self.assertEqual(seconds, {"build (stage)": {"sonnet": 50, "opus": 20}, "design (own chat)": {"sonnet": 30},
                                   "general": {"sonnet": 35}, "design (stage)": {"sonnet": 8},
                                   "review (reviewer)": {"sonnet": 31}})
        (day,) = report["per_day"].values()
        self.assertAlmostEqual(sum(u for models in shares.values() for u, _ in models.values()), day["total"]["usd"], places=3)
        self.assertAlmostEqual(shares["review (reviewer)"]["sonnet"][0], 3 * shares["design (stage)"]["sonnet"][0], places=3)  # 3 replies against 1
        self.assertIn("| build (stage) |", self.stdout)
        self.assertIn("not money spent", self.stdout)
        summary = (self.hist / "reports").glob("*-desk-summary.json")
        text = next(summary).read_text(encoding="utf-8")
        self.assertIn('"shares"', text)
        for private in ("My Secret Feature", "Another Feature", "worktree", "carry on", "/rs:"):
            self.assertNotIn(private, text)

    def test_a_copied_line_still_tells_the_kind_of_the_chat_that_holds_it(self):
        work = load_script().Work()
        line = step("user", "a", "p", 0, text="<command-name>/rs:design</command-name>")
        work.see(Path("project/a.jsonl"), line)
        work.see(Path("project/b.jsonl"), dict(line))  # a fork copies the line, with the same uuid
        self.assertEqual((work.kind("a"), work.kind("b")), ("design (own chat)", "design (own chat)"))

    def test_a_tool_result_read_as_json_counts_for_the_model_that_called_the_tool(self):
        work, path = load_script().Work(), Path("project/a.jsonl")  # claude-usage.py reads most results by pattern; this one is a parsed line
        work.see(path, step("reply", "a", "r1", 0, blocks=[tool_use("t1")]))
        work.see(path, step("result", "a", "x1", 5, tool="t1"))
        self.assertEqual(sum(work.seconds.values()), 5)

    def test_vibe_chats_join_the_table_with_the_stage_of_their_autopilot_step_and_their_work_time(self):
        self.login(self.home / ".claude.json", PRIMARY_UUID)
        self.chat(self.home / ".claude", "a", [step("reply", "a", "r1", 0)])
        iso = lambda s: at(s).replace("Z", "+00:00")
        ms = lambda s: int((NOON + timedelta(seconds=s)).timestamp() * 1000)

        def entry(name, kind, start, end=None, role=None, tool=None):
            return {"id": name, "type": kind, "role": role, "createdAt": ms(start), "updatedAt": ms(start if end is None else end),
                    "detail": {"kind": "tool", "toolName": tool} if tool else None}

        prompt = lambda name, start: entry(name, "message", start, role="user")
        reply = lambda name, start: entry(name, "message", start, role="assistant")
        build = [prompt("p1", 0), reply("a1", 30), entry("e1", "effect", 40, 100, tool="file_system.bash"), reply("a2", 120),
                 prompt("p2", 900), reply("a3", 960)]  # the wait for the fix run's prompt is not work
        folder = make_session(self.home, "aaaaaaaa-1", tokens=(1_000_000, 800_000, 100_000), start=iso(0), end=iso(960), entries=build)
        (folder / "chunks" / "copy.json").write_text(json.dumps(build[:2]), encoding="utf-8")  # a resumed chat copies entries: counted once
        mine = [prompt("rs-1", 0), reply("a1", 20), entry("q1", "effect", 25, 325, tool="ui.ask_user_question"),  # the wait for my answer
                reply("a2", 335), reply("a3", 335 + 601)]  # a gap over 10 minutes is a break
        make_session(self.home, "bbbbbbbb-1", tokens=(1_000_000, 800_000, 100_000), start=iso(0), end=iso(5000), entries=mine)
        items = self.home / ".rs-autopilot" / "items"

        def run(item, name, session):
            folder = items / item / "vibe" / name
            folder.mkdir(parents=True)
            exit_json = {"kind": "ok", "started": at(0), "ended": at(5)} if session is None else \
                {"sessionId": session, "started": at(0), "ended": at(5000)}  # not read for the time: the chat's entries are
            (folder / "exit.json").write_text(json.dumps(exit_json), encoding="utf-8")

        run("feat", "01-build", "aaaaaaaa-1")
        run("feat", "02-fix1", "aaaaaaaa-1")  # a resumed step reuses its chat
        run("never-started", "01-build", None)  # Vibe was not installed: no chat, no crash
        for session, name, work in (("cccccccc-1", "01-change", 100), ("dddddddd-1", "02-review1", 50), ("eeeeeeee-1", "03-fix1", 30)):
            make_session(self.home, session, tokens=(1000, 800, 100), start=iso(0), end=iso(work),
                         entries=[prompt(f"{session}-p", 0), reply(f"{session}-a", work)])
            run("changed", name, session)

        report, _ = self.collect()

        shares = self.shares(report)
        self.assertEqual(round(shares["change (stage)"]["mistral-5-0-flash"][1]), 130)  # a fix round follows the change before it
        self.assertEqual(round(shares["review (stage)"]["mistral-5-0-flash"][1]), 50)
        self.assertAlmostEqual(shares["build (stage)"]["mistral-5-0-flash"][0], 0.122, places=3)
        self.assertEqual(round(shares["build (stage)"]["mistral-5-0-flash"][1]), 180)  # 30 + 10 + 60 + 20, then 60 in the fix run
        self.assertEqual(round(shares["general"]["mistral-5-0-flash"][1]), 35)  # 20 + 5 + 10: not the answer wait, not the break
        self.assertIn("| kind of work | model | $ | % of $ | hours | % of hours |", self.stdout)
        self.assertIn("| build (stage) | mistral-5-0-flash | $0.12 | 48% | 0.1 | 46% |", self.stdout)
        self.assertNotIn("aaaaaaaa-1", json.dumps(report["per_day"]))

    def run_script(self, *args):
        result = subprocess.run([sys.executable, "-I", str(SCRIPT), *args], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_history_says_which_pcs_share_an_account_and_marks_a_day_a_pc_did_not_run(self):
        self.hist.mkdir()
        head = "date,pc,api_usd,requests,output,cache_write,cache_read,input,account\n"
        (self.hist / "history-desk.csv").write_text(head + "2026-01-02,desk,3.00,1,1,1,1,1,aaa bbb\n", encoding="utf-8")
        (self.hist / "history-lap.csv").write_text(head + "2026-01-01,lap,1.00,1,1,1,1,1,aaa\n", encoding="utf-8")

        out = self.run_script("history", "--history-dir", str(self.hist))

        self.assertIn("| 2026-01-02 | $3.00 (100%) | not run | $3.00 |", out)
        self.assertIn("Same account on every PC: partly: aaa is used on desk, lap.", out)

    def test_history_shows_vibe_in_a_table_of_its_own_and_never_adds_it_to_the_api_usd(self):
        self.hist.mkdir()
        head = "date,pc,api_usd,requests,output,cache_write,cache_read,input,account\n"
        (self.hist / "history-desk.csv").write_text(head + "2026-01-02,desk,3.00,1,1,1,1,1,aaa\n", encoding="utf-8")
        self.assertNotIn("Vibe", self.run_script("history", "--history-dir", str(self.hist)))  # no Vibe file, no table
        head = "date,pc,model,runs,input,cached,output,usd\n"
        (self.hist / "vibe-history-desk.csv").write_text(
            head + "2026-01-02,desk,m1,1,1,1,1,1.0000\n2026-01-02,desk,m2,1,1,1,1,0.5000\n2026-01-03,desk,m1,1,1,1,1,\n",
            encoding="utf-8")
        (self.hist / "vibe-history-lap.csv").write_text(head + "2026-01-02,lap,m1,1,1,1,1,2.0000\n", encoding="utf-8")

        out = self.run_script("history", "--history-dir", str(self.hist))

        self.assertIn("| 2026-01-02 | $3.00 (100%) | $3.00 |", out)  # the Claude table as it was
        self.assertIn("list-price estimate", out)
        self.assertIn("| Day | desk | lap | total |", out)
        self.assertIn("| 2026-01-02 | $1.50 | $2.00 | $3.50 |", out)
        self.assertIn("| 2026-01-03 | n/a | - | n/a |", out)  # a model without a list price

    def test_compare_marks_a_day_a_pc_did_not_run(self):
        cold = {"count": 0, "usd": 0.0}
        day = lambda usd: {"total": {"usd": usd}, "by_model": {}, "by_agent": {}, "by_entrypoint": {}, "cold_writes": cold}
        files = []
        for device, account, days in (("desk", "aaa", {"2026-01-01": day(1.0), "2026-01-02": day(3.0)}),
                                      ("lap", "bbb", {"2026-01-01": day(1.0)})):
            files.append(self.home / f"{device}.json")
            files[-1].write_text(json.dumps({"device": device, "account": [account], "days": sorted(days), "per_day": days}),
                                 encoding="utf-8")

        out = self.run_script("compare", *map(str, files), "--out", str(self.home / "compare.md"))

        self.assertIn("| 2026-01-02 | $3.00 (100%) | not run | $3.00 |", out)
        self.assertIn("Same account on every PC: no, the PCs use different accounts.", out)

    def test_one_shared_account_reads_as_one_plan(self):
        self.assertEqual(load_script().same_account({"desk": {"aaa"}, "lap": {"aaa"}}), "yes, they share one plan")

    def test_a_cache_rebuild_gets_its_cause(self):
        cause = load_script().cold_cause
        call = lambda seconds, prompt: {"timestamp": at(seconds), "message": {"usage": {"input_tokens": prompt}}}
        self.assertEqual(cause(call(0, 0), None, 100), "first call")
        self.assertEqual(cause(call(10, 0), call(0, 1000), 100), "after compaction")
        self.assertEqual(cause(call(4000, 0), call(0, 1000), 900), "after an idle gap")
        self.assertEqual(cause(call(10, 0), call(0, 1000), 900), "other")

    def test_every_command_of_this_repo_is_a_known_label(self):
        commands = {p.stem for p in SCRIPT.parents[2].joinpath("commands").glob("*.md")}
        self.assertEqual(commands - set(load_script().OWN_COMMANDS), set())

    def test_a_review_round_on_vibe_counts_as_a_review_stage(self):
        folder = self.home / "reviews" / "20260101-round" / "vibe"
        folder.mkdir(parents=True)
        (folder / "exit.json").write_text(json.dumps({"sessionId": "ffffffff-1"}), encoding="utf-8")
        with mock.patch.dict(os.environ, {"RS_AUTOPILOT_HOME": str(self.home)}):
            self.assertEqual(load_script().autopilot_steps(), {"ffffffff-1": "review (stage)"})

    def test_a_vibe_check_counts_for_the_stage_that_started_it(self):
        for n, (stage, name) in enumerate((("build", "my-change-proof"), ("change", "live"))):
            folder = self.home / "vibe-checks" / "app-feature" / f"20260101-1200-{stage}-{name}-abc" / "run"
            folder.mkdir(parents=True)
            (folder / "exit.json").write_text(json.dumps({"sessionId": f"eeeeeeee-{n}"}), encoding="utf-8")
        with mock.patch.dict(os.environ, {"RS_AUTOPILOT_HOME": str(self.home)}):
            self.assertEqual(load_script().autopilot_steps(), {"eeeeeeee-0": "build (stage)", "eeeeeeee-1": "change (stage)"})

    def test_a_vibe_chat_from_before_the_days_that_went_on_in_them_counts_on_its_last_day(self):
        (self.home / "sessions" / "s1" / "chunks").mkdir(parents=True)
        rows = [{"id": "s1", "day": day, "last": last, "model": "m", "usd": 1.0}
                for day, last in (("2026-01-01", "2026-01-03"), ("2026-01-02", "2026-01-03"), ("2026-01-01", "2026-01-01"))]
        fake = SimpleNamespace(store=SimpleNamespace(SESSIONS=self.home / "sessions"), session_rows=lambda: rows,
                               read_json=None)
        with mock.patch.dict(os.environ, {"RS_AUTOPILOT_HOME": str(self.home)}):
            found = load_script().vibe_shares(fake, {"2026-01-02", "2026-01-03"})
        self.assertEqual([row[0] for row in found], ["2026-01-03", "2026-01-02"])

    def test_a_vibe_model_without_a_price_stops_the_share_table(self):
        folder = self.home / "sessions" / "s1"
        folder.mkdir(parents=True)
        fake = SimpleNamespace(store=SimpleNamespace(SESSIONS=self.home / "sessions"),
                               session_rows=lambda: [{"id": "s1", "day": "2026-01-01", "model": "zz-model", "usd": None}])
        with mock.patch.dict(os.environ, {"RS_AUTOPILOT_HOME": str(self.home)}), self.assertRaises(SystemExit) as stop:
            load_script().vibe_shares(fake, {"2026-01-01"})
        self.assertIn("no price for zz-model", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
