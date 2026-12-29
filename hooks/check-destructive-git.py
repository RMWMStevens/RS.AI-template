"""PreToolUse guard for Bash and PowerShell calls. It blocks (exit 2, reason on stderr):
- an `autopilot.py wait` that is not alone in a background Bash call;
- stopping programs by name;
- an adb call that changes the test phone while someone else holds it;
- `git branch -d/-D` and `git worktree remove` when work would be lost, or when it cannot tell.

Nothing goes to stdout: the runner reads it as hook JSON. A crash is turned into a block by the settings.
It runs before every shell call, so it imports the slow modules only when a check needs them."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:  # `python -I` leaves the script's folder out
    sys.path.insert(0, HERE)

from shell_reader import (FILLED_IN, GIT, SHELLS, Bare, after_setting, bare_command, handed_on, native_path,  # noqa: E402
                          program, read_chains, rough_chains, without_heredoc_bodies)

REPO = os.path.dirname(HERE).replace("\\", "/")
SPACE = re.compile(r"\s")
SCRIPT_ENDS = (".sh", ".bash", ".ps1", ".cmd", ".bat")
_loaded = {}


def load(name):
    """scripts/{name}.py, loaded by its path."""
    if name not in _loaded:
        import importlib.util
        spec = importlib.util.spec_from_file_location(name, os.path.join(REPO, "scripts", f"{name}.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _loaded[name] = module
    return _loaded[name]


def read(command, powershell):
    try:
        return read_chains(command, powershell)
    except ValueError:  # a quote left open
        return rough_chains(without_heredoc_bodies(command), powershell)


def stripped(words, powershell):
    """`words` from the program on."""
    if powershell and words:
        words = after_setting(words)
    return bare_command(words)


# Lines that belong to one pipeline

PIECE = re.compile(r"""\n[ \t\r\n]*|\|\||<#|[^\n'"#\\`|{}()<@]+|.""", re.DOTALL)
QUOTE_END = {"'": re.compile(r"[^']*'"), "$'": re.compile(r"[^'\\]*(?:\\.[^'\\]*)*'", re.DOTALL),
             '"': re.compile(r'[^"\\]*(?:\\.[^"\\]*)*"', re.DOTALL), 'ps"': re.compile(r'[^"`]*(?:`.[^"`]*)*"', re.DOTALL)}
HERE_START = re.compile(r"""@(['"])[ \t]*\n""")
LOOP = re.compile(r"(?:(?<![\w.$-])foreach(?:-object)?|(?<![^\s|;({])%)(?:\s+-\w+)*$", re.IGNORECASE)


def join_pipelines(text, powershell):
    """`text` with each pipeline that runs over several lines made into one, so read_chains keeps it in one chain. Inside
    the block of a pipeline or of a loop over items a new line becomes a `|`: a new command of the same chain."""
    text = text.replace("\r\n", "\n")
    escape = "`" if powershell else "\\"
    out, blocks, brackets = [], [], []
    tail, before_bracket, last, piped_line, i = "", "", "", False, 0  # `last`: the last character that is not blank
    while i < len(text):
        piece = PIECE.match(text, i).group()
        end = i + len(piece)
        if piece == escape:
            after = text[end:end + 1]
            piece = (" " if powershell else "") if after == "\n" else piece + after
            end += len(after)
        elif piece in ("'", '"'):
            kind = "$'" if piece == "'" and not powershell and last == "$" else "ps\"" if piece == '"' and powershell else piece
            close = QUOTE_END[kind].match(text, end)
            if not close:  # left open: only the plain joins. Each run of blank lines is matched once, to stay fast
                joined = re.sub(r"\n\s*", lambda m: " " if re.compile(r"\|(?!\|)").match(text, m.end()) else m[0], text)
                return re.sub(r"\|[ \t]*\n", "| ", joined)
            piece, end = text[i:close.end()], close.end()
        elif powershell and piece == "@" and (start := HERE_START.match(text, i)):
            close = text.find(f"\n{start[1]}@", start.end() - 1)
            end = close + 3 if close >= 0 else len(text)
            piece = text[i:end]
        elif powershell and piece == "<#":
            close = text.find("#>", end)
            piece, end = " ", close + 2 if close >= 0 else len(text)
        elif piece == "#" and (i == 0 or text[i - 1] in (" \t\n;|&({}" if powershell else " \t\n;|&(")):
            close = text.find("\n", end)
            piece, end = "", close if close >= 0 else len(text)
        elif piece[0] == "\n":
            after = text[end:end + 2]
            if after.startswith("|") and after != "||" or last == "|":
                piece = " "
            else:
                if blocks and blocks[-1]:
                    piece = " " if last in ("", "{", ";", "&", "(") or after[:1] == "}" else " | "
                else:
                    piece = "\n"
                tail, piped_line = "", False
        elif piece == "|":
            piped_line = True
        elif piece == "(":
            brackets.append(tail)
        elif piece == ")" and brackets:
            before_bracket = brackets.pop()
        elif piece == "{":
            head = tail.rstrip()
            if head.endswith(")"):
                head = before_bracket.rstrip()
            blocks.append(bool(blocks and blocks[-1] or piped_line or LOOP.search(head)))
        elif piece == "}" and blocks:
            blocks.pop()
        out.append(piece)
        if piece.strip():
            last = piece.rstrip()[-1]
        if piece != "\n":
            tail = (tail + piece[-300:])[-300:]
        i = end
    return "".join(out)


# The scripts that a shell in the command runs

RUNS_ITS_ARGUMENTS = ("eval", "invoke-expression", "iex", "start-process")
OPTION_VALUES = ("pipefail", "extglob", "globstar", "nullglob", "bypass", "unrestricted", "remotesigned", "hidden", "text")
SETTING = re.compile(r"(?:\$|--)?\w[\w:-]*\+?=(?![$`])")
NAME = re.compile(r"""[^\s/\\'"`;,|&<>()=:{}$\[\]]+""")
TRAILING_NAME = re.compile(r"""(?<![^\s/\\'"`;,|&<>()=:{}$\[\]])[^\s/\\'"`;,|&<>()=:{}$\[\]]+$""")
POSITIONAL = re.compile(r"\$\{?[0-9@*]")
VARIABLE = re.compile(r"\$\{?(?:env:)?([A-Za-z]\w*)", re.IGNORECASE)
ASSIGNED = re.compile(r"\$\{?(?:\w+:)?([A-Za-z]\w*)\}?[ \t]*\+?=(?!=)|(?<![\w$-])([A-Za-z]\w*)\+?=")
VALUE = re.compile(r"""[ \t]*("[^"\n]*"|'[^'\n]*'|[^\s;&|()"']*)[ \t\r]*\)?(?=$|[;&|\n])""")
IS_PROGRAM = re.compile(r"(?:\.exe|(?:^|[\\/])(?:gh|git|py|python|python3|node|npm|dotnet))$", re.IGNORECASE)
TAKES_A_NAME = re.compile(r"(?<![\w-])(?:read|mapfile|readarray|for|foreach|printf\s+-v)(?![\w-])", re.IGNORECASE)
RUNNER = re.compile(r"(?:(?<![\w-])(?:bash|sh|eval|source|iex|invoke-expression|-file|-c|-command|\.)|create\()$", re.IGNORECASE)


def command_flag(name, args, powershell):
    """Where the flag stands whose next argument is the script, or None."""
    for at, arg in enumerate(args[:-1]):
        flag = arg.lower()
        if name == "cmd":
            found = flag in ("/c", "//c")
        elif powershell:
            found = len(flag) > 1 and "-command".startswith(flag)
        else:
            found = re.fullmatch(r"-[a-z]*c", flag)
        if found and not args[at + 1].startswith("-"):
            return at
    return None


def runs_variable(source, variable):
    """Whether `source` starts what the variable holds, not only passes it on."""
    for found in re.finditer(rf"\$\{{?(?:env:)?{variable}(?!\w)", source, re.IGNORECASE):
        at = found.start()
        while at and source[at - 1] in " \t\r,'\"":
            at -= 1
        if not at or source[at - 1] in ";\n&|({}" or RUNNER.search(source[max(0, at - 24):at]):
            return True
    return False


class CommandLine:
    """One command line, to find the scripts that its shells run. `chains` are those whose multi-line words can be a
    script that is named elsewhere."""

    def __init__(self, text, chains, powershell):
        self.text, self.chains, self.powershell = text, chains, powershell
        self.counts = self.variables = None
        self.elsewhere, self.done = {}, set()

    def count(self, name):
        if self.counts is None:
            self.counts = {}
            for found in NAME.findall(self.text.lower()):
                self.counts[found] = self.counts.get(found, 0) + 1
        return self.counts.get(name.lower(), 0)

    def settable(self):
        """The variables that the line sets, without those that hold a program."""
        if self.variables is None:
            names, programs = set(), set()
            for found in ASSIGNED.finditer(self.text):
                name = (found[1] or found[2]).lower()
                names.add(name)
                value = VALUE.match(self.text, found.end())
                if value and IS_PROGRAM.search(value[1].strip("\"'")):
                    programs.add(name)
            for statement in re.split(r"[;\n]|&&|\|\|", self.text):
                if taker := TAKES_A_NAME.search(statement):
                    names.update(n.lower() for n in re.findall(r"[A-Za-z]\w*", statement[taker.end():]))
            self.variables = names - programs
        return self.variables

    def named_elsewhere(self, source):
        if source not in self.elsewhere:
            self.elsewhere[source] = self._named_elsewhere(source)
        return self.elsewhere[source]

    def _named_elsewhere(self, source):
        spaced = bool(SPACE.search(source))
        part = source if spaced else re.split(r"[\\/]", source)[-1]
        if POSITIONAL.search(part) or not spaced and re.search(r"[*?]|\{\}", part):
            return True
        variables = set(VARIABLE.findall(part))
        files = [name for name in NAME.findall(part) if name.lower().endswith(SCRIPT_ENDS)]
        if not variables and not files and not spaced and (trailing := TRAILING_NAME.search(part)):
            files = [trailing.group()]
        if any(len(name) <= 255 and self.count(name) > 1 for name in files):
            return True
        return any(v.lower() in self.settable() and (not spaced or runs_variable(source, v)) for v in variables)

    def multiline_words(self):
        found = []
        for chain in self.chains:
            others, from_elsewhere = [], False
            for words in chain:
                bare = stripped(words, self.powershell)
                if bare and (program(bare[0]) == "gh" or GIT.fullmatch(program(bare[0]))):
                    # its message comes from a substitution or from standard input: that text is no script
                    from_elsewhere = from_elsewhere or any("$()" in w or w.endswith("-") for w in bare)
                else:
                    others += [w for w in words if "\n" in w]
            if not from_elsewhere:
                found += others
        return found

    def run_by(self, words, chain, powershell, added=None):
        """(text, whether it is PowerShell) for what the shell or script file `words` runs. `added`: the word that stands
        for what xargs appends."""
        name, args = program(words[0]), words[1:]
        dialect = SHELLS.get(name)
        if dialect is None:
            dialect = powershell
        spaced = None
        if name not in SHELLS:
            texts, sources = [], [words[0]]
        elif name == "trap":
            texts, sources = args[:1], args[:1]
        elif name in RUNS_ITS_ARGUMENTS and args:
            texts = [" ".join(args)]
            sources = list(texts)
        elif (at := command_flag(name, args, dialect)) is not None:
            texts = [" ".join(args[at + 1:]) if dialect else args[at + 1]]
            sources = list(texts)
        else:
            script = next((a for a in args if a and not a.startswith("-") and not SPACE.search(a)
                           and a.lower() not in OPTION_VALUES), None)
            key = (id(chain), script, dialect, script is added)
            if key in self.done:  # the same answer as for an earlier shell of this pipeline
                return
            self.done.add(key)
            spaced = [w for command in chain for w in command if SPACE.search(w)]
            if script:
                texts, sources = [w for w in spaced if "\n" in w], [script]
            else:
                texts, sources = list(spaced), []
                for command in chain:
                    bare = stripped(command, powershell)
                    if bare:
                        sources += [a for a in bare[1:] if a != "-s"]
                        if bare[0].startswith("$"):
                            sources.append(bare[0])
        # a file that xargs names is read from disk: the text in the pipeline is not what runs
        if any(s is not added and s.strip() in ("$()", "$_") for s in sources):
            if spaced is None:
                spaced = [w for command in chain for w in command if SPACE.search(w)]
            texts += spaced
            sources += spaced
        if not texts and not sources or any(self.named_elsewhere(s) for s in sources):
            if dialect not in self.done:
                self.done.add(dialect)
                texts += self.multiline_words()
        for text in texts:
            yield str(text), dialect
            if setting := SETTING.match(text):
                yield text[setting.end():], dialect


def shell_texts(chains, line, powershell):
    """(text, whether it is PowerShell) for each script that a shell in `chains` runs, also one xargs or find starts."""
    for chain in chains:
        for words in chain:
            if not any(program(w) in SHELLS for w in words):
                continue
            bare = stripped(words, powershell)
            if not bare:
                continue
            name = program(bare[0])
            for started in handed_on(name, bare[1:]) if name in ("xargs", "find") else [bare]:
                started = stripped(started, powershell)
                if started and program(started[0]) in SHELLS:
                    last = started[-1]
                    added = last if name == "xargs" and isinstance(last, Bare) and last == "$()" else None
                    yield from line.run_by(started, chain, powershell, added)


# The autopilot waiter

QUOTED_TEXT = re.compile(r"""\\.|"[^"\\]*(?:\\.[^"\\]*)*"?|'[^']*'?""", re.DOTALL)


def is_waiter(words):
    bare = bare_command(words)
    if not bare or not (program(bare[0]) in ("py", "pyw") or program(bare[0]).startswith("python")):
        return False
    args = [a.lower() for a in bare[1:]]
    return any(a.endswith("autopilot.py") and after == "wait" for a, after in zip(args, args[1:]))


def find_waiter(command):
    """(whether the command starts the waiter itself, else the shell texts that do)."""
    if "autopilot.py" not in command or "wait" not in command:
        return False, []
    joined = join_pipelines(without_heredoc_bodies(command), False)
    if any(is_waiter(words) for chain in read(joined, False) for words in chain):
        return True, []
    chains = read(command, False)
    line = CommandLine(command, chains, False)
    return False, [text for text, powershell in shell_texts(chains, line, False)
                   if not powershell and text != command and any(find_waiter(text))]


def waiter_misuse(command, background):
    direct, inner = find_waiter(command)
    if not direct and not inner:
        return False
    if background is not True:
        return True
    left = QUOTED_TEXT.sub(lambda m: m[0] if m[0][0] == "\\" else '""', without_heredoc_bodies(command)).strip()
    if re.search(r"[|<>\n]|(?<!&)&(?!&)", left):
        return True
    *before, last = re.split(r"&&|;", left)
    if any(part.split()[:1] != ["cd"] for part in before):
        return True
    if direct:
        return not re.search(r"(?<!\S)wait(?: --take-over)?$", last.strip())
    return any(waiter_misuse(text, True) for text in inner)


WAITER_MESSAGE = f"""BLOCKED: the autopilot waiter loses its output lines unless it is its own Bash call with run_in_background true.
No `&`, pipe, redirect or other command: only a `cd x &&` or `cd x;` may stand before it. Never run it in the foreground.
Use: Bash(command="python {REPO}/scripts/autopilot/autopilot.py wait --take-over", run_in_background=true, timeout=7200000)
Do other work in an earlier call, and start the waiter last."""


# Stopping programs by name

KILL_WORD = re.compile(r"(?<![a-z])(?:taskkill|pkill|killall|kill|stop-process|spps|remove-ciminstance|terminate|wmic)",
                       re.IGNORECASE)
BY_PID = re.compile(r"""processid\s*=\s*['"]?\s*[\d$]""", re.IGNORECASE)
KILLERS = ("stop-process", "spps", "kill", "taskkill", "remove-ciminstance")
LISTERS = ("get-process", "gps", "ps", "pgrep", "pidof", "tasklist")
CIM_LISTERS = ("get-ciminstance", "gcim", "get-wmiobject", "gwmi")


def kills_by_name(name, args, powershell):
    """Whether this one command picks what it stops by name. `args` are in lower case."""
    if name in ("pkill", "killall"):
        return True
    if name == "taskkill":
        flags = [(at, a.lstrip("/-")) for at, a in enumerate(args) if a.startswith(("/", "-"))]
        if any(flag == "im" for _, flag in flags):
            return True
        filters = ["".join(args[at + 1:at + 2]) for at, flag in flags if flag == "fi"]
        return bool(filters) and not any(re.match(r"pid eq [\d$]", f) for f in filters)
    if name == "invoke-cimmethod":
        return ("terminate" in args and any("win32_process" in a for a in args)
                and not any(BY_PID.search(a) for a in args))
    if name in ("stop-process", "spps") or name == "kill" and powershell:
        return any(re.match(r"-(?:n|pr(?!og))", a) for a in args)
    if name == "kill":  # `-n 9` is a signal here
        return any(re.match(r"-(?:name|processname)(?::|$)", a) for a in args)
    return False


def lists_processes(name, args):
    """Whether the command looks processes up by something else than their id."""
    if not (name in LISTERS or name in CIM_LISTERS and any("win32_process" in a for a in args)):
        return False
    return not (any(re.match(r"-(?:id|pid|inp)|-p$", a) for a in args) or BY_PID.search(" ".join(args)))


def starts_a_killer(text):
    return any(bare and program(bare[0]) in KILLERS
               for chain in read(text, False) for bare in map(bare_command, chain))


def stops_processes(name, args, words):
    if name in KILLERS:
        return True
    if name == "xargs" and any(program(a) in KILLERS or SPACE.search(a) and starts_a_killer(a) for a in args):
        return True
    if name in ("foreach-object", "foreach", "%", "invoke-cimmethod") and ("kill" in args or "terminate" in args):
        return True
    return any(w.lower().endswith((".kill", ".terminate")) for w in words)


def chain_stops_by_name(chain, powershell):
    listed = stopped = wmic_seen = False
    for at, words in enumerate(chain):
        bare = bare_command(words)
        if not bare:
            continue
        name, args = program(bare[0]), [a.lower() for a in bare[1:]]
        if kills_by_name(name, args, powershell):
            return True
        if name == "wmic" and not wmic_seen:
            wmic_seen = True
            said = list(args)
            if said[-1:] == ["where"]:  # the brackets after it split the command
                said += [w.lower() for piece in chain[at + 1:at + 3] for w in piece]
            if (("process" in said or "win32_process" in said) and ("delete" in said or "terminate" in said)
                    and not BY_PID.search(" ".join(said))):
                return True
        listed = listed or lists_processes(name, args)
        stopped = stopped or stops_processes(name, args, words)
    return listed and stopped


def kill_by_name(command, powershell=False, read_before=None):
    """The words of the chain that stops programs by name, or None."""
    if not KILL_WORD.search(command):
        return None
    if powershell:
        command = command.replace("\\", "/")
    plain = without_heredoc_bodies(command)
    for chain in read(join_pipelines(plain, powershell), powershell):
        if chain_stops_by_name(chain, powershell):
            return " ".join(w for words in chain for w in words)
    read_before = read_before or set()
    read_before.add((command, powershell))
    # a heredoc counts only in the pipeline of a shell, so the other scripts come from the text without heredocs
    line = CommandLine(command, read(plain, powershell), powershell)
    for text, dialect in shell_texts(read(command, powershell), line, powershell):
        if text != command and (text, dialect) not in read_before:
            read_before.add((text, dialect))
            if found := kill_by_name(text, dialect, read_before):
                return found
    return None


def kill_message(chain):
    return f"""BLOCKED: `{chain}` stops every process with that name on this PC, also ones that are not yours (another chat's run, a dev server, an MCP server).
Stop the one you started by its PID, with its process tree:
  taskkill /PID {{pid}} /T /F    (in Git Bash put MSYS_NO_PATHCONV=1 before it)
  Stop-Process -Id {{pid}}
  kill {{pid}}
No PID noted? Find the owner of its port: netstat -ano | findstr :{{port}}"""


# The test phone

ADB = re.compile(r"adb|\$\{?(?:\w+:)?adb\w*\}?")


def adb_call(args):
    at = 0
    while at < len(args) and args[at].startswith("-"):
        at += 2 if args[at] in ("-s", "-t", "-H", "-P", "-L") else 1
    if at >= len(args):
        return None
    sub = args[at]
    if sub.startswith("install") or sub == "uninstall":
        return f"adb {sub}"
    if sub == "shell" and re.search(r"(?<![\w-])am\s+broadcast(?![\w-])", " ".join(args[at + 1:])):
        return "adb shell am broadcast"
    return None


def phone_change(command, powershell=False, read_before=None):
    """The adb call in the command that changes the phone, or None."""
    if "adb" not in command.lower():
        return None
    if powershell:
        command = command.replace("\\", "/")
    chains = read(command, powershell)
    for chain in chains:
        for words in chain:
            bare = stripped(words, powershell)
            if bare and ADB.fullmatch(program(bare[0])) and (call := adb_call(bare[1:])):
                return call
    read_before = read_before or set()
    read_before.add((command, powershell))
    for text, dialect in shell_texts(chains, CommandLine(command, chains, powershell), powershell):
        if (text, dialect) not in read_before:
            read_before.add((text, dialect))
            if call := phone_change(text, dialect, read_before):
                return call
    return None


def phone_block(command, powershell, session):
    """The message when the command changes a phone that someone else holds, or None."""
    if "adb" not in command.lower():
        return None
    lock = load("phone_lock")
    holder = lock.holder()
    if holder is None or lock.is_mine(holder, session):
        return None
    call = phone_change(command, powershell)
    if not call or holder and lock.gone(holder):
        return None
    script = f'python "{REPO}/scripts/phone_lock.py"'
    return f"""BLOCKED: `{call}` while another holds the test phone: {holder or 'a lock with no holder line'}
Wait for it with `{script} take --wait` (a Claude chat: run_in_background true).
Then run your command again, and after it `{script} release`."""


# Which branches and worktrees a command deletes

ARRAY = re.compile(r"\$@|\$\{(?:@|\w+\[@\])")
SPLAT = re.compile(r"@\w+")
AFTER_AMPERSAND = re.compile(r"""&[ \t]*["']?([^\s"';|&()]+)""")
CD_WORDS = ("cd", "chdir", "pushd", "sl", "set-location", "push-location", "-workingdirectory")
CD_MENTION = re.compile(r"(?<![\w./\\-])(?:cd|chdir|pushd|sl|set-location|push-location|-workingdirectory)(?![\w-])",
                        re.IGNORECASE)


def read_for_deletes(command, powershell):
    """(chains, whether the quotes could be read)."""
    try:
        return read_chains(command, powershell), True
    except ValueError:
        pass
    import shlex
    chains = rough_chains(without_heredoc_bodies(command), powershell)
    for part in re.split(r"&&|\|\||[;\n]", command):  # the rough split breaks a path at its brackets
        try:
            if part.strip() and (words := shlex.split(part)):
                chains.append([words])
        except ValueError:
            pass
    return chains, False


def folder_changes(words, powershell):
    """One tuple for each way the command changes folder: where it may go. None: a folder that cannot be read."""
    changes = []
    for at, word in enumerate(words):
        said = word.lstrip("\"'(")
        low = said.lower()
        if powershell and low.startswith("cd.."):
            targets = [said[2:]]
        elif low in CD_WORDS:
            targets = []
        elif low.startswith("-workingdirectory:"):
            targets = [said.partition(":")[2]]
        else:
            continue
        for later in words[at + 1:]:
            if later == "-":
                targets.append(".")
            elif value := re.match(r"-\w+:(.+)", later):
                targets.append(value[1])
            elif not later.startswith("-"):
                targets.append(str(later))
        if powershell and low in ("cd", "chdir") and len(targets) > 1 and targets[0].lower() == "/d":
            targets = targets[1:]  # cmd's switch, not drive D
        if not targets:
            targets = [None] if powershell else ["~"] if low == "cd" else []
        changes.append(tuple(targets))
    elevated = False
    for word in words:
        name = program(word)
        if name in ("env", "sudo"):
            elevated = True
        elif GIT.fullmatch(name):
            elevated = False
        elif elevated and word.startswith(("-C", "-D", "--chdir")):
            changes.append((None,))
            break
    return changes


def git_deletes(args, exact, handed, powershell):
    """(kind, name, `-C` folder, forced) for each delete in the arguments of one git call. `handed`: xargs or find starts
    it, so its names are not known."""
    at, repo = 0, None
    while at < len(args) and args[at].startswith("-"):
        if args[at] == "-C" and at + 1 < len(args):
            folder = native_path(os.path.expanduser(args[at + 1]))
            repo = os.path.join(repo, folder) if repo else str(folder)
        at += 2 if args[at] in ("-C", "-c") else 1
    rest = args[at:]
    if len(rest) < 2 or "-h" in rest or "--help" in rest:
        return []
    if rest[0] == "worktree" and rest[1] == "remove":
        kind, after = "worktree", rest[2:]
        forced = any(re.fullmatch(r"-f+", w) or len(w) > 2 and "--force".startswith(w) for w in after)
    elif rest[0] == "branch":
        kind, after = "branch", rest[1:]
        short = "".join(w[1:] for w in after if re.fullmatch(r"-[aqrvfidD]+", w))
        if not ("d" in short or "D" in short or any(len(w) > 2 and "--delete".startswith(w) for w in after)):
            return []
        forced = "D" in short or "f" in short or any(len(w) > 2 and "--force".startswith(w) for w in after)
    else:
        return []
    for word in after:  # what the shell fills in may turn out to be `--force`
        if (FILLED_IN.search(getattr(word, "live", word)) and (word.startswith("-") or isinstance(word, Bare) or not exact)
                or ARRAY.search(word) or powershell and SPLAT.fullmatch(word)):
            forced = True
    names = [None if powershell and SPLAT.fullmatch(w) else str(w)
             for w in after if not w.startswith("-") and not re.match(r"\d*>", w)]
    if handed:
        names = [None]
    elif not names:
        if exact:
            return []  # git refuses it
        names = [None]
    if kind == "worktree":
        name = names[0] and native_path(names[0])
        if repo and name and FILLED_IN.search(repo) and os.path.isabs(os.path.expanduser(name)):
            repo = None
        return [(kind, name, repo, forced)]
    # git itself refuses to delete unmerged work without force
    return [(kind, name, repo, forced) for name in names
            if forced or name is not None and not FILLED_IN.search(name)]


def deletes_of(words, chain, line, exact, powershell, called):
    """(deletes, script texts) of one command."""
    bare = stripped(words, powershell)
    if not bare:
        return [], []
    handed = False
    if program(bare[0]) in ("xargs", "find"):
        at = next((n for n in range(1, len(bare))
                   if GIT.fullmatch(program(bare[n])) or SHELLS.get(program(bare[n])) is not None), None)
        if at is None or any(program(w) == "echo" for w in bare[:at]):
            return [], []
        bare, handed = bare[at:], True
    first = bare[0]
    name = program(first)
    if SPACE.search(first) and any(program(w) == "cmd" for w in words):  # `cmd /c "..."`
        return [], [(" ".join(bare), True)]
    texts = []
    if (name in SHELLS or first.startswith(("./", "../")) or first.lower().endswith(SCRIPT_ENDS)
            or first.startswith("$") and (not powershell or first in called)):
        texts = list(line.run_by(bare, chain, powershell))
        if name in SHELLS:
            return [], texts
    if GIT.fullmatch(name) or first.startswith("$"):  # any variable may hold git
        return git_deletes(bare[1:], exact, handed, powershell), texts
    return [], texts


def read_deletes(command, powershell, read_before):
    """(deletes, folder changes) of a command line and of the scripts that it runs."""
    if powershell:
        command = command.replace("\\", "/")
    chains, exact = read_for_deletes(command, powershell)
    line = CommandLine(command, chains, powershell)
    called = set(AFTER_AMPERSAND.findall(command)) if powershell else set()
    deletes, changes, inner_changes = [], [], []
    for chain in chains:
        for words in chain:
            changes += folder_changes(words, powershell)
            found, texts = deletes_of(words, chain, line, exact, powershell, called)
            deletes += found
            for text, dialect in texts:
                if (text, dialect) not in read_before:
                    read_before.add((text, dialect))
                    more, moved = read_deletes(text, dialect, read_before)
                    deletes += more
                    inner_changes += moved
    if not exact:
        changes.append(())
    for change in inner_changes:
        if change not in changes:
            changes.append(change)
    return deletes, changes


def parse_targets(command, powershell=False, cds=None):
    """(kind, target, repo_dir, forced) for each branch or worktree that the command deletes. `cds` gets the folder
    changes, for folders_reached."""
    if "git" not in command.lower() or "worktree" not in command and "branch" not in command:
        return []
    deletes, changes = read_deletes(command, powershell, {(command, powershell)})
    if cds is not None:
        cds.extend(changes)
    return list(dict.fromkeys(deletes))


def filled_in(kind, target, repo_dir):
    """Whether the target or its repo is only known when the command runs."""
    return (target is None or bool(FILLED_IN.search(target) or repo_dir and FILLED_IN.search(repo_dir))
            or kind == "worktree" and bool(re.search(r"[*?]", target)))


# Folders

MOST_FOLDERS = 20


def driveless(path):
    """A path such as `/tmp/x`, which Git Bash and Windows read as different folders."""
    return os.name == "nt" and bool(re.match(r"[\\/](?![\\/])", path))


def full(path):
    path = os.path.expanduser(path)
    return os.path.isabs(path) and (os.name != "nt" or bool(os.path.splitdrive(path)[0]))


def led_to(folder, path):
    return os.path.normpath(os.path.join(folder, native_path(os.path.expanduser(path))))


def readable(path):
    return not (FILLED_IN.search(path) or re.search(r"[*?\[]", path) or re.match(r"~(?![\\/]|$)", path)
                or driveless(native_path(os.path.expanduser(path))))


def folders_reached(start, cds):
    """(the folders the command may be in, whether it can name them all, whether each change leads somewhere). Every
    change is tried from every folder, so order, subshells and loops do not matter."""
    known, paths = True, {}
    for change in cds:
        for path in change:
            if path is not None and readable(path):
                paths[path] = None
            else:
                known = False
    folders = dict.fromkeys((start, os.path.realpath(start)))
    todo = list(folders)
    while todo:
        folder = todo.pop()
        for path in paths:
            there = led_to(folder, path)
            if not os.path.isdir(there):
                continue
            for found in (there, os.path.realpath(there)):
                if found not in folders:
                    folders[found] = None
                    todo.append(found)
            if len(folders) > MOST_FOLDERS:
                return list(folders), False, False
    leads = {p for p in paths if p and any(os.path.isdir(led_to(f, p)) for f in folders)}
    return list(folders), known, all(any(p in leads for p in change) for change in cds)


# Git

def git(folder, *args, data=b"", limit=15, env=None):
    """(whether git succeeded, its output as bytes)."""
    run_tree = load("run_tree").run_tree  # outside the try: without it nothing is checked, so it must crash
    window = {"creationflags": 0x08000000} if os.name == "nt" else {}
    try:
        done = run_tree(["git", "-C", folder, *args], limit, input=data, env=env, **window)
    except Exception:
        return False, b""
    return done.returncode == 0, done.stdout


def said_by_git(folder, *args, **how):
    """What git prints, or "" when it fails."""
    ok, out = git(folder, *args, **how)
    return out.decode("utf-8", "replace").strip() if ok else ""


def places(kind, target, repo_dirs):
    """The existing folders to look in: the repos for a branch, the worktree itself for a worktree."""
    found = []
    for repo in repo_dirs:
        if not os.path.isdir(repo):
            continue
        if kind == "branch":
            found.append(repo)
            continue
        # git also takes a worktree by the end of its path
        ending = target.replace("\\", "/").strip("/").lower()
        for row in said_by_git(repo, "worktree", "list", "--porcelain").splitlines():
            if ending and row.startswith("worktree ") and row[9:].replace("\\", "/").lower().endswith("/" + ending):
                found.append(row[9:])
        path = os.path.expanduser(target)
        found += [os.path.normpath(os.path.join(base, path)) for base in (repo, os.path.realpath(repo))]
    unique = {os.path.normcase(os.path.normpath(f)): f for f in found}
    return [f for f in unique.values() if os.path.isdir(f)]


def resolve(kind, target, folder):
    """(folder, branch, tip, repo root) of what would be deleted, or None."""
    if kind == "branch":
        branch = target  # the branch first: a tag of the same name must not hide it
        tip = (said_by_git(folder, "rev-parse", "--verify", "--quiet", f"refs/heads/{target}")
               or said_by_git(folder, "rev-parse", target))
    else:
        tip = said_by_git(folder, "rev-parse", "HEAD")
        branch = said_by_git(folder, "rev-parse", "--abbrev-ref", "HEAD")
    if not branch or not tip:
        return None
    return folder, branch, tip, said_by_git(folder, "rev-parse", "--show-toplevel")


def is_pull_head(folder, tip):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    heads = said_by_git(folder, "-c", "credential.interactive=false", "ls-remote", "origin", "refs/pull/*/head",
                        limit=5, env=env)
    return any(row.split("\t")[0] == tip for row in heads.splitlines())


def patch_ids(folder, span):
    """{commit: id of its exact change}, or None when git fails."""
    ok, log = git(folder, "log", "-p", "--no-merges", "--no-color", "--no-ext-diff", "--no-textconv", "--full-index",
                  "--no-decorate", "--no-show-signature", "--submodule=short", "--pretty=medium", span, "--")
    if not ok:
        return None
    ok, out = git(folder, "patch-id", "--verbatim", data=log)  # the bytes as they are: white space counts
    if not ok:
        return None
    return {commit: patch for patch, commit in (row.split() for row in out.decode("ascii", "replace").splitlines())}


def commits_not_upstream(folder, upstream, tip):
    """[(commit, subject)] whose change is not on `upstream`, or None when git cannot tell."""
    ok, log = git(folder, "log", "--no-show-signature", "--format=%H %s", f"{upstream}..{tip}", "--")
    if not ok:
        return None
    commits = [row.partition(" ")[::2] for row in log.decode("utf-8", "replace").split("\n") if row]
    ok, marks = git(folder, "cherry", upstream, tip)
    if not ok:
        return None
    same = {row[2:].strip() for row in marks.decode("ascii", "replace").splitlines() if row.startswith("- ")}
    if same:  # cherry ignores white space, so compare the exact changes too
        mine, theirs = patch_ids(folder, f"{upstream}..{tip}"), patch_ids(folder, f"{tip}..{upstream}")
        if mine is None or theirs is None:
            return None
        there = set(theirs.values())
        same = {commit for commit in same if mine.get(commit) in there}
    return [(commit, subject) for commit, subject in commits if commit not in same]


def only_here(folder, branch, tip):
    """None when the tip is safe somewhere else, else (default remote ref, its commits or None)."""
    if branch == "HEAD" and said_by_git(folder, "for-each-ref", "--contains", tip, "refs/heads"):
        return None
    remote = said_by_git(folder, "symbolic-ref", "--short", "refs/remotes/origin/HEAD") or "origin/main"
    for ref in (f"refs/remotes/{remote}", f"refs/heads/{remote.partition('/')[2]}"):
        if git(folder, "merge-base", "--is-ancestor", tip, ref)[0]:
            return None
    if said_by_git(folder, "branch", "-r", "--contains", tip) or is_pull_head(folder, tip):
        return None
    commits = commits_not_upstream(folder, f"refs/remotes/{remote}", tip)
    return None if commits == [] else (remote, commits)


# The delete guard

LOG = ("~", ".claude", "logs", "git-removals.log")


def log_removals(rows, command):
    try:
        import time
        path = os.path.join(os.path.expanduser(LOG[0]), *LOG[1:])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        now, said = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), command.strip()[:300]
        with open(path, "a", encoding="utf-8", errors="replace") as out:
            out.write("".join("\t".join((now, *row, said)) + "\n" for row in rows))
    except Exception:
        pass  # the log never changes the verdict


def unreadable_status(where):
    return f"  {where}\n    Its git status cannot be read. Give the worktree's full path, without variables."


def changed_files(folder):
    """The report for a worktree that holds work in files, or None."""
    if not os.path.exists(os.path.join(folder, ".git")):
        return unreadable_status(folder)
    ok, out = git(folder, "--no-optional-locks", "status", "--porcelain", "--untracked-files=normal")
    if not ok:
        return unreadable_status(folder)
    rows = out.decode("utf-8", "replace").splitlines()
    if not rows:
        return None
    return "\n".join([f"  {folder}\n    {len(rows)} uncommitted or untracked path(s):", *(f"      {r}" for r in rows[:5])])


def commit_report(target, branch, tip, remote, commits):
    rows = [f"  {target}", f"    branch : {'(detached)' if branch == 'HEAD' else branch}", f"    tip : {tip}",
            f"    unique : {'?' if commits is None else len(commits)} commit(s) whose change is not on {remote}"]
    rows += [f"      {f'{commit[:12]} {subject}'[:120]}" for commit, subject in (commits or [])[:5]]
    rows.append("    No remote ref contains the tip, and it is not the head of a pull request.")
    return "\n".join(rows)


def delete_messages(unknown, files, commits):
    messages = []
    if unknown:
        messages.append("\n".join([
            "BLOCKED: cannot tell which branch or worktree this deletes, or in which repo, so it cannot check its commits:",
            *unknown,
            "Causes: a name from a variable, `$(...)`, brackets, a pattern or `xargs`; a `cd` to a folder that cannot be",
            "read, such as a variable or `/tmp`; or `GIT_DIR`.",
            "Fixes: name the repo with `git -C {full path}`. Write `/tmp/x` as `C:/...`.",
            'Without force a quoted name passes, such as `git branch -d "$b"`.',
            "Else write one command for each delete, with the names written out:",
            "  git -C {full path} branch -D {name}",
            "  git -C {full path} worktree remove {full path of the worktree}"]))
    if files:
        messages.append("\n".join([
            "BLOCKED: `git worktree remove --force` deletes uncommitted and untracked files for good.",
            *files,
            "Commit, stash (`git stash -u`) or delete them first. A clean worktree may be removed."]))
    if commits:
        messages.append("\n".join([
            "BLOCKED: refusing to delete work that exists on no remote.",
            *commits,
            f"The tips are recorded in {'/'.join(LOG)}. To get one back: git branch <name> <tip-sha>",
            "Push first, or confirm with the user that the loss is intended."]))
    return "\n\n".join(messages)


def guard_deletes(command, powershell, cwd):
    changes = []
    deletes = parse_targets(command, powershell, changes)
    if not deletes:
        return 0
    start = native_path(cwd or "")
    if not os.path.isdir(start):
        start = os.getcwd()
    reached, known, settled = folders_reached(start, changes)
    settled = settled and len(CD_MENTION.findall(command)) <= len(changes)  # a cd may hide in a text that was not read
    moved_git = re.search(r"GIT_DIR\s*=|CDPATH\s*=|--git-dir=", command)

    unknown, files, commits, log = [], [], {}, []
    for kind, target, repo, forced in deletes:
        worktree, filled = kind == "worktree", filled_in(kind, target, repo)
        full_path = worktree and target is not None and full(target)
        full_repo = repo is not None and full(repo)
        lost_repo = not full_path and repo is not None and driveless(native_path(os.path.expanduser(repo)))
        lost_path = worktree and target is not None and driveless(target)
        repo_dirs = [start] if full_path else [] if lost_repo else [led_to(f, repo or "") for f in reached]
        sure = not lost_repo and (full_path or full_repo or known) and (full_path or not moved_git)

        folders = [] if filled or lost_path else places(kind, target, repo_dirs)
        found = [result for folder in folders if (result := resolve(kind, target, folder))]
        log += [(root or "?", kind, target, branch, tip) for _, branch, tip, root in found]
        if not found:
            log.append(("?", kind, target or "?", "?", "?"))

        if filled or lost_path or not sure and (forced or worktree):
            where = f" -C {repo}" if repo else ""
            what = "worktree remove" if worktree else "branch -d/-D"
            unknown.append(f"  git{where} {what} {target or '(names from another command)'}")
            continue
        if worktree and forced:
            if not (settled or full_path or full_repo) or not folders and not full_path:
                files.append(unreadable_status(target))
            else:
                files += [report for folder in folders if (report := changed_files(folder))]
        for folder, branch, tip, _ in found:
            if lost := only_here(folder, branch, tip):
                commits.setdefault((target, tip), commit_report(target, branch, tip, *lost))

    log_removals(log, command)
    if not (unknown or files or commits):
        return 0
    print(delete_messages(unknown, files, list(commits.values())), file=sys.stderr)
    return 2


def main():
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    tool = data.get("tool_name")
    if tool not in ("Bash", "PowerShell"):
        return 0
    given = data.get("tool_input") or {}
    command = given.get("command") or ""
    powershell = tool == "PowerShell"

    if not powershell and waiter_misuse(command, given.get("run_in_background")):
        message = WAITER_MESSAGE
    elif chain := kill_by_name(command, powershell):
        message = kill_message(chain)
    else:
        message = phone_block(command, powershell, data.get("session_id") or os.environ.get("CLAUDE_CODE_SESSION_ID"))
    if message:
        print(message, file=sys.stderr)
        return 2
    return guard_deletes(command, powershell, data.get("cwd"))


if __name__ == "__main__":
    sys.exit(main())
