"""Print what you typed in past Claude Code chats, so /rs:improve can learn from it.

Usage:
    python scripts/mine-chats.py              since the last /rs:improve run, else the past 30 days
    python scripts/mine-chats.py yyyy-mm-dd   since that date

The last run is the "Last run: yyyy-mm-dd" line in ~/.rs-ai/inbox.md. Chats come from the
projects/ folder in ~/.claude, or in the folder CLAUDE_CONFIG_DIR names. Subagent transcripts,
prompts sent through the SDK, test prompts and the prompts that the RS Autopilot sends to its chats and reviews
are left out. Each chat
prints as a block on stdout, and a count goes to stderr.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

LAST_RUN = re.compile(r"^Last run:[ \t]*(\d{4}-\d{2}-\d{2})", re.MULTILINE)
TAG_BLOCK = re.compile(r"<([A-Za-z][A-Za-z0-9_-]*)(?:\s[^>]*)?>.*?</\1>", re.DOTALL)
PASTE_TAGS = {"pasted_content", "log", "paste"}
# How text starts when a program wrote it into a user entry.
MACHINE_STARTS = (
    "Another Claude session",
    "This session is being continued",
    "[SYSTEM NOTIFICATION",
    "Caveat:",
    "[Request interrupted",
    "<task-notification",
    "<command-name",
)
# How the prompts typed to test Claude Code itself start
TEST_OPENINGS = ("First run this Bash command", "Load the PushNotification")
# How a prompt of scripts/autopilot/autopilot_body.py starts: one for a stage of an item, or one for a review.
STAGES = "design|build|change|ask|fix|screens"
AUTOPILOT_PROMPT = re.compile(rf"Autopilot, .+? \((?:{STAGES})\): |Review branch `[^`]+` \(worktree `")


def start_date(argv: list) -> datetime.date:
    """Returns the first day to report. argv is the whole sys.argv."""
    if len(argv) > 1:
        return datetime.date.fromisoformat(argv[1])
    inbox = Path.home() / ".rs-ai" / "inbox.md"
    if inbox.is_file():
        # Edited by hand on Windows, so it may not be valid UTF-8.
        found = LAST_RUN.search(inbox.read_text(encoding="utf-8-sig", errors="replace"))
        if found:
            try:
                return datetime.date.fromisoformat(found[1])
            except ValueError:
                print(f"Ignored the date {found[1]} in {inbox}: no such day.", file=sys.stderr)
    return datetime.date.today() - datetime.timedelta(days=30)


def clean(text: str, limit: int = 1500) -> str:
    """Returns the text without tagged blocks, with less white space, cut at limit."""
    text = TAG_BLOCK.sub(lambda block: " [pasted] " if block[1].lower() in PASTE_TAGS else " ", text)
    text = re.sub(r"[ \t]{2,}", " ", text.strip())
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:limit] + " …" if len(text) > limit else text


def transcript_folders() -> list:
    """Returns pairs of a projects folder and a function that gives a chat's title suffix.

    An add-on may replace this function.
    """
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return [(config / "projects", lambda chat: "")]


def typed_text(entry: object) -> str:
    """Returns the cleaned text if a person typed this transcript entry, else an empty string."""
    if not isinstance(entry, dict) or entry.get("type") != "user":
        return ""
    if "toolUseResult" in entry or any(entry.get(flag) for flag in ("isSidechain", "isMeta", "isCompactSummary")):
        return ""
    origin = entry.get("origin")
    if isinstance(origin, dict) and origin.get("kind") != "human":
        return ""
    if entry.get("promptSource") == "sdk":
        return ""
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        content = "\n".join(str(part.get("text") or "") for part in content
                            if isinstance(part, dict) and part.get("type") == "text")
    if not isinstance(content, str):
        return ""
    start = content.lstrip()
    if start.rstrip() == "Reply with OK." or start.startswith(TEST_OPENINGS):
        return ""
    if start.startswith(MACHINE_STARTS) or AUTOPILOT_PROMPT.match(start):
        return ""
    text = clean(content)
    return "" if text == "[pasted]" else text


def local_time(stamp: object) -> datetime.datetime | None:
    """Returns the timestamp in local time, or None if it cannot be read."""
    try:
        return datetime.datetime.fromisoformat(stamp).astimezone()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def read_chat(path: Path, since: datetime.date) -> tuple:
    """Returns the (time, text) pairs typed in one transcript since the start date, and the number of lines that may
    hold one and cannot be read."""
    messages, unread = [], 0
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if '"user"' not in line:  # cannot be a user entry, so do not parse it
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                unread += line.endswith("\n")  # without it: the line a running chat is still writing
                continue
            text = typed_text(entry)
            if not text:
                continue
            when = local_time(entry.get("timestamp"))
            unread += not when
            if when and when.date() >= since:
                messages.append((when, text))
    return messages, unread


def find_chats(since: datetime.date) -> tuple:
    """Returns (path, suffix function, messages) per chat, the chat that started first at the top, and the number of
    lines that cannot be read."""
    files = [(path, suffix) for folder, suffix in transcript_folders() for path in folder.glob("*/*.jsonl")]
    chats, unread = [], 0
    # Sorted by path, so chats with the same first time always come in the same order.
    for path, suffix in sorted(files, key=lambda item: item[0]):
        if datetime.date.fromtimestamp(path.stat().st_mtime) < since:
            continue  # not written since the start date
        messages, missed = read_chat(path, since)
        unread += missed
        if messages:
            chats.append((path, suffix, messages))
    return sorted(chats, key=lambda chat: chat[2][0][0]), unread


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        # A Windows console may not use UTF-8, and a transcript can hold half a surrogate pair.
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    since = start_date(sys.argv)
    seen = set()  # a resumed or forked chat repeats messages, with the same times
    total = shown = repeats = 0
    chats, unread = find_chats(since)
    for path, suffix, messages in chats:
        new = []
        for message in messages:
            if message in seen:
                repeats += 1
            else:
                seen.add(message)
                new.append(message)
        if not new:
            continue
        print(f"## {new[0][0].date()} {path.parent.name}{suffix(path)}")
        for when, text in new:
            print(f"- {when.date()}: {' '.join(text.splitlines())}")
        print()
        total += len(new)
        shown += 1
    left_out = f" ({repeats} repeats from resumed or forked chats left out)" if repeats else ""
    if unread:
        left_out += f"; {unread} line{'' if unread == 1 else 's'} that cannot be read (format changed?)"
    print(f"{total} messages in {shown} chats since {since.isoformat()}{left_out}", file=sys.stderr)


# An add-on runs in this module's own namespace, so it can replace a function such as
# transcript_folders(). The add-on's docstring says what it does.
for _addon in sorted(ROOT.glob("addons/*/mine_chats.py")):
    exec(compile(_addon.read_text(encoding="utf-8"), str(_addon), "exec"), globals())

if __name__ == "__main__":
    main()
