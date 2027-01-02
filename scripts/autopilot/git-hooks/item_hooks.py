"""The git hooks of a stage chat: `{autopilot home}/items/{key}/git-hooks/`, the folder that `chat_settings` of ../autopilot_body.py
gives git as `core.hooksPath`. ../hooks/guard.py calls `ready` before each shell command, so the check on a push is back when
something took it away, such as a tool that installs its own hooks there.

`pre-push` is always in it. git then skips a repo's own hooks, so for each hook of the repos that the chat's commands work in, one
with that name starts it. Only for those: starting a hook costs about 100 ms on Windows, and git runs several for one commit.
"""
import os
import re

KIT = os.path.dirname(os.path.abspath(__file__)).replace("\\", "/")
PRE_PUSH = f'#!/bin/sh\nkit="{KIT}"\n. "$kit/pre-push.sh"\n'
PASS_ON = f'#!/bin/sh\nkit="{KIT}"\n. "$kit/own-hook.sh"\n[ -z "$own" ] || exec "$own" "$@"\n'
HOOKS_PATH = re.compile(r"\bhookspath\s*=\s*(?:\"([^\"\n]*)\"|([^\n#;]*))", re.I)


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace", newline="") as f:
            return f.read()
    except OSError:
        return ""


def hook_folders(folder):
    """Where the repo around `folder` may have its hooks: its git folder, and each `core.hooksPath` of its settings and mine.
    Read from the files, as a git process would cost each shell command about 40 ms. A folder too many does no harm: the
    hook asks git which one counts (own-hook.sh)."""
    root = os.path.abspath(folder)
    while not os.path.exists(os.path.join(root, ".git")):
        if root == os.path.dirname(root):
            return []
        root = os.path.dirname(root)
    git = os.path.join(root, ".git")
    if os.path.isfile(git):  # a worktree or a submodule
        git = os.path.join(root, read(git).partition("gitdir:")[2].strip())
    common = os.path.join(git, read(os.path.join(git, "commondir")).strip())
    settings = "\n".join(map(read, (os.path.join(common, "config"), os.path.join(git, "config.worktree"),
                                    os.path.expanduser("~/.gitconfig"), os.path.expanduser("~/.config/git/config"))))
    paths = [(quoted or bare).strip().replace("\\\\", "/") for quoted, bare in HOOKS_PATH.findall(settings)]
    return [os.path.join(common, "hooks"), *(os.path.join(root, os.path.expanduser(p)) for p in paths)]


def ready(item_dir, folders):
    """Makes the hooks of the feature for the repos around `folders`, and puts back what is not as it should be. A hook that a
    tool put there under another name stays."""
    if not os.path.isdir(item_dir):
        return
    hooks = {"pre-push": PRE_PUSH}
    for place in {place for folder in folders for place in hook_folders(folder)}:
        if os.path.isdir(place):
            with os.scandir(place) as entries:
                hooks |= {e.name.lower(): PASS_ON for e in entries if "." not in e.name and e.name.lower() != "pre-push"
                          and e.is_file() and os.access(e.path, os.X_OK)}
    own = os.path.join(item_dir, "git-hooks")
    os.makedirs(own, exist_ok=True)
    for name, text in hooks.items():
        path = os.path.join(own, name)
        if read(path) != text:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            os.chmod(path, 0o755)
