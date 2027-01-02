#!/usr/bin/env python3
"""
Hook: check-destructive-git
Triggered: PreToolUse (before Bash or PowerShell)

Guards removing a git worktree, a clone or a branch, which go through the Bash or
PowerShell tool where the Write/Edit hooks cannot see them.

Six jobs:
  1. Record branch + tip SHA in ~/.claude/logs/git-removals.log before allowing a removal, so a
     lost commit can be recovered from a file. Not for a `git branch -d` without force whose name
     is filled in: git itself keeps a branch that is not merged.
  2. Block when the branch tip is on no remote and is not reachable from the default
     branch (origin/HEAD, else main), on the remote or locally: commits that exist
     nowhere else. Not when the tip is the head of a branch on origin, or of a pull request: GitHub keeps that one
     (`refs/pull/{n}/head`), also after a squash merge deleted the branch. And not when each commit's change is on the
     remote default branch under another hash, as after a rebase or a cherry-pick.
  3. Block `git worktree remove --force` when the worktree has uncommitted or untracked
     files, or when its status cannot be read: --force deletes them, and no log brings
     them back. Without --force git itself refuses such a worktree.
  4. Block when a variable, `$(...)`, brackets, a pattern or `xargs` names the branch, the worktree or the
     repo (`git branch -D "$b"` in a loop, `cd "$X"; git branch -D x`): the hook cannot know what goes.
     Not for `git branch -d` without force: git itself refuses a branch that is not merged.

  5. The same checks for a folder that is deleted as a whole (`rm -rf`, `Remove-Item -Recurse`, `rmdir /s`, `find x -delete`,
     `shutil.rmtree`) and is a worktree or a clone, or holds one: uncommitted files, and commits that exist nowhere else.
  6. Reads further than the text as typed (`steps`): a name that the command itself makes known, an alias, the shell script
     that it runs (not for a kill by name or a waiter), and what an inline Python or Node script starts. There it only blocks
     what it knows, never what it cannot read.

A delete is checked in every folder it could run in: the one the call starts in, and each one that a `cd` anywhere in the
command can lead to (folders_reached). One of them where work would be lost is enough to block.

Enforces the git safety rule in rules/core.md: never delete uncommitted work or commits
that exist nowhere else.

Four more checks live here. In a headless review (`RS_REVIEW_RUN`), a `git grep` that can open files in a program is blocked.
The others: the test phone check, which blocks `adb install`, `adb uninstall` and `adb shell am broadcast`
while another chat holds the phone lock (scripts/phone_lock.py), the autopilot waiter check (`autopilot.py wait` must be its own
background Bash call) and the kill-by-name check, which blocks stopping a program by its name
(`taskkill /IM x.exe`, `Stop-Process -Name x`, `Get-Process x | Stop-Process`, `pkill x`,
`killall x`, `wmic process where name='x.exe' delete`). That stops every process with that name
on the PC, also another chat's run, a dev server or an MCP server. Stop the one you started by its PID instead (rules/way-of-working.md →
4. Verify). It reads the usual forms, not every one (see MAY_KILL below).

It ends with exit code 2 to block a command, and with 0 to let it run.
"""

import sys
import json
import os
import re

# shlex, subprocess and datetime are imported only where they are used: this hook runs
# before every shell call, and almost none of those calls delete a branch or worktree.

# Force UTF-8 on the hook's streams. On Windows the child process defaults to cp1252,
# which misreads a non-ASCII path in the hook input and raises UnicodeEncodeError on non-ASCII output. That crash exits 1, which
# settings.json's `"onFailure": "block"` turns into a block.
# Diagnostics go to stderr: PreToolUse feeds the hook's stderr back to Claude on exit 2.
try:
    sys.stdin.reconfigure(encoding="utf-8")
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
except Exception:
    pass  # a stream that cannot change keeps its encoding
sys.stdout = sys.stderr
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from shell_reader import (ALL_ITEMS, BRACES, FILLED_IN, GIT, GIT_VALUE_OPTIONS, SHELLS, UNKNOWN, Bare, Given, Shell,  # noqa: E402
                          Word, after_setting, bare_command, full_path, handed_on, in_temp, joined, moved_to, native_path,
                          only_checks, printed, program, read_chains, rough_chains, without_heredoc_bodies, without_lookups)

LOG_PATH = os.path.join(os.path.expanduser("~"), ".claude", "logs", "git-removals.log")

# The kill-by-name check. It reads the usual forms of taskkill, Stop-Process, pkill, killall and
# `wmic ... delete`, also after prefixes such as `sudo -u x`, `env`, `timeout 5`, `nohup` or `time`,
# inside brackets, braces and backticks, and a process found by name (Get-Process, ps, pgrep, pidof,
# tasklist, Get-CimInstance, Get-WmiObject) and then stopped in the same chain, also in the text a shell
# runs (shell_texts). Not every form.
MAY_KILL = re.compile(r"(?<![a-z])(?:taskkill|pkill|killall|kill|stop-process|spps|remove-ciminstance|terminate|wmic)",
                      re.IGNORECASE)
CIM_FINDERS = ("get-ciminstance", "gcim", "get-wmiobject", "gwmi")  # a finder only for the class Win32_Process
FINDERS = ("get-process", "gps", "ps", "pgrep", "pidof", "tasklist") + CIM_FINDERS
STOPPERS = ("stop-process", "spps", "kill", "taskkill", "remove-ciminstance")
MEMBER_STOPS = ("kill", "terminate")  # `.Kill()`, `.Terminate()`, `ForEach-Object Kill`, `Invoke-CimMethod -MethodName Terminate`
BY_ID = re.compile(r"-(?:id|pid|inp|p$)", re.IGNORECASE)  # Get-Process -Id/-PID/-InputObject, ps -p
# A filter on one process id, such as `-Filter "ProcessId=5"` or `where processid=5`, or on the children of one
# (`ParentProcessId=5`). Not `ProcessId<>5` or a list of properties (`-Property Name,ProcessId`), which still select
# by name.
BY_PROCESS_ID = re.compile(r"(?<![a-z])(?:parent)?processid\s*=\s*['\"]?[\d$]", re.IGNORECASE)
# A block that is part of a pipeline or runs for each item handed to it: the text before its `{` holds a pipe
# (`| Where-Object {`, `| ForEach-Object -Process {`; not Bash's `||`), or is `foreach (...)` or `% `.
PIPED_BLOCK = re.compile(r"(?<!\|)\|(?!\|)[^|]*$|(?:\bforeach(?:-object)?|(?:^|\s)%)(?:\s+-\w+)*\s*(?:\(.*\)\s*)?$",
                         re.IGNORECASE)
# -Name or -ProcessName: PowerShell takes any unique start of a parameter (`-n`, `-proc`), and a value after a colon
# (`-Name:app`). `-PassThru` starts with `-pa`, and PowerShell 7's `-ProgressAction` with `-prog`.
STOP_PROCESS_NAME = re.compile(r"-(?:n\w*|pr(?!og)\w*)(?::.*)?", re.IGNORECASE)
KILL_NAME = re.compile(r"-(?:name|processname)(?::.*)?", re.IGNORECASE)  # bash `kill -n 9` is a signal number


def one_line(text):
    """`text` with a pipeline that goes on over lines joined, so it is one chain: `Get-Process app |` and
    `Stop-Process` on the next line stop by name too. A line goes on after a `|` at its end, before a `|` at the
    start of the next line, and after a `\\` at its end (in Bash; an escaped `\\\\` does not count). Inside a
    block of a pipeline or a `foreach` a new line is a command break, not a chain break: its commands belong to the
    chain that hands it the processes (`ForEach-Object {` and `$_.Kill()` a few lines down). Other blocks (`try {`,
    `if (...) {`, a Bash function) keep their lines apart. Braces inside quotes are skipped."""
    text = re.sub(r"(?<!\\)((?:\\\\)*)\\\r?\n\s*", r"\1 ", text)
    text = re.sub(r"\|[ \t]*\r?\n\s*", "| ", text)
    text = re.sub(r"(?<!\s)\s++(?=\|)", lambda m: " " if "\n" in m[0] else m[0], text)
    out, line_start, blocks, quote = [], 0, [], None  # blocks: for each open `{`, whether it joins its lines
    for ch in text:
        if quote:
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "{":
            blocks.append(bool(PIPED_BLOCK.search("".join(out[line_start:]))))
        elif ch == "}" and blocks:
            blocks.pop()
        elif ch == "\n" and any(blocks):
            ch = " | "
        out.append(ch)
        if ch == "\n":
            line_start = len(out)
    return "".join(out)


def chains(command, powershell):
    """The chains of `command` (read_chains) without heredoc bodies, with a pipeline over several lines as one chain. A
    command line with a quote left open is split roughly instead (rough_chains)."""
    text = without_heredoc_bodies(command)
    if powershell:
        text = re.sub(r"`\r?\n", " ", text)  # one_line joins on the end of the line
        text = text.replace("\\", "/")
    text = one_line(text)
    try:
        return read_chains(text, powershell)
    except ValueError:
        return rough_chains(text, powershell)


def whole_chains(command, powershell):
    """The command line as `scripts_run` reads it, and its chains with the texts of the heredocs."""
    text = command.replace("\\", "/") if powershell else command
    try:
        return text, read_chains(text, powershell)
    except ValueError:
        return text, rough_chains(without_heredoc_bodies(text), powershell)


def shell_texts(command, powershell, every_heredoc=False):
    """(text, whether it is PowerShell) of each text that a shell in `command` runs: `bash -c "..."`, `eval`, a heredoc that
    a shell reads, and one that `xargs` or `find -exec` starts. With `every_heredoc` a script file may hold any heredoc of the
    command. Without it a heredoc counts only in the pipeline of the shell."""
    text, whole = whole_chains(command, powershell)
    found = whole if every_heredoc else [[[w for w in c if not isinstance(w, Given)] or [""] for c in chain] for chain in whole]
    for chain, words in ((chain, words) for chain in whole for words in chain):
        parts = bare_command(after_setting(words) if powershell else words)
        started = [(parts, chain)]
        if parts and program(parts[0]) in ("xargs", "find"):  # these hand a shell names, never a text on its input
            started = [(bare_command(c), [c]) for c in handed_on(program(parts[0]), parts[1:])]
        for parts, chain in started:
            if parts and (name := program(parts[0])) in SHELLS:
                inner = powershell if SHELLS[name] is None else SHELLS[name]
                yield from ((script, inner) for script in scripts_run(parts, chain, found, text, inner))


def command_word(words):
    """The program of a command and its arguments, in lower case, without what comes before it (bare_command)."""
    words = bare_command(words)
    return (program(words[0]), [w.lower() for w in words[1:]]) if words else ("", [])


def stops_by_name(words, powershell):
    """True when one command (no pipe) stops a program by its name."""
    name, args = command_word(words)
    if name == "taskkill":  # /IM, or /FI filters, which stop a group; one `/FI "PID eq 5"` limits them to one process
        flags = [a.lstrip("/-") for a in args]
        filters = [args[i + 1] if i + 1 < len(args) else "" for i, f in enumerate(flags) if f == "fi"]
        by_pid = any(re.match(r"pid\s+eq\s+[\d$]", f) for f in filters)
        return "im" in flags or (bool(filters) and not by_pid)
    if name in ("pkill", "killall"):
        return True
    if name == "invoke-cimmethod":  # `-Query "SELECT * FROM Win32_Process WHERE Name='app.exe'" -MethodName Terminate`
        return ("terminate" in args and any("win32_process" in a for a in args)
                and not any(BY_PROCESS_ID.search(a) for a in args))
    if name in ("stop-process", "spps") or (name == "kill" and powershell):  # `kill` is Stop-Process there
        return any(STOP_PROCESS_NAME.fullmatch(a) for a in args)
    if name == "kill":
        return any(KILL_NAME.fullmatch(a) for a in args)
    return False


def wmic_deletes(chain):
    """True when `wmic process where name='app.exe' delete` (or `call terminate`) stops processes by a filter.
    `where (name='app.exe') delete` splits on the brackets, so after a `where` the next two pieces count too. A
    ProcessId filter stops one process, and another class (`wmic useraccount ... delete`) stops none."""
    for i, c in enumerate(chain):
        if command_word(c)[0] == "wmic":
            pieces = chain[i:i + 3] if c[-1].lower() == "where" else [c]
            words = [w.lower() for d in pieces for w in d]
            return (any(w in ("process", "win32_process") for w in words)
                    and any(w in ("delete", "terminate") for w in words)
                    and not any(BY_PROCESS_ID.search(w) for w in words))
    return False


def finds_processes(words):
    """True when one command lists processes that may be chosen by name: not by id (Get-Process `-Id`, `-PID`,
    `-InputObject`, `ps -p`, a ProcessId filter), and for CIM or WMI only the class Win32_Process."""
    name, args = command_word(words)
    if name not in FINDERS or name in CIM_FINDERS and not any("win32_process" in a for a in args):
        return False
    return not any(BY_ID.match(a) or BY_PROCESS_ID.search(a) for a in args)


def hands_to_a_stop(args):
    """True when `xargs` with these arguments stops what it gets: `xargs kill`, `xargs sh -c 'kill "$@"'`."""
    texts = [a for a in args if re.search(r"\s", a)]
    return any(a in STOPPERS for a in args) or \
        any(command_word(c)[0] in STOPPERS for t in texts for chain in chains(t, False) for c in chain)


def finds_then_stops(chain):
    """True when a chain finds processes by name and stops them: `Get-Process app | Stop-Process`,
    `Get-Process | Where-Object {...} | Stop-Process`, `(Get-Process app).Kill()`,
    `Get-Process app | % Kill`, `Get-CimInstance Win32_Process -Filter "Name='app.exe'" | Remove-CimInstance`,
    `pgrep -f vite | xargs kill`, `kill $(pidof app)`. A finder in an `if (...)` test counts too, so
    `if (Get-Process app) { Stop-Process -Id 5 }` on one line blocks."""
    if not any(finds_processes(c) for c in chain):
        return False
    for c in chain:
        name, args = command_word(c)
        if (name in STOPPERS or (name == "xargs" and hands_to_a_stop(args))
                or (name in ("foreach-object", "foreach", "%", "invoke-cimmethod") and any(a in MEMBER_STOPS for a in args))
                or any(w.lower().endswith(tuple("." + m for m in MEMBER_STOPS)) for w in c)):
            return True
    return False


def kill_by_name(command, powershell=False):
    """The chain in `command` that stops a program by its name, or None. Only a command counts,
    not text in a quoted argument or a heredoc body that no shell runs: a commit message or a note that names
    taskkill is not a command."""
    if not MAY_KILL.search(command):
        return None
    return stop_in(command if powershell else without_lookups(command), powershell)


def stop_in(command, powershell):
    """kill_by_name for a command, and for each text that a shell in it runs."""
    for chain in chains(command, powershell):
        if any(stops_by_name(c, powershell) for c in chain) or finds_then_stops(chain) or wmic_deletes(chain):
            return " ".join(w for c in chain for w in c)
    for script, inner in shell_texts(command, powershell):
        if script != command and (call := stop_in(script, inner)):
            return call
    return None


def waiter_misuse(command, background):
    """True when `command` starts the autopilot's waiter (`python .../autopilot.py wait`) in a way that loses its lines: in the
    foreground, with `&`, a pipe, a redirect or other commands in the same call. Only a call that is the waiter alone (after
    optional `cd x &&` or `cd x;`) with run_in_background true is right. Only a command counts, not a commit message that
    names it. One in the text a shell runs (shell_texts) is right when that shell is alone in the call too."""
    if "autopilot.py" not in command or "wait" not in command:
        return False
    found = False
    for chain in chains(command, powershell=False):
        for words in chain:
            name, args = command_word(words)
            if name in ("py", "pyw") or name.startswith("python"):
                for n, a in enumerate(args):
                    if a.endswith("autopilot.py") and args[n + 1:n + 2] == ["wait"]:
                        found = True
    in_shells = [] if found else [s for s, powershell in shell_texts(command, False)
                                  if not powershell and s != command and waiter_misuse(s, False)]
    if not found and not in_shells:
        return False
    text = re.sub(r"\"[^\"]*\"|'[^']*'", '""', without_heredoc_bodies(command)).strip()  # a quoted path may hold a space or an operator
    if background is not True or re.search(r"[|<>\n]|(?<!&)&(?!&)", text):
        return True
    *before, last = [p.strip() for p in re.split(r"&&|;", text)]
    last_is_right = re.search(r"\bwait(\s+--take-over)?$", last) if found else not any(waiter_misuse(s, True) for s in in_shells)
    return not (all(re.match(r"cd(\s|$)", p) for p in before) and last_is_right)


ADB = re.compile(r"adb|\$\{?(?:env:)?adb\w*\}?")  # the program, also `"$ADB" install`
# A variable set to an adb path in the same command: `A="C:/x/adb.exe"`, `$a = 'adb'`, `A=$(which adb)`
ADB_SET = re.compile(r"""(?:^|[\s;&|(])\$?(?:env:)?(\w+)\s*=\s*(["']?)(?:[^"'\n;&|]*[\\/\s])?adb(?:\.exe)?\)?\2(?=[\s;&|)]|$)""",
                     re.IGNORECASE | re.MULTILINE)
ADB_VALUE = ("-s", "-t", "-H", "-P", "-L")  # adb's own options that take a value as the next word


def phone_change(command, powershell=False, names=()):
    """The adb call in `command` that changes what is on the phone (install, uninstall, a broadcast), also in the text a
    shell runs, or None. `names`: the variables that hold an adb path, set outside `command`."""
    names = {*names, *(m[1].lower() for m in ADB_SET.finditer(command))}
    for words in (words for chain in whole_chains(command, powershell)[1] for words in chain):
        parts = bare_command(after_setting(words) if powershell else words)
        name = program(parts[0]) if parts else ""
        if ADB.fullmatch(name) or (name.startswith("$") and name.strip("${}").removeprefix("env:") in names):
            rest = parts[1:]
            while rest and rest[0].startswith("-"):
                rest = rest[2 if rest[0] in ADB_VALUE else 1:]
            if rest and (rest[0].startswith("install") or rest[0] == "uninstall"):
                return f"adb {rest[0]}"
            if rest[:1] == ["shell"] and re.search(r"\bam\s+broadcast\b", " ".join(rest[1:])):
                return "adb shell am broadcast"
    return next((call for script, inner in shell_texts(command, powershell, True) if (call := phone_change(script, inner, names))), None)


def phone_block(command, powershell, session):
    """Why `command` may not run: it changes the phone while another chat holds the lock. None when it may."""
    scripts = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
    sys.path.append(scripts)
    import phone_lock

    line = phone_lock.holder()
    # vibe/pre-tool.py sends no session_id: a Vibe run has its name in the environment (scripts/vibe_run.py)
    if line is None or phone_lock.is_mine(line, session or os.environ.get("CLAUDE_CODE_SESSION_ID")):
        return None
    call = phone_change(command, powershell)
    if not call or line and phone_lock.gone(line):
        return None
    script = os.path.join(scripts, "phone_lock.py").replace("\\", "/")
    return (f"BLOCKED: `{call}` while another holds the test phone: {line or 'a lock with no holder line'}\n"
            f'Wait for it: run `python "{script}" take --wait` (a Claude chat: with run_in_background true). Once it has the phone, run your\n'
            f'command again, and then `python "{script}" release`.')


def git(args, cwd=None):
    """The stripped output of `git {args}`, or None when git cannot run or says no."""
    import subprocess
    try:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, timeout=15,
                              encoding="utf-8", errors="replace")  # git writes names in UTF-8, also on Windows
    except Exception:
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def default_branch(cwd):
    """The remote ref of the default branch as origin/HEAD names it, and origin/main when it names none."""
    return git(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd=cwd) or "origin/main"


REMOTE_SECONDS = 5  # for the one question to origin


ORIGIN_HEADS = {}  # for each folder asked: the commits that are the head of a branch or a pull request


def head_on_origin(tip, cwd):
    """True when the tip is the head of a pull request on origin, or of a branch there (a bare clone has no remote refs that
    tell). This asks origin, so only call it for a tip that would block. `run_tree`, because a plain timeout waits for git's
    remote helper."""
    if cwd not in ORIGIN_HEADS:
        ORIGIN_HEADS[cwd] = heads_on_origin(cwd)
    return tip.encode() in ORIGIN_HEADS[cwd]


def load(name, *path):
    """The Python file at `path`, read from the folder of this hook, as a module."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(os.path.abspath(__file__)), *path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def heads_on_origin(cwd):
    try:
        r = load("run_tree", "..", "scripts", "run_tree.py").run_tree(
            ["git", "-c", "credential.interactive=false", "ls-remote", "origin", "refs/pull/*/head", "refs/heads/*"],
            REMOTE_SECONDS, cwd=cwd, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except Exception:
        return set()
    return {line.split(b"\t")[0] for line in r.stdout.splitlines()} if r.returncode == 0 else set()


def exact_changes(commits, cwd):
    """{sha: id of its change, white space included} for a range of commits, or None when git cannot tell. No merges."""
    import subprocess
    try:
        patches = subprocess.run(["git", "log", "-p", commits], cwd=cwd, capture_output=True, timeout=15, check=True).stdout
        ids = subprocess.run(["git", "patch-id", "--verbatim"], input=patches, cwd=cwd, capture_output=True, timeout=15,
                             check=True).stdout
    except Exception:
        return None
    return {sha: change for change, sha in (line.split() for line in ids.decode().splitlines())}


def only_here(tip, upstream, cwd):
    """The commits of the tip whose change is not on `upstream`, as `{sha} {subject}` lines, or None when git cannot tell.
    `git cherry` marks a commit with `-` when `upstream` holds the same change. It takes an other indentation for the same,
    so `exact_changes` must agree. Both leave out a merge commit, which may hold a conflict that was solved by hand, so a
    merge counts as only here."""
    commits = git(["log", "--format=%H %s", f"{upstream}..{tip}"], cwd=cwd)
    marks = git(["cherry", upstream, tip], cwd=cwd)
    if commits is None or marks is None:
        return None
    same = {line[2:] for line in marks.splitlines() if line.startswith("- ")}
    if same:
        here, there = exact_changes(f"{upstream}..{tip}", cwd), exact_changes(f"{tip}..{upstream}", cwd)
        if here is None or there is None:
            return None
        same = {sha for sha in same if here.get(sha) in there.values()}
    return [line for line in commits.splitlines() if line.split(" ", 1)[0] not in same]


FORCE = re.compile(r"-f+|--f(o(r(ce?)?)?)?")  # git takes `-ff` and any start of `--force`
CHANGES_DIR = re.compile(r"(?<![\w./-])(cd|chdir|pushd|sl|set-location|push-location|-workingdirectory)(?![\w-])", re.IGNORECASE)
# A word that is a `cd`, also with an open quote before it, and PowerShell's `cd..`
CD = re.compile(r"[\"'(]*(?:cd|chdir|pushd|sl|set-location|push-location|-workingdirectory)|cd(\.\..*)", re.IGNORECASE)
# A folder that the shell looks up: `cd fix-*`, `cd ~-`. A `~` counts at the start of a word, also after a quote, `(`,
# `=` or `:`. Inside a name it is a letter, as in the Windows short name `RUNNER~1`.
CD_PATTERN = re.compile(r"[*?[]|(?<![^\"'(=:])~[^/\\]")
MOST_FOLDERS = 20  # each costs a few git calls
# What sends git to another repo without a `cd`: in the words of one command, and anywhere in the text
ENV_CD = re.compile(r"\b(?:env|sudo)\b(?:(?!\b(?:git|env|sudo)\b).)* (?:-C|-D|--chdir)")
GIT_ELSEWHERE = re.compile(r"\b(?:GIT_DIR|CDPATH)\s*=|--git-dir=")
BRANCH_FLAGS = re.compile(r"-[aqrvfidD]+")  # short flags, also joined, such as `-Dq` or `-df`
DELETE = re.compile(r"--d(e(l(e(te?)?)?)?)?")
SHELL_VALUE = re.compile(r"pipefail|extglob|globstar|nullglob|bypass|unrestricted|remotesigned|hidden|text", re.IGNORECASE)  # of an option
SCRIPT_FILE = re.compile(r"\$.*|\.{1,2}/.*|.*\.(?:sh|bash|ps1|cmd|bat)", re.IGNORECASE)  # started by its own name
# What may hold a script that the same command writes: a variable (`$S`, `$env:S`) or a script file. A file name has at most 255
# characters; without that limit a long text without spaces takes minutes
HOLDS_SCRIPT = re.compile(r"\$\{?(?:\w+:)?([A-Za-z]\w*)|([\w.-]{1,255}\.(?:sh|bash|ps1|cmd|bat))\b", re.IGNORECASE)
SPLAT = re.compile(r"@\w+")  # PowerShell's `@flags`: names, flags or both


def named_again(word, command):
    """True when `command` names the variable or the script file in `word` somewhere else too, so it may have put a text
    in it: `S=$(cat <<EOF ...)` and `bash -c "$S"`, `cat > c.sh <<EOF` and `bash c.sh`."""
    if re.fullmatch(r"\$\{?[\d@*]\}?", word) or not re.search(r"\s", word) and re.search(r"[*?]|\{\}", word):
        return True  # what a function is given, or a pattern
    if not re.search(r"\s", word):
        word = re.split(r"[\\/]", word)[-1]  # of `$S/c.sh` only the file: `$S` is its folder
    names = HOLDS_SCRIPT.findall(word)
    if not names and not re.search(r"\s", word):
        names = [("", n) for n in re.findall(r"[\w.-]{1,255}$", word)]  # a file with another name
    return any(holds_text(variable, word, command) if variable else
               len(re.findall(rf"(?<![\w.-]){re.escape(script)}(?![\w-])", command, re.IGNORECASE)) > 1
               for variable, script in names)


def holds_text(variable, word, command):
    """True when `command` sets `variable` and `word` runs it. Not for `GH="C:/x/gh.exe"`, which names a program, and not
    for `rm -f "$T"` in a trap, which only uses it."""
    name = re.escape(variable)
    is_set = re.search(
        rf"\b{name}\s*\+?=|\b(?:read|mapfile|readarray|for|foreach|printf -v)\b[^\n;]*\b{name}\b", command, re.IGNORECASE)
    is_program = re.search(rf"\b{name}\s*=\s*[\"']?[^\"'\n;]*?(?:\.exe|\b(?:gh|git|py|python3?|node|npm|dotnet))[\"']?"
                           r"[ \t]*(?:[;&\r\n]|$)", command, re.IGNORECASE)
    runs_it = (r"(?:^|[;&|({\n]|(?<!\w)(?:bash|sh|eval|source|iex|invoke-expression|create\(|-file|-c|-command)|\.)"
               rf"[\s,]*[\"']?\$\{{?(?:\w+:)?{name}\b")
    return bool(is_set and not is_program and (not re.search(r"\s", word) or re.search(runs_it, word, re.IGNORECASE)))


LONG_WITH_N = ("-login", "-noediting", "-noprofile", "-norc")  # bash takes these with one dash too, and then runs the text


def scripts_run(parts, chain, found, command, in_powershell):
    """The texts that the shell in `parts` may run as a script. `chain` is its pipeline, `found` every chain of `command`.
    When a variable or a file holds the script, that is every text of more than one line in the command, except one for
    git or gh, such as a commit message."""
    name, args = program(parts[0]), parts[1:]
    if only_checks(name, args):
        return []
    in_chain = [w for c in chain for w in c]
    flag = r"//?c" if name == "cmd" else r"-c(o(m(m(a(nd?)?)?)?)?)?" if in_powershell else r"-\w*c"
    at = next((n + 1 for n, a in enumerate(args) if a not in LONG_WITH_N and re.fullmatch(flag, a, re.IGNORECASE)), 0)
    if name not in SHELLS:  # a script file started by its own name
        scripts, sources = [], parts[:1]
    elif name == "trap":
        scripts = sources = args[:1]
    elif args and name in ("eval", "invoke-expression", "iex", "start-process"):
        scripts = sources = [" ".join(args)]
    elif at and args[at:at + 1] != ["-"]:
        scripts = sources = [" ".join(args[at:])] if in_powershell else args[at:at + 1]
    else:  # it runs a file, or it reads what it runs: a heredoc, a `<<<` or what the pipeline hands it
        file = next((a for a in args if a and not re.match(r"-|.*\s", a, re.DOTALL) and not SHELL_VALUE.fullmatch(a)), None)
        scripts = [w for w in in_chain if re.search(r"\n" if file else r"\s", w)]
        sources = [file] if file else [w for c in chain for w in (c if c and c[0].startswith("$") else c[1:]) if w != "-s"]
    if any(s.strip() in ("$()", "$_") for s in sources):  # `eval "$(cat <<EOF ...)"`
        scripts = scripts + [w for w in in_chain if re.search(r"\s", w)]
        sources = in_chain
    if not (scripts or sources) or any(named_again(s, command) for s in sources):  # also `bash < c.sh`
        for c in found:
            messages = [d for d in c if command_word(d)[0] in ("git", "gh")]
            if not any(re.search(r"\$\(\)|-$", w) for d in messages for w in d):  # `-m "$(cat <<EOF ...)"`, `| git commit -F -`
                scripts = scripts + [w for d in c if d not in messages for w in d if "\n" in w]
    # `S='...'` and `--format='...'` are one word, but a script may also start with such a setting
    return scripts + [s[m.end():] for s in scripts if (m := re.match(r"(?:\$|--)?[\w-]+\+?=(?![$`])", s))]


def cd_targets(words, powershell):
    """For each `cd` in the words of one command, a list of what it can go to: the words after it, None for one that cannot
    be read. Any word that could be a `cd` counts, also after `if`, `builtin` or `echo`: a folder too many only makes the
    guard stricter. `cd -` goes back to a folder that is in the list already."""
    found = [[None]] if ENV_CD.search(" ".join(words)) else []
    for n, word in enumerate(words):
        if m := CD.fullmatch(word):
            after = [m.group(1)] if m.group(1) else [  # without options, but with the value of `-Path:x`
                re.sub(r"^-\w+:", "", a) for a in words[n + 1:] if not re.fullmatch(r"-\w+|--\w*", a)]
            empty = None if powershell else "~" if word == "cd" else "."  # PowerShell's `$x | cd`, `cd (...)`
            found.append(["." if a == "-" else a for a in after] or [empty])
    return found


def parse_targets(command, powershell=False, cds=None):
    """
    Return a list of (kind, target, repo_dir, forced) for destructive git actions in `command`.
    `forced`: with --force, -f or -D, or a word that can become one. `target` is None when
    another command gives the names (xargs, `find -exec`, PowerShell's brackets). `cds` gets the
    cd_targets of every command, and a [] when a quote is left open, as a `cd` may hide in the text.

    Narrow on purpose: only `git worktree remove`, `git branch -d/-D/--delete` and `git update-ref -d refs/heads/x`, also in a loop,
    a test, a block, a pipeline or a `$( ... )`, and in the text a shell runs (`bash -c "..."`,
    `powershell -Command "..."`, `eval`, `bash <<EOF`, `echo "..." | bash`, a script file that the
    command itself writes). Anything else yields nothing, and the hook stays quiet (fails open): a
    guard that blocks commands it does not understand gets switched off. `steps` reads more forms.

    For PowerShell, backslashes become forward slashes: git and Windows paths accept both.
    """
    import shlex
    targets, scripts = [], {}  # scripts: each text that a shell runs, once
    cds = [] if cds is None else cds
    text = command.replace("\\", "/") if powershell else command
    exact = True
    try:
        found = read_chains(text, powershell)
    except ValueError:  # an open quote: each part once more as a whole, since rough_chains also splits a path on its brackets
        exact = False
        cds.append([])
        found = rough_chains(without_heredoc_bodies(text), powershell)
        for part in re.split(r"&&|\|\||[;\n]", text):
            try:
                found.append([shlex.split(part) or [""]])
            except ValueError:
                pass
    for chain, words in ((chain, words) for chain in found for words in chain):
        cds += cd_targets(words, powershell)
        parts = bare_command(after_setting(words) if powershell else words)
        name = program(parts[0]) if parts else ""
        names_come_in = name in ("xargs", "find")
        if names_come_in:  # `git ... | xargs git branch -D`, `find ... -exec git worktree remove {} +`, `xargs sh -c "..."`
            at = next((n for n, a in enumerate(parts)
                       if GIT.fullmatch(program(a)) or SHELLS.get(program(a)) is not None), len(parts))
            parts = [] if "echo" in parts[:at] else parts[at:]  # `xargs echo git ...` only shows the commands
            name = program(parts[0]) if parts else ""
        in_cmd = name not in SHELLS and any(program(w) == "cmd" for w in words) and re.search(r"\s", (parts or [""])[0])
        if in_cmd:  # `cmd /c "git ..."`: bare_command leaves the text
            scripts[" ".join(parts), True] = None
            continue
        # In PowerShell `$x` alone only prints it, `& $x` runs it
        starts_file = parts and SCRIPT_FILE.fullmatch(parts[0]) and (
            not powershell or parts[0][0] != "$" or re.search(r"&\s*" + re.escape(parts[0]), text))
        if name in SHELLS or starts_file:
            in_powershell = powershell if SHELLS.get(name) is None else SHELLS[name]
            scripts.update(((script, in_powershell), None) for script in scripts_run(parts, chain, found, text, in_powershell))
            if name in SHELLS:
                continue
        # `$x branch -D y` and `"$(command -v git)" branch -D y` can only be git
        if not parts or not (GIT.fullmatch(program(parts[0])) or parts[0].startswith("$")):
            continue

        targets += git_deletes(parts, powershell, exact, names_come_in)
    for script, in_powershell in scripts:
        inner = []
        targets += parse_targets(script, in_powershell, inner)
        cds += [cd for cd in inner if cd not in cds]  # scripts_run can give a script twice
    return list(dict.fromkeys(targets))


def git_deletes(parts, powershell, exact=True, names_come_in=False):
    """What the git command `parts` deletes, as `parse_targets` returns it. `exact`: the shell's own reading split the words.
    `names_come_in`: another command, such as xargs, adds the names."""
    # Honour `git -C <dir>` so the right repo is inspected.
    repo_dir, targets, aliases = None, [], {}
    i = 1
    while i < len(parts) - 1:
        if parts[i] == "-C":
            repo_dir = os.path.join(repo_dir or "", os.path.expanduser(native_path(parts[i + 1])))
            i += 2
            continue
        if parts[i] == "-c":  # `-c key=value`
            if alias := re.match(r"alias\.([\w-]+)=(.*)", parts[i + 1], re.IGNORECASE | re.DOTALL):
                aliases[alias[1].lower()] = alias[2]
            i += 2
            continue
        if not parts[i].startswith("-"):
            break  # the subcommand
        i += 1
    rest = parts[i:]
    # `git -c alias.z='branch -D' z x`; git ignores an alias with the name of a command it has
    if rest and (alias := aliases.get(rest[0].lower())) and rest[0] not in (git(["--list-cmds=main"]) or "").split():
        given = alias.lstrip("!").split() or [""]
        rest = (given[1:] if alias[0] == "!" and GIT.fullmatch(program(given[0])) else given) + rest[1:]
    if len(rest) < 2 or "-h" in rest or "--help" in rest:
        return []
    # The redirects are there only when rough_chains split the command, and it can split a name off too
    names = [None] if names_come_in else [a for a in rest[1:] if not a.startswith("-") and not re.match(r"\d*>", a)]
    if exact and not names_come_in and not names[rest[0] == "worktree":]:
        return []  # no name at all: git refuses it

    # A flag or a word outside quotes that the shell fills in can be --force: `--$F`, `$F`, PowerShell's `@flags`
    may_force = any(FILLED_IN.search(a) and (a[0] == "-" or isinstance(a, Bare) or not exact) or ALL_ITEMS.search(a)
                    or powershell and SPLAT.fullmatch(a) for a in rest[1:] if a)
    names = [None if a and powershell and SPLAT.fullmatch(a) else a for a in names]
    if rest[0] == "worktree" and rest[1] == "remove":
        forced = may_force or any(FORCE.fullmatch(a) for a in rest[2:])
        path = None if names_come_in else next(iter(names[1:]), None)
        path = native_path(path)
        if FILLED_IN.search(repo_dir or "") and path and os.path.isabs(path):
            repo_dir = None  # the full path of the worktree tells which repo it is
        targets.append(("worktree", path, repo_dir, forced))
    elif rest[0] == "branch":
        short = "".join(a for a in rest[1:] if BRANCH_FLAGS.fullmatch(a))
        if "d" not in short.lower() and not any(DELETE.fullmatch(a) for a in rest[1:]):
            return []
        by_force = may_force or "D" in short or "f" in short or any(FORCE.fullmatch(a) for a in rest[1:])
        # `git branch -D a b` deletes every name given, so check every name.
        for a in names or [None]:
            if by_force or not filled_in("branch", a, repo_dir):  # git itself refuses to `-d` a branch that is not merged
                targets.append(("branch", a, repo_dir, by_force))
    elif rest[0] == "update-ref":  # with `-d` the other name of `git branch -D`; other refs hold no branch
        args = [a for before, a in zip(rest, rest[1:]) if "-m" not in (before, a)]  # without the reason
        ref = next((a for a in args if not a.startswith("-")), "")
        if "-d" in args and ref.startswith("refs/heads/"):
            targets.append(("branch", ref.removeprefix("refs/heads/"), repo_dir, True))
    return targets


def filled_in(kind, target, repo_dir):
    """True when the shell or another command fills in what is deleted, or in which repo: the hook cannot know it."""
    return (target is None or bool(FILLED_IN.search(target)) or bool(FILLED_IN.search(repo_dir or ""))
            or (kind == "worktree" and bool(re.search(r"[*?]", target))))


def in_folder(path, here):
    """`path` read from the folder `here`, or None for a Git Bash folder without a drive, such as `/tmp`."""
    path = native_path(os.path.expanduser(path))
    if os.name == "nt" and re.match(r"[\\/](?![\\/])", path):
        return None
    return os.path.normpath(os.path.join(here, path))


def is_full(path):
    """True when `path` says by itself which folder it is."""
    path = os.path.expanduser(path or "")
    return os.path.isabs(path) and (os.name != "nt" or bool(os.path.splitdrive(path)[0]))


def folders_reached(start, cds):
    """Returns the folders that a delete can run in (`start`, and each one that a `cd` leads to from one of these), whether
    these are all of them, and whether each `cd` leads to a folder that is there. The order of the commands, subshells and
    loops do not count: what the hook does not follow, it cannot get wrong. A `cd` to a folder that is not there fails. A
    folder reached through a link counts as both: the shell reads a `..` from the link, git from the real folder."""
    paths = [p for cd in cds for p in cd]
    known = not any(p is None or FILLED_IN.search(p) or CD_PATTERN.search(p) or in_folder(p, start) is None for p in paths)
    paths = [p for p in paths if p is not None and in_folder(p, start)]
    found = list(dict.fromkeys((start, os.path.realpath(start))))
    for here in found:  # it grows on the way
        if len(found) > MOST_FOLDERS:
            return found, False, False
        led_to = [f for f in dict.fromkeys(in_folder(p, here) for p in paths) if f not in found and os.path.isdir(f)]
        found += [f for f in dict.fromkeys(g for f in led_to for g in (f, os.path.realpath(f))) if f not in found]
    return found, known, all(any(p and in_folder(p, f) in found for p in cd for f in found) for cd in cds)


def places(kind, target, folder):
    """The folders to look in for what goes when git deletes `target` in `folder`. For a worktree that is its own folder: git
    first takes `target` as the last part of the path of one of its worktrees, and only then as a path."""
    if kind == "branch":
        return [folder]
    listed = git(["worktree", "list", "--porcelain"], cwd=folder) or ""
    name = "/" + target.replace("\\", "/").strip("/").lower()
    named = [line[len("worktree "):] for line in listed.splitlines() if line.startswith("worktree ") and line.lower().endswith(name)]
    return [os.path.normpath(p) for p in named] + [in_folder(target, folder), in_folder(target, os.path.realpath(folder))]


def files_at_risk(path):
    """Returns what a forced removal of the worktree in the folder `path` would delete for good: its `git status --porcelain`
    lines, or None when that cannot be read, which blocks too."""
    if not os.path.exists(os.path.join(path, ".git")):
        return None  # not a worktree's root
    status = git(["--no-optional-locks", "status", "--porcelain", "--untracked-files=normal"], cwd=path)
    return None if status is None else status.splitlines()


def resolve(kind, target, path):
    """(branch, tip SHA, repo root) of what git deletes, read in the folder `path` (places). Any part may be None."""
    # First as a branch: `rev-parse x` takes a tag `x` before the branch `x`. The second is for `-r origin/x`.
    refs = [f"refs/heads/{target}", target] if kind == "branch" else ["HEAD"]
    tip = next((sha for ref in refs if (sha := git(["rev-parse", ref], cwd=path))), None)
    if not tip:
        return None, None, None
    branch = target if kind == "branch" else git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=path)
    return branch, tip, git(["rev-parse", "--show-toplevel"], cwd=path)


# --- the commands followed in order -------------------------------------------------------------------------------------
# parse_targets reads what stands in the command as it is typed, and blocks a delete whose name it cannot know. `steps` reads
# further: it fills in what the command itself makes known (a variable, `$(echo x)`, `{a,b}`, the list of a `for`, an alias),
# opens the shell scripts a command runs, and reads the programs that an inline Python or Node script starts. What it cannot
# know it skips: a guess here would block commands that lose nothing.

READ_ON = re.compile(r"\b(?:worktree|branch|update-ref|rm|rmdir|rd|ri|del|erase|remove-item|rmtree|rmsync)\b|-delete\b|kill|spps|"
                     r"terminate|\.(?:sh|bash|ps1|cmd|bat)\b|\b(?:ba|z|da|k)?sh\s+[^\s-]|\bsource\s|autopilot\.py")
NO_QUOTES = str.maketrans("", "", "'\"\\`^")  # `r''m` is `rm`
MOST_VARIANTS = 50  # the commands that one command in a loop, or with `{a,b}`, stands for
MOST_SCRIPTS = 5  # a script that starts a script that …
CODE_FLAG = {"python": re.compile(r"-[A-Za-z]*c"), "node": re.compile(r"-[ep]|-pe|--eval|--print")}
SCRIPT_ENDS = {".sh": False, ".bash": False, ".ps1": True, ".cmd": True, ".bat": True}  # whether it is read as PowerShell
# A call in Python or Node that starts a program, deletes a folder or moves to one, with the texts it gets first. The other two
# forms take the texts and comments that stand elsewhere, so a call that is named in one does not count
TEXT = r"""[rRbBuUfF]{0,2}(?:'''(?:[^\\]|\\.)*?'''|\"""(?:[^\\]|\\.)*?\"""|'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`)"""
CODE_CALL = re.compile(rf"\b(run|call|check_call|check_output|[pP]open|system|getoutput|getstatusoutput|exec(?:File)?(?:Sync)?|"
                       rf"spawn(?:Sync)?|rmtree|rmSync|chdir)\s*\(\s*\[?\s*((?:{TEXT}[\s,+\[]*)*)(?=(.?))|{TEXT}|(?:#|//)[^\n]*", re.DOTALL)
CODE_FOLDER = re.compile(rf"[^()]{{0,200}}?\bcwd\s*[=:]\s*({TEXT})?", re.DOTALL)


def text_value(text):
    """The value of a text in Python or Node. What it fills in (`f"{x}"`, `${x}`) is `$unknown`."""
    kind, quote, body = re.match(r"""(\w*)('''|\"""|['"`])(.*)\2""", text, re.DOTALL).groups()
    if "r" not in kind.lower():
        body = re.sub(r"\\(\r?\n|.)", lambda m: {"n": "\n", "t": "\t"}.get(m[1], m[1].strip("\r\n")), body, flags=re.DOTALL)
    if "f" in kind.lower() or quote == "`":
        body = re.sub(r"\$?\{[^{}]*\}", "$unknown", body)
    return body.replace("\\", "/")


def code_as_shell(code):
    """The programs that a Python or Node script starts with plain texts, the folders it deletes and those it moves to, as the
    Bash commands that do the same."""
    lines = []
    for call in CODE_CALL.finditer(code):
        name, texts, after = call.groups()
        if not name:
            continue
        words, end = [], 0
        for text in re.finditer(TEXT, texts):
            joins = "+" in texts[end:text.start()] and words
            words[len(words) - bool(joins):] = [(words[-1] if joins else "") + text_value(text.group())]
            end = text.end()
        if words and ("+" in texts[end:] or after in ("%", ".")):
            words[-1] += "$unknown"
        if name == "chdir":
            lines.append(f'cd "{words[0] if words else "$unknown"}"')
        elif words:
            quoted = [f'"{w}"' if "$unknown" in w else "'" + w.replace("'", "'\\''") + "'" for w in words]
            line = f"rm -rf {quoted[0]}" if name in ("rmtree", "rmSync") else words[0] if len(words) == 1 else " ".join(quoted)
            if folder := CODE_FOLDER.match(code, call.end()):
                line = f'(cd "{text_value(folder[1]) if folder[1] else "$unknown"}" && {line}\n)'
            lines.append(line)
    return "\n".join(lines)


def spread(words, filled_by, powershell):
    """`words` with each `$(echo x)` as the text it prints and each `{a,b}` outside quotes as its words."""
    lives = [getattr(w, "live", w) for w in words]
    if filled_by and sum(w.count("$()") for w in lives) == len(filled_by):  # a backtick command is not in `filled_by`
        said = iter([printed(c[0], powershell) if len(c) == 1 else None for c in filled_by])

        def fill(m):
            text = next(said)
            return m[0] if text is None or FILLED_IN.search(text.live) else text.live
        words = [type(w).of(re.sub(r"\$\(\)", fill, live)) if "$()" in live else w for w, live in zip(words, lives)]
        words = [x for w in words for x in ([w] if not isinstance(w, Bare) or "$()" in w.live else map(Bare.of, w.live.split()))]
    out, todo = [], list(reversed(words))
    while todo:
        w = todo.pop()
        braces = isinstance(w, Bare) and not powershell and re.search(r"(?<!\$)\{((?>[^{}]*))\}", w.live)
        if braces and "," in braces[1] and len(todo) + len(out) < MOST_VARIANTS:
            todo += [Bare.of(w.live[:braces.start()] + x + w.live[braces.end():]) for x in reversed(braces[1].split(","))]
        elif w or not isinstance(w, Bare):
            out.append(w)
    return out


class Followed(Shell):
    """A Shell that also knows the lists of its loops and the aliases that the command makes."""

    def __init__(self, powershell):
        super().__init__(powershell)
        self.lists, self.aliases, self.git_aliases = {}, {}, []

    def note(self, words):
        """Notes the list of a `for` and an alias."""
        name, args = program(words[0]), words[1:]
        if name == "for" and args[1:2] == ["in"]:
            self.lists[args[0]] = [w.live for w in args[2:]] if not any(FILLED_IN.search(w.live) for w in args[2:]) else []
        elif name == "alias":
            self.aliases |= {m[1]: m[2].split() for a in args if (m := re.match(r"([\w-]+)=(.+)", a, re.DOTALL)) and m[2].strip()}
        elif name in ("set-alias", "sal", "new-alias", "nal") and len(names := [a for a in args if not a.startswith("-")]) == 2:
            self.aliases[names[0]] = names[1:]
        elif GIT.fullmatch(name) and "config" in args:
            self.git_aliases += [w for a, value in zip(args, args[1:]) if a.lower().startswith("alias.") for w in ("-c", f"{a}={value}")]

    def variants(self, words):
        """`words` once for each value of the loops around it, with an alias as what it stands for."""
        found = [words]
        for name, values in self.lists.items():
            use = re.compile(rf"\$(?:\{{{name}\}}|{name}\b)")
            if values and any(use.search(w.live) for w in words):
                found = [[type(w).of(use.sub(lambda _: value, w.live)) for w in ws] for ws in found for value in values][:MOST_VARIANTS]
        for ws in found:
            start = [Word.of(w) for w in self.aliases.get(ws[0], ())] or ws[:1]
            if self.git_aliases and GIT.fullmatch(program(start[0])):
                start[1:1] = map(Word.of, self.git_aliases)
            yield start + ws[1:]


def script_file(words, command, here, powershell):
    """The path of the shell script that `words` run and whether it is read as PowerShell, or None: `bash x.sh`, `bash < x.sh`,
    `. ./x.sh`, `powershell -File x.ps1`, or started by its own name."""
    name, args = program(words[0]), [w for w in words[1:] if not isinstance(w, Given)]
    if only_checks(name, args):
        return None
    if name in SHELLS and name not in ("eval", "trap", "iex", "invoke-expression", "[scriptblock]::create"):
        if any(a not in LONG_WITH_N and re.fullmatch(r"-\w*c|-c\w+|//?[ck]", a, re.IGNORECASE) for a in args) and not any(a.lower().startswith("-f") for a in args):
            args = [a for a in args if name == "cmd" and not a.startswith("/")]
        named = next((a for a in args if not a.startswith("-") and not SHELL_VALUE.fullmatch(a)), None)
        if named is None:
            named = next(iter(command.reads), None)
    else:
        named = words[0] if re.search(r"[\\/]", words[0]) or powershell else None
    path = None if named is None or FILLED_IN.search(getattr(named, "live", named)) else full_path(named, here)
    if not path or not os.path.isfile(path):
        return None
    kind = SCRIPT_ENDS.get(os.path.splitext(path)[1])
    if kind is None and name not in SHELLS:  # `./run`: a program, or a script that says what reads it
        if os.path.splitext(path)[1]:
            return None
        return (path, False) if re.match(r"#!.*\b(?:ba|z|da|k)?sh\b", script_text(path, 100)) else None
    return path, bool(SHELLS.get(name)) if kind is None else kind


def steps(text, powershell, here, texts, shell=None, depth=0, file=None, read=None):
    """Every command that `text` runs, in order, as (its words, the folder it runs in, whether it is PowerShell, the script file
    it stands in), with what the command makes known filled in. `texts` gets (text, whether it is PowerShell, the script
    file it stands in) of each inline script. `read`: the script files read already, each with the folder and the depth, so a
    script that a loop or itself runs again is read once; and the files the command writes, whose new text is not on disk yet."""
    if depth > MOST_SCRIPTS:
        return
    read = {} if read is None else read
    if powershell:  # `iex ("git "+"branch -D x")`
        text = re.sub(r"""(['"])\s*\+\s*\1""", "", text.replace("\\", "/"))
    try:
        found = read_chains(text, powershell)
    except ValueError:
        return
    shell = shell or Followed(powershell)
    shell.note_setters(c for chain in found for c in chain)
    folders = [((), here)]  # for each open bracket the folder it is in: a `cd` holds only up to the closing one
    for chain, command in ((chain, command) for chain in found for command in chain):
        while command.scope[:len(folders[-1][0])] != folders[-1][0]:
            folders.pop()
        if command.scope != folders[-1][0]:
            folders.append((command.scope, folders[-1][1]))
        here = folders[-1][1]
        shell.learn(command)
        command[:] = map(in_temp, shell.fill(command)) if not powershell else shell.fill(command)
        words = [w if isinstance(w, Word) else Word.of(w) for w in after_setting(command)] if powershell and command else list(command)
        words = spread(bare_command(words), command.filled_by, powershell)
        if not words:
            continue
        shell.note(words)
        if (moved := moved_to(words, here)) is not None:
            folders[-1] = (command.scope, moved)
            continue
        where = UNKNOWN if ENV_CD.search(" ".join(command[:10])) else here
        written = [w if powershell else in_temp(w) for w in shell.fill(command.writes)]
        for ws in shell.variants(words):
            name, args = program(ws[0]), ws[1:]
            if name in ("cp", "mv"):
                written += args[-1:]  # the target: the others keep their text
            elif name == "tee" or name == "sed" and any(a.startswith(("-i", "--in-place")) for a in args):
                written += args
            read |= {full_path(w, where): None for w in written if where != UNKNOWN and not FILLED_IN.search(getattr(w, "live", w))}
            yield ws, where, powershell, file
            inner = []  # (text, whether it is PowerShell, the Shell that goes on in it, the script file)
            if any(program(w) == "cmd" for w in command[:len(command) - len(words)]):  # `cmd /c "git ..."`: bare_command leaves the text
                inner = [(joined(ws), True, None, file)]
            elif name in ("xargs", "find", "parallel"):
                inner = [(" ".join(map(quoted, c)), powershell, None, file) for c in handed_on(name, args)]
            elif name in SHELLS:
                in_powershell = powershell if SHELLS[name] is None else SHELLS[name]
                goes_on = shell if name in ("eval", "iex", "invoke-expression") else None
                inner = [(s, in_powershell, goes_on, file) for s in dict.fromkeys(scripts_run(ws, chain, found, text, in_powershell))]
            elif kind := "node" if name == "node" else "python" if re.fullmatch(r"py|python[\d.]*w?", name) else None:
                at = next((n for n, a in enumerate(args) if CODE_FLAG[kind].fullmatch(a)), None)
                if at is not None:
                    code = "".join(args[at + 1:at + 2])
                elif any(a[:1] != "-" and not isinstance(a, Given) for a in args):
                    code = None  # it runs a file
                else:
                    code = next((a for a in args if isinstance(a, Given)), None) or printed(command.fed, powershell)
                if code and (code := code_as_shell(code)):
                    texts.append((code, False, file))
                    inner = [(code, False, None, file)]
            script = script_file(ws, command, where, powershell) if where != UNKNOWN else None
            # Again only when it can go deeper now
            if script and script[0] not in read and read.get((script, where), MOST_SCRIPTS) > depth:
                read[script, where] = depth
                code = script_text(script[0])
                if READ_ON.search(code.lower()):
                    inner.append((code, script[1], None, script[0]))
            for code, in_powershell, goes_on, path in inner:
                yield from steps(code, in_powershell, where, texts, goes_on, depth + 1, path, read)


def quoted(word):
    """`word` as a word of a command line again; what is filled in later stays so."""
    return '"' + word + '"' if FILLED_IN.search(getattr(word, "live", word)) else "'" + word.replace("'", "'\\''") + "'"


def script_text(path, most=1_000_000):
    """The first `most` bytes of a script file as text, or an empty one when it cannot be read."""
    try:
        with open(path, "rb") as f:
            data = f.read(most)
    except OSError:
        return ""
    text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "replace").lstrip("\ufeff")
    if path.endswith((".cmd", ".bat")):
        text = re.sub(r"(?im)^\s*@?(?:rem\b|::).*$", "", re.sub(r"%[\w~]+%?", "$X", re.sub(r"\^(.)", r"\1", text)))
    return text


# --- a folder that goes as a whole ----------------------------------------------------------------------------------------

PS_REMOVERS = ("remove-item", "ri", "rm", "del", "erase", "rd", "rmdir")
PS_REMOVE_VALUE = re.compile(r"-(?:erroraction|ea|warningaction|wa|informationaction|infa|errorvariable|ev|warningvariable|wv|"
                             r"informationvariable|iv|outvariable|ov|outbuffer|ob|pipelinevariable|pv|filter|include|exclude|"
                             r"stream|credential)", re.IGNORECASE)
NO_WORK = {"node_modules", "bin", "obj", "__pycache__", ".venv", "venv", "testresults", ".gradle", ".pytest_cache", "dist", "packages"}
MOST_SEARCHED = 2000  # folders, the ones nearest to the top first: about 0.1 s


def deleted_folders(words, here, powershell):
    """(folder, whether only what is in it goes) for each folder that `words` delete with all that is in it, as far as the
    hook can know them."""
    name, args = program(words[0]), [w for w in words[1:] if not isinstance(w, Given)]
    options = [a.lower() for a in args if a.startswith("-")]
    if name in ("rmdir", "rd") and any(re.fullmatch(r"(?://?q)*//?s(?://?[sq])*", a, re.IGNORECASE) for a in args):  # cmd's, also `/s/q`
        names = [a for a in args if not re.fullmatch(r"(?://?[sq])+", a, re.IGNORECASE)]
    elif powershell and name in PS_REMOVERS:
        if not any(re.fullmatch(r"-r[a-z]*(?::\$true)?", a) for a in options) or any(re.match(r"-(?:fi|inc|ex|wh|wi(?![a-z]))", a) for a in options):
            return []  # not all of it goes, or `-WhatIf`
        names = [x for before, a in zip(["", *args], args) if not (a.startswith("-") or PS_REMOVE_VALUE.fullmatch(before))
                 for x in a.split(",")]
        names += [a.split(":", 1)[1] for a in args if re.match(r"-(?:literal)?path:", a, re.IGNORECASE)]
    elif name == "rm" and any(re.fullmatch(r"-[a-z]*r[a-z]*|--r\w*", a) for a in options):
        names = [a for a in args if not a.startswith("-")]
    elif name == "find" and "-delete" in args and not [a for a in options if a not in ("-delete", "-depth", "-mindepth")]:
        names = [a for a in args if not a.startswith("-") and not a.isdigit()]
    else:
        return []
    found = []
    for word in names:
        live = word if powershell else getattr(word, "live", word)
        if not word or FILLED_IN.search(live):
            continue
        all_in_it = re.fullmatch(r"(?:(.*)/)?\*", live, re.DOTALL)  # `x/*`
        if all_in_it:
            word = word[:-2] or "/" if "/" in word else "."
        path = in_folder(word, here) if is_full(word) or here != UNKNOWN else None
        if path and not all_in_it and re.search(r"[*?\[]", live):
            import glob
            found += [(p, False) for p in glob.glob(path)[:MOST_VARIANTS]]
        elif path:
            found.append((path, bool(all_in_it)))
    return [(p, inside) for p, inside in found if os.path.isdir(p) and (inside or not (os.path.islink(p) or os.path.isjunction(p)))]


def is_git_dir(path):
    return os.path.isfile(os.path.join(path, "HEAD")) and os.path.isdir(os.path.join(path, "objects"))


def repos_in(folder):
    """The clones and worktrees in `folder`, itself included, as far as MOST_SEARCHED goes."""
    todo, found = [folder], [folder] if is_git_dir(folder) else []
    for here in todo:  # it grows on the way
        try:
            with os.scandir(here) as entries:
                for e in entries:
                    if e.name == ".git":
                        found.append(here)
                    elif len(todo) < MOST_SEARCHED and e.is_dir(follow_symlinks=False) and not e.is_junction() and e.name.lower() not in NO_WORK:
                        todo.append(e.path)
        except OSError:
            pass
    return found


def store_of(repo):
    """The git folder of `repo`, which holds its commits: `.git`, the one that a `.git` file names, or a bare repo itself."""
    if is_git_dir(repo):
        return repo
    dot_git = os.path.join(repo, ".git")
    try:
        with open(dot_git, encoding="utf-8", errors="replace") as f:
            return os.path.normpath(os.path.join(repo, f.read().partition("gitdir:")[2].strip().replace("\0", "")))
    except OSError:  # it is a folder
        return dot_git


def holds_objects(store):
    """True when the `objects` folder of the git folder `store` holds a file, or cannot be listed: then there may be commits
    in it. A linked worktree has its objects in the folder that its `commondir` file names."""
    try:
        with open(os.path.join(store, "commondir"), encoding="utf-8", errors="replace") as f:
            store = os.path.join(store, f.read().strip())
    except OSError:
        pass  # not a linked worktree, or a folder that the listing below cannot open either
    todo = [os.path.join(store, "objects")]
    for here in todo:  # it grows on the way
        try:
            with os.scandir(here) as entries:
                for e in entries:
                    if not e.is_dir(follow_symlinks=False):
                        return True
                    todo.append(e.path)
        except (FileNotFoundError, NotADirectoryError):
            pass
        except OSError:
            return True
    return False


def within(path, folder):
    path, folder = (os.path.normcase(os.path.realpath(p)).rstrip(os.sep) + os.sep for p in (path, folder))
    return path.startswith(folder)


def throwaway(repo, store):
    """True for a repo in the temp folder, but not for a worktree there of a repo that is somewhere else."""
    import tempfile
    return all(within(p, tempfile.gettempdir()) for p in (repo, store))


def delete_check():
    """check-deletes.py as a module."""
    return load("check_deletes", "check-deletes.py")


def temp_rm_passes(payload):
    """True when check-deletes.py lets this call delete in the temp folders of the agent VM. It looked for unsaved work of
    real repos there itself, so a repo that a test made, also one in /dev/shm, is no work to keep."""
    deletes = delete_check()
    command = (payload.get("tool_input") or {}).get("command") or ""
    paths = deletes.temp_paths(command, deletes.TEMP_ROOTS) if deletes.temp_way_open(payload) else []
    return bool(paths) and not deletes.temp_refusal(paths, deletes.TEMP_ROOTS, payload.get("session_id"))


def is_linked(store):
    """True when `store` is that of a linked worktree: its commits are in the repo it belongs to."""
    return os.path.isfile(os.path.join(store, "commondir"))


# What git's own log of HEAD or a branch says when a commit came from elsewhere
CAME_IN = re.compile(r"clone: |checkout: |reset: |fetch |(?:pull|merge)\b[^:]*: Fast-forward$|branch: (?:Created from|Reset to) (?:refs/remotes/)?origin/")


def only_fetched(repo, store):
    """True when git's logs say that no commit was made in this clone or submodule, such as a clone at a tag, which has no
    remote refs. A log that starts later than the repo (git drops lines after 90 days) proves nothing. A bare mirror has no
    logs: there a fetch overwrites every ref, so nothing is kept in it."""
    if is_linked(store):
        return False
    import glob
    logs = [os.path.join(top, name) for top, _, names in os.walk(os.path.join(store, "logs")) for name in names
            if not within(top, os.path.join(store, "logs", "refs", "remotes"))]
    logs += glob.glob(os.path.join(glob.escape(store), "worktrees", "*", "logs", "HEAD"))
    if not os.path.isfile(os.path.join(store, "logs", "HEAD")) and \
            "+refs/*:refs/*" not in (git(["config", "--get-regexp", r"^remote\..*\.fetch$"], cwd=repo) or ""):
        return False
    for path in logs:
        lines = script_text(path).splitlines()
        if not lines or not re.match("0{40}", lines[0]) or not all(CAME_IN.match(line.partition("\t")[2]) for line in lines):
            return False
    return True


def tips_in(repo, whole):
    """(branch, tip SHA) of what goes with the folder `repo`: the commit a worktree is on, and of a clone that goes as a `whole`
    each branch, a commit that no branch holds, and the stash. Of a clone only when it has a commit that no remote ref has."""
    head = git(["rev-parse", "HEAD"], cwd=repo)
    if not whole:
        return [(git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=repo), head)] if head else []
    listed = git(["for-each-ref", "--format=%(objectname) %(refname)", "refs/heads", "refs/stash"], cwd=repo) or ""
    tips = {sha: ref.removeprefix("refs/heads/") for sha, ref in (line.split(" ", 1) for line in listed.splitlines())}
    if head:
        tips.setdefault(head, "(detached)")
    # None is a git error or a timeout, so each tip is checked then
    if not tips or git(["rev-list", "--max-count=1", *tips, "--not", "--remotes"], cwd=repo) == "":
        return []
    return [(ref, sha) for sha, ref in tips.items()]


def record(kind, target, rows, command):
    """Adds a line to the removal log for each (branch, tip, repo) in `rows`."""
    from datetime import datetime, timezone
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            for branch, tip, repo_root in rows:
                fh.write(
                    f"{stamp}\t{repo_root or '?'}\t{kind}\t{target or '?'}\t"
                    f"{branch or '?'}\t{tip or '?'}\t{command.strip()[:300]}\n"
                )
    except Exception:
        pass


def lost(target, found, with_repo=False, kind=None):
    """What `blocked` holds for each (folder, branch, tip, repo) in `found` whose commits exist nowhere else. `with_repo`: the
    whole clone goes, so a local branch keeps nothing. `kind`: `branch` when git deletes the branch itself, so a default
    branch keeps nothing by its own name."""
    blocked = {}
    for cwd, branch, tip, _ in found:
        # A detached worktree loses its commits with it, unless a local branch holds them.
        if branch == "HEAD":
            if git(["for-each-ref", "--contains", tip, "refs/heads"], cwd=cwd):
                continue
            branch = "(detached)"

        # Is the tip already on the default branch, remote or local? Then nothing can be lost.
        remote_default = default_branch(cwd)
        local_default = remote_default.split("/", 1)[-1]
        goes = with_repo or kind == "branch" and branch == local_default
        if any(git(["merge-base", "--is-ancestor", tip, ref], cwd=cwd) is not None
               for ref in ((remote_default,) if goes else (remote_default, local_default))):
            continue

        # Does any remote ref contain the tip?
        contained = git(["branch", "-r", "--contains", tip], cwd=cwd)
        if contained or head_on_origin(tip, cwd):
            continue

        commits = only_here(tip, remote_default, cwd)
        if commits != []:
            blocked[target, tip] = (branch, tip, commits, target, remote_default, with_repo)
    return blocked


def starts_waiter(words):
    """True when these words start the autopilot's waiter."""
    name, args = program(words[0]), words[1:]
    return (name in ("py", "pyw") or name.startswith("python")) and any(
        a.endswith("autopilot.py") and args[n + 1:n + 2] == ["wait"] for n, a in enumerate(args))


def say_waiter():
    print("BLOCKED: `autopilot.py wait` loses its lines unless it is its own Bash call with run_in_background true: no `&`, pipe,")
    print("redirect or other command in the same call (only a `cd x &&` or `cd x;` before it is fine), and never in the foreground.")
    rs = os.path.dirname(os.path.dirname(os.path.abspath(__file__))).replace("\\", "/")
    print(f'Call: Bash(command="python {rs}/scripts/autopilot/autopilot.py wait --take-over", run_in_background=true, timeout=7200000).')
    print("Do other work in a call of its own first, and start the waiter last.")
    sys.exit(2)


def say_killed(killed):
    print(f"BLOCKED: `{killed}` stops every process with that name on this PC, also ones that are")
    print("not yours: another chat's run, a dev server, an MCP server.\n")
    print("Stop the one you started by its PID, with its process tree: `taskkill /PID {pid} /T /F`")
    print("(in Git Bash with MSYS_NO_PATHCONV=1), `Stop-Process -Id {pid}`, or `kill {pid}`.")
    print("No PID noted? Find the process that owns its port: `netstat -ano | findstr :{port}`.")
    sys.exit(2)


FORCED = "`git worktree remove --force`"
# A word that the shell fills in, so it can be an option: a variable, `$( … )`, a backtick or `{a,b}`, but no file pattern
FILLED_OPTION = re.compile(r"\$[\w{(@*#?!$-]|`|" + BRACES)


def runs(words):
    """The command of `words` without what comes before it, or each that its `xargs`, `parallel` or `find -exec` starts."""
    parts = bare_command(words)
    if parts and program(parts[0]) in ("xargs", "parallel", "find"):
        for started in handed_on(program(parts[0]), parts[1:]):
            yield from runs(started)
    elif parts:
        yield parts


def pager_grep(command, powershell, depth=0):
    """The word of a `git grep` in `command` that may open files in a program, or None: `-O` (also bundled, `-nO`),
    `--open-files-in-pager` and its short forms, or a word the shell fills in. Blunt: any group of short flags with a capital
    O counts, also after `--`. Also the command itself when it cannot be read and names `grep`."""
    try:
        found = read_chains(command, powershell)
    except ValueError:
        return command[:80]
    for words in (w for chain in found for c in chain for w in runs(after_setting(c) if powershell else c)):
        if not GIT.fullmatch(program(words[0])):
            continue
        args = words[1:]
        while args and args[0].startswith("-"):
            args = args[2 if args[0] in (*GIT_VALUE_OPTIONS, "--exec-path") else 1:]
        if args[:1] != ["grep"]:
            continue
        for a in args[1:]:  # also the words that `xargs` or `find` add: they are filled in, and can be `-O`
            if a.startswith("--op") or re.match(r"-[^-]*O", a) or FILLED_OPTION.search(getattr(a, "live", a)):
                return a
    for script, inner in shell_texts(command, powershell):  # `bash -c "git grep -O"`
        if script != command and (word := "shells in shells" if depth == 8 else pager_grep(script, inner, depth + 1)):
            return word  # too deep to read: stopped with a reason instead of a crash
    return None


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        sys.exit(0)  # input that is not JSON names no command
    tool_name = payload.get("tool_name")
    if tool_name != "Bash" and tool_name != "PowerShell":
        sys.exit(0)  # only the two shell tools run commands

    command = (payload.get("tool_input") or {}).get("command") or ""
    # Only in a headless review (`review_env` of autopilot_body.py): its permission rules cannot read options
    if os.environ.get("RS_REVIEW_RUN") and "grep" in command and (word := pager_grep(command, tool_name == "PowerShell")):
        print(f"BLOCKED: `git grep` with `{word}` can open files in a program. Leave out `-O` and `--open-files-in-pager`, and "
              "write each value out.", file=sys.stderr)
        sys.exit(2)
    if tool_name == "Bash" and waiter_misuse(command, (payload.get("tool_input") or {}).get("run_in_background")):
        say_waiter()
    killed = kill_by_name(command, powershell=tool_name == "PowerShell")
    if killed:
        say_killed(killed)
    # Almost no command names adb, so the parsing and the import are only for those that do
    if "adb" in command.lower() and (why := phone_block(command, tool_name == "PowerShell", payload.get("session_id"))):
        print(why)
        sys.exit(2)
    powershell = tool_name == "PowerShell"
    start = native_path(payload.get("cwd") or "")
    start = os.path.normpath(start if os.path.isdir(start) else os.getcwd())
    cds, targets, further, folders_gone = [], [], [], {}
    if "git" in command.lower() and any(w in command for w in ("worktree", "branch", "update-ref")):
        targets = parse_targets(command, powershell, cds)
    if any(READ_ON.search(text.lower()) for text in (command, command.translate(NO_QUOTES))):
        texts, killed = [], None
        try:
            for words, here, in_powershell, file in steps(command, powershell, start, texts):
                if not file:  # a kill by name and a waiter count only in the command itself, not in a script file it runs
                    killed = killed or (" ".join(words) if stops_by_name(words, in_powershell) else None)
                    if not powershell and starts_waiter(words) and (payload.get("tool_input") or {}).get("run_in_background") is not True:
                        say_waiter()
                folders_gone |= dict.fromkeys(deleted_folders(words, here, in_powershell))
                if GIT.fullmatch(program(words[0])) and not GIT_ELSEWHERE.search(command):
                    further += [(*t, here) for t in git_deletes(words, in_powershell)
                                if t not in targets and (t[3] or t[0] == "worktree") and not filled_in(*t[:3])  # git keeps what `-d` would lose
                                and (here != UNKNOWN or is_full(t[2]) or t[0] == "worktree" and is_full(t[1]))]
            killed = killed or next((k for text, in_powershell, file in texts if not file and (k := kill_by_name(text, in_powershell))), None)
            if killed:
                say_killed(killed)
        except Exception as e:  # a flaw in this reader blocks no command: what it read so far and the checks above still count
            print(f"check-destructive-git.py could not read all of this command, so it checked only a part: {e!r}")
            record("unread", repr(e), [(None,) * 3], command)
    if not (targets or further or folders_gone):
        sys.exit(0)

    blocked, at_risk, unknown = {}, [], []
    folders, known, settled = folders_reached(start, cds)
    settled = settled and len(cds) >= len(CHANGES_DIR.findall(command))  # else a `cd` hides in a text the hook did not read
    known = known and not payload.get("typed")  # text for a shell that runs, which can be in any folder

    for kind, target, repo_dir, forced in targets:
        full = kind == "worktree" and is_full(target)
        fixed = full or is_full(repo_dir)  # no `cd` changes what goes
        where = [start] if full else dict.fromkeys(in_folder(repo_dir or "", folder) for folder in folders)
        sure = None not in where and (fixed or known) and (full or not GIT_ELSEWHERE.search(command))
        cannot_know = filled_in(kind, target, repo_dir) or not sure and (forced or kind == "worktree")
        look = [] if cannot_know else dict.fromkeys(p for folder in where if folder for p in places(kind, target, folder))
        cannot_know = cannot_know or None in look
        look = [p for p in look if p and os.path.isdir(p)]
        found = [(path, *resolve(kind, target, path)) for path in look]
        found = [f for f in found if f[1] and f[2]]

        # Record first, also when the command is about to be allowed and when parts are
        # unknown. A partial line beats no line.
        record(kind, target, [f[1:] for f in found] or [(None,) * 3], command)

        if cannot_know:
            what = "git" + (f" -C {repo_dir}" if repo_dir else "") + (" worktree remove" if kind == "worktree" else " branch -d/-D")
            unknown.append(f"{what} {target or '(names from another command)'}")
            continue
        if kind == "worktree" and forced:
            if not (settled or fixed) or not (look or full):  # a full path to a folder that is gone holds nothing
                at_risk.append((target, None, FORCED, False))
            at_risk += [(path, files, FORCED, False) for path in look if (files := files_at_risk(path)) != []]
        blocked |= lost(target, found, kind=kind)

    for kind, target, repo_dir, forced, here in further:  # each with the one folder it runs in
        look = [p for p in dict.fromkeys(places(kind, target, in_folder(repo_dir or "", here))) if p and os.path.isdir(p)]
        found = [f for path in look if (f := (path, *resolve(kind, target, path)))[1] and f[2]]
        record(kind, target, [f[1:] for f in found], command)
        if kind == "worktree" and forced:
            at_risk += [(path, files, FORCED, False) for path in look if (files := files_at_risk(path))]
        blocked |= lost(target, found, kind=kind)

    if folders_gone and temp_rm_passes(payload):
        folders_gone = {}
    for folder, only_in_it in folders_gone:
        if os.path.basename(folder).lower() in NO_WORK and not os.path.exists(os.path.join(folder, ".git")):
            continue
        for repo in repos_in(folder):
            store = store_of(repo)
            if throwaway(repo, store):
                continue
            bare = is_git_dir(repo)
            top = git(["rev-parse", "--git-dir" if bare else "--show-toplevel"], cwd=repo)
            # Not when git reads the repo around it: then `.git`, or the bare repo, is empty or broken
            reads = bool(top) and os.path.samefile(os.path.join(repo, top), repo)
            stays = only_in_it and within(store, os.path.join(folder, ".git"))  # `rm -rf x/*` leaves x/.git
            whole = within(store, folder) and not stays and not is_linked(store)
            # A failed listing would read as "no branches" in tips_in
            lists = reads and git(["for-each-ref", "--count=1", "--format=%(refname)", "refs/heads", "refs/stash"], cwd=repo) is not None
            if not lists and holds_objects(store):
                at_risk.append((repo, None, "the delete of this folder", whole))
            if not reads:
                continue
            found = [] if stays and repo == folder else [(repo, branch, tip, repo) for branch, tip in tips_in(repo, whole)]
            record("folder", folder, [f[1:] for f in found], command)
            # A repo without a commit is a plain folder with a `git init`. A status that cannot be read blocks too
            if lists and not bare and git(["rev-parse", "--verify", "HEAD"], cwd=repo) and (files := files_at_risk(repo)) != []:
                at_risk.append((repo, files, "the delete of this folder", whole))
            if found and not only_fetched(repo, store):
                blocked |= lost(repo, found, with_repo=whole)

    if unknown:
        print("BLOCKED: cannot tell which branch or worktree this deletes, or in which repo, so cannot check that its commits")
        print("exist elsewhere.\n")
        for line in unknown:
            print(f"  {line}")
        print("\nA variable, `$(...)`, brackets, a pattern or xargs fills it in, or the command has a `cd` to a folder this check")
        print("cannot read (a variable, /tmp), sets GIT_DIR, or is typed into a running shell. Name the repo with")
        print("`git -C {full path}` only, and write a Git Bash folder such as /tmp/x as C:/... Without force, a branch name in")
        print("quotes passes: `git branch -d \"$b\"`. Else, instead of a loop, write one command for each, with the name of the")
        print("branch, or the full path of the worktree, written out:")
        print("    git -C C:/Dev/{repo} branch -D {branch}")
        print('    git -C C:/Dev/{repo} worktree remove "C:/Dev/( local )/worktrees/{repo}/{name}"\n')
    if at_risk:
        print("BLOCKED: this deletes uncommitted and untracked files for good.\n")
        for target, files, what, _ in at_risk:
            print(f"  {target}: {what}")
            if files is None and what == FORCED:
                print("    its git status cannot be read. Give the full path of the worktree, without variables.")
                continue
            if files is None:
                print("    git cannot read it, or its git status cannot be read, so nothing says what would be lost.")
                print(f"    `git -C \"{target}\" status` says why. Fix that first, or ask the user to delete the folder.")
                continue
            print(f"    {len(files)} uncommitted or untracked path(s):")
            for line in files[:5]:
                print(f"      {line}")
        print()
        listed = [whole for _, files, what, whole in at_risk if files is not None or what == FORCED]
        if not all(listed):
            print("Commit, stash (`git stash -u`) or delete the files first. A clean worktree may go with `git worktree remove`.")
        if any(listed):
            print("In a clone: commit and push the files, or delete them first. A stash is no way out: it goes with the clone.")
    if not blocked:
        sys.exit(2 if at_risk or unknown else 0)

    print("BLOCKED: refusing to delete work that exists on no remote.\n")
    for branch, tip, commits, target, remote_default, _ in blocked.values():
        print(f"  {target}")
        print(f"    branch : {branch}")
        print(f"    tip    : {tip}")
        print(f"    unique : {'?' if commits is None else len(commits)} commit(s) whose change is not on {remote_default}")
        for line in (commits or [])[:5]:
            print(f"      {line[:120]}")
        print("    no remote ref contains the tip, and it is not the head of a pull request or of a branch on origin.\n")
    if not all(whole for *_, whole in blocked.values()):
        print(f"Every tip above is recorded in {LOG_PATH}. Recover with:")
        print("    git branch <name> <tip-sha>\n")
        print("Push the branch first. When the commits may go, ask the user to delete them: this check cannot be told to.")
    if any(whole for *_, whole in blocked.values()):
        print("A whole clone goes with its commits: nothing brings them back. Before the delete:")
        print("- push each branch above (`git push origin <branch>`, a detached commit with `git push origin <tip>:refs/heads/<name>`);")
        print("  a repo without a remote needs one first (`git remote add origin <url>`);")
        if any(whole and branch == "refs/stash" for branch, *_, whole in blocked.values()):
            print("- a stash: apply it (`git stash pop`), then commit and push, or drop it when it may go (`git stash drop`);")
        print("Then ask the user to delete the folder: check-deletes.py lets no command delete a whole repo (one exception:\n"
              "temp folders, docs/guards.md).")
    sys.exit(2)


if __name__ == "__main__":
    main()
