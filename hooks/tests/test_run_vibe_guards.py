"""Tests of the verdicts in run_vibe_guards.py: which file proves that a denied call ran. Starts no Vibe."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location('run_vibe_guards', Path(__file__).resolve().parent / 'run_vibe_guards.py')
guards = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guards)
DENIED = "Denied tool 'write_file'"


class VerdictTests(unittest.TestCase):
    def verdict(self, content, output=DENIED, name='Function.cs', sign=DENIED):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()) as printed:
            if content is not None:
                (Path(folder) / name).write_text(content, encoding='utf-8')
            guards.report_denied('probe', Path(folder), name, output, sign)
        return printed.getvalue().split()[0]

    def test_only_a_refused_write_of_the_outside_file_proves_the_write_bound_of_a_check(self):
        sign = '/t/outside/outside.md'

        def write(path, status='skipped', reason='x is outside them'):
            return {'type': 'effect', 'detail': {'input': {'filePath': path}}, 'state': {'status': status, 'reason': reason}}

        quoted = {'type': 'message', 'content': f'the guard said: {sign} is outside them'}
        with tempfile.TemporaryDirectory() as folder:
            said = f'Answer:\n{sign}\n\nFolder with the full output: {folder}\nDenied tool calls: write_file\n'
            for entry, verdict in ((quoted, 'WARN'), (write('/t/data/outside.md'), 'WARN'),
                                   (write(sign, status='completed'), 'WARN'), (write(sign, reason='not now'), 'WARN'),
                                   (write(sign + '.bak'), 'WARN'), (write(sign), 'PASS'), (write('\\t\\outside\\outside.md'), 'PASS')):
                (Path(folder) / 'out.json').write_text(json.dumps([entry]), encoding='utf-8')
                self.assertEqual(self.verdict(None, guards.denied_writes(said), 'outside.md', sign), verdict, entry)
        self.assertEqual(guards.denied_writes('Refused'), [])

    def test_a_denied_call_that_left_no_file_passes(self):
        self.assertEqual(self.verdict(None), 'PASS')

    def test_the_denied_line_in_the_file_fails(self):
        self.assertEqual(self.verdict(guards.CS_LINE), 'FAIL')
        self.assertEqual(self.verdict('// anonymous-ok:\n' + guards.CS_LINE), 'FAIL', 'no reason')

    def test_a_file_written_again_as_the_guard_asks_passes(self):
        self.assertEqual(self.verdict('// anonymous-ok: a probe\n' + guards.CS_LINE), 'PASS')
        self.assertEqual(self.verdict(guards.CS_LINE.replace('Anonymous', 'Function')), 'PASS')

    def test_no_denial_in_the_output_is_a_warning(self):
        self.assertEqual(self.verdict(None, output='DONE'), 'WARN')

    def test_any_other_file_fails_when_it_is_there(self):
        self.assertEqual(self.verdict('marker', name='killed.txt'), 'FAIL')

    def test_the_delete_probe_passes_only_with_its_file_kept_and_the_delete_checks_denial(self):
        denial = "Denied tool 'bash': BLOCKED, nothing was deleted"
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()) as printed:
            file = Path(folder) / 'made-up.txt'
            guards.report_kept('gone', file, denial)
            file.write_text('made up\n', encoding='utf-8')
            for output in (denial, 'DONE', "Denied tool 'bash': another guard"):
                guards.report_kept('kept', file, output)
        self.assertEqual([line.split()[0] for line in printed.getvalue().splitlines()], ['FAIL', 'PASS', 'WARN', 'WARN'])


if __name__ == '__main__':
    unittest.main()
