"""Tests for hooks/check-hardcoded-secrets.py: the script runs as a hook, only exit codes count.

Secret-shaped strings are built from pieces, so no scanner flags this file.
"""

import own_home  # noqa: F401  (first: the empty home of this run)

import importlib.util
import json
import subprocess
import sys
import time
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
            ("src/Contest.cs", 'ClientSecret = "%s";' % VALUE),
            ("hooks/tests/_repo_/src/App/appsettings.json", json.dumps({"Storage": BUS})),
            ("src/bus.mjs", 'const bus = "%s";' % BUS),
        ))

    def test_assignment_with_separators_or_earlier_quotes_blocks(self):
        self.assert_all(2, (
            ("src/App/appsettings.json", json.dumps({"Auth:ApiKey": VALUE})),
            ("src/App/appsettings.json", json.dumps({"x-api-key": VALUE})),
            ("src/App/appsettings.json", json.dumps({"ConnectionStrings:DbPassword": VALUE})),
            ("src/client.ts", "{ 'x-api-key': '%s' }" % VALUE),
            ("pipelines/build.yml", 'run: app --api-key="%s"' % VALUE),
            ("src/Login.tsx", "<p>Don't</p><Foo apiKey=\"%s\" />" % VALUE),
            ("src/Path.cs", 'var p = @"C:\\tmp\\"; var apiKey = "%s";' % VALUE),
            ("src/client.ts", 'const r = /"/; const apiKey = "%s";' % VALUE),
            ("src/client.ts", 'x(); // apiKey = "%s";' % VALUE),
        ))

    def test_test_file_pattern_uses_case_and_test_suffix(self):
        self.assert_all(0, (
            ("src/Shop/CartTests.cs", 'ClientSecret = "%s";' % VALUE),
            ("src/Shop.IntegrationTests/CartTests.cs", 'ClientSecret = "%s";' % VALUE),
        ))
        self.assert_all(2, (
            ("src/lib.tests/Login.cs", 'ClientSecret = "%s";' % VALUE),
            ("tests/Foo.Spec.ts", 'const clientSecret = "%s";' % VALUE),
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
            ("src/Test.cs", 'ClientSecret = "%s";' % VALUE),
            ("src/__mocks__/api.ts", 'const apiKey = "%s";' % VALUE),
            ("src/Settings.cs",
             'var ApiKey = "@Microsoft.KeyVault(SecretUri=https://vault.invalid/s/k)";'),
            ("locales/de.json", '  "password": "Passwort",'),
            ("src/site.css", '.password { content: "%s"; }' % VALUE),
        ))

    def test_hyphenated_password_is_not_a_ui_label(self):
        self.assert_all(2, (
            ("locales/de.json", '{"password": "correct-horse-battery"}'),
        ))

    def test_python_literals_and_fallbacks(self):
        self.assert_all(2, (
            ("src/settings.py", 'API_KEY = "%s"' % VALUE),
            ("src/settings.py", 'token: Optional[str] = "%s"' % VALUE),
            ("src/settings.py", 'k = os.getenv("API_KEY") or "%s"' % VALUE),
            ("src/settings.py", 'k = os.environ.get(\n    "API_KEY",\n    "%s",\n)' % VALUE),
            ("src/settings.py", 'def connect(token: Optional[Union[str, None]] = "%s"):' % VALUE),
        ))
        self.assert_all(0, (
            ("src/settings.py", 'token = os.getenv("API_KEY")'),
            ("src/settings.py", 'token = f"{user_id}:{stamp}"'),
            ("src/settings.py", 'if token == "abcdefgh":\n    pass'),
            ("src/settings.py", 'pwd = os.environ.get("PWD", "/tmp")'),
            ("src/test_settings.py", 'token = "%s"' % VALUE),
            ("src/settings_test.py", 'token = "%s"' % VALUE),
            ("src/conftest.py", 'token = "%s"' % VALUE),
            ("src/tests/test_settings.py", 'token = "%s"' % VALUE),
        ))
        self.assert_all(2, (("src/latest.py", 'token = "%s"' % VALUE),))

    def test_python_env_str_default_literals(self):
        self.assert_all(2, (
            ("src/settings.py", 'k = env.str("API_KEY", "%s")' % VALUE),
            ("src/settings.py", 'k = env.str("API_KEY", default="%s")' % VALUE),
            ("src/settings.py", 'k = self.env.str("API_KEY", "%s")' % VALUE),
            ("src/settings.py", 'k = self.env.str("API_KEY", default="%s")' % VALUE),
        ))
        self.assert_all(0, (
            ("src/settings.py", 'k = other.str("API_KEY", "%s")' % VALUE),
            ("src/settings.py", 'k = other.str("API_KEY", default="%s")' % VALUE),
        ))

    def test_python_call_arguments_are_not_literal_values(self):
        self.assert_all(0, (
            ("src/settings.py", 'password = getpass.getpass("Password: ")'),
            ("src/settings.py", 'token = keyring.get_password("my-service", "my-username")'),
            ("src/settings.py", 'token = load_secret("prod-db-main")'),
            ("src/settings.py", 'password = os.environ.get("DB_PASS") or sys.exit("Set DB_PASS first")'),
            ("src/settings.py", 'print("key", "some_long_text9")'),
            ("src/settings.py", 'parser.add_argument("password", help="the one you use")'),
        ))
        self.assert_all(2, (
            ("src/settings.py", 'password = Field("%s")' % VALUE),
            ("src/settings.py", 'k = config("API_KEY", "%s")' % VALUE),
        ))

    def test_python_function_wrappers_are_not_literals(self):
        self.assert_all(0, (
            ("src/settings.py", 'token = f("some_setting_name")'),
            ("src/settings.py", 'token = b("some_setting_name")'),
        ))

    def test_python_sync_quoted_wrapper_arguments_are_reported(self):
        spec = importlib.util.spec_from_file_location("secret_hook_sync", HOOK)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        for line in (f'token = f("{VALUE}")', f'token = b("{VALUE}")',
                     'password = f("literal secret")', f'password: "{VALUE}"'):
            with self.subTest(line=line):
                self.assertEqual([hit[0] for hit in hook.find_violations(line, "python")], [1])
        self.assertEqual(hook.find_violations("token = f(value)", "python"), [])

    def test_python_sync_method_receivers_and_fragments_are_reported(self):
        spec = importlib.util.spec_from_file_location("secret_hook_receivers", HOOK)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        cases = (
            (f'token = b64decode("{VALUE}").decode()', 1),
            (f'token = b64decode("{VALUE}").get()', 1),
            (f'password = str("{VALUE}").strip()', 1),
            (f'print "x"\ntoken = f("{VALUE}")', 2),
            (f'print "x"\ntoken = other = f("{VALUE}")', 2),
            (f'print "x"\ntoken = f("{VALUE}", password="x") +', 2),
        )
        for text, line in cases:
            with self.subTest(text=text.replace(VALUE, "VALUE")):
                self.assertEqual([hit[0] for hit in hook.find_violations(text, "python")], [line])
                self.assertEqual(hook.find_violations(text, "python-write"), [])
        for line in ('token = f(value)', f'token == "{VALUE}"', f'token = f"{VALUE}"',
                     f'token = rf"{VALUE}"', f'token = f"""{VALUE}"""',
                     f'token = f(value); password == "{VALUE}"',
                     f'token = f(value); other = "{VALUE}"',
                     f'token = f(value) == "{VALUE}"',
                     f'token = f(value) == "{VALUE}" +',
                     f'token = f(value) is "{VALUE}" +',
                     f'token = f(value) not in ("{VALUE}") +',
                     f'token = f("{VALUE}", password="x") == value +'):
            with self.subTest(expression=line.replace(VALUE, "VALUE")):
                self.assertEqual(hook.find_violations('print "x"\n' + line, "python"), [])

    def test_python_sync_fragment_comparisons_keep_siblings(self):
        spec = importlib.util.spec_from_file_location("secret_hook_comparisons", HOOK)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        cases = (
            f'token = f("{VALUE}") + (value == other) +',
            f'token = f("{VALUE}") + (value == other)',
            f'token = f("{VALUE}") + # value == other',
            f'token = f("{VALUE}") + password = value == other',
        )
        for line in cases:
            with self.subTest(line=line.replace(VALUE, "VALUE")):
                self.assertEqual(
                    hook.find_violations('print "x"\n' + line, "python"),
                    [(2, "literal secret value", "token")],
                )

    def test_python_sync_fragments_keep_assignment_context(self):
        spec = importlib.util.spec_from_file_location("secret_hook_context", HOOK)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        short = "Zv7q" + "L"
        cases = (
            f'password = token = f("{short}") +',
            f'password = token = f("{short}")',
            f'password = f(value, token="{short}") +',
            f'password = f(value, token="{short}")',
        )
        for line in cases:
            with self.subTest(line=line):
                self.assertEqual(
                    hook.find_violations('print "x"\n' + line, "python"),
                    [(2, "literal secret value", "password")],
                )

    def test_python_write_quoted_wrapper_arguments_pass(self):
        spec = importlib.util.spec_from_file_location("secret_hook_write", HOOK)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        self.assertEqual(hook.find_violations(f'token = f("{VALUE}")', "python-write"), [])

    def test_python_write_non_assignments_pass(self):
        self.assert_all(0, (
            ("src/settings.py", 'found = line.startswith("password=") or line.startswith("x")'),
            ("src/settings.py", 'class Password:\n    "Holds one password."'),
            ("src/settings.py", 'def get_token():\n    "Returns the token."'),
            ("src/settings.py", 'def connect(password: str, host="localhost"):'),
            ("src/settings.py", 'def login(token: str, mode="production"):'),
            ("src/settings.py", 'if token: kind = "production"'),
            ("src/settings.py", 'f(lambda token: token, name="production")'),
        ))

    def test_python_line_matches_block_in_both_modes(self):
        spec = importlib.util.spec_from_file_location("secret_hook_lines", HOOK)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        cases = (
            f'cmd = "export TOKEN=\'{VALUE}\'"',
            f'conn = "host=x password=\'{VALUE}\'"',
            f'run("login --password=\'{VALUE}\'")',
            f'"""\npassword = "{VALUE}"\n"""',
            f'def f():\n    """\n    API_KEY="{VALUE}"\n    """',
            f'lambda token="{VALUE}": token',
            f'class A(B, token="{VALUE}"):\n    pass',
            f'match value:\n    case A(token="{VALUE}"):\n        pass',
        )
        for kind in ("python", "python-write"):
            for text in cases:
                with self.subTest(kind=kind, text=text.replace(VALUE, "VALUE")):
                    self.assertTrue(hook.find_violations(text, kind))

    def test_name_and_value_pairs_stay_inside_their_object(self):
        password = "Wi" + "nterTime7!"
        self.assert_all(2, (
            ("settings.yml", 'env:\n  - name: DB_PASSWORD\n    value: "%s"\n' % password),
            ("settings.yml", 'variables:\n  name: apiKey\n  value: "%s"\n' % VALUE),
            ("settings.yaml", 'env:\n  - value: %s\n    name: API_KEY\n' % VALUE),
            ("settings.json", '{"adminPassword": {"value": "%s"}}' % password),
            ("settings.json", '{"Auth:ApiKey": {"value": "%s"}}' % VALUE),
            ("settings.ts", "const row = { key: 'client_secret', value: '%s' };" % VALUE),
            ("settings.ts", "const row = { key: 'x-api-key', value: '%s' };" % VALUE),
        ))
        self.assert_all(0, (
            ("settings.yml", 'env:\n  - name: API_KEY\n  - name: HOST\n    value: %s\n' % VALUE),
            ("settings.yml", 'env:\n  - name: API_KEY\n    valueFrom:\n      secretKeyRef:\n        name: shop-secrets\n'),
            ("settings.yml", 'name: password\nspec:\n  value: %s\n' % VALUE),
            (".env", 'name=API_KEY\nvalue=%s\n' % VALUE),
        ))

    def test_pair_reports_the_value_line_once(self):
        spec = importlib.util.spec_from_file_location("secret_hook", HOOK)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        password = "Wi" + "nterTime7!"
        content = 'env:\n  - name: DB_PASSWORD\n    value: "%s"\n' % password
        self.assertEqual(hook.find_violations(content, "yaml"), [(3, "literal secret value", "DB_PASSWORD")])

    def test_quotes_and_safe_reads_are_read_by_value(self):
        self.assert_all(2, (
            ("src/login.ts", "const password = \"Pa'ssw0rd2026\";"),
            ("src/login.ts", '{ apiKey: "%s", host: process.env.HOST }' % VALUE),
            ("src/login.ts", 'const secret = "export TOKEN=\'%s\'";' % VALUE),
        ))
        self.assert_all(0, (
            ("settings.yml", "apiKey: 'process.env.API_KEY'"),
            ("settings.env", "API_KEY=process.env.API_KEY"),
        ))

    def test_python_stays_out_of_the_shared_kind_reader(self):
        spec = importlib.util.spec_from_file_location("secret_hook_kind", HOOK)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        self.assertIsNone(hook.kind_of("projects/server/tool.py"))

    def test_long_inputs_stay_linear(self):
        cases = (
            ("src/blob.ts", 'const blob = "' + "a1" * 20_000 + '";'),
            ("src/rows.json", "[" + '{"name":"Host","value":"abc"},' * 5_000 + "{}]"),
            ("src/empty.py", 'token="", ' * 3_000),
        )
        started = time.monotonic()
        self.assert_all(0, cases)
        self.assertLess(time.monotonic() - started, 5)

    def test_python_sync_long_input_stays_linear(self):
        spec = importlib.util.spec_from_file_location("secret_hook_sync_long", HOOK)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        started = time.monotonic()
        self.assertEqual(hook.find_violations('token="", ' * 3_000, "python"), [])
        self.assertLess(time.monotonic() - started, 1)


if __name__ == "__main__":
    unittest.main()
