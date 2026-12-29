"""Times the hooks the way Claude Code starts them: a new process per call, with hook input on stdin.

Usage, from the RS.AI folder:  python hooks/tests/time_hooks.py [runs]
Prints the median, min and max wall time of each hook over `runs` runs (default 20).
No file is written in RS.AI: the sample Write only names a path. sync-rules.py runs from a
throwaway copy of RS.AI (a git repo with a local bare origin) with a throwaway home folder
with the full setup and a `.vibe` folder, so neither it nor the me/ sync it starts touches this
PC's RS.AI, ~/.claude or ~/.vibe. It gets a SessionStart input on stdin and a copy of projects/
(work note folders left empty, because it does not read them), so its time includes the build of the Vibe AGENTS.md, the look for a project link and the check
for the chat-end hook. The sandbox me-sync.py does not wait for a held lock, so
the background runs end before the clean-up; a sync that failed there ends this script with an error. In a git clone of RS.AI
the comment check runs in full; in a plain copy it skips the sample (it checks only files in a repo).
"""
import importlib.util
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from git_fixture import remove_tree

RS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))).replace('\\', '/')
RUNS = int(sys.argv[1]) if len(sys.argv) > 1 else 20

cs_body = '\n'.join(['namespace Sample.Lib;', '', 'public sealed class OrderService', '{']
                    + [f'    public int Add{i}(int a, int b) => a + b + {i};' for i in range(150)] + ['}', ''])


def write(path: str, content: str) -> str:
    return json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'Write', 'cwd': RS,
                       'tool_input': {'file_path': f'{RS}/zz-timing-sample/{path}', 'content': content}})


cs_input = {'file_path': f'{RS}/zz-timing-sample/src/Lib/OrderService.cs', 'content': cs_body}


def vibe_call(tool: str, tool_input: dict) -> str:
    """What Vibe's `pre_tool` hook gets on stdin (vibe/pre-tool.py describes it)."""
    return json.dumps({'session_id': 'rs-timing', 'cwd': RS, 'hook_event_name': 'pre_tool', 'tool_name': tool,
                       'tool_call_id': 'c1', 'tool_input': tool_input})


shell = json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'cwd': RS,
                    'tool_input': {'command': 'git status'}})
hook = f'{RS}/hooks'
cases = [
    ('python -I -c pass (start-up only)', ['python', '-I', '-c', 'pass'], ''),
    ('write-edit group, .cs Write', ['python', '-I', f'{hook}/check-write-edit.py', 'write-edit'],
     write('src/Lib/OrderService.cs', cs_body)),
    ('write-edit group, .md Write', ['python', '-I', f'{hook}/check-write-edit.py', 'write-edit'],
     write('README.md', '# Sample\n\nPlain text.\n')),
    ('shell group, git status', ['python', '-I', f'{hook}/check-write-edit.py', 'shell'], shell),
    ('vibe adapter, .cs write_file', ['python', '-I', f'{RS}/vibe/pre-tool.py'], vibe_call('write_file', cs_input)),
    ('vibe adapter, git status bash', ['python', '-I', f'{RS}/vibe/pre-tool.py'],
     vibe_call('bash', {'command': 'git status'})),
    ('vibe adapter, read_file (no check)', ['python', '-I', f'{RS}/vibe/pre-tool.py'],
     vibe_call('read_file', {'path': f'{RS}/README.md'})),
    ('bash -c true (start-up only)', ['bash', '-c', 'true'], ''),
    ('time hook, `. time-context.sh`', ['bash', '-c', f'. "{hook}/time-context.sh"'], '{}'),
    ('bell hook, `. bell.sh`', ['bash', '-c', f'. "{hook}/bell.sh"'], '{}'),
    ('bell hook, 2 MB Stop with a running task', ['bash', '-c', f'. "{hook}/bell.sh"'],
     json.dumps({'hook_event_name': 'Stop', 'last_assistant_message': 'x' * 2_000_000,
                 'background_tasks': [{'id': 'a', 'type': 'shell', 'status': 'running', 'description': 'd'}]},
                separators=(',', ':'))),
]

home = tempfile.mkdtemp(prefix='rs-ai-timing-')
sandbox = dict(os.environ, USERPROFILE=home, HOME=home)
sandbox.pop('VIBE_HOME', None)  # sync-rules.py reads it before ~/.vibe; the Vibe step must stay in the sandbox home
sandbox.pop('CLAUDE_CONFIG_DIR', None)  # a chat with its own config folder would time against that settings.json

# A 20 MB transcript whose last request sits behind a 1 MB tool result, as after a big file read.
transcript = f'{home}/chat.jsonl'
with open(transcript, 'w', encoding='utf-8') as f:
    filler = json.dumps({'type': 'user', 'message': {'content': 'x' * 4000}}) + '\n'
    f.write(filler * 5000)
    f.write(json.dumps({'type': 'assistant', 'message': {'usage': {
        'input_tokens': 10, 'cache_creation_input_tokens': 1000, 'cache_read_input_tokens': 300_000}}}) + '\n')
    f.write(json.dumps({'type': 'user', 'message': {'content': [{'type': 'tool_result', 'content': 'x' * 1_000_000}]}}) + '\n')
fork = json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'Agent', 'transcript_path': transcript,
                   'tool_input': {'subagent_type': 'fork', 'prompt': 'x'}})
cases.append(('fork size, 20 MB transcript', ['python', '-I', f'{hook}/check-fork-size.py'], fork))
size = {'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'session_id': 'rs-timing', 'transcript_path': transcript}
cases.append(('compaction size, 20 MB transcript', ['python', '-I', f'{hook}/compaction.py', 'size'], json.dumps(size)))
# The usual case: the last request near the end, behind a small tool result.
usual = f'{home}/usual.jsonl'
with open(transcript, encoding='utf-8') as source, open(usual, 'w', encoding='utf-8') as f:
    f.writelines(source.readlines()[:-1])
    f.write(json.dumps({'type': 'user', 'message': {'content': 'x' * 20_000}}) + '\n')
cases.append(('compaction size, small last result', ['python', '-I', f'{hook}/compaction.py', 'size'],
              json.dumps({**size, 'transcript_path': usual})))


def git(*args: str) -> None:
    subprocess.run(['git', *args], check=True, capture_output=True)


def skip_in_work_notes(folder: str, names: list) -> list:
    """copytree's ignore: leaves a work note's folder `{yyyyMMdd}-{slug}/` empty, as sync-rules.py does not read it."""
    return names if re.match(r'\d{8}-', os.path.basename(folder)) else []


def sandbox_rs() -> str:
    """A throwaway RS.AI with only what sync-rules.py and me-sync.py read, and a local origin."""
    rs = os.path.join(home, 'rs')
    for folder in ('me', 'projects', 'rules', 'guardrails', 'context'):
        shutil.copytree(f'{RS}/{folder}', f'{rs}/{folder}', ignore=skip_in_work_notes)
    os.makedirs(f'{rs}/hooks')
    for script in ('sync-rules.py', 'check-hardcoded-secrets.py'):
        shutil.copy2(f'{hook}/{script}', f'{rs}/hooks/{script}')
    os.makedirs(f'{rs}/scripts')
    shutil.copy2(f'{RS}/scripts/run_tree.py', f'{rs}/scripts/run_tree.py')
    source = Path(f'{hook}/me-sync.py').read_text(encoding='utf-8')
    assert 'LOCK_WAIT_SECONDS = 60\n' in source
    Path(f'{rs}/hooks/me-sync.py').write_text(source.replace('LOCK_WAIT_SECONDS = 60\n', 'LOCK_WAIT_SECONDS = 0\n'),
                                              encoding='utf-8', newline='\n')
    os.makedirs(f'{home}/.claude/rules/rs-ai')
    os.makedirs(f'{home}/.vibe')  # or sync-rules.py skips its Vibe step (VIBE.is_dir()) and this script never times it
    Path(f'{home}/.claude/settings.json').write_text(json.dumps({'hooks': {'SessionEnd': [{'hooks': [
        {'type': 'command', 'command': 'python', 'args': ['-I', f'{rs}/hooks/me-sync.py', 'start']}]}]}}),
        encoding='utf-8')
    git('init', '-q', '-b', 'main', rs)
    git('-C', rs, 'add', '-A')
    git('-C', rs, '-c', 'user.name=Timing', '-c', 'user.email=timing@example.invalid', 'commit', '-q', '-m', 'Seed')
    git('init', '-q', '--bare', '-b', 'main', f'{home}/origin.git')
    git('-C', rs, 'remote', 'add', 'origin', f'{home}/origin.git')
    git('-C', rs, 'push', '-q', '-u', 'origin', 'main')
    return rs


session_start = json.dumps({'hook_event_name': 'SessionStart', 'source': 'startup', 'cwd': f'{home}/work/example.site'})
sandbox_repo = sandbox_rs()
cases.append(('sync-rules.py, nothing to copy', ['python', '-I', f'{sandbox_repo}/hooks/sync-rules.py'], session_start))
cases.append(('me-sync.py start (chat end)', ['python', '-I', f'{sandbox_repo}/hooks/me-sync.py', 'start'], '{}'))
last_start = time.time()
try:
    for label, cmd, stdin in cases:
        env = sandbox if label.startswith(('sync-rules', 'me-sync')) else None
        if label.startswith('compaction'):
            env = dict(os.environ, TMPDIR=home, TEMP=home, TMP=home)  # its "warned" marker goes in the throwaway folder
        if env:
            subprocess.run(cmd, input=stdin.encode('utf-8'), env=env, capture_output=True)
        times = []
        for _ in range(RUNS):
            start = time.perf_counter()
            subprocess.run(cmd, input=stdin.encode('utf-8'), capture_output=True, env=env)
            times.append((time.perf_counter() - start) * 1000)
        last_start = time.time()
        print(f'{label:36} median {statistics.median(times):5.0f} ms | min {min(times):5.0f} | max {max(times):5.0f}')
finally:
    spec = importlib.util.spec_from_file_location('me_sync', f'{hook}/me-sync.py')
    me_sync = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(me_sync)
    me_sync.LOCK = Path(home) / '.rs-ai' / 'me-sync.lock'
    deadline = time.time() + 60
    while time.time() < deadline and (me_sync.run_in_progress() or time.time() < last_start + 2):
        time.sleep(0.2)

    status = Path(home) / '.rs-ai' / 'me-sync.txt'
    problem = status.read_text(encoding='utf-8') if status.exists() else ''
    remove_tree(home)
if problem:
    sys.exit(f'The sync in the sandbox failed, so the sync-rules.py and me-sync.py times are wrong: {problem.strip()}')
print(f'{RUNS} runs each, Python {sys.version.split()[0]}')
