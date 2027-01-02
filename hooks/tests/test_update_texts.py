"""The texts that bring this folder up to date must work while the sync is off, as it is until you turn it on:
`me-sync.py run` then does nothing, so they have to name a plain pull.
Run from the setup folder: python hooks/tests/run_parallel.py
"""
import own_home  # noqa: F401  (first: the empty home of this run)

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class UpdateTextTests(unittest.TestCase):
    def test_each_text_names_a_plain_pull_for_the_time_the_sync_is_off(self):
        for name in ("rules/core.md", "commands/improve.md"):
            with self.subTest(name):
                lines = [line for line in (ROOT / name).read_text(encoding="utf-8").splitlines()
                         if "me-sync.py\" run" in line and "me-sync.off" in line]
                self.assertTrue([line for line in lines if "pull --rebase --autostash" in line])


if __name__ == "__main__":
    unittest.main()
