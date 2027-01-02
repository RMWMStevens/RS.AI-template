"""PreToolUse check on Bash and PowerShell: a chat starts no unattended agent on a computer that is interactive only.

It blocks `claude -p`, `claude --bg` and `vibe -p`, and Claude or Vibe with its approvals off, unless scripts/unattended.py allows
it here. `claude agents`, `claude stop`, `vibe --version` and the like pass. Not seen: an agent that a program starts; RS.AI's own
programs ask scripts/unattended.py themselves.

Exit 0 allows the call; exit 2 blocks it, with the reason on stderr. A crash exits 1, which `onFailure: block` turns into a
block.
"""
import json
import os
import re
import sys

RS_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAMED = re.compile(r"\b(?:claude|vibe)", re.I)
AGENTS = re.compile(r"(?:claude|vibe)[\w-]*(?:\.cmd)?")
# `-p` also in a group of short flags, such as `-cp`
ALONE = re.compile(r"-[a-zA-Z]*p[a-zA-Z]*|--(?:print|prompt|prompt-file|bg|background|auto-approve|yolo|"
                   r"(?:allow-)?dangerously-skip-permissions)")
NO_APPROVALS = re.compile(r"--(?:permission-mode|approval-policy|agent)=(?:bypassPermissions|auto-approve)")


def starts_agent(command, powershell, here):
    """The command that starts an unattended agent, or None."""
    sys.path.insert(0, os.path.join(RS_ROOT, "scripts", "autopilot", "hooks"))
    import guard
    for part in guard.parts(command, powershell, here):
        if part.name in guard.TEXT_ONLY:
            continue
        for i, word in enumerate(part.words):
            if AGENTS.fullmatch(guard.program(word)):
                rest = part.words[i + 1:]
                if any(ALONE.fullmatch(w.split("=")[0]) for w in rest) or any(
                        NO_APPROVALS.fullmatch(w) for w in (*rest, *map("=".join, zip(rest, rest[1:])))):
                    return " ".join(part.words)[:120]
                break
    return None


def main():
    payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    command = (payload.get("tool_input") or {}).get("command") or ""
    if payload.get("tool_name") not in ("Bash", "PowerShell") or not NAMED.search(command):
        return
    sys.path.insert(0, os.path.join(RS_ROOT, "scripts"))
    import unattended
    why = unattended.problem()
    if why and (found := starts_agent(command, payload["tool_name"] == "PowerShell", payload.get("cwd") or os.getcwd())):
        print(f"BLOCKED: `{found}` starts an agent that nobody watches, and {why}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
