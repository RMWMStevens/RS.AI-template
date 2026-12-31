"""Tests for hooks/sync-rules.py: the project link, the chat-end hook check, the rule copies and the
Vibe AGENTS.md.

Each test runs a copy of sync-rules.py the way Claude Code starts it: a new process with the
SessionStart input on stdin. The copy sits in a throwaway RS.AI with a stub me-sync.py and a
throwaway home folder, so no test touches this PC's rules or starts a git sync.
"""

import own_home  # noqa: F401  (first: the empty home of this run)

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from git_fixture import load  # noqa: E402

HOOKS = Path(__file__).resolve().parent.parent
STUB_ME_SYNC = 'def report_and_start():\n    print("me-sync started")\n'


class ProjectLinkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-sync-rules-test-")).resolve()  # sync-rules.py prints resolved paths
        self.rs = self.tmp / "rs"
        (self.rs / "hooks").mkdir(parents=True)
        shutil.copy2(HOOKS / "sync-rules.py", self.rs / "hooks" / "sync-rules.py")
        (self.rs / "hooks" / "me-sync.py").write_text(STUB_ME_SYNC, encoding="utf-8")
        (self.rs / "me").mkdir()
        (self.rs / "me" / "about.md").write_text("# About me\n", encoding="utf-8")
        for rel in ("rules/core.md", "context/conventions.md"):
            (self.rs / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.rs / rel).write_text("# Rules\n", encoding="utf-8")
        self.home = self.tmp / "home"
        # setup.py makes the rs-ai folder and adds the chat-end hook.
        (self.home / ".claude" / "rules" / "rs-ai").mkdir(parents=True)
        self.settings = self.home / ".claude" / "settings.json"
        self.settings.write_text(json.dumps({"hooks": {"SessionEnd": [{"hooks": [
            {"type": "command", "command": f'python -I "{self.rs.as_posix()}/hooks/me-sync.py" start'}]}]}}),
            encoding="utf-8")
        # The stamp of a setup run over this throwaway RS.AI, which has no setup files.
        (self.home / ".rs-ai").mkdir()
        (self.home / ".rs-ai" / "setup-stamp").write_text(hashlib.sha256().hexdigest() + "\n", encoding="utf-8")
        self.work = self.tmp / "work"
        self.project("example-site", "# Example\n\nLokale map: `example.site`\n\nKorte notitie.\n")
        # The first run copies the rules and says so; the runs in the tests then have nothing to copy.
        self.start(b"", "--copy-only")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def project(self, folder: str, readme: str) -> None:
        path = self.rs / "projects" / folder / "README.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(readme, encoding="utf-8")

    def start(self, stdin: bytes, *args: str, config: Path = None, **stage) -> str:
        env = dict(os.environ, USERPROFILE=str(self.home), HOME=str(self.home))
        env.pop("CLAUDE_CONFIG_DIR", None)
        env.pop("VIBE_HOME", None)
        env.pop("RS_STAGE_ITEM", None)  # these tests may run in a stage chat of the autopilot
        env.update(stage)
        if config:
            env["CLAUDE_CONFIG_DIR"] = str(config)
        result = subprocess.run([sys.executable, "-I", str(self.rs / "hooks" / "sync-rules.py"), *args],
                                input=stdin, capture_output=True, env=env, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        return result.stdout.decode("utf-8")

    def start_in(self, folder: Path, *args: str) -> str:
        payload = {"session_id": "test", "hook_event_name": "SessionStart", "source": "startup",
                   "cwd": str(folder)}
        return self.start(json.dumps(payload).encode("utf-8"), *args)

    def link_lines(self, output: str) -> list:
        return [line for line in output.splitlines() if line.startswith("This chat runs in")]

    def test_folder_with_a_link_gets_a_pointer_to_its_notes(self):
        lines = self.link_lines(self.start_in(self.work / "example.site"))
        self.assertEqual(len(lines), 1)
        self.assertIn(f"`{(self.rs / 'projects' / 'example-site').as_posix()}/`", lines[0])
        self.assertIn(f"`{self.rs.as_posix()}/projects/README.md`", lines[0])

    def test_a_subagent_gets_no_pointer(self):
        payload = {"session_id": "test", "hook_event_name": "SessionStart", "source": "compact", "agent_id": "a1",
                   "agent_type": "general-purpose", "cwd": str(self.work / "example.site")}
        self.assertEqual(self.link_lines(self.start(json.dumps(payload).encode("utf-8"))), [])

    def test_subfolder_of_a_linked_folder_gets_the_pointer(self):
        self.assertEqual(len(self.link_lines(self.start_in(self.work / "example.site" / "src"))), 1)

    def test_worktree_of_a_linked_folder_gets_the_pointer(self):
        lines = self.link_lines(self.start_in(self.work / "example.site.worktrees" / "some-branch"))
        self.assertEqual(len(lines), 1)
        self.assertIn("projects/example-site/", lines[0])

    def test_worktree_in_the_local_folder_gets_the_pointer(self):
        lines = self.link_lines(self.start_in(self.work / "( local )" / "worktrees" / "example.site" / "some-branch"))
        self.assertEqual(len(lines), 1)
        self.assertIn("projects/example-site/", lines[0])

    def test_folder_name_matches_in_any_case(self):
        self.assertEqual(len(self.link_lines(self.start_in(self.work / "Example.SITE"))), 1)

    def test_folder_without_a_link_gets_nothing(self):
        output = self.start_in(self.work / "OtherApp")
        self.assertEqual(self.link_lines(output), [])
        self.assertEqual(output.strip(), "me-sync started")

    def test_second_name_on_a_link_line_matches(self):
        self.project("server", "# Server\n\nLokale map: `Server`, `server-scripts`\n")
        lines = self.link_lines(self.start_in(self.work / "server-scripts"))
        self.assertEqual(len(lines), 1)
        self.assertIn("projects/server/", lines[0])

    def test_a_folder_before_and_after_the_rename_gets_the_same_pointer(self):
        self.project("claude-improvement", "# RS\n\nLokale map: `RS.Old`, `RS.AI`\n")
        for folder in ("RS.Old", "RS.AI", "RS.AI.worktrees"):
            with self.subTest(folder=folder):
                lines = self.link_lines(self.start_in(self.work / folder / "hooks"))
                self.assertEqual(len(lines), 1, folder)
                self.assertIn("projects/claude-improvement/", lines[0])

    def test_project_in_a_subfolder_of_projects_is_found(self):
        self.project("sites/shop", "# Shop\n\nLokale map: `shop`\n")
        lines = self.link_lines(self.start_in(self.work / "shop"))
        self.assertEqual(len(lines), 1)
        self.assertIn("projects/sites/shop/", lines[0])

    def test_a_work_note_folder_is_not_read(self):
        self.project("shop/20261201-new-page", "# New page\n\nLokale map: `shop`\n")
        self.assertEqual(self.link_lines(self.start_in(self.work / "shop")), [])

    def test_a_work_folder_is_not_read(self):
        self.project("shop/work/copy", "# Copy\n\nLokale map: `shop`\n")
        self.project("store/Work/copy", "# Copy\n\nLokale map: `store`\n")
        self.assertEqual(self.link_lines(self.start_in(self.work / "shop")), [])
        self.assertEqual(self.link_lines(self.start_in(self.work / "store")), [])

    def test_a_project_folder_that_starts_with_work_is_still_read(self):
        self.project("workshop", "# Workshop\n\nLokale map: `workshop`\n")
        lines = self.link_lines(self.start_in(self.work / "workshop"))
        self.assertEqual(len(lines), 1)
        self.assertIn("projects/workshop/", lines[0])

    def test_two_projects_that_name_one_folder_both_get_a_line(self):
        self.project("other", "# Other\n\nLokale map: `example.site`\n")
        lines = self.link_lines(self.start_in(self.work / "example.site"))
        self.assertEqual(len(lines), 2)
        self.assertIn("projects/example-site/", lines[0])
        self.assertIn("projects/other/", lines[1])

    def test_link_must_start_the_line(self):
        self.project("other-app", "# OtherApp\n\nZie de regel Lokale map: `OtherApp` hierboven.\n")
        self.assertEqual(self.link_lines(self.start_in(self.work / "OtherApp")), [])

    def test_empty_input_prints_nothing_and_still_starts_the_sync(self):
        self.assertEqual(self.start(b"").strip(), "me-sync started")

    def test_input_without_cwd_says_so_and_still_starts_the_sync(self):
        for stdin in (b"not json", b'{"session_id": "test"}', b"[1, 2]"):
            with self.subTest(stdin=stdin):
                lines = self.start(stdin).splitlines()
                self.assertEqual(len(lines), 2, lines)
                self.assertIn("could not check whether this chat's folder is linked", lines[0])
                self.assertIn("Fix:", lines[0])
                self.assertEqual(lines[1], "me-sync started")

    def test_copy_only_prints_no_link_and_starts_no_sync(self):
        output = self.start_in(self.work / "example.site", "--copy-only")
        self.assertEqual(self.link_lines(output), [])
        self.assertNotIn("me-sync started", output)

    def test_pc_without_the_rules_folder_gets_no_pointer(self):
        shutil.rmtree(self.home / ".claude" / "rules" / "rs-ai")
        self.start(b"", "--copy-only")  # writes the longer rs-ai-source.md
        output = self.start_in(self.work / "example.site")
        self.assertEqual(self.link_lines(output), [])
        self.assertEqual(output.strip(), "me-sync started")

    def test_chat_end_hook_in_the_exec_form_counts(self):
        hook = {"type": "command", "command": "python", "args": ["-I", f"{self.rs.as_posix()}/hooks/me-sync.py", "start"]}
        self.settings.write_text(json.dumps({"hooks": {"SessionEnd": [{"hooks": [hook]}]}}), encoding="utf-8")
        self.assertEqual(self.start(b"").strip(), "me-sync started")

    def test_missing_chat_end_hook_says_how_to_fix_it(self):
        for settings in ('{"hooks": {}}', "{}", None):
            with self.subTest(settings=settings):
                if settings is None:
                    self.settings.unlink()
                else:
                    self.settings.write_text(settings, encoding="utf-8")
                lines = self.start(b"").splitlines()
                self.assertEqual(len(lines), 2, lines)
                self.assertIn("has no SessionEnd hook", lines[0])
                self.assertIn("setup.py", lines[0])
                self.assertEqual(lines[1], "me-sync started")

    def test_settings_that_are_not_valid_say_so_and_still_start_the_sync(self):
        for settings in ("{not json", "[]", '{"hooks": null}', '{"hooks": {"SessionEnd": [1]}}'):
            with self.subTest(settings=settings):
                self.settings.write_text(settings, encoding="utf-8")
                lines = self.start(b"").splitlines()
                self.assertEqual(len(lines), 2, lines)
                self.assertIn("could not check", lines[0])
                self.assertIn("valid Claude Code settings file", lines[0])
                self.assertEqual(lines[1], "me-sync started")

    def setup_lines(self) -> list:
        return [line for line in self.start(b"").splitlines() if "setup files changed" in line]

    def test_changed_setup_files_are_said_until_the_stamp_matches(self):
        self.assertEqual(self.setup_lines(), [])
        (self.rs / "settings").mkdir()
        (self.rs / "settings" / "settings.template.json").write_text("{}\n", encoding="utf-8")
        for _ in range(2):  # it comes back until setup ran
            lines = self.setup_lines()
            self.assertEqual(len(lines), 1, lines)
            self.assertIn(f"`python \"{self.rs.as_posix()}/setup.py\"` now, without asking", lines[0])
        sync_rules = load("sync_rules_under_test", self.rs / "hooks" / "sync-rules.py")
        with mock.patch.object(sync_rules, "SETUP_STAMP", self.home / ".rs-ai" / "setup-stamp"):
            self.assertTrue(sync_rules.setup_needed())
            sync_rules.mark_setup_done()
            self.assertFalse(sync_rules.setup_needed())
        self.assertEqual(self.setup_lines(), [])
        (self.rs / "addons" / "extra").mkdir(parents=True)
        (self.rs / "addons" / "extra" / "setup.py").write_text("print()\n", encoding="utf-8")
        self.assertEqual(len(self.setup_lines()), 1)

    def test_with_the_fresh_code_hook_the_chat_start_says_nothing_of_setup(self):
        (self.home / ".rs-ai" / "setup-stamp").unlink()
        self.assertEqual(len(self.setup_lines()), 1)
        settings = json.loads(self.settings.read_text(encoding="utf-8"))
        settings["hooks"]["UserPromptSubmit"] = [{"hooks": [
            {"type": "command", "command": "python", "args": ["-I", f"{self.rs.as_posix()}/hooks/fresh-code.py"]}]}]
        self.settings.write_text(json.dumps(settings), encoding="utf-8")
        self.assertEqual(self.setup_lines(), [])

    def assert_no_stamp_written(self, *named: str) -> None:
        stamp = self.home / ".rs-ai" / "setup-stamp"
        stamp.write_text("kept\n", encoding="utf-8")
        sync_rules = load("sync_rules_under_test", self.rs / "hooks" / "sync-rules.py")
        with mock.patch.object(sync_rules, "SETUP_STAMP", stamp), self.assertRaises(RuntimeError) as raised:
            sync_rules.mark_setup_done()
        for text in (self.rs.as_posix(), *named):
            self.assertIn(text, str(raised.exception))
        self.assertEqual(stamp.read_text(encoding="utf-8"), "kept\n")

    def test_no_stamp_is_written_without_a_setup_file(self):
        self.assert_no_stamp_written("no setup file found")

    def test_no_stamp_is_written_from_a_worktree(self):
        (self.rs / "settings").mkdir()
        (self.rs / "settings" / "settings.template.json").write_text("{}\n", encoding="utf-8")
        (self.rs / ".git").write_text("gitdir: /elsewhere/.git/worktrees/x\n", encoding="utf-8")
        self.assert_no_stamp_written("is a git worktree")

    def test_without_the_rules_folder_the_line_names_setup(self):
        (self.home / ".rs-ai" / "setup-stamp").unlink()
        shutil.rmtree(self.home / ".claude" / "rules" / "rs-ai")
        lines = self.setup_lines()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("/setup.py\"` now", lines[0])
        self.assertNotIn("setup files changed", self.start(b"", RS_STAGE_ITEM="item"))

    def test_copy_only_does_not_check_the_chat_end_hook(self):
        self.settings.unlink()
        self.assertEqual(self.start(b"", "--copy-only").strip(), "")

    def source_note(self) -> str:
        return (self.home / ".claude" / "rules" / "rs-me" / "rs-ai-source.md").read_text(encoding="utf-8")

    def test_source_note_is_short_with_the_full_setup_and_full_without_the_rules_folder(self):
        short = self.source_note()
        shutil.rmtree(self.home / ".claude" / "rules" / "rs-ai")
        self.start(b"", "--copy-only")
        full = self.source_note()
        for note in (short, full):
            self.assertIn("into RS.AI's `me/`", note)
            self.assertIn("Never put work data there (employers, clients, colleagues", note)
        self.assertIn(self.rs.as_posix(), full)
        self.assertIn("never here", full)
        self.assertNotIn("never here", short)  # rules/core.md says it
        self.assertGreater(len(full) - len(short), 450)


class VibeFilesTests(unittest.TestCase):
    """~/.vibe/AGENTS.md: the always-on files, then the rules with a `paths:` filter."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-sync-vibe-test-"))
        self.rs = self.tmp / "rs"
        (self.rs / "hooks").mkdir(parents=True)
        shutil.copy2(HOOKS / "sync-rules.py", self.rs / "hooks" / "sync-rules.py")
        shutil.copy2(HOOKS / "me-sync.py", self.rs / "hooks" / "me-sync.py")  # --copy-only still loads it, to move the old file names
        self.home = self.tmp / "home"
        (self.home / ".claude" / "rules" / "rs-ai").mkdir(parents=True)
        self.vibe = self.home / ".vibe"
        self.vibe.mkdir()
        self.write("me/about.md", "# About me\n\nI am a test.\n")
        self.write("rules/core.md", "# Core\n\nSimplest route.\n")
        self.write("context/conventions.md", "# Conventions\n\nName files by date.\n")
        self.write("guardrails/writing-style.md", "# Writing style\n\nPlain words.\n")
        self.write("rules/scripts.md", '---\npaths:\n  - "**/*.py"\n  - "**/*.sh"\n---\n\n# Scripts\n\nUse Python.\n')
        self.write("guardrails/security.md", '---\npaths:\n  - "**/*.cs"\n---\n\n# Security\n\nNo secret in code.\n')
        self.sync()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def write(self, rel: str, text: str) -> None:
        path = self.rs / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def run_sync(self, *args: str):
        env = dict(os.environ, USERPROFILE=str(self.home), HOME=str(self.home))
        env.pop("CLAUDE_CONFIG_DIR", None)
        env.pop("VIBE_HOME", None)
        return subprocess.run([sys.executable, "-I", str(self.rs / "hooks" / "sync-rules.py"), "--copy-only", *args],
                              capture_output=True, env=env, timeout=30, text=True, encoding="utf-8")

    def sync(self) -> str:
        result = self.run_sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def agents(self) -> str:
        return (self.vibe / "AGENTS.md").read_text(encoding="utf-8")

    def test_agents_md_holds_the_always_on_files_then_the_path_rules_with_their_patterns(self):
        text = self.agents()
        for line in ("I am a test.", "Simplest route.", "Name files by date.", "Plain words."):
            self.assertIn(line, text)
        self.assertIn("Generated by RS.AI hooks/sync-rules.py", text.splitlines()[0])
        self.assertNotIn("paths:", text)
        self.assertNotIn("rs-ai-source", text)
        self.assertEqual(text.splitlines()[2], "When a repo's `AGENTS.md` imports files with `@{path}`, read those files "
                                               "first, unless their text is already in the prompt.")  # Vibe follows no import
        self.assertIn("# Scripts\n\nApplies when you create or edit a file that matches: `**/*.py`, `**/*.sh`.\n\n"
                      "Use Python.", text)
        self.assertIn("# Security\n\nApplies when you create or edit a file that matches: `**/*.cs`.\n", text)
        self.assertLess(text.index("Plain words."), text.index("# Scripts"))  # always-on files come first

    def test_the_sync_writes_only_agents_md(self):
        self.assertEqual([p.name for p in self.vibe.iterdir()], ["AGENTS.md"])

    def test_a_second_run_changes_nothing_and_says_nothing(self):
        before = {p: p.read_bytes() for p in self.vibe.rglob("*") if p.is_file()}
        self.assertEqual(self.sync(), "")
        self.assertEqual({p: p.read_bytes() for p in self.vibe.rglob("*") if p.is_file()}, before)

    def test_a_changed_rule_is_written_again_and_named(self):
        self.write("rules/core.md", "# Core\n\nNew line.\n")
        output = self.sync()
        self.assertIn("Vibe files updated", output)
        self.assertIn("AGENTS.md", output)
        self.assertIn("New line.", self.agents())

    def test_a_removed_rule_leaves_agents_md(self):
        (self.rs / "guardrails" / "security.md").unlink()
        (self.rs / "guardrails" / "writing-style.md").unlink()
        self.assertIn("AGENTS.md", self.sync())
        self.assertNotIn("No secret in code.", self.agents())
        self.assertNotIn("Plain words.", self.agents())

    def test_a_rule_that_loses_its_filter_moves_up_to_the_always_on_part(self):
        self.write("guardrails/security.md", "# Security\n\nNo secret in code.\n")
        self.sync()
        text = self.agents()
        self.assertIn("No secret in code.", text)
        self.assertNotIn("Applies when you create or edit a file that matches: `**/*.cs`", text)

    def test_an_agents_file_of_your_own_is_never_overwritten(self):
        (self.vibe / "AGENTS.md").write_text("my own text\n", encoding="utf-8")
        result = self.run_sync()
        self.assertEqual(result.returncode, 2)  # setup.py stops on this only with --vibe
        self.assertIn("is not generated by RS.AI", result.stderr)
        self.assertIn("--vibe", result.stderr)
        self.assertEqual(self.agents(), "my own text\n")

    def test_a_chat_start_prints_the_problem_and_exits_zero(self):
        (self.vibe / "AGENTS.md").write_text("my own text\n", encoding="utf-8")
        (self.rs / "hooks" / "me-sync.py").write_text(STUB_ME_SYNC, encoding="utf-8")
        env = dict(os.environ, USERPROFILE=str(self.home), HOME=str(self.home))
        for name in ("VIBE_HOME", "CLAUDE_CONFIG_DIR"):
            env.pop(name, None)
        result = subprocess.run([sys.executable, "-I", str(self.rs / "hooks" / "sync-rules.py")], input=b"",
                                capture_output=True, env=env, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("is not generated by RS.AI", result.stdout.decode("utf-8"))

    def test_without_a_vibe_folder_nothing_is_made(self):
        shutil.rmtree(self.vibe)
        self.assertEqual(self.sync(), "")
        self.assertFalse(self.vibe.exists())

    def test_a_pc_without_the_full_setup_gets_no_vibe_files(self):
        shutil.rmtree(self.vibe)
        self.vibe.mkdir()
        shutil.rmtree(self.home / ".claude" / "rules" / "rs-ai")
        self.sync()
        self.assertEqual(list(self.vibe.iterdir()), [])
        self.assertFalse((self.home / ".claude" / "rules" / "rs-ai").exists())  # only setup.py makes it

    def test_a_windows_file_is_synced_on_windows_only(self):
        self.write("me/folders-windows.md", "# Folders\n\nPastes go here.\n")
        self.write("rules/paths-windows.md", "# Paths\n\nForward slashes.\n")
        script = self.rs / "hooks" / "sync-rules.py"
        source = script.read_text(encoding="utf-8")
        line = 'WINDOWS = os.name == "nt"\n'
        self.assertIn(line, source)
        copies = (self.home / ".claude" / "rules" / "rs-me" / "folders-windows.md",
                  self.home / ".claude" / "rules" / "rs-ai" / "paths-windows.md")
        for windows in (True, False):  # the second sync also removes the copies of the first
            script.write_text(source.replace(line, f"WINDOWS = {windows}\n"), encoding="utf-8")
            self.sync()
            self.assertEqual([copy.is_file() for copy in copies], [windows, windows])
            for text in ("Pastes go here.", "Forward slashes."):
                self.assertEqual(text in self.agents(), windows, text)

    def test_paths_without_a_pattern_stops_the_vibe_sync_loudly(self):
        self.write("rules/charts.md", "---\npaths:\n---\n\n# Charts\n")
        result = self.run_sync()
        self.assertEqual(result.returncode, 2)
        self.assertIn("charts.md has `paths:` but no pattern", result.stderr)
        self.assertIn("Fix:", result.stderr)
        # The Claude copies were written in the same run, before the Vibe step failed.
        self.assertTrue((self.home / ".claude" / "rules" / "rs-ai" / "charts.md").is_file())


class WorktreeGuardTests(unittest.TestCase):
    """sync-rules.py refuses to run from a git worktree, with no opt-out flag."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rs-sync-guard-test-"))
        self.rs = self.tmp / "rs"
        (self.rs / "hooks").mkdir(parents=True)
        shutil.copy2(HOOKS / "sync-rules.py", self.rs / "hooks" / "sync-rules.py")
        (self.rs / "hooks" / "me-sync.py").write_text(STUB_ME_SYNC, encoding="utf-8")
        (self.rs / "me").mkdir()
        (self.rs / "me" / "about.md").write_text("# About me\n", encoding="utf-8")
        self.home = self.tmp / "home"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def start(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ, USERPROFILE=str(self.home), HOME=str(self.home))
        env.pop("CLAUDE_CONFIG_DIR", None)
        env.pop("VIBE_HOME", None)
        return subprocess.run([sys.executable, "-I", str(self.rs / "hooks" / "sync-rules.py"), *args],
                              input=b"", capture_output=True, env=env, timeout=30)

    def test_refuses_a_worktree_with_the_fix_in_the_message(self):
        (self.rs / ".git").write_text("gitdir: /elsewhere/.git/worktrees/x\n", encoding="utf-8")
        result = self.start("--copy-only")
        self.assertEqual(result.returncode, 1)
        self.assertIn("worktree", result.stderr.decode())

    def test_main_checkout_runs(self):
        (self.rs / ".git").mkdir()
        result = self.start("--copy-only")
        self.assertEqual(result.returncode, 0, result.stderr.decode())


if __name__ == "__main__":
    unittest.main()
