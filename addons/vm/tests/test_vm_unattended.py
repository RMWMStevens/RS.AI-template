"""What the VM add-on makes of the answer per computer (addons/vm/unattended.py, run inside scripts/unattended.py) and of the
rules (addons/vm/sync_rules.py, run inside hooks/sync-rules.py). And which texts may name the VM."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import importlib.util
import io
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

RS = Path(__file__).resolve().parents[3]
# What names the VM. `VM` as a word in capitals: `addons/vm/` in a path is no name of it
NAMES_IT = re.compile(r"\bVMs?\b|(?i:virtual machine|hyper-v|agent-vm)")


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Computer(unittest.TestCase):
    """The switch on a computer made of temp files. Without `vm=True` it is a PC, with no answer and no VM."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.switch = load(RS / "scripts" / "unattended.py", "unattended")

    @contextlib.contextmanager
    def on(self, platform="linux", kernel="6.12.0-amd64", product="Virtual Machine", switched=True, vm=True, vms=(), answer=None):
        if not vm:
            switched = False
        name, mark = self.folder / "product_name", self.folder / "autopilot-allowed"
        answers, listed = self.folder / "unattended.json", self.folder / "vms.txt"
        for path in (name, mark, answers, listed):
            path.unlink(missing_ok=True)
        if product:
            name.write_text(product + "\n", encoding="utf-8")
        if switched:
            mark.touch()
        if vms:
            listed.write_text("".join(f"{v}\n" for v in vms), encoding="utf-8")
        if answer:
            answers.write_text(f'{{"answer": "{answer}", "date": "2026-12-30"}}', encoding="utf-8")
        with mock.patch.multiple(self.switch, PRODUCT=str(name), SWITCH=str(mark), ANSWER_FILE=str(answers), VMS=str(listed)), \
                mock.patch.object(self.switch.sys, "platform", platform), \
                mock.patch.object(self.switch.os, "uname", lambda: SimpleNamespace(release=kernel), create=True):
            yield

    def problem(self, **computer):
        with self.on(**computer):
            return self.switch.problem()

    def answer(self, value):
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.switch.answer(value)
        return said.getvalue()


class VmSwitchTests(Computer):
    def test_allows_the_vm_with_the_switch(self):
        self.assertIsNone(self.problem())

    def test_refuses_everything_else(self):
        for case in ({"switched": False}, {"platform": "win32"}, {"product": "Example Board"}, {"product": None},
                     {"kernel": "6.6.87-microsoft-standard-WSL2"}):
            with self.subTest(case):
                self.assertIn("interactive only", self.problem(**case))

    def test_only_the_vm_is_always_on(self):
        with self.on():
            self.assertTrue(self.switch.always_on())
        with self.on(vm=False, answer="own-pc"):
            self.assertFalse(self.switch.always_on())

    def test_the_vm_is_never_asked(self):
        with self.on():
            self.assertFalse(self.switch.should_ask())
        with self.on(vm=False):
            self.assertTrue(self.switch.should_ask())


class PcTests(Computer):
    def test_the_answer_vm_refuses_and_says_how_to_set_it_up(self):
        with self.on(vm=False, platform="win32"):
            self.assertIn("addons/vm/guide.md", self.answer("vm"))
            self.assertIn("addons/vm/guide.md", self.switch.problem())
            self.assertIn("interactive only", self.switch.problem())
            self.assertFalse(self.switch.should_ask())

    def test_a_pc_with_a_vm_is_never_allowed_itself(self):
        for answer in (None, "no", "own-pc", "vm"):
            with self.subTest(answer=answer), self.on(vm=False, platform="win32", vms=("box",), answer=answer):
                why = self.switch.problem()
                self.assertIn("`box`", why)
                self.assertIn("interactive only", why)
                self.assertIn("addons/vm/guide.md", why)
                self.assertFalse(self.switch.should_ask())
                with self.assertRaisesRegex(SystemExit, "Refused: this computer has the VM `box`"):
                    self.answer("own-pc")

    def test_a_list_that_cannot_be_read_refuses(self):
        with self.on(vm=False, answer="own-pc"):
            Path(self.switch.VMS).mkdir()
            self.addCleanup(Path(self.switch.VMS).rmdir)
            self.assertIn("cannot be read", self.switch.problem())

    def test_without_a_vm_own_pc_allows(self):
        self.assertIsNone(self.problem(vm=False, platform="win32", answer="own-pc"))

    def test_no_message_names_the_vm_to_who_has_none(self):
        said = [self.switch.SAVED["own-pc"], self.switch.SAVED["no"]]
        for case in ({"answer": None}, {"answer": "no"}, {"answer": "own-pc", "platform": "darwin"}, {"answer": "yes"},
                     {"answer": "no", "platform": "win32"}, {"answer": None, "kernel": "6.6.87-microsoft-standard-WSL2"}):
            said.append(self.problem(vm=False, **case))
        for text in said:
            with self.subTest(text):
                for path in (RS, self.folder):
                    text = text.replace(str(path), "").replace(path.as_posix(), "")
                self.assertIsNone(NAMES_IT.search(text))


class RuleTests(Computer):
    def rule(self, **computer):
        sync = load(RS / "hooks" / "sync-rules.py", "sync_rules")
        with self.on(**computer):
            real, switch = sync.importlib.util.module_from_spec, self.switch
            # The rule loads its own copy of the switch: give it this computer's paths
            def patched(spec):
                if spec.name != "unattended_for_rules":
                    return real(spec)
                spec.loader = SimpleNamespace(exec_module=lambda module: None)
                return switch
            with mock.patch.object(sync.importlib.util, "module_from_spec", patched), \
                    mock.patch("socket.gethostname", lambda: "box-inside"), \
                    mock.patch.multiple(sync, PHONE_LIST=self.phone_list, ANDROID_LICENCES=self.licences):
                return sync.rules_files().get(Path("vm.md"), b"").decode("utf-8")

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.phone_list, self.licences = f"{tmp.name}/phones", f"{tmp.name}/licenses"

    def test_the_vm_hears_of_test_devices_and_android_tools_only_when_it_has_them(self):
        without = self.rule()
        for mark in ("phone_lock.py", "gradlew", "{phones}", "{android}"):
            self.assertNotIn(mark, without)
        Path(self.phone_list).write_text("10.77.0.1:15555 Acme\n", encoding="utf-8")
        Path(self.licences).mkdir()
        text = self.rule()
        self.assertEqual(len(text.splitlines()), len(without.splitlines()) + 2)
        self.assertIn(f"\n- Test devices are on adb: `adb devices -l`", text)
        self.assertIn(f"`python {RS.as_posix()}/scripts/phone_lock.py take`", text)
        self.assertIn("\n- The Android build tools are here: `./gradlew build`", text)

    def test_the_vm_gets_its_rule_with_its_name(self):
        text = self.rule()
        self.assertIn("ssh -L {port}:localhost:{port} box-inside", text)
        self.assertIn("scp box-inside:{path} .", text)

    def test_a_pc_with_a_vm_gets_the_other_rule(self):
        text = self.rule(vm=False, platform="win32", vms=("box", "two"))
        self.assertIn("box, two", text)
        self.assertIn("addons/vm/improve.md", text)
        self.assertIn("addons/vm/guide.md", text)
        self.assertNotIn("ssh -L", text)

    def test_a_pc_whose_vm_is_not_set_up_yet_gets_the_guide(self):
        self.assertIn("addons/vm/guide.md", self.rule(vm=False, platform="win32", answer="vm"))

    def test_every_other_computer_gets_none(self):
        for answer in (None, "no", "own-pc"):
            with self.subTest(answer=answer):
                self.assertEqual(self.rule(vm=False, platform="win32", answer=answer), "")


class GuideTests(unittest.TestCase):
    def test_the_command_of_the_guide_and_the_readme_is_that_of_the_script(self):
        script = (RS / "addons" / "vm" / "setup-vm.ps1").read_text(encoding="utf-8")
        params = script[script.index("param("):script.index("$ErrorActionPreference")]
        for name, switches in (("guide.md", ("Claude", "DotNet", "Node", "Adb")), ("README.md", ("Claude", "Remove"))):
            text = (RS / "addons" / "vm" / name).read_text(encoding="utf-8")
            self.assertIn("addons/vm/setup-vm.ps1", text)
            for switch in switches:
                with self.subTest(file=name, switch=switch):
                    self.assertIn(f"-{switch}", text)
                    self.assertIn(f"[switch]${switch}", params)


class TextTests(unittest.TestCase):
    def tracked(self, *folders):
        done = subprocess.run(["git", "-C", str(RS), "ls-files", "-z", *folders], capture_output=True, check=True)
        return [RS / name for name in done.stdout.decode("utf-8").split("\0") if name and (RS / name).is_file()]

    def test_what_a_chat_loads_does_not_name_the_vm(self):
        files = self.tracked("AGENTS.md", "CLAUDE.md", "README.md", "rules", "guardrails", "context", "commands", "agents",
                             "docs", "scripts/autopilot/rules", "scripts/autopilot/chat")
        self.assertGreater(len(files), 20)
        files.remove(RS / "README.md")  # the README of this copy describes the VM add-on
        found = [f"{path.relative_to(RS).as_posix()}:{number}" for path in files
                 for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if NAMES_IT.search(line)]
        self.assertEqual(found, [])

    def test_its_name_is_only_the_default_of_the_setup_script(self):
        found = {path.relative_to(RS).as_posix() for path in self.tracked()
                 if b"agent-vm" in path.read_bytes() and not re.search(r"^(projects|me)/|/tests/", path.relative_to(RS).as_posix())}
        self.assertEqual(found, {"addons/vm/setup-vm.ps1"})


if __name__ == "__main__":
    unittest.main()
