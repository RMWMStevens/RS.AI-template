"""Link RS.AI into this PC's user-level Claude Code config (~/.claude).

Run it once after you copy or clone RS.AI, and again after you move the folder:

    python setup.py

What it does:
- adds a hook at each message that brings the repos next to RS.AI and the chat's own up to date
  (hooks/fresh-code.py), and notes that setup ran, so a later change to the setup files is said in a chat;
- links ~/.claude/commands/rs and ~/.claude/agents/rs to the folders in RS.AI
  (a junction on Windows, a symlink elsewhere);
- copies the rules, guardrails and conventions into ~/.claude/rules/rs-ai, and
  the me/ files into ~/.claude/rules/rs-me (a *-windows.md file of either only on
  Windows; hooks/sync-rules.py; Claude Code does not follow a link in a rules
  folder, so these are copies that a SessionStart hook keeps fresh; the same hook, and a SessionEnd hook at the end of each chat, sync
  me/ and projects/ with GitHub through hooks/me-sync.py);
- merges settings/settings.template.json into ~/.claude/settings.json, with a backup
  when it changes something;
- outside Windows, also sets `CLAUDE_CODE_DISABLE_NOTIFICATION_PRESENCE_CHECK` in the `env`
  of ~/.claude/settings.json, so the local focus check no longer holds a push back while the
  terminal has focus (whether the push reaches the phone is unproven);
- on Windows, registers two scheduled tasks that create the CLAUDE_CLIENT_PRESENCE_FILE
  marker when you log on or unlock and delete it when you lock. While it exists,
  Claude Code sends no phone push for a prompt;
- on Windows, sets the Windows Terminal bell to flash without a sound, so the bell of
  hooks/bell.sh does not play the Windows alert sound. A bellStyle of your own stays;
- on Windows, adds the Windows Terminal profile `RS.AI`, which starts Claude Code in this folder;
- on Windows, installs Pillow for `python` when it is missing (scripts/gallery.py needs it);
- on Windows, says so when AMD Software tracks Python, which can make starts of Python stall for about a second, with the command that stops it
  (scripts/amd_python.py). It changes nothing there itself;
- trusts each clone of your own that lies directly next to RS.AI, for each Claude login and for Vibe, so no trust
  prompt comes there (the account in settings/github-owner.txt, no fork; trust_refusal). The check at a chat's message
  (hooks/fresh-code.py) does the same later, through `--trust-clones`, and the autopilot for the repo of a feature.

With --vibe it also makes ~/.vibe when Mistral Vibe is installed but never started, and writes
~/.vibe/AGENTS.md there, the rules in one file for Vibe (hooks/sync-rules.py), and ~/.vibe/hooks.toml,
the guard that runs the Write/Edit and shell checks of the hooks for every Vibe tool call (vibe/pre-tool.py),
and the hook that brings the repos up to date at a message (hooks/fresh-code.py).
On Windows it adds a second Windows Terminal profile `RS.AI`, right under the first.
It also turns off the usage data Vibe sends and lets Vibe's read and write tools use the inbox,
~/.rs-ai/inbox.md, without asking (~/.vibe/config.toml gets these settings, the rest stays). Once
~/.vibe exists, a plain run and each chat start keep AGENTS.md current; a plain run also keeps a
generated hooks.toml and those settings current. A hooks.toml of your own is never overwritten: setup
stops and says how to add the hook.

It changes nothing in your projects and leaves ~/.claude/CLAUDE.md alone.
Running it twice gives the same result.

An add-on (addons/*/setup.py) adds its own part; its docstring says what it does.
"""

import contextlib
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
import threading
import time
import uuid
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
# setup.ps1 installs 3.15.
MIN_PYTHON = (3, 13)
PYTHON_FIX = "Run setup.ps1 (it installs Python 3.15), open a new terminal and run this again."
GIT_BASH_FIX = ("Run setup.ps1 (it installs Git for Windows), or set CLAUDE_CODE_GIT_BASH_PATH to your bash.exe, then "
                "run this again.")
START_LIMIT = 60  # seconds to start `python` and hear its version; setup.ps1 has the same limit


def python_on_path_version() -> tuple:
    """The version of the `python` the hooks will run, or () when it does not run. Stops setup when starting it hangs.

    It resolves `python` on PATH first: Windows would otherwise start the python next
    to the running interpreter, which need not be the one on PATH.
    """
    python = shutil.which("python")
    if python is None:
        return ()
    done = []  # stays empty while the start hangs

    def ask() -> None:
        try:
            done.append(subprocess.run([python, "-c", "import sys; print(*sys.version_info[:3])"],
                                       capture_output=True, text=True, timeout=START_LIMIT))
        except OSError:
            done.append(None)
        except subprocess.TimeoutExpired:
            pass  # it started and hangs: the same as a start that never returns

    # In a thread: Windows can hang inside the call that starts a program, where the limit of subprocess does not count yet.
    thread = threading.Thread(target=ask, daemon=True)
    thread.start()
    thread.join(START_LIMIT + 5)  # longer than the limit of subprocess, so that it can stop a program that did start
    if not done:
        fail(f"starting `python` ({python}) did not finish within {START_LIMIT} s, so it hangs. Fix: when that path is "
             "under WindowsApps, turn off the python.exe entries in Settings > Apps > Advanced app settings > App "
             f"execution aliases. {PYTHON_FIX}")
    result = done[0]
    if result is None:
        return ()
    parts = result.stdout.split()
    if result.returncode != 0 or len(parts) != 3:
        return ()
    return tuple(int(part) for part in parts)


def pythonw_path(task: str) -> str:
    """The `pythonw.exe` of the Python that runs setup, for the Task Scheduler task `task`. It is a full path, so
    the task does not depend on the PATH or the alias that Task Scheduler sees. It may not be a Microsoft Store one."""
    path = Path(sys.base_prefix) / "pythonw.exe"
    if not path.is_file() or any(part.lower() == "windowsapps" for part in path.parts):
        fail(f"the '{task}' task cannot start {path}: it is missing, or belongs to a Microsoft Store Python. {PYTHON_FIX}")
    return str(path)


def load_script(name: str, path: Path):
    """The Python file at `path` as a module called `name`."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git_bash() -> "Path | None":
    """Git Bash, found the way Claude Code finds it: the env setting, or next to git (scripts/phone_lock.py)."""
    found = load_script("phone_lock", RS / "scripts" / "phone_lock.py").git_bash()
    return Path(found) if found else None


def check_tools() -> None:
    if sys.version_info[:2] < MIN_PYTHON:
        fail(f"this is Python {sys.version.split()[0]}; RS.AI needs "
             f"{'.'.join(map(str, MIN_PYTHON))} or later. {PYTHON_FIX}")
    version = python_on_path_version()
    if not version:
        fail("`python` does not run. The hooks run as `python ...`. If Windows opens the "
             "Microsoft Store instead, open Settings > Apps > Advanced app settings > App "
             f"execution aliases and turn off the python.exe entries. {PYTHON_FIX}")
    if version[:2] < MIN_PYTHON:
        fail(f"the `python` on PATH ({shutil.which('python')}) is {'.'.join(map(str, version))}; "
             f"the hooks need {'.'.join(map(str, MIN_PYTHON))} or later. Uninstall that Python "
             f"or move it after the newer one in PATH. {PYTHON_FIX}")
    if os.name == "nt" and git_bash() is None:
        fail("Git Bash was not found. Claude Code's Bash tool needs it, and so do the time, bell and "
             "Python check hooks, which are bash scripts. " + GIT_BASH_FIX)


def install_pillow() -> None:
    """Installs Pillow for the `python` on PATH: scripts/gallery.py and the picture scripts of stage chats need it.
    Windows only: Debian's Python takes packages from apt (python3-pil)."""
    python = shutil.which("python")
    if os.name != "nt":
        return
    if subprocess.run([python, "-c", "import PIL"], capture_output=True).returncode == 0:
        return
    print("Installing Pillow (pictures for the gallery)...")
    if subprocess.run([python, "-m", "pip", "install", "--quiet", "Pillow"]).returncode != 0:
        print("Pillow was not installed, so scripts/gallery.py cannot convert pictures. Fix: run "
              "`python -m pip install Pillow` and read its error.", file=sys.stderr)


def report_amd_software() -> None:
    """Says on Windows that AMD Software tracks Python, which can make starts of Python stall for about a second, with the command that stops it."""
    if os.name != "nt":
        return
    if line := load_script("amd_python", RS / "scripts" / "amd_python.py").notice():
        print(f"todo    {line}")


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
                   "command = \"python -I '{rs}/vibe/pre-tool.py' bash=$BASH_VERSION\"\n"
                   "strict = true\n"
                   "timeout = 30\n"
                   'description = "RS.AI checks for writes, edits and shell commands (vibe/pre-tool.py)"\n'
                   "\n"
                   "[[hooks]]\n"
                   'name = "rs-ai-fresh-code"\n'
                   'type = "pre_agent"\n'
                   'match = "main"\n'  # not at a subagent's turns: it works from its brief, in the files its chat gave it
                   "command = \"python -I '{rs}/hooks/fresh-code.py'\"\n"
                   "timeout = 30\n"
                   'description = "RS.AI brings the repos up to date before the model reads them (hooks/fresh-code.py)"\n')


def render_vibe_hooks() -> str:
    """Returns the text of ~/.vibe/hooks.toml: one strict `pre_tool` hook that runs vibe/pre-tool.py for every tool call,
    and a `pre_agent` hook that runs hooks/fresh-code.py at each message. The guard has no `match`: a wrong spelling there would never fire and say nothing, so the adapter picks by tool name.
    Vibe runs the command in the shell of its `bash` tool (Git Bash, or PowerShell on Windows without it), so the path is
    single-quoted: that works in both. The guard's `bash=$BASH_VERSION` tells it which one: only Git Bash fills it in."""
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
                 + VIBE_HOOK_BLOCK.format(rs=RS_POSIX)
                 + f"\nWith your own file, setup does not reach {VIBE_HOME / 'config.toml'}: set "
                 "`enable_telemetry = false` above its first [table] line by hand.")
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


def turn_off_telemetry(text: str, present: bool) -> str:
    """Returns the TOML text with the top-level `enable_telemetry = false`, the rest untouched. `present`: the text has
    that key already."""
    if present:
        return re.sub(r"^([ \t]*enable_telemetry[ \t]*=[ \t]*)[^#\r\n]*[^#\s]", r"\1false", text, count=1, flags=re.MULTILINE)
    newline = "\r\n" if "\r\n" in text else "\n"
    return f"enable_telemetry = false{newline}{text}"  # first: after a [table] line it would belong to that table


def write_vibe_config() -> None:
    """Turns off the usage data Vibe sends to Mistral, and lets its file tools use the inbox without asking, so a chat in
    a project folder can add its line (rules/core.md): Vibe asks for a file outside its working folder. config.toml is
    yours, so only these settings change."""
    import tomllib  # here: a Python older than 3.11 still gets the message of check_tools()
    path = VIBE_HOME / "config.toml"
    grant = vibe_inbox_grant()
    old = path.read_bytes().decode("utf-8") if path.exists() else ""
    new = old
    try:
        wanted = tomllib.loads(old)
        if wanted.get("enable_telemetry") is not False:
            new = turn_off_telemetry(new, "enable_telemetry" in wanted)
            wanted["enable_telemetry"] = False
        for tool in INBOX_TOOLS:
            section = wanted.setdefault("tools", {}).setdefault(tool, {})
            entries = section.get("allowlist_extra", [])
            if grant not in entries:
                section["allowlist_extra"] = [grant, *entries]
                new = add_allow_entry(new, tool, grant)
        actual = tomllib.loads(new)
        readable = actual == wanted and actual.get("enable_telemetry") is False  # 0 == False in Python
    except (tomllib.TOMLDecodeError, TypeError, AttributeError):
        readable = False
    if not readable:
        fail(f"{path} could not be changed safely. Fix: by hand, set `enable_telemetry = false` above the first [table] "
             f"line and add the line `{json.dumps(grant, ensure_ascii=False)}` to `allowlist_extra` of "
             f"{', '.join(f'[tools.{tool}]' for tool in INBOX_TOOLS)}, then run `python setup.py --vibe` again.")
    if new == old:
        return
    if path.exists():
        back_up(path)
    write_whole(path, new.encode("utf-8"), keep_mode=True)
    print(f"wrote   {path}: Vibe sends no usage data, and reads and writes ~/.rs-ai/inbox.md without asking")


NOTIFICATION_PRESENCE_ENV = "CLAUDE_CODE_DISABLE_NOTIFICATION_PRESENCE_CHECK"


def load_template() -> dict:
    raw = (RS / "settings" / "settings.template.json").read_text(encoding="utf-8")
    template = json.loads(raw.replace("{RS}", RS_POSIX).replace("{CLAUDE_HOME}", CLAUDE_HOME.as_posix()))
    if os.name != "nt":
        # Claude Code drops a push while the terminal has focus, also when you walked away. Outside Windows you count as away at all times.
        template.setdefault("env", {})[NOTIFICATION_PRESENCE_ENV] = "1"
    return template


RS_HOOK_FILES = ("check-write-edit.py", "sync-rules.py", "time-context.sh",
                 "allow-shell-commands.py", "me-sync.py", "check-fork-size.py", "compaction.py",
                 "bell.sh", "fresh-code.py", "python-check.sh")


@functools.lru_cache(maxsize=None)
def load_sync_rules():
    """hooks/sync-rules.py as a module. Loaded on first use: the worktree check of main() needs no other file."""
    return load_script("rs_sync_rules", RS / "hooks" / "sync-rules.py")


def hook_line(hook: dict) -> str:
    return load_sync_rules().hook_line(hook)


def mark_setup_done() -> None:
    """The stamp that hooks/sync-rules.py checks: without it each chat is told to run setup again."""
    load_sync_rules().mark_setup_done()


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
OLD_USE = ("**Use**: personal software projects on a home Windows PC, mostly .NET Azure Function Apps, scripts and "
           "small web apps.")
# Auto mode lines the template has reworded since: merge() replaces a stored one by the template's line of the same label
OLD_ENVIRONMENT = (OLD_USE, OLD_SOURCE_CONTROL)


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
        elif key == "deniedMcpServers":  # a list that only denies: a line the template gains reaches this PC too
            existing = merged.get(key, [])
            merged[key] = existing + [entry for entry in value if entry not in existing]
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
    if "autoMode" in template and isinstance(lines, list):
        for old in [line for line in OLD_ENVIRONMENT if line in lines]:
            label = old.split(":")[0]
            new = next(line for line in template["autoMode"]["environment"] if line.startswith(label))
            lines = [new if line == old else line for line in lines if line != new]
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
    write_whole(settings, (json.dumps(merged, indent=2, ensure_ascii=False) + "\n").encode("utf-8"), keep_mode=True)
    print(f"merged  {settings}")
    return merged


PRESENCE_ENV = "CLAUDE_CLIENT_PRESENCE_FILE"
PRESENCE_ON = "RS.AI presence on"
PRESENCE_OFF = "RS.AI presence off"


def presence_task_xml(user: str, at_pc: bool, marker: str, pythonw: str) -> str:
    """Task Scheduler XML for one presence task, run as `user`.

    The "on" task runs `pythonw`, which opens no window. The "off" task needs no Python, so
    with a broken Python the marker is still deleted on lock and the pushes come as before.
    """
    who = f"<UserId>{escape(user)}</UserId>"
    if at_pc:
        triggers = (f"<LogonTrigger>{who}</LogonTrigger>"
                    f"<SessionStateChangeTrigger><StateChange>SessionUnlock</StateChange>{who}"
                    "</SessionStateChangeTrigger>")
        command = pythonw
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
    pythonw = pythonw_path(PRESENCE_ON)
    user = f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"
    with tempfile.TemporaryDirectory() as folder:
        xml = Path(folder) / "task.xml"
        # "off" first: on its own it only deletes the marker, so the pushes come as before.
        for name, at_pc in ((PRESENCE_OFF, False), (PRESENCE_ON, True)):
            xml.write_text(presence_task_xml(user, at_pc, marker, pythonw), encoding="utf-16")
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


def terminal_fragment_files(local_app_data: Path, folder: str = "RS.AI") -> list:
    """My own profile fragments for Windows Terminal in this folder. Other apps' fragments are not read."""
    return sorted((local_app_data / "Microsoft" / "Windows Terminal" / "Fragments" / folder).glob("*.json"))


def write_terminal_json(path: Path, current: dict) -> None:
    if path.is_file():
        back_up(path)
    write_whole(path, (json.dumps(current, indent=4, ensure_ascii=False) + "\n").encode("utf-8"), keep_mode=True)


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


# The namespace of the ids that Windows Terminal gives the profiles of a fragment (learn.microsoft.com/windows/terminal/json-fragment-extensions)
FRAGMENT_IDS = uuid.UUID("f65ddb7e-706b-4499-8a50-40313caf510a")


def fragment_profile_id(folder: str) -> str:
    """The id that Windows Terminal gives the profile `RS.AI` of this fragment folder."""
    return f"{{{uuid.uuid5(uuid.uuid5(FRAGMENT_IDS, folder.encode('utf-16-le')), 'RS.AI'.encode('utf-16-le'))}}}"


def add_terminal_profile(folder: str, program: str, picture: "Path | None" = None, after: str = "") -> None:
    """Adds a Windows Terminal profile `RS.AI` that starts `program` (in ~/.local/bin) in the RS.AI folder. Each program has
    a fragment folder of its own: two profiles of one name in one folder get the same id, and only their icons tell these
    apart. A profile that is there keeps all but its start folder. The icon is `picture`, else (the template has no
    such file) the program's own. Windows Terminal puts a new profile at the end of its list, so with `after` it gets its
    place under the profile of that folder here."""
    if os.name != "nt":
        return
    if not (Path.home() / ".local" / "bin" / program).is_file():
        print(f"skip    Windows Terminal profile RS.AI for {program}: no ~/.local/bin/{program}")
        return
    local_app_data = Path(os.environ["LOCALAPPDATA"])
    for path in terminal_fragment_files(local_app_data, folder):
        current = read_terminal_json(path)
        for profile in current.get("profiles", []):
            if profile.get("name") == "RS.AI":
                if profile.get("startingDirectory") != RS_POSIX:  # the RS.AI folder moved
                    profile["startingDirectory"] = RS_POSIX
                    write_terminal_json(path, current)
                print(f"ok      Windows Terminal profile RS.AI for {program}")
                return
    file = local_app_data / "Microsoft" / "Windows Terminal" / "Fragments" / folder / "rs-ai.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    icon = f"%USERPROFILE%/.local/bin/{program}"
    if picture and picture.is_file():  # a copy, so the icon stays when the RS.AI folder moves
        shutil.copyfile(picture, file.with_name(picture.name))
        icon = file.with_name(picture.name).as_posix()
    current = read_terminal_json(file) if file.is_file() else {}
    current.setdefault("profiles", []).append({"name": "RS.AI", "commandline": f"%USERPROFILE%/.local/bin/{program}",
                                               "startingDirectory": RS_POSIX, "icon": icon})
    write_terminal_json(file, current)
    print(f"added   Windows Terminal profile RS.AI for {program}")
    if not after:
        return
    new, above = fragment_profile_id(folder), fragment_profile_id(after)
    for settings in terminal_settings_files(local_app_data):
        own = read_terminal_settings(settings)
        profiles = own["profiles"].get("list", [])
        ids = [profile.get("guid") for profile in profiles]
        if above in ids and new not in ids:
            profiles.insert(ids.index(above) + 1, {"guid": new, "hidden": False, "name": "RS.AI", "source": folder})
            write_terminal_json(settings, own)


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


def write_whole(path: Path, data: bytes, keep_mode: bool = False) -> None:
    """Writes the file through a temp file next to it, so a reader sees the old or the new text, and a link stays a link.
    The file is for its owner alone, as a login file must be; `keep_mode` gives it the mode it had."""
    path = path.resolve()
    # Always a new file, for its owner alone: a temp file that stayed behind could be readable by others
    handle, name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
    temp = path.with_name(os.path.basename(name))  # the same path class as `path`, also where a test sets os.name
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
        if keep_mode and path.exists():
            shutil.copymode(path, temp)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)  # a failed swap leaves no copy of a login file


def edit_claude_json(path: Path, change) -> None:
    """Applies `change` to a login's `.claude.json`. The file is read again right before the write, backed up, and replaced
    whole, since a running chat rewrites it too. Raises ValueError when it is not a JSON object."""
    data = read_json(path)
    if data is None:
        raise ValueError(broken_json(path))
    change(data)
    back_up(path)
    write_whole(path, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))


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
    return load_script("run_tree", RS / "scripts" / "run_tree.py").run_tree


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


GITHUB_UNREAD = "could not be read from github.com"  # no answer, so no refusal of the clone
GIT_UNREAD = "git gives no origin URL"  # a refusal only of a clone whose config names none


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
        return f"{GIT_UNREAD} ({error})"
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
        return f"its fork state {GITHUB_UNREAD} ({error}; check `gh auth status`)"
    return ""


def trust_key(repo: Path) -> str:
    """The key of the repo in `projects` of a `.claude.json`, as Claude Code writes it on Windows: `C:/Dev/Name`."""
    path = repo.resolve().as_posix()
    return path[:1].upper() + path[1:]


def claude_logins() -> dict:
    """{name: `.claude.json`} of each Claude login of this PC. An add-on (addons/*/setup.py) adds its own."""
    return {"first": CLAUDE_HOME.parent / ".claude.json"}


@contextlib.contextmanager
def locked(path: Path, wait: float = 5.0):
    """Holds the lock file for this process, the way Vibe locks its trust file. Raises TimeoutError after `wait`
    seconds."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as handle:
        deadline = time.monotonic() + wait
        while True:
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"{path} is held by another process")
                time.sleep(0.05)
        try:
            yield
        finally:
            if os.name == "nt":  # elsewhere closing the file frees the lock
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def vibe_trust_file() -> Path:
    return VIBE_HOME / "trusted_folders.toml"


def read_vibe_trust() -> dict:
    """Vibe's `{"trusted": [...], "untrusted": [...]}` lists of full paths (its core/trusted_folders.py). Raises ValueError
    on a file that cannot be read or holds anything else: a rewrite would lose what this code does not know."""
    import tomllib  # here: a Python older than 3.11 still gets the message of check_tools()
    path = vibe_trust_file()
    fix = "Fix: repair the file, or update RS.AI when Vibe changed its format. Until then, trust a folder by starting `vibe` in it."
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    except (OSError, ValueError) as error:
        raise ValueError(f"{path} cannot be read ({error}), so nothing is written to it. {fix}")
    lists = {name: data.pop(name, []) for name in ("trusted", "untrusted")}
    if data or not all(isinstance(value, list) and all(isinstance(p, str) for p in value) for value in lists.values()):
        raise ValueError(f"{path} is not the two lists of folders that RS.AI knows, so nothing is written to it. {fix}")
    return lists


def vibe_decision(folder: Path, lists: dict) -> str:
    """What Vibe makes of `folder`: the closest listed folder on or above it decides. "" when none is listed."""
    for path in (folder, *folder.parents):
        for name in ("trusted", "untrusted"):
            if str(path) in lists[name]:
                return name
    return ""


def add_vibe_trust(repo: Path) -> bool:
    """Adds the folder to Vibe's trusted list, under Vibe's own lock, and swaps the file in whole. False, with nothing
    written, when the list decides on the folder already: a refused one stays refused."""
    import tomllib
    folder, path = repo.resolve(), vibe_trust_file().resolve()  # Vibe locks next to a link's target
    with locked(path.with_name(f".{path.name}.lock")):
        lists = read_vibe_trust()
        if vibe_decision(folder, lists):
            return False
        lists["trusted"].append(str(folder))
        text = "".join(f"{name} = [" + "".join(f"\n    {json.dumps(p, ensure_ascii=False)}," for p in found)
                       + ("\n]\n" if found else "]\n") for name, found in lists.items())
        if tomllib.loads(text) != lists:
            raise ValueError(f"{path} holds a path that cannot be written back. Fix: remove it from the file.")
        if path.exists():
            back_up(path)
        write_whole(path, text.encode("utf-8"), keep_mode=True)
    return True


def read_trust(logins: dict) -> tuple:
    """What the trust files say now: ({login name: its data}, Vibe's lists or None, {name: why its file cannot be read}).
    A login with no `.claude.json` is left out, and Vibe when its folder is not there."""
    datas, vibe, failed = {}, None, {}
    for name, path in logins.items():
        if not path.is_file():
            continue
        data = read_json(path)
        if data is None or not isinstance(data.get("projects", {}), dict):
            failed[name] = broken_json(path)
        else:
            datas[name] = data
    if VIBE_HOME.is_dir():
        try:
            vibe = read_vibe_trust()
        except ValueError as error:
            failed["Vibe"] = str(error)
    return datas, vibe, failed


def lacking(repo: Path, datas: dict, vibe: "dict | None") -> list:
    """The names that lack trust for `repo`, of what read_trust() gave."""
    key = trust_key(repo)
    # `key not in`: the exact key, which Claude Code reads; another spelling does not count
    names = [name for name, data in datas.items() if key not in accepted_keys(data, repo)]
    if vibe is not None and not vibe_decision(repo.resolve(), vibe):
        names.append("Vibe")
    return names


def trust_own_repo(repo: Path, logins: dict, parent: Path) -> tuple:
    """Trusts `repo`, when trust_refusal allows it, for each login of `logins` ({name: `.claude.json` path}) that has that
    file, and for Vibe when its folder is there. Trust lets the repo's hooks, allow rules and MCP servers run without
    asking. The check reads the origin that `.git` names, not where the files came from: a copied folder that names your
    repo passes. trust_clones(), the run that the check at a chat's message starts and the autopilot call this. A repo that all
    trust already is not checked, and no trust is ever removed. Returns ([names written], why not or "",
    {name: why its file was not read or written})."""
    datas, vibe, failed = read_trust(logins)
    missing = lacking(repo, datas, vibe)
    if not missing:
        return [], "", failed
    if why := trust_refusal(repo, parent):
        return [], why, failed
    key = trust_key(repo)
    saved = []
    for name in missing:
        path = vibe_trust_file() if name == "Vibe" else logins[name]
        try:
            if name == "Vibe":
                written = add_vibe_trust(repo)
            else:
                # Also an entry that spells the folder otherwise (`c:/`), such as one of a refused prompt
                keys = [k for k in datas[name].get("projects", {}) if norm_path(k) == norm_path(key) and k != key] + [key]
                edit_claude_json(path, lambda data: add_trust(data, keys))
                written = True
            if written:  # only what is on disk: a file whose write failed is not named
                saved.append(name)
        except ValueError as error:
            failed[name] = str(error)
        except (OSError, TypeError) as error:
            failed[name] = (f"{path} could not be written ({error}). Fix: check the file's permissions, or close the "
                            "program that holds it, then run `python setup.py`.")
    return saved, "", failed


def trust_where(names: list) -> str:
    """The names trust_own_repo() returns, for a message."""
    logins = [name for name in names if name != "Vibe"]
    parts = [f"Claude Code ({' and '.join(logins)} login)"] if logins else []
    return " and ".join(parts + (["Vibe"] if "Vibe" in names else []))


def clones_beside(parent: Path) -> list:
    """The folders directly in `parent` with a `.git` folder of their own."""
    return sorted(child for child in parent.iterdir() if (child / ".git").is_dir())


def trust_clones(parent: Path) -> None:
    """Trusts each clone of your own directly in `parent`, and says which clone it left and why."""
    if not github_owner():  # one line, not one per clone
        print(f"skip    trust of your clones: {NO_OWNER}")
        return
    named = set()
    for repo in clones_beside(parent):
        names, why, failed = trust_own_repo(repo, claude_logins(), parent)
        if names:
            print(f"trust   {repo.as_posix()} for {trust_where(names)}: its hooks, allow rules and MCP servers run "
                  "without asking")
        if why:
            print(f"skip    trust of {repo.as_posix()}: {why}")
        for message in failed.values():
            if message not in named:  # one broken file, one line
                named.add(message)
                print(f"todo    {message}")


# What the trust runs in the background keep: the clones they left, and the lines the next check of a chat has to say
TRUST_STATE = Path.home() / ".rs-ai" / "trust.json"
TRUST_LOCK = TRUST_STATE.with_name("trust.lock")
ASK_AGAIN = 86400  # seconds before a clone that was refused is asked again; anything else is tried at the next check


def load_trust_state() -> dict:
    """{"held": {repo: {"origin", "at", "why"}}, "news": [lines]}; empty when the file is missing or cannot be read.
    `at` is when a clone was refused, 0 when nothing refused it."""
    data = read_json(TRUST_STATE) or {}
    held, news = data.get("held"), data.get("news")
    return {"held": held if isinstance(held, dict) else {}, "news": news if isinstance(news, list) else []}


def save_trust_state(state: dict) -> None:
    write_whole(TRUST_STATE, json.dumps(state).encode("utf-8"))


def origin_of(repo: Path) -> str:
    """The `url` lines of `origin` as the clone's config holds them, "" when it has none. No git call."""
    try:
        text = (repo / ".git" / "config").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    section, urls = "", []
    for line in (line.strip() for line in text.splitlines()):
        if line.startswith("["):
            section = line
        elif section.startswith('[remote "origin"]') and re.match(r"url\s*=", line, re.IGNORECASE):
            urls.append(line.partition("=")[2].strip())
    return "\n".join(urls)


def clones_to_trust(held: dict, now: float) -> list:
    """The clones next to RS.AI that a run has work on: one lacks trust, or a trust file cannot be read, and it was not
    refused in the last day with the same origin."""
    datas, vibe, failed = read_trust(claude_logins())
    found = []
    for repo in clones_beside(RS.parent):
        if not failed and not lacking(repo, datas, vibe):
            continue
        left = held.get(repo.as_posix())
        if left and 0 <= now - left["at"] < ASK_AGAIN and left["origin"] == origin_of(repo):
            continue
        found.append(repo)
    return found


def trust_due(now: float) -> tuple:
    """For the check at a chat's message (hooks/fresh-code.py): (the lines of the last run, True when a run must start).
    Takes the lines, so each is said once. While a run goes, both wait for a later check."""
    try:
        with locked(TRUST_LOCK, wait=0):
            state = load_trust_state()
            due = bool(clones_to_trust(state["held"], now))  # first: a failure here must not lose the lines
            if state["news"]:
                save_trust_state({**state, "news": []})
            return state["news"], due
    except TimeoutError:
        return [], False


def trust_in_background() -> None:
    """The run that the check at a chat's message starts, so that no message waits for GitHub. What it did is kept for
    the next check to say. One run at a time."""
    try:
        with locked(TRUST_LOCK, wait=0):
            state = load_trust_state()
            try:
                for repo in clones_to_trust(state["held"], time.time()):
                    trust_for_news(repo, state)
                    save_trust_state(state)  # after each, so a run that is ended keeps what it did
            except Exception as error:  # no one reads the output of this process
                state["news"].append(f"Trust: the run that trusts your clones failed ({type(error).__name__}: {error}). "
                                     f"Fix: run `python \"{RS_POSIX}/setup.py\"`, which shows it. Tell the user.")
                save_trust_state(state)
    except TimeoutError:
        return  # another run does it


def trust_for_news(repo: Path, state: dict) -> None:
    """Trusts one clone for trust_in_background(), and notes in `state` what a chat must know of it. A refusal of
    GitHub or of the clone itself is not news, and a cause that was said is not said again."""
    names, why, failed = trust_own_repo(repo, claude_logins(), RS.parent)
    lines = []
    if names:
        lines.append(f"Trust: {repo.as_posix()} is now trusted for {trust_where(names)}: its hooks, allow rules and MCP "
                     "servers run without asking. Tell the user.")
    before = state["held"].pop(repo.as_posix(), {}).get("why")
    if why or failed:
        left = "\n".join([why, *failed.values()])
        origin = origin_of(repo)
        # `gh` or git failed, so nothing answered about the clone: yours to fix, and tried at the next check
        no_answer = GITHUB_UNREAD in why or (why.startswith(GIT_UNREAD) and bool(origin))
        state["held"][repo.as_posix()] = {"origin": origin, "at": time.time() if why and not no_answer else 0,
                                          "why": left}
        if left != before:
            lines += [f"Trust: {message} A later check tries again. Tell the user." for message in failed.values()]
            if no_answer:
                lines.append(f"Trust: {repo.as_posix()} is not trusted: {why}. A later check tries again. Tell the user.")
    state["news"] += [line for line in lines if line not in state["news"]]


def extra_check() -> "int | None":
    """The exit code of a run that only checks and changes nothing, or None for a normal run."""
    return None


def extra_setup() -> None:
    """What an add-on sets up after the Claude part: nothing here."""


def extra_report() -> None:
    """What an add-on prints after `Done.`: nothing here."""


def known_argument(argument: str) -> bool:
    """True for an argument a setup run reads; an add-on (addons/*/setup.py) adds its own."""
    return argument in ("--vibe", "--trust-clones")


def check_arguments(arguments: list) -> None:
    """Stops on an argument nothing reads, so a typo such as `-Second` never runs a plain setup without a word."""
    unknown = [argument for argument in arguments if not known_argument(argument)]
    if unknown:
        fail(f"unknown argument: {' '.join(unknown)}. Fix: see the usage at the top of setup.py (and of "
             "addons/*/setup.py), then run it again.")


def main() -> None:
    if "--trust-clones" in sys.argv[1:]:  # the run that hooks/fresh-code.py starts: the trust and nothing else
        trust_in_background()
        return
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
    install_pillow()
    add_terminal_profile("RS.AI", "claude.exe")
    extra_setup()
    trust_clones(RS.parent)  # after the add-ons: a login they just made gets the trust too
    if "--vibe" in sys.argv[1:] or vibe_hooks_are_ours():  # last: a hooks.toml of your own stops setup after the Claude part
        write_vibe_hooks()
        write_vibe_config()
        add_terminal_profile("RS.AI Vibe", "vibe.exe", RS / "settings" / "vibe.png", after="RS.AI")
    elif shutil.which("vibe") and not (VIBE_HOME / "hooks.toml").exists():
        print("todo    Vibe is installed, but not set up for RS.AI: run `python setup.py --vibe`")
    report_amd_software()
    mark_setup_done()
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
