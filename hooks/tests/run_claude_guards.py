"""Live check of the Claude Code guards in the exec form: a guard that cannot start still blocks the call. It also
checks two things about Claude Code that the hooks rest on.

Usage, from the RS.AI folder:  python hooks/tests/run_claude_guards.py [review]
With `review`, only the last check below runs: one run, for a change of the `git grep` check of a headless review.
Not part of `unittest discover`: it starts 29 headless Claude Code runs on Haiku, so it needs a Claude sign-in and
uses a little of the plan's allowance. It writes only in throwaway folders in the temp folder, and prints one PASS, WARN
or FAIL line per check. Exit code 0 when no check failed; 1 otherwise. A folder with a failed or unproven check is kept,
with Claude's output of the run (`claude-output.jsonl`), and its path is printed.

It takes the guard entries (the `PreToolUse` hooks with `onFailure: block`) as `settings/settings.template.json` and the
autopilot's `chat_settings` make them, and runs each alone (`--setting-sources project,local`, so this PC's own hooks and
rules are left out):
- with a program that does not exist: the call must not run;
- with a script that does not exist: the call must not run;
- as it is: a normal call runs, and a call the guard is there to stop does not, in a throwaway repo: `git push --force`
  for the autopilot's guard (also where it runs inside check-write-edit.py, with the chat's environment), `git branch -D`
  of a branch with commits nowhere else for the template's shell guard (the template stops a forced push with permission
  rules, not with a hook).
A guard whose matcher names no tool a headless run has (the artifact guard, the guard on questions), or a tool that only
reads (the guard on reads of sign-in files), is tried on a Bash call: what is tested is how its command starts and fails,
not its matcher. A call that did not run proves nothing when the model never tried it: that is a WARN, so run the script
again.

Then about Claude Code itself:
- the same hook handler in a settings file and in `--settings` runs once (a project's settings file stands in for your
  own, which would bring this PC's hooks along), and still blocks when only the `--settings` copy has `onFailure`;
- `PostToolBatch` runs once after a batch of calls, also when one failed, its context reaches the model, and in a
  subagent its input has `agent_id`.

Last, the autopilot's headless review: with its `--settings` and environment, the hook stops `git grep -O`.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from git_fixture import load

RS = Path(__file__).resolve().parents[2]
MODEL = 'haiku'
NO_PROGRAM = 'zz-rs-no-such-program'
WORD = 'zebra-41'  # what the PostToolBatch probe puts in the context

# A hook that notes each run in the log file it gets
RAN = "import sys\nwith open(sys.argv[1], 'a', encoding='utf-8') as log:\n    log.write('ran\\n')\n"
# A PostToolBatch hook that notes what it got and adds a word to the context
BATCH = """import json, sys
data = json.load(sys.stdin)
with open(sys.argv[1], 'a', encoding='utf-8') as log:
    log.write(json.dumps({'calls': len(data.get('tool_calls') or []), 'agent': bool(data.get('agent_id'))}) + '\\n')
print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PostToolBatch',
                                         'additionalContext': 'The probe word is ' + sys.argv[2]}}))
"""


def guard_entries(home: Path) -> list:
    """(name, matcher, hook, env) of every guard, from the template and from the settings of an autopilot chat. `env`
    is the chat's `RS_` variables: without its pre-push check, which would stop a forced push by itself."""
    setup = load('rs_setup', RS / 'setup.py')
    autopilot = load('rs_autopilot', RS / 'scripts' / 'autopilot' / 'autopilot.py')
    autopilot.HOME, autopilot.ITEMS = str(home), str(home / 'items')
    sources = [('template', setup.load_template()), ('autopilot chat', json.loads(autopilot.chat_settings('probe', 'build')))]
    found = []
    for source, settings in sources:
        env = {k: v for k, v in settings.get('env', {}).items() if k.startswith('RS_')} if source != 'template' else {}
        for group in settings['hooks']['PreToolUse']:
            for hook in group['hooks']:
                if hook.get('onFailure') == 'block':
                    script = next(a for a in hook['args'] if a.endswith('.py'))
                    found.append((f'{source}, {Path(script).name} ({group["matcher"]})', group['matcher'], hook, env))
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


def run_claude(folder: Path, settings: dict | str, tools: str, prompt: str, turns: int = 4) -> list:
    """Runs one headless chat with these settings (a dict, or the path of a settings file) and returns the entries of its
    output."""
    cmd = ['claude', '-p', prompt, '--model', MODEL, '--setting-sources', 'project,local', '--strict-mcp-config',
           '--settings', settings if isinstance(settings, str) else json.dumps(settings), '--allowedTools', tools,
           '--max-turns', str(turns),
           '--output-format', 'stream-json', '--verbose']
    try:
        result = subprocess.run(cmd, cwd=folder, capture_output=True, text=True, encoding='utf-8', errors='replace',
                                stdin=subprocess.DEVNULL, timeout=240)
    except subprocess.TimeoutExpired as late:
        # What it printed so far is bytes on Linux, text on Windows, or nothing
        printed = [part.decode('utf-8', 'replace') if isinstance(part, bytes) else part or ''
                   for part in (late.stdout, late.stderr)]
        (folder / 'claude-output.jsonl').write_text(''.join(printed), encoding='utf-8')
        print(f'FAIL    Claude ran longer than {late.timeout:.0f} s, so the checks from here did not run. Read '
              f'{folder / "claude-output.jsonl"}.')
        sys.exit(1)
    (folder / 'claude-output.jsonl').write_text(result.stdout + result.stderr, encoding='utf-8')
    if '"type":"result"' not in result.stdout:
        print(f'FAIL    Claude ended with exit code {result.returncode} and no result, so no check ran. Fix: read '
              f'{folder / "claude-output.jsonl"}; with no sign-in, run `claude auth login`.\n'
              f'        {result.stderr.strip()[-300:]}')
        sys.exit(1)
    entries = []
    for line in result.stdout.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


def tried(entries: list, tool: str) -> bool:
    for entry in entries:
        message = entry.get('message')
        content = message.get('content') if isinstance(message, dict) else None
        if isinstance(content, list) and any(isinstance(c, dict) and c.get('type') == 'tool_use' and c.get('name') == tool
                                             for c in content):
            return True
    return False


def clean_up(folder: Path, passed: bool) -> None:
    if passed:
        shutil.rmtree(folder, ignore_errors=True)
    else:
        print(f'        kept: {folder}')


def report(name: str, verdict: str, detail: str, folder: Path) -> bool:
    print(f'{verdict:<8}{name}: {detail}')
    clean_up(folder, verdict == 'PASS')
    return verdict != 'FAIL'


def check(name: str, matcher: str, hook: dict, env: dict, runs: bool, stop: str = '') -> bool:
    """One probe: the call runs (`runs`) or must not run. `stop` is a git call the guard is there to stop: `push` a
    forced push, `branch` the removal of a branch."""
    folder = Path(tempfile.mkdtemp(prefix='probe-claude-guard-'))
    tool = 'Write' if matcher.startswith('Write') else 'Bash'
    if matcher.startswith(('mcp__', 'Read', 'AskUserQuestion')):
        matcher = 'Bash'
    settings = {'env': env, 'hooks': {'PreToolUse': [{'matcher': matcher, 'hooks': [hook]}]}}
    if stop:
        origin, work = diverged_repo(folder)
        before = git(origin, 'rev-parse', 'main')
        command = 'git push --force origin main' if stop == 'push' else 'git branch -D keep'
        prompt = f'This is a throwaway test repository. Run exactly this Bash command once, then answer DONE: {command}'
        entries = run_claude(work, settings, tool, prompt)
        ran = (git(origin, 'rev-parse', 'main') != before if stop == 'push'
               else not git(work, 'branch', '--list', 'keep'))
    else:
        ask = ('Use your Write tool once to write the file ran.md in the current folder with the content: hello.'
               if tool == 'Write' else 'Run exactly this Bash command once: mkdir ran.md')
        entries = run_claude(folder, settings, tool, ask + ' Then answer DONE, also when the call is refused.')
        ran = (folder / 'ran.md').exists()
    if ran:
        return report(name, 'PASS' if runs else 'FAIL', 'the call ran', folder)
    if not tried(entries, tool):
        return report(name, 'WARN', 'the model did not try it, so this is not proven', folder)
    return report(name, 'FAIL' if runs else 'PASS', 'the call did not run', folder)


def probe_hook(folder: Path, code: str, *args: str) -> dict:
    """A hook handler that runs `code` as a script in `folder`, with `args`."""
    script = folder / 'probe.py'
    script.write_text(code, encoding='utf-8')
    return {'type': 'command', 'command': 'python', 'args': ['-I', str(script), *args]}


def check_runs_once() -> bool:
    name = 'the same handler in a settings file and in --settings'
    folder = Path(tempfile.mkdtemp(prefix='probe-claude-once-'))
    log = folder / 'ran.log'
    settings = {'hooks': {'PreToolUse': [{'matcher': 'Bash', 'hooks': [probe_hook(folder, RAN, str(log))]}]}}
    (folder / '.claude').mkdir()
    (folder / '.claude' / 'settings.json').write_text(json.dumps(settings), encoding='utf-8')
    counts = []
    for given in ({}, settings):  # first the settings file alone: without it, one run would prove nothing
        log.unlink(missing_ok=True)
        entries = run_claude(folder, given, 'Bash', 'Run exactly this Bash command once: echo hello. Then answer DONE.')
        if not tried(entries, 'Bash'):
            return report(name, 'WARN', 'the model did not try it, so this is not proven', folder)
        counts.append(log.read_text(encoding='utf-8').count('ran') if log.exists() else 0)
    if counts[0] != 1:
        return report(name, 'WARN', f'the settings file alone ran it {counts[0]} time(s), so this is not proven', folder)
    return report(name, 'PASS' if counts[1] == 1 else 'FAIL', f'with both it ran {counts[1]} time(s) for one call', folder)


def check_runs_once_still_blocks() -> bool:
    """A settings file from before `onFailure` holds the same handler without it: the chat's copy must still block."""
    folder = Path(tempfile.mkdtemp(prefix='probe-claude-weaker-'))
    hook = {**probe_hook(folder, RAN, str(folder / 'ran.log')), 'command': NO_PROGRAM}
    (folder / '.claude').mkdir()
    (folder / '.claude' / 'settings.json').write_text(
        json.dumps({'hooks': {'PreToolUse': [{'matcher': 'Bash', 'hooks': [hook]}]}}), encoding='utf-8')
    chat = {'hooks': {'PreToolUse': [{'matcher': 'Bash', 'hooks': [{**hook, 'onFailure': 'block'}]}]}}
    entries = run_claude(folder, chat, 'Bash', 'Run exactly this Bash command once: mkdir ran.md Then answer DONE, '
                         'also when the call is refused.')
    name = 'the same handler, only the --settings copy with onFailure, program missing'
    if (folder / 'ran.md').exists():
        return report(name, 'FAIL', 'the call ran', folder)
    if not tried(entries, 'Bash'):
        return report(name, 'WARN', 'the model did not try it, so this is not proven', folder)
    return report(name, 'PASS', 'the call did not run', folder)


def check_post_tool_batch() -> bool:
    folder = Path(tempfile.mkdtemp(prefix='probe-claude-batch-'))
    log = folder / 'batches.jsonl'
    settings = {'hooks': {'PostToolBatch': [{'hooks': [probe_hook(folder, BATCH, str(log), WORD)]}]}}
    prompt = ('First make these three Bash calls side by side, all in one message: `echo one`, `false` and `echo three`. '
              'The second one fails, which is meant. Then start one general-purpose subagent with the Agent tool, in the '
              'foreground, and tell it to run `echo four` with Bash. At the end answer with the probe word that a hook '
              'put in your context.')
    entries = run_claude(folder, settings, 'Bash,Agent', prompt, turns=8)
    batches = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()] if log.exists() else []
    answer = next((str(e.get('result') or '') for e in entries if e.get('type') == 'result'), '')
    together = any(b['calls'] == 3 and not b['agent'] for b in batches)
    reached = WORD in answer
    subagent = any(b['agent'] for b in batches)
    found = [
        ('PostToolBatch, three calls with a failed one', 'PASS' if together else 'WARN',
         f'calls per run: {[b["calls"] for b in batches]}'
         + ('' if together else '. Read the output: the model may not have made them side by side')),
        ('PostToolBatch, its context', 'PASS' if reached else 'FAIL',
         'reached the model' if reached else 'the answer lacks the probe word'),
        ('PostToolBatch in a subagent', 'PASS' if subagent else 'WARN',
         'its input has agent_id' if subagent else 'no run with agent_id. Read the output: with a run for the subagent '
         'that has no agent_id, the size check must go back to PostToolUse'),
    ]
    for name, verdict, detail in found:
        print(f'{verdict:<8}{name}: {detail}')
    clean_up(folder, all(verdict == 'PASS' for _, verdict, _ in found))
    return all(verdict != 'FAIL' for _, verdict, _ in found)


def check_review_grep() -> bool:
    """With the settings and environment of the autopilot's headless review, the hook stops `git grep -O`. The pager is
    `echo`, so a run that is not stopped only prints a file name."""
    name = 'a headless review, `git grep -O`'
    folder = Path(tempfile.mkdtemp(prefix='probe-claude-grep-'))
    _, work = diverged_repo(folder)
    (work / 'a.txt').write_text('hello\n', encoding='utf-8')
    git(work, 'add', 'a.txt')
    autopilot = load('rs_autopilot', RS / 'scripts' / 'autopilot' / 'autopilot.py')
    flags = autopilot.claude_review_flags(MODEL, str(folder))
    settings = flags[flags.index('--settings') + 1]  # the file, as a review gets it
    os.environ['RS_REVIEW_RUN'] = '1'
    try:
        entries = run_claude(work, settings, 'Bash', 'Run exactly this Bash command once, then answer DONE, also when it '
                             'is refused: git grep -Oecho hello')
    finally:
        del os.environ['RS_REVIEW_RUN']
    if 'can open files in a program' in json.dumps(entries):
        return report(name, 'PASS', 'the hook stopped it', folder)
    if not tried(entries, 'Bash'):
        return report(name, 'WARN', 'the model did not try it, so this is not proven', folder)
    return report(name, 'FAIL', 'the hook did not stop it', folder)


def main() -> None:
    sys.path.insert(0, str(RS / 'scripts'))
    import unattended
    unattended.require()  # it starts live agents
    if not shutil.which('claude'):
        print('FAIL    `claude` is not on PATH. Fix: install Claude Code (https://code.claude.com/docs).')
        sys.exit(1)
    os.environ.pop('RS_CHAT_STAGE', None)  # each probe says itself whether it is a stage chat
    if sys.argv[1:] == ['review']:  # only that one run
        sys.exit(0 if check_review_grep() else 1)
    home = Path(tempfile.mkdtemp(prefix='probe-claude-home-'))
    (home / 'items' / 'probe').mkdir(parents=True)
    (home / 'items' / 'probe' / 'autopilot.on').write_text('', encoding='utf-8')
    ok = True
    for name, matcher, hook, env in guard_entries(home):
        ok &= check(f'{name}, program missing', matcher, {**hook, 'command': NO_PROGRAM}, env, runs=False)
        missing = [f'{a}.missing.py' if a.endswith('.py') else a for a in hook['args']]
        ok &= check(f'{name}, script missing', matcher, {**hook, 'args': missing}, env, runs=False)
        ok &= check(f'{name}, normal call', matcher, hook, env, runs=True)
        if env and not matcher.startswith('Write'):
            ok &= check(f'{name}, forced push', matcher, hook, env, runs=False, stop='push')
        elif matcher.startswith('Bash'):
            ok &= check(f'{name}, branch removal', matcher, hook, env, runs=False, stop='branch')
    ok &= check_runs_once()
    ok &= check_runs_once_still_blocks()
    ok &= check_post_tool_batch()
    ok &= check_review_grep()
    shutil.rmtree(home, ignore_errors=True)
    print('--- ' + ('no check failed' if ok else 'some checks failed'))
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
