"""What `/rs:improve` reads from the copy of a VM, and what it deletes after that: a small copy with made-up chats."""
import own_home  # noqa: F401  (first: the empty home of this run)

import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "vm_copies.py"
NOW = time.time()
SESSION = ".vibe/logs/session/unified/one/"
sys.path.insert(0, str(SCRIPT.parent))
import vm_copies  # noqa: E402


def claude_chat(text, at=NOW):
    stamp = datetime.fromtimestamp(at, timezone.utc).isoformat()
    return json.dumps({"type": "user", "timestamp": stamp, "message": {"content": text}}) + "\n"


def files(store="mistral.vibe.unified-session-store/v1"):
    entry = {"type": "message", "role": "user", "createdAt": int(NOW * 1000), "id": "rs-1", "content": "Make the button blue"}
    return {
        ".claude/projects/-home-agent-app/chat.jsonl": claude_chat("Sort the list by date"),
        ".claude-other/projects/-home-agent-app/chat.jsonl": claude_chat("Add a dark theme"),
        SESSION + "CURRENT": json.dumps({"store_format": store}),
        SESSION + "meta.json": json.dumps({"environment": {"working_directory": "/home/agent/app"}, "config": {}}),
        SESSION + "history-index/0.json": "[]",
        SESSION + "chunks/0.json": json.dumps([entry]),
        ".rs-autopilot/autopilot.log": "2026-12-30 10:00:00 loop started\n",
        ".rs-ai/template-terms.txt": "Jane Example\n",
        ".rs-ai/inbox.md": "PC: box\n",
        ".android/debug.keystore": "debug key\n",
    }


class CopyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.copies = self.home / ".rs-ai" / "vm-copies"
        self.copies.mkdir(parents=True)

    def copy(self, name="20261230-120000-box.tar.gz", content=None, mtime=NOW):
        with tarfile.open(self.copies / name, "w:gz") as packed:
            for member, text in (content or files()).items():
                info = tarfile.TarInfo(member)
                data = text.encode("utf-8")
                info.size, info.mtime = len(data), mtime
                packed.addfile(info, io.BytesIO(data))
        return self.copies / name

    def run_script(self, *args):
        done = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, encoding="utf-8",
                              env={**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home)}, timeout=120)
        return done.returncode, done.stdout + done.stderr

    def test_read_prints_what_was_typed_in_every_kind_of_chat_and_keeps_the_copy(self):
        copy = self.copy()
        code, said = self.run_script("read")
        self.assertEqual(code, 0, said)
        for text in ("Sort the list by date", "Add a dark theme", "Make the button blue", f"done {copy.name}"):
            self.assertIn(text, said)
        self.assertTrue(copy.is_file())

    def test_read_reads_old_chats_too_before_it_offers_to_delete_them(self):
        old = files()
        old[".claude/projects/-home-agent-app/chat.jsonl"] = claude_chat("Fix the old bug", NOW - 90 * 86400)
        copy = self.copy(content=old, mtime=NOW - 90 * 86400)
        code, said = self.run_script("read")
        self.assertEqual(code, 0, said)
        self.assertIn("Fix the old bug", said)
        self.assertIn(f"done {copy.name}", said)

    def test_read_names_a_copy_it_cannot_read_and_does_not_offer_to_delete_it(self):
        cut = self.copy("20261229-120000-box.tar.gz")
        cut.write_bytes(cut.read_bytes()[:100])
        other = self.copy("20261229-130000-box.tar.gz", files(store="another/v9"))
        newer = files()
        newer[SESSION + "chunks/0.json"] = newer[SESSION + "chunks/0.json"].replace('"rs-1"', '"xx-1"')
        unknown = self.copy("20261229-140000-box.tar.gz", newer)  # a message of a kind the miner leaves out
        chat = ".claude/projects/-home-agent-app/chat.jsonl"
        damaged = [self.copy(f"20261229-15000{number}-box.tar.gz", {**files(), chat: line}) for number, line in enumerate((
            '{"type": "user", "message"\n',
            claude_chat("Sort the list").replace('"timestamp": "', '"timestamp": "?')))]
        running = {**files(), chat: claude_chat("Sort the list") + '{"type": "user", "mess'}  # half a line, still written
        timeless = files()
        timeless[SESSION + "chunks/0.json"] = timeless[SESSION + "chunks/0.json"].replace('"createdAt"', '"at"')
        damaged.append(self.copy("20261229-160000-box.tar.gz", timeless))
        good = self.copy(content=running)
        code, said = self.run_script("read")
        self.assertEqual(code, 1, said)
        for copy in (cut, other, unknown, *damaged):
            self.assertIn(f"NOT READ: {copy.name} stays", said)
        self.assertIn(f"done {good.name}\n", said)

    def test_done_deletes_the_copy_and_keeps_the_word_list_and_key(self):
        copy = self.copy()
        code, said = self.run_script("done", copy.name)
        self.assertEqual(code, 0, said)
        self.assertFalse(copy.exists())
        kept = self.copies / "20261230-120000-box"
        self.assertEqual(sorted(p.relative_to(kept).as_posix() for p in kept.rglob("*") if p.is_file()),
                         [".android/debug.keystore", ".rs-ai/template-terms.txt"])
        self.assertEqual((kept / ".rs-ai" / "template-terms.txt").read_text(encoding="utf-8"), "Jane Example\n")
        self.assertIn("Kept in", said)

    def test_done_keeps_a_key_whatever_its_name(self):
        names = [".android/my release.keystore", ".rs-ai/old terms (2).txt"]
        copy = self.copy(content=dict.fromkeys(names, "x"))
        code, said = self.run_script("done", copy.name)
        self.assertEqual(code, 0, said)
        for name in names:
            self.assertTrue((self.copies / "20261230-120000-box" / name).is_file(), said)

    def test_read_unpacks_of_the_autopilot_only_what_the_miner_opens(self):
        item = ".rs-autopilot/items/one/"
        wanted = [".rs-autopilot/autopilot.log", item + "vibe/answers-2.md", item + "vibe/01-build/exit.json",
                  item + "vibe/01-build/prompt.md"]
        wanted.append(item + "vibe/01-build/subagents/child-1/export.json")  # a failed run's: its tokens count too
        other = [item + "item.json", item + "vibe/01-build/subagents/child-1/history-index/a.json", ".rs-autopilot/state.json"]
        with tarfile.open(self.copy(content=dict.fromkeys(wanted + other, "x"))) as packed:
            picked = [m.name for m in vm_copies.chats(packed.getmembers())]
        self.assertEqual(sorted(picked), sorted(wanted))

    def test_done_leaves_a_damaged_copy_and_anything_that_is_no_copy(self):
        cut = self.copy()
        cut.write_bytes(cut.read_bytes()[:100])
        outside = self.home / "mine.tar.gz"
        outside.write_bytes(b"mine")
        code, said = self.run_script("done", cut.name, "../../mine.tar.gz")
        self.assertEqual(code, 1, said)
        self.assertTrue(cut.exists())
        self.assertTrue(outside.exists())

    def test_a_copy_cannot_write_outside_its_folder(self):
        copy = self.copy(content={"../escape.keystore": "x", ".android/../../escape.keystore": "x"})
        self.run_script("done", copy.name)
        self.assertFalse((self.home / ".rs-ai" / "escape.keystore").exists())
        self.assertFalse((self.copies / "escape.keystore").exists())

    def test_read_without_a_copy_says_so(self):
        code, said = self.run_script("read")
        self.assertEqual(code, 0, said)
        self.assertIn("No copy of a VM", said)


if __name__ == "__main__":
    unittest.main()
