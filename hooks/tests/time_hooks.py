"""Times the hooks the way Claude Code starts them: a new process per call, with hook input on stdin. The time, bell
and python check cases run the commands of settings/settings.template.json, in the shell of the platform.

Usage, from the RS.AI folder:  python hooks/tests/time_hooks.py [runs]
Prints the median, min and max wall time of each hook over `runs` runs (default 20), and the median processor time.
No file is written in RS.AI: the sample Write only names a path. sync-rules.py runs from a
throwaway copy of RS.AI (a git repo with a local bare origin) with a throwaway home folder
with the full setup and a `.vibe` folder, so neither it nor the me/ sync it starts touches this
PC's RS.AI, ~/.claude or ~/.vibe. It gets a SessionStart input on stdin and a copy of the files of projects/
that git tracks (without the work note folders, because it does not read them), so its time includes the build of the Vibe AGENTS.md, the look for a project link and the check
for the chat-end hook. The sandbox me-sync.py does not wait for a held lock, so
the background runs end before the clean-up; a sync that failed there ends this script with an error. It needs a git
clone of RS.AI: git says which files to copy.

All it writes goes in one temp folder, `rs-ai-timing-*`, which is removed at the end, also after an error or a stop. The
folder holds a mark that the run keeps locked. A run that was killed leaves its folder: the next start removes it.
"""
import json
import os
import re
import shutil
import signal
import stat
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from git_fixture import hook_commands, hook_shell, me_sync, remove_tree, wait_for_sync

RS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))).replace('\\', '/')
PREFIX = 'rs-ai-timing-'
MARK = '.rs-ai-timing-run'
MIN_AGE = 60  # seconds: a younger folder may belong to a run that has not locked its mark yet
STOPS = [getattr(signal, name) for name in ('SIGTERM', 'SIGHUP') if hasattr(signal, name)]


def temp_folders() -> list:
    """Every folder that a run may have made its temp folder in, each once. Python takes another one than usual while
    one is full, so `tempfile.gettempdir()` alone would miss the folder that filled it."""
    names = [os.environ.get(name) for name in ('TMPDIR', 'TEMP', 'TMP')]
    names += ['/tmp'] if sys.platform.startswith('linux') else []
    names.append(tempfile.gettempdir())
    return list(dict.fromkeys(os.path.realpath(name) for name in names if name))


def take_mark(home: str):
    """The mark of `home`, open and locked by this process, or None when another run holds it. The system frees the lock
    when the process ends."""
    sync = me_sync()
    sync.LOCK = Path(home) / MARK
    return sync.take_lock()


def release_mark(mark) -> None:
    me_sync().release(mark)


def lock_leftover(path: str):
    """The locked mark of a folder that an earlier run left, or None when `path` is not such a folder to remove."""
    try:
        folder, mark = os.lstat(path), os.lstat(os.path.join(path, MARK))
        if (not stat.S_ISDIR(folder.st_mode) or os.path.isjunction(path) or not stat.S_ISREG(mark.st_mode)
                or hasattr(os, 'getuid') and folder.st_uid != os.getuid() or time.time() - folder.st_mtime < MIN_AGE):
            return None
        return take_mark(path)
    except OSError:
        return None


def remove_home(home: str, mark) -> None:
    """Removes a run's folder, never through a link. The mark goes last, so a removal that fails halfway leaves a folder
    the next start still knows. Releases `mark`: Windows can't remove an open file."""
    try:
        with os.scandir(home) as found:
            entries = list(found)
        for entry in entries:
            if entry.name == MARK:
                continue
            if entry.is_dir(follow_symlinks=False) and not os.path.isjunction(entry.path):
                remove_tree(entry.path)
            else:
                Path(entry.path).unlink(missing_ok=True)
    finally:
        if mark:
            release_mark(mark)
    remove_tree(home)


def remove_leftovers(folders: list) -> None:
    for folder in folders:
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            if name.startswith(PREFIX) and (mark := lock_leftover(path)):
                try:
                    remove_home(path, mark)
                except OSError as e:
                    print(f'Could not remove the leftover {path}: {e}', file=sys.stderr)


cs_body = '\n'.join(['namespace Sample.Lib;', '', 'public sealed class OrderService', '{']
                    + [f'    public int Add{i}(int a, int b) => a + b + {i};' for i in range(150)] + ['}', ''])


def write(path: str, content: str) -> str:
    return json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'Write', 'cwd': RS,
                       'tool_input': {'file_path': f'{RS}/zz-timing-sample/{path}', 'content': content}})


def vibe_call(tool: str, tool_input: dict) -> str:
    """What Vibe's `pre_tool` hook gets on stdin (vibe/pre-tool.py describes it)."""
    return json.dumps({'session_id': 'rs-timing', 'cwd': RS, 'hook_event_name': 'pre_tool', 'tool_name': tool,
                       'tool_call_id': 'c1', 'tool_input': tool_input})


def git(*args: str) -> None:
    subprocess.run(['git', *args], check=True, capture_output=True)


def copy_tracked(repo: str, target: str, folders: tuple) -> None:
    """Copies the files of `folders` that git tracks in `repo`, as they are on disk now, so no ignored work file goes
    along. Links, files that are gone and work note folders `{yyyyMMdd}-{slug}/` (sync-rules.py does not read them) stay
    out."""
    reason = 'git tracks no file there'
    try:
        listed = subprocess.run(['git', '-C', repo, 'ls-files', '-z', '--', *folders], check=True, capture_output=True).stdout
    except (OSError, subprocess.CalledProcessError) as e:
        listed, reason = b'', (getattr(e, 'stderr', b'').decode(errors='replace').strip() or str(e))
    names = [os.fsdecode(name) for name in listed.split(b'\0') if name]
    if not names:
        sys.exit(f'time_hooks.py needs a git clone of RS.AI, and git could not list the files of {repo}: {reason}. '
                 'Run it from a clone: git clone, not a downloaded copy.')
    for folder in folders:
        os.makedirs(f'{target}/{folder}', exist_ok=True)
    for name in names:
        source, copy = os.path.join(repo, name), os.path.join(target, name)
        if any(re.match(r'\d{8}-', part) for part in name.split('/')[:-1]) or os.path.islink(source) \
                or not os.path.isfile(source):
            continue
        os.makedirs(os.path.dirname(copy), exist_ok=True)
        shutil.copy2(source, copy)


def sandbox_rs(home: str) -> str:
    """A throwaway RS.AI with only what sync-rules.py and me-sync.py read, and a local origin."""
    rs, hook = os.path.join(home, 'rs'), f'{RS}/hooks'
    copy_tracked(RS, rs, ('me', 'projects', 'rules', 'guardrails', 'context'))
    os.makedirs(f'{rs}/hooks')
    for script in ('sync-rules.py', 'check-hardcoded-secrets.py', 'fresh-code.py'):
        shutil.copy2(f'{hook}/{script}', f'{rs}/hooks/{script}')
    os.makedirs(f'{rs}/scripts')
    shutil.copy2(f'{RS}/scripts/run_tree.py', f'{rs}/scripts/run_tree.py')
    source = Path(f'{hook}/me-sync.py').read_text(encoding='utf-8')
    assert 'LOCK_WAIT_SECONDS = 60\n' in source
    Path(f'{rs}/hooks/me-sync.py').write_text(source.replace('LOCK_WAIT_SECONDS = 60\n', 'LOCK_WAIT_SECONDS = 0\n'),
                                              encoding='utf-8', newline='\n')
    os.makedirs(f'{home}/.claude/rules/rs-ai')
    os.makedirs(f'{home}/.vibe')  # or sync-rules.py skips its Vibe step (VIBE.is_dir()) and this script never times it
    Path(f'{home}/.claude/settings.json').write_text(json.dumps({'hooks': {
        event: [{'hooks': [{'type': 'command', 'command': 'python', 'args': ['-I', f'{rs}/hooks/{script}', *args]}]}]
        for event, script, *args in (('SessionEnd', 'me-sync.py', 'start'), ('UserPromptSubmit', 'fresh-code.py'))}}),
        encoding='utf-8')
    # A chat whose last check is not yet 10 minutes old, so fresh-code.py has no fetch due.
    os.makedirs(f'{home}/.rs-ai')
    Path(f'{home}/.rs-ai/fresh-code.json').write_text(
        json.dumps({'chats': {'rs-timing': {'next': time.time() + 3600}}, 'repos': {}}), encoding='utf-8')
    git('init', '-q', '-b', 'main', rs)
    git('-C', rs, 'add', '-A')
    git('-C', rs, '-c', 'user.name=Timing', '-c', 'user.email=timing@example.invalid', 'commit', '-q', '-m', 'Seed')
    git('init', '-q', '--bare', '-b', 'main', f'{home}/origin.git')
    git('-C', rs, 'remote', 'add', 'origin', f'{home}/origin.git')
    git('-C', rs, 'push', '-q', '-u', 'origin', 'main')
    return rs


def time_all(home: str, runs: int) -> None:
    """Fills `home` with the sandbox and prints the times of each hook."""
    cs_input = {'file_path': f'{RS}/zz-timing-sample/src/Lib/OrderService.cs', 'content': cs_body}
    shell = json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'cwd': RS,
                        'tool_input': {'command': 'git status'}})
    hook = f'{RS}/hooks'
    platform_shell = hook_shell()
    if platform_shell is None:
        sys.exit("time_hooks.py needs Git's bash on Windows (phone_lock.git_bash). Fix: install Git for Windows.")
    [time_command] = hook_commands("PostToolBatch", "time-context.sh")
    [bell_command] = hook_commands("Stop", "bell.sh")
    cases = [
        ('python -I -c pass (start-up only)', ['python', '-I', '-c', 'pass'], ''),
        ('write-edit group, .cs Write', ['python', '-I', f'{hook}/check-write-edit.py', 'write-edit'],
         write('src/Lib/OrderService.cs', cs_body)),
        ('write-edit group, .md Write', ['python', '-I', f'{hook}/check-write-edit.py', 'write-edit'],
         write('README.md', '# Sample\n\nPlain text.\n')),
        ('shell group, git status', ['python', '-I', f'{hook}/check-write-edit.py', 'shell'], shell),
        ('allow shell, git status', ['python', '-I', f'{hook}/allow-shell-commands.py'],
         json.dumps({'hook_event_name': 'PermissionRequest', 'tool_name': 'Bash', 'cwd': RS,
                     'tool_input': {'command': 'git status'}})),
        ('vibe adapter, .cs write_file', ['python', '-I', f'{RS}/vibe/pre-tool.py'], vibe_call('write_file', cs_input)),
        # `bash=5`: as the hook runs in Git Bash, so Windows times one reading too
        ('vibe adapter, git status bash', ['python', '-I', f'{RS}/vibe/pre-tool.py', 'bash=5'],
         vibe_call('bash', {'command': 'git status'})),
        ('read group, Read', ['python', '-I', f'{hook}/check-write-edit.py', 'read'],
         json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'Read', 'cwd': RS,
                     'tool_input': {'file_path': f'{RS}/README.md'}})),
        ('vibe adapter, read_file', ['python', '-I', f'{RS}/vibe/pre-tool.py'],
         vibe_call('read_file', {'file_path': f'{RS}/README.md'})),
        ('hook shell, true (start-up only)', [*platform_shell, 'true'], ''),
        ('time hook, template command', [*platform_shell, time_command], '{}'),
        ('bell hook, template command', [*platform_shell, bell_command], '{}'),
        ('bell hook, 2 MB Stop with a running task', [*platform_shell, bell_command],
         json.dumps({'hook_event_name': 'Stop', 'last_assistant_message': 'x' * 2_000_000,
                     'background_tasks': [{'id': 'a', 'type': 'shell', 'status': 'running', 'description': 'd'}]},
                    separators=(',', ':'))),
    ]
    cases += [('python check, template command', [*platform_shell, command], '{}')  # not in every settings template
              for command in hook_commands("SessionStart", "python-check.sh")]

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
    size = {'hook_event_name': 'PostToolBatch', 'session_id': 'rs-timing', 'transcript_path': transcript,
            'tool_calls': [{'tool_name': 'Bash', 'tool_response': 'x' * 20_000}]}
    cases.append(('compaction size, 20 MB transcript', ['python', '-I', f'{hook}/compaction.py', 'size'], json.dumps(size)))
    # The usual case: the last request near the end, behind a small tool result.
    usual = f'{home}/usual.jsonl'
    with open(transcript, encoding='utf-8') as source, open(usual, 'w', encoding='utf-8') as f:
        f.writelines(source.readlines()[:-1])
        f.write(json.dumps({'type': 'user', 'message': {'content': 'x' * 20_000}}) + '\n')
    cases.append(('compaction size, small last result', ['python', '-I', f'{hook}/compaction.py', 'size'],
                  json.dumps({**size, 'transcript_path': usual})))

    session_start = json.dumps({'hook_event_name': 'SessionStart', 'source': 'startup', 'cwd': f'{home}/work/example.site'})
    sandbox_repo = sandbox_rs(home)
    cases.append(('sync-rules.py, nothing to copy', ['python', '-I', f'{sandbox_repo}/hooks/sync-rules.py'], session_start))
    cases.append(('me-sync.py start (chat end)', ['python', '-I', f'{sandbox_repo}/hooks/me-sync.py', 'start'], '{}'))
    cases.append(('fresh-code.py, no fetch due', ['python', '-I', f'{sandbox_repo}/hooks/fresh-code.py'],
                  json.dumps({'hook_event_name': 'UserPromptSubmit', 'session_id': 'rs-timing', 'cwd': home})))
    for role in ('RS_STAGE_ITEM', 'RS_VIBE_BUILDER'):  # with one, fresh-code.py ends at once
        sandbox.pop(role, None)

    # A stage chat of the autopilot: its shell and write calls run the autopilot's guard too.
    os.makedirs(f'{home}/items/rs-timing')
    Path(f'{home}/items/rs-timing/autopilot.on').write_text('', encoding='utf-8')
    plain = {name: value for name, value in os.environ.items() if name != 'RS_CHAT_STAGE'}
    stage = dict(plain, RS_CHAT_STAGE='build', RS_STAGE_ITEM=f'{home}/items/rs-timing')
    cases.append(('stage chat, git status', ['python', '-I', f'{hook}/check-write-edit.py', 'shell'], shell))
    cases.append(('stage chat, .md Write', ['python', '-I', f'{hook}/check-write-edit.py', 'write-edit'],
                  write('README.md', '# Sample\n\nPlain text.\n')))

    for label, cmd, stdin in cases:
        env = sandbox if label.startswith(('sync-rules', 'me-sync', 'fresh-code')) else plain
        if label.startswith('stage chat'):
            env = stage
        if label.startswith('compaction'):
            env = dict(plain, TMPDIR=home, TEMP=home, TMP=home)  # its "warned" marker goes in the throwaway folder
        subprocess.run(cmd, input=stdin.encode('utf-8'), env=env, capture_output=True)  # warm up, not timed
        times, processor = zip(*(run_timed(cmd, stdin.encode('utf-8'), env) for _ in range(runs)))
        print(f'{label:36} median {statistics.median(times):5.0f} ms | min {min(times):5.0f} | max {max(times):5.0f}'
              f' | processor {statistics.median(processor):5.0f} ms')


def run_timed(cmd: list, data: bytes, env: dict) -> tuple:
    """Runs `cmd` once and returns (wall time, processor time) in ms. The processor time counts what the program waited
    for too; on Windows only the program itself."""
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        start = time.perf_counter()
        process = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        process.communicate(data)
        wall = (time.perf_counter() - start) * 1000
        times = [wintypes.FILETIME() for _ in range(4)]  # created, exited, in the kernel, in user code
        ctypes.windll.kernel32.GetProcessTimes(wintypes.HANDLE(int(process._handle)), *map(ctypes.byref, times))
        return wall, sum(t.dwHighDateTime << 32 | t.dwLowDateTime for t in times[2:]) / 10_000
    import resource
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.perf_counter()
    subprocess.run(cmd, input=data, capture_output=True, env=env)
    wall = (time.perf_counter() - start) * 1000
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    return wall, (after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime) * 1000


def wait_for_sandbox_sync(home: str) -> str:
    """Waits for the sync that the sandbox started, at most 60 s, and returns what it says went wrong."""
    wait_for_sync(home, settle=2, budget=60)  # settle: a run just started may not hold the lock yet
    status = Path(home) / '.rs-ai' / 'me-sync.txt'
    return status.read_text(encoding='utf-8') if status.exists() else ''


def stopped(signum, _frame):
    raise SystemExit(128 + signum)


def main(argv: list) -> None:
    runs = int(argv[0]) if argv else 20
    handlers = {number: signal.getsignal(number) for number in (*STOPS, signal.SIGINT)}
    try:
        for number in STOPS:
            if handlers[number] != signal.SIG_IGN:  # as under nohup
                signal.signal(number, stopped)  # without a handler Python ends at once, and no folder is removed
        remove_leftovers(temp_folders())
        home = tempfile.mkdtemp(prefix=PREFIX)
        mark = None
        try:
            mark = take_mark(home)
            time_all(home, runs)
        finally:
            for number in handlers:  # a second stop must not leave half a folder
                signal.signal(number, signal.SIG_IGN)
            try:
                problem = wait_for_sandbox_sync(home)
            finally:
                remove_home(home, mark)
    finally:
        for number, handler in handlers.items():
            signal.signal(number, handler)
    if problem:
        sys.exit(f'The sync in the sandbox failed, so the sync-rules.py and me-sync.py times are wrong: {problem.strip()}')
    print(f'{runs} runs each, Python {sys.version.split()[0]}')


if __name__ == '__main__':
    main(sys.argv[1:])
