"""PreToolUse guard of the autopilot (RS.AI docs/autopilot.md): `guard.py {feature key} {autopilot home} [{stage}]`.

autopilot.py wires it only into the background chats it starts (`claude --bg --settings`), so no other chat runs it;
their subagents run it too. Shell and write calls reach it through hooks/check-write-edit.py, in that file's process.
Once the autopilot lets go of the feature (items/{key}/autopilot.on renamed to autopilot.off), it allows everything:
the chat is mine again. With neither file there it blocks every call. Until then it blocks, with exit 2 and the reason
on stderr:
- `AskUserQuestion`: the questions go to my /rs:autopilot chat through a file;
- `gh pr merge`, `revert`, `review`, `comment`, `close`, asking someone for a review, and `gh pr create` without
  `--draft`; `gh issue comment` and `close`, which take a PR number too; `gh pr checkout`, `gh co` and `gh issue develop
  --checkout` in the RS.AI checkout the guard runs from;
- every write through `gh api` but a PR's or issue's text, a new issue, labels and Actions runs; every GraphQL mutation;
  a write to GitHub's API with curl or PowerShell; `gh auth token`, `gh repo sync`, gh aliases and extensions;
- `gh pr ready` (not `--undo`) on a PR that changes a screen without the pictures and verdict (../screens.py), and while
  a Vibe check of the feature has no good run (../vibe_checks.py);
- a forced push, a delete of a remote branch, `push --all` or `--mirror`, a push to a URL, and a push to main or master:
  named, or the current branch when no branch is named; a git command it does not know, which may be an alias or a plumbing push;
- `autopilot.py`, also as `python -m autopilot`, but for `review`, `status`, `prs`, `others` and `vibe-check`: the rest is
  for my /rs:autopilot chat; `vibe_run.py run`; starting another assistant (ASSISTANT_NAMES), which would run without this
  guard: also behind a launcher (LAUNCHERS), by a python or node script (but not by a test file that a test runner
  starts) and as GitHub's Copilot (`gh copilot`, `gh agent-task create`, a Copilot assignee); and a scheduled task, which
  runs outside the chat;
- a python or node script given in the command that writes a file, `sed -i` and `perl -i`: the guard hooks check only
  Write and Edit;
- a redirect, `tee`, `cp`, `mv` or a PowerShell write into the chat's folder, RS.AI, their worktree folders
  (`( local )/worktrees/{name}` beside them, and the older `{name}.worktrees`) or the autopilot's folder (output
  elsewhere, such as a temp folder or /dev/null, and a picture file are fine);
- a write straight into /tmp (`loose_temp_problem`), also in a Vibe builder run, when TMPDIR is a feature's temp folder:
  a redirect, `tee`, `cp`, `mv`, `mkdir` or `mktemp`;
- `../add_file.py`, which copies a binary file into a worktree, in any stage but build and change, or with a folder
  other than the chat's own item folder;
- what turns the guard or the pre-push check off, from any tool: `guard_file` lists the files, by their name and by where they
  really are (a link, a short Windows name), `environment_problem` the variables;
- in the ask stage also `git commit`, `git push` and `gh pr create`, and a `Write`, `Edit` or `NotebookEdit` outside the
  ask's own folder;
- a Bash command that only waits (`sleep N` alone, or followed by `;` or `&&` and only `echo …` or `date`, also in
  brackets): a wait is one command that ends when the thing it waits for is done.

How it reads a command (`parts`): every program the shell starts, also in brackets, `$( … )`, a heredoc, a pipe into a
shell, `bash -c`, `eval`, `xargs`, `find -exec` and a script file (also one that a script in the command or `python -m`
runs), each with the folder a `cd` before it leads to. A variable that the same command sets once, to plain text, is
filled in. **What it cannot read near something it guards is blocked**, with the plain way to write it: a git or gh command
of which a word is filled in where it matters, a text or script a shell runs that is only known when it runs, a program with
an unknown name whose words look like a guarded command, and a text with a guarded command given to a program it does not
know.

What stays possible, because this only reads what a chat starts: a program that the chat writes and builds itself (C#, a
test that a test run looks up itself, an npm script, a Makefile, a python file that builds or passes on its words in another
way than by strings, lists and names, or a launcher that is not in LAUNCHERS: `mytool claude -p x`) can do anything the
login can. A push to main and a forced push from such a program are held by git itself, unless it turns that off (`--no-verify`,
`git send-pack`, another `core.hooksPath`): the `pre-push` that `chat_settings` of autopilot_body.py sets for the chat, and that
this guard keeps in its place (../git-hooks/item_hooks.py). A merge, a review or a comment on GitHub from such a program is
held by nothing. A write to a file whose name is only known when it runs is let through too, and so is a .NET call that names a
file through a link.
When the guard itself fails, it blocks (fails closed).
"""
import functools
import json
import os
import re
import sys

RS_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
OWN_FOLDERS = (os.path.join(RS_ROOT, "scripts", "autopilot"), os.path.join(RS_ROOT, "hooks"))
sys.path += [OWN_FOLDERS[1], os.path.join(OWN_FOLDERS[0], "git-hooks")]
from item_hooks import ready  # noqa: E402
from shell_reader import (GIT_VALUE_OPTIONS, SETTERS, UNKNOWN, UNQUOTED, UNREAD_STARTERS, WRAPPERS, Bare, Command,  # noqa: E402
                          Given, Shell, Word, after_setting, bare_command, filled, full_path, handed_on, in_temp, joined,
                          moved_to, native_path, only_checks, printed, program, read_chains, rough_chains)

# subprocess, importlib and most patterns are loaded only where they are used: this runs before every shell call.

PROTECTED = {"main", "master"}
MAX_DEPTH = 5  # a shell in a shell in a shell …

# --- what the reasons say -------------------------------------------------------------------------------------------

ASK_IN_CHAT = ("my questions go to my /rs:autopilot chat, not to this one. Write them with the Write tool to {dir}/questions.json "
               "(the questions array AskUserQuestion takes) and end the turn with one line; the RS Autopilot brings the answers back")
ASK_ONLY_RESEARCHES = "the ask stage only researches: no commit, push or PR. Put what you found in {dir}/answer.md"
SCRIPT_WRITE = ("a file written by a script in the command or by `sed -i`: change files in the repo with Edit or Write, so the "
                "guard hooks check them and the line endings stay. For output outside the repo, save the script with Write "
                "and run that file")
SHELL_COPY = ("a file written by a shell redirect, `tee`, `cp`, `mv` or a PowerShell write cmdlet: change files in the "
              "repo, RS.AI or the RS Autopilot's folder with Edit or Write, so the guard hooks check them")
LOOSE_TEMP = ("`{path}` is straight in /tmp, which nothing empties after this feature: write it in your feature's temp "
              "folder, `$TMPDIR` ({own})")
LOOSE_MKTEMP = ("`mktemp` may write straight into /tmp in this form. Only a plain one passes (`-d`, `-u`, `-q`, `-t`, a name "
                "without `/`, TMPDIR not set in the command) or a template under `$TMPDIR/`: `mktemp -d` makes a folder in "
                "your feature's temp folder")
ADD_FILE_HINT = (". A font, sound or icon goes into your worktree with "
                 "`python \"{script}\" \"{dir}\" {{file}}... {{folder in your worktree}}`")
SLEEP_WAIT = ("a wait in rounds of `sleep N; echo done`: each call after a sleep reads the whole chat again. Wait in one "
              "foreground command that ends when the thing you wait for is done (`gh pr checks {url} --watch`, or "
              "`timeout 590 bash -c 'until {check}; do sleep 15; done'`, with `timeout: 600000` on the Bash call, as one "
              "call runs at most 10 minutes; run it again when it times out)")
CANNOT_READ = "the guard cannot read {what}: {how}"
OPEN_QUOTE = CANNOT_READ.format(what="this command (a quote or escape with no end)", how="close it, or run each part in a call of its own")
TOO_DEEP = CANNOT_READ.format(what=f"a shell in a shell more than {MAX_DEPTH} deep", how="write the command simpler")
TOO_MANY_BRACKETS = CANNOT_READ.format(what="this command (too many brackets open at the same time)", how="write the command simpler")
HIDDEN_TEXT = CANNOT_READ.format(what="what `{name}` runs, as it is only known when it runs", how="write the command itself out, "
                                 "without `{name}`")
HIDDEN_SCRIPT = CANNOT_READ.format(what="the script `{name}` runs, as it is only known when it runs", how="write it to a file with "
                                   "the Write tool, and run that file")
HIDDEN_FILE = CANNOT_READ.format(what="the script {name} runs", how="{why}")
NAMED_WHEN_RUN = CANNOT_READ.format(what="a word of this `{name}` command, as it is only known when it runs", how="write out {what}")
GUARDED_TEXT = CANNOT_READ.format(what="what `{name}` does with a text that holds a git push or a gh command",
                                  how="run the git or gh command as a command of its own")
NO_MARK = ("{dir} has no autopilot.on and no autopilot.off. Letting go of a feature renames the one to the other, so something took the "
           "file away. End the turn and say so. When this chat is mine again, I make an empty autopilot.off there")
GUARD_OFF = "{what}: that would turn off this guard or its check on a push"

# --- what a command starts ------------------------------------------------------------------------------------------

POSIX_SHELLS = ("bash", "sh", "zsh", "dash", "ksh")
POWERSHELLS = ("powershell", "pwsh")
EVALS = ("eval", "iex", "invoke-expression", "[scriptblock]::create")
STARTERS = ("start-process", "saps", "start")
SCHEDULERS = ("schtasks", "at", "batch", "crontab", "systemd-run", "register-scheduledtask", "new-scheduledtask")
SCRIPT_LANGUAGES = re.compile(r"(?:python[\d.]*w?|pyw?|node|ruby|perl|php|deno|bun)")
SCRIPT_TEXT_FLAG = re.compile(r"-[A-Za-z]*[ceEp]|--eval|--print")
PYTHON_TEXT_FLAG = re.compile(r"-[A-Za-z]*c")  # its `-E` takes no text
SCRIPT_IN_FLAG = re.compile(r"(?:--(?:eval|print)=|-[A-Za-z]{0,5}?[ceE])(.*[\s(;=$].*)", re.S)  # `-c"import os"`, one word
SCRIPT_VALUE_FLAGS = ("-X", "-W", "-r", "--require", "--import", "--loader")
PYTHONS = re.compile(r"python[\d.]*w?|pyw?")
MODULE_FLAG = re.compile(r"-[bBdEiIOPqRsSuvx]*m(.*)", re.S)  # `-m x`, `-mx`, `-Bm x`: behind flags that take no value
UV_MODULE_FLAG = re.compile(r"-[A-Za-z]*m")
MODULE_RUNNERS = ("cprofile", "profile", "pdb", "trace", "coverage", "runpy")  # they run a module or a script themselves
SHELL_VALUE_FLAGS = ("-o", "+o", "-O", "+O", "--rcfile", "--init-file")
SCRIPT_FILES = {".sh": "sh", ".bash": "sh", ".ps1": "powershell", ".psm1": "powershell", ".cmd": "cmd", ".bat": "cmd",
                ".py": "python", ".js": "node", ".mjs": "node", ".cjs": "node"}
# A .ps1 that makes `source` a command of its own: a function, a filter or an alias with that name
DEFINES_SOURCE = re.compile(r"(?i)\b(?:function|filter)[ \t]+(?:\w+:)?source(?![\w-])|"
                            r"(?:-alias\b|\b(?:sal|nal)[ \t])[^\n;]*(?<![\w$.-])source(?![\w-])|function:\W*source(?![\w-])")
PS_VALUES = ("-file", "-executionpolicy", "-ep", "-ex", "-windowstyle", "-w", "-workingdirectory", "-wd", "-version",
             "-inputformat", "-outputformat", "-configurationname", "-settingsfile")
# Programs that only show, search or store the text they get
TEXT_ONLY = {"echo", "printf", "grep", "egrep", "fgrep", "rg", "git", "gh", "cat", "test", "[", "[[", "head", "tail", "wc",
             "tee", "write-output", "write-host", "select-string", "ls", "cut", "tr", "diff", "jq", "true", "false", ":",
             "set-content", "add-content", "out-file", "export", "for", "case", "sort", "uniq", "find", "which", "sed"}
# Programs that write a file one of their words names, which the same command could then run
WRITES_ITS_ARGUMENTS = ("curl", "wget", "invoke-webrequest", "iwr", "dd", "install", "rsync", "ln")


def starts(name):
    """The pattern of the program `name` with its options. An option or its value is no other `name`: that one is a start of
    its own, so a long row of them is read once."""
    return rf"\b{name}(?:\.exe)?(?: (?!\S*\b{name}(?:\.exe)? )-\S*(?: (?!\S*\b{name}(?:\.exe)? )[^-\s]\S*)?)*"


def then(first, last):
    """The pattern of a line that holds `first` and further on `last`. It reads a long line once: only from the first `first`."""
    return rf"(?m:^)(?>.*?{first}).*{last}"


# A push, and a guarded command, in the text of a script or of an unknown program, once its quotes, commas and brackets are gone
GIT_PUSH_TEXT = starts("git") + r" (?:push|send-pack|subtree push)\b"
GUARDED = re.compile(
    GIT_PUSH_TEXT + "|" +
    starts("gh") + r" (?:pr (?:merge|review|comment|close|revert|create|new|ready)|issue (?:comment|close)|"
    r"auth token|repo sync|alias|extension)\b|\b(?:mergePullRequest|addPullRequestReview)|"
    r"\bautopilot(?:_body)?(?:\.py)? (?:merge|revert|unhold|drop|skip-vibe)\b|\bvibe_run\.py run\b|add_file\.py|"
    r"(?:" + starts(r"py(?:thon[\d.]*)?w?") + r"|\bsys\.executable(?: -\S+(?: [^-\s]\S*)?)*?) -[A-Za-z]{0,5}?m ?(?:[\w.]*\.)?add_file\b", re.I)
# The same in two parts, the second one anywhere after the first
GUARDED_PAIRS = ((re.compile(starts("gh") + r" api\b", re.I), re.compile(r" (?:-X|--method|-f|-F|--field|--raw-field|--input)\b", re.I)),
                 (re.compile(r"\bapi\.github\.com\b", re.I), re.compile(r"\b(?:POST|PUT|PATCH|DELETE)\b", re.I)))
CALLS_AUTOPILOT = re.compile(r"\A(?>[\s\S]*?\bautopilot(?:_body)?\b)[\s\S]*\bcmd_\w|\bcmd_(?:merge|revert|unhold|drop)\b")
ASSISTANTS = ("claude", "vibe", "codex", "gemini", "copilot")
# Each name of an assistant, as a program or a package
ASSISTANT_NAMES = {**{name: name for name in ASSISTANTS}, "claude-code": "claude", "vibe-acp": "vibe", "vibe-app-server": "vibe",
                   "mistral-vibe": "vibe", "gemini-cli": "gemini"}
ANY_ASSISTANT = "|".join(sorted(ASSISTANT_NAMES, key=len, reverse=True))
CLAUDE_FILE = re.compile(r"(?:^|/)(?:claude-code/cli\.js|claude/versions/\d[\w.-]*)$", re.I)  # Claude Code, started by its path
# Programs that start a command named further on in their words: each word that names an assistant counts there
LAUNCHERS = (*WRAPPERS, *UNREAD_STARTERS, "npm", "pnpm", "yarn", "bun", "uv", "uvx", "pipx", "script", "unbuffer", "tmux", "screen",
             "fd", "fdfind", "setpriv", "chrt", "xvfb-run", "dbus-run-session", "ltrace", "runuser", "parallel")
PACKAGE_RUNNERS = ("npm", "pnpm", "yarn", "bun", "uv", "pipx")  # they run one only with a word of RUNS, else they manage packages
RUNS = {"exec", "x", "dlx", "run"}
PACKAGE_OPTIONS = ("--from", "--with", "-p", "--package", "--spec")  # of a package runner: the value is not the program
# What starts a program, as the name of a call in python or node
PROGRAM_STARTS = r"run|call|check_\w+|Popen|popen|system|get(?:status)?output|exec\w*|spawn\w*|create_subprocess\w*|startfile"
# A string in a python or node script, and one word of a command there: a string, a name, or a call such as `which("x")`
TEXT = r"""[rRbBfFuU]{0,2}(?:"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)"""
WORD = rf"(?:{TEXT}|[\w.]+(?:\([^()\n]*\))?(?![\w(]))"
# Where a node script names a program it may start: the head of a list (`["claude", "-p"]`, not `d["claude"]`), and what a call
# that starts one gets first. No two runs of spaces next to each other: the time would grow with their square.
SCRIPT_COMMAND = (rf"(?:(?<![\w\])])\[|\b(?:{PROGRAM_STARTS})\s*\()\s*(?:[\w.]*P_\w+\s*,\s*)?(?:\[\s*)?"
                  rf"({WORD}(?:\s*,\s*(?:\[\s*)?{WORD})*)")
SCRIPT_NAMED = rf"\b(\w+)\s*=\s*(?:[\w.]+\(\s*)?({TEXT})"  # `exe = "claude"`, `exe = which("claude")`
# `$(which claude)`, also between backticks, with options or a pipe: the shell starts that assistant (`command -v claude` is
# read as `claude` itself)
FOUND_ASSISTANT = re.compile(rf"""(?:\$\(|`)\s*which\s+(?:-\w+\s+)*["']?({ANY_ASSISTANT})(?:\.exe)?["']?(?![\w.-])"""
                             r"""[^()`\n]*[)`]""")
# A command text that starts an assistant, at its start or after a separator, with or without a folder before the name.
STARTS_ASSISTANT = re.compile(rf"""(?:^|[;&|\n(`{{])[ \t"']*(?:[^\s;&|(`"']*[/\\])?({ANY_ASSISTANT})(?:\.exe|\.cmd)?(?![\w.-])""", re.I)
SCRIPT_STARTS = re.compile(r"subprocess|\bPopen\b|\bsystem\b|\bpopen\b|\bexec\w*\b|\bspawn\w*\b|child_process|\burlopen\b|"
                           r"\brequests\b|\bhttpx?\b|\bfetch\(|`|\bStart\b", re.I)
# A program that a script starts, whose name the shell fills in
SCRIPT_STARTS_FILLED = re.compile(r"\b(?:system|popen|run|call|check_\w+|exec\w*|spawn\w*)\(\s*\[?\s*[rfb]*['\"]?\$[\w{(]", re.I)
SCRIPT_LOADS = re.compile(then(r"\bimport\b", r"\bautopilot(?:_body)?\b") + r"|\bimport_module\b|\bspec_from_file_location\b|\brunpy\b|\bexec\(")
# How a script in the command runs a file as code: the file after a call that loads one, a module by its name, and the folders it
# is looked up in. `exec` and `eval` may run each file that the script names (a regex's `.exec(` is another one)
LOADS_A_FILE = (r"\b(?:run_path|run_module|import_module|__import__|spec_from_file_location|require|import|from)\s*(?:\(\s*)?"
                r"(?:['\"]\w*['\"]\s*,\s*)?[rf]?['\"]([^'\"\n]{1,300})['\"]")
LOADS_A_MODULE = r"\b(?:import|from)\s+([A-Za-z_][\w.]*(?:\s*,\s*[A-Za-z_][\w.]*)*)"
LOADS_FROM = r"\bsys\.path\.\w+\([^)'\"\n]{0,40}['\"]([^'\"\n]{1,300})['\"]"
RUNS_A_TEXT = r"(?<![.\w])(?:exec|execfile|eval)\s*\(|\brunIn\w*Context\("
READS_A_TEXT = r"\bopen\s*\(|\bread|\bstdin\b|\binput\(|\burlopen\b|\bargv\b|\benviron\b|\bprocess\.env\b|\bfetch\("
# `autopilot.on` or `.off` up to the o, and the autopilot's folder: by name, or by the short name that Windows gives them
MARK_NAME, HOME_NAME = r"(?:autopilot|autopi~\d)\.o", r"(?:\.rs-autopilot|\brs-aut~\d)"
SCRIPT_TURNS_OFF = re.compile("|".join((
    then(r"(?:remove|rename|replace|unlink|rmtree|pop|del(?:ete)?|environ|set\w{0,40}variable|write\w*|move|open)\b",
         rf"(?:{MARK_NAME}(?:n|ff)\b|GIT_CONFIG_|RS_STAGE_ITEM)"),
    then(r"\b(?:rename|replace|rmtree|move)\(", HOME_NAME), then(rf"{MARK_NAME}n\b", r"\)\.(?:delete|moveto)\b"),
    r"\bcore\.hooksPath\b")), re.I)
# A file write in Python or Node: write_text, open(…, 'w'), a copy, move or delete, fs.writeFile
SCRIPT_WRITES = (r"\.write_(?:text|bytes)\(|" + then(r"\bopen\(", r",\s*(?:mode\s*=\s*)?['\"][rbt]*[wax+][bt+]*['\"]") +
                 r"|\.open\(\s*['\"][rbt]*[wax+]|\bshutil\.(?:copy\w*|move)\(|\bos\.(?:replace|rename|remove|unlink)\(|"
                 r"\b(?:writeFileSync|writeFile|appendFileSync|appendFile|createWriteStream|copyFileSync|"
                 r"renameSync|rmSync|unlinkSync)\(")


def flat(text):
    """A script's text with its quotes, commas and brackets as spaces: `['git', 'pu' + 'sh']` is `git push`."""
    text = re.sub(r"['\"]\s*\+\s*['\"]", "", text)
    return re.sub(r"[\s'\"`,\[\]()+\\^]+", " ", text)


def guarded(text):
    """The guarded command that a text holds, or None."""
    text = flat(text)
    if m := GUARDED.search(text):
        return m[0]
    for first, last in GUARDED_PAIRS:
        if (m := first.search(text)) and (end := last.search(text, m.end())):
            return text[m.start():end.end()]
    return None


def turns_off(text):
    """Whether a script changes what keeps the guard on. The words come first: few scripts hold one, and the pattern is slow."""
    low = text.lower()
    return any(w in low for w in ("autopilot.o", "autopi~", ".rs-autopilot", "rs-aut~", "git_config_", "rs_stage_item", "core.hookspath")) and \
        bool(SCRIPT_TURNS_OFF.search(text))


def calls_autopilot(text):
    return "cmd_" in text and bool(CALLS_AUTOPILOT.search(text))


class Part:
    """One program that a command starts. `words`: the program and its arguments. `before`: what stands before the program
    (settings, `env`, `timeout 5`). `here`: the folder it runs in. `inline`: the script a python or node gets in the
    command, `python`: a python gets it. `problem`: why the guard cannot read what it runs, `absent`: because that script is
    not there. `whole` and `given`: on the Part of a command itself, all its words and the heredoc or here-string that it
    reads. `sources`: the commands that fill in its `$()`, as (command, whether what it reads from a heredoc counts too):
    those of a `$( … )`, and what feeds an `xargs`."""

    whole, given, sources, absent = (), (), (), False

    def __init__(self, words, before=(), here=None, command=None, inline=None, problem=None, python=False):
        self.words, self.before, self.here, self.inline, self.problem = words, before, here, inline, problem
        self.python = python
        self.writes = command.writes if command is not None else []
        self.reads = command.reads if command is not None else []  # the files of a `<`
        self.name = program(words[0]) if words else ""
        self.known = bool(words) and not filled(words[0])

    def at(self, name):
        """The words after the program `name`: this part's program, or a word further on, as a program the guard does not
        know may start it (`flock f git push`). None when it is not there, or only as a text."""
        if self.name == name and self.known:
            return self.words[1:]
        if self.name in TEXT_ONLY and self.known:
            return None
        return next((self.words[i + 1:] for i, w in enumerate(self.words) if i and program(w) == name), None)


def parts(text, powershell, here, shell=None, depth=0):
    """Every program that the command line `text` starts, as a Part: also in what a shell in it runs as text, from a pipe or
    from a file. `shell`: the Shell that goes on in this text, as for `eval`."""
    if depth > MAX_DEPTH:
        yield Part([], here=here, problem=TOO_DEEP)
        return
    shell = shell or Shell(powershell)
    try:
        found = read_chains(text, powershell)
    except ValueError as e:
        if str(e) == "too many open brackets":
            yield Part([], here=here, problem=TOO_MANY_BRACKETS)
            return
        if guarded(text):
            yield Part([], here=here, problem=OPEN_QUOTE)
            return
        found = [[Command(map(Word.of, c)) for c in chain] for chain in rough_chains(text, powershell)]
    shell.note_setters(c for chain in found for c in chain if c)
    folders = [((), here)]  # for each open bracket the folder it is in: a `cd` holds only up to the closing one
    for command in (c for chain in found for c in chain):
        while command.scope[:len(folders[-1][0])] != folders[-1][0]:
            folders.pop()
        if command.scope != folders[-1][0]:
            folders.append((command.scope, folders[-1][1]))
        shell.learn(command)
        setting = powershell and re.match(r"\$[\w:]+[-+*/%?]*(?:=|$)", " ".join(command[:2]).replace(" ", ""))
        kept = 1 if setting and "=" in "".join(command[:2]) else 0  # the name that `$g = …` gives a value is no use of it
        command[:], command.writes = command[:kept] + shell.fill(command[kept:]), shell.fill(command.writes)
        if not powershell and "wsl" not in command:
            command[:], command.writes, command.reads = (list(map(in_temp, ws)) for ws in (command, command.writes, command.reads))
        substitutions = tuple((inner, False) for chain in command.filled_by for inner in chain)
        for part in started(command, command, folders[-1][1], shell, depth):
            if substitutions:
                part.sources = (*part.sources, *substitutions)
            moved = moved_to(part.words, part.here)
            if moved is not None:
                folders[-1] = (command.scope, moved)
            yield part
    if FOUND_ASSISTANT.search(text):  # `"$(which claude)" -p`: read it also with the name in that place, only for this
        again = parts(FOUND_ASSISTANT.sub(r"\1", text), powershell, here, None, depth)
        yield from (part for part in again if part.words and assistant_problem(part.name, part.words))


def started(words, command, here, shell, depth):
    """The Part of one command, and those of everything it starts."""
    given = [w for w in words if isinstance(w, Given)]
    words = [w for w in words if not isinstance(w, Given)]
    rest = bare_command(after_setting(words) if shell.powershell and words else words)
    before = words[:len(words) - len(rest)]
    if rest and (known := installed(rest[0], here, shell.powershell or "cmd" in map(program, before), shell.written)):
        rest = [known, *rest[1:]]
    dotted = shell.powershell and rest[:1] == ["."]  # `. ./x.ps1`
    if dotted:
        rest = ["source", *rest[1:]]
    part = Part(rest, before, here, command)
    part.whole, part.given = words, given
    note_writes(part, given, shell)
    if not rest:
        yield part
        return
    name, args = part.name, rest[1:]

    def text_of(name):
        """What the command reads on its input: a heredoc, or what the pipe before it prints; None when that is unknown."""
        return given[-1] if given else printed(command.fed, shell.powershell)

    def run(text, powershell, inner=None):
        if text is None or not text.strip() or filled(text) and (inner or re.fullmatch(r"[^\s;|&]*", text.strip())):
            return [Part(rest, part.before, here, problem=HIDDEN_TEXT.format(name=name))]
        return parts(text, powershell, here, inner, depth + 1)

    def file(path, kind=None, test=False):
        return script_parts(path, kind, here, shell, depth, test)

    def script(text):
        """A script in the command, and each file that it runs as code."""
        kind = "node" if name == "node" else "python"
        yield inline_part(text, name, here)
        files = loaded_files(text, kind, here, shell) if text else ()
        if files is None:
            yield Part([], here=here, problem=HIDDEN_SCRIPT.format(name=name))
        for path in files or ():
            yield from file(path, kind)

    def writing(targets, folder):
        """The Part for files that a program writes by an option or a script of its own, as a redirect to them."""
        part = Part([Word.of(":")], here=folder)
        part.writes = targets
        note_writes(part, (), shell)
        return [part] if targets else []

    yield part
    if "cmd" in map(program, part.before):  # `cmd /c git push`: bare_command leaves the command
        text = joined(rest)
        yield from run(Word.of(re.sub(r"\^(.)", r"\1", re.sub(r"%\w+%", "$X", text.live))), True)
    elif name in EVALS:
        yield from run(joined(args) if args else text_of(name), shell.powershell, shell)
    elif name == "trap":
        yield from run(args[0], shell.powershell) if args and args[0] not in ("-", "") else ()
    elif name == "source" and shell.ps1 and not dotted and args[:1] == ["="]:
        # `Source = $s`, as in `@{ }`: PowerShell has no `source`, so no file runs, but the value may be a command.
        # A .ps1 that names a `source` of its own is not `ps1` here; one that gets it from another file is not seen
        yield from started(args[1:], Command(), here, shell, depth + 1) if depth < MAX_DEPTH else run(None, True)
    elif name in ("source", "."):
        yield from file(args[0], "powershell" if shell.powershell else "sh") if args else run(None, False)
    elif name in POSIX_SHELLS:
        if only_checks(name, args):
            return
        k = 0
        while k < len(args) and args[k][:1] in ("-", "+") and not re.fullmatch(r"-\w*c", args[k]) and args[k] != "-":
            k += 2 if args[k] in SHELL_VALUE_FLAGS else 1
        if any(a in ("--rcfile", "--init-file") for a in args[:k]):
            yield from run(None, False)
        elif k < len(args) and args[k] != "-" and args[k][0] == "-":
            text = joined(args[k + 1:]) if args[k + 1:] and " " not in args[k + 1].strip() else (args[k + 1:] or [None])[0]
            yield from run(text, False)
        elif k < len(args) and args[k] != "-" and "-s" not in args[:k]:
            yield from file(args[k], "sh")
        elif not ({"--version", "--help"} & set(args)):
            yield from file(command.reads[0], "sh") if command.reads else run(text_of(name), False)
    elif name in POWERSHELLS:
        k = 0
        while k < len(args) and args[k].startswith("-") and not re.fullmatch(r"-(?:c\w*|f\w*|e|ec|en\w*|)", args[k], re.I):
            k += 2 if args[k].lower() in PS_VALUES else 1
        flag = args[k].lower() if k < len(args) and args[k].startswith("-") else ""
        if re.fullmatch(r"-(?:e|ec|en\w*)", flag):
            yield from run(None, True)
        elif flag.startswith("-f") or (not flag and k < len(args) and args[k].lower().endswith(".ps1")):
            yield from file(args[k + bool(flag)], "powershell") if len(args) > k + bool(flag) else run(None, True)
        elif k < len(args) and flag != "-":
            yield from run(joined(args[k + bool(flag):]), True)
        elif not any(a.lower() in ("-v", "-version", "-help", "-?") for a in args):
            yield from run(text_of(name), True)
    elif name == "cmd":
        yield from run(text_of(name), True)
    elif name in STARTERS:
        first, others, k = [], [], 0  # what `-FilePath` and `-ArgumentList` name, also without those options
        while k < len(args):
            option = args[k].lower()
            if option.startswith(("-f", "-a")) or not option.startswith("-"):
                k += option.startswith("-")
                (others if option.startswith("-a") or first else first).extend(args[k:k + 1])
            elif option.startswith(("-wo", "-wi", "-v", "-c", "-r", "-e")):
                k += 1
            k += 1
        words = [Word.of(x) for x in re.split(r"[,\s]+", joined(first + others).live) if x not in ("", "@")]
        yield from started(words, Command(), here, shell, depth + 1) if depth < MAX_DEPTH else run(None, True)
    elif name in ("xargs", "parallel", "find"):
        # The `$()` that stands for what `xargs` reads: the pipe before it, a heredoc or a `<<<` fills it in
        feeds = () if name == "find" else tuple((c, True) for c in (command.fed, Command(given)) if c)
        for words in handed_on(name, args):
            for inner in started(words, Command(), here, shell, depth + 1) if words and depth < MAX_DEPTH else ():
                inner.sources = (*inner.sources, *feeds)
                yield inner
    elif name == "git" and part.known:
        for text in git_texts(args):
            yield from run(text, False)
        yield from writing(git_writes(args), git_dir(git_parts(args)[0], here))
    elif name == "sed":
        targets, texts = sed_does(args)
        for text in texts:
            yield from run(text, False)
        yield from writing(targets, here)
    elif name == "pytest":
        yield from (p for path in module_files([Word.of(name), *args], here, shell) for p in file(path, "python", True))
    elif SCRIPT_LANGUAGES.fullmatch(name):
        k, kind = 0, "node" if name == "node" else "python"
        at, module = python_module(name, args)
        if module is not None and "-m" not in args[:at + 1]:  # `-mx`, `-Bm x`: also read below, as a plain flag
            for path in module_files([module, *args[at + 1:]], here, shell):
                yield from file(path, kind, module in ("unittest", "pytest"))
        while k < len(args) and args[k].startswith("-") and args[k] not in ("-", "-m") and not takes_text(name, args[k]):
            if attached := SCRIPT_IN_FLAG.fullmatch(getattr(args[k], "live", args[k])):
                yield from script(Word.of(attached[1]))
            k += 2 if args[k] in SCRIPT_VALUE_FLAGS else 1
        if k < len(args) and args[k] == "-m":
            for path in module_files(args[k + 1:], here, shell):
                yield from file(path, kind, args[k + 1] in ("unittest", "pytest"))
        elif k < len(args) and takes_text(name, args[k]):
            text = args[k + 1] if k + 1 < len(args) else Word("")
            if getattr(text, "live", text).strip() == "$()" and len(command.filled_by) == 1 and len(command.filled_by[0]) == 1:
                text = printed(command.filled_by[0][0], shell.powershell)  # `python -c "$(cat <<'E' ...)"`
            yield from script(text)
        elif k < len(args) and args[k] != "-":
            yield from file(args[k], kind)
        elif command.reads and not given:
            yield from file(command.reads[0], kind)
        elif given or command.fed is not None:
            yield from script(text_of(name))
    else:
        path = rest[0]
        kind = SCRIPT_FILES.get(os.path.splitext(path)[1].lower())
        if kind or (part.known and re.match(r"\.{0,2}[\\/]|[A-Za-z]:[\\/]", path) and not os.path.splitext(path)[1]) or \
                (re.search(r"[\\/]", path) and full_path(path, here) in shell.written):  # `"$D/run"`, written by this command
            yield from file(path, kind)
        elif re.match(r"(?:git|gh)(?:\.exe)?,", path):  # `[Diagnostics.Process]::Start('git', 'push origin main')`
            words = [Word.of(x) for x in re.split(r"[,\s]+", joined(rest).live) if x]
            yield from started(words, Command(), here, shell, depth + 1) if depth < MAX_DEPTH else ()
        elif name not in TEXT_ONLY or not part.known:
            texts = [w for w in (*args, *given) if re.search(r"\s", w)]
            if any(map(guarded, texts)):
                yield Part(rest, part.before, here, problem=GUARDED_TEXT.format(name=rest[0]))


def takes_text(name, flag):
    return bool((PYTHON_TEXT_FLAG if name.startswith("py") else SCRIPT_TEXT_FLAG).fullmatch(flag))


def python_module(name, args):
    """(k, module) for what `-m x`, `-mx` or `-Bm x` of a python names, with `args[k]` the word that holds it. (0, None) for a
    python that runs no module, and for another program."""
    k = 0
    while PYTHONS.fullmatch(name) and k < len(args) and args[k].startswith("-") and args[k] != "-":
        flag = MODULE_FLAG.fullmatch(args[k])
        if flag and flag[1]:
            return k, Word.of(getattr(args[k], "live", args[k])[flag.start(1):])
        if flag:
            return (k + 1, args[k + 1]) if k + 1 < len(args) else (0, None)
        if takes_text(name, args[k]):
            break
        k += 2 if args[k] in SCRIPT_VALUE_FLAGS else 1
    return 0, None


def inline_part(text, name, here):
    """The Part of a script that a python or node gets in the command. `text`: None when the guard cannot tell what it is."""
    live = getattr(text, "live", text)
    filled_in = r"\$(?:\(\)|\w+|\{[^{}]*\})"
    if text is None or SCRIPT_STARTS_FILLED.search(live) or \
            re.search(filled_in, live) and not re.search(r"\w", re.sub(filled_in + r"|\b(?:exec|eval)\b", "", live)):
        return Part([], here=here, problem=HIDDEN_SCRIPT.format(name=name))
    return Part([], here=here, inline=text, problem=script_problem(text), python=bool(PYTHONS.fullmatch(name)))


def code_file(name, folder, shell):
    """The python or node file that `name` stands for in `folder`, also without its ending or as a folder; None when there is
    none, or the folder is not known."""
    for path in (name, *(name + end for end in (".py", ".js", ".mjs", ".cjs", "/__main__.py", "/__init__.py", "/index.js"))):
        full = full_path(path, folder)
        if full and (full in shell.written or os.path.isfile(full)):
            return full
    return None


def plain(live):
    """A path out of a script's text as the program gets it: the characters that the shell's quotes hid back to plain
    ones, so a folder with a `~` in its name (a short Windows name) is found on disk. A `~` that the quotes hid at the
    start stays hidden, so full_path does not expand it to the home folder: the shell does not expand a quoted `~`."""
    text = live.translate(UNQUOTED)
    return live[:1] + text[1:] if live.startswith("\ue07e") else text


def loaded_files(text, kind, here, shell):
    """The files that a script in the command runs as code, as far as it names them. None for one that runs a text it reads from
    a place the guard cannot find."""
    live = getattr(text, "live", text)
    folders = [here, *(full_path(plain(f), here) or UNKNOWN for f in re.findall(LOADS_FROM, live))]
    names = [n for n in re.findall(LOADS_A_FILE, live) if not n.endswith(".json")]
    modules = [n.strip() for found in re.findall(LOADS_A_MODULE, live) for n in found.split(",")] if kind == "python" else []
    found = [p for n in (*names, *(m.replace(".", "/") for m in modules)) for f in folders if (p := code_file(n, f, shell))]
    if re.search(RUNS_A_TEXT, live) and re.search(READS_A_TEXT, live):
        quoted = [Word.of(n) for n in re.findall(r"['\"]([^'\"\n]{1,300})['\"]", live)]
        run = [n for n in quoted if filled(n) or code_file(n, here, shell)] or [n for n in quoted if re.search(r"\w\.(?:py|[cm]?js|txt)$", n)]
        if not run:
            return None
        found += run
    return list(dict.fromkeys(found))


def module_files(args, here, shell):
    """The files that `python -m` runs: the module, and what `unittest` and `pytest` get by name, as a path, as a module with a
    class behind it, or as `discover -s {folder} -p {file}`. Not the tests that those look up themselves."""
    tests = args[:1] in (["unittest"], ["pytest"])
    if args[:2] == ["unittest", "discover"]:
        options = {a: Word.of(value.live) for a, value in zip(args, args[1:]) if a in ("-s", "--start-directory", "-p", "--pattern")}
        start, pattern = options.get("-s") or options.get("--start-directory") or ".", options.get("-p") or options.get("--pattern")
        return [Word.of(f"{getattr(start, 'live', start)}/{pattern.live}")] if pattern and "*" not in pattern else []
    found = []
    for word in args if tests else args[:1]:
        name = Word.of(word.live.split("::")[0])
        if word.startswith("-"):
            continue
        if filled(name) or name.endswith(".py"):
            found.append(name)
            continue
        steps = name.split(".")
        found += [p for k in range(len(steps), 0, -1) if (p := code_file("/".join(steps[:k]), here, shell))][:1]
    return found


def main_file(folder, kind):
    """The file that `node {folder}` or `python {folder}` runs, or None."""
    names = ["__main__.py"]
    if kind == "node":
        try:
            with open(os.path.join(folder, "package.json"), encoding="utf-8") as f:
                main = json.load(f).get("main")
        except (OSError, ValueError, AttributeError):
            main = None
        names = [*((main, f"{main}.js", f"{main}/index.js") if isinstance(main, str) else ()), "index.js"]
    return next((p for n in names if os.path.isfile(p := os.path.normcase(os.path.normpath(os.path.join(folder, n))))), None)


def installed(word, here, may_be_cmd, written):
    """The name of an installed program that is a script itself, such as `npm` for `npm.cmd`, or None: also for one that the
    command writes, or that is in the folder, as cmd starts that one first."""
    name, kind = os.path.splitext(word)
    if kind.lower() not in (".cmd", ".bat", ".ps1") or re.search(r"[\\/]", word) or filled(word):
        return None
    full = full_path(word, here) if may_be_cmd else ""
    if full is None or os.path.exists(full) or any(os.path.basename(p) == word.lower() for p in written):
        return None
    import shutil
    return Word.of(name) if shutil.which(word) else None


def script_parts(path, kind, here, shell, depth, test=False):
    """The Parts of a script file that a command runs. `autopilot.py` only loads autopilot_body.py beside it, so that one
    is read too, also for a copy of it under another name (file_parts puts it in `bodies`)."""
    bodies = []
    found = file_parts(path, kind, here, shell, depth, bodies, test)
    return [*found, *(part for body in bodies for part in file_parts(body, "python", here, shell, depth, [], test))]


def file_parts(path, kind, here, shell, depth, bodies, test=False):
    """The Parts of one script file. A shell script is read as commands, also one of the repo. Of a python
    or node file only what the chat wrote counts: the lines that are not on the repo's default branch. `test`: a test run gets
    the file by its name (test_problem)."""
    name = f"`{path}`"

    def hidden(why):
        return [Part([], here=here, problem=HIDDEN_FILE.format(name=name, why=why))]

    def note_body(text):
        """Whether the script is a python loader of autopilot_body. The body beside the path it is run by, also a link's
        path, goes in `bodies`."""
        # a written `./run`: any line, as a file that the command writes twice holds both texts
        python = kind == "python" or kind is None and bool(re.search(r"(?m)^#!.*python", text))
        if not python or "autopilot_body" not in text:
            return False
        body = os.path.join(os.path.dirname(full), AUTOPILOT_FILES[1])
        if body != full and (body in shell.written or os.path.isfile(body)):
            bodies.append(body)
        return True

    full = full_path(path, here)
    if filled(path) or full is None:
        if shell.in_file and kind in ("python", "node"):  # a script of the repo that finds its own folder
            return []
        return hidden("write its path and that of a `cd` before it out in full, without a variable or `$( … )`; for a temp "
                      "folder, take a name of your own in place of `mktemp`")
    whole, old = None, ()
    if kind in ("python", "node") and os.path.isdir(full):
        if any(p.startswith(full + os.sep) for p in shell.written):
            return hidden("the same command writes in that folder: write the file with the Write tool, and run it in a call of its own")
        full = main_file(full, kind) or os.path.join(full, "index.js")
    noted = full
    if shell.written and full not in shell.written and (real := real_path(full)):  # written by another name, through a link
        noted = next((other for other in shell.written if real_path(other) == real), full)
    if full in shell.harmless and noted not in shell.written or surely_in(full, OWN_FOLDERS):
        return []  # RS.AI's own scripts: a chat cannot change them, and the checks on their command line hold
    if noted in shell.written:
        text = shell.written[noted]
        if text is None:
            return hidden("it is written by the same command: write it with the Write tool, and run it in a call of its own")
        note_body(text)
    else:
        try:
            with open(full, "rb") as f:
                data = f.read(2_000_001)
        except OSError as e:
            if kind is None:
                return []
            found = hidden("it is not there yet: run it in a call of its own once it is")
            found[0].absent = isinstance(e, (FileNotFoundError, NotADirectoryError))
            return found
        if kind is None:  # started by its own name: `./gradlew`
            first = data[:200].split(b"\n")[0].decode("utf-8", "replace")
            if not first.startswith("#!"):
                return []
            kind = "python" if "python" in first else "node" if "node" in first else "sh" if "sh" in first else "python"
        if len(data) > 2_000_000:
            return hidden("it is over 2 MB")
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "replace")
        loader = note_body(text)
        named = guarded(text) or turns_off(text) or calls_autopilot(text) or kind in ("python", "node") and assistant_start(text) or \
            test and re.search(r"""(['"])(?:git|gh)(?:\.exe)?\1""", text)  # a test may build a command: `c.append("push")`
        if kind in ("python", "node") and not named:
            if not loader:  # a loader is read again: its body may change between two runs
                shell.harmless.add(full)
            return []
        default = on_default_branch(full)
        if kind in ("python", "node"):
            old = set((default or "").splitlines())
            if old.issuperset(text.splitlines()):
                return []
            if test:
                return [Part([], here=here, problem=test_problem(text, old))]
            whole, text = text, "\n".join(line for line in text.splitlines() if line not in old)
        elif default is not None and not named and default.splitlines() == text.splitlines():
            return []  # my own script, such as `gradlew`, that names nothing this guards
    if kind in ("python", "node"):
        return [Part([], here=here, problem=test_problem(text) if test else script_problem(text, whole, old))]
    if kind == "cmd":
        text = re.sub(r"(?im)^\s*(?:rem\b|::).*$", "", re.sub(r"%[\w~]+%?", "$X", re.sub(r"\^(.)", r"\1", text)))
    powershell = kind in ("powershell", "cmd")
    inner = Shell(powershell, True)
    inner.ps1 = kind == "powershell" and not DEFINES_SOURCE.search(text)
    return parts(text.replace("\\", "/") if powershell else text, powershell, here, inner, depth + 1)


def on_default_branch(path):
    """The text the file has on its repo's default branch, or None when it is not there."""
    p = git_run(os.path.dirname(path), "show", f"origin/HEAD:./{os.path.basename(path)}")
    return p.stdout if p.returncode == 0 else None


def script_problem(text, whole=None, old=()):
    """Why a python or node script may not run, or None: it starts a guarded command or another assistant, or turns the guard
    off. `whole` and `old`: the file that `text` holds the new lines of, and its other lines."""
    if turns_off(text):
        return GUARD_OFF.format(what="a script that changes the guard's own files or settings")
    if SCRIPT_LOADS.search(text) and calls_autopilot(text):
        return "a script that runs a command of autopilot.py: only my /rs:autopilot chat runs those"
    if (held := guarded(text)) and SCRIPT_STARTS.search(text):
        return (f"a script that starts programs and holds `{held[:60]}`: run that command as one of its own, so the guard can read "
                "it. A test file that only holds the words runs with `python -m unittest {file}`")
    return assistant_start(whole or text, old)


def assistant_start(text, old=()):
    """Why a python or node script may not run, or None: it starts another assistant, by a command that is written out.
    Free is what is free on the command line. `old`: the lines that the chat did not write."""
    low = text.lower()
    if not any(name in low for name in ASSISTANTS) or not SCRIPT_STARTS.search(text):
        return None
    import ast
    import shlex
    try:
        starts = python_starts(ast.parse(text), text.splitlines(), old)
    except (SyntaxError, ValueError, RecursionError):  # node, or python that cannot run
        starts = written_starts("\n".join(line for line in text.splitlines() if line not in old))
    lines = []
    for words in filter(None, starts):
        if words[1:] and program(words[1]) == program(words[0]) in ASSISTANT_NAMES:  # `os.execvp("claude", ["claude", …])`
            words = [words[0], *words[2:]]
        lines.append(shlex.join(words))
        if re.search(r"\s", words[0]):  # `os.system("claude -p x")`: the first word is a whole command line
            lines.append(words[0])
    for line in lines:  # it grows with what `bash -c` gets
        line = FOUND_ASSISTANT.sub(r"\1", line)
        try:
            commands = [command for chain in read_chains(line, False) for command in chain]
        except ValueError:
            commands = [line.split()]
        for words in map(bare_command, commands):
            name = program(words[0]) if words else ""
            if name in POSIX_SHELLS or name in POWERSHELLS:
                lines += [b for a, b in zip(words, words[1:]) if re.fullmatch(r"-\w*c|-c\w*", a, re.I)]
            elif problem := assistant_problem(name, words):
                return problem
    return None


def targets_of(target, value):
    """Each name that `target = value` gives something: (its node, what it gets, whether that is for certain)."""
    import ast
    if isinstance(target, (ast.Tuple, ast.List)):  # `a, b = 'x', 'y'`: item by item where both are written out
        paired = isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts) and \
            not any(isinstance(x, ast.Starred) for x in (*target.elts, *value.elts))
        for inner, given in zip(target.elts, value.elts if paired else [value] * len(target.elts)):
            yield from targets_of(inner, given)
    elif isinstance(target, (ast.Starred, ast.Subscript)):  # `d[k] = v` puts `v` in `d`
        yield from targets_of(target.value, value)
        if isinstance(target, ast.Subscript):  # it may also say something of the names in `k`
            yield from ((x, value, False) for x in ast.walk(target.slice) if isinstance(x, (ast.Name, ast.Attribute)))
    elif isinstance(target, (ast.Name, ast.Attribute)):
        yield target, value, True
        if isinstance(target, ast.Attribute):
            yield from ((x, value, False) for x in ast.walk(target.value) if isinstance(x, (ast.Name, ast.Attribute)))


def names_in(tree):
    """What a python file gives its names and what it calls, the one reading that python_starts and test_problem share.
    Returns (values, calls, own, changed). `values`: {(the functions around a name, name): [(what it gets, the functions
    around that, the whole value when it got one item of it, whether that is for certain)]}, also from loops and from what
    a call passes to a function of the file. `calls`: (call, the functions around it). `own`: the functions and classes the
    file defines. `changed`: the places that `+=`, `append`, `d[k] = …` or the like add to."""
    import ast
    values, functions, own, calls, changed = {}, {}, set(), [], set()
    todo = [(tree, ())]  # each node with the functions around it: a name of one function is no name of another
    for node, scope in todo:  # it grows on the way
        given, adds = [], False  # (target, what it gets, the whole of it)
        if isinstance(node, ast.Assign):
            given = [(target, node.value, node.value) for target in node.targets]
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr, ast.AugAssign)):
            given, adds = [(node.target, node.value, node.value)] if node.value else [], isinstance(node, ast.AugAssign)
        elif isinstance(node, (ast.For, ast.comprehension)):  # the name stands for one item: `node.iter[…]`
            item = ast.Subscript(value=node.iter, slice=ast.Constant(value=0), ctx=ast.Load())
            given = [(node.target, ast.copy_location(item, node.iter), node.iter)]
        elif isinstance(node, ast.Call):
            calls.append((node, scope))
            if getattr(node.func, "attr", "") in ("append", "extend", "insert") and node.args:
                given, adds = [(node.func.value, node.args[-1], node.args[-1])], True
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            own.add(node.name)
            if not isinstance(node, ast.ClassDef):
                functions[node.name] = (node, (*scope, node))
        for target, value, whole in given:
            for name_node, item_value, sure in targets_of(target, value):
                name = name_node.id if isinstance(name_node, ast.Name) else name_node.attr
                place = (scope if isinstance(name_node, ast.Name) else (), name)
                values.setdefault(place, []).append((item_value, scope, whole, sure))
                if adds or isinstance(target, ast.Subscript):
                    changed.add(place)
        inner = (*scope, node) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) else scope
        todo += [(child, inner) for child in ast.iter_child_nodes(node)]
    for call, scope in calls:
        if found := functions.get(getattr(call.func, "id", None) or getattr(call.func, "attr", None)):
            function, inside_it = found
            names = [a.arg for a in (*function.args.posonlyargs, *function.args.args) if a.arg not in ("self", "cls")]
            for name, value in [*zip(names, call.args), *((k.arg, k.value) for k in call.keywords if k.arg)]:
                values.setdefault((inside_it, name), []).append((value, scope, value, True))
    return values, calls, own, changed


def python_starts(tree, lines, old):
    """The commands that a python script starts on a line of its own, each as a list of words. A name stands for what the file
    gives it, also a parameter for what a call in the file passes. What is only known when it runs reads as `x`."""
    import ast
    collected, calls, _, changed = names_in(tree)
    values = {place: sure for place, found in collected.items() if (sure := [(value, there) for value, there, _, sure in found if sure])}

    read, looked_up = [], [0]  # the expressions that the command of one call was read from, and the names among them

    def bare(ways):
        """The assistant alone for each word list that starts one: no word after it makes it free."""
        return [[found[1].lower()] for way in ways if (found := STARTS_ASSISTANT.search(" ".join(way)))]

    def some(ways):
        """The word lists without doubles: each one that names an assistant, and at most 16 others. More than 64 that name
        one read as that assistant alone: none drops out unjudged."""
        naming, other = {}, {}
        for way in ways:
            low = " ".join(way).lower()
            found = next((name for name in ASSISTANTS if name in low), None)
            (naming if found else other)[tuple(way)] = found
        if len(naming) > 64:
            return [[next(iter(naming.values()))]]
        return [list(way) for way in (*naming, *list(other)[:16])] or [["x"]]

    def of_name(node, scope, seen, read_as):
        """What the values of the name `node` stand for, each read by `read_as`, or None when the file gives it none."""
        name = getattr(node, "id", None) or getattr(node, "attr", None)
        place = next((p for k in range(len(scope), -1, -1) if (p := (scope[:k], name)) in values), None) if name else None
        if not place or place in seen:
            return None
        looked_up[0] += 1
        if looked_up[0] > 500:  # names that stand for each other many times over: not to be read, so not allowed
            return [[ASSISTANTS[0]]]
        ways = some(way for value, there in values[place] for way in read_as(value, there, seen | {place}))
        return some([*ways, *bare(ways)]) if place in changed else ways  # what it holds after a change is not known

    def one_of(node, scope, seen):
        """The word lists that one item of `node` can stand for."""
        if isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
            items = [x for x in (*node.keys, *node.values) if x] if isinstance(node, ast.Dict) else node.elts
            return some(way for x in items for way in words(x, scope, seen))
        return of_name(node, scope, seen, one_of) or words(node, scope, seen)

    def together(items):
        """Each way to join one word list of each item, of at most 64 words. An assistant in what is cut off stays."""
        result, cut = [[]], []
        for ways in items:
            joined = [head + tail for head in result for tail in ways]
            cut += bare(way[64:] for way in joined if len(way) > 64)
            result = some(way[:64] for way in joined)
        return some([*result, *cut]) if cut else result

    def short(texts):
        """Each text as one word of at most 4000 letters. An assistant in what is cut off stays."""
        return some([*([text[:4000]] for text in texts), *bare([text] for text in texts if len(text) > 4000)])

    def words(node, scope, seen):
        """The word lists that `node` can stand for."""
        read.append(node)
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
            return [[node.value if isinstance(node.value, str) else node.value.decode("utf-8", "replace")]]
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):  # what it runs over, and what it makes
            made = (*(g.iter for g in node.generators), node.elt)
            return some(way for x in made for way in words(x, scope, seen))
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return together(words(x, scope, seen) for x in node.elts)
        if isinstance(node, ast.Dict):
            return one_of(node, scope, seen)
        if isinstance(node, ast.Subscript):
            return one_of(node.value, scope, seen)
        if isinstance(node, ast.BinOp):
            if isinstance(node.op, ast.Add):
                return together(words(x, scope, seen) for x in (node.left, node.right))
            if isinstance(node.op, ast.Div):  # a path
                return words(node.right, scope, seen)
            return some(way for x in (node.left, node.right) for way in words(x, scope, seen))  # `"… %s" % x`, `1 * […]`
        if isinstance(node, (ast.Starred, ast.NamedExpr, ast.Await, ast.FormattedValue)):
            return words(node.value, scope, seen)
        if isinstance(node, ast.JoinedStr):
            return short(["".join(" ".join(words(x, scope, seen)[0]) for x in node.values)])
        if isinstance(node, (ast.IfExp, ast.BoolOp)):
            either = [node.body, node.orelse] if isinstance(node, ast.IfExp) else node.values
            return some(way for x in either for way in words(x, scope, seen))
        if ways := of_name(node, scope, seen, words):
            return ways
        if isinstance(node, ast.Call):
            of = node.func.value if isinstance(node.func, ast.Attribute) else None
            if getattr(node.func, "attr", "") == "join" and len(node.args) == 1 and isinstance(of, (ast.Constant, ast.Name)):
                separators = [" ".join(way) for way in words(of, scope, seen)]
                return short([sep.join(way) for sep in separators for way in words(node.args[0], scope, seen)])
            # `shutil.which("claude")`, `os.environ.get("X", "claude")`, `"claude {}".format(x)`, `cmd.replace(…)`, `d.keys()`
            made = getattr(node.func, "attr", "") in ("format", "format_map", "replace", "removeprefix", "removesuffix")
            inside = [*node.args, *([of] if of and (made or isinstance(of, ast.Constant) or not node.args) else [])]
            ways = [way for x in inside for way in words(x, scope, seen)]
            # what a text method makes of its text is not known: no word after the name makes it free
            return some([*ways, *(bare(words(of, scope, seen)) if made and of else [])])
        return [["x"]]

    starts = []
    for call, scope in calls:
        name = getattr(call.func, "id", None) or getattr(call.func, "attr", "")
        if not re.fullmatch(PROGRAM_STARTS, name):
            continue
        args = call.args
        if args and str(getattr(args[0], "attr", "")).startswith("P_"):  # the mode of `os.spawnv`
            args = args[1:]
        if not re.search("exec|spawn", name):  # these take the command word by word
            args = args[:1]
        named = [(k.arg, k.value) for k in call.keywords]
        for arg, value in named:  # it grows on the way: `**{"args": […]}`
            if arg is None and isinstance(value, ast.Dict):
                named += [(getattr(key, "value", None), v) for key, v in zip(value.keys, value.values)]
        read.clear()
        looked_up[0] = 0
        found = together(words(a, scope, frozenset()) for a in args) if args else []
        found += [way for arg, value in named if arg == "args" for way in words(value, scope, frozenset())]
        if any(line not in old for node in (call, *read) for line in lines[node.lineno - 1:node.end_lineno]):
            starts += found
    return starts


def written_starts(text):
    """The commands that a node script names, each as a list of words, read by their form."""
    names, starts = dict(re.findall(SCRIPT_NAMED, text)), []
    for items in re.findall(SCRIPT_COMMAND, text):
        words = []
        for token in re.findall(WORD, items):
            token = names.get(token, token)
            string = re.fullmatch(rf"(?:[\w.]+\(\s*)?({TEXT})\s*\)?", token)
            words.append(string[1].lstrip("rRbBfFuU")[1:-1].replace('\\"', '"').replace("\\'", "'") if string else "x")
        starts.append(words)
    return starts


def assistant_name(word):
    """The assistant that `word` names as a program or a package, or None: `@anthropic-ai/claude-code@latest` is claude."""
    if CLAUDE_FILE.search(word.replace("\\", "/")):
        return "claude"
    name = re.sub(r"\.(?:cmd|ps1)$", "", program(word))
    return ASSISTANT_NAMES.get(re.split(r"(?<=.)[@=\[<>~]", name)[0])


def text_assistant(text):
    """The assistant that a text starts as a command line, also behind a joined option (`-cclaude -p x`), or None."""
    found = STARTS_ASSISTANT.search(re.sub(r"^-[a-zA-Z0]*?[cSxX]", "", text))
    return ASSISTANT_NAMES[found[1].lower()] if found else None


def module_assistant(words):
    """`python -m vibe…` as the command `vibe` with the words after the module, or None."""
    if PYTHONS.fullmatch(program(words[0])):
        k, module = python_module(program(words[0]), words[1:])
        if module is not None and module.split(".")[0].lower() == "vibe":
            return ["vibe", *words[k + 2:]]
    return None


def starts_copilot(args):
    """Whether `gh {args}` puts GitHub's Copilot to work: its agent runs on GitHub, without this guard."""
    group, sub, rest = gh_parts(args)
    if group == "copilot" or (group, sub) == ("agent-task", "create"):
        return True
    if group == "api":
        return any(re.search(r"assignees?(?:\[\])?=@?copilot", a, re.I) for a in rest)
    if group != "issue" or sub not in ("create", "new", "edit"):
        return False
    for i, a in enumerate(rest):
        joined_to = re.fullmatch(r"(?:--(?:add-)?assignee=|-a=?)(.+)", a)
        value = joined_to[1] if joined_to else a if i and rest[i - 1] in ("--assignee", "--add-assignee", "-a") else ""
        if any(x.strip().lstrip("@").lower().startswith("copilot") for x in value.split(",")):
            return True
    return False


def behind_launcher(launcher, args):
    """The assistants that the words after a launcher start: each as its name and then the words it gets."""
    if launcher in PACKAGE_RUNNERS and not RUNS & set(args):
        at = next((i for i, a in enumerate(args) if not a.startswith("-")), None)
        if launcher in ("pnpm", "yarn", "bun") and at is not None and (found := assistant_name(args[at])):  # `yarn claude`
            yield [found, *args[at + 1:]]
        return
    if launcher in ("fd", "fdfind"):  # only what follows `-x`: `fd claude` searches for a name
        args = args[next((i for i, a in enumerate(args) if re.match(r"-[a-wyzA-WYZ0-9]*[xX]|--exec", a)), len(args)):]
    packages = launcher in PACKAGE_RUNNERS or launcher in ("npx", "bunx", "pnpx", "uvx")
    for i, word in enumerate(args):
        option, _, value = word.partition("=") if word.startswith("--") else ("", "", word)
        if packages and (option in PACKAGE_OPTIONS or i and args[i - 1] in PACKAGE_OPTIONS):
            continue
        before = args[i - 1] if i else ""  # `uv run -m vibe.cli`, `-mvibe`: uv takes the module itself
        module = re.sub(r"^(?:-[A-Za-z]*?m|--module=)", "", word) if word.startswith("-") else \
            word if UV_MODULE_FLAG.fullmatch(before) or before == "--module" else ""
        if launcher == "uv" and module.split(".")[0] == "vibe":
            yield ["vibe", *args[i + 1:]]
        elif re.search(r"\s", value):  # a command line as one text: `watch 'claude -p x'`
            if found := text_assistant(value):
                yield [found]
        elif found := assistant_name(value):
            yield [found, *args[i + 1:]]
        elif command := module_assistant(args[i:]):
            yield command


def assistant_starts(name, words):
    """Each assistant that the command `words`, which starts the program `name`, runs: its name and then the words it gets."""
    name = re.sub(r"\.(?:cmd|ps1)$", "", name)
    if found := assistant_name(words[0]):
        yield [found, *words[1:]]
    elif name in LAUNCHERS:
        yield from behind_launcher(name, words[1:])
    elif command := module_assistant(words):
        yield command
    elif name == "gh" and starts_copilot(words[1:]):
        yield ["copilot"]
    elif SCRIPT_LANGUAGES.fullmatch(name) and (k := script_at(words)) and CLAUDE_FILE.search(words[k].replace("\\", "/")):
        yield ["claude", *words[k + 1:]]


def assistant_problem(name, words):
    """Why the command `words`, which starts the program `name`, may not run, or None: it is another assistant, or starts
    one behind a launcher."""
    for found, *args in assistant_starts(name, words) if words else ():
        # `claude auth --help` only shows its help; after another option the word may be the value of that one
        first_option = next((w for w in args if w.startswith("-") or filled(w)), None)
        if not (set(args[:1]) & ASSISTANT_READS or first_option in ("--help", "-h")):
            live = (". For a proof that needs a live Vibe, a build or change runs `autopilot.py vibe-check` (docs/autopilot.md → "
                    "Vibe checks)") if found == "vibe" else ""
            return f"{found}: another {found} started from here runs without this guard. Use a subagent{live}"
    return None


# What starts a program or sends a request, as the name of a call in python
TEST_STARTS = PROGRAM_STARTS + r"|urlopen|Request|request|post|put|patch"


def test_problem(text, old=()):
    """Why a test file may not run by its name, or None. A test of a guard holds guarded commands as text and starts programs
    too, so only a text that a call in the file starts counts, also through a name that the file gives a value. `old`: the lines
    that the chat did not write."""
    import ast
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):  # python cannot run it either
        return script_problem(text)
    lines = text.splitlines()
    collected, calls, own, _ = names_in(tree)
    # the whole value, also for a name that got one item of it: that reads more, never less
    values = {place: [(whole, there) for _, there, whole, _ in found] for place, found in collected.items()}
    calls = [(node, scope) for node, scope in calls if any(line not in old for line in lines[node.lineno - 1:node.end_lineno])]

    def said(nodes, scope):
        """The source of these expressions, and of what the names in them stand for."""
        found, seen = [(node, scope) for node in nodes], set()
        for node, scope in found:  # it grows on the way
            for x in ast.walk(node):
                name = getattr(x, "id", None) or getattr(x, "attr", None)
                place = next((s for k in range(len(scope), -1, -1) if (s := (scope[:k], name)) in values), None) if name else None
                if place and place not in seen:
                    seen.add(place)
                    found += values[place]
        return " ".join(ast.unparse(node) for node, _ in found)

    for call, scope in calls:
        name = getattr(call.func, "id", None) or getattr(call.func, "attr", "")
        if name in own:
            continue
        if re.fullmatch(TEST_STARTS, name):
            what = said([*call.args, *(k.value for k in call.keywords if k.arg in ("args", None))], scope)  # None: `**{…}`
            if re.search(r"(?<![.\w])(?:bash|sh|zsh|dash|powershell|pwsh)\b(?!.*\.(?:sh|ps1|py)\b)", what):  # it reads commands from its input
                what += " " + said([k.value for k in call.keywords if k.arg == "input"], scope)
            if (held := guarded(what)) and (held.lower().startswith(("git", "gh", "api")) or "HOME" not in text):
                return (f"a test file that starts `{held[:60]}`: run that command as one of its own, so the guard can read it. A test may "
                        "hold the words, but not start them")
        elif turns_off(ast.unparse(call)) and re.search(r"(?:~|\b[A-Za-z]:)[\\/][^'\"]*\.rs-autopilot", said(call.args, scope)):
            return GUARD_OFF.format(what="a test file that changes the guard's own files")
        elif re.fullmatch(r"cmd_(?:merge|revert|unhold|drop)", name) and "HOME" not in text:
            return "a test file that runs a command of autopilot.py on the real `RS_AUTOPILOT_HOME`: only my /rs:autopilot chat runs those"
    return None


def note_writes(part, given, shell):
    """Notes the text of each file a command writes, for a script that is written and run by the same command."""
    for target in write_targets(part):
        if full := full_path(target, part.here):
            text = given[-1] if given and part.name in ("cat", "tee") else joined(part.words[1:]) if part.name == "echo" else None
            before = shell.written.get(full, "")  # a file written twice: read both, as one may be added to the other
            shell.written[full] = None if text is None or before is None or not given and filled(text) else f"{before}\n{text}"
    if part.name in WRITES_ITS_ARGUMENTS:
        shell.written |= dict.fromkeys(filter(None, (full_path(w, part.here) for w in part.words[1:] if not filled(w))))


def inside(path, folder, cwd=None):
    """Whether `path` is `folder` itself or lies in it, as text: `cp a {folder}` writes into it too. The same file can have
    another name, so a check of a path from a command or a tool asks `may_be_in` or `surely_in`."""
    full = os.path.normcase(os.path.abspath(os.path.join(cwd or os.getcwd(), path)))
    return (full + os.sep).startswith(os.path.normcase(os.path.abspath(folder)) + os.sep)


def drive_path(path):
    """A Windows path without what may stand before its drive: `\\\\?\\C:\\x` and `\\\\localhost\\C$\\x` are `C:\\x`. A drive share of
    another PC reads as one of this PC: that can only block more."""
    # `?.*`: off_problem makes a `?` a `*`
    path = re.sub(r"^[\\/]{2}[?.*][\\/](?:UNC([\\/])|(?=[A-Za-z]:))", r"\1\1", path, flags=re.I)
    return re.sub(r"^[\\/]{2}[^\\/]+[\\/]([A-Za-z])\$(?:[\\/]|$)", r"\1:/", path)


@functools.lru_cache(maxsize=None)  # the guarded folders are asked for again and again
def real_path(path):
    """Where the full `path` really is: without the links and the short Windows names (`AUTOPI~1`) in it. What does not exist yet
    keeps its name, in the real folder around it. None when the system cannot tell."""
    try:
        if os.name != "nt":
            return os.path.realpath(path)
        path = drive_path(path)
        if re.match(r"[\\/]{2}[?.*][\\/][^\\/]+[\\/]", path):  # a disk under another name: `\\?\Volume{…}\x`
            return None
        if re.match(r"[\\/]{2}", path):  # another PC, which may take seconds to answer, or a device such as `nul`
            return os.path.normcase(os.path.abspath(path))
        # Git Bash goes up from the folder that a link leads to, but realpath takes a `..` out of the text first
        start, *rest = re.split(r"[\\/]\.\.(?=[\\/]|$)", path)
        real = os.path.realpath(start + os.sep)
        for part in rest:
            real = os.path.realpath(os.path.dirname(real) + part)
        return os.path.normcase(drive_path(real))
    except (OSError, ValueError):
        return None


def real_folder(folder):
    return real_path(os.path.abspath(folder)) or folder


def real_paths(path):
    """The places on disk that `path` may stand for: two when a `..` in it comes after a link, as one program takes it out of the
    text and another goes up from the real folder."""
    return {real_path(p) for p in ((os.path.abspath(path), path) if ".." in path else (os.path.abspath(path),))}


def may_be_in(path, folders):
    """Whether `path` lies in one of these guarded folders, by its name or by where it really is. Also when the system cannot
    tell where that is."""
    return any(inside(path, folder) for folder in folders) or \
        any(real is None or any(inside(real, real_folder(folder)) for folder in folders) for real in real_paths(path))


def surely_in(path, folders):
    """The same for folders in which more is allowed: by its name and by where it really is, so a link that leads out of them does
    not count."""
    return any(inside(path, folder) for folder in folders) and \
        all(real is not None and any(inside(real, real_folder(folder)) for folder in folders) for real in real_paths(path))


def whole_path(path, here):
    """full_path with each `..` still in it, as real_paths needs it."""
    written = os.path.expanduser(path)
    if os.name == "nt":  # Git Bash's `/c/x`: native_path would take a `..` out of it
        written = re.sub(r"^/([a-zA-Z])(?:/|$)", lambda m: f"{m[1].upper()}:/", written)
    return full_path(path, here) and os.path.join(here or os.getcwd(), native_path(written))


# --- git ------------------------------------------------------------------------------------------------------------

GIT_OPTIONS = re.compile(r"-C|-c|-p|-P|-h|-v|--(?:git-dir|work-tree|namespace)(?:=.*)?|--(?:no-pager|paginate|no-optional-locks|"
                         r"literal-pathspecs|no-replace-objects|bare|version|help|exec-path|html-path|no-lazy-fetch|no-advice)")
# git's own commands. Another name may be an alias, a program of its own or plumbing that pushes past the pre-push check
GIT_COMMANDS = set("""add am annotate apply archive bisect blame branch bundle cat-file check-attr check-ignore check-mailmap
    check-ref-format checkout checkout-index cherry cherry-pick clean clone commit commit-graph commit-tree config count-objects
    describe diff diff-files diff-index diff-tree difftool fast-export fast-import fetch fmt-merge-msg for-each-ref format-patch
    fsck gc grep hash-object help hook index-pack init interpret-trailers lfs log ls-files ls-remote ls-tree maintenance merge
    merge-base merge-file merge-tree mergetool mktag mktree mv name-rev notes pack-objects pack-refs patch-id prune pull push
    range-diff read-tree rebase reflog remote repack replace request-pull rerere reset restore rev-list rev-parse revert rm shortlog
    show show-branch show-index show-ref sparse-checkout stash status stripspace submodule switch symbolic-ref tag update-index
    update-ref var verify-commit verify-pack verify-tag version whatchanged worktree write-tree""".split())
GIT_CONFIG_GUARDED = re.compile(r"alias\.|core\.(?:hookspath|worktree)|include\.|includeif\.|push\.default(?![\w.])|"
                                r"remote\.[^=]*\.(?:push(?:url)?|mirror)(?![\w.])", re.I)
PUSH_ROUTE = re.compile(r"(?:push|remote|branch|include|includeif)(?:\.|$)", re.I)  # where a push goes
PUSH_URL = re.compile(r"://|^[^/\\]{2,}:")
PUSH_TO_URL = "git push to a URL: push to a remote by its name, such as `origin`"
GIT_PUSH_VALUE_OPTIONS = ("-o", "--push-option", "--receive-pack", "--exec", "--repo", "--recurse-submodules")
# git also takes a shortened option: `--mirr`, `--no-ver`
GIT_PUSH_FORCED = ("--force", "--force-with-lease", "--force-if-includes")
GIT_PUSH_WIDE = ("--all", "--mirror", "--branches")
GIT_PUSH_DELETES = ("--delete", "--prune")
PUSH_DELETE = "a delete of a branch on the remote: with a push after it, that is a forced push. Leave the branch, and say so"
CHANGES_FILES = {"checkout", "switch", "restore", "reset", "merge", "rebase", "cherry-pick", "revert", "apply", "am", "stash", "rm", "mv",
                 "clean", "checkout-index", "read-tree", "pull", "bisect", "submodule", "sparse-checkout"}
# Where `hooks/me-sync.py` takes main from: these stay as they are in RS.AI and its worktrees
MAIN_SOURCE = re.compile(r"(?:remote|url|branch\.(?:main|master))\.", re.I)
MAIN_REF = re.compile(r"(?:refs/)?(?:(?:remotes/)?origin/|heads/)?(?:main|master)")
OWN_CHECKOUT = ("{what} in {root}: that checkout holds this guard. To bring it up to date, run `python \"{root}/hooks/me-sync.py\" run`, "
                "which takes only what scripts/main_check.py passes. Work in a worktree of your own")


def git_run(folder, *args):
    import subprocess
    return subprocess.run(["git", "-C", folder, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=10)  # git prints UTF-8, also on Windows


def git_out(folder, *args):
    """git's output, or "" when git says no (not a repo, no such ref). A git that cannot run raises: the hook then
    blocks, as it does for any error of its own."""
    p = git_run(folder, *args)
    return p.stdout.strip() if p.returncode == 0 else ""


def protected_in(folder):
    """main, master, and the repo's default branch."""
    default = git_out(folder, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").removeprefix("origin/")
    return PROTECTED | ({default} if default else set())


def git_parts(args):
    """(git's own options as (option, value), the subcommand or None, its arguments)."""
    options, k = [], 0
    while k < len(args) and args[k].startswith("-"):
        value = args[k + 1] if args[k] in GIT_VALUE_OPTIONS and k + 1 < len(args) else None
        options.append((args[k], value))
        k += 1 if value is None else 2
    return options, (args[k] if k < len(args) else None), args[k + 1:]


def git_dir(options, here):
    """The folder a git command works in: its `-C` value, read from the command's folder, else that folder."""
    folder = here or os.getcwd()
    for option, value in options:
        if option == "-C":
            unknown, value = filled(value), native_path(os.path.expanduser(value))  # first `filled`: the path is no Word any more
            folder = UNKNOWN if unknown or (folder == UNKNOWN and not os.path.isabs(value)) else os.path.join(folder, value)
    return folder


def git_texts(args):
    """The texts that git itself runs as a command: `rebase -x`, `submodule foreach`, `bisect run`, and a setting such as
    `-c core.editor=…`."""
    options, sub, args = git_parts(args)
    texts = [Word.of(v.live.split("=", 1)[1]) for o, v in options if o == "-c" and "=" in v and re.search(r"\s", v)]
    if sub in ("rebase", "difftool"):
        texts += [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-x", "--exec", "--extcmd")]
        texts += [Word.of(a.live.split("=", 1)[1]) for a in args if a.startswith(("--exec=", "--extcmd="))]
    after = {"submodule": "foreach", "bisect": "run"}.get(sub)
    if after in args:
        texts.append(joined([a for a in args[args.index(after) + 1:] if a not in ("--recursive", "--quiet")]))
    return [t for t in texts if t.strip()]


def git_writes(args):
    """The files that git writes by an option: `diff --output=x`, `archive -o x`, `bundle create x`. git takes a shortened one too."""
    _, sub, args = git_parts(args)
    found = [a for a in args[1:] if not a.startswith("-")][:1] if sub == "bundle" and args[:1] == ["create"] else []
    pattern = r"--outp?u?t?(?:-directory)?(?:=(.*))?" + (r"|-o(.+)?" if sub in ("archive", "format-patch") else "")
    for i, a in enumerate(args):
        if m := re.fullmatch(pattern, a.live, re.S):
            value = next((g for g in m.groups() if g is not None), None)
            found += args[i + 1:i + 2] if value is None else [Word.of(value)]
    return found


def git_problem(part):
    args = part.at("git")
    if args is None and part.words and not part.known and git_parts(part.words[1:])[1] in ("push", "send-pack"):
        return NAMED_WHEN_RUN.format(name=part.words[0], what="the program, `git`")
    if args is None:
        return None
    options, sub, args = git_parts(args)
    if part.name != "git" and sub != "push":
        return None  # only named by a program the guard does not know
    write_out = lambda what: NAMED_WHEN_RUN.format(name="git", what=what)
    for option, value in options:
        if filled(option) or isinstance(value, Bare) and filled(value):
            return write_out("its options, with quotes around a folder that a variable holds: `git -C \"$W\" …`")
        if not GIT_OPTIONS.fullmatch(option):
            return f"git {option}: the guard does not know this option, and it may turn off its check on a push"
        if option == "-c" and (filled(value.split("=")[0]) or GIT_CONFIG_GUARDED.match(value)):
            return GUARD_OFF.format(what=f"git -c {value}")
    if sub is None:
        return None
    if filled(sub):
        return write_out("the git command, such as `push` or `status`")
    if sub not in GIT_COMMANDS:
        return f"git {sub}: the guard does not know this command (an alias?): write out the git command it stands for"
    folder = git_dir(options, part.here)
    if sub == "config":
        named = [a for a in args if GIT_CONFIG_GUARDED.match(a) or filled(a)]
        reads = len([a for a in args if not a.startswith("-")]) < 2 or {"get", "list", "--get", "--get-all", "--get-regexp"} & set(args)
        changes = {"--unset", "--unset-all", "unset", "edit", "--edit", "-e", "--remove-section", "--rename-section"} & set(args)
        if (named and not reads) or (changes and (named or not args[1:])):
            return GUARD_OFF.format(what="git config of an alias, `core.hooksPath`, an include or what a push sends where, "
                                         "or of a key that is filled in")
    return sub == "push" and push_problem(args, folder, write_out) or checkout_problem(options, sub, args, folder)


def checkout_problem(options, sub, args, folder):
    """A git command that could bring other files into the checkout that this guard runs from, such as a branch of the chat with
    a weaker guard, or a main that scripts/main_check.py did not pass. me-sync.py brings it up to date from main, so what
    stands for main there may not change either."""
    if sub in ("pull", "merge", "fetch") and any(value and MAIN_SOURCE.match(value) for _, value in options) \
            and (folder == UNKNOWN or shares_guard(folder)):
        return GUARD_OFF.format(what=f"git {sub} with a setting that changes what `origin/main` or `main` of {RS_ROOT} stands for")
    if sub in CHANGES_FILES:
        if sub == "stash" and args[:1] in (["list"], ["show"]):
            return None
        trees = [value for o, value in options if o == "--work-tree" and value is not None]
        trees += [Word.of(o.live.split("=", 1)[1]) for o in (*(o for o, _ in options), *args) if o.startswith(("--work-tree=", "--prefix="))]
        for place in (folder, *(git_dir([("-C", tree)], folder) for tree in trees)):
            if place == UNKNOWN:
                own = next(filter(may_be_own, args), None)
                return GUARD_OFF.format(what=f"git {sub}{f' of {own}' if own else ', which changes files,'} in {MAYBE_OWN}")
            if holds_guard(place):
                return OWN_CHECKOUT.format(what=f"git {sub}", root=RS_ROOT)
        return None
    words, here = [a for a in args if not a.startswith("-")], False  # here: it changes the branch of the checkout itself
    if sub == "config":
        moves = any(map(MAIN_SOURCE.match, words)) and (len(words) > 1 or "--unset" in args) and words[0] not in ("get", "list") \
            and not any(a.startswith("--get") for a in args)
    elif sub == "remote":
        moves = words[:1] in (["set-url"], ["rename"], ["remove"], ["rm"], ["set-branches"])
    elif sub in ("update-ref", "symbolic-ref"):
        sets = len(words) > 1 or "-d" in args
        moves = "--stdin" in args or sets and bool(MAIN_REF.fullmatch(words[0]))
        here = sets and words[0] == "HEAD"
    elif sub in ("fetch", "push"):
        ends = [a.split("=", 1)[-1].lstrip("+").split(":", 1) for a in args if ":" in a]
        moves = any(MAIN_REF.fullmatch(end) and (words[0], start.removeprefix("refs/heads/")) != ("origin", "main") for start, end in ends)
    elif sub == "branch":
        follows = any(re.match(r"-u|--set-up", a) for a in args)
        sets = follows or any(re.match(r"--unset-up|-\w*[fmMC]\w*$|--force|--move|--copy", a) for a in args)
        names = words[1:] if follows and not any(a.startswith("--set-up") and "=" in a for a in args) else words
        moves = sets and any(MAIN_REF.fullmatch(n) for n in names[:1] + names[1:2] * (not follows and "-f" not in args and "--force" not in args))
        here = sets and len(names) < 2 - follows
    else:  # both can put another commit in the place of the one that `origin/main` names
        moves = sub == "fast-import" or sub == "replace" and bool(words)
    if folder == UNKNOWN or not (moves or here):
        return None
    if here and holds_guard(folder) or moves and ("--global" in args or shares_guard(folder)):
        return GUARD_OFF.format(what=f"git {sub} that changes what `origin/main` or `main` of {RS_ROOT} stands for")
    return None


def top_of(folder):
    """The checkout that `folder` lies in, or None. Read from the disk: a git for each command would cost too much."""
    folder = os.path.realpath(folder)  # also through a junction
    while not os.path.exists(os.path.join(folder, ".git")):
        if folder == os.path.dirname(folder):
            return None
        folder = os.path.dirname(folder)
    return folder


def holds_guard(folder):
    """Whether git in `folder` writes in the checkout that holds this guard. A worktree in that checkout is one of its own."""
    top = top_of(folder)
    return any(top and inside(own, top) or inside(os.path.realpath(folder), own) for own in map(os.path.realpath, OWN_FOLDERS))


def shares_guard(folder):
    """Whether `folder` is that checkout or a worktree of it: these share their settings and what `origin/main` stands for."""
    common = lambda f: (out := git_out(f, "rev-parse", "--git-common-dir")) and os.path.normcase(os.path.realpath(os.path.join(f, out)))
    return os.path.isdir(folder) and bool(common(folder)) and common(folder) == common(RS_ROOT)


def push_problem(args, folder, write_out, only_main=False, switched=None):
    """Why this `git push` may not run, or None. `only_main`: for a Vibe chat (main_push_problem), where only a push that
    reaches main, master or the default branch stops, so a forced push or a delete of another branch passes. `switched`: the
    branch that the command moves to before the push, which the checkout does not have yet."""
    positional, k, tags, repo = [], 0, False, ""
    while k < len(args):
        a = args[k]
        if filled(a):
            return write_out("the remote and the branch, or push the current branch with `git push -u origin HEAD`")
        if a.startswith("--") and len(a) > 3:
            option = a.split("=")[0]
            tags = tags or "--tags".startswith(option)
            if "--repo".startswith(option) and len(option) > 4:  # `--repo=x` and `--repo x` name the repository too
                repo = a.split("=", 1)[1] if "=" in a else args[k + 1] if k + 1 < len(args) else ""
                if filled(repo):
                    return write_out("the remote of `--repo`")
            if any(o.startswith(option) for o in GIT_PUSH_WIDE):
                return f"git push {a}: it pushes main too; push your own branch by name"
            if not only_main:
                if any(o.startswith(option) for o in GIT_PUSH_FORCED):
                    return "git push --force: never force-push"
                if any(o.startswith(option) for o in GIT_PUSH_DELETES):
                    return PUSH_DELETE
                if "--no-verify".startswith(option) and len(option) > 5:
                    return GUARD_OFF.format(what="git push --no-verify")
                if PUSH_URL.search(repo):
                    return PUSH_TO_URL
        elif not only_main and re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", a):
            return "git push --force: never force-push"
        elif not only_main and re.fullmatch(r"-[a-zA-Z]*d[a-zA-Z]*", a):
            return PUSH_DELETE
        if a.startswith("-"):
            k += 2 if a in GIT_PUSH_VALUE_OPTIONS else 1
            continue
        positional.append(a)
        k += 1
    if not only_main and positional and PUSH_URL.search(positional[0]):
        return PUSH_TO_URL
    refspecs = positional[1:]  # the first word is the remote
    # Each asks git only when needed, and once
    protected = functools.cache(lambda: protected_in(folder))
    current = functools.cache(lambda: switched or git_out(folder, "symbolic-ref", "--short", "-q", "HEAD"))
    for r in refspecs:
        if not only_main and r.startswith("+") and len(r) > 1:
            return "a forced refspec (+...): never force-push"
        target = re.sub(r"^(?:refs/)?heads/", "", r.lstrip("+").split(":")[-1])
        if not target or "*" in target:
            return f"git push {r}: it pushes every branch, also main; push your own branch by name"
        if target in ("HEAD", "@"):
            continue
        if target in PROTECTED or folder != UNKNOWN and target in protected():
            return f"git push to {target}: main changes only through a PR that I merge"
        if not only_main and r.startswith(":"):
            return PUSH_DELETE
    if only_main and folder != UNKNOWN \
            and (problem := settings_to_main(positional or [repo], folder, switched, tags, protected, current)):
        return problem
    if only_main and tags and not refspecs:
        return None  # `git push --tags` sends no branch
    if not refspecs or any(r.lstrip("+").split(":")[-1] in ("HEAD", "@") for r in refspecs):
        if folder == UNKNOWN:
            return "a push that names no branch, in a folder the guard cannot read: push your own branch by name"
        branch = current()
        if branch and branch in protected():
            return (f"git push from {branch}, with no branch named, pushes to {branch}: main changes only through a PR "
                    f"that I merge. Push your own branch by name")
    return None


def git_settings(folder):
    """A function that returns the values git's settings in `folder` give a key, in order, and [] for one that is not set.
    One git reads them all."""
    found = {}
    for entry in git_out(folder, "config", "--list", "-z").split("\0"):
        key, _, value = entry.partition("\n")
        found.setdefault(key, []).append(value)

    def values(key):  # git lists the section and the name in lower case, the part between them as it is
        section, _, rest = key.partition(".")
        middle, dot, name = rest.rpartition(".")
        return found.get(f"{section.lower()}.{middle}{dot}{name.lower()}", [])
    return values


def settings_to_main(positional, folder, switched, tags, protected, current):
    """Why git's settings in `folder` send a push to main, or None. `positional`: its remote ("" when not named) and
    refspecs. Only a refspec without `:` leaves the target to the settings. `protected` and `current` give the branches
    that count as main and the branch that pushes."""
    refspecs = positional[1:]
    plain = [r.lstrip("+") for r in refspecs if ":" not in r]
    if refspecs and not plain:
        return None
    why = ("git's settings here (`push.default`, `remote.*.push`, `remote.*.mirror` or the branch's upstream) send this push "
           "to main: main changes only through a PR that I merge. Name both ends: `git push origin {your branch}:{your branch}`")
    values = git_settings(folder)
    setting = lambda key: (values(key) or [""])[-1].strip()  # the last one counts
    default, branch = setting("push.default"), current()
    keys = (f"branch.{branch}.pushRemote", "remote.pushDefault", f"branch.{branch}.remote")
    usual = next(filter(None, map(setting, keys)), "origin")  # where a bare push goes
    remote = positional[0] or usual
    mirror = f"remote.{remote}.mirror"
    if values(mirror) and git_out(folder, "config", "--type=bool", mirror) == "true":  # git says what counts as true
        return why
    if tags and not refspecs:
        return None  # it sends tags only
    routes = [line.lstrip("+") for line in "\n".join(values(f"remote.{remote}.push")).strip().splitlines()]
    # git uses a route for a named refspec only when its source is that local branch, never for `HEAD`
    names = {re.sub(r"^(?:refs/)?heads/", "", r) for r in plain if r not in ("HEAD", "@")}
    targets = [r.split(":")[-1] for r in routes] if not refspecs else \
        [target for name in names for route in routes if (target := routed(route, name))]
    if not refspecs:
        new = switched and not git_out(folder, "rev-parse", "--verify", "-q", f"refs/heads/{switched}")
        if default == "matching" or new and default in ("upstream", "tracking"):  # a new branch: its upstream is not known
            return why
        if remote == usual:  # `@{push}` is about that remote
            targets.append(git_out(folder, "rev-parse", "--abbrev-ref", f"{switched or ''}@{{push}}").partition("/")[2])
    elif default in ("upstream", "tracking"):
        targets += [setting(f"branch.{name}.merge") for name in names]
    ends = (re.sub(r"^(?:refs/)?heads/", "", target) for target in targets)
    return why if any(end == "*" or end in protected() for end in ends) else None


def routed(route, name):
    """Where a `remote.*.push` route (`source:target`) sends the local branch `name`, or None."""
    source, _, target = route.partition(":")
    full = f"refs/heads/{name}"
    head, star, tail = source.partition("*")
    if not star:
        return (target or source) if source in (name, f"heads/{name}", full) else None
    if len(full) < len(head) + len(tail) or not (full.startswith(head) and full.endswith(tail)):
        return None
    return (target or source).replace("*", full[len(head):len(full) - len(tail)])


def branch_after(args, folder, before):
    """The branch that the checkout is on after a `git checkout` or `switch` with these arguments, when the command says it,
    else `before`: also for a checkout of files. None: the one it is on now."""
    if "--" in args:
        return before
    for i, a in enumerate(args):
        if a in ("-b", "-B", "-c", "-C", "--orphan", "--create", "--force-create"):
            return args[i + 1] if i + 1 < len(args) else before
        if attached := re.fullmatch(r"(?:-[bBcC]|--(?:force-)?create=|--orphan=)(.+)", a):
            return attached[1]
    if "-" in args:
        return None
    names = [a for a in args if not a.startswith("-")]
    if len(names) != 1:
        return before
    name = names[0]
    if "--track" in args or "-t" in args:
        return name.partition("/")[2] or before
    name = name.removeprefix("origin/")
    if folder == UNKNOWN:
        return name if name in PROTECTED else before
    known = name in protected_in(folder) or any(git_out(folder, "rev-parse", "--verify", "-q", ref + name)
                                                for ref in ("refs/heads/", "refs/remotes/origin/"))
    return name if known else before


# --- GitHub ---------------------------------------------------------------------------------------------------------

GH_VALUE_OPTIONS = ("-R", "--repo")
# gh's own commands. Another name is an alias or an extension
GH_COMMANDS = set("""agent-task api attestation auth browse cache co codespace completion config gist gpg-key help issue label
    licenses org pr preview project release repo ruleset run search secret ssh-key status variable version workflow""".split())
GH_BLOCKED = {
    ("pr", "merge"): "I merge",
    ("pr", "revert"): "only my /rs:autopilot chat reverts a merge",
    ("pr", "review"): "the review is /rs:review in this chat; it never posts on GitHub",
    ("pr", "comment"): "I speak for myself on PRs; put it in the PR text or in result.json",
    ("pr", "close"): "I decide that",
    ("issue", "comment"): "it takes a PR number too, and I comment on and close PRs myself",
    ("issue", "close"): "it takes a PR number too, and I comment on and close PRs myself",
    ("auth", "token"): "with the token a command could do what this guard blocks",
    ("repo", "sync"): "it changes a branch on GitHub without a PR",
    ("agent-task", "create"): "it starts GitHub's Copilot, which runs without this guard. Use a subagent",
}
# The writes through `gh api` that pass: a PR's or issue's text, a new issue, labels and Actions runs
GH_API_WRITES = re.compile(r"/?repos/[^/]+/[^/]+/(?:pulls/\d+|issues(?:/\d+(?:/labels(?:/[^/]+)?)?)?|labels(?:/[^/]+)?|"
                           r"actions/(?:runs|jobs|workflows)/[\w./-]+)/?")
GITHUB_API = re.compile(r"\b(?:api|uploads)\.github\.com\b", re.I)
WEB_PROGRAMS = ("curl", "wget", "http", "https", "xh", "invoke-restmethod", "irm", "invoke-webrequest", "iwr")
WEB_WRITE = re.compile(r"(?:-X|--request|--method|-Method:?)=?['\"]?(?!GET\b|HEAD\b)\S*|-[a-zA-Z]*[dFT]|--data\S*|--form\S*|--json|"
                       r"--upload-file|--post-\S+|--body-\S+|-Body|-InFile|POST|PUT|PATCH|DELETE", re.I)
# curl's short flags may carry their value in the same word: `-d@{file}`, `-sXPATCH`. Case counts: `-f` and `-D` send nothing
CURL_WRITE = re.compile(r"-[a-zA-Z]*?(?:[dFT]|X(?!(?i:GET|HEAD)\b)).+", re.S)


def gh_parts(args):
    """(group, subcommand, its arguments): `pr`, `merge`, [...] for `gh -R o/r pr merge 1` and `gh pr -R o/r merge 1`."""
    found = []
    while args and len(found) < 2:
        if args[0].startswith("-"):
            args = args[2 if args[0] in GH_VALUE_OPTIONS else 1:]
        else:
            found, args = found + [args[0]], args[1:]
    return *(found + [None, None])[:2], args


def gh_problem(part):
    args = part.at("gh")
    guess = args is None and not (part.name in TEXT_ONLY and part.known)
    if guess:  # another name for gh, such as a copy or `"$GH"`: `pr merge` is gh's alone
        args = part.words[1:]
        if gh_parts(args)[:2] not in GH_BLOCKED and gh_parts(args)[0] != "pr":
            return None
        if part.known and gh_parts(args)[:2] not in GH_BLOCKED:
            return None
    if args is None:
        return None
    group, sub, rest = gh_parts(args)
    write_out = lambda what: NAMED_WHEN_RUN.format(name="gh", what=what)
    if group is None:
        return None
    if filled(group) or (sub and group != "api" and filled(sub)) or \
            any(filled(a) and a.live[:1] in "$`" for a in args[:args.index(group)] if not a.startswith("-") and isinstance(a, Bare)):
        return write_out("the gh command, such as `pr view`")
    if part.name != "gh" and not guess and (group, sub) not in GH_BLOCKED and group != "api":
        return None  # only named by a program the guard does not know
    if (group, sub) not in GH_BLOCKED and starts_copilot(args):
        return "copilot: another copilot started from here runs without this guard. Use a subagent"
    if group not in GH_COMMANDS:
        return f"gh {group}: the guard does not know this command (an alias or extension?): write out the gh command it stands for"
    if why := GH_BLOCKED.get((group, sub)):
        return f"gh {group} {sub}: {why}"
    if group == "co" or (group, sub) in (("pr", "checkout"), ("pr", "co")) or \
            (group, sub) == ("issue", "develop") and any(re.match(r"-\w*c|--checkout", a) for a in rest):
        return gh_checkout_problem(part.here or os.getcwd(), f"gh {group}" if group == "co" else f"gh {group} {sub}")
    if group == "auth" and any(re.fullmatch(r"-a*t[\w.-]*|--show-token(?:=.*)?", a) for a in rest):
        return f"gh auth {sub} --show-token: {GH_BLOCKED['auth', 'token']}"
    if group == "api":
        return api_problem(args[args.index(group) + 1:], write_out)
    if group != "pr" or sub not in ("create", "new", "edit"):
        return None
    for i, a in enumerate(rest):
        named = i and rest[i - 1][:1] == "-" and rest[i - 1] not in ("-d", "--draft", "-f", "--fill", "--web", "-w")  # `--title "$T"`
        if filled(a) and (isinstance(a, Bare) or a.live[:1] in "$`" and not named) and (sub != "edit" or i or isinstance(a, Bare)):
            return write_out("the PR and the options (the value of an option may be a variable in quotes)")
    if any(a.startswith(("--add-reviewer", "--remove-reviewer", "--reviewer")) or re.match(r"-[df]*r", a) and sub != "edit" for a in rest):
        return f"gh pr {sub} with a reviewer: asking someone for a review speaks for me on the PR"
    if sub != "edit" and (not any(a in ("--draft", "-d", "--draft=true") for a in rest) or "--draft=false" in rest):  # `new` is an alias
        return "gh pr create without --draft: open it as a draft, and publish it with `gh pr ready` once it is done"
    return None


def gh_checkout_problem(folder, what):
    """`checkout_problem` for a gh command that brings a branch into the folder it runs in."""
    if folder == UNKNOWN:
        return GUARD_OFF.format(what=f"{what}, which changes files, in {MAYBE_OWN}")
    return OWN_CHECKOUT.format(what=what, root=RS_ROOT) if holds_guard(folder) else None


def api_problem(args, write_out):
    """A write through `gh api`: only what GH_API_WRITES names, and no GraphQL mutation."""
    method, fields, endpoint, k = None, [], None, 0
    while k < len(args):
        a, value = args[k], args[k + 1] if k + 1 < len(args) else Word("")
        if filled(a) and (isinstance(a, Bare) or a.live[:1] in "$`"):
            return write_out("the method and the start of the path, and put quotes around a variable")
        if m := re.fullmatch(r"(?:-i?X|--method)=?(.*)", a, re.S):
            method = m[1] or value
            k += 0 if m[1] else 1
        elif m := re.fullmatch(r"(?:-[fF]|--field|--raw-field|--input)=?(.*)", a, re.S):
            fields.append(Word.of(a.live.split("=", 1)[1] if a.startswith("--") and "=" in a else a.live[2:]) if m[1] else value)
            if a.startswith("--input"):
                fields[-1] = "@" + fields[-1]
            k += 0 if m[1] else 1
        elif a in ("-H", "--header", "-q", "--jq", "-t", "--template", "--hostname", "--cache", "-p", "--preview"):
            k += 1
        elif not a.startswith("-") and endpoint is None:
            endpoint = a
        k += 1
    if endpoint == "graphql":
        query = " ".join(fields)
        if any(f.startswith("@") or re.match(r"query=(?:@|.*\$[\w(]*$)", f) or
               (f.startswith("query=") and re.search(r"\$|`", getattr(f, "live", f))) for f in fields):
            return write_out("the GraphQL query in the command, in single quotes")
        if "markPullRequestReadyForReview" in query:
            return "a GraphQL mutation that publishes a PR: publish with `gh pr ready`, which checks its screens"
        return "a GraphQL mutation: it can merge, review, comment or close, and I do that myself" if re.search(r"\bmutation\b", query) else None
    writes = (method.upper() not in ("GET", "HEAD")) if method else bool(fields)
    if not writes:
        return None
    if endpoint is None or filled(endpoint):
        return write_out("the path of a write through `gh api`")
    if any(f.startswith("@") for f in fields):
        return "a write through gh api with its data in a file or on its input: give each field with `-f`"
    path = endpoint.split("?")[0]
    if ".." in path.split("/") or not GH_API_WRITES.fullmatch(path):
        return f"a write through gh api to {endpoint}: only a PR's or issue's text, a new issue, labels and Actions runs may change that way"
    if any(re.match(r"state=", f) and f != "state=open" for f in fields):
        return "closing a PR or issue through gh api: I decide that"
    return None


def web_problem(part):
    """A write to GitHub's API past gh."""
    if part.name in WEB_PROGRAMS and any(GITHUB_API.search(w) for w in part.words) and \
            any(WEB_WRITE.fullmatch(w) or part.name == "curl" and CURL_WRITE.fullmatch(w) for w in part.words[1:]):
        return f"a write to GitHub's API with {part.name}: use `gh`, so the guard can read it"
    return None


_screens = None


def screens():
    """../screens.py, loaded only for a publish, so other commands get no slower."""
    global _screens
    if not _screens:
        _screens = beside("screens")
    return _screens


def beside(name):
    """The module `../{name}.py`."""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"autopilot_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def checks_problem(chat):
    """A PR stays a draft while a Vibe check of its feature has no good run (`autopilot.py vibe-check`)."""
    if not chat.home:
        return None
    key = os.path.basename(chat.item_dir)
    if not os.path.exists(os.path.join(chat.home, "vibe-checks", f"{key}.json")):
        return None
    why = beside("vibe_checks").refusal(chat.home, key)
    return f"gh pr ready: the PR stays a draft: {why}" if why else None


def pr_info(target, repo, cwd):
    """(base branch, head sha) of the PR that `gh pr ready` would publish, or raises RuntimeError."""
    import subprocess
    args = ["gh", "pr", "view", *([target] if target else []), *(["-R", repo] if repo else []),
            "--json", "baseRefName,headRefOid"]
    p = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip()[:200])
    data = json.loads(p.stdout)
    return data["baseRefName"], data["headRefOid"]


def ready_args(args):
    """(target, -R value) of the `gh pr ready` with these arguments that publishes, or None: another command, or `--undo`."""
    if gh_parts(args)[:2] != ("pr", "ready"):
        return None
    positional, repo, k = [], None, 0
    while k < len(args):
        x = args[k]
        if x in GH_VALUE_OPTIONS:
            repo = args[k + 1] if k + 1 < len(args) else None
            k += 1
        elif x.startswith("--repo=") or (x.startswith("-R") and len(x) > 2):
            repo = x.split("=", 1)[1] if x.startswith("--") else x[2:]
        elif x == "--undo" or (x.startswith("--undo=") and x.split("=", 1)[1].lower() != "false"):
            return None
        elif not x.startswith("-"):
            positional.append(x)
        k += 1
    return (positional[2] if len(positional) > 2 else None), repo


def ready_problem(part, chat):
    """Publishing needs a good run of each Vibe check, and for a PR that changes a screen the pictures and a verdict
    (rules/screens.md)."""
    args = part.at("gh")
    if args is None and part.words and not part.known:  # another name for gh, as in gh_problem
        args = part.words[1:]
    found = ready_args(args) if args else None
    if found is None:
        return None
    if any(filled(a) for a in args):
        return NAMED_WHEN_RUN.format(name="gh pr ready", what="the PR")
    if problem := checks_problem(chat):
        return problem
    try:
        with open(os.path.join(chat.item_dir, "item.json"), encoding="utf-8") as f:
            repo = json.load(f)["repo"]
    except (OSError, ValueError, KeyError):
        return "gh pr ready: the guard cannot read item.json, so it cannot check the screens"
    s = screens()
    readme = s.screens_readme(repo)
    if not readme or s.screen_setting(s.read(readme))[0]:
        return None
    if part.here == UNKNOWN:
        return "gh pr ready: the guard cannot tell in which folder it runs; give the folder as it is, without a variable"
    folder = part.here or repo
    import subprocess
    try:
        base, head = pr_info(*found, folder)
    except (RuntimeError, ValueError, KeyError, OSError, subprocess.SubprocessError) as e:
        return f"gh pr ready: the guard cannot read the PR, so it cannot check the screens ({e})"
    why = s.refusal(chat.item_dir, folder, base, head, readme)
    return f"gh pr ready: {why}" if why else None


# --- the autopilot, and what turns the guard off --------------------------------------------------------------------

AUTOPILOT_FILES = ("autopilot.py", "autopilot_body.py")  # the command, and the code it loads
AUTOPILOT_MERGES = ("merge", "revert", "unhold", "drop")
AUTOPILOT_FREE = ("review", "status", "prs", "others", "vibe-check", "--help", "-h")
STARTS_IN_AUTOPILOT = ("review", "vibe-check")  # of those, what a Vibe check may not run either: they start an agent
ASSISTANT_READS = {"--version", "-v", "agents", "doctor"}
GUARD_VARIABLES = re.compile(r"^(?:\$?env:|-)?\{?(?:GIT_CONFIG(?:_\w+)?|RS_STAGE_ITEM|RS_VIBE_\w*|BASH_ENV|GIT_EXEC_PATH|GIT_WORK_TREE)\b|"
                             r"^env:.*[*?$]", re.I)
# The variables that mark a stage's and a builder's run: without them a command would count as one of mine
MARK_VARIABLES = re.compile(r"^(?:\$?env:|-)?\{?(?:RS_STAGE_ITEM|RS_VIBE_\w*)\b", re.I)
SETS_VARIABLES = {"export", "unset", "declare", "typeset", "local", "readonly", "set", "setx", "remove-item", "ri", "rm", "del",
                  "clear-item", "cli", "set-item", "si", "new-item", "ni", "rename-item", "clear-variable"}
ALIASES = ("alias", "set-alias", "sal", "new-alias", "nal", "doskey", "hash", "enable")
REMOVERS = {"rm", "rmdir", "del", "erase", "rd", "ri", "unlink", "shred", "truncate", "touch", "ln", "mklink", "chmod", "chown", "icacls",
            "attrib", "dd", "install", "rsync", "mv", "move", "ren", "rename", "remove-item", "rename-item", "rni", "move-item",
            "mi", "clear-content", "clc", "new-item", "ni", "set-itemproperty", "tar", "unzip", "expand-archive", "robocopy", "xcopy"}
# Under my home folder: what every shell, git and gh read when they start
START_FILES = re.compile(r"\.(?:bash\w*|profile|zsh\w*|gitconfig|config/(?:git|gh)/.*|claude\.json)$|appdata/roaming/github cli/|"
                         r"documents/(?:windows)?powershell/", re.I)
SETTINGS_FILE = re.compile(r"(?:^|/)\.claude[^/]*/settings[^/]*\.json$", re.I)
ADD_FILE = "scripts/autopilot/add_file.py"
ADD_FILE_STAGES = ("build", "change")


class Chat:
    """The chat this guard runs for: its item folder, the autopilot's folder, its stage and the folder it runs in."""

    def __init__(self, item_dir, stage, cwd):
        self.item_dir, self.stage, self.folder = os.path.normpath(item_dir), stage, os.path.normpath(cwd or os.getcwd())
        items = os.path.dirname(self.item_dir)
        self.home = os.path.dirname(items) if os.path.basename(items) == "items" else None
        self.guarded = [*OWN_FOLDERS, *([self.home] if self.home else [])]
        self.shown_dir = item_dir.replace("\\", "/")


def guard_file(path, chat):
    """Whether the file `path` keeps the guard on, by its name or by where it really is. A path with `*?[` also stands for each
    file that it matches now, as one of those may lie behind a link."""
    matches = []
    # only with a few wildcard names: more of them walk the disk, and a guard that takes too long does not block
    if 0 < sum(bool(re.search(r"[*?\[]", name)) for name in re.split(r"[\\/]", path)) <= 2:
        import glob
        matches = glob.iglob(path)
    return keeps_guard(os.path.normcase(os.path.abspath(path)), chat, lambda folder: folder) or \
        any(real is None or keeps_guard(real, chat, real_folder) for real in real_paths(path)) or \
        any(real is None or keeps_guard(real, chat, real_folder) for match in matches for real in real_paths(match))


def keeps_guard(full, chat, at):
    """Whether `full` is the guard's code and hooks, the autopilot's files other than this chat's own folder, the `autopilot.on` and
    git hooks in that one, Claude's settings, or what a shell, git and gh read when they start. `at`: gives a folder as `full` is
    written: as text, or where it really is."""
    slashed = full.replace("\\", "/")
    if inside(full, at(chat.item_dir)):
        return os.path.basename(full).startswith("autopilot.o") or inside(full, at(os.path.join(chat.item_dir, "git-hooks")))
    import tempfile
    throwaway = re.search(r"/(?:[^/]+\.)?worktrees/", slashed) or inside(full, at(tempfile.gettempdir()))  # no chat reads its settings there
    user = os.path.normcase(at(os.path.expanduser("~"))).replace("\\", "/") + "/"
    return any(inside(full, at(p)) for p in chat.guarded) or bool(SETTINGS_FILE.search(slashed) and not throwaway) or \
        (slashed.startswith(user) and bool(START_FILES.match(slashed[len(user):])))


MAYBE_OWN = "a folder the guard cannot read (write that folder out in full, without a variable or `$( … )`)"


def may_be_own(name):
    """Whether `name`, in a folder that the guard cannot read, is a file or folder of the guard when that is one of RS.AI."""
    if os.path.isabs(name) or name.startswith("-") or not re.search(r"\w", name) or "*" in name and "/" not in name:
        return False
    import glob
    places = {RS_ROOT, os.path.dirname(OWN_FOLDERS[0]), *OWN_FOLDERS, *(os.path.join(OWN_FOLDERS[0], f) for f in ("hooks", "git-hooks"))}
    return any(may_be_in(p, OWN_FOLDERS) or any(may_be_in(own, (p,)) for own in OWN_FOLDERS)
               for place in places for p in glob.iglob(os.path.join(glob.escape(place), name)))


def takes_guard_away(pattern, chat):
    """Whether what a remover gets, a path that may hold `*` for what is filled in, is or holds a guarded folder or file, by its name
    or by where it really is."""
    places = (*chat.guarded, *(os.path.join(chat.item_dir, name) for name in ("autopilot.on", "git-hooks/pre-push")))
    return holds_one(os.path.normcase(os.path.abspath(pattern)), places) or \
        any(real is None or holds_one(real, map(real_folder, places)) for real in real_paths(pattern))


def holds_one(pattern, places):
    """Whether `pattern` matches one of these places or a folder around it."""
    import fnmatch
    for place in places:
        place = os.path.normcase(os.path.abspath(place))
        while place:
            if fnmatch.fnmatchcase(place, pattern):
                return True
            place = os.path.dirname(place) if os.path.dirname(place) != place else None
    return False


def set_names(part):
    """The words of a command that may name a variable it sets or takes out."""
    names = [re.sub(r"^(?:-[0v]*u|--u[\w-]*=)(?=\w)", "", w) for w in part.before]  # `env -uNAME`, `--unset=NAME`
    if part.name in SETS_VARIABLES or part.name in SETTERS or part.words[:1] and part.words[0].startswith("$"):
        names += part.words
    return names + [w[m.start() + 2:] for w in part.words if (m := re.search(r"\$\{\w+:?=", w))]  # `${name:=text}` sets it too


def marks_problem(part):
    """A Vibe builder or check may not change the variables that mark it."""
    if hit := next((w for w in set_names(part) if MARK_VARIABLES.match(w)), None):
        return GUARD_OFF.format(what=f"a change of {hit.split('=')[0]}")
    return None


def environment_problem(part):
    """What takes the pre-push check out of the environment (`chat_settings`), or runs a file at the start of a shell."""
    names = set_names(part)
    if part.name in ("unset", "export", "declare") and any(filled(w.split("=")[0]) for w in part.words[1:]):
        return NAMED_WHEN_RUN.format(name=part.name, what="the variable's name")
    if hit := next((w for w in names if GUARD_VARIABLES.match(w)), None):
        return GUARD_OFF.format(what=f"a change of {hit.split('=')[0]}")
    if any(re.match(r"GIT_\w+=", w) and guarded(w) for w in part.before):
        return GUARDED_TEXT.format(name="git")
    if part.name in ALIASES and part.words[1:] and (part.name != "hash" or "-p" in part.words):
        return CANNOT_READ.format(what=f"a command behind a name of `{part.name}`", how="write the command itself out")
    before = [program(w) for w in part.before]
    flags = part.before[before.index("env") + 1:] if "env" in before else []
    if any(re.fullmatch(r"-|-\w*i\w*|--ignore-env\w*|-S.*|--split-string.*", w) for w in flags) or \
            ("exec" in before and any(re.fullmatch(r"-\w*c\w*", w) for w in part.before)):
        return GUARD_OFF.format(what="a program started with an empty environment, or from a text (`env -i`, `env -S`)")
    return None


def off_problem(part, chat):
    """A command that takes away or changes a file that keeps the guard on (`guard_file`)."""
    targets = write_targets(part)
    if part.name in REMOVERS or part.name in WRITES_ITS_ARGUMENTS:
        targets += [w for w in part.words[1:] if not w.startswith("-")]
        targets += [w.split("=", 1)[1] for w in part.words[1:] if re.match(r"(?:--?)?\w+=", w)]
    removes = part.name in REMOVERS
    if part.name == "find" and any(w == "-delete" or program(w) in REMOVERS for w in part.words):
        removes = True
        targets += [w for i, w in enumerate(part.words[1:]) if w[:1] not in ("-", "(", "!") and not part.words[i].startswith("-")]
    for t in targets:
        live = getattr(t, "live", t)
        if re.match(r"\$[\w{(]", live) or re.match(r"\$\(\)", live):  # it can be any path: only the name tells
            if re.search(MARK_NAME + r"(?:n|ff)?\b", t, re.I):
                return GUARD_OFF.format(what=f"a change of {t}")
            continue
        pattern = Word.of(re.sub(r"\$\(\)|\$\{\w+[^}]*\}|\$\w+|\{[^{}]*\}|[*?]+", "*", live))
        full = whole_path(pattern, part.here)
        if full is None:
            if re.search(f"{MARK_NAME}|{HOME_NAME}", t, re.I):
                return GUARD_OFF.format(what=f"a change of {t}")
            if may_be_own(pattern):
                return GUARD_OFF.format(what=f"a change of {t} in {MAYBE_OWN}")
        elif guard_file(full, chat) or removes and takes_guard_away(full, chat):
            return GUARD_OFF.format(what=f"a change of {t}")
    return None


def autopilot_problem(part):
    """`autopilot.py merge` and `revert` merge a PR through a gh call this guard does not see, `unhold` clears what holds
    one, and `drop` lets go of the feature, which ends this guard."""
    words = part.words
    if not words or part.name in TEXT_ONLY and part.known:
        return None
    script = script_at(words)
    behind = scripts_behind(words)
    modules = {at for at, names, _ in run_modules(part) if {"autopilot", "autopilot_body"} & names}
    if any(program(w) == "uv" for w in words):  # uv takes `-m` among other flags (`-mq`), which run_modules does not read
        for w, command in zip(words, words[1:]):
            if command in AUTOPILOT_MERGES and re.fullmatch(r"(?:-\w*?m|--module=)?(?:[\w.]+\.)?autopilot(?:_body)?", w):
                return f"autopilot.py {command}: only my /rs:autopilot chat merges, reverts, drops or clears a hold, under its merge rule"
    for i, w in enumerate(words):
        if i not in modules and program(w) not in AUTOPILOT_FILES and \
                not (i == script and program(real_script(part, i)) in AUTOPILOT_FILES):
            continue
        command = next(iter(words[i + 1:]), None)
        if command in AUTOPILOT_MERGES:
            return f"autopilot.py {command}: only my /rs:autopilot chat merges, reverts, drops or clears a hold, under its merge rule"
        # behind a module, the word after `autopilot.py` may be another file or option of that module
        other = str(command).lower()  # behind another program it may be a list of files: `uv run ruff check a.py b.py`
        ran = script == i or i in modules and not (command == "-m" or other.endswith(".py")) or \
            i in behind and not (other.startswith("-") or other.endswith(".py"))
        if ran and command in STARTS_IN_AUTOPILOT and os.environ.get("RS_VIBE_CHECK"):
            return f"autopilot.py {command}: a Vibe check starts no other agent"
        if ran and command is not None and command not in AUTOPILOT_FREE and not own_home(part):
            yours = ", ".join(c for c in AUTOPILOT_FREE if not c.startswith("-"))
            return f"autopilot.py {command}: only my /rs:autopilot chat runs that; yours are {yours}"
    modules = {at for at, names, _ in run_modules(part) if "vibe_run" in names}
    for i, w in enumerate(words):
        ran = i in modules or i == script and program(real_script(part, i)) == "vibe_run.py"
        command = next(iter(words[i + 1:]), None)
        if (ran or program(w) == "vibe_run.py") and command is not None and (command == "run" or ran and filled(command)):
            return ("vibe_run.py run: it starts a Vibe that only the autopilot's loop may start. For a proof that needs a live "
                    "Vibe, a build or change runs `autopilot.py vibe-check`")
    if problem := assistant_problem(part.name, words):
        return problem
    if part.name in SCHEDULERS or (part.name in ("invoke-cimmethod", "wmic") and any(w.lower() == "create" for w in words)):
        # `-l` and `/query` only list; behind systemd-run they are options of the program that it starts
        if part.name in ("systemd-run", "batch") or not {"/query", "-l"} & {w.lower().replace("//", "/") for w in words}:
            return f"{part.name}: a program that the system starts later or outside this chat runs without this guard"
    return None


def script_at(words):
    """The place of the script file in `python -X utf8 {script} …`: past the flags of python itself. None for `-m` and `-c`, and
    0 for a script that is started by its own name."""
    if not SCRIPT_LANGUAGES.fullmatch(program(words[0])):
        return 0
    k = 1
    while k < len(words) and words[k].startswith("-"):
        if words[k] == "-m" or takes_text(program(words[0]), words[k]):
            return None
        k += 2 if words[k] in SCRIPT_VALUE_FLAGS else 1
    return k if k < len(words) else None


def scripts_behind(words):
    """The places of the script files that a python or `uv run` further on starts: `flock f python x.py`, `uv run x.py`."""
    found = {j + k for j in range(1, len(words)) if PYTHONS.fullmatch(program(words[j])) and (k := script_at(words[j:])) is not None}
    if program(words[0]) == "uv" and "run" in words:
        after = range(words.index("run") + 1, len(words))
        found |= set([i for i in after if words[i].lower().endswith(".py")][:1])
    return found


def real_script(part, i):
    """Where the script file at place `i` of the words really is, as a link or a short Windows name may give it another name. "" when
    it is not known, or for a program that is found on PATH."""
    if not i and not re.search(r"[\\/~]", part.words[0]):
        return ""
    full = whole_path(part.words[i], part.here)
    return (full and real_path(full) or "").replace("\\", "/")


def run_modules(part):
    """Each module that a python runs with `-m`, also behind a program that starts it (`uv run python -m x`), as (the place of
    its name among the words, the names it goes by, its file). The names: the last part of the module's name, and that of the
    file it really is (a link). The file as (by its name, real), or () when the guard does not find it. Behind a module that
    runs another one (MODULE_RUNNERS) also each module and `.py` file further on: the guard does not know which of its options
    take a value."""
    words = part.words
    if not words or part.name in TEXT_ONLY and part.known:
        return

    def found(at, path, name):
        full = whole_path(path, part.here)
        if not (full and os.path.isfile(full)):
            return at, {name}, ()
        files = (full_path(path, part.here), (real_path(full) or "").replace("\\", "/"))
        return at, {name, program(files[1]).removesuffix(".py")}, files

    def module(at, name):
        return found(at, name.replace(".", "/") + ".py", name.split(".")[-1].lower())

    # each word that may be the python: `uv run --python python3.12 python -m x`
    starts_at = [i for i, w in enumerate(words) if PYTHONS.fullmatch(program(w)) or program(w) == "coverage"]
    for start in starts_at:
        runner = program(words[start])
        if runner == "coverage":
            break
        k, name = python_module(runner, words[start + 1:])
        if name is not None:
            start += 1 + k
            yield module(start, name)
            runner = name.lower()
            break
    else:
        # `uv run -m x`: its `-m` takes no value, so the module may be any later word that is no option
        at = next((i for i, w in enumerate(words) if w == "--module" or UV_MODULE_FLAG.fullmatch(w)), None)
        if at is None or not any(program(w) == "uv" for w in words[:at]) or any(w.lower().endswith(".py") for w in words[:at]):
            return
        later = [i for i in range(at + 1, len(words)) if not words[i].startswith("-")]
        for i in later:
            yield module(i, words[i])
        start = next((i for i in later if words[i].lower() in MODULE_RUNNERS), None)
        if start is None:
            return
        runner = words[start].lower()
    if runner not in MODULE_RUNNERS:
        return
    if runner == "runpy" and start + 1 < len(words):
        yield module(start + 1, words[start + 1])
    for i in range(start + 1, len(words)):
        flag = MODULE_FLAG.fullmatch(words[i])
        if words[i] in ("-m", "--module") and i + 1 < len(words):
            yield module(i + 1, words[i + 1])
        elif flag and flag[1]:
            yield module(i, flag[1])
        elif words[i].lower().endswith(".py"):
            yield found(i, words[i], program(words[i]).removesuffix(".py"))


def own_home(part):
    """True for a run with a throwaway autopilot folder, as in a test of the autopilot itself."""
    home = next((w.split("=", 1)[1] for w in part.before if w.startswith("RS_AUTOPILOT_HOME=")), "")
    return bool(home) and not filled(home) and "autopilot" not in home.lower()


def add_file_problem(part, chat):
    """Only a build or change chat runs add_file.py, and only for its own item: the script takes the repo and the
    branches other items hold from the item folder it is given."""
    w = part.words
    module = next(((at, files) for at, names, files in run_modules(part) if "add_file" in names), None)
    if module:
        i, files = module
    else:
        i = script_at(w) if w else None
        if i is None or "add_file.py" not in (program(w[i]), program(real_script(part, i))):
            return None
        files = (full_path(w[i], part.here), real_script(part, i))
    # another repo's own add_file.py is none of this
    if files and files[0] and not any(p.replace("\\", "/").endswith("/" + ADD_FILE) for p in files):
        return None
    if chat.stage not in ADD_FILE_STAGES:
        return "add_file.py: only a build or change chat adds a file to a worktree"
    if i + 1 >= len(w) or full_path(w[i + 1], part.here) != os.path.normcase(chat.item_dir):
        return f"add_file.py: give this chat's own item folder, {chat.shown_dir}, written out in full"
    return None


def ask_problem(part, chat):
    """The ask stage researches only: no commit, push or PR."""
    git, gh = part.at("git"), part.at("gh")
    if (git and git_parts(git)[1] in ("commit", "push")) or (gh and gh_parts(gh)[:2] in (("pr", "create"), ("pr", "new"))):
        return ASK_ONLY_RESEARCHES.format(dir=chat.shown_dir)
    return None


# --- file writes past Write and Edit --------------------------------------------------------------------------------

PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
# The in-place flag, per program. Perl's -M takes a module name (`-MFile::Find`), so only -n, -l, -p, -a, -w may come before its i
IN_PLACE_FLAG = {"sed": r"-[A-Za-z]*i\S*|--i[a-z-]*(?:=.*)?", "perl": r"-[nlpaw0-9]*i\S*"}
# PowerShell cmdlets that write a file: the flags that name the target, else its place among the other arguments
PS_PATH = ("-path", "-literalpath", "-filepath")
PS_WRITERS = {"set-content": (PS_PATH, 0), "add-content": (PS_PATH, 0), "out-file": (PS_PATH, 0),
              "copy-item": (("-destination",), 1), "move-item": (("-destination",), 1)}
# The PowerShell flags of these cmdlets whose next word is their value, so that word is no target. Full names only:
# PowerShell also takes a shortened name (`-Dest`), which this check does not read.
PS_VALUE_FLAGS = ("-value", "-encoding", "-inputobject", "-width", "-filter", "-include", "-exclude", "-stream",
                  "-delimiter", "-credential", "-tosession", "-fromsession", "-erroraction", "-errorvariable",
                  "-warningaction", "-warningvariable", "-informationaction", "-informationvariable", "-outvariable",
                  "-outbuffer", "-pipelinevariable", "-progressaction")


def sed_command():
    """The pattern of one command of a sed script. `file`: what `w` writes to, `sfile`: the same as a flag of `s`. `runs`: the
    program that `e` starts. A text ends at its delimiter, which counts neither behind a backslash nor in brackets."""
    def until(end, brackets=r"\[\^?\]?[^\]\n]{0,255}\]|"):
        return rf"(?>\\.|{brackets}(?!{end})[^\\])*+{end}"

    first, second = (rf"(?:\d+(?:~\d+)?|\$|/{until('/')}[IM]*|\\(?P<q{n}>.){until(f'(?P=q{n})')}[IM]*)" for n in (1, 2))
    s, y = "(?P=s)", "(?P=y)"
    return re.compile(rf"[\s;{{}}]*(?:{first}(?:\s*,\s*[+~]?{second})?)?[\s!]*(?:"
                      rf"s(?P<s>.){until(s)}{until(s, '')}(?P<flags>[\dgpiIemM]*)(?:w[ \t]*(?P<sfile>[^\n]*))?|"
                      rf"y(?P<y>.){until(y, '')}{until(y, '')}|[wW][ \t]*(?P<file>[^\n]*)|e[ \t]*(?P<runs>[^\n]*)|"
                      r"[aicrR](?:\\.|[^\\\n])*|[:btTqQlL][^;\n}]*|#[^\n]*|[=dDgGhHnNpPxzF{}]|$)", re.S)


def sed_does(args):
    """(the files that a sed writes with `w`, the commands that it runs with `e`: None for one it puts together itself)."""
    scripts, others, k = [], [], 0
    while k < len(args):
        if m := re.fullmatch(r"(?:--e\w*(?:=(.*))?|-[nErsuzb]*e(.+)?)", args[k].live, re.S):
            text = m[1] if m[1] is not None else m[2]
            scripts += args[k + 1:k + 2] if text is None else [Word.of(text)]
            k += text is None
        elif re.fullmatch(r"--fi\w*|-[nErsuzb]*f|-l", args[k]):
            scripts += [Word.of("")] if args[k] != "-l" else []  # its script is in a file: the words are only files
            k += 1
        elif not args[k].startswith("-"):
            others.append(args[k])
        k += 1
    live = "\n".join(w.live for w in scripts or others[:1])
    text, at, files, runs = str(Word.of(live)), 0, [], []
    if not re.search(r"[wWe]", text):
        return files, runs
    one = sed_command()
    while at < len(text):
        m = one.match(text, at)
        if not m or m.end() == at:  # not a command that this reads: only what looks like a `w` with its file
            files += [Word.of(live[f.start(1):f.end(1)]) for f in re.compile(r"(?<![A-Za-z\\])[wW][ \t]+([^\n]+)").finditer(text, at)]
            break
        files += [Word.of(live[m.start(g):m.end(g)]) for g in ("file", "sfile") if m[g]]
        if m["runs"] is not None or "e" in (m["flags"] or ""):
            runs.append(Word.of(live[m.start("runs"):m.end("runs")]) if m["runs"] else None)
        at = m.end()
    return files, runs


def in_place_problem(part):
    """`sed -i` or `perl -i`, read from the words, so a quoted message or grep pattern that names them is no edit."""
    for name, flag in IN_PLACE_FLAG.items():
        args = part.words[1:] if part.name == name else part.at(name)
        if args and any(re.fullmatch(flag, x) for x in args):
            return SCRIPT_WRITE
    return None


def write_targets(part, pictures=False):
    """The files a `>` or `>>` redirect, or a `tee`, `cp`, `mv` or PowerShell write cmdlet writes to. A picture file (`.png`
    and the like) is left out unless `pictures`: Write cannot write one, such as a screenshot for the questions."""
    found, name, rest = list(part.writes), part.name, part.words[1:]
    if name in ("tee", "cp", "mv"):
        args, folder, k = [], None, 0  # `folder`: the value of `-t` or `--target-directory`, which names the target
        while k < len(rest):
            x = rest[k]
            long = name != "tee" and x.startswith("--target")  # cp and mv also take a shortened `--target`
            # `-t{folder}`, also behind flags without a value: `-at{folder}`
            attached = re.match(r"-[abdfHilLnPpRrsTuvxZ]*t(.+)", getattr(x, "live", x), re.S) if name != "tee" else None
            if long and "=" in x:
                folder = Word.of(x.live.split("=", 1)[1])
            elif long or (name != "tee" and re.fullmatch(r"-[a-zA-Z]*t", x)):
                folder = rest[k + 1] if k + 1 < len(rest) else None
                k += 1
            elif attached:
                folder = Word.of(attached[1])
            elif not x.startswith("-"):
                args.append(x)
            k += 1
        if name == "tee":
            found += args
        else:
            sources, target = (args, folder) if folder else (args[:-1], args[-1] if args else None)
            # A folder named by a flag counts also without sources: `xargs cp -t {folder}` gets them on its input
            if (sources or folder) and (pictures or not (sources and all(x.lower().endswith(PICTURES) for x in sources))):
                found.append(target if target != "$()" else sources[-1])  # `xargs cp a b.txt`: its input may be flags
    elif name in PS_WRITERS:
        flags, position = PS_WRITERS[name]
        named = [rest[i + 1] for i, x in enumerate(rest[:-1]) if x.lower() in flags]
        positional, is_value = [], False
        for x in rest:
            if not is_value and not x.startswith("-"):
                positional.append(x)
            is_value = not is_value and x.lower() in PS_VALUE_FLAGS + PS_PATH
        if position:  # a copy or move: the destination is the last word left; a lone one is the source, unless it is named
            positional = positional[-1:] if len(positional) > 1 or any(x.lower() in PS_PATH for x in rest) else []
        found += named or positional[:1]
    return [t for t in found if pictures or not t.lower().endswith(PICTURES)]


def shell_write_problem(part, chat):
    """A redirect, `tee`, `cp` or `mv` into the chat's own folder, RS.AI, their worktrees or the autopilot's folder. After a
    `cd` the guard cannot read, a relative target is let through: it cannot tell where it goes."""
    protected = [chat.home] if chat.home else []
    for folder in (chat.folder, RS_ROOT):
        protected += [folder, folder + ".worktrees",
                      os.path.join(os.path.dirname(folder), "( local )", "worktrees", os.path.basename(folder))]
    for target in write_targets(part):
        if filled(target) or target.lower() in ("/dev/null", "nul", "/dev/stdout", "/dev/stderr"):
            continue  # a variable it cannot read, or no file
        path = whole_path(target, part.here)
        if path and may_be_in(path, protected):
            hint = ADD_FILE_HINT.format(script=f"{RS_ROOT}/{ADD_FILE}".replace("\\", "/"), dir=chat.shown_dir)
            return SHELL_COPY + (hint if chat.stage in ADD_FILE_STAGES else "")
    return None


def loose_temp_problem(part, command):
    """A write straight into /tmp by an unattended run whose TMPDIR is a feature's temp folder (item_temp.ROOT): nothing
    empties /tmp after the feature, while that folder goes with it. Blunt, by the usual ways a chat leaves a file or
    folder: a redirect, `tee`, `cp`, `mv`, `mkdir` and `mktemp`. `mktemp` has many spellings of the folder it writes in,
    so only its plain forms pass: `MKTEMP_FLAGS`, a name without `/` or a template under TMPDIR, and no `command` that
    names TMPDIR other than to read it."""
    own = os.environ.get("TMPDIR", "")
    if os.path.dirname(own) != "/tmp/rs-ap":
        return None
    targets, rest = write_targets(part, pictures=True), part.words[1:]
    if part.name == "mkdir":  # `-m` takes a value
        targets += [w for k, w in enumerate(rest) if not w.startswith("-") and (not k or rest[k - 1] != "-m")]
    elif part.name == "mktemp":
        # `mktemp` writes in /tmp without TMPDIR: an empty environment, or TMPDIR set or unset, also as `'TMP''DIR'`
        if environment_problem(part) or re.search(r"(?<![$\w{])TMPDIR\b", re.sub(r"[\"'\\]", "", command)):
            return LOOSE_MKTEMP
        under_own = rf"(?:\$TMPDIR|\$\{{TMPDIR(?::-(?:[^{{}}]|\{{[^{{}}]*\}})*)?\}}|{re.escape(own)})/"
        in_temp = any(re.fullmatch(r"-[dqu]*t[dqut]*", w) for w in rest)
        for word in rest:
            live = getattr(word, "live", word)
            own_start = re.match(under_own, live)
            below = live[own_start.end():] if own_start else ""
            if re.fullmatch(r"-[dqut]+|--(?:directory|dry-run|quiet)", live) or \
                    own_start and not filled(below) and ".." not in below.split("/"):  # what is filled in may be `..`
                continue
            if live.startswith("-") or "/" in live or filled(word):
                return LOOSE_MKTEMP
            if not in_temp:  # without `-t` a name lies in the folder the command runs in
                targets.append(word)
    for target in targets:
        path = None if filled(target) else whole_path(target, part.here)
        if not path:
            continue
        path = re.sub("^/+", "/", os.path.normpath(path))  # `normpath` keeps a leading `//`, which is `/` on Linux
        loose = path.startswith("/tmp/") and not path.startswith(("/tmp/rs-ap/", "/tmp/claude-"))
        if loose or path == "/tmp" and part.name != "mkdir":  # `/tmp` as the target: a file or folder straight in it
            return LOOSE_TEMP.format(path=path, own=own)
    return None


# --- the checks -----------------------------------------------------------------------------------------------------

# A Bash command that only waits: `sleep 60`, `sleep 60; echo waited`, `sleep 1m && date`,
# `x=$(sleep 60)`. An `echo $(…)` checks something, so it passes
# A line break is only ever a separator here, never part of `[ \t\r]*`: a pattern where both could take it backtracks for
# minutes on a command of many blank lines.
SLEEP_ONLY = (r"\s*(?:(?:\w+=)?\$?\([ \t\r]*)?sleep[ \t\r]+\d+(?:\.\d+)?[smh]?[ \t\r]*(?:\)[ \t\r]*)?"
              r"(?:(?:;|&&|\n)[ \t\r]*(?:(?:echo|date)\b[^;&|\n$`]*)?)*")
# `git push origin "$(git branch --show-current)"` pushes the current branch, as HEAD does; both name the same folder
CURRENT_BRANCH = re.compile(r"""(\bgit((?: -C (?:"[^"]*"|[^\s"]+))?) push\b(?:(?! push\b)[^\n;&|"])*)(["']?)\$\(git\2 branch --show-current\)\3""")


def as_read(command, powershell):
    """The command as `parts` reads it: a backslash of PowerShell is part of a path (`C:\\Dev\\x`), no escape."""
    return CURRENT_BRANCH.sub(r"\1HEAD", command.replace("\\", "/") if powershell else command)


def works_in(part, folder):
    """The folder a part of a command works in, for a chat in `folder`: with `git -C` the one it names."""
    git = part.at("git")
    return (git_dir(git_parts(git)[0], part.here) if git else part.here) or folder


def keep_hooks(tool, ti, item_dir, folder):
    """After the autopilot let go: only the hooks (item_hooks.py). The git of the chat still looks for them in the item's folder, so
    those of a repo that a command works in must be there."""
    folders = {folder}
    try:
        if tool in ("Bash", "PowerShell"):
            powershell = tool == "PowerShell"
            folders |= {works_in(p, folder) for p in parts(as_read(str(ti.get("command") or ""), powershell), powershell, folder)}
    finally:
        ready(item_dir, folders)


def command_problem(command, powershell, chat):
    if powershell and re.search(r"::|\)\.", command) and turns_off(command):  # `[IO.File]::Delete(…)`
        return GUARD_OFF.format(what="a .NET call on the guard's own files or settings")
    folders = {chat.folder}  # where the command runs git
    for part in parts(as_read(command, powershell), powershell, chat.folder):
        folders.add(works_in(part, chat.folder))
        problem = part.problem or environment_problem(part) or git_problem(part) or gh_problem(part) or web_problem(part) or \
            autopilot_problem(part) or in_place_problem(part) or (ask_problem(part, chat) if chat.stage == "ask" else None) or \
            ready_problem(part, chat) or add_file_problem(part, chat) or shell_write_problem(part, chat) or \
            loose_temp_problem(part, command) or off_problem(part, chat)
        if problem:
            return problem
        if part.inline and re.search(SCRIPT_WRITES, part.inline):
            return SCRIPT_WRITE
    ready(chat.item_dir, folders)
    return None


def builder_problem(command, powershell=False, cwd=None, more_folders=False):
    """A Vibe builder run (vibe/pre-tool.py, `RS_VIBE_BUILDER`) may not push or call `gh`: only the loop does. Nor may it
    run the autopilot's commands (`autopilot_problem`), or a command the guard cannot read. Returns the reason, or None.
    `more_folders`: the adapter reads the command from another folder too, so a script that is not in `cwd` is judged
    there."""
    for part in parts(as_read(command, powershell), powershell, cwd):
        if more_folders and part.absent:
            continue
        git = part.at("git")
        if part.at("gh") is not None or (git and git_parts(git)[1] == "push"):
            return "this run may not push or call `gh`: the loop pushes the branch and opens the PR. Commit and go on."
        if problem := part.problem or marks_problem(part) or git_problem(part) or gh_problem(part) or web_problem(part) or \
                autopilot_problem(part) or loose_temp_problem(part, command):
            return problem
    return None


def changes_push_route(args):
    """Whether this `git config` may change where a push goes. Blunt: a command that names the `push`, `remote`, `branch` or
    `include` settings, and every edit of the file, unless it starts as a read."""
    where = ("--global", "--local", "--system", "--worktree", "--show-origin", "--show-scope", "--includes", "--null", "-z",
             "--bool", "--int", "--path")  # options that a read and a write share
    rest = [a for a in args if a not in where and not a.startswith(("--type=", "--default="))]
    if rest and (rest[0] in ("get", "list", "--get", "--get-all", "--get-regexp", "--list", "-l")
                 or len(rest) == 1 and "." in rest[0] and not rest[0].startswith("-")):
        return False
    return bool({"edit", "--edit", "-e"} & set(args)) or any(map(PUSH_ROUTE.match, args))


def main_push_problem(command, powershell=False, cwd=None, more_folders=False):
    """A Vibe chat (vibe/pre-tool.py, outside a builder run) may not push to main, master or the default branch. Returns why
    `command` would, or None. A push that it cannot read stops too. `cwd`: UNKNOWN for text typed into a running shell.
    `more_folders`: as for builder_problem. Not seen: a push by a python or node script file, or by another program."""
    switched, rerouted = {}, False  # checkout: the branch the command moved to; whether it changed where pushes go
    # Without `&&` between them, the push also runs after a move that failed. Blunt: any other separator before it counts
    unsure = bool(re.search(r"[;\n|]|(?<![&>])&(?![&>])", command.rsplit("push", 1)[0]))
    for part in parts(as_read(command, powershell), powershell, cwd):
        if more_folders and part.absent:
            continue
        if part.problem:  # only one that holds a push: this is a chat of mine, not an unattended one
            held = [command] if part.problem in (OPEN_QUOTE, TOO_DEEP, TOO_MANY_BRACKETS) else [part.inline or "", *part.words]
            if any(re.search(GIT_PUSH_TEXT, flat(text), re.I) for text in held):
                return part.problem
            continue
        args = part.at("git")
        if args is None:
            if part.words and not part.known and git_parts(part.words[1:])[1] in ("push", "send-pack"):
                return NAMED_WHEN_RUN.format(name=part.words[0], what="the program's name, such as `git` or `adb`")
            continue
        options, sub, args = git_parts(args)
        if sub is None:
            continue
        if filled(sub):
            return NAMED_WHEN_RUN.format(name="git", what="the git command, such as `push` or `status`")
        folder = git_dir(options, part.here)
        if any(o.startswith(("--git-dir", "--work-tree")) for o, _ in options) or \
                any(w.startswith(("GIT_DIR=", "GIT_WORK_TREE=")) for w in part.before):
            folder = UNKNOWN
        if folder != UNKNOWN and not os.path.isdir(folder):  # such as one that a `git clone` before the push makes
            folder = UNKNOWN
        if sub not in GIT_COMMANDS and sub != "send-pack" and part.name == "git":
            alias = next((v.split("=", 1)[1] for o, v in options if o == "-c" and v.startswith(f"alias.{sub}=")), None) \
                or git_out(folder, "config", f"alias.{sub}")
            if alias.startswith("!") and re.search(GIT_PUSH_TEXT, flat(alias), re.I):
                return f"the git alias `{sub}` runs a push the guard cannot read: write out the git command"
            if alias and not alias.startswith("!"):
                sub, args = alias.split()[0], [*map(Word.of, alias.split()[1:]), *args]
        if sub == "subtree" and "push" in args:
            sub, args = "push", args[-2:]
        checkout = folder if folder == UNKNOWN else top_of(folder) or folder  # the same one from each of its folders
        if sub in ("checkout", "switch"):
            switched[checkout] = branch_after(args, folder, switched.get(checkout))
        elif sub == "branch":
            names = [a for a in args if not a.startswith("-")]
            if any(re.fullmatch(r"-\w*[mM]\w*|--move", a) for a in args):
                current = switched.get(checkout) or git_out(folder, "symbolic-ref", "--short", "-q", "HEAD")
                if names and (len(names) == 1 or names[-1] in PROTECTED or names[0] == current):  # the branch it is on
                    switched[checkout] = names[-1]
            elif any(a.startswith(("-u", "--set-upstream", "--unset-upstream")) for a in args):
                rerouted = True
        elif sub == "config":
            rerouted = rerouted or changes_push_route(args)
        elif sub in ("push", "send-pack"):
            if rerouted or any(o.startswith("--config-env") or o == "-c" and PUSH_ROUTE.match(v or "") for o, v in options):
                return ("a git push with a change of git's push settings in the same command may reach main: leave that change "
                        "out and push your own branch by name")
            write_out = lambda what: NAMED_WHEN_RUN.format(name="git", what=what)
            moved = switched.get(checkout)
            for branch in (moved, None) if moved and unsure else (moved,):  # None: the branch it is on now
                if problem := push_problem(args, folder, write_out, only_main=True, switched=branch):
                    return problem
    return None


def check(tool, ti, item_dir, cwd=None, stage=None):
    chat = Chat(item_dir, stage, cwd)
    if tool == "AskUserQuestion":
        return ASK_IN_CHAT.format(dir=chat.shown_dir)
    if tool in ("Bash", "PowerShell"):
        command = str(ti.get("command") or "")
        if tool == "Bash" and "sleep" in command and re.fullmatch(SLEEP_ONLY, command):
            return SLEEP_WAIT
        return command_problem(command, tool == "PowerShell", chat)
    if tool in ("Write", "Edit", "NotebookEdit"):
        path = os.path.join(chat.folder, os.path.expanduser(str(ti.get("file_path") or ti.get("notebook_path") or "")))
        if stage == "ask" and not surely_in(path, (item_dir,)):
            return f"the ask stage writes only in {chat.shown_dir}: put what you found in answer.md there"
        if guard_file(path, chat):
            return GUARD_OFF.format(what=f"a change of {path}")
    return None


def main():
    key, home = sys.argv[1], sys.argv[2]
    stage = sys.argv[3] if len(sys.argv) > 3 else None
    data = json.loads(sys.stdin.buffer.read())  # as UTF-8: under `python -I` text would be read in the Windows code page
    item_dir = os.path.join(home, "items", key)
    on, off = (os.path.exists(os.path.join(item_dir, f"autopilot.{x}")) for x in ("on", "off"))
    if not on and (off or not os.path.isdir(item_dir)):  # the autopilot let go of the feature, or I cleaned it up: the chat is mine again
        try:
            keep_hooks(data.get("tool_name"), data.get("tool_input") or {}, item_dir, data.get("cwd") or os.getcwd())
        except Exception as e:  # noqa: BLE001  nothing may block my own chat
            print(f"The RS Autopilot's guard could not update the git hooks of this chat: {e!r}", file=sys.stderr)
        return 0
    reason = check(data.get("tool_name") or "", data.get("tool_input") or {}, item_dir, data.get("cwd"), stage) if on else \
        NO_MARK.format(dir=item_dir.replace("\\", "/"))
    if reason:
        print(f"BLOCKED by the RS Autopilot guard (this chat works {key} unattended): {reason}.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.stderr.reconfigure(encoding="utf-8")
        code = main()
    except Exception as e:  # noqa: BLE001  only the autopilot's own chats run this guard: fail closed
        print(f"BLOCKED by the RS Autopilot guard: it failed ({e!r}), so this call did not run. Try it once more; when it "
              "fails again, carry on without it or ask through questions.json.", file=sys.stderr)
        code = 2
    sys.exit(code)
