"""Tests of the mockup check for screens (screens.py) and the places that call it: the guard, the merge check, the
design end, the review brief and the limits of a question that waits for a device."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(KIT)), "hooks", "tests"))
from git_fixture import copy_repos, load, remove_tree, turn_off_git_maintenance  # noqa: E402

if "RS_AUTOPILOT_HOME" not in os.environ:  # never this PC's autopilot folder (test_autopilot.py sets it first in one run)
    os.environ["RS_AUTOPILOT_HOME"] = tempfile.mkdtemp(prefix="rs-autopilot-screens-")
    unittest.addModuleCleanup(remove_tree, os.environ["RS_AUTOPILOT_HOME"])


with unittest.mock.patch.dict(os.environ, {"USERPROFILE": os.environ["RS_AUTOPILOT_HOME"],  # an add-on looks for its
                                          "HOME": os.environ["RS_AUTOPILOT_HOME"]}):  # files in the home folder at load
    ap = load("autopilot_screen_tests", os.path.join(KIT, "autopilot.py"))
guard = load("guard_screen_tests", os.path.join(KIT, "hooks", "guard.py"))
screens = ap.screens()
PNG = b"\x89PNG\r\n\x1a\n" + b"made-up "


def run_git(folder, *args):
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)


def head_of(folder):
    p = subprocess.run(["git", "-C", str(folder), "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
    return p.stdout.strip()


class Repo(unittest.TestCase):
    """A repo with `origin/main`, a feature folder and a notes README."""

    @classmethod
    def setUpClass(cls):
        """The repo, built once: each test gets a copy."""
        cls.template = Path(tempfile.mkdtemp(prefix="screens-template-"))
        cls.addClassCleanup(remove_tree, cls.template)
        turn_off_git_maintenance()
        run_git(cls.template, "init", "-q", "-b", "main")
        for k, v in (("user.name", "t"), ("user.email", "t@example.com")):
            run_git(cls.template, "config", k, v)
        (cls.template / "start.txt").write_text("x", encoding="utf-8")
        run_git(cls.template, "add", "-A")
        run_git(cls.template, "commit", "-q", "-m", "start.txt")
        run_git(cls.template, "update-ref", "refs/remotes/origin/main", "HEAD")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="screens-"))
        self.addCleanup(remove_tree, self.tmp)
        self.repo, self.item = self.tmp / "app", self.tmp / "item"
        self.item.mkdir()
        copy_repos(self.template, self.repo)
        self.readme = self.tmp / "README.md"
        self.readme.write_text("Lokale map: `app`\n\nFirst screen: Import, seen\n", encoding="utf-8")
        self.mockup, self.built = self.item / "mockup.png", self.item / "built.png"
        self.mockup.write_bytes(PNG + b"1")
        self.built.write_bytes(PNG + b"2")

    def commit(self, name, text="x"):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        run_git(self.repo, "add", "-A")
        run_git(self.repo, "commit", "-q", "-m", name)
        return head_of(self.repo)

    def pictures(self, head=None, **screen):
        data = {"head": head or head_of(self.repo), "screens": [
            {"name": "Import", "mockup": str(self.mockup), "built": "built.png", "verdict": "matches", **screen}]}
        self.write(data)

    def write(self, data):
        (self.item / "screens.json").write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def refusal(self):
        return screens.refusal(str(self.item), str(self.repo), "main", head_of(self.repo), str(self.readme))


class ScreenFileTests(unittest.TestCase):
    def test_screen_files_by_extension_android_res_and_the_project_line(self):
        for path in ("a.axaml", "ui/Main.xaml", "x.razor", "a.cshtml", "i.html", "s.css", "s.scss", "c.jsx", "c.tsx",
                     "i.svg", "app/src/main/res/layout-land/a.xml", "res/values/colors.xml", "res/drawable-hdpi/a.png"):
            self.assertTrue(screens.is_screen(path), path)
        for path in ("a.cs", "a.py", "res/xml/a.xml", "tests/a.html", "src/App.Tests/a.razor",
                     "app/src/androidTest/res/layout/a.xml", "__tests__/c.tsx"):
            self.assertFalse(screens.is_screen(path), path)
        extra = ["*Gauge.cs", "ui/Dials.kt"]
        for path, is_one in (("src/SpeedGauge.cs", True), ("ui/Dials.kt", True), ("other/Dials.kt", False)):
            self.assertEqual(screens.is_screen(path, extra), is_one, path)

    def test_the_screen_files_line(self):
        for text, expected in (("", (False, [])), ("Screen files: none", (True, [])),
                               ("- Screen files: none (a CLI).", (True, [])),
                               ("Screen files: `*Gauge.cs`, `LevelBar.cs` (drawn controls)",
                                (False, ["*Gauge.cs", "LevelBar.cs"]))):
            self.assertEqual(screens.screen_setting(text), expected, text)


class RefusalTests(Repo):
    def test_a_pr_without_screen_files_passes(self):
        self.commit("a.cs")
        self.assertEqual(self.refusal(), "")

    def test_missing_and_unreadable_screens_json(self):
        self.commit("a.axaml")
        self.assertIn("screens.json is missing", self.refusal())
        self.write("{nope")
        self.assertIn("cannot be read", self.refusal())

    def test_pictures_and_verdict_pass(self):
        self.commit("a.axaml")
        self.pictures()
        self.assertEqual(self.refusal(), "")

    def test_no_screens_and_no_reason(self):
        head = self.commit("a.axaml")
        self.write({"head": head, "screens": []})
        self.assertIn("no screens and no `noChange`", self.refusal())
        self.write({"head": head, "noChange": "only other words"})
        self.assertEqual(self.refusal(), "")

    def test_a_picture_that_does_not_exist_or_is_no_picture(self):
        self.commit("a.axaml")
        self.pictures(built="gone.png")
        self.assertIn("built picture does not exist", self.refusal())
        self.built.write_text("text", encoding="utf-8")
        self.pictures()
        self.assertIn("no PNG, JPG or WebP", self.refusal())

    def test_the_same_file_twice_is_refused_even_with_a_reason(self):
        self.commit("a.axaml")
        for screen in ({}, {"identical": "both show the app"}):
            self.pictures(built=str(self.mockup), **screen)
            self.assertIn("are the same file", self.refusal(), screen)

    def test_equal_pictures_without_a_reason_are_refused(self):
        self.commit("a.axaml")
        self.built.write_bytes(self.mockup.read_bytes())
        for screen in ({}, {"identical": " "}, {"identical": True}):
            self.pictures(**screen)
            why = self.refusal()
            self.assertIn("are the same", why, screen)
            self.assertIn("`identical`", why, screen)

    def test_equal_pictures_with_a_reason_pass(self):
        self.commit("a.axaml")
        self.built.write_bytes(self.mockup.read_bytes())
        self.pictures(identical="the mockup is the running app with changes injected")
        self.assertEqual(self.refusal(), "")

    def test_a_verdict_other_than_matches(self):
        self.commit("a.axaml")
        self.pictures(verdict="differs")
        self.assertIn("not `matches`", self.refusal())

    def test_a_screen_file_changed_after_the_pictures(self):
        head = self.commit("a.axaml")
        self.pictures(head=head)
        self.commit("b.cs")
        self.assertEqual(self.refusal(), "")
        self.commit("a.axaml", "y")
        self.assertIn("changed after the pictures", self.refusal())

    def test_screen_files_none_turns_it_off(self):
        self.commit("a.axaml")
        self.readme.write_text("Screen files: none\n", encoding="utf-8")
        self.assertEqual(self.refusal(), "")

    def test_a_new_app_shows_its_first_screen(self):
        self.commit("a.axaml")
        self.readme.write_text("Lokale map: `app`\n", encoding="utf-8")
        self.pictures()
        self.assertIn("no `First screen:` line", self.refusal())
        self.write({"head": head_of(self.repo), "noChange": "only other words"})
        self.assertEqual(self.refusal(), "")

    def test_a_head_git_cannot_compare_refuses(self):
        self.commit("a.axaml")
        why = screens.refusal(str(self.item), str(self.repo), "main", "0" * 40, str(self.readme))
        self.assertIn("cannot compare", why)


class GuardTests(Repo):
    def setUp(self):
        super().setUp()
        (self.item / "item.json").write_text(json.dumps({"repo": str(self.repo)}), encoding="utf-8")
        self.commit("a.axaml")
        for target, value in ((guard.screens(), {"screens_readme": lambda repo: str(self.readme)}),
                              (guard, {"pr_info": lambda *a: ("main", head_of(self.repo))})):
            for name, fake in value.items():
                p = unittest.mock.patch.object(target, name, fake)
                p.start()
                self.addCleanup(p.stop)

    def blocked(self, command):
        return guard.check("Bash", {"command": command}, str(self.item), str(self.repo))

    def test_publishing_is_blocked_until_the_pictures_are_there(self):
        for c in ("gh pr ready 12", "gh pr ready", "gh -R o/r pr ready 12 2>&1", "cd . && gh pr ready",
                  "(gh pr ready)", "bash -c 'gh pr ready 12'", "gh pr ready --undo=false"):
            self.assertIn("screens.json is missing", self.blocked(c) or "", c)
        self.pictures()
        self.assertIsNone(self.blocked("gh pr ready 12"))

    def test_undo_and_other_commands_stay_free(self):
        for c in ("gh pr ready --undo", "gh pr ready 12 --undo", "gh pr view 12", 'echo "gh pr ready"'):
            self.assertIsNone(self.blocked(c), c)

    def test_publishing_through_the_api_is_blocked(self):
        c = "gh api graphql -f query='mutation { markPullRequestReadyForReview(input: {}) { clientMutationId } }'"
        self.assertIn("publish with `gh pr ready`", self.blocked(c))

    def test_the_target_the_redirects_and_the_repo(self):
        for c, found in (("gh pr ready 12 2> err.txt", ("12", None)), ("gh pr ready >out.txt", (None, None)),
                         ("gh pr ready https://github.com/o/r/pull/1 -R o/r # now", ("https://github.com/o/r/pull/1", "o/r"))):
            part = next(iter(guard.parts(c, False, str(self.repo))))
            self.assertEqual(guard.ready_args(part.at("gh")), found, c)

    def test_a_repo_without_the_check_publishes_from_any_folder(self):
        c = 'cd "$WT" && gh pr ready 12'
        self.assertIn("cannot tell in which folder", self.blocked(c))
        self.readme.write_text("Screen files: none\n", encoding="utf-8")
        self.assertIsNone(self.blocked(c))
        with unittest.mock.patch.object(guard.screens(), "screens_readme", lambda repo: None):
            self.assertIsNone(self.blocked(c))
            self.assertIsNone(self.blocked("gh pr ready 12"))

    def test_a_pr_the_guard_cannot_read_stays_unpublished(self):
        def fail(*a):
            raise RuntimeError("no PR")

        with unittest.mock.patch.object(guard, "pr_info", fail):
            self.assertIn("cannot read the PR", self.blocked("gh pr ready"))


class MergeTests(unittest.TestCase):
    def test_merge_check_refuses_unless_you_said_yes(self):
        item = {"key": "k", "repo": "C:/x/app", "stage": "ready", "pr": "https://github.com/o/app/pull/1"}
        pr = {"state": "OPEN", "headRefOid": "a" * 40, "baseRefName": "main"}
        with unittest.mock.patch.multiple(ap, own_repo=lambda r: True, away=lambda: True, dependents=lambda *a: ["f"],
                                          github_owner=lambda: "o",
                                          pr_origin=lambda p: "yours", review_proof=lambda *a: None,
                                          not_green=lambda p: "", after_merge=lambda r: None,
                                          screens_refusal=lambda *a: "no pictures"):
            self.assertIn("no pictures", ap.merge_check({}, item, pr))
            self.assertNotIn("no pictures", ap.merge_check({}, item, pr, said_yes=True))
            records = Path(ap.vibe_checks().path(ap.HOME, "k"))
            records.parent.mkdir(parents=True, exist_ok=True)
            self.addCleanup(records.unlink)
            records.write_text(json.dumps({"runs": [{"name": "live", "refused": "no"}]}), encoding="utf-8")
            held = " ".join(ap.merge_check({}, item, pr))
            self.assertIn("no good run of the Vibe check `live`", held)
            self.assertIn("vibe-check --name {name} --prompt-file {file}", held)
            self.assertNotIn("Vibe check", " ".join(ap.merge_check({}, item, pr, said_yes=True)))


class DesignNoteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="screens-note-"))
        self.addCleanup(remove_tree, self.tmp)
        (self.tmp / "m").mkdir()
        (self.tmp / "m" / "a.png").write_bytes(PNG)
        self.readme = self.tmp / "README.md"
        self.readme.write_text("Lokale map: `app`\n", encoding="utf-8")

    def problem(self, screens_part):
        note = self.tmp / "note.md"
        note.write_text(f"# N\n\n## Feature\n\n**Requirements:** R1\n{screens_part}\n\n## Decisions\n", encoding="utf-8")
        return screens.note_problem(str(note), str(self.readme))

    def test_the_screens_part(self):
        self.assertEqual(self.problem("Screens: none"), "")
        self.assertEqual(self.problem("Screens:\n- Import: R3, mockup `m/a.png`\n- Export: R4,\n  mockup `m/a.png`"), "")
        for none in ("**Screens:** none", "- Screens: none", "Screens: none (tooling only)", "**Screens:** `none`."):
            self.assertEqual(self.problem(none), "", none)
        for part in ("**Screens:**\n- **Import**: R3, mockup `m/a.png`", "- **Screens:**\n  - Import: R3, mockup `m/a.png`",
                     "- Screens:\n  - Import: R3,\n    mockup `m/a.png`\n  - Export: R4, mockup `m/a.png`"):
            self.assertEqual(self.problem(part), "", part)
        self.assertIn("Export: no mockup", self.problem("- Screens:\n  - Import: R3, mockup `m/a.png`\n  - Export: R4"))
        self.assertIn("no `Screens:`", self.problem(""))
        self.assertIn("no screen under it", self.problem("Screens:"))
        self.assertIn("no requirement", self.problem("Screens:\n- Import: mockup `m/a.png`"))
        self.assertIn("no mockup picture", self.problem("Screens:\n- Import: R3"))
        self.assertIn("does not exist", self.problem("Screens:\n- Import: R3, mockup `m/b.png`"))
        self.readme.write_text("Screen files: none\n", encoding="utf-8")
        self.assertEqual(self.problem(""), "")

    def test_a_design_goes_back_once_then_holds(self):
        note = self.tmp / "note.md"
        note.write_text("## Feature\n", encoding="utf-8")
        item = {"key": "screens-design", "repo": "C:/x/app", "stage": "design", "title": "T", "chat": {"id": "1", "stage": "design"}}
        state = {"items": {item["key"]: item}, "pending": [], "reported": {}, "inbox": []}
        sent = []
        os.makedirs(os.path.dirname(ap.item_file(item["key"], "x")), exist_ok=True)
        self.addCleanup(remove_tree, ap.item_file(item["key"], ""))
        with unittest.mock.patch.multiple(ap, screens_readme=lambda r: str(self.readme), end_process=lambda c: (0, "", ""),
                                          resume=lambda s, i, text, counted: sent.append(text) or True,
                                          result=lambda i: {"stage": "design", "note": str(note)}, show_notes=lambda *a: None):
            for _ in range(2):
                ap.write(ap.item_file(item["key"], "result.json"), "{}")
                ap.finish_stage(state, item)
        self.assertEqual(len(sent), 1)
        self.assertIn("no `Screens:`", sent[0])
        self.assertIn("no `Screens:`", item["held"])


class BriefTests(Repo):
    def test_the_brief_lists_the_pairs(self):
        item = {"key": "screens-brief", "note": None}
        v = {"worktree": str(self.repo), "branch": "b", "base": "main", "pr": None}
        head = head_of(self.repo)  # a real commit: the brief lists the range's files with git
        folder = Path(ap.item_file(item["key"], ""))
        folder.mkdir(parents=True, exist_ok=True)
        self.addCleanup(remove_tree, folder)
        mockup = (self.tmp / "import.png").as_posix()  # a full path
        (folder / "screens.json").write_text(json.dumps({"head": "a" * 40, "screens": [
            {"name": "Import", "mockup": mockup, "built": "built.png", "verdict": "matches"}]}), encoding="utf-8")
        brief = ap.review_brief(item, v, 1, head)
        self.assertIn(f"mockup `{mockup}`", brief)
        self.assertIn(f"built `{(folder / 'built.png').as_posix()}`", brief)
        self.assertIn(f"`{(folder / 'screens.json').as_posix()}`", brief)
        self.assertNotIn("identical:", brief)
        (folder / "screens.json").write_text(json.dumps({"head": "a" * 40, "screens": [
            {"name": "Import", "mockup": "m.png", "built": "built.png", "verdict": "matches",
             "identical": "two real screenshots"}]}), encoding="utf-8")
        self.assertIn("differences: none; identical: two real screenshots", ap.review_brief(item, v, 1, head))
        (folder / "screens.json").write_text(json.dumps({"head": "a" * 40, "noChange": "only words"}), encoding="utf-8")
        brief = ap.review_brief(item, v, 1, head)
        self.assertIn('nobody sees a difference: "only words"', brief)
        self.assertIn(f"`{(folder / 'screens.json').as_posix()}`", brief)


class DeviceWaitTests(unittest.TestCase):
    """A question with `needsDevice` takes no place in any limit."""

    def item(self, key, needs_device, stage="build"):
        folder = Path(ap.item_file(key, ""))
        folder.mkdir(parents=True, exist_ok=True)
        self.addCleanup(remove_tree, folder)
        q = [{"question": "Unlock?", "needsUser": True, "needsDevice": needs_device}]
        (folder / "questions.json").write_text(json.dumps(q), encoding="utf-8")
        return {"key": key, "repo": "C:/x/app", "stage": stage, "asking": "2026-01-01T00:00:00Z", "title": key}

    def test_a_new_design_starts_past_one_that_waits_for_a_device(self):
        for needs_device, starts in ((True, 1), (False, 0)):
            key = "device" if needs_device else "plain"
            state = {"items": {key: self.item(key, needs_device, "design")}, "asks": 0, "reported": {}, "inbox": [],
                     "pending": [{"key": "new", "title": "new", "repo": "C:/x/app"}]}
            started = []
            with unittest.mock.patch.multiple(
                    ap, MAX_DESIGNS=1, is_rs=lambda r: False, small_repo=lambda r: False,
                    build_order=lambda: ([], ""), check_waits=lambda s: None, read_vibe_for_balance=lambda *a: None,
                    limits=lambda a: {"maxWorking": 5, "maxOpen": 5, "maxUpdates": None}, stage_acct=lambda *a: ap.PRIMARY,
                    pause_on=lambda *a: None, encoding_problem=lambda *a: None, prechecks_ok=lambda *a: True,
                    start_turn=lambda s, turn, pick: started.append(pick["key"])):
                ap.start_in_line(state)
            self.assertEqual(len(started), starts, key)

    def test_prs_leaves_it_out_of_the_merge_order(self):
        for needs_device in (True, False):
            key = "device" if needs_device else "plain"
            item = {**self.item(key, needs_device), "pr": "https://github.com/o/r/pull/1"}
            pr = {"number": 1, "title": "t", "url": item["pr"], "files": [], "headRefName": "f", "baseRefName": "main"}
            out = io.StringIO()
            with unittest.mock.patch.multiple(ap, load=lambda: {"items": {key: item}}, open_prs=lambda r: [pr],
                                              own_repo=lambda r: True, pr_origin=lambda p: "yours"), \
                    contextlib.redirect_stdout(out):
                ap.cmd_prs()
            self.assertEqual("not in the merge order" in out.getvalue(), needs_device, out.getvalue())

    def test_limits(self):
        for stage in ("build", "design"):
            state = {"items": {k: self.item(k, k == "device", stage) for k in ("device", "plain")}}
            with unittest.mock.patch.multiple(ap, is_rs=lambda r: False, small_repo=lambda r: False,
                                              limits=lambda a: {"maxWorking": 5, "maxOpen": 2, "maxUpdates": None}):
                self.assertTrue(ap.waits_for_device(state["items"]["device"]))
                self.assertFalse(ap.waits_for_device(state["items"]["plain"]))
                self.assertEqual(ap.builds_open(state), 1 if stage == "build" else 0)
                self.assertTrue(ap.feature_room(state), "the device wait takes no open place")
                state["items"]["device"]["asking"] = None
                self.assertFalse(ap.feature_room(state))


if __name__ == "__main__":
    unittest.main()
