"""A hook gets its input as UTF-8. Under `python -I` on Windows, text on stdin is read in the code page of the PC instead, so
a name such as `Łódź` would come in wrong, or stop the hook."""
import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent
CODE = "public class A {\n    [Function(\"x\")]\n    public void Run([HttpTrigger(AuthorizationLevel.Anonymous, \"get\")] object r) { }\n}\n"


def run(hook, data, *args):
    p = subprocess.run([sys.executable, "-I", str(HOOKS / hook), *args], input=json.dumps(data, ensure_ascii=False).encode("utf-8"), capture_output=True)
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace")


class HookInputTests(unittest.TestCase):
    def test_no_hook_reads_its_input_as_text(self):
        files = [*HOOKS.glob("*.py"), *(HOOKS.parent / "scripts/autopilot/hooks").glob("*.py"), HOOKS.parent / "scripts/statusline_body.py"]
        for file in files:
            text = file.read_text(encoding="utf-8")
            if "sys.stdin.reconfigure(encoding=" not in text:
                self.assertIsNone(re.search(r"json\.load\(sys\.stdin\)|sys\.stdin\.read\(", text), file.name)

    def test_a_write_with_other_letters_is_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            data = {"tool_name": "Write", "tool_input": {"file_path": os.path.join(folder, "Łódź.cs"), "content": CODE}}
            code, out = run("check-anonymous-endpoints.py", data)
        self.assertEqual(code, 2, out)

    def test_a_transcript_in_a_folder_with_other_letters_is_found(self):
        entry = {"type": "assistant", "message": {"usage": {"input_tokens": 300_000, "output_tokens": 5}}}
        with tempfile.TemporaryDirectory() as folder:
            transcript = Path(folder, "Łódź.jsonl")
            transcript.write_text(json.dumps(entry) + "\n", encoding="utf-8")
            code, out = run("check-fork-size.py", {"transcript_path": str(transcript), "tool_input": {"subagent_type": "fork"}})
        self.assertEqual(code, 2, out)


if __name__ == "__main__":
    unittest.main()
