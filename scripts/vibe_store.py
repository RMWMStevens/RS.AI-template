"""Where Mistral Vibe keeps its files, and the format check of its chats shared by mine-vibe-chats.py and vibe-usage.py.
vibe_run.py uses only `VIBE_HOME`.

These scripts load this file by its path (a script run with `python -I` has no import path of its own).
Tested with Vibe 3.2.7: store format v1. Another format stops the script with a message, so the format
changes in one place.
"""

import json
import os
import sys
from pathlib import Path

VIBE_HOME = Path(os.environ.get("VIBE_HOME") or Path.home() / ".vibe").expanduser()  # Vibe reads the same variable
SESSIONS = VIBE_HOME / "logs" / "session" / "unified"
STORE_FORMAT = "mistral.vibe.unified-session-store/v1"


def fail(script: str, message: str):
    sys.exit(f"{script}: {message}")


def read_json(path: Path, script: str):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        fail(script, f"cannot read {path}: {error}. Vibe's file format may have changed: update scripts/vibe_store.py "
                     f"and {script}.")


def check_format(folder: Path, script: str) -> None:
    current = read_json(folder / "CURRENT", script)
    found = current.get("store_format") if isinstance(current, dict) else None
    if found != STORE_FORMAT:
        fail(script, f"{folder / 'CURRENT'} says store format {found}, these scripts read {STORE_FORMAT} (Vibe 3.2.7): "
                     "update scripts/vibe_store.py for the new format.")


def root_folders() -> list:
    """The chat folders of root sessions: not the `child-*` folders of subagents, not dot folders."""
    return sorted(p for p in SESSIONS.iterdir() if p.is_dir() and not p.name.startswith(("child-", ".")))
