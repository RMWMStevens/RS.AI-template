"""A stand-in for `vibe-acp` in tests (VIBE_ACP_BIN points at a wrapper that runs this file). It answers the three requests
of scripts/vibe_plan.py. FAKE_ACP_PLAN is a JSON file: {"text": the answer to /usage, "mode": ok, error, exit or hang}.
FAKE_ACP_LOG gets one line per request, with the environment's Mistral key, and one for the child that `hang` starts;
`hang` sends one session/update after it logged its child, so a test sees the moment the read hangs."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def log(record):
    with open(os.environ["FAKE_ACP_LOG"], "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def send(message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


def main():
    plan = json.loads(Path(os.environ["FAKE_ACP_PLAN"]).read_text(encoding="utf-8"))
    mode = plan.get("mode", "ok")
    for line in sys.stdin:
        request = json.loads(line)
        number, method = request["id"], request["method"]
        log({"method": method, "params": request["params"], "key": os.environ.get("MISTRAL_API_KEY"), "cwd": os.getcwd()})
        if method == "initialize":
            print("a line that is not JSON", flush=True)
            send({"id": number, "result": {"protocolVersion": 1}})
        elif method == "session/new":
            send({"method": "session/update", "params": {"sessionId": "s1", "update": {"sessionUpdate": "available_commands_update"}}})
            send({"id": number, "result": {"sessionId": "s1"}})
        elif mode == "exit":
            print("config broken: synthetic", file=sys.stderr, flush=True)
            return
        elif mode == "hang":
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            log({"child": child.pid})
            send({"method": "session/update", "params": {"sessionId": "s1", "update": {"sessionUpdate": "available_commands_update"}}})
            time.sleep(60)
        elif mode == "error":
            send({"id": number, "error": {"code": -32000, "message": "synthetic failure"}})
        else:
            text = plan["text"]
            for part in (text[:7], text[7:]):  # in chunks, as a model's answer comes
                send({"method": "session/update", "params": {"sessionId": "s1", "update": {
                    "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": part}}}})
            send({"id": number, "result": {"stopReason": "end_turn"}})


if __name__ == "__main__":
    main()
