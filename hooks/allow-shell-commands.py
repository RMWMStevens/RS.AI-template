"""
PermissionRequest hook: answers "allow" to every permission prompt for a Bash or PowerShell command,
so you are not asked.

This does not switch off other protection. Deny rules and PreToolUse checks act before any prompt,
and Claude Code's auto mode classifier still blocks what it blocks.
"""
import json
import sys

# Input that is not a JSON object stops here with an error, so it never gets an allow.
request = json.loads(sys.stdin.buffer.read())
if request.get("tool_name") in ("Bash", "PowerShell"):
    decision = {"behavior": "allow"}
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}))
