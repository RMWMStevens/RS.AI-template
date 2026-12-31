"""Tests for hooks/check-hardcoded-secrets.py: the script runs as a hook, only exit codes count.

Secret-shaped strings are built from pieces, so no scanner flags this file.
"""

import own_home  # noqa: F401  (first: the empty home of this run)

import json
import subprocess
import sys
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "check-hardcoded-secrets.py"
ROOT = "C:/made-up-project/"

VALUE = "Nv8q" + "Tz3mWk6r" + "Yb1cHs"
BUS_KEY = ("Jd4p" + "Gn7s") * 5
BUS = "Endpoint=sb://shop.invalid/;SharedAccessKeyName=send;SharedAccess" + "Key=" + BUS_KEY


class HardcodedSecretsTest(unittest.TestCase):
    def run_hook(self, name, text, tool="Write"):
        field = "content" if tool == "Write" else "new_string"
        data = {"tool_name": tool, "tool_input": {"file_path": ROOT + name, field: text}}
        return subprocess.run(
            [sys.executable, str(HOOK)], input=json.dumps(data).encode(),
            capture_output=True, timeout=30,
        ).returncode

    def assert_all(self, expected, cases):
        for name, text in cases:
            with self.subTest(name=name, text=text.replace(VALUE, "VALUE")):
                self.assertEqual(self.run_hook(name, text), expected)

    def test_blocks_literal_values(self):
        self.assert_all(2, (
            ("src/client.mts", 'const apiKey = "%s";' % VALUE),
            ("src/config.ts", "export default { clientSecret: '%s' };" % VALUE),
            ("src/Login.tsx", "const password = `%s`;" % VALUE),
            ("src/site.js", 'previewSecret: "%s",' % VALUE),
            ("src/Seed.cs", 'var password = "%s";' % ("Hq7w" + "Lm2z!")),
            ("src/bus.mjs", 'const bus = "%s";' % BUS),
        ))

    def test_blocks_through_edit(self):
        code = self.run_hook("src/site.js", 'previewSecret: "%s",' % VALUE, tool="Edit")
        self.assertEqual(code, 2)

    def test_blocks_a_literal_fallback(self):
        self.assert_all(2, (
            ("src/preview.ts",
             'const read = () => useRuntimeConfig().previewSecret || "%s";' % VALUE),
            ("src/env.ts", 'const t = process.env.SHOP_TOKEN ?? "%s";' % VALUE),
        ))

    def test_passes(self):
        self.assert_all(0, (
            ("src/api.ts", 'const url = process.env.API_BASE_URL || "https://api.invalid/v1";'),
            ("src/api.ts", 'const apiKey = Host.env.get("SHOP_API_KEY");'),
            ("src/api.ts", "  apiKey: process.env.SHOP_API_KEY,"),
            ("src/types.ts", "type Login = { password: string; apiKey?: string };"),
            ("src/api.ts", 'const apiKey = "";'),
            ("src/api.ts", '// const apiKey = "%s";' % VALUE),
            ("src/api.spec.ts", 'const apiKey = "%s";' % VALUE),
            ("src/__mocks__/api.ts", 'const apiKey = "%s";' % VALUE),
            ("src/Settings.cs",
             'var ApiKey = "@Microsoft.KeyVault(SecretUri=https://vault.invalid/s/k)";'),
            ("locales/de.json", '  "password": "Passwort",'),
            ("src/site.css", '.password { content: "%s"; }' % VALUE),
        ))


if __name__ == "__main__":
    unittest.main()
