"""The settings that let Claude Code approve things by itself. They are off until you turn them on:

    python setup.py --auto-approve

That adds settings/auto-approve.json to ~/.claude/settings.json: auto mode (a second model judges each tool call
instead of asking you) and a hook that approves shell commands. Later runs keep them while that hook is in your
settings. To turn them off, remove `permissions.defaultMode`, `autoMode` and the `PermissionRequest` hook from
~/.claude/settings.json.

This file runs inside setup.py's own namespace (which runs each addons/*/setup.py that way) and replaces its
load_template.
"""

template_without_auto_approve = load_template
known_argument_without_auto_approve = known_argument


def known_argument(argument: str) -> bool:
    return argument == "--auto-approve" or known_argument_without_auto_approve(argument)


def auto_approve_on() -> bool:
    if "--auto-approve" in sys.argv[1:]:
        return True
    current = read_json(CLAUDE_HOME / "settings.json") or {}
    groups = current.get("hooks", {}).get("PermissionRequest", [])
    return any(is_rs_hook(hook, ("allow-shell-commands.py",)) for group in groups for hook in group.get("hooks", []))


def load_template() -> dict:
    template = template_without_auto_approve()
    if not auto_approve_on():
        return template
    raw = (RS / "settings" / "auto-approve.json").read_text(encoding="utf-8")
    return fill(template, json.loads(raw.replace("{RS}", RS_POSIX)))
