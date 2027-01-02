"""Tests for scripts/transcript-stats.py, on a throwaway home."""

import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "transcript-stats.py"


def write(path: Path, records: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


def chat(owner_uuid=None, peak=1000):
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    records = [{"type": "assistant", "timestamp": now, "message": {"id": "m1", "role": "assistant", "content": [],
                                                                    "usage": {"input_tokens": peak, "output_tokens": 5}}}]
    if owner_uuid:
        records.insert(0, {"type": "session-owner", "accountUuid": owner_uuid})
    return records


class TranscriptStatsTests(unittest.TestCase):
    def run_script(self, home: Path) -> str:
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
        env.update(HOME=str(home), USERPROFILE=str(home))
        result = subprocess.run([sys.executable, "-I", str(SCRIPT), "--days", "1"], env=env, capture_output=True,
                                text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_with_one_account_it_prints_no_account_line(self):
        with tempfile.TemporaryDirectory() as home:
            write(Path(home) / ".claude" / "projects" / "proj" / "a.jsonl", chat())
            out = self.run_script(Path(home))
        self.assertIn("Main chats: 1", out)
        self.assertNotIn("per account", out)


if __name__ == "__main__":
    unittest.main()
