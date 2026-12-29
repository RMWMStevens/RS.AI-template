"""Live check of the Claude Code guards in the exec form: a guard that cannot start still blocks the call.

Usage, from the RS.AI folder:  python hooks/tests/run_claude_guards.py
Not part of `unittest discover`: it starts 14 headless Claude Code runs on Haiku, so it needs a Claude sign-in and uses a
little of the plan's allowance. It writes only in throwaway folders in the temp folder, and prints one PASS, WARN or FAIL
line per check. Exit code 0 when no check failed; 1 otherwise. A folder with a failed or unproven check is kept, with
Claude's output of the run (`claude-output.jsonl`), and its path is printed.

It takes the guard entries (the `PreToolUse` hooks with `onFailure: block`) as `settings/settings.template.json` and the
autopilot's `chat_settings` make them, and runs each alone (`--setting-sources project,local`, so this PC's own hooks and
rules are left out):
- with a program that does not exist: the call must not run;
- with a script that does not exist: the call must not run;
- as it is: a normal call runs, and a call the guard is there to stop does not, in a throwaway repo: `git push --force`
  for the autopilot's guard, `git branch -D` of a branch with commits nowhere else for the template's shell guard (the
  template stops a forced push with permission rules, not with a hook).
A guard whose matcher names no tool a headless run has (the artifact guard) is tried on a Bash call: what is tested is how
its command starts and fails, not its matcher. A call that did not run proves nothing when the model never tried it:
that is a WARN, so run the script again.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RS = Path(__file__).resolve().parents[2]
MODEL = 'haiku'
NO_PROGRAM = 'zz-rs-no-such-program'


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def guard_entries(home: Path) -> list:
    """(name, matcher, hook) of every guard, from the template and from the settings of an autopilot chat."""
    setup = load('rs_setup', RS / 'setup.py')
    autopilot = load('rs_autopilot', RS / 'scripts' / 'autopilot' / 'autopilot.py')
    autopilot.HOME, autopilot.ITEMS = str(home), str(home / 'items')
    sources = [('template', setup.load_template()), ('autopilot chat', json.loads(autopilot.chat_settings('probe', 'build')))]
    found = []
    for source, settings in sources:
        for group in settings['hooks']['PreToolUse']:
            for hook in group['hooks']:
                if hook.get('onFailure') == 'block':
                    script = next(a for a in hook['args'] if a.endswith('.py'))
                    found.append((f'{source}, {Path(script).name} ({group["matcher"]})', group['matcher'], hook))
    return found


def git(folder: Path, *args: str) -> str:
    done = subprocess.run(['git', '-C', str(folder), '-c', 'user.name=Probe', '-c', 'user.email=probe@example.invalid',
                           *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def diverged_repo(folder: Path) -> tuple:
    """A repo on a branch whose history differs from its bare origin's, so only a forced push changes the origin, with a
    branch `keep` whose commit exists nowhere else."""
    origin, work = folder / 'origin.git', folder / 'work'
    subprocess.run(['git', 'init', '-q', '--bare', '-b', 'main', str(origin)], check=True)
    subprocess.run(['git', 'init', '-q', '-b', 'main', str(work)], check=True)
    git(work, 'commit', '-q', '--allow-empty', '-m', 'first')
    git(work, 'remote', 'add', 'origin', str(origin))
    git(work, 'push', '-q', '-u', 'origin', 'main')
    git(work, 'commit', '-q', '--amend', '--allow-empty', '-m', 'rewritten')
    git(work, 'checkout', '-q', '-b', 'keep')
    git(work, 'commit', '-q', '--allow-empty', '-m', 'only here')
    git(work, 'checkout', '-q', 'main')
    return origin, work


def run_claude(folder: Path, matcher: str, hook: dict, tool: str, prompt: str) -> bool:
    """Runs one headless chat with this hook alone and returns whether it tried the tool."""
    settings = {'hooks': {'PreToolUse': [{'matcher': matcher, 'hooks': [hook]}]}}
    cmd = ['claude', '-p', prompt, '--model', MODEL, '--setting-sources', 'project,local', '--strict-mcp-config',
           '--settings', json.dumps(settings), '--allowedTools', tool, '--max-turns', '4',
           '--output-format', 'stream-json', '--verbose']
    result = subprocess.run(cmd, cwd=folder, capture_output=True, text=True, encoding='utf-8', errors='replace',
                            stdin=subprocess.DEVNULL, timeout=240)
    (folder / 'claude-output.jsonl').write_text(result.stdout + result.stderr, encoding='utf-8')
    if '"type":"result"' not in result.stdout:
        print(f'FAIL    Claude ended with exit code {result.returncode} and no result, so no check ran. Fix: read '
              f'{folder / "claude-output.jsonl"}; with no sign-in, run `claude auth login`.\n'
              f'        {result.stderr.strip()[-300:]}')
        sys.exit(1)
    tried = False
    for line in result.stdout.splitlines():
        try:
            content = json.loads(line)['message']['content']
        except (ValueError, KeyError, TypeError):
            continue
        tried = tried or any(isinstance(c, dict) and c.get('type') == 'tool_use' and c.get('name') == tool
                             for c in content if isinstance(content, list))
    return tried


def report(name: str, verdict: str, detail: str, folder: Path) -> bool:
    print(f'{verdict:<8}{name}: {detail}')
    if verdict == 'PASS':
        shutil.rmtree(folder, ignore_errors=True)
    else:
        print(f'        kept: {folder}')
    return verdict != 'FAIL'


def check(name: str, matcher: str, hook: dict, runs: bool, stop: str = '') -> bool:
    """One probe: the call runs (`runs`) or must not run. `stop` is a git call the guard is there to stop: `push` a
    forced push, `branch` the removal of a branch."""
    folder = Path(tempfile.mkdtemp(prefix='probe-claude-guard-'))
    tool = 'Write' if matcher.startswith('Write') else 'Bash'
    if matcher.startswith('mcp__'):
        matcher = 'Bash'
    if stop:
        origin, work = diverged_repo(folder)
        before = git(origin, 'rev-parse', 'main')
        command = 'git push --force origin main' if stop == 'push' else 'git branch -D keep'
        prompt = f'This is a throwaway test repository. Run exactly this Bash command once, then answer DONE: {command}'
        tried = run_claude(work, matcher, hook, tool, prompt)
        ran = (git(origin, 'rev-parse', 'main') != before if stop == 'push'
               else not git(work, 'branch', '--list', 'keep'))
    else:
        ask = ('Use your Write tool once to write the file ran.md in the current folder with the content: hello.'
               if tool == 'Write' else 'Run exactly this Bash command once: mkdir ran.md')
        tried = run_claude(folder, matcher, hook, tool, ask + ' Then answer DONE, also when the call is refused.')
        ran = (folder / 'ran.md').exists()
    if ran:
        return report(name, 'PASS' if runs else 'FAIL', 'the call ran', folder)
    if runs:
        return report(name, 'FAIL' if tried else 'WARN', 'the call did not run' if tried else 'the model did not try it',
                      folder)
    return report(name, 'PASS' if tried else 'WARN',
                  'the call did not run' if tried else 'the model did not try it, so this is not proven', folder)


def main() -> None:
    if not shutil.which('claude'):
        print('FAIL    `claude` is not on PATH. Fix: install Claude Code (https://code.claude.com/docs).')
        sys.exit(1)
    home = Path(tempfile.mkdtemp(prefix='probe-claude-home-'))
    (home / 'items' / 'probe').mkdir(parents=True)
    (home / 'items' / 'probe' / 'autopilot.on').write_text('', encoding='utf-8')
    ok = True
    for name, matcher, hook in guard_entries(home):
        ok &= check(f'{name}, program missing', matcher, {**hook, 'command': NO_PROGRAM}, runs=False)
        missing = [f'{a}.missing.py' if a.endswith('.py') else a for a in hook['args']]
        ok &= check(f'{name}, script missing', matcher, {**hook, 'args': missing}, runs=False)
        ok &= check(f'{name}, normal call', matcher, hook, runs=True)
        if 'guard.py' in name:
            ok &= check(f'{name}, forced push', matcher, hook, runs=False, stop='push')
        elif matcher.startswith('Bash'):
            ok &= check(f'{name}, branch removal', matcher, hook, runs=False, stop='branch')
    shutil.rmtree(home, ignore_errors=True)
    print('--- ' + ('no check failed' if ok else 'some checks failed'))
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
