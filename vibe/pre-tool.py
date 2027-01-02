"""Runs RS.AI's Write/Edit and shell checks for Mistral Vibe's `pre_tool` hook.

`~/.vibe/hooks.toml` (written by `setup.py --vibe`) calls this file as one strict `pre_tool` hook, so it sees every tool
call. What Vibe 3.2.7 does with a hook (vibe/app_server/_hook_runner.py, `_interpret_pre_tool`):
- Input, JSON on stdin: `tool_name` (the qualified name, such as `file_system.write_file`; the shell tools `git_bash` and
  `powershell` come bare), `tool_input` (the tool's arguments, same keys as Claude's: `file_path`, `content`, `old_string`,
  `new_string`, `command`), `cwd`, `session_id`.
- Output: exit 0 with nothing allows the call; `{"decision": "deny", "reason": ...}` skips it, also under `--auto-approve`.
  With `strict = true`, a non-zero exit, a timeout or output that is not a JSON object denies the call. Vibe adds the hook's
  name to the reason it shows, so the reasons here do not name the guard.

In every chat it denies a `git push` that reaches main, master or the repo's default branch (`main_push_problem` of the
autopilot's guard.py).

Under a run of the autopilot's Vibe backend or of `/rs:maintain`'s fix step (the environment holds `RS_VIBE_BUILDER`, set by
scripts/vibe_run.py) it also denies `git push`, every `gh` call, the autopilot's `merge`, `revert` and `unhold`, and a write
or edit outside the folders in `RS_VIBE_ALLOW` or in a `.vibe` folder.

This file maps the tool names to Claude's (`Write`, `Edit`, `Bash`, `PowerShell`, `Read`, `Grep`) and runs the same group of checks as
settings.json does, through `run_group` of hooks/check-write-edit.py. It always exits 0 with nothing or a JSON object. It fails
closed: input it cannot read, a guarded call with no usable arguments, a check that crashes and a check that prints anything
it does not map are denied. Tools no check covers (web searches, subagents, MCP tools) pass.

A shell call may name its own start folder (`cwd`, Vibe 3.2.9). The shell checks then run twice: from the chat's folder, and
from the named one, where the chat's folder stays the project. Either run can deny, but a script that is not in the chat's
folder is left to the run from the named one. A `cwd` that names no folder is denied. So is a call that sets `env` or
`shell`: the checks do not read them.

On Windows without Git Bash, Vibe's tools run PowerShell, also those whose name does not say so (`file_system.bash`), and
the hook input names no shell. Vibe does run this hook in the shell of its tools, and setup.py passes `bash=$BASH_VERSION`,
which only Git Bash fills in. Without a version there, the command of such a tool is checked as Bash and as PowerShell.
"""
import importlib.util
import itertools
import json
import os
import re
import sys

HOOKS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks')
# The names Vibe sends, qualified or bare; an MCP tool that happens to end in `edit` or `bash` is not one of them.
FILE_TOOLS = {'file_system.write_file': 'Write', 'write_file': 'Write', 'file_system.edit': 'Edit', 'edit': 'Edit'}
SHELL_TOOLS = {'file_system.bash': 'Bash', 'bash': 'Bash', 'git_bash': 'Bash', 'powershell': 'PowerShell',
               'process.start': 'Bash', 'process.write': 'Bash', 'bash_stdin': 'Bash', 'git_bash_stdin': 'Bash',
               'powershell_stdin': 'PowerShell'}
# Of those, the tools that type text into a running process or shell: a shell reads it as commands. The command is in `text`.
TYPED_TEXT_TOOLS = {'process.write', 'bash_stdin', 'git_bash_stdin', 'powershell_stdin'}
# The shell tools whose name does not say which shell runs them
UNNAMED_SHELL_TOOLS = {'file_system.bash', 'bash', 'process.start', 'process.write', 'bash_stdin'}
WINDOWS = os.name == 'nt'
READ_TOOLS = {'file_system.read_file': 'Read', 'read_file': 'Read', 'file_system.grep': 'Grep', 'grep': 'Grep'}
MAX_REASON = 4000
GUARD = os.path.join(os.path.dirname(HOOKS), 'scripts', 'autopilot', 'hooks', 'guard.py')


def load(name: str, path: str):
    """Returns the Python file at `path` as a module."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def builder_problem(command: str, powershell: bool, cwd: str | None, more_folders: bool = False) -> str | None:
    """Returns why a Vibe builder run (`RS_VIBE_BUILDER`, set by scripts/vibe_run.py) may not run `command`, or None: only the
    loop pushes and talks to GitHub, and only the /rs:autopilot chat merges or clears a hold. Uses the parser of the
    autopilot's guard.py, which reads paths, `.exe`, quotes and `bash -c` / `powershell -Command`. `more_folders`: a run
    from another folder follows."""
    return load('autopilot_guard', GUARD).builder_problem(command, powershell, cwd, more_folders)


def main_push_problem(command: str, powershell: bool, cwd: str | None, more_folders: bool = False,
                      typed: bool = False) -> str | None:
    """Returns why `command`, in a chat that is no builder run, would push to main, master or the default branch, or None.
    `typed`: text for a running shell, which may stand in any folder."""
    sys.path.insert(0, os.path.dirname(GUARD))
    import guard  # under this name, so a check that imports it too does not load it twice: this runs on every shell call
    return guard.main_push_problem(command, powershell, guard.UNKNOWN if typed else cwd, more_folders)


def call_folder(named, chat: str) -> str | None:
    """Returns the folder that a shell call's `cwd` names, read as Vibe reads it, or None when it names no folder. An empty
    name is the chat's folder `chat`, which a relative name also starts from."""
    if not isinstance(named, str):
        return None
    named = named.strip()
    if os.name == 'nt':  # Vibe reads `/c/x` of Git Bash as `C:/x`
        named = load('shell_reader', os.path.join(HOOKS, 'shell_reader.py')).native_path(named)
    folder = os.path.join(chat, os.path.expanduser(named))
    return folder if os.path.isdir(folder) else None


def misspelled(target: str, folder: str) -> bool:
    """True when `target` lies in a folder whose path is that of `folder` but for a name that is almost the same: Vibe
    mistypes a long name now and then, such as a dot for a hyphen or one other letter."""
    import difflib  # only for a write that is denied
    names = os.path.normcase(os.path.realpath(folder)).split(os.sep)
    typed = target.split(os.sep)[:len(names)]
    return len(typed) == len(names) and all(
        a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.85 for a, b in zip(typed, names))


def write_problem(file_path, cwd) -> str | None:
    """Returns why a Vibe builder run (`RS_VIBE_BUILDER`) may not write `file_path`, or None. It may write only inside the
    folders of `RS_VIBE_ALLOW` (scripts/vibe_run.py sets them: the worktree, the run folder, the prompt file's folder and the
    temp folder, plus the `--allow` folders the loop adds), and never in a `.vibe` folder, as what lies there changes Vibe's
    guard and tools. The path is made absolute from the tool's folder, and `~`, `..` and links are resolved. A run with no
    list may write nowhere."""
    allowed = [f for f in os.environ.get('RS_VIBE_ALLOW', '').split(os.pathsep) if f]
    if not allowed:
        return ('a builder run has no folder it may write in (RS_VIBE_ALLOW is empty), so every write is denied: start the run '
                'with scripts/vibe_run.py, which sets it.')
    if not isinstance(file_path, str) or not file_path:
        return 'the write has no file path the checks can read, so it is denied.'
    base = cwd if isinstance(cwd, str) and cwd else os.getcwd()
    typed = os.path.join(base, os.path.expanduser(file_path))  # Vibe reads `~` as home
    target = os.path.normcase(os.path.realpath(typed))
    # as typed too: a `.vibe` that is a link lies elsewhere
    if any('.vibe' in path.casefold().split(os.sep) for path in (target, os.path.normcase(os.path.normpath(typed)))):
        return (f'a builder run may not write in a `.vibe` folder, and {file_path} is in one: what lies there changes the guard '
                'and the tools of a Vibe run. Leave it; when the task needs it, say so in blocked.md in the item folder the '
                'prompt names.')
    for folder in allowed:
        root = os.path.normcase(os.path.realpath(folder))
        if target == root or target.startswith(root.rstrip(os.sep) + os.sep):
            return None
    near = next((folder for folder in allowed if misspelled(target, folder)), None)
    if near:
        return (f'{file_path} is outside the folders a builder run may write in, and its name is almost that of {near}: check '
                'the spelling, and write there.')
    return (f'a builder run may write only in {"; ".join(allowed)}, and {file_path} is outside them. Write in the worktree, '
            'and a scratch file in the temp folder (`TMPDIR` when it is set); a question or blocked.md goes in the item '
            'folder the prompt names.')


def deny(reason: str) -> dict:
    return {'decision': 'deny', 'reason': reason[:MAX_REASON]}


def run_group(group: str, payload: bytes) -> tuple[int, bytes, bytes]:
    """Loads hooks/check-write-edit.py, runs one of its groups and returns its exit code, stdout and stderr."""
    return load('check_write_edit', os.path.join(HOOKS, 'check-write-edit.py')).run_group(group, payload)


def decide(raw: bytes, git_bash: bool = False) -> dict | None:
    """Returns the deny answer for Vibe, or None to allow. `git_bash`: Vibe runs this hook, and so its tools, in Git Bash."""
    try:
        data = json.loads(raw.decode('utf-8'))
    except ValueError:
        return deny('the hook input is not JSON, so the call is denied.')
    if not isinstance(data, dict):
        return deny('the hook input is not a JSON object, so the call is denied.')
    tool = data.get('tool_name')
    if not isinstance(tool, str) or not tool:
        return deny('the hook input has no tool name, so the call is denied.')
    if tool in FILE_TOOLS:
        group, claude_name = 'write-edit', FILE_TOOLS[tool]
    elif tool in SHELL_TOOLS:
        group, claude_name = 'shell', SHELL_TOOLS[tool]
    elif tool in READ_TOOLS:
        group, claude_name = 'read', READ_TOOLS[tool]
    else:
        return None
    tool_input = data.get('tool_input')
    if not isinstance(tool_input, dict):
        return deny(f'the {tool} call has no arguments the checks can read, so it is denied.')
    if tool in TYPED_TEXT_TOOLS:
        if tool_input.get('bytes_base64') or tool_input.get('bytesBase64'):
            return deny(f'the {tool} call sends bytes the checks cannot read, so it is denied.')
        if tool_input.get('text') is None and isinstance(tool_input.get('control'), list):
            return None  # only control keys (Ctrl+C, Enter): no command text; each chunk of typed text is checked when sent
        tool_input = {'command': tool_input.get('text')}
    if group == 'shell' and not isinstance(tool_input.get('command'), str):
        return deny(f'the {tool} call has no command text the checks can read, so it is denied.')
    # The checks read the command as this process's environment and shell would run it
    if group == 'shell' and (tool_input.get('env') not in (None, {}) or tool_input.get('shell') not in (None, '')):
        return deny(f'the {tool} call sets `env` or `shell`, which the checks do not read, so it is denied. Leave both out and '
                    "set the variable in the command: `NAME=value command` in bash, `$env:NAME = 'value'; command` in PowerShell.")
    if claude_name == 'Read' and not isinstance(tool_input.get('file_path'), str):
        return deny(f'the {tool} call has no file path the checks can read, so it is denied.')
    if group == 'write-edit':
        path, text = tool_input.get('file_path'), tool_input.get('content' if claude_name == 'Write' else 'new_string')
        if not (isinstance(path, str) and path and isinstance(text, str)):
            return deny(f'the {tool} call has no file path and text the checks can read, so it is denied.')
    starts = [data.get('cwd')]  # the folders the checks run from: the chat's, and the one a shell call names
    if group == 'shell' and tool not in TYPED_TEXT_TOOLS and tool_input.get('cwd') is not None:
        chat = data.get('cwd') or os.getcwd()
        folder = call_folder(tool_input['cwd'], chat)
        if folder is None:
            return deny(f'the {tool} call names a start folder (`cwd`) that the checks cannot read, so it is denied. Give the '
                        'full path of a folder that exists, or leave `cwd` out.')
        if os.path.realpath(folder) != os.path.realpath(chat):
            starts.append(folder)
    names = [claude_name]  # the readings of the call: a stop of any of them counts
    if WINDOWS and tool in UNNAMED_SHELL_TOOLS and not git_bash:
        names.append('PowerShell')
    if group == 'shell':  # a builder run may push nowhere, any other chat not to main
        check = builder_problem if os.environ.get('RS_VIBE_BUILDER') else main_push_problem
        for name, (number, start) in itertools.product(names, enumerate(starts)):
            extra = {'typed': True} if tool in TYPED_TEXT_TOOLS and check is main_push_problem else {}
            problem = check(tool_input['command'], name == 'PowerShell', start, number + 1 < len(starts), **extra)
            if problem:
                return deny(problem)
    if group == 'write-edit' and os.environ.get('RS_VIBE_BUILDER'):
        problem = write_problem(tool_input.get('file_path'), data.get('cwd'))
        if problem:
            return deny(problem)
    for name, (number, start) in itertools.product(names, enumerate(starts)):
        payload = {'hook_event_name': 'PreToolUse', 'tool_name': name, 'tool_input': tool_input,
                   'cwd': start, 'typed': tool in TYPED_TEXT_TOOLS}
        if number:  # the chat's folder stays the only one a delete may take from
            payload['project'] = data.get('cwd') or os.getcwd()
        if number + 1 < len(starts):
            payload['more_folders'] = True  # a script that is not in this folder is judged from the next one
        code, out, err = run_group(group, json.dumps(payload).encode('utf-8'))
        reason = err.decode('utf-8', 'replace').strip()
        if code == 2:
            return deny(reason or 'a check blocked this call.')
        if code != 0:
            return deny(f'a check failed (exit code {code}), so the call is denied. {reason}')
        if out.strip():  # no check prints hook JSON when it allows; one that starts to must be mapped here first
            return deny('a check printed hook JSON that this adapter does not map, so the call is denied.')
    return None


def main() -> None:
    try:
        # PowerShell has no $BASH_VERSION, so only Git Bash leaves a digit here
        git_bash = any(re.match(r'bash=\d', argument) for argument in sys.argv[1:])
        answer = decide(sys.stdin.buffer.read(), git_bash)
    except BaseException as error:  # the hook must end with exit 0 and JSON, whatever went wrong
        answer = deny(f'the hook failed ({type(error).__name__}: {error}), so the call is denied.')
    if answer is not None:
        sys.stdout.write(json.dumps(answer))
        sys.stdout.flush()
    sys.exit(0)


if __name__ == '__main__':
    main()
