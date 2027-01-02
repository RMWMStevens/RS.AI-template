"""Tests of the memory log (docs/autopilot.md → Memory): a line every 5 minutes, the file's size, the NOTE when Linux ended
a program, and the summary."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import io
import os
import tempfile
import unittest
import unittest.mock

import test_autopilot as base
from fake_pc import GB, FakePC

ap = base.ap
tearDownModule = base.tearDownModule
NUMBERS = {"given": 16 * GB, "used": 7 * GB, "reserved": 15 * GB, "tmp": GB, "disk_free": 13 * GB, "boot": "aaaa", "kills": 0}


class MemoryLogTests(unittest.TestCase):
    def setUp(self):
        base.make_folders()
        self.pc, self.now = FakePC(), 1000.0
        self.pc.numbers = dict(NUMBERS)
        rows = {"a": {"pid": 1}, "b": {"pid": 2}, "c": {}}
        rows["session-of-a"] = rows["a"]  # agent view is keyed by both ids: one chat
        self.chats = rows
        patch = unittest.mock.patch.multiple(ap, pc=lambda: self.pc, log=lambda text: text, seen_chats=lambda a: self.chats)
        patch.start()
        self.addCleanup(patch.stop)
        clock = unittest.mock.patch.object(ap.time, "time", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.path = ap.os.path.join(ap.HOME, "memory.csv")
        ap.DISK.write(self.path, "")
        self.state = {"items": {}, "pending": [], "reported": {}, "inbox": []}

    def look(self, later=60, **numbers):
        self.now += later
        self.pc.numbers.update(numbers)
        ap.log_memory(self.state)

    def lines(self):
        return ap.memory_log().samples(ap.DISK.read(self.path))

    def notes(self):
        return [line["text"] for line in self.state["inbox"] if line.get("now")]

    def test_a_line_every_5_minutes_with_each_number(self):
        for _ in range(11):  # 0 to 10 minutes
            self.look()
        self.assertEqual(len(self.lines()), 3)
        line = self.lines()[0]
        self.assertRegex(line.pop("time"), r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
        self.assertEqual(line, {"given_mb": 16384, "used_mb": 7168, "reserved_mb": 15360, "tmp_mb": 1024,
                                "disk_free_mb": 13312, "chats": 2, "ended": 0})

    def test_a_number_that_cannot_be_read_is_left_empty(self):
        self.chats = None
        self.look(tmp=None)
        line = self.lines()[0]
        self.assertEqual((line["chats"], line["tmp_mb"]), (None, None))

    def test_a_live_run_counts_once_and_an_ended_one_not(self):
        # pid 2 is also a chat in agent view (a Claude review); pid 9 ended and its token stayed
        for key, pid in (("run", "7:a"), ("checks", "8:a"), ("review", "2:a"), ("ended", "9:a")):
            self.state["items"][key] = {"key": key, "stage": "build", "chat": {"vibe": True}, "vibe": {"pid": pid}}
        with unittest.mock.patch.object(ap, "pid_alive", lambda tok: tok != "9:a"):
            self.assertEqual(ap.chats_open(self.state), 4)

    def test_a_program_that_linux_ended_is_told_once_and_at_once(self):
        self.look(kills=2)  # the first look has nothing to compare with
        self.assertEqual(self.notes(), [])
        self.look(kills=3)
        self.look()
        self.assertEqual(len(self.notes()), 1)
        self.assertIn("Linux ended 1 program(s)", self.notes()[0])
        self.look(later=300)
        self.assertEqual([line["ended"] for line in self.lines()], [0, 1, 0])  # a line at once, which counts it once
        text = ap.memory_log().summary(self.lines())
        self.assertRegex(text, r"\n  \S+ \S+: 1 ended, given 16.0 GB, used 7.0 GB$")

    def test_after_a_restart_every_program_ended_since_then_is_new(self):
        self.look(kills=5)
        self.look(kills=5, boot="bbbb")
        self.assertIn("Linux ended 5 program(s)", self.notes()[0])

    def test_a_computer_without_numbers_saves_nothing(self):
        self.pc.numbers = None
        ap.log_memory(self.state)
        self.assertEqual((ap.DISK.read(self.path), self.state.get("memoryLog")), ("", None))

    def test_a_failed_reading_gives_one_note_and_the_tick_goes_on(self):
        def broken(folder):
            raise OSError("no /proc")

        self.pc.memory_numbers = broken
        with unittest.mock.patch.multiple(ap, start_next=lambda s: None, track_away=lambda s: None):
            ap._tick.update(early=False)
            ap.tick(self.state, False, {})
            ap.tick(self.state, False, {})
        self.assertEqual([t for t in (line["text"] for line in self.state["inbox"]) if "memory log" in t],
                         ["The memory log failed, so a program that Linux ends may go unseen: OSError('no /proc')"])


class FileTests(unittest.TestCase):
    def setUp(self):
        base.make_folders()
        self.log = ap.memory_log()
        self.path = ap.os.path.join(ap.HOME, "memory.csv")
        ap.DISK.write(self.path, "")

    def line(self, n):
        return self.log.row(f"2027-01-02 {n:05}", {**NUMBERS, "used": n * 2**20}, n, 1)

    def test_a_full_file_loses_the_older_half(self):
        with unittest.mock.patch.object(self.log, "MAX_BYTES", len(self.log.HEADER) + 10 * len(self.line(0))):
            for n in range(11):
                self.log.add(ap.DISK, self.path, self.line(n))
        text = ap.DISK.read(self.path)
        self.assertTrue(text.startswith(self.log.HEADER))
        self.assertEqual([s["used_mb"] for s in self.log.samples(text)], [5, 6, 7, 8, 9, 10])

    def test_the_script_reads_the_file_from_a_day_on(self):
        with tempfile.TemporaryDirectory() as home:
            with open(os.path.join(home, self.log.FILE), "w", encoding="utf-8") as f:
                f.write(self.log.HEADER + self.line(1).replace("2027-01-02", "2027-01-01") + self.line(2))
            for since, said in (([], "2 lines"), (["--since", "2027-01-02"], "1 lines"),
                                (["--since", "2027-01-03"], "No memory lines")):
                out = io.StringIO()
                with unittest.mock.patch.dict(os.environ, RS_AUTOPILOT_HOME=home), contextlib.redirect_stdout(out):
                    self.assertEqual(self.log.main(since), 0)
                self.assertTrue(out.getvalue().startswith(said), out.getvalue())

    def test_the_summary(self):
        for n in range(1, 21):
            self.log.add(ap.DISK, self.path, self.line(n * 1024))
        found = self.log.samples(ap.DISK.read(self.path) + "2027-01-02 cut off,16\n")
        text = self.log.summary(found)
        self.assertIn("20 lines, 2027-01-02 01024 to 2027-01-02 20480", text)
        self.assertRegex(text, r"used GB +11\.0 +20\.0 +20\.0")
        self.assertIn("Least free disk: 13.0 GB", text)
        self.assertIn("Most chats and runs open: 20480", text)
        self.assertIn("Programs Linux ended for lack of memory: 20\n", text)
        self.assertEqual(len(text.split("memory: 20\n")[1].splitlines()), 20)  # each time


if __name__ == "__main__":
    unittest.main()
