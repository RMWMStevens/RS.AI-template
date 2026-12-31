"""Runs RS.AI's Write/Edit and shell checks for Mistral Vibe's `pre_tool` hook.

`~/.vibe/hooks.toml` (written by `setup.py --vibe`) calls this file as one strict `pre_tool` hook, so it sees every tool
call. What Vibe 3.2.7 does with a hook (vibe/app_server/_hook_runner.py, `_interpret_pre_tool`):
- Input, JSON on stdin: `tool_name` (the qualified name, such as `file_system.write_file`; the shell tools `git_bash` and
  `powershell` come bare), `tool_input` (the tool's arguments, same keys as Claude's: `file_path`, `content`, `old_string`,
  `new_string`, `command`), `cwd`, `session_id`.
- Output: exit 0 with nothing allows the call; `{"decision": "deny", "reason": ...}` skips it, also under `--auto-approve`.
  With `strict = true`, a non-zero exit, a timeout or output that is not a JSON object denies the call. Vibe adds the hook's
  name to the reason it shows, so the reasons here do not name the guard.

Under a run of the autopilot's Vibe backend or of `/rs:maintain`'s fix step (the environment holds `RS_VIBE_BUILDER`, set by
scripts/vibe_run.py) it also denies `git push`, every `gh` call, the autopilot's `merge`, `revert` and `unhold`, and a write
or edit outside the folders in `RS_VIBE_ALLOW`.

This file maps the tool names to Claude's (`Write`, `Edit`, `Bash`, `PowerShell`, `Read`, `Grep`) and runs the same group of checks as
settings.json does, through `run_group` of hooks/check-write-edit.py. It always exits 0 with nothing or a JSON object. It fails
closed: input it cannot read, a guarded call with no usable arguments, a check that crashes and a check that prints anything
it does not map are denied. Tools no check covers (web searches, subagents, MCP tools) pass.

A shell call may name its own start folder (`cwd`, Vibe 3.2.9). The shell checks then run twice: from the chat's folder, and
from the named one, where the chat's folder stays the project. Either run can deny. A `cwd` that names no folder is denied.
"""
import importlib.util
import json
import os
import sys

HOOKS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks')
# The names Vibe sends, qualified or bare; an MCP tool that happens to end in `edit` or `bash` is not one of them.
FILE_TOOLS = {'file_system.write_file': 'Write', 'write_file': 'Write', 'file_system.edit': 'Edit', 'edit': 'Edit'}
SHELL_TOOLS = {'file_system.bash': 'Bash', 'bash': 'Bash', 'git_bash': 'Bash', 'powershell': 'PowerShell',
               'process.start': 'Bash', 'process.write': 'Bash', 'bash_stdin': 'Bash', 'git_bash_stdin': 'Bash',
               'powershell_stdin': 'PowerShell'}
# Of those, the tools that type text into a running process or shell: a shell reads it as commands. The command is in `text`.
TYPED_TEXT_TOOLS = {'process.write', 'bash_stdin', 'git_bash_stdin', 'powershell_stdin'}
READ_TOOLS = {'file_system.read_file': 'Read', 'read_file': 'Read', 'file_system.grep': 'Grep', 'grep': 'Grep'}
MAX_REASON = 4000
GUARD = os.path.join(os.path.dirname(HOOKS), 'scripts', 'autopilot', 'hooks', 'guard.py')


def load(name: str, path: str):
    """Returns the Python file at `path` as a module."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def builder_problem(command: str, powershell: bool, cwd: str | None) -> str | None:
    """Returns why a Vibe builder run (`RS_VIBE_BUILDER`, set by scripts/vibe_run.py) may not run `command`, or None: only the
    loop pushes and talks to GitHub, and only the /rs:autopilot chat merges or clears a hold. Uses the parser of the
    autopilot's guard.py, which reads paths, `.exe`, quotes and `bash -c` / `powershell -Command`."""
    return load('autopilot_guard', GUARD).builder_problem(command, powershell, cwd)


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
    system temp folder, plus the `--allow` folders the loop adds). The path is made absolute from the tool's folder, and
    `~`, `..` and links are resolved. A run with no list may write nowhere."""
    allowed = [f for f in os.environ.get('RS_VIBE_ALLOW', '').split(os.pathsep) if f]
    if not allowed:
        return ('a builder run has no folder it may write in (RS_VIBE_ALLOW is empty), so every write is denied: start the run '
                'with scripts/vibe_run.py, which sets it.')
    if not isinstance(file_path, str) or not file_path:
        return 'the write has no file path the checks can read, so it is denied.'
    base = cwd if isinstance(cwd, str) and cwd else os.getcwd()
    target = os.path.normcase(os.path.realpath(os.path.join(base, os.path.expanduser(file_path))))  # Vibe reads `~` as home
    for folder in allowed:
        root = os.path.normcase(os.path.realpath(folder))
        if target == root or target.startswith(root.rstrip(os.sep) + os.sep):
            return None
    near = next((folder for folder in allowed if misspelled(target, folder)), None)
    if near:
        return (f'{file_path} is outside the folders a builder run may write in, and its name is almost that of {near}: check '
                'the spelling, and write there.')
    return (f'a builder run may write only in {"; ".join(allowed)}, and {file_path} is outside them. Write in the worktree, '
            'and a scratch file in the system temp folder; a question or blocked.md goes in the item folder the prompt names.')


def deny(reason: str) -> dict:
    return {'decision': 'deny', 'reason': reason[:MAX_REASON]}


def run_group(group: str, payload: bytes) -> tuple[int, bytes, bytes]:
    """Loads hooks/check-write-edit.py, runs one of its groups and returns its exit code, stdout and stderr."""
    return load('check_write_edit', os.path.join(HOOKS, 'check-write-edit.py')).run_group(group, payload)


def decide(raw: bytes) -> dict | None:
    """Returns the deny answer for Vibe, or None to allow."""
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
    if group == 'shell' and os.environ.get('RS_VIBE_BUILDER'):
        for start in starts:
            problem = builder_problem(tool_input['command'], claude_name == 'PowerShell', start)
            if problem:
                return deny(problem)
    if group == 'write-edit' and os.environ.get('RS_VIBE_BUILDER'):
        problem = write_problem(tool_input.get('file_path'), data.get('cwd'))
        if problem:
            return deny(problem)
    for number, start in enumerate(starts):
        payload = {'hook_event_name': 'PreToolUse', 'tool_name': claude_name, 'tool_input': tool_input,
                   'cwd': start, 'typed': tool in TYPED_TEXT_TOOLS}
        if number:  # the chat's folder stays the only one a delete may take from
            payload['project'] = data.get('cwd') or os.getcwd()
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
        answer = decide(sys.stdin.buffer.read())
    except BaseException as error:  # the hook must end with exit 0 and JSON, whatever went wrong
        answer = deny(f'the hook failed ({type(error).__name__}: {error}), so the call is denied.')
    if answer is not None:
        sys.stdout.write(json.dumps(answer))
        sys.stdout.flush()
    sys.exit(0)


if __name__ == '__main__':
    main()
