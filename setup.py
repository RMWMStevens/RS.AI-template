"""Link RS.AI into this PC's user-level Claude Code config (~/.claude).

Run it once after you copy or clone RS.AI, and again after you move the folder:

    python setup.py

What it does:
- links ~/.claude/commands/rs and ~/.claude/agents/rs to the folders in RS.AI
  (a junction on Windows, a symlink elsewhere);
- copies the rules, guardrails and conventions into ~/.claude/rules/rs-ai, and
  the me/ files into ~/.claude/rules/rs-me (hooks/sync-rules.py; Claude Code does
  not follow a link in a rules folder, so these are copies that a SessionStart hook
  keeps fresh; the same hook, and a SessionEnd hook at the end of each chat, sync
  me/ and projects/ with GitHub through hooks/me-sync.py);
- merges settings/settings.template.json into ~/.claude/settings.json, with a backup
  when it changes something;
- on Windows, registers two scheduled tasks that create the CLAUDE_CLIENT_PRESENCE_FILE
  marker when you log on or unlock and delete it when you lock. While it exists,
  Claude Code sends no phone push for a prompt;
- on Windows, sets the Windows Terminal bell to flash without a sound, so the bell of
  hooks/bell.sh does not play the Windows alert sound. A bellStyle of your own stays.

With --vibe it also makes ~/.vibe when Mistral Vibe is installed but never started, and writes
~/.vibe/AGENTS.md there, the rules in one file for Vibe (hooks/sync-rules.py), and ~/.vibe/hooks.toml,
the guard that runs the Write/Edit and shell checks of the hooks for every Vibe tool call (vibe/pre-tool.py).
It also lets Vibe's read and write tools use the inbox, ~/.rs-ai/inbox.md, without asking
(~/.vibe/config.toml gets these entries, the rest stays). Once ~/.vibe exists, a plain run and each
chat start keep AGENTS.md current; a plain run also keeps a generated hooks.toml and those entries
current. A hooks.toml of your own is never overwritten: setup stops and says how to add the hook.

It changes nothing in your projects and leaves ~/.claude/CLAUDE.md alone.
Running it twice gives the same result.

An add-on (addons/*/setup.py) adds its own part; its docstring says what it does.
"""

import functools
import glob
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

RS = Path(__file__).resolve().parent
RS_POSIX = RS.as_posix()
CLAUDE_HOME = Path.home() / ".claude"
VIBE_HOME = Path(os.environ.get("VIBE_HOME") or Path.home() / ".vibe").expanduser()  # Vibe's config folder; hooks/sync-rules.py writes its AGENTS.md there

LINKS = {
    CLAUDE_HOME / "commands" / "rs": RS / "commands",
    CLAUDE_HOME / "agents" / "rs": RS / "agents",
}


def fail(message: str) -> None:
    print(f"\nSetup stopped: {message}", file=sys.stderr)
    sys.exit(1)


def in_worktree() -> bool:
    """True when this checkout is a git worktree: its .git is a file that points at the main checkout's git dir,
    where the main checkout's .git is a folder. A separate clone or a plain folder copy is not detected."""
    return (RS / ".git").is_file()


def guard_worktree(script: str = "setup.py") -> None:
    """Refuses to run from a worktree. What this setup writes (the ~/.claude links, settings.json, the scheduled
    tasks, ~/.vibe/hooks.toml) would point at the worktree, and removing the worktree after a merge then breaks
    every chat on this PC. There is no opt-out flag: an opted-in run would persist hook commands that refuse at
    every later chat start. `script` names the caller in the message."""
    if not in_worktree():
        return
    fail(f"{script} runs from a worktree ({RS.as_posix()}), and what it writes would point at that worktree. "
         "Removing the worktree after a merge then breaks every chat on this PC. "
         f"Fix: run `python {script}` from the main checkout.")


# The lowest Python the hook tests have run on. The code itself needs 3.11 or later;
# setup.ps1 installs the newest release.
MIN_PYTHON = (3, 13)
PYTHON_FIX = ("Run setup.ps1 (it installs the newest Python through the Python install "
              "manager), open a new terminal and run this again.")


def python_on_path_version() -> tuple:
    """The version of the `python` the hooks will run, or () when it does not run.

    It resolves `python` on PATH first: Windows would otherwise start the python next
    to the running interpreter, which need not be the one on PATH.
    """
    python = shutil.which("python")
    if python is None:
        return ()
    try:
        result = subprocess.run([python, "-c", "import sys; print(*sys.version_info[:3])"],
                                capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return ()
    parts = result.stdout.split()
    if result.returncode != 0 or len(parts) != 3:
        return ()
    return tuple(int(part) for part in parts)


def git_bash() -> "Path | None":
    """Git Bash, found the way Claude Code finds it: the env setting, or next to git."""
    configured = os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")
    if configured:
        return Path(configured) if Path(configured).is_file() else None
    git = shutil.which("git")
    if git is None:
        return None
    for root in Path(git).resolve().parents:
        candidate = root / "bin" / "bash.exe"
        if candidate.is_file():
            return candidate
    return None


def check_tools() -> None:
    if sys.version_info[:2] < MIN_PYTHON:
        fail(f"this is Python {sys.version.split()[0]}; RS.AI needs "
             f"{'.'.join(map(str, MIN_PYTHON))} or later. {PYTHON_FIX}")
    version = python_on_path_version()
    if not version:
        fail("`python` does not run. The hooks run as `python ...`. If Windows opens the "
             "Microsoft Store instead, open Settings > Apps > Advanced app settings > App "
             "execution aliases, turn off the two 'App Installer' python entries and turn on "
             f"'Python (default)'. Otherwise: {PYTHON_FIX}")
    if version[:2] < MIN_PYTHON:
        fail(f"the `python` on PATH ({shutil.which('python')}) is {'.'.join(map(str, version))}; "
             f"the hooks need {'.'.join(map(str, MIN_PYTHON))} or later. Uninstall that Python "
             f"or move it after the newer one in PATH. {PYTHON_FIX}")
    if os.name == "nt" and git_bash() is None:
        fail("Git Bash was not found. Claude Code's Bash tool needs it, and so do the time and "
             "bell hooks, which are bash scripts. Run setup.ps1 (it installs Git for Windows), or set "
             "CLAUDE_CODE_GIT_BASH_PATH to your bash.exe, then run this again.")


def is_link(path: Path) -> bool:
    return path.is_junction() or path.is_symlink()


def points_to(link: Path, target: Path) -> bool:
    try:
        return is_link(link) and link.resolve() == target.resolve()
    except OSError:
        return False


def make_link(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    if points_to(link, target):
        print(f"ok      {link} -> {target}")
        return
    if link.is_junction():
        os.rmdir(link)
    elif link.is_symlink():
        link.unlink()
    elif link.exists():
        fail(f"{link} exists and is a real folder or file, not a link. "
             "Move it away (or merge it into RS.AI) and run this again.")
    if os.name == "nt":
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                                capture_output=True, text=True)
        if result.returncode != 0:
            fail(f"mklink /J {link} failed: {result.stderr.strip() or result.stdout.strip()}")
    else:
        link.symlink_to(target, target_is_directory=True)
    print(f"linked  {link} -> {target}")


def sync_rules() -> None:
    result = subprocess.run([sys.executable, "-I", str(RS / "hooks" / "sync-rules.py"), "--copy-only"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode == 2 and "--vibe" not in sys.argv[1:]:  # a Vibe problem: the Claude copies are done
        print(f"warning {result.stderr.strip()}", file=sys.stderr)
    elif result.returncode != 0:
        fail(result.stderr.strip() or "hooks/sync-rules.py failed")
    print(result.stdout.strip() or "ok      rules already in sync")


def prepare_vibe() -> None:
    if not shutil.which("vibe"):
        fail("--vibe needs Mistral Vibe, and `vibe` is not on PATH. Fix: install it "
             "(https://docs.mistral.ai/vibe/), then run `python setup.py --vibe` again.")
    VIBE_HOME.mkdir(exist_ok=True)


VIBE_HOOKS_MARK = "# Generated by RS.AI `python setup.py --vibe`. Do not edit: the next run overwrites this file.\n"
VIBE_HOOK_BLOCK = ("[[hooks]]\n"
                   'name = "rs-ai-guard"\n'
                   'type = "pre_tool"\n'
                   "command = \"python -I '{rs}/vibe/pre-tool.py'\"\n"
                   "strict = true\n"
                   "timeout = 30\n"
                   'description = "RS.AI checks for writes, edits and shell commands (vibe/pre-tool.py)"\n')


def render_vibe_hooks() -> str:
    """Returns the text of ~/.vibe/hooks.toml: one strict `pre_tool` hook that runs vibe/pre-tool.py for every tool call.
    There is no `match`: a wrong spelling there would never fire and say nothing, so the adapter picks by tool name.
    Vibe runs the command in the shell of its `bash` tool (Git Bash here), so the path is single-quoted: that works in
    PowerShell too."""
    if any(c in RS_POSIX for c in "'\"\\"):
        fail(f"the RS.AI folder {RS_POSIX} has a quote or a backslash in its path, which the Vibe hook command "
             "cannot hold. Fix: move the folder to a path without them, then run `python setup.py --vibe` again.")
    return VIBE_HOOKS_MARK + "\n" + VIBE_HOOK_BLOCK.format(rs=RS_POSIX)


def write_vibe_hooks() -> bool:
    """Writes ~/.vibe/hooks.toml and returns whether it changed. A file without the generated mark is yours: stops."""
    path = VIBE_HOME / "hooks.toml"
    if "unittest" in sys.modules and path.parent.resolve() == (Path.home() / ".vibe").resolve() and in_worktree():
        # A test run from a worktree would point the real hooks.toml at the worktree: once it is removed, Vibe skips every tool call
        fail("a test is about to write the real ~/.vibe/hooks.toml from a worktree. Fix: patch setup.VIBE_HOME to a temp folder in that test.")
    text = render_vibe_hooks()
    if path.exists():
        current = path.read_text(encoding="utf-8")
        if not current.startswith(VIBE_HOOKS_MARK):
            fail(f"{path} was not written by this setup, so it is not overwritten. Fix: add this block to it by hand "
                 f"(it has this PC's path), or move the file away and run `python setup.py --vibe` again:\n\n"
                 + VIBE_HOOK_BLOCK.format(rs=RS_POSIX))
        if current == text:
            return False
    path.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote   {path}")
    return True


def vibe_hooks_are_ours() -> bool:
    path = VIBE_HOME / "hooks.toml"
    return path.is_file() and path.read_text(encoding="utf-8").startswith(VIBE_HOOKS_MARK)


INBOX_TOOLS = ("read_file", "write_file", "edit")  # adding a line to a file takes a read first


def vibe_inbox_grant() -> str:
    """Returns Vibe's allowlist entry for exactly the inbox file (the `vibe-path:exact:` form of vibe/permissions.py)."""
    return f"vibe-path:exact:{(Path.home() / '.rs-ai' / 'inbox.md').resolve().as_posix()}"


def add_allow_entry(text: str, tool: str, entry: str) -> str:
    """Returns the TOML text with `entry` first in `allowlist_extra` of `[tools.<tool>]`, the rest untouched."""
    newline = "\r\n" if "\r\n" in text else "\n"
    value = json.dumps(entry, ensure_ascii=False)
    header = re.search(rf"^[ \t]*\[tools\.{tool}\][^\r\n]*", text, re.MULTILINE)
    if header is None:
        end = newline if text and not text.endswith("\n") else ""
        return f"{text}{end}{newline}[tools.{tool}]{newline}allowlist_extra = [{value}]{newline}"
    after = re.compile(r"^[ \t]*\[", re.MULTILINE).search(text, header.end())
    found = re.compile(r"^[ \t]*allowlist_extra[ \t]*=[ \t]*\[", re.MULTILINE).search(
        text, header.end(), after.start() if after else len(text))
    if not found:
        return f"{text[:header.end()]}{newline}allowlist_extra = [{value}]{text[header.end():]}"
    rest = text[found.end():]
    gap = "" if rest.startswith(("\n", "\r\n")) else " "
    return f"{text[:found.end()]}{newline}    {value},{gap}{rest}"


def allow_vibe_inbox() -> None:
    """Lets Vibe's file tools use the inbox without asking, so a chat in a project folder can add its line (rules/core.md):
    Vibe asks for a file outside its working folder. config.toml is yours, so only these entries are added."""
    import tomllib  # here: a Python older than 3.11 still gets the message of check_tools()
    path = VIBE_HOME / "config.toml"
    grant = vibe_inbox_grant()
    old = path.read_bytes().decode("utf-8") if path.exists() else ""
    new = old
    try:
        wanted = tomllib.loads(old)
        for tool in INBOX_TOOLS:
            section = wanted.setdefault("tools", {}).setdefault(tool, {})
            entries = section.get("allowlist_extra", [])
            if grant not in entries:
                section["allowlist_extra"] = [grant, *entries]
                new = add_allow_entry(new, tool, grant)
        readable = tomllib.loads(new) == wanted
    except (tomllib.TOMLDecodeError, TypeError, AttributeError):
        readable = False
    if not readable:
        fail(f"{path} could not be changed safely. Fix: add the line `{json.dumps(grant, ensure_ascii=False)}` to "
             f"`allowlist_extra` of {', '.join(f'[tools.{tool}]' for tool in INBOX_TOOLS)} by hand, then run "
             "`python setup.py --vibe` again.")
    if new == old:
        return
    if path.exists():
        back_up(path)
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_bytes(new.encode("utf-8"))
    os.replace(temp, path)
    print(f"allowed {path}: Vibe reads and writes ~/.rs-ai/inbox.md without asking")


def load_template() -> dict:
    raw = (RS / "settings" / "settings.template.json").read_text(encoding="utf-8")
    return json.loads(raw.replace("{RS}", RS_POSIX).replace("{CLAUDE_HOME}", CLAUDE_HOME.as_posix()))


RS_HOOK_FILES = ("check-write-edit.py", "sync-rules.py", "time-context.sh",
                 "allow-shell-commands.py", "me-sync.py", "check-fork-size.py", "compaction.py",
                 "check-work-artifacts.py", "bell.sh")


@functools.lru_cache(maxsize=None)
def load_sync_rules():
    """hooks/sync-rules.py as a module. Loaded on first use: the worktree check of main() needs no other file."""
    spec = importlib.util.spec_from_file_location("rs_sync_rules", RS / "hooks" / "sync-rules.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def hook_line(hook: dict) -> str:
    return load_sync_rules().hook_line(hook)


def hook_paths(hook: dict) -> list:
    """The script paths a hook names: an argument of the exec form, or a word of `command` (quoted when it has spaces)."""
    words = [str(a) for a in hook.get("args") or []]
    words += ["".join(word) for word in re.findall(r'"([^"]*)"|\'([^\']*)\'|([^\s"\']+)', str(hook.get("command", "")))]
    return [word for word in words if "/hooks/" in word]


def is_gone(path: str) -> bool:
    """True for a full path with no file there. A path with a variable or `~`, or a relative one, cannot be told."""
    full = os.path.isabs(path) or re.match("[A-Za-z]:/", path)
    return bool(full) and not any(c in path for c in "$%") and not os.path.isfile(path)


def same_named(path: str, scripts: tuple) -> bool:
    return path.rsplit("/hooks/", 1)[1] in scripts


def is_rs_hook(hook: dict, scripts: tuple = None) -> bool:
    """One hook of RS.AI: any script in this RS.AI's hooks folder (so a removed or renamed one goes), or a script with
    an RS.AI name whose file is gone (RS.AI was moved). Such a name in another folder that has the file is not ours.
    With `scripts`, only those names count."""
    for path in hook_paths(hook):
        here = os.path.normcase(path.rsplit("/hooks/", 1)[0]) == os.path.normcase(RS_POSIX)
        if here and (scripts is None or same_named(path, scripts)):
            return True
        if same_named(path, scripts or RS_HOOK_FILES) and is_gone(path):
            return True
    return False


def without_rs_hooks(group: dict, scripts: tuple = None) -> "dict | None":
    """The group without its RS.AI hooks, or None when nothing is left of it."""
    hooks = group.get("hooks", [])
    rest = [h for h in hooks if not is_rs_hook(h, scripts)]
    if len(rest) == len(hooks):
        return group
    return {**group, "hooks": rest} if rest else None


def fill(current: dict, template: dict) -> dict:
    """Adds the template keys that current lacks, at every depth. A value of current always stays."""
    filled = dict(current)
    for key, value in template.items():
        if isinstance(value, dict) and isinstance(filled.get(key), dict):
            filled[key] = fill(filled[key], value)
        else:
            filled.setdefault(key, value)
    return filled


RS_STATUSLINE = re.compile(r'python -I "[^"]*/scripts/statusline\.py"')


def is_rs_statusline(value) -> bool:
    """True for the status line that RS.AI put in settings.json, also from a folder it has left. Only the exact
    command the template writes counts, so another setup's own status line of the same file name stays."""
    return isinstance(value, dict) and bool(RS_STATUSLINE.fullmatch(str(value.get("command", ""))))


OLD_SOURCE_CONTROL = ("**Source control**: GitHub. Repos are private unless the remote shows otherwise. `main` is "
                      "protected by convention: changes go through a branch and a PR that the user merges; no force-push.")


def merge(current: dict, template: dict, scripts: tuple = None) -> dict:
    """Returns `current` with the template merged in. `scripts` names the only RS.AI hooks to replace."""
    merged = dict(current)
    if is_rs_statusline(merged.get("statusLine")):
        del merged["statusLine"]
    for key, value in template.items():
        if key == "hooks":
            hooks = dict(merged.get("hooks", {}))
            for event in set(hooks) | set(value):
                kept = [without_rs_hooks(g, scripts) for g in hooks.get(event, [])]
                hooks[event] = [g for g in kept if g is not None] + value.get(event, [])
                if not hooks[event]:
                    del hooks[event]
            merged["hooks"] = hooks
        elif key == "permissions":
            perms = dict(merged.get("permissions", {}))
            for name, rule in value.items():
                if isinstance(rule, list):
                    existing = perms.get(name, [])
                    perms[name] = existing + [r for r in rule if r not in existing]
                else:
                    perms.setdefault(name, rule)
            merged["permissions"] = perms
        elif isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = fill(merged[key], value)
        else:
            merged.setdefault(key, value)
    if "preferredNotifChannel" not in template:  # a part of the template: the values here are that PC's own
        return merged
    if merged.get("preferredNotifChannel") == "terminal_bell":  # old template value, replaced 13 Dec 2026 by bell.sh
        merged["preferredNotifChannel"] = template["preferredNotifChannel"]
    models = merged.get("modelSettings")
    opus = models.get("claude-opus-5-5") if isinstance(models, dict) else None
    if isinstance(opus, dict) and opus.get("autoCompactWindow") == 1000000:  # old template value, dropped 13 Dec 2026
        merged["modelSettings"] = {**merged["modelSettings"],
                                   "claude-opus-5-5": {k: v for k, v in opus.items() if k != "autoCompactWindow"}}
    if merged.get("autoCompactWindow") == 283000:  # old template value for every model, now per Sonnet model (21 Dec 2026)
        del merged["autoCompactWindow"]
    env = merged.get("env")
    if isinstance(env, dict) and env.get("CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS") == "350000":  # old template value, dropped 16 Dec 2026
        merged["env"] = {k: v for k, v in env.items() if k != "CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS"}
    auto = merged.get("autoMode")
    lines = auto.get("environment") if isinstance(auto, dict) else None
    if "autoMode" in template and isinstance(lines, list) and OLD_SOURCE_CONTROL in lines:  # old line, replaced 22 Dec 2026
        new = next(line for line in template["autoMode"]["environment"] if line.startswith("**Source control**"))
        lines = [new if line == OLD_SOURCE_CONTROL else line for line in lines if line != new]
        merged["autoMode"] = {**auto, "environment": lines}
    return merged


def back_up(settings: Path) -> None:
    backup = settings.with_name(f"{settings.name}.{datetime.now():%Y%m%d-%H%M%S}.bak")
    if backup.exists():  # two writes in one second: the first backup holds the file as it was
        return
    shutil.copy2(settings, backup)
    print(f"backup  {backup}")


def print_kept_hooks(settings: Path, merged: dict, template: dict, scripts: tuple = None) -> None:
    """Names each kept hook that has an RS.AI script name but another folder: an old copy of RS.AI would run twice."""
    ours = [h for groups in template.get("hooks", {}).values() for group in groups for h in group.get("hooks", [])]
    for groups in merged.get("hooks", {}).values():
        for hook in (h for group in groups for h in group.get("hooks", [])):
            if hook not in ours and any(same_named(p, scripts or RS_HOOK_FILES) for p in hook_paths(hook)):
                print(f"kept    {hook_line(hook)}: another folder's hook. If it is an old copy of RS.AI, "
                      f"remove it from {settings}")


def merge_settings(template: dict, home: Path = None, scripts: tuple = None) -> dict:
    """Merges the template into settings.json of the folder (default: ~/.claude) and returns the settings as saved."""
    settings = (home or CLAUDE_HOME) / "settings.json"
    current = {}
    if settings.exists():
        try:
            current = json.loads(settings.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            fail(f"{settings} is not valid JSON ({error}). Fix it and run this again.")
    merged = merge(current, template, scripts)
    print_kept_hooks(settings, merged, template, scripts)
    if merged == current:
        print(f"ok      {settings} already has the RS.AI settings")
        return merged
    if settings.exists():
        back_up(settings)
    settings.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"merged  {settings}")
    return merged


PRESENCE_ENV = "CLAUDE_CLIENT_PRESENCE_FILE"
PRESENCE_ON = "RS.AI presence on"
PRESENCE_OFF = "RS.AI presence off"


def presence_task_xml(user: str, at_pc: bool, marker: str) -> str:
    """Task Scheduler XML for one presence task, run as `user`.

    The "on" task runs `pythonw` from PATH: it opens no window, and PATH follows a Python
    upgrade, the same as for the hooks. The "off" task needs no Python, so with a broken
    Python the marker is still deleted on lock and the pushes come as before.
    """
    who = f"<UserId>{escape(user)}</UserId>"
    if at_pc:
        triggers = (f"<LogonTrigger>{who}</LogonTrigger>"
                    f"<SessionStateChangeTrigger><StateChange>SessionUnlock</StateChange>{who}"
                    "</SessionStateChangeTrigger>")
        command = "pythonw.exe"
        code = "import pathlib, sys; pathlib.Path(sys.argv[1]).touch()"
        arguments = subprocess.list2cmdline(["-I", "-c", code, marker])
    else:
        triggers = (f"<SessionStateChangeTrigger><StateChange>SessionLock</StateChange>{who}"
                    "</SessionStateChangeTrigger>")
        command = r"%SystemRoot%\System32\cmd.exe"
        path = str(Path(marker))
        arguments = f'/d /c if exist "{path}" del /f /q "{path}"'
    # Task Scheduler skips a task on battery power unless the settings say otherwise.
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>{triggers}</Triggers>
  <Principals><Principal id="Author">{who}<LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT1M</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(command)}</Command><Arguments>{escape(arguments, {'"': "&quot;"})}</Arguments></Exec></Actions>
</Task>
"""


def register_presence_tasks(settings: dict) -> None:
    """Keeps the presence marker in step with the screen lock (Windows only).

    The settings value wins over the template; set it to "" to skip the tasks.
    """
    marker = settings.get("env", {}).get(PRESENCE_ENV)
    if os.name != "nt" or not marker:
        return
    if shutil.which("pythonw") is None:
        fail(f"`pythonw` is not on PATH; the '{PRESENCE_ON}' task runs it. {PYTHON_FIX}")
    user = f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"
    with tempfile.TemporaryDirectory() as folder:
        xml = Path(folder) / "task.xml"
        # "off" first: on its own it only deletes the marker, so the pushes come as before.
        for name, at_pc in ((PRESENCE_OFF, False), (PRESENCE_ON, True)):
            xml.write_text(presence_task_xml(user, at_pc, marker), encoding="utf-16")
            result = subprocess.run(["schtasks", "/create", "/tn", name, "/xml", str(xml), "/f"],
                                    capture_output=True, text=True)
            if result.returncode != 0:
                fail(f"schtasks could not register '{name}': "
                     f"{result.stderr.strip() or result.stdout.strip()}. Check in Task Scheduler "
                     "that no policy blocks new tasks, then run this again. To skip the tasks, "
                     f"set {PRESENCE_ENV} to \"\" in the env of {CLAUDE_HOME / 'settings.json'}.")
            print(f"task    {name}")
    # You are at the PC while setup runs.
    Path(marker).touch()


# Windows Terminal plays the Windows alert sound for a bell unless bellStyle says otherwise.
SILENT_BELL = ["window", "taskbar"]


def terminal_settings_files(local_app_data: Path) -> list:
    """The settings.json of each Windows Terminal build on this PC (Store, Preview, unpackaged)."""
    packaged = local_app_data.glob("Packages/Microsoft.WindowsTerminal*_8wekyb3d8bbwe/LocalState/settings.json")
    unpackaged = local_app_data / "Microsoft" / "Windows Terminal" / "settings.json"
    return sorted(packaged) + ([unpackaged] if unpackaged.is_file() else [])


def read_terminal_json(path: Path) -> dict:
    """A Windows Terminal settings or fragment file. Stops setup when it is not a plain JSON object."""
    try:
        current = json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        fail(f"{path} is not plain JSON ({error}). Remove its comments and trailing commas "
             "(Windows Terminal does not need them) and run this again.")
    if not isinstance(current, dict):
        fail(f"{path} does not hold a JSON object. Wrap its content in {{}} and run this again.")
    return current


def read_terminal_settings(settings: Path) -> dict:
    """A Windows Terminal settings.json with a "profiles" object. Stops setup on anything else."""
    current = read_terminal_json(settings)
    if not isinstance(current.get("profiles"), dict):
        fail(f'{settings} has no "profiles" object. Change "profiles": [...] into '
             '"profiles": {"defaults": {}, "list": [...]} and run this again.')
    return current


def write_terminal_json(path: Path, current: dict) -> None:
    back_up(path)
    path.write_text(json.dumps(current, indent=4, ensure_ascii=False) + "\n", encoding="utf-8")


def silence_terminal_bell(settings: Path) -> None:
    """Sets profiles.defaults.bellStyle to flash only. A bellStyle of your own stays."""
    current = read_terminal_settings(settings)
    defaults = current["profiles"].setdefault("defaults", {})
    if "bellStyle" in defaults:
        print(f"ok      {settings} has a bellStyle")
        return
    defaults["bellStyle"] = SILENT_BELL
    write_terminal_json(settings, current)
    print(f"bell    {settings}: flashes without a sound")


def silence_terminal_bells() -> None:
    if os.name != "nt":
        return
    files = terminal_settings_files(Path(os.environ["LOCALAPPDATA"]))
    if not files:
        print("skip    no Windows Terminal settings.json yet: start Windows Terminal once and run this again")
    for settings in files:
        silence_terminal_bell(settings)


TRUST = "hasTrustDialogAccepted"


def norm_path(path) -> str:
    return str(path).replace("\\", "/").rstrip("/").lower()


def read_json(path: Path) -> "dict | None":
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def accepted_keys(data: "dict | None", repo: Path) -> list:
    """The keys of `projects` in a `.claude.json` that name the repo (slashes and case as Claude Code wrote them) and are trusted."""
    projects = (data or {}).get("projects")
    if not isinstance(projects, dict):
        return []
    return [key for key, value in projects.items()
            if norm_path(key) == norm_path(repo) and isinstance(value, dict) and value.get(TRUST) is True]


def login_commands() -> str:
    """The commands that log in again, for a message."""
    return "`claude auth login`"


def broken_json(path: Path) -> str:
    return (f"{path} is not valid JSON. Log in to that account again ({login_commands()}), "
            "or move the file away, and run this again.")


def edit_claude_json(path: Path, change) -> None:
    """Applies `change` to a login's `.claude.json`. The file is read again right before the write, backed up, and replaced
    whole, since a running chat rewrites it too. Raises ValueError when it is not a JSON object."""
    data = read_json(path)
    if data is None:
        raise ValueError(broken_json(path))
    change(data)
    back_up(path)
    temp = path.with_name(f".claude.json.{os.getpid()}.tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temp, path)


def add_trust(data: dict, keys: list) -> None:
    """Sets `projects[key].hasTrustDialogAccepted` to true (permissions docs: "trust it by hand")."""
    projects = data.setdefault("projects", {})
    for key in keys:
        projects.setdefault(key, {})[TRUST] = True


# One line: the only GitHub account whose repos a script may trust and the autopilot may merge
OWNER_FILE = RS / "settings" / "github-owner.txt"
NO_OWNER = ("no GitHub account is set: write yours, as GitHub writes it, in settings/github-owner.txt (UTF-8) "
            "in the RS.AI folder")


def github_owner() -> str:
    """The account in OWNER_FILE, "" when the file is missing or holds no account name: then no repo is trusted and
    nothing merges."""
    try:
        name = OWNER_FILE.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeDecodeError):
        return ""
    return name if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", name) else ""


@functools.cache
def run_tree():
    """`run_tree` of scripts/run_tree.py, loaded once: the autopilot holds its state lock while it trusts a repo, so a
    hanging child of git or gh must end at the timeout."""
    spec = importlib.util.spec_from_file_location("run_tree", RS / "scripts" / "run_tree.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.run_tree


def read_command(*args: str) -> str:
    """The output of a command that only reads; raises ValueError when it fails."""
    result = run_tree()(args, 30, text=True, encoding="utf-8", errors="replace",
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0:
        raise ValueError(f"`{args[0]}` failed: {result.stderr.strip()[:200]}")
    return result.stdout.strip()


def github_repo(name: str) -> dict:
    """What github.com says about the repo `name` of the set account. A repo that moved to another account answers with
    that owner."""
    return json.loads(read_command("gh", "api", "--hostname", "github.com", f"repos/{github_owner()}/{name}"))


def trust_refusal(repo: Path, parent: Path) -> str:
    """Why a script may not trust `repo`, "" when it may: a clone directly in `parent` whose one origin URL is a repo of
    the set account on github.com that GitHub says is no fork. Any doubt is a refusal. Only reads the repo."""
    owner = github_owner()
    if not owner:
        return NO_OWNER
    if is_link(repo) or repo.resolve().parent != parent.resolve():
        return f"it is not a folder directly in {parent.as_posix()}"
    git_dir = repo / ".git"
    if is_link(git_dir) or not git_dir.is_dir():
        return "it is not a clone with a .git folder of its own"
    try:
        # --git-dir: a broken .git must not make git read the repo of a folder above
        urls = read_command("git", "--git-dir", str(git_dir), "remote", "get-url", "--all", "origin").splitlines()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return f"git gives no origin URL ({error})"
    # The whole URL, so that another host, owner or path never matches
    origin = rf"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/){owner}/([A-Za-z0-9._-]+?)(?:\.git)?/?"
    match = re.fullmatch(origin, urls[0]) if len(urls) == 1 else None
    if match is None or not match[1].strip("."):
        return f"its origin is not one repo of {owner} on github.com"
    try:
        data = github_repo(match[1])
        if data.get("fork") is not False or data.get("owner", {}).get("login") != owner:
            return "GitHub says it is a fork or has another owner"
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError) as error:
        return f"its fork state could not be read from github.com ({error}; check `gh auth status`)"
    return ""


def trust_key(repo: Path) -> str:
    """The key of the repo in `projects` of a `.claude.json`, as Claude Code writes it on Windows: `C:/Dev/Name`."""
    path = repo.resolve().as_posix()
    return path[:1].upper() + path[1:]


def trust_own_repo(repo: Path, logins: dict, parent: Path) -> tuple:
    """Trusts `repo`, when trust_refusal allows it, in the `.claude.json` of each login of `logins` ({name: path}) that has
    that file. Only the autopilot calls this, for a repo handed to it: setup.py never gives a clone its first trust.
    A repo every login trusts already is not checked, and no trust is ever removed. Returns ([login names written], why not or "",
    {login name: why its file was not written}). Raises OSError or ValueError, with nothing written, when a login file
    cannot be read."""
    trusted_by = {}
    for name, path in logins.items():
        if not path.is_file():
            continue
        data = read_json(path)
        if data is None or not isinstance(data.get("projects", {}), dict):
            raise ValueError(broken_json(path))
        trusted_by[name] = data
    key = trust_key(repo)
    # `key in`: the exact key, which Claude Code reads; another spelling does not count
    missing = [name for name, data in trusted_by.items() if key not in accepted_keys(data, repo)]
    if not missing:
        return [], "", {}
    if why := trust_refusal(repo, parent):
        return [], why, {}
    saved, failed = [], {}
    for name in missing:
        # Also an entry that spells the folder otherwise (`c:/`), such as one of a refused prompt
        keys = [k for k in trusted_by[name].get("projects", {}) if norm_path(k) == norm_path(key) and k != key] + [key]
        try:
            edit_claude_json(logins[name], lambda data: add_trust(data, keys))
            saved.append(name)  # only what is on disk: a login whose write failed is not named
        except (OSError, ValueError) as error:
            failed[name] = str(error)
    return saved, "", failed


def extra_check() -> "int | None":
    """The exit code of a run that only checks and changes nothing, or None for a normal run."""
    return None


def extra_setup() -> None:
    """What an add-on sets up after the Claude part: nothing here."""


def extra_report() -> None:
    """What an add-on prints after `Done.`: nothing here."""


def known_argument(argument: str) -> bool:
    """True for an argument a setup run reads; an add-on (addons/*/setup.py) adds its own."""
    return argument == "--vibe"


def check_arguments(arguments: list) -> None:
    """Stops on an argument nothing reads, so a typo such as `-Second` never runs a plain setup without a word."""
    unknown = [argument for argument in arguments if not known_argument(argument)]
    if unknown:
        fail(f"unknown argument: {' '.join(unknown)}. Fix: see the usage at the top of setup.py (and of "
             "addons/*/setup.py), then run it again.")


def main() -> None:
    if (code := extra_check()) is not None:
        sys.exit(code)
    check_tools()
    CLAUDE_HOME.mkdir(exist_ok=True)
    for link, target in LINKS.items():
        make_link(link, target)
    (CLAUDE_HOME / "rules" / "rs-ai").mkdir(parents=True, exist_ok=True)  # hooks/sync-rules.py fills it only when it is there
    if "--vibe" in sys.argv[1:]:
        prepare_vibe()
    sync_rules()
    register_presence_tasks(merge_settings(load_template()))
    silence_terminal_bells()
    extra_setup()
    if "--vibe" in sys.argv[1:] or vibe_hooks_are_ours():  # last: a hooks.toml of your own stops setup after the Claude part
        write_vibe_hooks()
        allow_vibe_inbox()
    print("\nDone. Start Claude Code in any project and run /memory: it should list "
          "the rules in ~/.claude/rules/rs-ai and rs-me. Then type /rs: to see the commands.")
    extra_report()


for _addon in sorted(glob.glob(os.path.join(RS, "addons", "*", "setup.py"))):
    with open(_addon, encoding="utf-8") as _f:
        exec(compile(_f.read(), _addon, "exec"), globals())


if __name__ == "__main__":
    # At the entry point, not in main(): the test suite calls main() in-process with every write mocked, and it must
    # keep running from a worktree.
    check_arguments(sys.argv[1:])
    guard_worktree()
    main()
