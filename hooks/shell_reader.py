"""Reads a shell command line the way the shell does: which programs it starts, with which words, and what the shell fills
in when it runs. The delete guard (check-destructive-git.py) and the autopilot's guard
(scripts/autopilot/hooks/guard.py) share it."""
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
XARGS_VALUES = ("-I", "-n", "--max-args", "-P", "--max-procs", "-L", "-s", "--max-chars", "-d", "--delimiter", "-a",
                "--arg-file", "-E", "--process-slot-var", "-j", "--jobs")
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
                if powershell and top != '"':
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


def handed_on(name, args):
    """The commands that `xargs`, `parallel` or each `-exec` of a `find` starts. The words they add are only known when they run."""
    def filled(word, *marks):
        live = getattr(word, "live", word)
        for mark in marks:
            live = live.replace(mark, "$()")
        return (type(word) if isinstance(word, Word) else Word).of(live)

    if name == "find":
        found = []
        for i, a in enumerate(args):
            if a in ("-exec", "-execdir", "-ok", "-okdir"):
                end = next((n for n in range(i, len(args)) if args[n] == ";" or args[n] == "+" and args[n - 1] == "{}"), len(args))
                found.append([filled(w, "\ue07b}", "{}") for w in args[i + 1:end]])
        return found
    k, replace = 0, "{}" if name == "parallel" else None
    while k < len(args) and args[k].startswith("-"):
        flag = re.sub(r"^-[0rtpxo]+(?=[a-zA-Z])", "-", args[k])  # `-rn 1` is `-r -n 1`
        if m := re.match(r"-[Ii](.*)", flag):
            replace = m[1] or (args[k + 1] if flag[1] == "I" and k + 1 < len(args) else "{}")
        k += 2 if flag in XARGS_VALUES else 1
    words = args[k:]
    if replace and any(replace in w for w in words):
        return [[filled(w, Word.of(replace).translate({ord("{"): "\ue07b"}), replace) for w in words]]
    return [[*words, Bare.of("$()")]] if words else []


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
