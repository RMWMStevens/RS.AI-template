"""Builds a synthetic Vibe 3.2.7 session store in a temp home, for test_mine_vibe_chats.py and test_vibe_usage.py.

The layout is what a real store holds (read on 2026-12-20): logs/session/unified/{session}/CURRENT, meta.json, and the
chat itself in chunks/{hash}.json with a history-index/{hash}.json beside each chunk that holds history entries.
A chunk without an index file holds the model's own context: the scripts must ignore it. All names and texts are made up.
"""

import json
from pathlib import Path

STORE_FORMAT = "mistral.vibe.unified-session-store/v1"
DAY_MS = 1736942400000  # 2025-01-15 12:00:00 UTC


def message(entry_id, role, text, created_ms, source="turn_start"):
    return {"id": entry_id, "type": "message", "role": role, "source": source, "createdAt": created_ms,
            "content": [{"type": "text", "text": text}]}


def denial(created_ms, scope="pre_tool"):
    return {"id": f"hook-notice-{created_ms}", "type": "notice", "level": "error", "message": "Denied tool 'bash'",
            "createdAt": created_ms,
            "detail": {"kind": "hook_completed", "status": "error", "hookName": "guard", "scope": scope}}


def store_root(home: Path) -> Path:
    return home / ".vibe" / "logs" / "session" / "unified"


def make_session(home: Path, session_id: str, *, entries=(), tokens=(1000, 800, 100), model="mistral-5-0-flash",
                 start="2025-01-15T10:00:00+00:00", end="2025-01-15T11:00:00+00:00", cwd="C:\\Dev\\ExampleProject",
                 title=None, parent=None, store_format=STORE_FORMAT, meta=True, listing_tokens=None,
                 updated_ms=DAY_MS) -> Path:
    """One session folder. `tokens` is (input incl. cached, cached, output). `entries` are history entries."""
    folder = store_root(home) / session_id
    (folder / "chunks").mkdir(parents=True)
    (folder / "history-index").mkdir()
    (folder / "CURRENT").write_text(json.dumps({"session_id": session_id, "store_format": store_format,
                                                "store_format_minor": 10}), encoding="utf-8")
    if meta:
        usage = None if tokens is None else {"input_tokens": tokens[0], "cached_input_tokens": tokens[1],
                                             "output_tokens": tokens[2], "total_tokens": tokens[0] + tokens[2]}
        (folder / "meta.json").write_text(json.dumps({
            "session_id": session_id, "parent_session_id": parent, "start_time": start, "end_time": end,
            "title": title, "environment": {"working_directory": cwd}, "config": {"active_model": model},
            "token_usage": usage}), encoding="utf-8")
    # A subagent chat has a listing summary and no meta.json; its `parent` is its root chat. A root chat that stopped mid-run has a listing summary
    # with tokens (`listing_tokens`) and a meta.json without them (`tokens=None`).
    listing = tokens if session_id.startswith("child-") else listing_tokens
    if listing is not None:
        (folder / "listing-summary.json").write_text(json.dumps({"summary_version": 1, "entry": {"session": {
            "id": session_id, "rootSessionId": parent or "root", "updatedAt": updated_ms,
            "tokenUsage": {"inputTokens": listing[0], "cachedInputTokens": listing[1], "outputTokens": listing[2],
                           "totalTokens": listing[0] + listing[2]}}}}), encoding="utf-8")
    entries = list(entries)
    if entries:
        name = f"{session_id[:8]}aaaa.json"
        (folder / "chunks" / name).write_text(json.dumps(entries), encoding="utf-8")
        index = [[e["id"], e["type"], None, "turn-1", e["createdAt"], e["createdAt"], "completed"] for e in entries]
        (folder / "history-index" / name).write_text(
            json.dumps({"history_index_version": 1, "chunk": name, "entries": index}), encoding="utf-8")
    # the model's own context: no index file, so never read as chat
    (folder / "chunks" / "context.json").write_text(json.dumps([
        {"message": {"role": "user", "content": [{"type": "text", "text": "CONTEXT-ONLY injected text"}]},
         "source": "turn_start", "turn_id": "turn-1", "turn_index": 0}]), encoding="utf-8")
    return folder


def make_export(folder: Path, session_id: str, *, usage=(1000, 800, 100), outcome="finished", stop_reason=None,
                exit_code=0, model="mistral-5-0-flash", prices=(0.21, 0.025, 0.6), ended="2025-01-15T11:30:00Z",
                schema_version=1, subagents=()) -> Path:
    """`subagents`: (input incl. cached, cached, output) per subagent, on the run's model."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "export.json").write_text(json.dumps({
        "schema_version": schema_version, "outcome": outcome, "stop_reason": stop_reason, "error": None,
        "session_id": session_id, "exit_code": exit_code, "started_at": "2025-01-15T11:00:00Z", "ended_at": ended,
        "usage": {"input_tokens": usage[0], "cached_input_tokens": usage[1], "output_tokens": usage[2],
                  "total_tokens": usage[0] + usage[2]},
        "cost_usd": 0.0,
        "subagents": [{"session_id": f"child-{n}", "model": model, "usage": {
            "input_tokens": u[0], "cached_input_tokens": u[1], "output_tokens": u[2], "total_tokens": u[0] + u[2]}}
            for n, u in enumerate(subagents)],
        "config": {"active_model": model, "models": {model: {
            "input_price": prices[0], "cached_input_price": prices[1], "output_price": prices[2]}}}}),
        encoding="utf-8")
    return folder / "export.json"
