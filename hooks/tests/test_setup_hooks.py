"""Tests for how setup.py merges the RS.AI hooks into settings.json, and how it quiets the terminal's bell.

The merge tests use plain dicts, so nothing touches this PC's ~/.claude or checkout.
"""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
spec = importlib.util.spec_from_file_location("rs_setup", ROOT / "setup.py")
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)


def shell_form(template):
    """The template as it was before the exec form: each Python hook's script and arguments inside `command`."""
    old = json.loads(json.dumps(template))
    for groups in old["hooks"].values():
        for group in groups:
            for hook in group["hooks"]:
                if "args" in hook:
                    flag, script, *rest = hook.pop("args")
                    hook["command"] = " ".join(["python", flag, f'"{script}"', *rest])
    return old


def all_hooks(settings):
    return [hook for groups in settings["hooks"].values() for group in groups for hook in group["hooks"]]


class HookMergeTests(unittest.TestCase):
    def setUp(self):
        self.template = setup.load_template()

    def test_template_syncs_at_chat_end(self):
        hooks = [(hook["command"], hook["args"]) for group in self.template["hooks"]["SessionEnd"]
                 for hook in group["hooks"]]

        self.assertEqual(hooks, [("python", ["-I", f"{setup.RS_POSIX}/hooks/me-sync.py", "start"])])

    def test_every_python_hook_starts_without_a_shell(self):
        for hook in all_hooks(self.template):
            with self.subTest(hook=setup.hook_line(hook)):
                if ".sh" in setup.hook_line(hook):  # bash scripts that start no other process stay in the shell form
                    self.assertNotIn("args", hook)
                else:
                    self.assertEqual((hook["command"], hook["args"][0]), ("python", "-I"))
                    self.assertTrue(hook["args"][1].startswith(f"{setup.RS_POSIX}/hooks/"), hook["args"])

    def test_hooks_of_the_shell_form_become_one_copy_each_in_the_exec_form(self):
        once = setup.merge(shell_form(self.template), self.template)
        twice = setup.merge(once, self.template)

        self.assertEqual(once["hooks"], self.template["hooks"])
        self.assertEqual(twice["hooks"], self.template["hooks"])

    def test_another_setups_exec_form_hook_stays(self):
        own = {"hooks": [{"type": "command", "command": "python", "args": ["-I", "C:/Work/compact.py"]}]}

        merged = setup.merge({"hooks": {"Stop": [own]}}, self.template)

        self.assertIn(own, merged["hooks"]["Stop"])

    def test_second_run_keeps_one_chat_end_sync(self):
        once = setup.merge({}, self.template)

        twice = setup.merge(once, self.template)

        self.assertEqual(twice["hooks"]["SessionEnd"], self.template["hooks"]["SessionEnd"])

    def test_run_after_a_move_replaces_the_chat_end_sync(self):
        moved = json.loads(json.dumps(self.template).replace(setup.RS_POSIX, "C:/Old/setup"))

        merged = setup.merge(setup.merge({}, moved), self.template)

        self.assertEqual(merged["hooks"]["SessionEnd"], self.template["hooks"]["SessionEnd"])

    def test_run_after_a_move_replaces_the_rs_status_line(self):
        moved = json.loads(json.dumps(self.template).replace(setup.RS_POSIX, "C:/Old/setup"))

        merged = setup.merge(setup.merge({}, moved), self.template)

        self.assertEqual(merged["statusLine"], self.template["statusLine"])

    def test_an_own_status_line_stays(self):
        own = {"type": "command", "command": "ccstatusline"}

        merged = setup.merge({"statusLine": own}, self.template)

        self.assertEqual(merged["statusLine"], own)

    def test_an_own_status_line_with_the_same_file_name_stays(self):
        own = {"type": "command", "command": 'python "C:/Work/tools/scripts/statusline.py"'}

        merged = setup.merge({"statusLine": own}, self.template)

        self.assertEqual(merged["statusLine"], own)

    def test_rs_status_line_goes_when_the_template_has_none(self):
        template = {k: v for k, v in self.template.items() if k != "statusLine"}

        merged = setup.merge(setup.merge({}, self.template), template)

        self.assertNotIn("statusLine", merged)

    def test_second_run_keeps_one_fork_size_check(self):
        twice = setup.merge(setup.merge({}, self.template), self.template)

        fork_checks = [hook for group in twice["hooks"]["PreToolUse"] for hook in group["hooks"]
                       if "/hooks/check-fork-size.py" in setup.hook_line(hook)]
        self.assertEqual(len(fork_checks), 1)

    def test_group_of_a_removed_rs_hook_is_dropped(self):
        removed = {"matcher": "Agent", "hooks": [
            {"type": "command", "command": f'python -I "{setup.RS_POSIX}/hooks/removed-hook.py"'}]}

        merged = setup.merge({"hooks": {"PreToolUse": [removed]}}, self.template)

        self.assertNotIn(removed, merged["hooks"]["PreToolUse"])

    def test_group_of_a_removed_rs_hook_goes_with_an_event_the_template_dropped(self):
        removed = {"hooks": [{"type": "command", "command": f'python -I "{setup.RS_POSIX}/hooks/gone.py"'}]}
        own = {"hooks": [{"type": "command", "command": 'python "C:/Work/compact.py"'}]}

        merged = setup.merge({"hooks": {"SubagentStop": [removed], "TaskCompleted": [removed, own]}}, self.template)

        self.assertNotIn("SubagentStop", merged["hooks"])
        self.assertEqual(merged["hooks"]["TaskCompleted"], [own])

    def test_template_wires_the_compaction_hooks_once_each(self):
        twice = setup.merge(setup.merge({}, self.template), self.template)

        def wired(event):
            return [(group.get("matcher"), hook["args"][-1]) for group in twice["hooks"][event]
                    for hook in group["hooks"] if "/hooks/compaction.py" in setup.hook_line(hook)]
        self.assertEqual(wired("PreCompact"), [(None, "summary")])
        self.assertEqual(wired("SessionStart"), [("compact", "reorient")])
        self.assertEqual(wired("PostToolUse"), [("*", "size")])

    def test_template_rings_the_bell_on_stop_notification_and_questions(self):
        def bells(settings, event):
            return [(group.get("matcher"), hook["command"]) for group in settings["hooks"][event]
                    for hook in group["hooks"] if "/hooks/bell.sh" in hook["command"]]
        command = f'. "{setup.RS_POSIX}/hooks/bell.sh"'
        notification = "permission_prompt|elicitation_dialog|elicitation_url_dialog|agent_needs_input"

        twice = setup.merge(setup.merge({}, self.template), self.template)

        self.assertEqual(bells(twice, "Stop"), [(None, command)])
        self.assertEqual(bells(twice, "Notification"), [(notification, command)])
        self.assertEqual(bells(twice, "PreToolUse"), [("AskUserQuestion", command)])
        self.assertEqual(twice["preferredNotifChannel"], "notifications_disabled")

    def test_run_after_a_move_replaces_the_bell_hooks(self):
        moved = json.loads(json.dumps(self.template).replace(setup.RS_POSIX, "C:/Old/setup"))

        merged = setup.merge(setup.merge({}, moved), self.template)

        for event in ("Stop", "Notification"):
            self.assertEqual(merged["hooks"][event], self.template["hooks"][event])
        self.assertNotIn("C:/Old/setup", json.dumps(merged))

    def test_the_old_terminal_bell_channel_moves_and_a_value_set_by_hand_stays(self):
        old = {"preferredNotifChannel": "terminal_bell"}
        own = {"preferredNotifChannel": "iterm2"}

        self.assertEqual(setup.merge(old, self.template)["preferredNotifChannel"], "notifications_disabled")
        self.assertEqual(setup.merge(own, self.template)["preferredNotifChannel"], "iterm2")
        self.assertEqual(old["preferredNotifChannel"], "terminal_bell")

    def test_the_old_idle_compaction_value_goes_and_a_value_set_by_hand_stays(self):
        old = {"env": {"CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS": "350000", "OTHER": "1"}}
        own = {"env": {"CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS": "250000"}}

        self.assertNotIn("CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS", setup.merge(old, self.template)["env"])
        self.assertEqual(setup.merge(old, self.template)["env"]["OTHER"], "1")
        self.assertEqual(setup.merge(own, self.template)["env"]["CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS"], "250000")
        self.assertEqual(old["env"]["CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS"], "350000")

    def test_hook_of_another_setup_with_a_similar_name_stays(self):
        other = {"hooks": [{"type": "command", "command": 'python "C:/Work/.claude/hooks/time-sync.py"'}]}

        merged = setup.merge({"hooks": {"SessionStart": [other]}}, self.template)

        self.assertIn(other, merged["hooks"]["SessionStart"])

    def test_only_the_rs_hook_leaves_a_group_that_holds_your_own_hook_too(self):
        own = {"type": "command", "command": 'python "C:/Work/guard.py"'}
        old = {"type": "command", "command": "python", "args": ["-I", "C:/Old/setup/hooks/check-write-edit.py"]}
        here = {"type": "command", "command": f'python -I "{setup.RS_POSIX}/hooks/check-fork-size.py"'}

        merged = setup.merge({"hooks": {"PreToolUse": [{"matcher": "Write", "hooks": [old, own, here]}],
                                        "Elsewhere": [{"hooks": [own, old]}]}}, self.template)

        self.assertEqual(merged["hooks"]["PreToolUse"],
                         [{"matcher": "Write", "hooks": [own]}, *self.template["hooks"]["PreToolUse"]])
        self.assertEqual(merged["hooks"]["Elsewhere"], [{"hooks": [own]}])

    def test_a_hook_of_an_rs_name_in_another_folder_stays_while_its_file_is_there(self):
        with tempfile.TemporaryDirectory(prefix="rs merge test ") as folder:  # spaces, as a path may have
            script = Path(folder) / "hooks" / "check-write-edit.py"
            script.parent.mkdir()
            script.write_text("", encoding="utf-8")
            others = [{"type": "command", "command": "python", "args": ["-I", script.as_posix(), "shell"]},
                      {"type": "command", "command": f'python -I "{script.as_posix()}"'},
                      {"type": "command", "command": 'python "$CLAUDE_PROJECT_DIR/hooks/me-sync.py"'},
                      {"type": "command", "command": "python ~/.claude/hooks/sync-rules.py"},
                      {"type": "command", "command": "python .claude/hooks/compaction.py"}]

            merged = setup.merge({"hooks": {"Elsewhere": [{"hooks": others}]}}, self.template)

        self.assertEqual(merged["hooks"]["Elsewhere"], [{"hooks": others}])

    def test_the_old_source_control_line_is_replaced_and_your_own_lines_stay(self):
        if "autoMode" not in self.template and not (setup.RS / "scripts" / "template").is_dir():
            self.skipTest("the public template turns no auto mode on")
        new = next(line for line in self.template["autoMode"]["environment"] if line.startswith("**Source control**"))
        old = {"autoMode": {"environment": ["mine", setup.OLD_SOURCE_CONTROL, "also mine"]}}
        both = {"autoMode": {"environment": [setup.OLD_SOURCE_CONTROL, new]}}

        merged = setup.merge(old, self.template)

        self.assertIn("or that Claude merges where the user's own rules allow it", new)
        self.assertEqual(merged["autoMode"]["environment"], ["mine", new, "also mine"])
        self.assertEqual(setup.merge(both, self.template)["autoMode"]["environment"], [new])
        self.assertIn(setup.OLD_SOURCE_CONTROL, old["autoMode"]["environment"])

    def test_a_missing_nested_setting_is_added_and_an_own_value_stays(self):
        template = {"modelSettings": {"some-model": {"effortLevel": "xhigh", "autoCompactWindow": 1000000}}}
        current = {"modelSettings": {"some-model": {"effortLevel": "high"}}}

        merged = setup.merge(current, template)

        self.assertEqual(merged["modelSettings"]["some-model"],
                         {"effortLevel": "high", "autoCompactWindow": 1000000})

    def test_old_template_compact_windows_are_dropped_and_a_value_set_by_hand_stays(self):
        old = {"modelSettings": {"claude-opus-5-5": {"effortLevel": "high", "autoCompactWindow": 1000000}}}
        own = {"modelSettings": {"claude-opus-5-5": {"effortLevel": "high", "autoCompactWindow": 500000}}}

        merged_old = setup.merge(old, self.template)
        merged_own = setup.merge(own, self.template)

        self.assertNotIn("autoCompactWindow", merged_old["modelSettings"]["claude-opus-5-5"])
        self.assertEqual(old["modelSettings"]["claude-opus-5-5"]["autoCompactWindow"], 1000000)
        self.assertEqual(merged_own["modelSettings"]["claude-opus-5-5"]["autoCompactWindow"], 500000)
        self.assertNotIn("autoCompactWindow", setup.merge({"autoCompactWindow": 283000}, self.template))
        self.assertEqual(setup.merge({"autoCompactWindow": 500000}, self.template)["autoCompactWindow"], 500000)

    def test_the_5_6_models_get_high_effort_and_a_value_set_by_hand_stays(self):
        current = {"modelSettings": {"claude-opus-5-5": {"effortLevel": "xhigh"}}}

        merged = setup.merge(current, self.template)["modelSettings"]

        self.assertEqual(merged["claude-opus-5-5"]["effortLevel"], "xhigh")
        self.assertEqual(merged["claude-opus-5-6"]["effortLevel"], "high")
        self.assertEqual(merged["claude-sonnet-5-6"]["effortLevel"], "high")

    def test_the_template_compacts_only_sonnet_near_250k(self):
        self.assertNotIn("autoCompactWindow", self.template)
        limits = {m: v.get("autoCompactWindow") for m, v in self.template["modelSettings"].items()}
        self.assertEqual(limits, {"claude-opus-5-5": None, "claude-opus-5-6": None, "claude-sonnet-5-5": 283000, "claude-sonnet-5-6": 283000})


class TerminalBellTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.local = Path(folder.name)
        self.store = self.local / "Packages" / "Microsoft.WindowsTerminal_8wekyb3d8bbwe" / "LocalState" / "settings.json"
        self.store.parent.mkdir(parents=True)

    def silence(self, text):
        self.store.write_text(text, encoding="utf-8")
        setup.silence_terminal_bell(self.store)
        return json.loads(self.store.read_text(encoding="utf-8"))

    def test_finds_the_store_preview_and_unpackaged_settings(self):
        preview = self.local / "Packages" / "Microsoft.WindowsTerminalPreview_8wekyb3d8bbwe" / "LocalState" / "settings.json"
        unpackaged = self.local / "Microsoft" / "Windows Terminal" / "settings.json"
        for path in (self.store, preview, unpackaged):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{}", encoding="utf-8")

        self.assertEqual(setup.terminal_settings_files(self.local), [self.store, preview, unpackaged])

    def test_sets_a_bell_without_sound_and_keeps_the_rest(self):
        settings = self.silence('{"theme": "dark", "profiles": {"defaults": {"font": {"size": 11}}, "list": []}}')

        self.assertEqual(settings["profiles"]["defaults"], {"font": {"size": 11}, "bellStyle": ["window", "taskbar"]})
        self.assertEqual(settings["theme"], "dark")
        self.assertEqual(len(list(self.store.parent.glob("settings.json.*.bak"))), 1)

    def test_a_bell_style_of_your_own_stays_and_nothing_is_written(self):
        own = '{"profiles": {"defaults": {"bellStyle": "audible"}, "list": []}}'

        settings = self.silence(own)

        self.assertEqual(settings["profiles"]["defaults"]["bellStyle"], "audible")
        self.assertEqual(list(self.store.parent.glob("settings.json.*.bak")), [])

    def test_settings_with_a_byte_order_mark_are_read(self):
        self.store.write_text('{"profiles": {"list": []}}', encoding="utf-8-sig")

        setup.silence_terminal_bell(self.store)

        self.assertEqual(json.loads(self.store.read_text(encoding="utf-8"))["profiles"]["defaults"]["bellStyle"],
                         ["window", "taskbar"])

    def test_settings_with_comments_stop_setup_and_stay_as_they_are(self):
        text = '{\n  // my comment\n  "profiles": {"list": []}\n}'
        self.store.write_text(text, encoding="utf-8")

        with self.assertRaises(SystemExit):
            setup.silence_terminal_bell(self.store)

        self.assertEqual(self.store.read_text(encoding="utf-8"), text)

    def test_profiles_as_a_list_stop_setup_and_stay_as_they_are(self):
        text = '{"profiles": []}'
        self.store.write_text(text, encoding="utf-8")

        with self.assertRaises(SystemExit):
            setup.silence_terminal_bell(self.store)

        self.assertEqual(self.store.read_text(encoding="utf-8"), text)


if __name__ == "__main__":
    unittest.main()
