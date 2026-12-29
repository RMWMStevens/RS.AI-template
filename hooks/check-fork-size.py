#!/usr/bin/env python3
"""
Hook: check-fork-size
Triggered: PreToolUse (before Agent)

Blocks a fork (an Agent call with subagent_type "fork") when the chat already holds more
than FORK_MAX_CONTEXT tokens. A fork copies the whole chat and re-reads it on every turn,
so above that size a fresh subagent with a written brief costs less. Enforces the rule in
me/personality.md (Research): forks only while a chat is under about 100K tokens.

The chat's size is the context of the last request in the transcript: its input, cache write
and cache read tokens, read by last_context in hooks/compaction.py. Claude Code writes the reply
that makes the Agent call after this hook runs, so that is the request before it, without the
last tool result.

Exit 0 = pass
Exit 2 = block
"""

import importlib.util
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

FORK_MAX_CONTEXT = 100_000


def load_compaction():
    """hooks/compaction.py, for its last_context: one reader of the transcript for both hooks."""
    spec = importlib.util.spec_from_file_location(
        "compaction", os.path.join(os.path.dirname(os.path.abspath(__file__)), "compaction.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    data = json.loads(sys.stdin.buffer.read())
    if (data.get("tool_input") or {}).get("subagent_type") != "fork":
        return 0
    path = data.get("transcript_path")
    if not path or not os.path.isfile(path):
        return 0
    size = load_compaction().last_context(path)
    if size is None or size <= FORK_MAX_CONTEXT:
        return 0
    print(f"Blocked: this chat holds {size // 1000}K tokens. A fork copies all of it and re-reads it on "
          f"every turn, so above {FORK_MAX_CONTEXT // 1000}K start a fresh subagent instead: leave out "
          "subagent_type, or name another type, and give it a written brief (the goal, what is ruled "
          "out, the files to read). Rule: me/personality.md, Research.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
