"""Tests for addons/vm/everywhere.py. No VM and no network: ssh is a stand-in."""

import own_home  # noqa: F401  (first: the empty home of this run)

import importlib.util
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ADDON = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ADDON / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class EverywhereTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.module = load("everywhere")
        self.module.LOCAL = Path(tmp.name)
        (self.module.LOCAL / "inbox.md").write_text("Last run: never\nPC: desktop\n", encoding="utf-8")

    def main(self, answers, *args):
        """Runs main with the VM `box`. `answers`: (exit code, output, messages) for this PC and for ssh."""
        (self.module.LOCAL / "vms.txt").write_text("box\n", encoding="utf-8")
        self.commands = []

        def run(command):
            self.commands.append(command)
            return answers[command[0] == "ssh"]
        out = io.StringIO()
        out.reconfigure = lambda **_: None
        with mock.patch.object(self.module, "run", run), mock.patch.object(sys, "argv", ["everywhere.py", *args]), redirect_stdout(out):
            code = self.module.main()
        return code, out.getvalue()

    def test_each_computer_gets_its_own_name_and_part(self):
        code, out = self.main([(0, "here\n", ""), (0, "there\n", "")], "scripts/vibe-usage.py", "--device", "{pc}")
        self.assertEqual(code, 0)
        self.assertLess(out.index("here"), out.index("===== box ====="))
        here, there = sorted(self.commands, key=lambda c: c[0] == "ssh")
        self.assertEqual(here[-1], "desktop")
        self.assertTrue(there[-1].endswith("scripts/vibe-usage.py --device box"), there[-1])

    def test_an_empty_pc_line_does_not_take_the_next_line_as_the_name(self):
        (self.module.LOCAL / "inbox.md").write_text("PC:\nLast run: never\n", encoding="utf-8")
        with self.assertRaises(SystemExit) as stop:
            self.module.pc_name()
        self.assertIn("this PC has no name yet", str(stop.exception.code))

    def test_a_vm_that_is_off_is_named_and_fails(self):
        code, out = self.main([(0, "here", ""), (255, "", "timed out")], "scripts/unpushed.py")
        self.assertEqual(code, 1)
        self.assertIn("NOT READ: box", out)
        self.assertIn("here", out)

    def test_the_shell_of_the_vm_runs_nothing_from_an_argument(self):
        remote = self.module.vm_command("box", "scripts/x.py", ["; echo no", "$(echo no)", "{home}/a b"])[-1]
        self.assertIn("'; echo no' '$(echo no)' ''\"$HOME\"'/a b'", remote)

    def test_only_scripts_of_this_repo(self):
        for script in ("../x.py", "scripts/none.py", "C:/Windows/x.py"):
            with self.assertRaises(SystemExit):
                self.main([(0, "", ""), (0, "", "")], script)

    def test_a_vm_name_is_never_an_option(self):
        (self.module.LOCAL / "vms.txt").write_text("-oProxyCommand=x\n", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.module.vms()


if __name__ == "__main__":
    unittest.main()
