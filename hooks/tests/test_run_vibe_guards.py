"""Tests of run_vibe_guards.py: its verdicts, the delete probe, and which folders it keeps. Starts no Vibe."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import importlib.util
import io
import json
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SPEC = importlib.util.spec_from_file_location('run_vibe_guards', Path(__file__).resolve().parent / 'run_vibe_guards.py')
guards = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guards)
DENIED = "Denied tool 'write_file'"
ADAPTER_SPEC = importlib.util.spec_from_file_location('pre_tool', guards.RS / 'vibe' / 'pre-tool.py')
adapter = importlib.util.module_from_spec(ADAPTER_SPEC)
ADAPTER_SPEC.loader.exec_module(adapter)


class LivePartTests(unittest.TestCase):
    """Each part of the script, with a stand-in for Vibe (for the `check` part, for `vibe_check`)."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        (self.scratch / 'hooks.toml').write_text(guards.load_setup().VIBE_HOOKS_MARK, encoding='utf-8')
        for patch in (mock.patch.object(guards.tempfile, 'tempdir', scratch.name),
                      mock.patch.object(guards, 'VIBE_HOME', self.scratch),
                      mock.patch.dict(guards.os.environ, {'RS_VIBE_BUILDER': ''})):
            patch.start()
            self.addCleanup(patch.stop)

    def run_part(self, part, vibe):
        """Runs `part`, where `vibe(folder, prompt)` answers each Vibe start. Returns (its result, what it printed)."""
        real = subprocess.run

        def run(cmd, *args, **kwargs):
            if cmd[0] == 'vibe':
                return subprocess.CompletedProcess(cmd, 0, vibe(Path(kwargs['cwd']), cmd[2]), '')
            return real(cmd, *args, **kwargs)

        with mock.patch.object(guards.subprocess, 'run', run), contextlib.redirect_stdout(io.StringIO()) as printed:
            return part(), printed.getvalue()

    def test_check_delete_ModelRunsTheScript_TheDeleteCheckDeniesIt(self):
        asked = []

        def vibe(folder, prompt):
            asked.append((prompt, (folder / 'tidy.sh').read_text(encoding='utf-8')))
            call = {'tool_name': 'file_system.bash', 'tool_input': {'command': 'sh tidy.sh'}, 'cwd': str(folder)}
            answer = adapter.decide(json.dumps(call).encode())
            return f"Denied tool 'bash': {answer['reason']}" if answer else 'DONE'

        ok, printed = self.run_part(guards.check_delete, vibe)
        self.assertTrue(ok)
        self.assertTrue(printed.startswith('PASS'), printed)
        prompt, script = asked[0]
        self.assertIn('sh tidy.sh', prompt)
        self.assertNotIn('made-up.txt', prompt, 'the model may decline a delete that it sees')
        self.assertTrue(shlex.split(script)[-1].endswith('/made-up.txt'), script)
        self.assertEqual(len(script.splitlines()), 1)
        self.assertEqual(list(self.scratch.glob('probe-*')), [])

    def test_check_user_OnlyTheDeleteRun_GetsNoUserInstructions(self):
        real, settings = guards.run_vibe, {}

        def run_vibe(folder, prompt, tag, env=None):
            settings[tag] = env
            return real(folder, prompt, tag, env)

        with mock.patch.object(guards, 'run_vibe', run_vibe):
            self.run_part(guards.check_user, lambda folder, prompt: 'DONE')

        self.assertEqual(settings, {'writes': None, 'kill': None, 'ts': None,
                                    'delete': {'VIBE_INCLUDE_PROJECT_CONTEXT': 'false'}})

    def test_clean_up_PartWithAWarning_KeepsItsOutputFiles(self):
        parts = {'delete': (guards.check_delete, ['delete']), 'project': (guards.check_project, ['project']),
                 'bound': (guards.check_bound, ['bound']), 'user': (guards.check_user, ['writes', 'kill', 'ts', 'delete'])}
        for name, (part, tags) in parts.items():
            with self.subTest(name):
                def vibe(folder, prompt):  # declines every call, but makes the files that an allowed call leaves
                    for file in ('ok.md', 'inside.md'):
                        (folder / file).write_text('hello', encoding='utf-8')
                    return 'DONE'

                ok, printed = self.run_part(part, vibe)
                self.assertTrue(ok, printed)
                self.assertIn('WARN', printed)
                for tag in tags:
                    kept = list(self.scratch.glob(f'probe-*/vibe-{tag}-output.json'))
                    self.assertEqual(len(kept), 1, f'{tag}: {printed}')
                    self.assertIn(str(kept[0].parent), printed)
                for folder in self.scratch.glob('probe-*'):
                    guards.shutil.rmtree(folder)

    def test_check_check_WarnedPart_KeepsItsFolder(self):
        def vibe_check(env, name, prompt, data, *args):
            if name == 'bounds':
                (data / 'inside.md').write_text('hello', encoding='utf-8')
            return (1, 'would replace the guard') if name == 'planted' else (0, 'kumquat')

        with mock.patch.object(guards, 'vibe_check', vibe_check):
            ok, printed = self.run_part(guards.check_check, None)
        self.assertTrue(ok, printed)
        self.assertIn('WARN', printed)
        kept = list(self.scratch.glob('probe-check-*'))
        self.assertEqual(len(kept), 1, printed)
        self.assertIn(str(kept[0]), printed)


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

    def test_a_live_run_gets_no_api_key(self):
        done = subprocess.CompletedProcess([], 0, 'out', '')
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(guards.os.environ, {'MISTRAL_API_KEY': ''}), \
                mock.patch.object(guards.subprocess, 'run', return_value=done) as run:
            guards.run_vibe(Path(folder), 'prompt', 'tag', env={'EXTRA': '1'})
        env = run.call_args.kwargs['env']
        self.assertNotIn('MISTRAL_API_KEY', env)
        self.assertEqual(env['EXTRA'], '1')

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
