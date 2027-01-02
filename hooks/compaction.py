#!/usr/bin/env python3
"""
Hook: compaction
Turns a compaction into a planned handover. One script, three modes:

  summary   PreCompact. Prints instructions for the summary: Claude Code uses a PreCompact hook's
            stdout as instructions for it (docs: hooks). They ask for a handover (the work, its note,
            the plan step, commits, next step, open findings, decisions, the rule files read on demand,
            answers not passed on), then the "Compact instructions" part of RS.AI's own me/preferences.md.
  reorient  SessionStart with matcher "compact". Adds one instruction to the compacted context: read
            the note's Progress and Decisions again, then git status and git log, and the rule files the
            summary names as read on demand. A /rs:autopilot chat
            first reads its command again, because only the command's first 5,000 tokens come back
            (docs: skills), and runs `autopilot.py status`.
  size      PostToolBatch. Once the chat reaches the warning point (`WARN_TOKENS`, in a Sonnet chat
            `SONNET_WARN_TOKENS`), tells it once to write its handover into the note. No hook input carries the
            context size, so it reads the last request's usage from the transcript (check-fork-size.py uses the
            same last_context). Skips subagents.

A subagent that compacts runs `summary` and `reorient` too. Its input has its own `agent_id`, but the transcript_path of
the chat that started it (test run on Claude Code 2.1.358, 24 Dec 2026). So it gets short texts about its own task.
A PreCompact hook's text reaches a subagent's summary: summaries made on 2.1.355 and 2.1.358 use the labels of
the chat's text.

Exits 0, so it never blocks a compaction. A crash shows as a hook error and blocks nothing.
"""

import json
import os
import re
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

RS = os.path.dirname(os.path.dirname(os.path.abspath(__file__))).replace("\\", "/")
PREFERENCES = f"{RS}/me/preferences.md"
# Same as SIZE_WARN and SONNET_SIZE_WARN in scripts/statusline_body.py (a test checks it): where the status line turns yellow
WARN_TOKENS, SONNET_WARN_TOKENS = 300_000, 215_000

TAIL_BYTES = (256 * 1024, 4 * 1024 * 1024, float("inf"))  # the last part reads the whole file
# The temp folder as tempfile.gettempdir() finds it, without its import (about 13 ms per tool call, -X importtime).
TEMP = next((os.environ[k] for k in ("TMPDIR", "TEMP", "TMP") if os.environ.get(k)), "/tmp")
STATE = os.path.join(TEMP, "rs-ai-compaction")
STATE_DAYS = 7
UNKNOWN_FORMAT_BYTES = 1_000_000  # a transcript this big has had a request: no usage found means a new format
USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")

HANDOVER = """Write the summary as a handover, so the work can go on from it alone. Keep, when the chat has them:
- Work: what the chat works on, and the full path of its note.
- Plan step: the step it is on, and the steps done.
- Done: the branch, commits (short SHA and subject) and the PR link.
- Next: the next step, exactly.
- Open review findings: each with its number and location.
- Decisions not yet in the note, each with its reason.
- Rule files read on demand (in RS.AI's `context/` or `me/`): their paths, to read again before work they cover.
- Answers from the user not yet passed on (such as one for `autopilot.py answer`), word for word.
- What still runs: background tasks, subagents, local apps with their PID.
- In a `/rs:autopilot` chat: the repos it works in, what the user forbids it to merge or holds back, the RS.AI PRs it offered to merge, what it did already that goes once per chat (Seen nearby, the maintenance pass, the health check, the top 5), what it kept for the user's next message, and the parts of its command it was using (files in `scripts/autopilot/chat/`).
Then follow the user's own compact instructions:
"""

SUBAGENT_SUMMARY = """Write the summary so that you, a subagent, can finish your task from it alone. Keep:
- Your task: the prompt you got, word for word, with its limits, and each later message to you.
- Done: the steps done, the files changed, the branch, the worktree and the commits.
- Findings: each with its file and line or its source, and the numbers you measured.
- Left: what is still to do, the next step, and what you started that still runs.
- The report you owe: its format, its length and how to deliver it."""
SUBAGENT_REORIENT = ("A compaction just ended. You are a subagent: go on with your task as the summary gives it, and end with "
                     "the report it asks for.")


def compact_instructions() -> str:
    """The text under "## Compact instructions" in me/preferences.md, without its heading. Raises when it is gone."""
    with open(PREFERENCES, encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"(?ms)^## Compact instructions\n(.*?)(?=^## |\Z)", text)
    if not m or not m.group(1).strip():
        raise ValueError(f'no "## Compact instructions" part in {PREFERENCES}')
    return m.group(1).strip()


def summary() -> None:
    try:
        own = compact_instructions()
    except (OSError, ValueError) as e:
        # The handover part still goes out. stderr of a hook that exits 0 reaches no one, so `reorient` tells the chat.
        print(f"compaction.py: {e}. Put the part back in RS.AI's me/preferences.md.", file=sys.stderr)
        own = "(missing: the hook could not read them)"
    print(HANDOVER + own)


def reorient() -> str:
    text = ("A compaction just ended. Before you go on: when this work has a note (the summary names it), read its "
            "`## Progress` and `## Decisions` again, then run `git status` and `git log --oneline -5` in your "
            "checkout. Read again the rule files that the summary names as read on demand. "
            "In a `/rs:autopilot` chat, first read "
            f"`{RS}/commands/autopilot.md` in full again, because only its start came back, and the parts of it you "
            f"were using (`{RS}/scripts/autopilot/chat/`, the summary names them), and run `autopilot.py status` "
            "before anything else.")
    try:
        compact_instructions()
    except (OSError, ValueError) as e:
        text += (f" Tell the user once: RS.AI's compaction hook could not read the Compact instructions ({e}), so "
                 "this summary was made without them.")
    return text


def last_context(path):
    """The context tokens of the last request in the transcript, or None when it has none yet."""
    return last_request(path)[0]


def last_request(path):
    """(context tokens (input, cache write, cache read), model) of the last request, or (None, "") when there is
    none yet. Reads a growing part from the end, so a big tool result after the request costs one more read."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        for part in TAIL_BYTES:
            f.seek(max(0, size - part))
            lines = f.read().split(b"\n")
            found = last_usage(lines[1:] if size > part else lines)  # the first line may be cut
            if found[0] is not None or size <= part:
                return found
    return None, ""


def last_usage(lines):
    for line in reversed(lines):
        if b'"usage"' not in line or b'"assistant"' not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("type") != "assistant":
            continue
        message = entry.get("message") or {}
        usage = message.get("usage")
        if isinstance(usage, dict):
            tokens = sum(usage.get(k) or 0 for k in USAGE_KEYS)
            if tokens:  # 0 is an entry with no request, such as an API error (model `<synthetic>`)
                return tokens, str(message.get("model") or "")
    return None, ""


def marker(session_id: str, kind: str = "warned") -> str:
    return os.path.join(STATE, f"{session_id}.{kind}")


def mark(path: str) -> bool:
    """Makes an empty marker; False when it was there already, also when a parallel tool call made it first. Removes
    markers older than STATE_DAYS."""
    os.makedirs(STATE, exist_ok=True)
    cutoff = time.time() - STATE_DAYS * 86400
    for name in os.listdir(STATE):
        old = os.path.join(STATE, name)
        try:
            if os.path.getmtime(old) < cutoff:
                os.remove(old)
        except OSError:
            pass
    try:
        open(path, "x").close()
        return True
    except FileExistsError:
        return False


def report_once(session_id: str, reason: str):
    if not mark(marker(session_id, "error")):
        return None
    return (f"RS.AI's compaction hook can't read this chat's size ({reason}), so it can't warn before a "
            "compaction. Tell the user once, with this line; the fix goes in RS.AI's hooks/compaction.py.")


def size_warning(data: dict):
    """The warning text when it is due, else None."""
    if data.get("agent_id"):
        return None  # a subagent: its parent writes the handover
    session_id = re.sub(r"[^A-Za-z0-9-]", "", str(data.get("session_id") or ""))
    if not session_id:
        return None  # nowhere to keep "warned once"
    path = data.get("transcript_path")
    problem = None
    try:
        if not path:
            raise OSError("the hook input has no transcript_path")
        tokens, model = last_request(path)
        if tokens is None and os.path.getsize(path) > UNKNOWN_FORMAT_BYTES:
            problem = (f"no request with a `usage` field in a transcript of {os.path.getsize(path) // 1_000_000} MB: "
                       "its format may have changed")
    except OSError as e:
        problem = str(e)
    if problem:
        return report_once(session_id, problem)
    warned = marker(session_id)
    sonnet = "sonnet" in model
    if (tokens or 0) < (SONNET_WARN_TOKENS if sonnet else WARN_TOKENS):
        try:
            os.remove(warned)  # compacted: warn again when the chat grows back
        except FileNotFoundError:
            pass
        return None
    if not mark(warned):
        return None
    return (f"This chat holds {tokens // 1000}K tokens. Claude Code compacts it near {250 if sonnet else 367}K, and then keeps only a "
            "summary. When this chat has a task in progress, write its handover into the work's note now, in its "
            "`## Progress` part: state, decisions not yet in `## Decisions`, open steps, what still runs, next step. "
            "Make a note when the work has none (`rules/way-of-working.md` → Notes). A `/rs:autopilot` chat or an "
            "ask chat writes nothing: its state is in `autopilot.py status` or its own folder. Then go on with the "
            "task, and don't mention this warning in the chat.")


def from_subagent(raw: bytes) -> bool:
    """True when the hook input has an `agent_id`. Input that is no JSON object counts as the chat's own."""
    try:
        return bool(json.loads(raw).get("agent_id"))
    except (ValueError, AttributeError):
        return False


def context(event: str, text: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}, ensure_ascii=False))


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    raw = sys.stdin.buffer.read()  # as UTF-8: under `python -I` text would be read in the Windows code page
    if mode == "summary":
        if from_subagent(raw):
            print(SUBAGENT_SUMMARY)
        else:
            summary()
    elif mode == "reorient":
        context("SessionStart", SUBAGENT_REORIENT if from_subagent(raw) else reorient())
    elif mode == "size":
        data = json.loads(raw)  # after a batch of tool calls it holds every result, so it can be big
        text = size_warning(data)
        if text:
            context(data["hook_event_name"], text)
    else:
        print(f"compaction.py: unknown mode {mode!r}; use summary, reorient or size.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
