"""Reads a shell command line the way the shell does: which programs it starts, with which words, and what the shell fills
in when it runs. The shell guards in hooks/, the autopilot's guard (scripts/autopilot/hooks/guard.py),
vibe/pre-tool.py and scripts/repo-facts.py share it."""
import os
import posixpath
import re

# A command can hold a text of 100 KB or more, and these run before every shell call. So no pattern may try the same text from
# many places: `(?>...)` keeps its first match.

# The start of a heredoc, not a `<<<` here-string. Group 1: the quote or backslash of its end marker, group 2: the marker
HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*([\\'\"]?)([A-Za-z_][\w-]*)['\"]?")
HERE_STRING = re.compile(r"""@(['"])[ \t]*\r?\n(.*?)^\1@""", re.DOTALL | re.MULTILINE)  # PowerShell's `@'` to `'@`
REDIRECT = re.compile(r"&?[<>]+[&|]?")
KEYWORDS = ("!", "if", "then", "do", "else", "elif", "while", "until", "nohup", "coproc")
# Programs that start the command after them, and their options that take a value as the next word
PREFIXES = {
    "sudo": ("-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt", "-C", "--close-from", "-D", "--chdir",
             "-r", "--role", "-t", "--type", "-U", "--other-user", "-R", "--chroot", "-T", "--command-timeout"),
    "env": ("-u", "--unset", "-C", "--chdir"), "timeout": ("-k", "--kill-after", "-s", "--signal"),
    "nice": ("-n", "--adjustment"), "time": ("-f", "--format", "-o", "--output"),
    "stdbuf": ("-i", "--input", "-o", "--output", "-e", "--error"),
    "ionice": ("-c", "--class", "-n", "--classdata", "-p", "--pid"), "exec": ("-a",), "command": (), "builtin": (),
    "setsid": (), "winpty": (), "wsl": ("-d", "-u")}
# Programs that also start a command named in their words, of which a guard reads only some: kept out of PREFIXES, so each
# guard says what it does behind them. WRAPPERS get it as their next words, UNREAD_STARTERS also as a text or behind options
WRAPPERS = ("busybox", "toybox", "doas", "flock", "npx", "bunx", "pnpx")
UNREAD_STARTERS = ("watch", "su", "taskset", "strace", "systemd-run")
XARGS_VALUES = ("-I", "-n", "--max-args", "-P", "--max-procs", "-L", "-s", "--max-chars", "-d", "--delimiter", "-a",
                "--arg-file", "-E", "--process-slot-var", "-j", "--jobs")
# git's options before its command whose value is the next word
GIT_VALUE_OPTIONS = ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env")
GIT = re.compile(r"git(?:\.cmd)?|\$\{?git\w*\}?")  # the program, also `"$GIT" branch -D x`
# What runs a text as a script, and whether that script is PowerShell (None: the same shell as the command)
# `cmd` is read as PowerShell, for its paths with backslashes.
SHELLS = {**dict.fromkeys(("bash", "sh", "zsh", "dash", "ksh"), False), **dict.fromkeys(("powershell", "pwsh", "cmd"), True),
          **dict.fromkeys(("eval", "trap", "source", ".", "invoke-expression", "iex", "start-process",
                           "[scriptblock]::create"), None)}
PS_SETTING = re.compile(r"(?:\[[^\s=]+\])?\$[\w:]+(\+?=)?")  # PowerShell's `$said = git ...`
# A name the shell fills in: a variable, `$(...)`, a backtick, `{a,b}`, `{1..3}`, the `{}` of xargs and find, or the
# `%s` and `%(refname)` of a text that printf or git makes.
BRACES = r"\{(?>[^{}]*?(?:,|\.\.))[^{}]*\}"
FILLED_IN = re.compile(r"[$`%]|\{\}|" + BRACES)

# In `Word.live` a character that means nothing to the shell where it stands (quoted, escaped) is a private-use one
QUOTED = {ord(c): 0xE000 + ord(c) for c in "$`{*?[~"}
UNQUOTED = {v: k for k, v in QUOTED.items()}
AS_QUOTED = {chr(k): chr(v) for k, v in QUOTED.items()}  # the same for one character, which is faster
BACKTICKS = re.compile(r"`((?:\\.|[^`\\])*)`", re.DOTALL)  # a backtick inside them is escaped
SUM = re.compile(r"\(\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)\)")  # `((x > 5))`: there `>` compares
# Text that means nothing to the shell where it stands: in quotes or a heredoc (by what is open), and outside them
ORDINARY = {"'": re.compile(r"[^']+"), "$'": re.compile(r"[^'\\]+"), '"': re.compile(r'[^"\\`$]+'), "<<": re.compile(r'[^"\\`$]+'),
            "": re.compile(r"[\w./:=,@%+-]+")}
MOST_BRACKETS = 200  # open at the same time: no real command has that many, and each one makes the reading slower


class Word(str):
    """A word as the program gets it. `live` is the same word with each `$`, bracket or pattern that the shell leaves alone
    replaced (QUOTED), so what is left of those is filled in when the command runs."""
    live = ""

    @classmethod
    def of(cls, live):
        word = cls(live.translate(UNQUOTED))
        word.live = live
        return word


class Bare(Word):
    """A word that the shell fills in outside quotes, such as `$b` or `{a,b}`: it can become several words, also `--force`."""


class Given(Word):
    """The text of a heredoc or a here-string: what the command reads, not one of its arguments."""


class Command(list):
    """The words of one command. `writes`: the files its `>` redirects name. `reads`: those of a `<`. `fed`: the command
    whose output it reads through a pipe, an empty one when that is a block or a bracket. `scope`: the brackets it stands
    in, one number each; a `cd` holds only within them. `filled_by`: for each `$( ... )` in it, the commands in there."""

    def __init__(self, words=(), fed=None, scope=()):
        super().__init__(words)
        self.writes, self.reads, self.fed, self.scope, self.filled_by = [], [], fed, scope, []


def without_heredoc_bodies(command):
    """`command` without the lines of each heredoc body, up to and with its end marker: a note's text is not a command,
    but a command after the heredoc ends still is. A `<<EOF` with no end marker below it is text, such as a commit
    message that names one."""
    lines, kept, at, no_end = command.split("\n"), [], 0, set()
    while at < len(lines):
        kept.append(lines[at])
        at += 1
        for m in HEREDOC.finditer(kept[-1]):
            end = None if m.group(2) in no_end else next((n + 1 for n in range(at, len(lines)) if lines[n].strip() == m.group(2)), None)
            if end is None:
                no_end.add(m.group(2))  # none further on either
            at = end or at
    return "\n".join(kept)


def rough_chains(text, powershell):
    """The chains in `text` split without regard for quotes, for a command read_chains cannot parse (an
    unbalanced quote such as `echo don't`). The hook fails closed: a command that starts with a
    kill by name or a delete still blocks."""
    import shlex
    chains = []
    for part in re.split(r"&&|\|\||[;&\n]", text):
        commands = []
        for piece in re.split(r"[|(){}]" if powershell else r"[|(){}`]", part):
            try:
                commands.append(shlex.split(piece))
            except ValueError:
                commands.append(piece.split())
        chains.append([c for c in commands if c])
    return [c for c in chains if c]


def read_chains(text, powershell, heredoc_body=False, scope=()):
    """The command line as chains (split on `;`, `&&`, `||`, `&` and new lines), each a list of Commands (split on pipes,
    brackets and the braces of a block). Quoted text is part of its word, so a commit message is
    one word. So is the body of a heredoc, at the end of its command, and a PowerShell here-string. A `$( ... )` or a
    backtick command, also in double quotes, and a `<( ... )` is a command of its own, and leaves `$()` in the word around
    it, and is in the `filled_by` of the command around it. Comments are left out. With `heredoc_body`, `text` is the body of a
    heredoc whose end marker has no quotes:
    one text, in which the shell runs only `$( ... )` and backticks. A word filled in outside quotes is a Bare. Raises
    ValueError when a quote is left open, or for more than MOST_BRACKETS open brackets."""
    found, chain, words, word = [], [], Command(scope=scope), None  # `word`: the live form of the word that is being read
    bare = False  # the shell fills in a part of this word outside quotes
    redirect = ""  # the redirect whose file the next word is, or `<<<`
    piped = False  # the last thing read is a pipe: the pipeline goes on, also on the next line
    latest = None  # the last command that ended, an empty one for a block or a bracket
    groups = 0  # how many brackets were opened
    heredocs = []  # those whose body starts at the next line: the end marker, and the words of the command
    no_end = set()  # the end markers that do not stand further on
    here_ends = {q: text.rfind(f"\n{q}@") for q in "'\""} if powershell else {}  # where the last here-string of each kind ends
    stack = []  # what is open: a quote, a bracket, or a command in a word with the words around it
    if heredoc_body:
        stack, word = [("<<",)], ""
    escape = "`" if powershell else "\\"

    def end_word():
        nonlocal word, redirect, bare
        if word is not None:
            if redirect == "<<<":
                words.append(Given.of(word))
            elif redirect and not (redirect[-1] == "&" and re.fullmatch(r"\d*-?", word)):  # `2>&1` names no file
                (words.writes if ">" in redirect else words.reads).append(Word.of(word))
            elif not redirect:
                words.append((Bare if bare else Word).of(word))
            word, redirect = None, ""
        bare = False

    def end_command():
        """Ends the command, and returns it when there is one."""
        nonlocal words, redirect, piped, latest
        end_word()
        ended = words
        if not ended and ended.writes:  # `> file` alone, or after a block
            ended.append(Word.of(":"))
        if ended:
            chain.append(ended)
            latest = ended
        words, redirect, piped = Command(scope=scope), "", False
        return ended

    def end_chain():
        nonlocal chain
        end_command()
        if chain:
            found.append(chain)
        chain = []

    i = 0
    while i < len(text):
        if len(scope) > MOST_BRACKETS:
            raise ValueError("too many open brackets")
        ch, two, step = text[i], text[i:i + 2], 1
        top = stack[-1][0] if stack else ""
        in_text = top in ("'", "$'") or top in ('"', "<<") and not (ch == "{" and word[-1:] == "$")
        if in_text and (run := ORDINARY[top].match(text, i)):
            word, step = word + run.group().translate(QUOTED), run.end() - i
        elif top == "'" or top == "$'":
            if ch == "'":
                stack.pop()
            elif ch == "\\" and top == "$'":  # what `\x6d` or `\155` stands for is not read: it counts as filled in
                after = text[i + 1:i + 2]
                word, step = word + ({"n": "\n", "t": "\t"}.get(after) or
                                     ("$" + after if after.isalnum() else after.translate(QUOTED))), 2
        elif ch == escape:
            line_end = re.compile(r"\r?\n").match(text, i + 1)
            after = text[i + 1:i + 2]
            if line_end:  # the command goes on with the next line
                step = line_end.end() - i
                if powershell and top not in ('"', "<<"):  # in a here-string the text goes on
                    end_word()
            elif top in ('"', "<<") and not powershell and after not in ('"', "\\", "$", "`"):
                word += ch
            else:
                after = {"n": "\n", "r": "\r", "t": "\t", "u": "$u"}.get(after, after.translate(QUOTED)) if powershell \
                    else after.translate(QUOTED)
                word, step = (word or "") + after, 2
        elif ch == "`":  # Bash's: in PowerShell it is the escape
            inside = BACKTICKS.match(text, i)
            if not inside:
                raise ValueError("a backtick is left open")
            groups += 1
            chain += [c for found_there in read_chains(re.sub(r"\\([`\\$])", r"\1", inside.group(1)), False, scope=(*scope, groups))
                      for c in found_there]
            word, bare, step = (word or "") + "$()", bare or top not in ('"', "<<"), inside.end() - i
        elif two == "$(" or (two in ("<(", ">(") and not powershell and top not in ('"', "<<")) or (
                ch == "(" and powershell and top != '"' and word in (None, "@")
                and any(GIT.fullmatch(program(w)) or program(w) in ("gh", "start-process", "saps", "start") for w in words)):
            # PowerShell also runs the brackets in `git branch -D (...)` and `@(...)`: the rest of the line still belongs to git
            step = 1 if ch == "(" else 2
            stack.append(("$(", words, word or "", redirect, bare or top not in ('"', "<<"), piped, scope, len(chain)))
            groups += 1
            scope += (groups,)
            words, word, redirect, bare, piped = Command(scope=scope), None, "", False, False
        elif ch == ")" and top == "$(":
            end_command()
            _, words, word, redirect, bare, piped, scope, before = stack.pop()
            words.filled_by.append(chain[before:])
            word += "$()"
        elif ch == '"' and top != "<<":
            word = word or ""
            if top == '"':
                stack.pop()
            else:
                stack.append((ch,))
        elif top in ('"', "<<"):
            word += ch if ch == "$" or (ch == "{" and word[-1:] == "$") else AS_QUOTED.get(ch, ch)
        elif ch == "'":
            ansi = not powershell and (word or "").endswith("$")  # Bash's $'...', where a backslash escapes
            word = word[:-1] if ansi else word or ""
            stack.append(("$'" if ansi else ch,))
        elif ch in " \t\r":
            end_word()
        elif powershell and two == "<#":
            close = text.find("#>", i)
            step = (close + 2 if close > 0 else len(text)) - i
        elif ch == "#" and word is None:
            close = text.find("\n", i)
            step = (close if close > 0 else len(text)) - i
        elif not powershell and top != "((" and (heredoc := HEREDOC.match(text, i)):  # in `$((1<<n))` it is a shift
            end_word()
            heredocs.append((heredoc.group(2), words, not re.search(r"""['"\\]""", heredoc.group())))
            step = heredoc.end() - i
        elif powershell and word is None and here_ends.get(text[i + 1:i + 2], 0) > i and (here_string := HERE_STRING.match(text, i)):
            word, step = here_string.group(2), here_string.end() - i
            if here_string.group(1) == "'":
                word = word.translate(QUOTED)
            else:
                try:
                    groups += 1
                    found += read_chains(word, True, True, (*scope, groups))
                except ValueError:
                    pass
        elif text.startswith("<<<", i):  # the text after it is what the command reads
            end_word()
            redirect, step = "<<<", 3
        elif (ch in "<>" or two == "&>") and top != "((":  # in `$((a > b))` it compares
            if re.fullmatch(r"\d+|\*", word or ""):  # the stream number of `2>`
                word = None
            end_word()
            redirect = REDIRECT.match(text, i).group()
            step = len(redirect)
        elif ch in ";&\n" or two == "||":
            if any(entry[0] == "$(" for entry in stack):
                end_command()  # what it prints goes to the command around it: `kill $(pgrep x || true)` is one chain
            elif not (ch == "\n" and piped and word is None and not words):
                end_chain()
            step = 2 if two == "||" else 1
            for marker, command, runs_commands in heredocs if ch == "\n" else ():
                close = marker not in no_end and re.compile(rf"^[ \t]*{marker}[ \t\r]*$\n?", re.MULTILINE).search(text, i + step)
                if not close:
                    no_end.add(marker)
                else:
                    body = text[i + step:close.start()]
                    if command:
                        command.append(Given.of(body if runs_commands else body.translate(QUOTED)))
                    else:  # after a block or a bracket, such as `{ ...; } <<EOF`
                        found.append([Command([Word.of(body.translate(QUOTED))], scope=scope)])
                    if runs_commands:
                        try:
                            found += read_chains(body, False, True, command.scope + (0,))
                        except ValueError:  # an open backtick: the shell refuses it too
                            pass
                    step = close.end() - i
            heredocs = [] if ch == "\n" else heredocs
        elif ch == "|":
            fed = end_command()
            if powershell and not fed and not chain and found:  # its line starts with the pipe: the pipeline of the line before goes on
                chain, fed = found.pop(), latest
            words.fed = fed
            piped, step = True, 2 if two == "|&" else 1
        elif ch in "()":
            end_command()
            latest = Command()
            if ch == "(":  # `<((a))` holds a subshell, no sum
                is_sum = text[i - 1:i] == "(" and text[i - 2:i - 1] not in ("<", ">") and SUM.match(text, i - 1)
                stack.append(("((" if is_sum else ch, scope))
                groups += 1
                scope += (groups,)
            elif top in ("(", "(("):
                scope = stack.pop()[1]
            words.scope = scope
        elif powershell and two == "${":
            close = text.find("}", i)
            step = close + 1 - i if close > 0 else 1
            word, bare = (word or "") + text[i:i + step], True
        elif ch in "{}" and (powershell or (word is None and (text[i + 1:i + 2] or " ") in " \t\r\n;&|()")):
            end_command()  # in Bash a brace is a block's only as a word of its own: `${b}`, `{a,b}` and `@{1}` are not
            latest = Command()
        else:
            run = ORDINARY[""].match(text, i)  # a long text takes too long one character at a time
            word, bare, step = (word or "") + (run.group() if run else ch), bare or ch in "${", run.end() - i if run else 1
        i += step
    if any(entry[0] not in ("(", "((", "<<") for entry in stack):
        raise ValueError("a quote is left open")
    end_chain()
    return found


def bare_command(words):
    """`words` without what comes before the program: variable settings, PREFIXES such as `sudo` and `env` with
    their options, `timeout` with its duration, `cmd /c`, keywords such as `then` or `!`, and the `$p in` of a
    PowerShell `foreach ($p in Get-Process app)`."""
    words = list(words)
    while words:
        first = words[0].lower()
        if re.match(r"^\w+=", words[0]) or first in KEYWORDS:
            words = words[1:]
        elif first.startswith("$") and len(words) > 2 and words[1].lower() == "in":
            words = words[2:]
        elif (prefix := program(first)) in PREFIXES:
            words = words[1:]
            while words and words[0].startswith("-"):
                words = words[2:] if words[0] in PREFIXES[prefix] else words[1:]
            if prefix == "timeout" and words:
                words = words[1:]  # the duration
        elif first in ("cmd", "cmd.exe") and len(words) > 1 and words[1].lower() in ("/c", "//c"):
            words = words[2:]
        else:
            break
    return words


# `command -v x` and `command -V x` only say where `x` is: the start of one, where a command starts
LOOKUP = re.compile(r"((?:^|[;&\n]|\b(?:if|then|elif|else|while|until|do)\b|!)[ \t]*)command[ \t]+-[vV](?=[ \t])")
# What can hand the output of a lookup on to be run, after NO_OUTPUT is taken out: a pipe, a redirect, a substitution
HANDS_ON = re.compile(r"[|<>`]|\$\(")
NO_OUTPUT = re.compile(r"\|\||\d?>&\d|(?:&|\d)?>>?[ \t]*/dev/null\b")


def without_lookups(command):
    """A Bash `command` with each `command -v` or `-V` read as `echo`, so that a guard does not take the name after it for
    a program that runs. Unchanged when something in it can run what a lookup says: `"$(command -v rm)" -rf x` runs rm."""
    return command if HANDS_ON.search(NO_OUTPUT.sub(" ", command)) else LOOKUP.sub(r"\1echo", command)


def handed_on(name, args):
    """The commands that `xargs`, `parallel` or each `-exec` of a `find` starts. The words they add are only known when they run,
    and each word they fill in has `added` set."""
    def filled(word, *marks):
        live = getattr(word, "live", word)
        for mark in marks:
            live = live.replace(mark, "$()")
        out = (type(word) if isinstance(word, Word) else Word).of(live)
        out.added = live != getattr(word, "live", word)
        return out

    if name == "find":
        found = []
        for i, a in enumerate(args):
            if a in ("-exec", "-execdir", "-ok", "-okdir"):
                end = next((n for n in range(i, len(args)) if args[n] == ";" or args[n] == "+" and args[n - 1] == "{}"), len(args))
                found.append([filled(w, "\ue07b}", "{}") for w in args[i + 1:end]])
        return found
    k, replace, one = 0, "{}" if name == "parallel" else None, False
    while k < len(args) and args[k].startswith("-"):
        flag = re.sub(r"^-[0rtpxo]+(?=[a-zA-Z])", "-", args[k])  # `-rn 1` is `-r -n 1`
        # `one`: each command gets one word. The last option that says how many counts, and any option not known here unsets it
        if count := re.fullmatch(r"-n(\d*)|--max-args(?:=(\d*))?", flag):
            one = (count[1] or count[2] or "".join(map(str, args[k + 1:k + 2]))) == "1"
        elif not re.fullmatch(r"-[0rt]+|-P\d*|--null|--max-procs(?:=\d+)?", flag):
            one = False
        if m := re.match(r"-[Ii](.*)", flag):
            replace = m[1] or (args[k + 1] if flag[1] == "I" and k + 1 < len(args) else "{}")
        k += 2 if flag in XARGS_VALUES else 1
    words = args[k:]
    if replace and any(replace in w for w in words):
        return [[filled(w, Word.of(replace).translate({ord("{"): "\ue07b"}), replace) for w in words]]
    if not words:
        return []
    more = Bare.of("$()")
    more.added = one  # else `xargs` adds several words to one command, and the first can be `+n`
    return [[*words, more]]


# A group of short flags of a POSIX shell that leaves `-n` in force: `i` runs the script anyway, `o` and `O` take a value
NOEXEC_FLAGS = re.compile(r"-[a-hj-np-zA-NP-Z]+")
ALL_ITEMS = re.compile(r"\$@|\$\{!?(?:@|\w+\[@\])")  # more than one word, also inside quotes: `"$@"`, `"${a[@]:1}"`


def only_checks(name, args):
    """True for `bash -n x.sh`, which reads the script and runs nothing. Only when the guard is sure: every option before the
    script is a group of short flags that keeps `-n` in force, and one of them holds `n`. So `+n`, `+o noexec`, `-in`,
    `--rcfile` and `-norc` make it False."""
    if SHELLS.get(name) is not False:
        return False
    checks, k = False, 0
    while k < len(args) and args[k][:1] in ("-", "+") and args[k] not in ("-", "--"):
        if not NOEXEC_FLAGS.fullmatch(args[k]):
            return False
        checks = checks or "n" in args[k]
        k += 1
    k += args[k:k + 1] in (["-"], ["--"])
    script = args[k:k + 1]
    # A word that the shell fills in can be `+n`, which turns the check off for a script after it. A file that `xargs` or
    # `find` adds is one file.
    if script and filled(script[0]) and (args[k + 1:] or isinstance(script[0], Bare) and not getattr(script[0], "added", False)
                                         or ALL_ITEMS.search(script[0])):  # as written: `live` hides a quoted `[@]`
        return False
    return checks


def program(word):
    """The name of the program `word` starts: `C:/x/Git.exe` is `git`."""
    return re.split(r"[\\/]", word)[-1].lower().removesuffix(".exe")


def after_setting(words):
    """`words` of a PowerShell command without the `$said =` before it."""
    setting = PS_SETTING.match(words[0])
    if setting and setting.group(1):  # `$said=git ...`
        return [w for w in (words[0][setting.end():], *words[1:]) if w]
    return words[2:] if setting and words[1:2] in (["="], ["+="]) else words


def native_path(path):
    """A Git Bash path such as `/c/Dev/X` as `C:/Dev/X` on Windows. A hook runs as a Windows
    process, which cannot use a Git Bash path as a working folder: every git check would fail
    and block a removal that loses nothing. `/tmp/../c/Dev` is `C:/Dev` too."""
    if os.name == "nt" and path and path.startswith("/") and "/.." in path:
        path = posixpath.normpath(path)
    m = re.match(r"^/([a-zA-Z])(/.*)?$", path or "")
    if os.name != "nt" or not m:
        return path
    return f"{m.group(1).upper()}:{m.group(2) or '/'}"


# --- what one shell knows while a guard follows its commands in order ---

UNKNOWN = "<a folder the guard cannot read>"  # where a command is after `cd "$X"` or `cd -`
# A word that is filled in when the command runs: a variable, `$( … )`, a backtick, `{a,b}` or a file pattern
FILLED = re.compile(r"\$[\w{(@*#?!$-]|`|[*?]|\[\]?(?>[^\]]{1,255})\]|" + BRACES)
CD_COMMANDS = ("cd", "pushd", "chdir", "set-location", "sl", "push-location")


def filled(word):
    """True when a part of the word is only known when the command runs."""
    return bool(FILLED.search(getattr(word, "live", word)))


def joined(words):
    return Word.of(" ".join(getattr(w, "live", w) for w in words))


# Commands that give a variable a value, and PowerShell's options that do
SETTERS = {"for", "select", "read", "mapfile", "readarray", "printf", "getopts", "declare", "typeset", "local", "export", "readonly",
           "unset", "let", "set-variable", "sv", "new-variable", "nv", "set-item", "remove-variable", "param"}
PS_SETS = re.compile(r"-(?:ov|outvariable|pv|pipelinevariable|ev|errorvariable|iv|wv|\w+variable)|\[ref\].*", re.I)
CHANGES_BY_ITSELF = ("PWD", "OLDPWD", "RANDOM", "SECONDS", "LINENO", "REPLY", "_")  # not from the environment


class Shell:
    """What one shell knows while the guard reads its text: the variables that hold plain text, and the files that the command
    has written so far (None for one whose text the guard does not know). `ps1`: the text is a PowerShell script file."""

    ps1 = False

    def __init__(self, powershell, in_file=False):
        self.powershell, self.in_file, self.written = powershell, in_file, {}
        self.harmless = set()  # the python and node files read already, for a command that starts one many times
        self.values, self.set, self.one_word = {}, [], set()  # `set`: a name for each place that gives it a value

    def note_setters(self, commands):
        """Reads which variables the commands of a text set. The value of one is known only when one place sets it."""
        for c in commands:
            live = [getattr(w, "live", w) for w in c]
            if self.powershell:
                if "in" in live[1:2]:
                    names = re.findall(r"\$(\w+)", live[0])
                else:
                    until = next((i for i, w in enumerate(live) if re.search(r"^\$[^=]*=|^[-+*/%?]*=$", w)), None)
                    names = [] if until is None else re.findall(r"\$((?:env:)?\w+)", " ".join(live[:until] + [live[until].split("=")[0]]))
                if program(c[0]) in SETTERS or any(PS_SETS.fullmatch(w) for w in live):
                    names += [w.lstrip("$+").split("=")[0] for w in live[1:]]
                self.set += [n.lower() for n in names]
                continue
            name = program(c[0])
            sets = name in SETTERS and name != "printf"
            if name in ("for", "select", "printf"):
                self.set += live[1:2] if name != "printf" else [live[i + 1] for i, w in enumerate(live[:-1]) if w == "-v"]
                live = []
            for i, w in enumerate(live):
                if m := re.match(r"(\w+)(?:\[[^\]]*\])?\+?=", w):
                    self.set += [m[1]]
                elif sets and i:
                    self.set += [w]
                self.set += re.findall(r"\$\{(\w+):?=", w)
                if not sets and not re.match(r"\w+(?:\[[^\]]*\])?\+?=", w):
                    break
            if c[0] == "for" and len(c) > 1 and not any(filled(w) or re.search(r"\s", w) for w in c[3:]):
                self.one_word |= {c[1]}

    def value(self, name):
        """The text of the variable as a live word, or None when the guard does not know it."""
        times = self.set.count(name)
        if times > 1 or any("$" in n or "`" in n for n in self.set):
            return None
        if times:
            return self.values.get(name)
        known = os.environ.get(name.removeprefix("env:")) if name.upper() not in CHANGES_BY_ITSELF else None
        return None if known is None or filled(known) else known.replace("\\", "/")

    def learn(self, words):
        """Notes the variables that a command of only settings gives a plain text: `G=git`, `export G=git`, `$g = "git"`."""
        if self.powershell:
            m = re.match(r"\$((?:env:)?\w+)(?:=(.*))?$", getattr(words[0], "live", words[0]), re.I | re.S)
            value = m and (Word.of(m[2]) if m[2] else words[2] if len(words) == 3 and words[1] == "=" else None)
            pairs = [(m[1].lower(), value)] if value else []
        else:
            words = words[1:] if words[0] in ("export", "readonly", "declare", "local") else words
            pairs = [re.match(r"([A-Za-z_]\w*)=(.*)", getattr(w, "live", w), re.S) for w in words]
            pairs = [(m[1], Word.of(m[2])) for m in pairs] if all(pairs) else []
        for name, value in pairs:
            if not filled(value):
                self.values[name] = getattr(value, "live", value)

    def fill(self, words):
        """The words with the known variables filled in. One outside quotes splits on its spaces, as in the shell."""
        pattern = r"\$(?:\{((?:env:)?\w+)\}|((?:env:)?\w+)(?![.\[(]))" if self.powershell else r"\$(?:\{(\w+)\}|([A-Za-z_]\w*))"
        out = []
        for w in words:
            live = getattr(w, "live", w)
            if "$" not in live:
                out.append(w)
                continue

            def value(m):
                known = self.value((m[1] or m[2]).lower() if self.powershell else m[1] or m[2])
                return m[0] if known is None else known
            new = re.sub(pattern, value, live, flags=re.I)
            if not isinstance(w, Bare) or self.powershell:
                out.append(w if new == live else type(w).of(new))
            elif set(re.findall(r"\$\{?(\w*)", new)) <= self.one_word and "$(" not in new and "`" not in new:
                out += [Word.of(x) for x in new.split()]  # a word of the list of a `for`: no spaces, so it stays one word
            else:
                out += [w] if new == live else [(Bare if filled(x) else Word).of(x) for x in new.split()]
        return out


def printed(command, powershell):
    """What a command prints: the heredoc of a `cat`, the text of an `echo`; None when the guard cannot tell."""
    if not command:
        return None
    texts = [w for w in command if isinstance(w, Given)]
    if program(command[0]) == "cat" and texts:
        return texts[-1]
    if program(command[0]) in ("echo", "printf", "write-output"):
        text = joined([w for w in command[1:] if not re.fullmatch(r"-[neE]+", w)])
        return None if re.search(r"\\\w|%", text) else text
    return joined(command) if powershell and len(command) == 1 else None  # `"git push" | iex`


def in_temp(word):
    """A word such as `/tmp/x` with the folder that Git Bash means on Windows: the temp folder."""
    live = getattr(word, "live", word)
    if os.name != "nt" or isinstance(word, Given) or not re.match(r"/tmp(?:/|$)", live) or ".." in live.split("/"):
        return word
    import tempfile
    return type(word).of(tempfile.gettempdir().replace("\\", "/") + live[4:])


def full_path(path, here):
    """The path as the command reads it, or None after a `cd` the guard cannot read."""
    path = native_path(os.path.expanduser(path))
    if not os.path.isabs(path) and here == UNKNOWN:
        return None
    return os.path.normcase(os.path.abspath(os.path.join(here or os.getcwd(), path)))


def moved_to(words, here):
    """The folder a `cd`, `pushd` or `Set-Location` moves to, UNKNOWN when it cannot be read, or None when these words
    are no such command."""
    if not words or program(words[0]) not in CD_COMMANDS or filled(words[0]):
        return UNKNOWN if words and program(words[0]) in ("popd", "pop-location") else None
    target = next((w for w in words[1:] if not re.fullmatch(r"-\w+|/d", w, re.I)), "~")
    if target == "-" or filled(target) or "%" in target or words[1:2] == ["-"]:
        return UNKNOWN
    target = native_path(os.path.expanduser(target))
    if target.startswith(("/", "\\")) and os.name == "nt" or (not os.path.isabs(target) and here == UNKNOWN):
        return UNKNOWN  # another folder of Git Bash, such as /usr, or a folder on the current drive: not read here
    return os.path.normpath(os.path.join(here or os.getcwd(), target))
