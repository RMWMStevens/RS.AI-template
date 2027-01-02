"""PreToolUse check on Bash, PowerShell, Read and Grep: a chat reads no sign-in file and prints no token.

Protected: the private keys and other files in `~/.ssh` (not `*.pub`, `config`, `authorized_keys` or `known_hosts`), gh's
`hosts.yml`, Claude Code's `.credentials.json`, Vibe's token files, `~/.aws` (not its `config`), Codex's `auth.json`,
`~/.npmrc` (a project's own `.npmrc` holds settings) and any `.pypirc`. A command may name one only for a program that does
not show what is in it, such as `ls`, `chmod`, `ssh-keygen` or `ssh -i {key}`: every other program is blocked. So are
`gh auth token`, `gh auth status --show-token`, `git credential fill` and a search or copy of a folder that holds one.
`git push` and `gh` go on using them. A web program (`curl`, `wget`, HTTPie, `xh`, PowerShell's web commands) gets no
`file:` URL as an argument.

It reads the command as it is written. A word with a variable is judged with every value the command gives that name, also
one that is set twice or in a nested shell, whatever the order: a harmless command that gives one name several paths, one of
them a sign-in file, is blocked too. In a command that names a sign-in file, `.ssh` or `.aws`, or starts
in one of those folders, a path with a variable that cannot be filled in this way (an array item, `${f%.pub}`, a name that `read` sets,
more than 32 values for one name, 500 characters for one value or 128 readings of one word) is blocked whatever it holds.

What a `$( … )` prints, or what `xargs` reads from a pipe, a heredoc or `<<<`, is read as a sign-in file when a command
there names one, or lists a folder that holds one. Not seen: backticks, a list that a file holds, `tar -T -`, a PowerShell
pipe, a name that a program makes up while it runs (`Join-Path`), or a program that reads one by itself. It keeps a chat
from reading a secret by habit or on the word of a text; it is no sandbox.

Exit 0 allows the call; exit 2 blocks it, with the reason on stderr. A crash exits 1, which `onFailure: block` turns into a
block.
"""
import fnmatch
import glob
import itertools
import json
import os
import re
import sys

RS_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Only such a call is read: the reader of commands costs time and this runs before every shell call
MAY_NAME = re.compile(r"ssh|id_|hosts|cred|oauth|oidc|token|vibe|claude|codex|npmrc|pypirc|\.aws|\.env|\.config|appdata|~|"
                      r"\$\{?home|\$env:|%\w+%|\bgh\b|/home\b|/users\b|file:", re.I)
# A URL can spell a path in too many ways to check each one, so a web program gets no `file:` URL as an argument. This
# matches `file:` where a URL can start in a word: at its start or after `=`, `{`, `,` or `:`. No option is read, so data
# or a header value of that form is refused too
FILE_URL = re.compile(r"(?:^\s*|[={,:}])file:(?!\s|$)", re.I)
SHORT_READ = re.compile(r"\$\(\s*<\s*([^\s<>|;&)]+)\s*\)")
SSH_OPEN = re.compile(r".*\.pub|config|authorized_keys.*|.*known[_-]hosts.*", re.I)
VIBE_FILES = (".env", "oidc_tokens.json", "oidc_tokens.sealed.json", "mcp_oauth_tokens.json")
# They show nothing of a file's content
HARMLESS = {"ls", "dir", "get-childitem", "gci", "test-path", "get-item", "get-acl", "icacls", "stat", "chmod", "chown", "test",
            "[", "[[", "cd", "pushd", "set-location", "mkdir", "new-item", "echo", "printf", "write-output", "write-host", "rm",
            "remove-item", "ssh-add", "ssh-keygen", "export", "declare", "local", "readonly",  # a later `$name` is read
            "basename", "dirname", "readlink", "realpath"}  # they print a path, not the file
LISTERS = {"find", "fd", "fdfind", "rg", "tree", "du"}  # what they print names the files below a folder
SSH_PROGRAMS = {"ssh", "scp", "sftp", "ssh-copy-id"}  # they use the key that `-i` or `-o IdentityFile=` names
FILTER_FLAG = re.compile(r"-[A-Za-z]*[gf]|(?i:--?(?:inc|exc)[a-z-]*)|--(?:i?glob|file|ignore-file|file-search-regex)")  # its value: files
KEY_FLAG = re.compile(r"-[346AaBCfGgKkMNnOpqRrsTtVvXxYy]*i(.*)")  # flags that take no value may come first: `-vi`
# `-F` names a config file, and ssh prints the lines of it that it cannot read: its path is checked, also `-F{path}`
CONFIG_FLAG = re.compile(r"-[346AaBCfGgKkMNnOpqRrsTtVvXxYy]*F(.+)")
SEARCHERS = {"grep", "egrep", "fgrep", "rg", "ag", "ack", "select-string"}
PACKERS = {"tar", "zip", "7z", "rsync", "robocopy", "xcopy", "compress-archive"}
# A protected file named in the text of a script that the command holds
IN_SCRIPT = re.compile(r"\.ssh\W{1,12}id_|\.config\W{1,12}gh\W{1,12}hosts|GitHub CLI\W{1,12}hosts|\.credentials\.json|"
                       r"oidc_tokens|mcp_oauth_tokens|\.vibe\W{1,12}\.env|(?<!\w)\.aws\W{1,12}(?:credentials|sso|cli)\b|"
                       r"\.codex\W{1,12}auth\.json|\.pypirc\b|"
                       r"(?:~|\bhome\b|\bhomedir\b|USERPROFILE|(?:/home|\busers)[\\/]+[\w.-]+|/root)\W{1,12}\.npmrc\b", re.I)
# A variable in a word: `$d`, `$env:d`, `${d}`, `${d[0]}`, and `${d:-x}` and the like, with `x` as group 2
SCOPE = r"(?:(?:env|global|script|local|private):)?"  # PowerShell's `$global:d`
REFERENCE = re.compile(rf"\$(?:\{{{SCOPE}(\w+)(?:\[[^\]]*\])?(?::?[-=+?]((?:[^{{}}]|\$\{{\w+\}})*))?\}}|{SCOPE}(\w+))", re.I)
ASSIGNED = re.compile(r"([A-Za-z_]\w*)(?:\[[^\]]*\])?(\+?)=(.*)", re.S)  # `d=x`, `d+=x`
PS_ASSIGNED = re.compile(rf"(?:\[[\w.\[\]]+\])?\${SCOPE}(\w+)(\+?=)?(.*)", re.I | re.S)  # `$d=x`, `[string]$d` before a word `=`
DEFAULTED = re.compile(r"\$\{(\w+):?=((?:[^{}]|\$\{\w+\})*)\}")  # `${d:=x}` also sets `d`
PS_NAMED = {"set-variable", "sv", "new-variable", "nv", "set-item"}
MOST_VALUES, MOST_SPELLINGS, LONGEST = 32, 128, 500  # per name, per word, and of one value
# A command whose text holds one of these names a sign-in file or its folder: a path in it that the guard cannot fill in
# may then be that file
MENTIONS = re.compile(r"\.ssh\b|\bid_(?:rsa|dsa|ecdsa|ed25519)|\bhosts\.yml|\.credentials\.json|oidc_tokens|mcp_oauth_tokens|"
                      r"\.vibe\W{1,12}\.env|(?<!\w)\.aws(?![\w.-])(?![/\\]config(?![\w.-]))|\.codex\W{1,12}auth\.json|\.pypirc\b|"
                      r"(?:~|\bHOME\}?|USERPROFILE%?|(?:/home|\busers)[\\/]+[\w.-]+|/root)[\"']?[/\\]+\.npmrc\b", re.I)
ADVICE = ("A chat reads no key or token: let the program that owns it use it (`git push`, `gh`, `ssh -i`), or ask me to run "
          "this myself.")


def home(*parts):
    return os.path.join(os.path.expanduser("~"), *parts)


def real(path):
    return os.path.normcase(os.path.realpath(path))


def gh_folders():
    xdg, appdata = os.environ.get("XDG_CONFIG_HOME"), os.environ.get("APPDATA")
    found = [os.environ.get("GH_CONFIG_DIR"), xdg and os.path.join(xdg, "gh"), home(".config", "gh"),
             appdata and os.path.join(appdata, "GitHub CLI")]
    return [real(f) for f in found if f]


def vibe_folder():
    return real(os.environ.get("VIBE_HOME") or home(".vibe"))


def codex_folders():
    return [real(f) for f in (os.environ.get("CODEX_HOME"), home(".codex")) if f]


def key_folders():
    """`~/.ssh` and `~/.aws`: each is a sign-in file as a whole."""
    return real(home(".ssh")), real(home(".aws"))


def protected(path):
    """Whether `path` (absolute) is a sign-in file, or a folder that is one: `~/.ssh`, `~/.aws` and gh's."""
    for full in (os.path.normcase(os.path.normpath(path)), real(path)):
        folder, name = os.path.split(full)
        name = name.lower()
        ssh, aws = key_folders()
        if full in (ssh, aws) or (full in gh_folders() and os.path.isfile(os.path.join(full, "hosts.yml"))):
            return True
        if full.startswith(ssh + os.sep) and not SSH_OPEN.fullmatch(name) and (name.startswith("id_") or os.path.exists(full)):
            return True
        # `config` holds profiles and regions; the rest holds keys and cached tokens
        if full.startswith(aws + os.sep) and full != os.path.join(aws, "config") \
                and (name == "credentials" or os.path.exists(full)):
            return True
        if name in (".npmrc", ".pypirc") and real(folder) == real(home()):
            return True
        if name == ".pypirc" and os.path.isfile(full):  # only one that is there: `grep .pypirc .` names no file
            return True
        if name == "auth.json" and folder in codex_folders():
            return True
        if name == "hosts.yml" and folder in gh_folders():
            return True
        claude = os.environ.get("CLAUDE_CONFIG_DIR")
        if name == ".credentials.json" and (os.path.basename(folder).lower().startswith(".claude")
                                            or (claude and folder == real(claude))):
            return True
        if name in VIBE_FILES and folder == vibe_folder():
            return True
    return False


def secrets():
    """The sign-in files that are there."""
    claude = os.environ.get("CLAUDE_CONFIG_DIR")
    found = [*glob.glob(home(".ssh", "**", "*"), recursive=True), *(os.path.join(f, "hosts.yml") for f in gh_folders()),
             *glob.glob(home(".aws", "**", "*"), recursive=True), home(".npmrc"), home(".pypirc"),
             *(os.path.join(f, "auth.json") for f in codex_folders()),
             *glob.glob(home(".claude*", ".credentials.json")),
             *([os.path.join(claude, ".credentials.json")] if claude else []),
             *(os.path.join(vibe_folder(), name) for name in VIBE_FILES)]
    return [real(f) for f in found if os.path.isfile(f) and protected(f)]


def holds_secret(folder):
    """The first sign-in file inside `folder`, or None."""
    if not os.path.isdir(folder):
        return None
    inside = real(folder).rstrip(os.sep) + os.sep
    return next((f for f in secrets() if f.startswith(inside)), None)


def expand(word):
    """The word with its variables and `~` filled in, as the shell of the chat would."""
    word = re.sub(r"\$env:(\w+)", lambda m: os.environ.get(m[1], m[0]), word, flags=re.I)
    word = re.sub(r"\$\{HOME\}|\$HOME\b", lambda m: os.path.expanduser("~"), word, flags=re.I)
    return os.path.expanduser(os.path.expandvars(word))


def braces(word):
    """Each word that the brace lists (`{a,b}`) of the word stand for, a few hundred at most."""
    words = [word]
    while len(words) < 200 and (found := re.search(r"\{([^{}]*,[^{}]*)\}", words[0])):
        first = words.pop(0)
        words += [first[:found.start()] + item + first[found.end():] for item in found[1].split(",")]
    return words


def paths(word, here, full_path):
    """Each file that the word of a command may name: as it is, or after `=`, `@` or `<`, each word of a brace list and
    each match of a glob."""
    words = braces(word.strip("\"'"))
    words += [w.partition(":")[2] for w in words if w.startswith("-")]  # PowerShell's `-Path:value`
    texts = {t for w in words
             for t in (w, w.partition("=")[2], w.rpartition("=")[2], w.partition("@")[2], w.partition("@<")[2])}
    for text in texts:
        text = text.lstrip("@<").removeprefix("file://")
        text = re.sub(r"^/+(?=[A-Za-z]:)", "", text)  # `/C:/x`, as a file URL writes a drive
        if not text or text.startswith("-") or "\n" in text or len(text) > 500:
            continue
        full = full_path(expand(text), here)
        if full:
            yield full
            if any(c in full for c in "*?["):
                yield from glob.glob(full)[:200]


def token_command(part, gh_parts):
    """Why the command prints a token, or None."""
    if (args := part.at("gh")) is not None:
        group, sub, rest = gh_parts(args)
        if group == "auth" and (sub in ("token", "git-credential")
                                or any(a.split("=")[0] in ("-t", "--show-token") for a in rest)):
            return f"gh auth {sub}"
        if group == "config" and sub == "get" and any("token" in a for a in rest):
            return "gh config get oauth_token"
    if (args := part.at("git")) is not None:
        from shell_reader import GIT_VALUE_OPTIONS
        while args and args[0].startswith("-"):
            args = args[2 if args[0] in GIT_VALUE_OPTIONS else 1:]
        if args[:1] and (args[0].startswith("credential")) and ({"fill", "get"} & set(args[1:])):
            return f"git {args[0]}"
    if part.name.startswith("git-credential") and "get" in part.words:
        return part.name
    return None


def flagged(words, *names):
    """Whether a short flag group holds one of the letters, or a long flag is one of the names."""
    letters = "".join(n for n in names if len(n) == 1)
    return any(w.lower() in names if w.startswith("--") else
               w.startswith("-") and (w.lower()[1:] in names or bool(set(w[1:]) & set(letters))) for w in words)


def reads_folders(part):
    """Whether the program reads every file of a folder that it gets."""
    name, args = part.name, part.words[1:]
    if name in PACKERS or name in ("rg", "ag", "ack"):
        return True
    if name in ("cp", "scp", "grep", "egrep", "fgrep"):
        return flagged(args, "r", "R", "a", "--recursive", "--archive", "--dereference-recursive")
    if name in ("copy-item", "cpi", "copy", "select-string"):
        return any(a.lower().startswith("-r") for a in args)
    return name == "find" and any(a in ("-exec", "-execdir", "-ok") for a in args)


def without_key_options(words):
    """The words of an ssh program without the files that it only signs in with."""
    kept, skip = [], False
    for i, word in enumerate(words):
        if skip:
            skip = False
        elif key := KEY_FLAG.fullmatch(word):  # `-i key`, `-ikey`, `-vi key`
            skip = not key[1]
        elif word == "-o" and words[i + 1:] and words[i + 1].lower().startswith("identityfile"):
            skip = True
        elif config := CONFIG_FLAG.fullmatch(word):
            kept.append(config[1])
        elif not word.lower().startswith("-oidentityfile"):
            kept.append(word)
    return kept


def keeps_folder(part, args, word):
    """Whether the program may get `~/.ssh` or `~/.aws` itself, as it reads no file in it."""
    if part.name in ("du", "tree", "install"):
        return True
    if part.name == "find":  # only `-name *.pub`, and nothing that turns that around or adds to it
        named = any(a in ("-name", "-iname") and b.endswith(".pub") for a, b in zip(args, args[1:]))
        return named and not reads_folders(part) and not {"!", "-not", "-o", "-or", ","} & set(args)
    if part.name not in ("cp", "mv", "scp", "copy-item", "cpi", "copy", "move-item", "move", "mi"):
        return False
    destination = [i for i, a in enumerate(args) if a.lower().startswith("-des")]
    if destination:  # PowerShell's `-Destination <folder>`
        return args[destination[0] + 1:destination[0] + 2] == [word] and args.count(word) == 1
    if part.name in ("cp", "mv") and (flagged(args, "t") or any(a.startswith("--t") for a in args)):
        return False  # `--target-directory`: the last word is a source then
    return word == args[-1] and len([a for a in args if not a.startswith("-")]) > 1


def near_secrets(folder):
    """Whether a command that runs in `folder` can name a sign-in file without saying where it is: the folder is my home
    folder, one above it, or a hidden one of it."""
    folder, mine = real(folder).rstrip(os.sep), real(os.path.expanduser("~"))
    return (mine + os.sep).startswith(folder + os.sep) or folder.startswith(mine + os.sep + ".")


def assigned(part):
    """Each (name, whether it adds to the value, value) that the words of a command give a variable."""
    words = [str(w) for w in part.whole]
    for word in words:
        for name, value in DEFAULTED.findall(word):
            yield name, "", value
    for k, word in enumerate(words):
        if m := ASSIGNED.fullmatch(word):
            yield m[1], m[2], m[3]
        elif word.startswith(("$", "[")) and (m := PS_ASSIGNED.fullmatch(word)):
            operator, rest = m[2], words[k + 1:]
            if not operator and rest[:1] in (["="], ["+="]):
                operator, rest = rest[0], rest[1:]
            if operator:  # `"$HOME" + "/x"`: each word, and all of them put together
                values = [v for v in (m[3], *rest) if v and v != "+"]
                for value in (*values, "".join(values)):
                    yield m[1], operator.rstrip("="), value
    lead = [w.lower() for w in words]
    if "for" in lead[:2] or "select" in lead[:2]:
        at = lead.index("for" if "for" in lead else "select")
        for value in words[at + 3:] if lead[at + 2:at + 3] == ["in"] else ():
            yield words[at + 1], "", value
    if lead[1:2] == ["in"] and words[0].startswith("$"):  # PowerShell's `foreach ($d in a, b)`
        for value in (v for word in words[2:] for v in (word.rstrip(","), *word.split(","))):  # a quoted name can hold one
            yield words[0][1:], "", value
    if "printf" in lead and "-v" in words[:-1]:
        at = words.index("-v")
        for value in (*words[at + 2:], "".join(words[at + 3:])):
            yield words[at + 1], "", value
    if "read" in lead:
        for name in words[lead.index("read") + 1:]:
            for text in part.given:
                for value in (str(text).strip(), *str(text).split()):
                    yield name, "", value
    if lead and lead[0] in PS_NAMED:
        named = [w for w in words[1:] if not w.startswith("-")]
        if len(named) > 1:
            yield named[0].removeprefix("env:"), "", named[1]


def variants(text, values):
    """`text` itself, and what it reads with each of the `values` of a variable in it, or the default in its braces."""
    choices, end = [], 0
    for m in REFERENCE.finditer(text):
        default = variants(m[2], values) if m[2] is not None else ()
        choices += [[text[end:m.start()]], [m[0], *values.get((m[1] or m[3]).lower(), ()), *default]]
        end = m.end()
    if not choices:
        return [text]
    return ["".join(c) for c in itertools.islice(itertools.product(*choices, [text[end:]]), MOST_SPELLINGS)]


def values_of(parts, filled={}):
    """(values, cut): every value that the commands of `parts` give each variable, in lower case, and the names of which not
    every value is in there. The order of the commands and the shell they run in are left out: a name stands for all of them.
    `filled`: what the `$()` of a part may stand for (`named_by`), by its `id`."""
    found, values, cut = [], {}, set()
    for part in parts:
        for name, adds, value in assigned(part):
            found.append((name, adds, value))
            found += [(name, adds, value.replace("$()", path)) for path in filled.get(id(part), ()) if "$()" in value]
    for _ in range(2):  # a value may hold a name that gets its own further on
        for name, adds, value in found:
            new = variants(value, values)
            known = values.setdefault(name.lower(), {})  # its keys keep their order
            for text in [old + v for old in known for v in new] + new if adds else new:
                if len(known) < MOST_VALUES and len(text) <= LONGEST:
                    known[text] = None
                elif text not in known:
                    cut.add(name.lower())
    return values, cut


def untold(word, values, cut):
    """True for a word that is a path with a variable the guard cannot fill in: one that nothing in the command gives a value
    (`read`, `mapfile`), an array item, an expansion such as `${f%.pub}`, a PowerShell format or array, or a name with more
    values than the limits."""
    live = str(getattr(word, "live", word))  # without a `$` that quotes keep as text
    if live == "@":  # what the reader puts for a variable that holds `@(…)`
        return True
    if not (live.startswith(("$", "~")) or re.search(r"[\\/]", live) and not any(c.isspace() for c in live)):
        return False
    spellings_of_word = 1
    for at in (m.start() for m in re.finditer(r"\$(?=[\w{!@*])", live)):
        m = REFERENCE.match(live, at)
        if not m or "[" in m[0]:
            return True
        name = (m[1] or m[3]).lower()
        if m[2] is not None:  # `${d:-x}` has its default
            continue
        given = values.get(name, ())
        if name in cut or any(re.search(r"\{\d", v) for v in given):
            return True
        if not any(v.strip("()@\"' ") for v in given) and name not in {"home", "userprofile"} \
                and (name == "_" or name not in {key.lower() for key in os.environ}):
            return True
        spellings_of_word *= 1 + len(given)
    return spellings_of_word > MOST_SPELLINGS


def spellings(word, values, filled=()):
    """The word as it is written, and each way it can read with the values of its variables, as a list of words: a value
    outside quotes can be several words. `filled`: what its `$()` may stand for (`named_by`)."""
    from shell_reader import Bare
    found = [[word], *(text.split() if isinstance(word, Bare) else [text] for text in variants(str(word), values)[1:])]
    return found + [[text.replace("$()", path)] for path in filled for row in found for text in row if "$()" in text]


def found_by_find(args, here, values, full_path):
    """The sign-in files, and folders that are one, that a `find` with these arguments can print: those below a folder it
    starts from that its `-name` and `-path` tests let through. Those tests are left out where `-o`, brackets or a variable
    make them hard to read."""
    k = 0
    while k < len(args) and args[k] in ("-H", "-L", "-P"):
        k += 1
    starts = []
    while k < len(args) and not args[k].startswith(("-", "(", "!")):
        starts.append(args[k])
        k += 1
    tests = args[k:]
    wanted = [] if {"-o", "-or", ",", "("} & set(tests) else [
        (test, pattern.lower()) for before, test, pattern in zip(["", *tests], tests, tests[1:])
        if test in ("-name", "-iname", "-path", "-ipath", "-wholename") and before not in ("!", "-not") and "$" not in pattern]
    for start in starts or ["."]:
        for text in (t for spelling in spellings(start, values) for t in spelling):
            for path in paths(text, here, full_path):
                if not os.path.isdir(path):
                    if protected(path):
                        yield path
                    continue
                top = real(path)
                files = [f for f in secrets() if f.startswith(top.rstrip(os.sep) + os.sep)]
                folders = [f for f in dict.fromkeys([top, *map(os.path.dirname, files)]) if protected(f)]
                for found in (*files, *folders):
                    # as `find` prints it: the start as it is written, and what lies below
                    printed = expand(str(text)).rstrip("/") + ("" if found == top else "/" + os.path.relpath(found, top))
                    if all(fnmatch.fnmatch((os.path.basename(found) if test.endswith("name") and test != "-wholename"
                                            else printed).lower(), pattern) for test, pattern in wanted):
                        yield found


def named_by(part, values, guard, full_path):
    """The sign-in files, and folders that are one, that a `$()` in the words of `part` may stand for: what a command that
    fills it in names, also further up its pipe, or lists from a folder that holds one (`find`, `fd`, `rg`, `tree`, `du`)."""
    from shell_reader import Given
    found, todo, seen = {}, list(part.sources), set()
    for command, reads_text in todo:  # it grows on the way
        while command:
            if id(command) not in seen:
                seen.add(id(command))
                todo += [(inner, False) for chain in command.filled_by for inner in chain]
                words = guard.bare_command([w for w in command if not isinstance(w, Given)])
                name, args = (guard.program(words[0]), list(words[1:])) if words else ("", [])
                if reads_text:  # `xargs cat <<< f`, and `cat <<E | xargs cat`
                    args += [line for w in command if isinstance(w, Given) for line in w.split()]
                if name == "find":
                    found.update(dict.fromkeys(found_by_find(args, part.here, values, full_path)))
                else:
                    # Without a folder, these list the one they run in
                    if name in LISTERS and not any(os.path.isdir(p) for a in args for p in paths(a, part.here, full_path)) \
                            or name in ("ls", "dir", "get-childitem", "gci") and all(a.startswith("-") for a in args):
                        args.append(".")
                    for word in args:
                        for text in (t for spelling in spellings(word, values) for t in spelling):
                            for path in paths(text, part.here, full_path):
                                if protected(path):
                                    found[path] = None
                                elif name in LISTERS and (inside := holds_secret(path)):
                                    found[inside] = None
            command = command.fed
    return list(found)[:8]


def command_problem(command, powershell, here):
    """Why the command may not run, or None."""
    for folder in ("scripts/autopilot/hooks", "hooks"):
        sys.path.insert(0, os.path.join(RS_ROOT, folder))
    import guard
    from shell_reader import full_path
    scripts = False
    parts = list(guard.parts(command, powershell, here))
    values, cut = values_of(parts)
    filled = {id(p): found for p in parts if p.sources and (found := named_by(p, values, guard, full_path))}
    if filled:
        values, cut = values_of(parts, filled)
    # The command names a sign-in file as written or by a value that is put together, or it starts in `.ssh` or `.aws`
    mentions = any(MENTIONS.search(t) for t in (command, *(v for given in values.values() for v in given))) \
        or (real(here or ".") + os.sep).startswith(tuple(folder + os.sep for folder in key_folders()))

    def files(word, folder, stands_for):
        return (p for spelling in spellings(word, values, stands_for) for text in spelling for p in paths(text, folder, full_path))

    def read_of(target, folder, stands_for=()):
        """Why the redirect from `target` may not run, or None."""
        if any(protected(p) for p in files(target, folder, stands_for)):
            return "reads a sign-in file"
        if mentions and untold(target, values, cut):
            return "reads a file the guard cannot fill in, in a command that names a sign-in file"

    for target in SHORT_READ.findall(command):  # `$(< file)`: a command of no words, which the reader leaves out
        if why := read_of(target, here):
            return f"`$(< {target})` {why}"
    for part in parts:
        scripts = scripts or part.inline is not None
        for target in part.reads:  # `< file`, whatever the program
            if why := read_of(target, part.here, filled.get(id(part), ())):
                return f"`< {target}` {why}"
        if not part.words:
            continue
        if found := token_command(part, guard.gh_parts):
            return f"`{found}` prints a token"
        for program in guard.WEB_PROGRAMS:
            if any(FILE_URL.search(t) for a in part.at(program) or () for spelling in spellings(a, values) for t in spelling):
                return (f"`{program}` gets an argument where `file:` stands where a URL can start: first, or after `=`, `{{`, "
                        "`,` or `:`. If you mean a local file, use `cat` or Read. Any other such text goes to the program from a file")
        name, args = part.name, part.words[1:]
        if name in SSH_PROGRAMS:
            args = without_key_options(args)
        # `ssh` opens no file that a word here names, once its key options are out: a filled word is the host or its command
        if mentions and name not in HARMLESS and name != "ssh" and (word := next((w for w in args if untold(w, values, cut)), None)):
            return (f"`{name}` gets `{word}`, which the guard cannot fill in, in a command that names a sign-in file. Write "
                    "the path out")
        for word in args:
            for spelling in spellings(word, values, filled.get(id(part), ())):
                if name in SSH_PROGRAMS:  # a value such as `-i {key}` signs in too
                    spelling = without_key_options(spelling)
                for path in (p for text in spelling for p in paths(text, part.here, full_path)):
                    if name not in HARMLESS and protected(path) \
                            and not (real(path) in key_folders() and keeps_folder(part, args, word)):
                        return f"`{name}` gets a sign-in file: {path}"
                    if reads_folders(part) and (inside := holds_secret(path)):
                        return f"`{name}` reads all of {path}, which holds a sign-in file: {inside}. Name a narrower folder"
        if name in SEARCHERS and reads_folders(part) and (inside := part.here and holds_secret(part.here)):
            # The first word is the pattern, or an option's value: only a folder that is there after it narrows the search
            rest = [i for i, a in enumerate(args) if not a.startswith("-")][1:]
            named = [args[i] for i in rest if not (FILTER_FLAG.fullmatch(args[i - 1])  # `--include *.yml` names no folder
                     or name == "ag" and args[i - 1].startswith("-") and args[i - 1].endswith("G"))]  # nor `ag -G x`
            if not any(glob.glob(full_path(expand(a), part.here) or "") for a in named):
                return f"`{name}` searches the folder it runs in, which holds a sign-in file: {inside}. Name a narrower folder"
    if scripts and (found := IN_SCRIPT.search(command)):
        return f"a script in the command names a sign-in file (`{found[0]}`)"
    return None


def problem(payload):
    tool, data = payload.get("tool_name"), payload.get("tool_input") or {}
    here = payload.get("cwd") or os.getcwd()
    if tool in ("Bash", "PowerShell"):
        command = data.get("command") or ""
        if not (MAY_NAME.search(command) or near_secrets(here)):
            return None
        return command_problem(command, tool == "PowerShell", here)
    if tool == "Read":
        path = expand(data.get("file_path") or "")
        return f"{path} is a sign-in file" if path and protected(os.path.join(here, path)) else None
    if tool == "Grep":
        path = os.path.join(here, expand(data.get("path") or "."))
        if protected(path):
            return f"{path} is or holds a sign-in file"
        if inside := holds_secret(path):
            return f"a search of {path} would read a sign-in file: {inside}. Search a narrower folder"
    return None


def main():
    if why := problem(json.loads(sys.stdin.buffer.read().decode("utf-8"))):
        print(f"BLOCKED: {why}. {ADVICE}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
