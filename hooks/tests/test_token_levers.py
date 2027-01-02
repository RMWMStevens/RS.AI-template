"""Tests for scripts/token-levers.py, on made-up cache numbers."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
import unittest.mock
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "token-levers.py"


def load():
    spec = importlib.util.spec_from_file_location("token_levers", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        spec.loader.exec_module(module)
    return module, out.getvalue(), err.getvalue()


class TokenLeversTests(unittest.TestCase):
    def test_import_runs_no_measurement(self):
        _module, out, err = load()

        self.assertEqual((out, err), ("", ""))

    def test_a_call_that_already_uses_the_five_minute_cache_has_no_prospective_saving(self):
        module, _, _ = load()

        self.assertEqual(module.cache_lever(1000, 2000, 1, True, 3.0, 0.3), (0.0, 0.0))

    def test_the_cache_costs_with_and_without_a_gap(self):
        module, _, _ = load()
        write, read, price, cached = 1000, 2000, 3.0, 0.3

        one_hour, five_minute = module.cache_lever(write, read, 0, False, price, cached)
        self.assertAlmostEqual(one_hour, (write * 2 * price + read * cached) / 1e6)
        self.assertAlmostEqual(five_minute, (write * 1.25 * price + read * cached) / 1e6)

        one_hour, five_minute = module.cache_lever(write, read, 0, True, price, cached)
        self.assertAlmostEqual(one_hour, (write * 2 * price + read * cached) / 1e6)
        self.assertAlmostEqual(five_minute, (write + read) * 1.25 * price / 1e6)

    def test_main_with_mixed_cache_calls_counts_only_eligible_gaps(self):
        module, _, _ = load()
        records = []
        for number, short in enumerate((0, 0, 1000)):
            records.append({"type": "assistant", "timestamp": f"2026-01-01T00:{number * 10:02d}:00",
                            "message": {"id": f"call-{number}", "model": "test-model", "content": [], "usage": {
                                "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 2000,
                                "cache_creation": {"ephemeral_5m_input_tokens": short}, "output_tokens": 10}}})
        with tempfile.TemporaryDirectory() as home:
            chat = Path(home) / ".claude" / "projects" / "project" / "chat.jsonl"
            chat.parent.mkdir(parents=True)
            chat.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
            work = unittest.mock.Mock()
            work.kind.return_value = "build"
            out = io.StringIO()
            with unittest.mock.patch.object(module.pathlib.Path, "home", return_value=Path(home)), \
                    unittest.mock.patch.object(module.pathlib.Path, "open",
                                               unittest.mock.mock_open(read_data=chat.read_text(encoding="utf-8"))), \
                    unittest.mock.patch.object(module.usage, "Work", return_value=work), \
                    unittest.mock.patch.object(module.usage, "chat_of", return_value="chat"), \
                    unittest.mock.patch.object(module.usage, "price_for", return_value=(3.0, 15.0, 0.3)), \
                    unittest.mock.patch.object(module.sys, "argv", ["token-levers.py", "14"]), \
                    contextlib.redirect_stdout(out):
                module.main()

        self.assertIn("gaps over 5 min 1,", out.getvalue())

    def measure(self, chats, prices=(3.0, 15.0, 0.3)):
        """main() over these {file name: records}, in a temp home of one folder per call; returns what it printed.
        The kind of a chat is its file name."""
        module, _, _ = load()
        work = unittest.mock.Mock()
        work.kind.side_effect = lambda chat: chat
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as home:
            folder = Path(home) / ".claude" / "projects" / "project"
            folder.mkdir(parents=True)
            for name, records in chats.items():
                (folder / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
            with unittest.mock.patch.object(module.pathlib.Path, "home", return_value=Path(home)), \
                    unittest.mock.patch.object(module.usage, "Work", return_value=work), \
                    unittest.mock.patch.object(module.usage, "price_for", return_value=prices), \
                    unittest.mock.patch.object(module.sys, "argv", ["token-levers.py", "14"]), \
                    contextlib.redirect_stdout(out):
                module.main()
        return out.getvalue()

    def chat(self):
        """One call with a tool, its result, and the reply after it."""
        usage = {"cache_creation_input_tokens": 1000, "cache_read_input_tokens": 2000, "output_tokens": 10}
        tool = {"type": "tool_use", "id": "tool-1", "name": "Read", "input": {"file_path": "a.py"}}
        result = {"type": "tool_result", "tool_use_id": "tool-1", "content": "x" * 36000}
        return [{"type": "assistant", "timestamp": "2026-01-01T00:00:00",
                 "message": {"id": "call-1", "model": "test-model", "content": [tool], "usage": usage}},
                {"type": "user", "message": {"content": [result]}},
                {"type": "assistant", "timestamp": "2026-01-01T00:01:00",
                 "message": {"id": "call-2", "model": "test-model", "content": [], "usage": usage}}]

    def test_a_model_without_a_price_is_named(self):
        with self.assertRaises(SystemExit) as stopped:
            self.measure({"chat": self.chat()}, prices=None)
        self.assertIn("no price for test-model", str(stopped.exception))

    def test_a_chat_that_only_copies_replies_is_left_out_and_counts_no_result_twice(self):
        once = self.measure({"first": self.chat()})
        twice = self.measure({"first": self.chat(), "second": self.chat()})
        kinds = [line for line in twice.splitlines() if line.startswith(("first:", "second:"))]
        self.assertEqual(len(kinds), 1, twice)
        tools = [line for line in once.splitlines() if line.startswith("   tools ")]
        self.assertEqual([line for line in twice.splitlines() if line.startswith("   tools ")], tools)


if __name__ == "__main__":
    unittest.main()
