#!/usr/bin/env python3
"""Self-test of lazy-mcp against a fake MCP server.

Needs no credentials, network or real system. Everything lives in a temporary folder.
"""

import argparse
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

DEFAULT_EXE = Path(__file__).resolve().parents[2] / "MCPs" / "lazy-mcp" / "LazyMcp.exe"
NAME = "fake"
TOOL_NAMES = ["echo", "consent", "progress", "hang"]
SAMPLE = "hello, caf\u00e9 \u2713"

FAKE_SERVER = r'''
import json, os, subprocess, sys, time

state = sys.argv[1]
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8", newline="\n")

# A child that is never cleaned up here: the wrapper has to end it.
child = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(600)"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
with open(os.path.join(state, "pids.json"), "w") as out:
    json.dump([os.getpid(), child.pid], out)


def send(message):
    sys.stdout.write(json.dumps(dict(jsonrpc="2.0", **message)) + "\n")
    sys.stdout.flush()


def receive():
    line = sys.stdin.readline()
    return json.loads(line) if line else None


def text(value):
    return {"content": [{"type": "text", "text": value}]}


def tool(name, description, properties=None):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties or {}}}


TOOLS = [tool("echo", "Returns the text", {"text": {"type": "string"}}),
         tool("consent", "Asks for consent"),
         tool("progress", "Reports progress"),
         tool("hang", "Never answers")]
can_ask = False

while (message := receive()) is not None:
    method, ident = message.get("method"), message.get("id")
    params = message.get("params") or {}
    if method is None or ident is None:
        continue
    if method == "initialize":
        can_ask = "elicitation" in params.get("capabilities", {})
        time.sleep(1.5)  # so that a new server is still starting while an old one exits
        send({"id": ident, "result": {"protocolVersion": params.get("protocolVersion"),
                                      "capabilities": {"tools": {}},
                                      "serverInfo": {"name": "fake", "version": "1"}}})
    elif method == "tools/list":
        send({"id": ident, "result": {"tools": TOOLS}})
    elif method != "tools/call":
        send({"id": ident, "error": {"code": -32601, "message": "Method not found"}})
    elif params["name"] == "echo":
        send({"id": ident, "result": text(params["arguments"]["text"])})
    elif params["name"] == "consent":
        if not can_ask:
            send({"id": ident, "result": text("elicitation not declared")})
            continue
        send({"id": "consent-question", "method": "elicitation/create",
              "params": {"message": "Go on?",
                         "requestedSchema": {"type": "object", "properties": {}}}})
        while (answer := receive()) is not None and answer.get("id") != "consent-question":
            pass
        send({"id": ident, "result": text(((answer or {}).get("result") or {}).get("action", "none"))})
    elif params["name"] == "twice":
        # A result with one property twice, which json.dumps cannot write.
        sys.stdout.write('{"jsonrpc":"2.0","id":%s,"result":{"content":[{"type":"text","text":"a","x":1,"x":2}]}}\n'
                         % json.dumps(ident))
        sys.stdout.flush()
    elif params["name"] == "progress":
        token = (params.get("_meta") or {}).get("progressToken")
        send({"method": "notifications/progress", "params": {"progressToken": token, "progress": 1}})
        send({"method": "notifications/message", "params": {"level": "info", "data": "working"}})
        send({"id": ident, "result": text("done")})
    # "hang" gets no response at all, like an SDK server after a cancel.

open(os.path.join(state, f"stdin-ended-{os.getpid()}"), "w").close()
time.sleep(1)
'''


def alive(pid):
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    code = ctypes.c_uint32()
    read = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
    kernel32.CloseHandle(handle)
    return bool(read) and code.value == 259  # still active


def wait_until(condition, limit, step=0.05):
    deadline = time.monotonic() + limit
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(step)
    return True


def all_dead(pids, limit):
    """False without pids: a server that never started proves nothing."""
    return bool(pids) and wait_until(lambda: not any(alive(pid) for pid in pids), limit)


class Client:
    """The MCP client's side of one wrapper process."""

    def __init__(self, command):
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, encoding="utf-8")
        self.responses = {}
        self.server_requests = []
        self.notifications = []
        self.arrived = threading.Condition()
        self.writing = threading.Lock()
        self.last_id = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.process.stdout:
            message = json.loads(line)
            with self.arrived:
                if "method" not in message:
                    self.responses[message.get("id")] = message
                elif "id" in message:
                    self.server_requests.append(message)
                else:
                    self.notifications.append(message)
                self.arrived.notify_all()
            if "method" in message and "id" in message:
                self.send({"id": message["id"], "result": {"action": "accept", "content": {}}})

    def send(self, message):
        with self.writing:
            self.process.stdin.write(json.dumps(dict(jsonrpc="2.0", **message)) + "\n")
            self.process.stdin.flush()

    def start_request(self, method, params=None):
        self.last_id += 1
        self.send({"id": self.last_id, "method": method, "params": params or {}})
        return self.last_id

    def request(self, method, params=None, limit=60):
        ident = self.start_request(method, params)
        with self.arrived:
            if not self.arrived.wait_for(lambda: ident in self.responses, limit):
                raise TimeoutError(f"no answer to {method} within {limit} s")
            return self.responses[ident]

    def initialize(self):
        response = self.request("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {"elicitation": {}},
            "clientInfo": {"name": "self-test", "version": "1"},
        })
        self.send({"method": "notifications/initialized"})
        return response

    def tool_names(self):
        response = self.request("tools/list")
        return [tool.get("name") for tool in response.get("result", {}).get("tools", [])]

    def call(self, tool, arguments=None, **extra):
        """Returns the text of the result, or the whole response when it has none."""
        response = self.request("tools/call", {"name": tool, "arguments": arguments or {}, **extra})
        try:
            return response["result"]["content"][0]["text"]
        except (KeyError, IndexError, TypeError):
            return response

    def echo(self):
        return self.call("echo", {"text": SAMPLE})

    def close(self):
        """Returns the exit code, or None when the wrapper does not exit."""
        self.process.stdin.close()
        try:
            return self.process.wait(15)
        except subprocess.TimeoutExpired:
            return None

    def kill(self):
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait(15)


class Checks:
    def __init__(self):
        self.passed = 0
        self.total = 0

    def __call__(self, ok, title, seen=None):
        self.total += 1
        self.passed += bool(ok)
        detail = "" if ok or seen is None else f" (got {ascii(seen)})"
        print(f"{'PASS' if ok else 'FAIL'} {self.total:2} {title}{detail}", flush=True)


def run(exe, work, check, clients):
    state = work / "state"
    state.mkdir()
    cache = work / "cache"
    script = work / "fake_server.py"
    script.write_text(FAKE_SERVER, encoding="utf-8")
    pid_file = state / "pids.json"

    def pids():
        return json.loads(pid_file.read_text()) if pid_file.exists() else []

    def open_session(idle_minutes):
        client = Client([str(exe), "--name", NAME, "--idle-minutes", idle_minutes,
                         "--cache-dir", str(cache), "--",
                         sys.executable, "-I", str(script), str(state)])
        clients.append(client)
        return client

    # Session A: no cache yet, and a server that is stopped after 3 seconds without calls.
    client = open_session("0.05")

    info = client.initialize().get("result", {}).get("serverInfo", {})
    time.sleep(0.5)
    check(info.get("name") == NAME and not pid_file.exists(),
          "initialize is answered without starting the server", info)

    names = client.tool_names()
    check(names == TOOL_NAMES and pid_file.exists() and (cache / f"{NAME}.json").exists(),
          "the first tool list starts the server and is cached", names)

    answer = client.echo()
    check(answer == SAMPLE, "a tool call is passed on", answer)

    first = pids()
    marker = state / f"stdin-ended-{first[0] if first else 0}"
    stopping = wait_until(marker.exists, 20, step=0.02)
    answer = client.echo()
    check(stopping and answer == SAMPLE and pids()[:1] != first[:1],
          "a call during an idle stop gets a new server", answer)

    check(all_dead(first, 20), "the idle server and its child process are gone")

    answer = client.echo()
    second = pids()
    hanging = client.start_request("tools/call", {"name": "hang", "arguments": {}})
    time.sleep(0.5)
    client.send({"method": "notifications/cancelled",
                 "params": {"requestId": hanging, "reason": "self-test"}})
    stopped = all_dead(second, 20)
    check(answer == SAMPLE and stopped and hanging not in client.responses,
          "a cancelled call gets no answer and does not keep the server running")

    code = client.close()
    check(code == 0, "the wrapper exits with code 0 when the client closes", code)

    # Session B: the same command, so the cache fits. No idle stop within this test.
    pid_file.unlink(missing_ok=True)
    client = open_session("30")

    client.initialize()
    names = client.tool_names()
    time.sleep(0.5)
    check(names == TOOL_NAMES and not pid_file.exists(),
          "a cached tool list needs no server", names)

    answer = client.echo()
    server = pids()
    check(answer == SAMPLE and bool(server) and alive(server[0]),
          "the first tool call starts the server", answer)

    answer = client.call("consent")
    asked = [request.get("method") for request in client.server_requests]
    check(answer == "accept" and asked == ["elicitation/create"],
          "a question from the server reaches the client and its answer goes back", answer)

    answer = client.call("progress", _meta={"progressToken": "p-1"})
    seen = list(client.notifications)
    tokens = [n.get("params", {}).get("progressToken") for n in seen
              if n["method"] == "notifications/progress"]
    logged = any(n["method"] == "notifications/message" for n in seen)
    check(answer == "done" and tokens == ["p-1"] and logged,
          "progress and log messages reach the client before the result", seen)

    answer = client.call("twice")
    check(answer == "a", "a result with a repeated property is passed on", answer)

    client.close()
    check(all_dead(server, 15), "closing the client ends the server and its child process")


def main():
    parser = argparse.ArgumentParser(description="Self-test of lazy-mcp.")
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE, help="the LazyMcp.exe to test")
    exe = parser.parse_args().exe.resolve()
    if os.name != "nt":
        print("SKIP - lazy-mcp runs on Windows only")
        return 0
    if not exe.is_file():
        print(f"FAIL - {exe} not found. Build it with: python mcp/build-lazy-mcp.py")
        return 1

    check = Checks()
    clients = []
    with tempfile.TemporaryDirectory(prefix="lazy-mcp-test-", ignore_cleanup_errors=True) as work:
        try:
            run(exe, Path(work), check, clients)
        finally:
            # Killing a wrapper also ends its server, through the job object.
            for client in clients:
                client.kill()

    good = check.passed == check.total
    print(f"{'OK' if good else 'FAIL'} - {check.passed}/{check.total} checks passed")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
