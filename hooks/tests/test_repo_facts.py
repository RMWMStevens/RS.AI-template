import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import importlib.util
import io
import itertools
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vibe_store_fixture import DAY_MS, make_session, store_root  # noqa: E402

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "repo-facts.py"
SPEC = importlib.util.spec_from_file_location("repo_facts", SCRIPT)
repo_facts = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = repo_facts
SPEC.loader.exec_module(repo_facts)

REPO = repo_facts.Repo("octo-owner/demo", "Demo", Path("/unused"))
OTHER_REPO = repo_facts.Repo("octo-owner/other", "Other", Path("/unused"))
IDS = itertools.count(1)


def at(day):
    return datetime.fromisoformat(f"2025-01-{day:02d}T12:00:00+00:00")


def event(command, status="success", *, tool="Claude", chat="chat", repo=REPO,
          created=None, edit=False, error="synthetic error"):
    order = next(IDS)
    call_id = f"event-{order}"
    if edit:
        result = repo_facts.Event(call_id, tool, chat, order, repo=repo, created=created, is_edit=True)
    else:
        result = repo_facts.shell_event(call_id, tool, chat, order, command, "", created)
        result.status = status
        result.error_line = error if status == "failure" else ""
    result.repo = repo
    return result


def recovery_events(chat, *, tool="Claude", repo=REPO, failed="git rev-parse --short",
                    worked="git rev-parse --verify HEAD"):
    return [
        event(failed, "failure", tool=tool, chat=chat, repo=repo, created=at(10)),
        event(worked, "success", tool=tool, chat=chat, repo=repo, created=at(11)),
    ]


def claude_call(call_id, chat, command, cwd, timestamp):
    return {
        "type": "assistant", "sessionId": chat, "cwd": str(cwd), "timestamp": timestamp,
        "message": {"content": [{
            "type": "tool_use", "id": call_id, "name": "Bash", "input": {"command": command},
        }]},
    }


def claude_result(call_id, chat, cwd, timestamp, text="", is_error=False, decision=None):
    record = {
        "type": "user", "sessionId": chat, "cwd": str(cwd), "timestamp": timestamp,
        "message": {"content": [{
            "type": "tool_result", "tool_use_id": call_id, "content": text, "is_error": is_error,
        }]},
    }
    if decision is not None:
        record["permissionDecision"] = decision
    return record


def claude_recovery(chat, cwd, *, failed="git rev-parse --short", worked="git rev-parse --verify HEAD",
                    error="fatal: bad revision"):
    return [
        claude_call(f"{chat}-fail", chat, failed, cwd, "2025-01-10T10:00:00Z"),
        claude_result(f"{chat}-fail", chat, cwd, "2025-01-10T10:00:01Z", error, True),
        claude_call(f"{chat}-worked", chat, worked, cwd, "2025-01-10T10:00:02Z"),
        claude_result(f"{chat}-worked", chat, cwd, "2025-01-10T10:00:03Z", "ok", False),
    ]


def vibe_effect(entry_id, command, created_ms, returncode, *, stderr="", status=None, tool="file_system.bash"):
    if tool == "file_system.edit":
        detail = {"kind": "tool", "toolName": tool, "input": {"file_path": "/tmp/example.txt", "old_string": "a", "new_string": "b"}}
        state = {"status": "completed", "output": {"structured_content": {}}}
    else:
        detail = {"kind": "tool", "toolName": tool, "input": {"command": command}}
        state = {
            "status": status or "completed",
            "output": {"structured_content": {"returncode": returncode, "stdout": "", "stderr": stderr}},
        }
        if status == "skipped":
            state = {"status": "skipped", "reason": "guard denied the call"}
    return {"id": entry_id, "type": "effect", "createdAt": created_ms, "detail": detail, "state": state}


def vibe_recovery(session, cwd, home, *, prefix="vibe"):
    entries = [
        vibe_effect(f"{prefix}-fail", "git rev-parse --short", DAY_MS, 1, stderr="fatal: bad revision"),
        vibe_effect(f"{prefix}-worked", "git rev-parse --verify HEAD", DAY_MS + 1000, 0),
    ]
    return make_session(home, session, entries=entries, cwd=str(cwd))


class RepoFactsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.home = self.root / "home"
        self.home.mkdir()
        self.claude = self.root / "claude"
        self.claude.mkdir()
        self.vibe_sessions = self.root / "no-vibe"
        self.owner = self.root / "github-owner.txt"
        self.owner.write_text("octo-owner\n", encoding="utf-8")

    def resolver(self):
        with mock.patch.object(repo_facts.setup, "OWNER_FILE", self.owner):
            return repo_facts.RepoResolver()

    def git(self, *args, cwd=None, env=None):
        full_env = os.environ.copy()
        full_env.update(env or {})
        result = subprocess.run(["git", *(["-C", str(cwd)] if cwd else []), *args],
                                capture_output=True, text=True, env=full_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def make_repo(self, name="Demo", owner="octo-owner", agents=None, commit_date=None):
        origin = self.root / f"{name}-origin.git"
        main = self.root / "dev" / name
        main.parent.mkdir(exist_ok=True)
        self.git("init", "--bare", "--initial-branch=main", str(origin))
        self.git("clone", str(origin), str(main))
        self.git("config", "user.email", "test@example.test", cwd=main)
        self.git("config", "user.name", "Jane Example", cwd=main)
        if agents is not None:
            (main / "AGENTS.md").write_text(agents, encoding="utf-8")
            self.git("add", "AGENTS.md", cwd=main)
        env = None
        if commit_date:
            env = {"GIT_AUTHOR_DATE": commit_date, "GIT_COMMITTER_DATE": commit_date}
        self.git("commit", "--allow-empty", "-m", "Initial synthetic repo", cwd=main, env=env)
        self.git("push", "-u", "origin", "main", cwd=main)
        self.git("remote", "set-url", "origin", f"https://github.com/{owner}/{name}.git", cwd=main)
        return main

    def write_claude(self, chat, records):
        folder = self.claude / "project"
        folder.mkdir(exist_ok=True)
        (folder / f"{chat}.jsonl").write_text(
            "".join(json.dumps(record) + "\n" for record in records), encoding="utf-8"
        )

    def test_transcript_lines_split_on_lf_only_and_drop_only_the_terminal_empty_line(self):
        path = self.root / "lines.jsonl"
        path.write_text('{"text":"left\u2028right"}\n\n{"last":2}', encoding="utf-8")
        self.assertEqual(repo_facts.transcript_lines(path), ['{"text":"left\u2028right"}', "", '{"last":2}'])

        path.write_text('{"last":2}\n', encoding="utf-8")
        self.assertEqual(repo_facts.transcript_lines(path), ['{"last":2}'])
        path.write_text("", encoding="utf-8")
        self.assertEqual(repo_facts.transcript_lines(path), [])

    def test_read_claude_keeps_a_unicode_line_separator_inside_a_record(self):
        folder = self.claude / "project"
        folder.mkdir(exist_ok=True)
        record = claude_call("unicode", "unicode", "git status --short\u2028--branch", self.root, "2025-01-10T10:00:00Z")
        (folder / "unicode.jsonl").write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
        stderr = io.StringIO()
        with (
            mock.patch.object(repo_facts.mine_chats, "transcript_folders", return_value=[(self.claude, "own")]),
            contextlib.redirect_stderr(stderr),
        ):
            events = repo_facts.read_claude()

        self.assertEqual(len(events), 1)
        self.assertEqual(stderr.getvalue(), "")

    def test_transcript_bytes_are_replaced_and_unreadable_files_are_counted(self):
        repo = self.make_repo()
        folder = self.claude / "project"
        folder.mkdir(exist_ok=True)
        good = folder / "bytes.jsonl"
        records = claude_recovery("bytes", repo)
        good.write_bytes(b"\xff\n" + "".join(json.dumps(record) + "\n" for record in records).encode("utf-8"))
        broken = folder / "broken.jsonl"
        broken.write_text("", encoding="utf-8")
        original_read_text = Path.read_text

        def read_text(path, *args, **kwargs):
            if path == broken:
                raise OSError("synthetic read failure")
            return original_read_text(path, *args, **kwargs)

        stderr = io.StringIO()
        with (
            mock.patch.object(repo_facts.mine_chats, "transcript_folders", return_value=[(self.claude, "own")]),
            mock.patch.object(Path, "read_text", new=read_text),
            contextlib.redirect_stderr(stderr),
        ):
            events = repo_facts.read_claude()
        self.assertEqual(len(events), 2)
        self.assertIn("Could not read 1 Claude transcript file.", stderr.getvalue())

    def test_read_claude_malformed_records_counted_without_contents(self):
        repo = self.make_repo()
        folder = self.claude / "project"
        folder.mkdir(exist_ok=True)
        marker = "synthetic-private-marker"
        damaged = [
            json.dumps(claude_call("damaged-call", "damaged", "git status --short " + marker, repo, "2025-01-10T10:00:00Z"))[:-1],
            json.dumps(claude_result("damaged-result", "damaged", repo, "2025-01-10T10:00:01Z", marker))[:-1],
        ]
        records = claude_recovery("good", repo)
        (folder / "damaged.jsonl").write_text(
            "\n".join(damaged + [json.dumps(record) for record in records]) + "\n", encoding="utf-8"
        )
        stderr = io.StringIO()
        with (
            mock.patch.object(repo_facts.mine_chats, "transcript_folders", return_value=[(self.claude, "own")]),
            contextlib.redirect_stderr(stderr),
        ):
            events = repo_facts.read_claude()
        self.assertEqual(len(events), 2)
        self.assertIn("Could not parse 2 Claude JSONL records.", stderr.getvalue())
        self.assertNotIn(marker, stderr.getvalue())

    def test_read_claude_malformed_non_tool_lines_warn_without_losing_tool_calls(self):
        repo = self.make_repo()
        folder = self.claude / "project"
        folder.mkdir(exist_ok=True)
        ordinary = json.dumps({"type": "user", "message": {"content": "ordinary message"}})[:-1]
        records = claude_recovery("good", repo)
        (folder / "non-tool.jsonl").write_text(
            ordinary + "\n\n" + "".join(json.dumps(record) + "\n" for record in records),
            encoding="utf-8",
        )
        stderr = io.StringIO()
        with (
            mock.patch.object(repo_facts.mine_chats, "transcript_folders", return_value=[(self.claude, "own")]),
            contextlib.redirect_stderr(stderr),
        ):
            events = repo_facts.read_claude()
        self.assertEqual(len(events), 2)
        self.assertIn(
            "Could not parse 2 Claude JSONL records. Tool calls in malformed records may be missing.",
            stderr.getvalue(),
        )

    def test_read_claude_damaged_tool_type_is_counted(self):
        repo = self.make_repo()
        folder = self.claude / "project"
        folder.mkdir(exist_ok=True)
        marker = "synthetic-private-marker"
        damaged = claude_result("damaged-type", "damaged", repo, "2025-01-10T10:00:01Z", marker)
        damaged["message"]["content"][0]["type"] = "tool_resul"
        records = claude_recovery("good", repo)
        (folder / "damaged-type.jsonl").write_text(
            json.dumps(damaged)[:-1] + "\n" + "".join(json.dumps(record) + "\n" for record in records),
            encoding="utf-8",
        )
        stderr = io.StringIO()
        with (
            mock.patch.object(repo_facts.mine_chats, "transcript_folders", return_value=[(self.claude, "own")]),
            contextlib.redirect_stderr(stderr),
        ):
            events = repo_facts.read_claude()
        self.assertEqual(len(events), 2)
        self.assertIn("Could not parse 1 Claude JSONL record.", stderr.getvalue())
        self.assertNotIn(marker, stderr.getvalue())

    def test_read_claude_damaged_tool_call_without_markers_is_counted(self):
        repo = self.make_repo()
        folder = self.claude / "project"
        folder.mkdir(exist_ok=True)
        marker = "synthetic-private-marker"
        damaged = claude_call("damaged-call", "damaged", "git status --short " + marker, repo, "2025-01-10T10:00:00Z")
        damaged["message"]["content"][0]["type"] = "tool_us"
        damaged_line = json.dumps(damaged)[:-1]
        self.assertFalse(any(marker in damaged_line for marker in ('"tool_use"', '"tool_result"', '"tool_use_id"', '"toolUseResult"')))
        records = claude_recovery("good", repo)
        (folder / "damaged-call.jsonl").write_text(
            damaged_line + "\n" + "".join(json.dumps(record) + "\n" for record in records),
            encoding="utf-8",
        )
        stderr = io.StringIO()
        with (
            mock.patch.object(repo_facts.mine_chats, "transcript_folders", return_value=[(self.claude, "own")]),
            contextlib.redirect_stderr(stderr),
        ):
            events = repo_facts.read_claude()
        self.assertEqual(len(events), 2)
        self.assertIn("Could not parse 1 Claude JSONL record.", stderr.getvalue())
        self.assertNotIn(marker, stderr.getvalue())

    def run_main(self):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            mock.patch.object(repo_facts.setup, "OWNER_FILE", self.owner),
            mock.patch.object(repo_facts.mine_chats, "transcript_folders", return_value=[(self.claude, "own")]),
            mock.patch.object(repo_facts.vibe_store, "SESSIONS", self.vibe_sessions),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            repo_facts.main()
        return stdout.getvalue(), stderr.getvalue()

    def test_git_output_is_decoded_as_utf8_with_replacement(self):
        completed = subprocess.CompletedProcess(["git"], 0, stdout="→", stderr="")
        with mock.patch.object(repo_facts.subprocess, "run", return_value=completed) as run:
            self.assertEqual(repo_facts.git_output(["status"]), "→")
        self.assertEqual(run.call_args.kwargs["encoding"], "utf-8")
        self.assertEqual(run.call_args.kwargs["errors"], "replace")

    def test_mixed_chats_reach_three_and_examples_are_capped_and_clipped(self):
        repo = self.make_repo()
        long_error = "fatal: " + "x" * 250
        self.write_claude("claude-a", claude_recovery("claude-a", repo))
        self.write_claude("claude-b", claude_recovery("claude-b", repo))
        self.write_claude("claude-c", claude_recovery(
            "claude-c", repo, failed="git rev-parse --short " + "y" * 250, error=long_error
        ))
        vibe_recovery("vibe-a", repo, self.home)
        self.vibe_sessions = store_root(self.home)
        before = sorted(self.root.rglob("*"))
        stdout, stderr = self.run_main()
        self.assertEqual(sorted(self.root.rglob("*")), before)
        self.assertIn("## Demo", stdout)
        self.assertIn("### git rev-parse", stdout)
        self.assertIn("Claude chats: 3; Vibe runs: 1", stdout)
        self.assertEqual(stdout.count("- Failed: "), 3)
        for line in stdout.splitlines():
            if line.startswith(("- Failed: ", "  Error: ", "  Worked: ")):
                self.assertLessEqual(len(line), 160)
        self.assertIn("Left out: 0 Claude chats and 0 Vibe runs", stderr)

    def test_recovery_boundaries_arguments_window_and_edit(self):
        within = [event("git rev-parse --short", "failure", chat="within")]
        within += [event(f"git status --short {n}", chat="within") for n in range(5)]
        within.append(event("git rev-parse --verify HEAD", chat="within"))
        beyond = [event("git rev-parse --short", "failure", chat="beyond")]
        beyond += [event(f"git status --short {n}", chat="beyond") for n in range(6)]
        beyond.append(event("git rev-parse --verify HEAD", chat="beyond"))
        same = [event("git rev-parse --short", "failure", chat="same"),
                event("git rev-parse --short", chat="same")]
        edited = [event("git rev-parse --short", "failure", chat="edited"), event("", edit=True, chat="edited"),
                  event("git rev-parse --verify HEAD", chat="edited")]
        self.assertEqual(len(repo_facts.find_recoveries(within)), 1)
        self.assertEqual(repo_facts.find_recoveries(beyond), [])
        self.assertEqual(repo_facts.find_recoveries(same), [])
        self.assertEqual(repo_facts.find_recoveries(edited), [])
        two_chats = recovery_events("one") + recovery_events("two")
        self.assertEqual(repo_facts.render(two_chats, {}).count("### git rev-parse"), 0)

    def test_leading_commands_and_git_c_do_not_hide_the_command(self):
        expected = repo_facts.CommandKey("git", "rev-parse", ("--short",))
        for prefix in ('cd "/tmp/demo" && ', "set -e; ", "export X=1; ", "echo ok && "):
            _full, key = repo_facts.parse_command(prefix + "git rev-parse --short")
            self.assertEqual(key, expected, prefix)
        _full, key = repo_facts.parse_command("git -C /tmp/demo rev-parse --short")
        self.assertEqual(key, expected)
        events = [
            event('cd "/tmp/demo" && git rev-parse --short', "failure", chat="prefixed"),
            event("git -C /tmp/demo rev-parse --verify HEAD", chat="prefixed"),
        ]
        self.assertEqual(len(repo_facts.find_recoveries(events)), 1)

    def test_zero_exit_shell_error_and_read_only_programs(self):
        failed = event("git rev-parse --short", chat="zero")
        entry = vibe_effect("zero", "git rev-parse --short", DAY_MS, 0, stderr="bash: git: command not found")
        repo_facts.apply_vibe_state(failed, entry)
        self.assertEqual(failed.status, "failure")
        worked = event("git rev-parse --verify HEAD", chat="zero")
        self.assertEqual(len(repo_facts.find_recoveries([failed, worked])), 1)
        for command in (
            "awk '{print}' file", "grep error log.txt", "sed -n 1,2p file", "cut -d: -f1 file", "ls -la",
            "jq . file", "nl -ba file", "tr a b < file", "uniq file", "stat -c %s file", "echo ok", "printf %s\\n ok",
        ):
            _full, key = repo_facts.parse_command(command)
            self.assertIsNone(key, command)

    def test_successful_output_does_not_fail_or_stop_a_call(self):
        text = "permission denied is handled" + chr(10) + "permission to use git denied"
        claude = event("git diff", chat="successful-output")
        record = claude_result("successful-output", "successful-output", "/tmp", "2025-01-10T10:00:00Z", text, False)
        repo_facts.apply_claude_result(claude, record, record["message"]["content"][0])
        self.assertEqual(claude.status, "success")
        vibe = event("git diff", tool="Vibe", chat="successful-output")
        repo_facts.apply_vibe_state(vibe, vibe_effect("successful-output", "git diff", DAY_MS, 0, stderr=text))
        self.assertEqual(vibe.status, "success")

        for event_under_test, apply in ((claude, "claude"), (vibe, "vibe")):
            event_under_test.status = "unknown"
            if apply == "claude":
                record = claude_result("shell-error", "shell-error", "/tmp", "2025-01-10T10:00:00Z",
                                       "/usr/bin/bash: line 1: git: permission denied", False)
                repo_facts.apply_claude_result(event_under_test, record, record["message"]["content"][0])
            else:
                repo_facts.apply_vibe_state(event_under_test, vibe_effect(
                    "shell-error", "git diff", DAY_MS, 0, stderr="bash: line 1: git: command not found"
                ))
            self.assertEqual(event_under_test.status, "failure")

        denied = event("git diff", chat="denied-output")
        record = claude_result("denied-output", "denied-output", "/tmp", "2025-01-10T10:00:00Z",
                               "tool use was rejected", True)
        repo_facts.apply_claude_result(denied, record, record["message"]["content"][0])
        self.assertEqual(denied.status, "stopped")
        vibe_denied = event("git diff", tool="Vibe", chat="denied-output")
        repo_facts.apply_vibe_state(vibe_denied, vibe_effect(
            "denied-output", "git diff", DAY_MS, 1, stderr="tool use was rejected", status="failed"
        ))
        self.assertEqual(vibe_denied.status, "stopped")

    def test_apply_vibe_state_windows_paths_mark_failures(self):
        for shell in ("C:/Program Files/Git/bin/bash.exe", r"C:\Program Files\Git\bin\bash.exe"):
            with self.subTest(shell=shell):
                text = f"{shell}: line 1: git: command not found"
                failed = event("git rev-parse --short", tool="Vibe", chat="windows")
                repo_facts.apply_vibe_state(
                    failed, vibe_effect("windows", "git rev-parse --short", DAY_MS, 0, stderr=text)
                )
                self.assertEqual(failed.status, "failure")
                worked = event("git rev-parse --verify HEAD", tool="Vibe", chat="windows")
                self.assertEqual(len(repo_facts.find_recoveries([failed, worked])), 1)

    def test_guard_permission_stops_and_resumed_call_ids(self):
        for decision in ({"decision": "reject", "source": "hook"}, {"decision": "reject", "source": "config"}):
            stopped = event("git rev-parse --short", "unknown", chat="stopped")
            record = claude_result("stopped", "stopped", "/tmp", "2025-01-10T10:00:00Z", "denied", True, decision)
            repo_facts.apply_claude_result(stopped, record, record["message"]["content"][0])
            self.assertEqual(stopped.status, "stopped")
            self.assertEqual(repo_facts.find_recoveries([stopped, event("git rev-parse --verify HEAD", chat="stopped")]), [])
        old_guard = event("git rev-parse --short", "unknown", chat="old")
        record = claude_result("old", "old", "/tmp", "2025-01-10T10:00:00Z", "PreToolUse:Bash hook error: denied", True)
        repo_facts.apply_claude_result(old_guard, record, record["message"]["content"][0])
        self.assertEqual(old_guard.status, "stopped")
        vibe_stopped = event("git rev-parse --short", "unknown", tool="Vibe", chat="vibe-stopped")
        repo_facts.apply_vibe_state(vibe_stopped, vibe_effect("skip", "git rev-parse --short", DAY_MS, None, status="skipped"))
        self.assertEqual(vibe_stopped.status, "stopped")

        repo = self.make_repo()
        records = claude_recovery("claude-copy", repo)
        self.write_claude("claude-copy", records)
        self.write_claude("claude-resumed", records)
        entries = [
            vibe_effect("shared-fail", "git rev-parse --short", DAY_MS, 1, stderr="fatal"),
            vibe_effect("shared-worked", "git rev-parse --verify HEAD", DAY_MS + 1000, 0),
        ]
        make_session(self.home, "vibe-copy", entries=entries, cwd=str(repo))
        make_session(self.home, "vibe-resumed", entries=entries, cwd=str(repo))
        self.vibe_sessions = store_root(self.home)
        stdout, _stderr = self.run_main()
        self.assertNotIn("### git rev-parse", stdout)

    def test_owned_deleted_worktree_other_owner_and_missing_owner(self):
        repo = self.make_repo()
        self.owner.write_bytes(b"\xef\xbb\xbfocto-owner\n")
        resolver = self.resolver()
        self.assertEqual(resolver.owner, "octo-owner")
        deleted = repo.parent / "( local )" / "worktrees" / "Demo" / "gone"
        resolved = resolver.resolve(str(deleted))
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved.name, "Demo")
        other = self.make_repo("PrivateOther", "someone-else")
        self.write_claude("other-chat", [claude_call(
            "other-call", "other-chat", "git status --short", other, "2025-01-10T10:00:00Z"
        )])
        stdout, stderr = self.run_main()
        self.assertIn("Left out: 1 Claude chats and 0 Vibe runs", stderr)
        for private in ("PrivateOther", "someone-else", str(other), "other-chat"):
            self.assertNotIn(private, stdout + stderr)
        with mock.patch.object(repo_facts.setup, "OWNER_FILE", self.root / "missing-owner.txt"):
            with self.assertRaisesRegex(ValueError, "no GitHub account is set"):
                repo_facts.RepoResolver()

    def test_every_repo_requires_two_qualifying_repos(self):
        events = []
        for repo in (REPO, OTHER_REPO):
            for chat in ("a", "b", "c"):
                events.extend(recovery_events(f"{repo.name}-{chat}", repo=repo))
        stdout = repo_facts.render(events, {})
        self.assertIn("## Every repo", stdout)
        self.assertIn("Claude chats: 6; Vibe runs: 0", stdout)
        self.assertNotIn("## Demo\n", stdout)
        self.assertNotIn("## Other\n", stdout)
        boundary = []
        for repo in (REPO, OTHER_REPO):
            for chat in ("a", "b"):
                boundary.extend(recovery_events(f"{repo.name}-{chat}", repo=repo))
        self.assertNotIn("## Every repo", repo_facts.render(boundary, {}))

    def test_loop_counts_window_edit_reset_and_final_line(self):
        claude = [event("git rev-parse --short", "failure", chat="loop")]
        claude += [event(f"git status --short {n}", chat="loop") for n in range(5)]
        claude.append(event("git rev-parse --short", "failure", chat="loop"))
        beyond = [event("git rev-parse --verify HEAD", "failure", chat="beyond")]
        beyond += [event(f"git status --short {n}", chat="beyond") for n in range(6)]
        beyond.append(event("git rev-parse --verify HEAD", "failure", chat="beyond"))
        vibe = [event("gh pr view", "failure", tool="Vibe", chat="vibe"), event("", tool="Vibe", chat="vibe", edit=True),
                event("gh pr view", "failure", tool="Vibe", chat="vibe"),
                event("gh pr view", "failure", tool="Vibe", chat="vibe")]
        events = claude + beyond + vibe
        self.assertEqual(repo_facts.loop_counts(events), {"Claude": 1, "Vibe": 1})
        stdout = repo_facts.render(events, {})
        self.assertEqual(stdout.splitlines()[-1], "Loops: Claude 1; Vibe 1")

    def test_claude_md_is_used_when_agents_md_is_absent(self):
        repo_path = self.make_repo()
        line = "- `git rev-parse --short`: old form fails. Use `git rev-parse --verify HEAD`."
        (repo_path / "CLAUDE.md").write_text(
            "# Synthetic\n\n## Commands that fail here\n" + line + "\n", encoding="utf-8"
        )
        self.git("add", "CLAUDE.md", cwd=repo_path)
        self.git("commit", "-m", "Add synthetic facts", cwd=repo_path,
                 env={"GIT_AUTHOR_DATE": "2025-01-10T00:00:00Z", "GIT_COMMITTER_DATE": "2025-01-10T00:00:00Z"})
        self.git("remote", "set-url", "origin", str(self.root / "Demo-origin.git"), cwd=repo_path)
        self.git("push", cwd=repo_path)
        self.git("remote", "set-url", "origin", "https://github.com/octo-owner/Demo.git", cwd=repo_path)
        repo = self.resolver().resolve(str(repo_path))
        facts = repo_facts.read_facts(repo)
        self.assertEqual(len(facts.facts), 1)
        self.assertIsNotNone(facts.facts[0].added)
        events = [event('cd "/tmp/demo" && git rev-parse --short', created=at(11), repo=repo)]
        self.assertEqual([direction for _fact, direction in repo_facts.contradictions(events, facts)], ["fails worked"])

    def test_read_facts_git_failures_warn(self):
        scenarios = [
            ("agents check", [None], "AGENTS.md", 1),
            ("agents read", ["100644 blob 123\tAGENTS.md", None], "AGENTS.md", 2),
            ("claude check", ["", None], "CLAUDE.md", 2),
            ("claude read", ["", "100644 blob 123\tCLAUDE.md", None], "CLAUDE.md", 3),
        ]
        for name, outputs, file_name, call_count in scenarios:
            with self.subTest(name=name):
                stderr = io.StringIO()
                with (
                    mock.patch.object(repo_facts, "git_repo_output", side_effect=outputs) as output,
                    contextlib.redirect_stderr(stderr),
                ):
                    facts = repo_facts.read_facts(REPO)
                self.assertEqual(facts.facts, [])
                self.assertEqual(output.call_count, call_count)
                self.assertIn(file_name, stderr.getvalue())
                self.assertIn("git failed", stderr.getvalue())

    def test_read_facts_dating_read_failures_warn(self):
        line = "- `git rev-parse --short`: old form fails. Use `git rev-parse --verify HEAD`."
        text = "# Synthetic\n\n## Commands that fail here\n" + line + "\n"
        listing = "100644 blob 123\tAGENTS.md\n"
        log = "new\t2025-01-12T00:00:00Z\nold\t2025-01-10T00:00:00Z\n"

        def completed(stdout="", returncode=0):
            return subprocess.CompletedProcess(["git"], returncode, stdout=stdout, stderr="")

        scenarios = [
            ("current", [
                completed(listing), completed(text), completed(log), completed(returncode=1),
                completed(line + "\n"), completed("# Synthetic\n"),
            ], 4),
            ("parent", [
                completed(listing), completed(text), completed(log), completed(line + "\n"),
                completed(returncode=1), completed(returncode=1),
            ], 6),
        ]
        for name, responses, call_count in scenarios:
            with self.subTest(name=name):
                stderr = io.StringIO()
                with (
                    mock.patch.object(repo_facts.subprocess, "run", side_effect=responses) as run,
                    contextlib.redirect_stderr(stderr),
                ):
                    facts = repo_facts.read_facts(REPO)
                self.assertEqual(len(facts.facts), 1)
                self.assertIsNone(facts.facts[0].added)
                self.assertEqual(run.call_count, call_count)
                self.assertIn("Could not date fact line: " + line, stderr.getvalue())

    def test_fact_lines_that_cannot_be_parsed_or_dated_are_named(self):
        agents = (
            "# Synthetic\n\n## Commands that fail here\n"
            "- `git rev-parse --short`: old form fails. Use `git rev-parse --verify HEAD`.\n"
            "- malformed line\n"
        )
        repo_path = self.make_repo(agents=agents)
        repo = self.resolver().resolve(str(repo_path))
        stderr = io.StringIO()
        with mock.patch.object(repo_facts, "fact_addition", return_value=None), contextlib.redirect_stderr(stderr):
            facts = repo_facts.read_facts(repo)
        self.assertEqual(len(facts.facts), 1)
        self.assertIn("malformed line", stderr.getvalue())
        self.assertIn("Could not date fact line: - `git rev-parse --short`", stderr.getvalue())

    def test_contradictions_invalid_commands_warn(self):
        cases = [
            (
                repo_facts.Fact(
                    line="- `git $FAIL`: old form fails. Use `git rev-parse --verify HEAD`.",
                    fails="git $FAIL", works="git rev-parse --verify HEAD", added=at(10),
                ),
                event("git rev-parse --verify HEAD", "failure", created=at(11)),
                "works failed", "failing command",
            ),
            (
                repo_facts.Fact(
                    line="- `git rev-parse --short`: old form fails. Use `git $WORKS`.",
                    fails="git rev-parse --short", works="git $WORKS", added=at(10),
                ),
                event("git rev-parse --short", created=at(11)),
                "fails worked", "working command",
            ),
        ]
        for fact, event_under_test, direction, warning in cases:
            with self.subTest(direction=direction):
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    found = repo_facts.contradictions([event_under_test], repo_facts.FactFile(True, [fact]))
                self.assertEqual([found_direction for _fact, found_direction in found], [direction])
                self.assertIn(warning, stderr.getvalue())
                self.assertIn(fact.line, stderr.getvalue())

    def test_existing_facts_come_from_origin_main_and_contradictions(self):
        agents = (
            "# Synthetic\n\n## Commands that fail here\n"
            "- `git rev-parse --short`: old form fails. Use `git rev-parse --verify HEAD`.\n"
            "- `gh pr view`: old gh needs json. Use `gh pr view --json number`.\n"
            "- malformed line\n"
        )
        repo_path = self.make_repo(agents=agents, commit_date="2025-01-10T00:00:00Z")
        (repo_path / "AGENTS.md").write_text("# Dirty working tree\n", encoding="utf-8")
        resolver = self.resolver()
        repo = resolver.resolve(str(repo_path))
        facts = repo_facts.read_facts(repo)
        self.assertTrue(facts.heading)
        self.assertEqual(len(facts.facts), 2)
        events = [
            event("git rev-parse --short", created=at(9), repo=repo),
            event('cd "/tmp/demo" && git rev-parse --short', created=at(11), repo=repo),
            event("git -C /tmp/demo rev-parse --verify HEAD", "failure", created=at(11), repo=repo),
        ]
        found = repo_facts.contradictions(events, facts)
        self.assertEqual({direction for _fact, direction in found}, {"fails worked", "works failed"})
        stdout = repo_facts.render(events, {repo.key: facts})
        self.assertIn("Existing facts: 2 lines", stdout)
        self.assertIn("Fact contradicted (fails worked)", stdout)
        self.assertIn("Fact contradicted (works failed)", stdout)


if __name__ == "__main__":
    unittest.main()
