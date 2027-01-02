"""A stand-in for `ssh.exe` and the VM behind it, for the tests that run the PowerShell of the VM: the command runs in bash
with a home folder of its own. `GUEST_FAIL` makes it go wrong in one way. Linux only, as the VM is."""

import os
import tarfile

SSH = r"""#!/bin/bash
for last; do :; done
[ "$GUEST_FAIL" = down ] && exit 255
export HOME=$GUEST_HOME
cd "$HOME" || exit 255
if [ "$GUEST_FAIL" = early ] && [[ $last == 'tr -d'* ]]; then  # the connection drops during the search for work
    script=$(cat)
    [[ $script == *'echo CHECKED'* ]] && { echo 'Connection closed'; exit 255; }
    bash -c "$last" <<<"$script"
    exit
fi
sends=
[[ $last == 'echo '* ]] && { read -r _ encoded _ <<<"$last"; base64 -d <<<"$encoded" | grep -q 'tar -czf' && sends=1; }
if [ -n "$sends" ] && [ "$GUEST_FAIL" = cut ]; then  # the VM's side ends well, and the PC gets only a part
    bash -c "$last" >"$GUEST_HOME.stream"; code=$?
    head -c 40 "$GUEST_HOME.stream"
    exit $code
fi
exec bash -c "$last"
"""
TAR = '#!/bin/bash\n"$REAL_TAR" "$@"\nexit $GUEST_TAR_EXIT\n'  # 1: a file changed while tar read it; 2: tar failed

# What a VM holds: what the copy takes, what it leaves, and sign-in files that must never be in it
TAKEN = {
    ".claude/projects/-home-agent-dev/chat.jsonl": '{"type": "user"}\n',
    ".claude-other/projects/-home-agent-dev/second.jsonl": '{"type": "user"}\n',
    ".vibe/logs/session/unified/one/meta.json": "{}",
    ".rs-autopilot/state.json": "{}",
    ".rs-autopilot/items/one/note.md": "record\n",
    ".rs-autopilot/items/one/vibe/01-build/exit.json": "{}",  # a run's record, not Vibe's programs
    ".rs-ai/inbox.md": "PC: box\n",
    ".rs-ai/template-terms.txt": "Jane Example\n",
    ".android/debug.keystore": "debug key\n",
}
LEFT = {
    ".rs-autopilot/vibe/bin/program": "program\n",
    ".claude/jobs/one/big.bin": "throwaway\n",
    ".android/adbkey": "adb key\n",
    ".ssh/id_ed25519": "ssh key\n",
}
SIGN_INS = {
    ".claude/.credentials.json": "token\n",
    ".claude/projects/-home-agent-dev/.credentials.json": "token\n",
    ".claude/.claude.json": "account\n",
    ".rs-autopilot/items/one/.claude.json.backup": "account\n",
    ".vibe/logs/oidc_tokens.json": "token\n",
    ".rs-ai/id_rsa": "key\n",
    ".rs-autopilot/items/one/adbkey.pub": "key\n",
}


def build(temp, files):
    """Writes `files` in the guest's home folder under `temp`, and the stand-ins. Returns the guest's home folder."""
    home = temp / "guest"
    home.mkdir(exist_ok=True)
    for name, text in files.items():
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text(text, encoding="utf-8")
    for folder, name, text in (("bin", "ssh.exe", SSH), ("guest-bin", "tar", TAR)):
        (temp / folder).mkdir(exist_ok=True)
        (temp / folder / name).write_text(text, encoding="utf-8")
        (temp / folder / name).chmod(0o755)
    return home


def environment(temp, fail="", tar_exit=None):
    """The environment in which the PowerShell under test finds the stand-ins."""
    path = f"{temp / 'bin'}{os.pathsep}{os.environ['PATH']}"
    env = {**os.environ, "DOTNET_ROLL_FORWARD": "Major", "NO_COLOR": "1", "GUEST_HOME": str(temp / "guest"), "GUEST_FAIL": fail}
    if tar_exit is not None:
        path = f"{temp / 'guest-bin'}{os.pathsep}{path}"
        env.update(REAL_TAR="/usr/bin/tar", GUEST_TAR_EXIT=str(tar_exit))
    env["PATH"] = path
    return env


def copies(temp):
    """The files that the PC's copy folder holds."""
    folder = temp / "home" / ".rs-ai" / "vm-copies"
    return sorted(p for p in folder.glob("*") if p.is_file())


def members(copy):
    """{name: text} of the files in a packed copy."""
    with tarfile.open(copy) as packed:
        return {m.name: packed.extractfile(m).read().decode("utf-8") for m in packed.getmembers() if m.isfile()}
