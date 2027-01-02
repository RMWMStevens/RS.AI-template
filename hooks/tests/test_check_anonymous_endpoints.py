"""Independent cases for the template's anonymous-endpoint check."""

import own_home  # noqa: F401  (first: the empty home of this run)

import json
import os
import runpy
import unittest

HOOKS = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
run_check = runpy.run_path(os.path.join(HOOKS, "check-write-edit.py"))["run_check"]
TRIGGER = "[HttpTrigger(AuthorizationLevel.Anonymous)] HttpRequest req"


def run_hook(content, path="C:/sample/App/PublicEndpoint.cs", tool="Write"):
    field = "content" if tool == "Write" else "new_string"
    payload = json.dumps({"tool_name": tool, "tool_input": {"file_path": path, field: content}})
    return run_check(os.path.join(HOOKS, "check-anonymous-endpoints.py"), payload.encode())[0]


class AnonymousEndpointTests(unittest.TestCase):
    def test_real_triggers_block_including_capital_extensions(self):
        self.assertEqual(run_hook(TRIGGER), 2)
        self.assertEqual(run_hook(TRIGGER, "C:/sample/App/PublicEndpoint.CS"), 2)

    def test_health_names_and_reasons_pass(self):
        self.assertEqual(run_hook(TRIGGER, "C:/sample/App/HealthCheck.cs"), 0)
        self.assertEqual(run_hook(TRIGGER, "C:/sample/App/Healthcare.cs"), 2)
        self.assertEqual(run_hook(TRIGGER + " // anonymous-ok: public status page"), 0)
        self.assertEqual(run_hook("// anonymous-ok: public status page\n" + TRIGGER), 0)

    def test_a_reason_must_be_present_and_nearby(self):
        self.assertEqual(run_hook(TRIGGER + " // anonymous-ok:"), 2)
        self.assertEqual(run_hook("// anonymous-ok: public\n// another line\n" + TRIGGER), 2)

    def test_commented_triggers_pass_but_adjacent_code_blocks(self):
        for text in ("// " + TRIGGER, "/* " + TRIGGER + " */", " * " + TRIGGER):
            with self.subTest(text=text):
                self.assertEqual(run_hook(text), 0)
        for text in ("/* note */ " + TRIGGER, " * end */ " + TRIGGER,
                     'var marker = "//"; ' + TRIGGER, TRIGGER + " // explanation"):
            with self.subTest(text=text):
                self.assertEqual(run_hook(text), 2)

    def test_an_edit_reads_the_submitted_fragment(self):
        self.assertEqual(run_hook("// anonymous-ok: public\n" + TRIGGER, tool="Edit"), 0)
        self.assertEqual(run_hook(TRIGGER, tool="Edit"), 2)


if __name__ == "__main__":
    unittest.main()
