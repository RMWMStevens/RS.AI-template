"""Checks the command files for `$` and one digit, which Claude Code can fill in with an argument."""
import own_home  # noqa: F401  (first: the empty home of this run)

import re
import unittest
from pathlib import Path

RS = Path(__file__).resolve().parents[2]

# Claude Code replaces `$0`, `$1`, ... in a command body with that argument when one is passed (with none, it stays
# unchanged), and the docs say nothing about code blocks (docs: slash commands, "Available string substitutions"). A
# shell `$1` (and most awk `$N`) then becomes my argument, also right after a letter or a `$`. `\$1` is the documented
# escape, but an escaped backslash (`\\$1`) does not escape it. Agents get no arguments, so only commands/ is read.
POSITIONAL = re.compile(r"(?<!(?<!\\)\\)\$[0-9](?![0-9])")


class CommandArgumentTests(unittest.TestCase):
    def test_no_positional_argument_in_commands(self):
        hits = [f"{path.relative_to(RS).as_posix()}:{n}: {line.strip()}"
                for path in sorted((RS / "commands").rglob("*.md"))
                for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if POSITIONAL.search(line)]
        self.assertEqual(hits, [], "a `$` and a digit is replaced by that argument when one is passed; the docs do "
                                   "not exclude code blocks. Write `\\$1` for a literal one, `$ARGUMENTS` for an "
                                   "argument, or name the value in shell or awk (`for p; do ... \"$p\"`, `$*`, awk "
                                   "`$(NF-2)`).")

    def test_the_pattern_finds_a_positional_argument_only(self):
        for text in ("awk '{print $4}'", 'cp "$1" x', "a$1", "$$1", r"\\$1", "$0"):
            with self.subTest(text=text):
                self.assertTrue(POSITIONAL.search(text))
        for text in ("costs $12.34", "$ARGUMENTS", "${1}", r"\$1"):
            with self.subTest(text=text):
                self.assertFalse(POSITIONAL.search(text))


if __name__ == "__main__":
    unittest.main()
