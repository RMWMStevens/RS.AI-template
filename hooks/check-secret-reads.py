"""PreToolUse check on Bash, PowerShell, Read and Grep: a chat reads no sign-in file and prints no token.

Protected: the private keys and other files in `~/.ssh` (not `*.pub`, `config`, `authorized_keys` or `known_hosts`), gh's
`hosts.yml`, Claude Code's `.credentials.json` and Vibe's token files. A command may name one only for a program that does
not show what is in it, such as `ls`, `chmod`, `ssh-keygen` or `ssh -i {key}`: every other program is blocked. So are
`gh auth token`, `gh auth status --show-token`, `git credential fill` and a search or copy of a folder that holds one.
`git push` and `gh` go on using them. A web program (`curl`, `wget`, HTTPie, `xh`, PowerShell's web commands) gets no
`file:` URL as an argument.

It reads the command as it is written. Not seen: a file name that a program makes up while it runs, or a program that reads
one by itself. It keeps a chat from reading a secret by habit or on the word of a text; it is no sandbox.

Exit 0 allows the call; exit 2 blocks it, with the reason on stderr. A crash exits 1, which `onFailure: block` turns into a
block.
"""
import glob
import json
import os
import re
import sys

RS_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Only such a call is read: the reader of commands costs time and this runs before every shell call
MAY_NAME = re.compile(r"ssh|id_|hosts|cred|oauth|oidc|token|vibe|claude|\.env|\.config|appdata|~|\$\{?home|\$env:|%\w+%|\bgh\b|"
                      r"/home\b|/users\b|file:", re.I)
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
            "remove-item", "ssh-add", "ssh-keygen", "export", "declare", "local", "readonly"}  # a later `$name` is read
SSH_PROGRAMS = {"ssh", "scp", "sftp", "ssh-copy-id"}  # they use the key that `-i`, `-F` or `-o IdentityFile=` names
FILTER_FLAG = re.compile(r"-[A-Za-z]*[gf]|(?i:--?(?:inc|exc)[a-z-]*)|--(?:i?glob|file|ignore-file|file-search-regex)")  # its value: files
KEY_FLAG = re.compile(r"-[346AaBCfGgKkMNnOpqRrsTtVvXxYy]*[iF](.*)")  # flags that take no value may come first: `-vi`
SEARCHERS = {"grep", "egrep", "fgrep", "rg", "ag", "ack", "select-string"}
PACKERS = {"tar", "zip", "7z", "rsync", "robocopy", "xcopy", "compress-archive"}
# A protected file named in the text of a script that the command holds
IN_SCRIPT = re.compile(r"\.ssh\W{1,12}id_|\.config\W{1,12}gh\W{1,12}hosts|GitHub CLI\W{1,12}hosts|\.credentials\.json|"
                       r"oidc_tokens|mcp_oauth_tokens|\.vibe\W{1,12}\.env", re.I)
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


def protected(path):
    """Whether `path` (absolute) is a sign-in file, or a folder that is one: `~/.ssh` and gh's."""
    for full in (os.path.normcase(os.path.normpath(path)), real(path)):
        folder, name = os.path.split(full)
        name = name.lower()
        ssh = real(home(".ssh"))
        if full == ssh or (full in gh_folders() and os.path.isfile(os.path.join(full, "hosts.yml"))):
            return True
        if full.startswith(ssh + os.sep) and not SSH_OPEN.fullmatch(name) and (name.startswith("id_") or os.path.exists(full)):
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
        while args and args[0].startswith("-"):
            args = args[2 if args[0] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1:]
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
        elif not word.lower().startswith("-oidentityfile"):
            kept.append(word)
    return kept


def keeps_ssh_folder(part, args, word):
    """Whether the program may get `~/.ssh` itself, as it reads no file in it."""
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


def command_problem(command, powershell, here):
    """Why the command may not run, or None."""
    for folder in ("scripts/autopilot/hooks", "hooks"):
        sys.path.insert(0, os.path.join(RS_ROOT, folder))
    import guard
    from shell_reader import full_path
    scripts = False
    for target in SHORT_READ.findall(command):  # `$(< file)`: a command of no words, which the reader leaves out
        if any(protected(p) for p in paths(target, here, full_path)):
            return f"`$(< {target})` reads a sign-in file"
    for part in guard.parts(command, powershell, here):
        scripts = scripts or part.inline is not None
        for target in part.reads:  # `< file`, whatever the program
            if any(protected(p) for p in paths(target, part.here, full_path)):
                return f"`< {target}` reads a sign-in file"
        if not part.words:
            continue
        if found := token_command(part, guard.gh_parts):
            return f"`{found}` prints a token"
        for program in guard.WEB_PROGRAMS:
            if any(FILE_URL.search(a) for a in part.at(program) or ()):
                return (f"`{program}` gets an argument where `file:` stands where a URL can start: first, or after `=`, `{{`, "
                        "`,` or `:`. If you mean a local file, use `cat` or Read. Any other such text goes to the program from a file")
        name, args = part.name, part.words[1:]
        if name in SSH_PROGRAMS:
            args = without_key_options(args)
        for word in args:
            for path in paths(word, part.here, full_path):
                if name not in HARMLESS and protected(path) \
                        and not (real(path) == real(home(".ssh")) and keeps_ssh_folder(part, args, word)):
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
