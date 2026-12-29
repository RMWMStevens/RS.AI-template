"""A stand-in for `claude -p` in the tests of `autopilot.py review` (a `claude` launcher on PATH runs this file). It reads
the brief from stdin and prints the `--output-format json` object. The account is read from CLAUDE_CONFIG_DIR: set means
another account, else the primary one.

    FAKE_CLAUDE_PRIMARY, FAKE_CLAUDE_OTHER  ok (default) | limit (an error result) | crash | write (it changes the repo)
    FAKE_CLAUDE_LOG                         a file it appends one JSON line to per run: account, argv and brief
"""
import json
import os
import sys

account = "other" if os.environ.get("CLAUDE_CONFIG_DIR") else "primary"
with open(os.environ["FAKE_CLAUDE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"account": account, "argv": sys.argv[1:], "brief": sys.stdin.buffer.read().decode("utf-8"),
                          "cacheTtl": os.environ.get("CLAUDE_CODE_PROMPT_CACHE_TTL")}) + "\n")
mode = os.environ.get(f"FAKE_CLAUDE_{account.upper()}", "ok")
if mode == "crash":
    sys.exit("boom")
if mode == "limit":
    print(json.dumps({"is_error": True, "result": "You've hit your 5-hour limit"}))
    sys.exit(1)
if mode == "write":
    with open("written-by-the-review.txt", "w", encoding="utf-8") as f:
        f.write("x\n")
print(json.dumps({"is_error": False, "result": f"# Review of feature at abc1234\n\nby the {account} account", "total_cost_usd": 1.234}))
