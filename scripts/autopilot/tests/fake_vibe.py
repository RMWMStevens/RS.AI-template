"""A stand-in for `vibe -p` in tests (VIBE_BIN points at a wrapper that runs this file). It takes the flags the launcher
passes, writes what Vibe 3.2.7 writes into `--output-dir` (export.json, a session journal) and prints the `--output json`
array. What it does is set by the FAKE_VIBE_* environment variables:

    FAKE_VIBE_MODE    ok (default) | signin | 402 | limit | price | week | crash | deny (a hook denial lands in the journal and the stream)
    FAKE_VIBE_SH      a shell command it runs in its working folder first (a commit, a question file)
    FAKE_VIBE_FINAL   the text of its last message
    FAKE_VIBE_PLAN    a JSON file: a list with one {"mode", "sh", "final"} per run, used in place of the three above
    FAKE_VIBE_LOG     a file it appends one JSON line to per run: its argv, its working folder, whether
                      MISTRAL_API_KEY reached it, and RS_VIBE_BUILDER and RS_VIBE_ALLOW as it got them
    FAKE_VIBE_NOJOURNAL  set: it writes no session journal
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def denial():
    """A guard denial as Vibe 3.2.7 writes it: the tool is named in `message` and again in `detail.content`."""
    return {"id": "hook-notice-0001", "type": "notice", "createdAt": int(time.time() * 1000), "message": "Denied tool 'git_bash'",
            "detail": {"kind": "hook_completed", "scope": "pre_tool", "status": "error", "content": "Denied tool 'git_bash'"}}


def main():
    argv = sys.argv[1:]
    out = Path(argv[argv.index("--output-dir") + 1])
    mode, sh, final = os.environ.get("FAKE_VIBE_MODE", "ok"), os.environ.get("FAKE_VIBE_SH"), os.environ.get("FAKE_VIBE_FINAL", "Done.")
    log = Path(os.environ["FAKE_VIBE_LOG"])
    step = len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0
    if os.environ.get("FAKE_VIBE_PLAN"):  # one entry per run, in order: {"mode", "sh", "final"}
        entry = json.loads(Path(os.environ["FAKE_VIBE_PLAN"]).read_text(encoding="utf-8"))[step]
        mode, sh, final = entry.get("mode", "ok"), entry.get("sh"), entry.get("final", "Done.")
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "key": "MISTRAL_API_KEY" in os.environ,
                            "builder": os.environ.get("RS_VIBE_BUILDER"), "allow": os.environ.get("RS_VIBE_ALLOW")}) + "\n")
    for flag in ("--model", "--thinking"):  # the real Vibe 3.2.7 refuses these on a resumed session
        if "--resume" in argv and flag in argv:
            print(f"Error: {flag} only applies to a new session", file=sys.stderr)
            sys.exit(1)
    if sh:
        subprocess.run(sh, shell=True, check=True)
    out.mkdir(parents=True, exist_ok=True)
    if mode == "signin":
        print("Error: Your Mistral sign-in has expired. Run `vibe --setup` to sign in again.", file=sys.stderr)
        sys.exit(1)
    if mode == "crash":
        print("Traceback: boom", file=sys.stderr)
        sys.exit(1)
    code = 3 if mode in ("limit", "price") else 2 if mode in ("402", "week") else 0
    error = {"message": "HTTP 402 Payment Required", "code": 402} if mode == "402" else \
        {"message": "You've used your weekly included Vibe usage"} if mode == "week" else None
    export = {"schema_version": 1, "outcome": "finished" if code == 0 else "price_limit" if mode == "price" else "infrastructure_failure",
              "stop_reason": None, "session_id": "11111111-aaaa", "error": error, "exit_code": code,
              "usage": {"input_tokens": 1_000_000, "output_tokens": 100_000, "cached_input_tokens": 800_000,
                        "total_tokens": 1_100_000},
              "started_at": "2026-12-20T07:50:00Z", "ended_at": "2026-12-20T08:00:00Z",
              "config": {"active_model": "mistral-5-0-flash", "models": {"mistral-5-0-flash": {
                  "input_price": 0.21, "cached_input_price": 0.025, "output_price": 0.6}}}}
    (out / "export.json").write_text(json.dumps(export), encoding="utf-8")
    notice = denial()
    if not os.environ.get("FAKE_VIBE_NOJOURNAL"):
        journal = out / "session" / "journal"
        journal.mkdir(parents=True, exist_ok=True)
        lines = [{"type": "session_started", "sequence": 1, "payload": {}}]
        if mode == "deny":
            lines.append({"type": "projection_delta", "sequence": 2, "payload": {"delta": [{"entry": notice}]}})
        (journal / "0000000000000001.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    print(json.dumps([{"type": "message", "role": "user", "content": [{"type": "text", "text": "prompt"}]},
                      *([notice] if mode == "deny" else []),  # Vibe also streams the notice: one denial, two records
                      {"type": "message", "role": "assistant", "content": [{"type": "text", "text": final}]}]))
    sys.exit(code)


if __name__ == "__main__":
    main()
