"""Count what Claude Code used on this PC, per local day, from its own transcripts.

Claude Code writes every chat to ~/.claude/projects/{folder}/{session}.jsonl, and each
subagent to {session}/subagents/*.jsonl. Every model reply there carries its token
usage, model and effort. This script adds them up and weighs them at API list prices,
so one number per day, per model, per kind of agent and per chat shows where the
tokens go.

    python claude-usage.py collect --device laptop --out-dir DIR [--days 2] [--history-dir HDIR]
    python claude-usage.py compare A.json B.json [...] --out FILE.md
    python claude-usage.py history --history-dir HDIR

collect writes {yyyyMMdd}-{device}.json and .md to DIR and prints one line per day, the share table and the cache
rebuild table. With
--history-dir it also writes a summary without folder names, chat titles or custom agent
names to HDIR/reports/{yyyyMMdd}-{device}-summary.json, and one row per day to
HDIR/history-{device}.csv (one file per PC, so two PCs never edit the same file). When an
add-on (addons/*/claude_usage.py) makes it read more than one account's folder, a day with two
accounts gets one row per account, with an account_hash column.
compare puts the JSON files of several PCs side by side.
history shows each PC's share per day from all history-*.csv files, and in a table of its own the list-price
estimate of Vibe per day and PC from the vibe-history-*.csv files.

collect also prints one table of the cost and work time per kind of work and per model ($, share of $, hours, share of hours), with the
Vibe chats of this PC in the same 100% (they come from scripts/vibe-usage.py). A kind is the autopilot stage of a
chat (from its SessionStart hook line, else its first message), else the first /rs: command of the chat, else
general; a reply of the rs-reviewer agent, or of a headless review run, is its own kind. The same table, per day
and without folder names, chat titles or ids, is in the summary under `shares`. It then prints the cache rebuilds per
kind of work and cause (first call, after compaction, after an idle gap of 5+ minutes, other), in the summary under
`cold_writes.by_kind`. Work time is the time from each
line to the next model reply or tool result, counted for the model of that reply; gaps over 10 minutes, waits for
a typed prompt, an answer or a foreground subagent are left out, and parallel subagents add up. A Vibe chat (mine or
an autopilot step) counts by the same rule, from the times of the entries in its chunks: gaps over 10 minutes, the wait
before a prompt and the wait for an answer to a question are left out; a subagent's run counts as a tool call of it.

What it cannot see: claude.ai chats (web, desktop chat, phone app), cloud sessions and
cloud scheduled tasks. They use the same plan but leave no transcript on this PC.
"""

import argparse
import csv
import functools
import hashlib
import importlib.util
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

ABOUT = __doc__  # for --help: an add-on's docstring replaces __doc__

# API list prices in USD per million tokens: (input, output, cache read).
# Source: https://platform.claude.com/docs/en/about-claude/pricing (read 2026-12-22).
# A model matches its own name, with or without a date: a new model needs its own line.
PRICES = {
    "claude-fable-5-2": (8.00, 40.00, 0.20),
    "claude-mythos-5-2": (8.00, 40.00, 0.20),
    "claude-fable-5-1": (10.00, 50.00, 0.25),
    "claude-mythos-5-1": (10.00, 50.00, 0.25),
    "claude-fable-5": (10.00, 50.00, 1.00),
    "claude-mythos-5": (10.00, 50.00, 1.00),
    "claude-opus-5-6": (4.00, 20.00, 0.20),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-opus-5": (5.00, 25.00, 0.50),
    "claude-opus-4-8": (5.00, 25.00, 0.50),
    "claude-opus-4-7": (5.00, 25.00, 0.50),
    "claude-opus-4-6": (5.00, 25.00, 0.50),
    "claude-opus-4-5": (5.00, 25.00, 0.50),
    "claude-sonnet-5-6": (2.00, 10.00, 0.10),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-sonnet-5": (2.00, 10.00, 0.20),
    "claude-sonnet-4-6": (3.00, 15.00, 0.30),
    "claude-sonnet-4-5": (3.00, 15.00, 0.30),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "claude-haiku-4-5": (1.00, 5.00, 0.10),
}
# Haiku 5.5 costs more above 100K prompt tokens.
HAIKU_55_LONG = (0.50, 2.50, 0.05)
WRITE_5M, WRITE_1H = 1.25, 2.0  # cache write price as a multiple of the input price
FAST_FACTOR = 2.0  # every model with a fast mode costs twice the standard price in it
WEB_SEARCH_USD = 0.01  # per search
COLD_WRITE_TOKENS = 20_000  # a write this big, larger than the cache read, rebuilt the cache
KEEP_REPORTS = 60  # days a full report stays in --out-dir
IDLE_GAP_SECONDS = 300  # a rebuild after this long without a call counts as "after an idle gap" (the shortest cache life)
COLD_CAUSES = ("first call", "after compaction", "after an idle gap", "other")

KINDS = ("input", "cache_write", "cache_read", "output")


def price_for(model, prompt_tokens):
    """Returns (input, output, cache read) in $ per million tokens, or None for a model without a price."""
    name = re.sub(r"-\d{8}$", "", model)
    if name == "claude-haiku-5-5" and prompt_tokens > 100_000:
        return HAIKU_55_LONG
    return PRICES.get(name)


def usd(model, usage, speed, prompt=None):
    """API-equivalent cost of one reply, or None when the model has no known price. `prompt`: the prompt size that sets
    the price, when `usage` holds only a part of the reply's tokens."""
    cache_write = usage.get("cache_creation_input_tokens") or 0
    split = usage.get("cache_creation") or {}
    write_1h = split.get("ephemeral_1h_input_tokens") or 0
    write_5m = cache_write - write_1h
    price = price_for(model, prompt or (usage.get("input_tokens") or 0) + cache_write + (usage.get("cache_read_input_tokens") or 0))
    if price is None:
        return None
    inp, out, read = price
    cost = (
        (usage.get("input_tokens") or 0) * inp
        + write_5m * inp * WRITE_5M
        + write_1h * inp * WRITE_1H
        + (usage.get("cache_read_input_tokens") or 0) * read
        + (usage.get("output_tokens") or 0) * out
    ) / 1_000_000
    if speed == "fast":
        cost *= FAST_FACTOR
    searches = (usage.get("server_tool_use") or {}).get("web_search_requests") or 0
    return cost + searches * WEB_SEARCH_USD


def reply_of(rec):
    """(key, rank) of an assistant record that carries usage, else None. A reply is written once per content block, and a
    fork or a resumed chat can copy it into another file: count it once, the copy with the most tokens, the main chat's
    on a tie."""
    msg = rec.get("message") or {}
    usage = msg.get("usage")
    if not usage or msg.get("model") == "<synthetic>":
        return None
    size = sum(usage.get(k) or 0 for k in ("output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    return (msg.get("id") or rec.get("uuid"), rec.get("requestId")), (size, not rec.get("isSidechain"))


def chat_usd(paths):
    """(list price of the replies in these transcripts, each counted once; the models with no known price). A file that
    is not there counts as empty."""
    replies = {}
    for path in paths:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"usage"' not in line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:  # a line still being written
                        continue
                    found = reply_of(rec) if rec.get("type") == "assistant" else None
                    if found and (found[0] not in replies or found[1] > replies[found[0]][0]):
                        replies[found[0]] = (found[1], rec["message"])
        except FileNotFoundError:
            continue
    total, unpriced = 0.0, set()
    for _, msg in replies.values():
        cost = usd(msg.get("model") or "?", msg["usage"], msg["usage"].get("speed"))
        if cost is None:
            unpriced.add(msg.get("model") or "?")
        else:
            total += cost
    return total, unpriced


def short_hash(value):
    return hashlib.sha256(value.encode()).hexdigest()[:8] if value else None


def account_uuid(config_file):
    """The accountUuid of the login a `.claude.json` holds, or None."""
    try:
        return (json.loads(Path(config_file).read_text(encoding="utf-8")).get("oauthAccount") or {}).get("accountUuid")
    except (OSError, ValueError, AttributeError):
        return None


def primary_folder(config):
    """(projects folder, `primary`, accountUuid of its login) of ~/.claude, or of the folder `config` names."""
    home = Path.home()
    folder = Path(config) if config else home / ".claude"
    login = folder / ".claude.json" if folder != home / ".claude" else home / ".claude.json"
    return folder / "projects", "primary", account_uuid(login)


def transcript_folders():
    """[(projects folder, label, accountUuid of the login in that folder)]: ~/.claude, or CLAUDE_CONFIG_DIR. An add-on
    can add folders. Only labels and short hashes ever leave this script: no email, organisation name or chat title.
    transcript-stats.py and an add-on's chat miner load this and `account_label`, so the rule is written once."""
    return [primary_folder(os.environ.get("CLAUDE_CONFIG_DIR"))]


def account_label(uuid, folder_label, folders):
    """A chat's account: the label of the folder whose login is its session-owner accountUuid, else the short hash of
    the uuid (a login that left the folder), else the label of the folder the chat file sits in."""
    for _, label, login in folders:
        if uuid and uuid == login:
            return label
    return short_hash(uuid) or folder_label


def project_of(cwd):
    if not cwd:
        return "?"
    parts = Path(cwd).parts
    for i, part in enumerate(parts):
        if part.lower().endswith(".worktrees"):  # the older folder: {repo}.worktrees/{slug}
            return part[: -len(".worktrees")] + " (worktree)"
        if part.lower() == "( local )" and parts[i + 1 : i + 2] == ("worktrees",) and parts[i + 2 : i + 3]:
            return parts[i + 2] + " (worktree)"  # ( local )/worktrees/{repo}/{slug}
    if "Temp" in parts or "tmp" in parts:
        return "(temp folder)"
    if Path(cwd) == Path.home():
        return "(home folder)"
    return parts[-1]


def new_bucket():
    return {"usd": 0.0, "requests": 0, **{k: 0 for k in KINDS}}


def add(bucket, tokens, cost):
    bucket["usd"] += cost
    bucket["requests"] += 1
    for k in KINDS:
        bucket[k] += tokens[k]


def context_band(prompt):
    if prompt < 100_000:
        return "<100K"
    if prompt < 200_000:
        return "100-200K"
    if prompt < 500_000:
        return "200-500K"
    return ">=500K"


STAMPS = re.compile(r'"uuid":"([^"]+)","timestamp":"([^"]+)"')  # side by side in every tool result line of Claude Code
TIMESTAMP, UUID, TOOL_USE_ID = (re.compile(r'"%s":"([^"]+)"' % key) for key in ("timestamp", "uuid", "tool_use_id"))


def read_replies(root, since):
    """Yield (file, record) for model replies, session metadata, typed prompts, tool results and the autopilot's hook
    line in files touched since `since`. A tool result (often a big line) is read with a pattern, not as JSON:
    {"type": "tool_result", "timestamp", "uuid", "ids"}."""
    cutoff = since.timestamp() - 3600
    for path in root.rglob("*.jsonl"):
        try:
            if path.stat().st_mtime < cutoff:
                continue
            with path.open(encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"type":"user"' in line and '"type":"tool_result"' in line:
                        stamps = STAMPS.search(line)
                        if stamps:
                            uuid, stamp = stamps.groups()
                        else:  # another key order: the two keys apart
                            found = TIMESTAMP.search(line), UUID.search(line)
                            stamp, uuid = (f.group(1) if f else None for f in found)
                        tool = TOOL_USE_ID.search(line)
                        ids = [tool.group(1)] if tool else []
                        if line.count('"type":"tool_result"') > 1:  # a parallel batch: one line, several results
                            ids = TOOL_USE_ID.findall(line)
                        yield path, {"type": "tool_result", "uuid": uuid, "timestamp": stamp, "ids": ids}
                        continue
                    # The five meta types are written out: a generator per line costs seconds over a million lines
                    if not ('"assistant"' in line or '"type":"user"' in line or "custom-title" in line or "ai-title" in line
                            or "agent-name" in line or "session-owner" in line or "cost-state" in line
                            or ("unattended, stage" in line and "SessionStart" in line)):
                        continue
                    try:
                        yield path, json.loads(line)
                    except json.JSONDecodeError:
                        continue
        except OSError as exc:
            print(f"warning: cannot read {path}: {exc}", file=sys.stderr)


def cold_cause(rec, before, prompt):
    """Returns why a cache was rebuilt: a chat's first call, a compaction (the prompt shrank to under half), an idle gap, or other."""
    if before is None:
        return "first call"
    usage = before["message"]["usage"]
    before_prompt = sum(usage.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    if prompt * 2 < before_prompt:
        return "after compaction"
    gap = datetime.fromisoformat(rec["timestamp"].replace("Z", "+00:00")) - datetime.fromisoformat(before["timestamp"].replace("Z", "+00:00"))
    if gap.total_seconds() >= IDLE_GAP_SECONDS:
        return "after an idle gap"
    return "other"


STAGES = ("design", "build", "change", "ask", "review")  # the autopilot's stages
OWN_COMMANDS = ("autopilot", "design", "health", "review", "improve", "maintain", "takeover", "pr-comments")  # /rs: commands, a whitelist so no other text becomes a label
STAGE_HOOK = re.compile(r"unattended, stage (%s)\b" % "|".join(STAGES))  # the line of the autopilot's SessionStart hook
STAGE_FIRST = re.compile(r"^Autopilot, .*? \((%s)\):" % "|".join(STAGES))  # the first message of a stage chat, also of a resumed one
COMMAND = re.compile(r"<command-name>/rs:(%s)</command-name>" % "|".join(OWN_COMMANDS))
REVIEWER_AGENT = "rs-reviewer"
REVIEWER_RUN = "Review branch `"  # the first message of the autopilot's headless review of a Vibe build
REVIEWER_KIND = "review (reviewer)"
WAIT_TOOLS = ("AskUserQuestion", "Agent", "Task")  # a result of these is a wait for me or for a subagent that counts itself
MAX_GAP_SECONDS = 600  # a longer gap between two lines is a break, not work
NEW_SHARE = lambda: {"usd": 0.0, "seconds": 0.0}


def chat_of(path):
    """Returns the chat a transcript file belongs to: the file name, or for a subagent the folder of its parent chat."""
    return path.parent.parent.name if path.parent.name == "subagents" else path.stem


@functools.lru_cache(maxsize=None)
def family(model):
    """Returns the model family: `opus` for claude-opus-5-5; another model (Vibe's) stays as it is."""
    found = re.match(r"claude-([a-z]+)-", model)
    return found.group(1) if found else model


def prompt_text(rec):
    content = (rec.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text") or "" for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


class Work:
    """Kind of work of each chat, and the work time per kind, day and model, from the lines of every transcript.
    Feed it every record in file order with `see`; ask `kind` and read `seconds` after the last one."""

    def __init__(self):
        self.stage, self.first, self.command = {}, {}, {}  # chat -> its hook stage / first-message kind / first /rs: command
        self.seconds = defaultdict(float)  # (chat, reviewer agent?, local day, model family) -> work seconds
        # file -> [stamp of the previous line, model of the last reply, was it a reviewer, ids of wait tools, its chat, is it the main chat file]
        self.files = {}
        self.days = {}  # "yyyy-mm-ddThh:mm" of a stamp (UTC) -> its local day
        self.uuids = set()  # a fork or a resumed chat copies lines into another file: count each once

    def kind(self, chat, reviewer=False):
        if reviewer or self.first.get(chat) == "reviewer":
            return REVIEWER_KIND
        stage = self.stage.get(chat) or self.first.get(chat)
        if stage:
            return f"{stage} (stage)"
        return f"{self.command[chat]} (own chat)" if chat in self.command else "general"

    def see(self, path, rec):
        kind, uuid = rec.get("type"), rec.get("uuid")
        if kind not in ("user", "tool_result", "assistant", "attachment") or (kind != "attachment" and not rec.get("timestamp")):
            return
        state = self.files.get(path)  # one lookup per line: path arithmetic is slow at this many lines
        if state is None:
            state = self.files[path] = [None, None, False, set(), chat_of(path), path.parent.name != "subagents"]
        chat, main = state[4], state[5]
        if kind == "attachment":
            found = main and STAGE_HOOK.search(str(rec.get("attachment")))
            if found:
                self.stage.setdefault(chat, found.group(1))
            return
        content = (rec.get("message") or {}).get("content")
        result = kind == "user" and isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)
        if kind == "user" and not result and main and not rec.get("isMeta"):  # a copy of the line in another file still tells this chat's kind
            text = prompt_text(rec)
            if chat not in self.first:
                found = STAGE_FIRST.match(text)
                self.first[chat] = found.group(1) if found else "reviewer" if text.startswith(REVIEWER_RUN) else ""
            found = COMMAND.search(text)
            if found:
                self.command.setdefault(chat, found.group(1))
        if uuid:
            if uuid in self.uuids:
                return
            self.uuids.add(uuid)
        text = rec["timestamp"]
        stamp = datetime.fromisoformat(text)  # Python 3.11 and later read the trailing Z
        before, state[0] = state[0], stamp
        if result:
            rec = {"ids": [b.get("tool_use_id") for b in content if isinstance(b, dict)]}
            kind = "tool_result"
        if kind == "user":  # a typed prompt: the wait before it is not work
            return
        if kind == "tool_result":
            if before is not None and state[1] and not state[3].intersection(rec["ids"]):
                self.credit(chat, state[2], before, stamp, state[1], text)
            return
        model = (rec.get("message") or {}).get("model")
        if not model or model == "<synthetic>":
            return
        reviewer = rec.get("attributionAgent") == REVIEWER_AGENT
        if before is not None:
            self.credit(chat, reviewer, before, stamp, family(model), text)
        state[1], state[2] = family(model), reviewer
        for block in (rec.get("message") or {}).get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") in WAIT_TOOLS:
                state[3].add(block.get("id"))

    def credit(self, chat, reviewer, before, stamp, model, text):
        gap = (stamp - before).total_seconds()
        if 0 <= gap <= MAX_GAP_SECONDS:
            day = self.days.get(text[:16])  # the local day of each minute: a small cache, and right for every UTC offset
            if day is None:
                day = self.days[text[:16]] = stamp.astimezone().date().isoformat()
            self.seconds[(chat, reviewer, day, model)] += gap


def vibe_usage():
    """Returns the module of scripts/vibe-usage.py, loaded by path like that script loads vibe_store.py."""
    path = Path(__file__).resolve().parent / "vibe-usage.py"
    spec = importlib.util.spec_from_file_location("vibe_usage", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


VIBE_ASK_TOOL = "ui.ask_user_question"  # Vibe's question tool: from its call to its answer is a wait for me


def vibe_work_seconds(folder, read_json):
    """Returns the work seconds of one Vibe chat folder, by the same rule as a Claude chat: the gaps of at most
    MAX_GAP_SECONDS between the entries of the chat (each entry's createdAt, and its updatedAt when a tool call ends),
    without the wait before a prompt (typed, or the prompt of a `vibe -p` run) or for an answer to a question."""
    entries = {}
    for path in Path(folder, "chunks").glob("*.json"):
        chunk = read_json(path)
        if not isinstance(chunk, list):
            sys.exit(f"error: {path} is not a list of entries: Vibe's store format changed, update vibe_work_seconds in this script.")
        for entry in chunk:
            if isinstance(entry, dict) and entry.get("type") and isinstance(entry.get("createdAt"), int):
                entries[entry.get("id")] = entry  # a resumed chat can copy an entry into a later chunk
    events, waits = [], []  # (ms, does the gap before it count); (start ms, end ms) of each question
    for entry in entries.values():
        start, end = entry["createdAt"], entry.get("updatedAt")
        events.append((start, not (entry["type"] == "message" and entry.get("role") == "user")))
        if isinstance(end, int) and end > start:
            events.append((end, True))
            if (entry.get("detail") or {}).get("toolName") == VIBE_ASK_TOOL:
                waits.append((start, end))
    events.sort()
    total = 0.0
    for (before, _), (stamp, counts) in zip(events, events[1:]):
        if counts and 0 <= stamp - before <= MAX_GAP_SECONDS * 1000:
            total += stamp - before - sum(max(0, min(stamp, end) - max(before, start)) for start, end in waits)
    return total / 1000


def autopilot_steps():
    """Returns {Vibe chat id: kind} from the exit.json of each autopilot Vibe step: a build or fix step is build (or
    change), a review step is review. A Vibe check counts for the stage that started it."""
    home = os.environ.get("RS_AUTOPILOT_HOME") or str(Path.home() / ".rs-autopilot")
    steps = {}

    def read_exit(path):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            sys.exit(f"error: cannot read {path} ({exc}): the autopilot's Vibe exit.json changed, update autopilot_steps in this script.")

    for folder in sorted(Path(home, "items").glob("*/vibe")):
        stage = "build"  # a fix round belongs to the build or change step before it
        for path in sorted(folder.glob("*/exit.json")):
            data = read_exit(path)
            phase = path.parent.name.split("-", 1)[-1]
            if not phase.startswith(("review", "fix", "checks")):
                stage = "change" if phase.startswith("change") else "build"
            kind = "review" if phase.startswith("review") else stage
            if data.get("sessionId"):  # a run that never started Vibe (not installed) has no chat
                steps[data["sessionId"]] = f"{kind} (stage)"  # a resumed step reuses its chat, and the chat has all its runs
    for path in sorted(Path(home, "reviews").glob("*/vibe/exit.json")):  # a RS.AI review round on Vibe
        data = read_exit(path)
        if data.get("sessionId"):
            steps[data["sessionId"]] = "review (stage)"
    for path in sorted(Path(home, "vibe-checks").glob("*/*/run/exit.json")):
        data = read_exit(path)
        if data.get("sessionId"):
            stage = path.parts[-3].split("-")[2]  # the run's folder: {date}-{time}-{stage}-{name}-{random}
            steps[data["sessionId"]] = f"{stage} (stage)"
    return steps


def vibe_shares(vibe, day_keys):
    """Returns [(day, kind, model, usd, seconds)] for the Vibe chats of this PC on those days: an autopilot step takes its
    stage, any other chat is general; the seconds are the chat's work time (vibe_work_seconds). A whole chat counts on
    the day it started, or, when that is before these days, on the day of its last activity."""
    if not vibe.store.SESSIONS.is_dir():
        return []
    steps = autopilot_steps()
    rows = []
    for row in vibe.session_rows():
        day = row["day"] if row["day"] in day_keys else row["last"]
        if day in day_keys:
            folder = vibe.store.SESSIONS / row["id"]
            if not folder.is_dir():
                sys.exit(f"error: no Vibe chat folder {folder} for session {row['id']}: Vibe's store layout changed, update vibe_shares in this script.")
            if row["usd"] is None:
                sys.exit(f"error: no price for {row['model']}. Add it to PRICES in scripts/vibe-usage.py, then run it again. "
                         "Nothing was written.")
            rows.append((day, steps.get(row["id"], "general"), row["model"], row["usd"],
                         vibe_work_seconds(folder, vibe.read_json)))
    return rows


SHARE_ORDER = ("general", "(own chat)", "autopilot (own chat)", "ask (stage)", "design (stage)", "build (stage)",
               "review (stage)", REVIEWER_KIND, "change (stage)")


def kind_order(kind):
    """Returns the place of a kind of work in the share table, in the order work happens: my own chats first, then the
    autopilot chat and its stages, from research and design to build, review and change. Unknown kinds go last."""
    if kind in SHARE_ORDER:
        return SHARE_ORDER.index(kind)
    return 1 if kind.endswith("(own chat)") else len(SHARE_ORDER)


def share_table(per_day):
    """Returns a markdown table over all days: per kind of work its total, then (when it used more than one model) each
    model, and at the bottom each model over all kinds; each row has its $, share of $, work hours and share of hours."""
    cells = defaultdict(lambda: defaultdict(NEW_SHARE))
    for d in per_day.values():
        for kind, models in d["shares"].items():
            for model, b in models.items():
                cells[kind][model]["usd"] += b["usd"]
                cells[kind][model]["seconds"] += b["seconds"]
    usd = sum(b["usd"] for models in cells.values() for b in models.values())
    secs = sum(b["seconds"] for models in cells.values() for b in models.values())

    def total(shares):
        return {"usd": sum(b["usd"] for b in shares), "seconds": sum(b["seconds"] for b in shares)}

    def row(kind, model, b):
        return (f"| {kind} | {model} | {money(b['usd'])} | {b['usd'] / (usd or 1):.0%} "
                f"| {b['seconds'] / 3600:.1f} | {b['seconds'] / (secs or 1):.0%} |")

    def rows(kind, models):
        ordered = sorted(models.items(), key=lambda mb: -mb[1]["usd"])
        if len(ordered) == 1:
            return [row(kind, *ordered[0])]
        return [row(kind, "all", total(models.values()))] + [row("", model, b) for model, b in ordered]

    out = ["| kind of work | model | $ | % of $ | hours | % of hours |", "|---|---|---:|---:|---:|---:|"]
    for kind, models in sorted(cells.items(), key=lambda kv: (kind_order(kv[0]), -total(kv[1].values())["usd"])):
        out += rows(kind, models)
    per_model = defaultdict(NEW_SHARE)
    for models in cells.values():
        for model, b in models.items():
            per_model[model]["usd"] += b["usd"]
            per_model[model]["seconds"] += b["seconds"]
    out += rows("**all kinds**", per_model)
    days = sorted(per_day)
    return (f"Cost and work time per kind of work and model, {days[0]} to {days[-1]}.\n"
            "$: list-price weight, not money spent (API list price for Claude, the list-price estimate for Vibe). "
            "Hours: work time, the gaps of at most 10 minutes between events, without waits for a typed prompt or an answer, "
            "the same for Claude and Vibe. Each % is a share of all rows together.\n\n" + "\n".join(out))


def collect(args):
    folders = [f for f in transcript_folders() if f[0].is_dir()]
    if not folders:
        sys.exit(f"error: no transcripts folder at {transcript_folders()[0][0]}. Set CLAUDE_CONFIG_DIR if Claude Code keeps its files elsewhere.")

    today = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    start = today - timedelta(days=args.days - 1)
    day_keys = [(start + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(args.days)]

    days = {d: {"total": new_bucket(), "by_model": defaultdict(new_bucket), "by_agent": defaultdict(new_bucket),
                "by_model_agent": defaultdict(new_bucket), "by_project": defaultdict(new_bucket), "by_hour": defaultdict(new_bucket),
                "by_entrypoint": defaultdict(new_bucket), "by_context": defaultdict(new_bucket),
                "by_account": defaultdict(new_bucket),
                "cold_writes": {"count": 0, "tokens": 0, "usd": 0.0, "by_cause": {c: {"count": 0, "usd": 0.0} for c in COLD_CAUSES},
                                "by_kind": defaultdict(lambda: defaultdict(lambda: {"count": 0, "usd": 0.0}))},
                "shares": defaultdict(lambda: defaultdict(NEW_SHARE)),
                "thinking_tokens": 0} for d in day_keys}
    work = Work()
    sessions = defaultdict(lambda: {"title": None, "project": None, "usd_by_day": defaultdict(float), "requests": 0,
                                    "models": set(), "agents": defaultdict(float), "first": None, "last": None,
                                    "entrypoints": set(), "peak_prompt": 0, "all_usd": 0.0, "cost_state_usd": None,
                                    "earliest": None})
    titles = {}
    accounts, orgs, versions = set(), set(), set()
    unknown_models = defaultdict(int)
    replies = {}
    first_reply = None  # the oldest reply still on disk: Claude Code deletes old transcripts
    owners = defaultdict(set)  # reply key -> chats whose files hold it
    session_uuid, session_folder = {}, {}  # chat -> its session-owner accountUuid, and the folder label its file sits in
    account_hashes = defaultdict(set)  # account label -> short hashes of its uuids (to tell whether two PCs share an account)

    def records():
        for root, folder_label, _ in folders:
            for path, rec in read_replies(root, start):
                if rec.get("sessionId"):
                    session_folder.setdefault(rec["sessionId"], folder_label)
                yield path, rec

    for path, rec in records():
        work.see(path, rec)
        kind = rec.get("type")
        sid = rec.get("sessionId")
        if kind in ("custom-title", "ai-title", "agent-name"):
            rank = {"custom-title": 0, "agent-name": 1, "ai-title": 2}[kind]
            text = rec.get("customTitle") or rec.get("agentName") or rec.get("aiTitle")
            if sid and text and rank <= titles.get(sid, (9, None))[0]:
                titles[sid] = (rank, text)
        elif kind == "session-owner":
            accounts.add(rec.get("accountUuid") or "")
            orgs.add(rec.get("organizationUuid") or "")
            if sid and rec.get("accountUuid"):
                session_uuid[sid] = rec["accountUuid"]  # a subagent's records carry its parent's sessionId
        elif kind == "cost-state" and sid:
            sessions[sid]["cost_state_usd"] = rec.get("totalCostUSD")
        elif kind == "assistant":
            found = reply_of(rec)
            if not found:
                continue
            key, rank = found
            owners[key].add(sid)
            rec["_chat"] = chat_of(path)
            if key not in replies or rank > replies[key][0]:
                replies[key] = (rank, rec)

    # The call before each reply in the same chat or subagent, to tell why a cache was rebuilt.
    previous = {}
    last_in_chain = {}
    for _, rec in sorted(replies.values(), key=lambda item: item[1]["timestamp"]):
        chain = (rec.get("sessionId"), rec.get("agentId"))
        previous[id(rec)] = last_in_chain.get(chain)
        last_in_chain[chain] = rec

    for _, rec in replies.values():
        sid = rec.get("sessionId")
        msg = rec["message"]
        usage = msg["usage"]
        model = msg.get("model") or "?"
        stamp = datetime.fromisoformat(rec["timestamp"].replace("Z", "+00:00")).astimezone()
        cost = usd(model, usage, usage.get("speed"))
        if cost is None:
            unknown_models[model] += 1
            continue
        session = sessions[sid]
        session["all_usd"] += cost
        first_reply = min(filter(None, [first_reply, stamp.strftime("%Y-%m-%d")]))
        session["earliest"] = min(filter(None, [session["earliest"], stamp]))
        day = stamp.strftime("%Y-%m-%d")
        if day not in days:
            continue

        versions.add(rec.get("version") or "?")
        cache_write = usage.get("cache_creation_input_tokens") or 0
        cache_read = usage.get("cache_read_input_tokens") or 0
        tokens = {"input": usage.get("input_tokens") or 0, "cache_write": cache_write,
                  "cache_read": cache_read, "output": usage.get("output_tokens") or 0}
        prompt = tokens["input"] + cache_write + cache_read
        agent = rec.get("attributionAgent") or ("subagent (type not recorded)" if rec.get("isSidechain") else "main chat")
        effort = rec.get("effort") or "?"
        entry = rec.get("entrypoint") or "?"
        entry = {"cli": "interactive (cli)", "sdk-cli": "headless (claude -p / SDK)"}.get(entry, entry)
        if usage.get("speed") == "fast":
            effort += ", fast"

        d = days[day]
        add(d["total"], tokens, cost)
        add(d["by_model"][f"{model} @ {effort}"], tokens, cost)
        add(d["by_agent"][agent], tokens, cost)
        add(d["by_model_agent"][f"{model} @ {effort}{MODEL_AGENT_SEP}{agent}"], tokens, cost)
        add(d["by_project"][project_of(rec.get("cwd"))], tokens, cost)
        add(d["by_hour"][stamp.strftime("%H")], tokens, cost)
        add(d["by_entrypoint"][entry], tokens, cost)
        add(d["by_context"][context_band(prompt)], tokens, cost)
        uuid = session_uuid.get(sid)
        acct = account_label(uuid, session_folder.get(sid, "primary"), folders)
        add(d["by_account"][acct], tokens, cost)
        work_kind = work.kind(rec["_chat"], rec.get("attributionAgent") == REVIEWER_AGENT)
        d["shares"][work_kind][family(model)]["usd"] += cost
        if uuid:
            account_hashes[acct].add(short_hash(uuid))
        session["account"] = acct
        d["thinking_tokens"] += (usage.get("output_tokens_details") or {}).get("thinking_tokens") or 0
        if cache_write >= COLD_WRITE_TOKENS and cache_write > cache_read:
            d["cold_writes"]["count"] += 1
            d["cold_writes"]["tokens"] += cache_write
            write_only = dict(usage, input_tokens=0, cache_read_input_tokens=0, output_tokens=0, server_tool_use={})
            write_usd = usd(model, write_only, usage.get("speed"), prompt) or 0.0
            d["cold_writes"]["usd"] += write_usd
            why = cold_cause(rec, previous.get(id(rec)), prompt)
            for cause in (d["cold_writes"]["by_cause"][why], d["cold_writes"]["by_kind"][work_kind][why]):
                cause["count"] += 1
                cause["usd"] += write_usd

        session["usd_by_day"][day] += cost
        session["requests"] += 1
        session["models"].add(model)
        session["agents"][agent] += cost
        session["entrypoints"].add(entry)
        session["project"] = session["project"] or project_of(rec.get("cwd"))
        session["peak_prompt"] = max(session["peak_prompt"], prompt)
        session["first"] = min(filter(None, [session["first"], stamp]))
        session["last"] = max(filter(None, [session["last"], stamp]))

    if unknown_models:  # before any file is written: the report and history would miss these replies
        found = ", ".join(f"{model} ({count} replies)" for model, count in sorted(unknown_models.items()))
        sys.exit(f"error: no price for {found}. Add each model to PRICES in this script, from "
                 "https://platform.claude.com/docs/en/about-claude/pricing, then run it again. Nothing was written.")

    for (chat, reviewer, day, model), seconds in work.seconds.items():
        if day in days:
            days[day]["shares"][work.kind(chat, reviewer)][model]["seconds"] += seconds
    for day, kind, model, usd_value, seconds in vibe_shares(vibe_usage(), day_keys):
        days[day]["shares"][kind][model]["usd"] += usd_value
        days[day]["shares"][kind][model]["seconds"] += seconds

    active = {sid: s for sid, s in sessions.items() if s["requests"]}
    for sid, s in active.items():
        s["title"] = titles.get(sid, (9, "(untitled)"))[1].replace("|", "/")
    top = sorted(active.items(), key=lambda kv: -sum(kv[1]["usd_by_day"].values()))[: args.top]
    # Claude Code's own total per chat, as a check on the prices here. Only chats that started in
    # the window (an older chat can have subagent files this run skips) and that share no reply
    # with another chat (a resumed or forked chat carries its parent's total along).
    shared = {sid for chats in owners.values() if len(chats) > 1 for sid in chats}
    checked = [s for sid, s in active.items()
               if s["cost_state_usd"] and s["earliest"] >= start and sid not in shared]

    report = {
        "device": args.device,
        "generated": datetime.now().astimezone().isoformat(timespec="minutes"),
        "days": day_keys,
        "first_reply_day": first_reply,
        "account": sorted(filter(None, (short_hash(a) for a in accounts))),
        "split_accounts": len(folders) > 1,  # more than one account's folder was read: reports and history split by account
        "account_hashes": {label: sorted(h) for label, h in sorted(account_hashes.items())},
        "organization": sorted(filter(None, (short_hash(o) for o in orgs))),
        "claude_code_versions": sorted(versions),
        "sessions_active": len(active),
        "cost_state_check": {
            "sessions": len(checked),
            "claude_code_usd": round(sum(s["cost_state_usd"] for s in checked), 2),
            "this_script_usd": round(sum(s["all_usd"] for s in checked), 2),
        },
        "per_day": {day: {
            "total": d["total"], "thinking_tokens": d["thinking_tokens"],
            "cold_writes": {**d["cold_writes"], "by_kind": {kind: {c: {"count": v["count"], "usd": round(v["usd"], 4)} for c, v in causes.items()}
                                                            for kind, causes in sorted(d["cold_writes"]["by_kind"].items())}},
            **{name: dict(sorted(d[name].items(), key=lambda kv: -kv[1]["usd"]))
               for name in ("by_model", "by_agent", "by_model_agent", "by_project", "by_entrypoint", "by_context", "by_account")},
            "by_hour": dict(sorted(d["by_hour"].items())),
            "shares": {kind: {model: {k: round(v, 4) for k, v in b.items()} for model, b in models.items()}
                       for kind, models in sorted(d["shares"].items())},
        } for day, d in days.items()},
        "top_sessions": [{
            "title": s["title"], "project": s["project"], "account": s.get("account"),
            "usd_by_day": {k: round(v, 2) for k, v in s["usd_by_day"].items()},
            "requests": s["requests"], "models": sorted(s["models"]),
            "usd_by_agent": {k: round(v, 2) for k, v in sorted(s["agents"].items(), key=lambda kv: -kv[1])},
            "entrypoints": sorted(s["entrypoints"]), "peak_prompt_tokens": s["peak_prompt"],
            "first": s["first"].strftime("%Y-%m-%d %H:%M"), "last": s["last"].strftime("%Y-%m-%d %H:%M"),
        } for _, s in top],
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = out_dir / f"{datetime.now().strftime('%Y%m%d')}-{args.device}"
    stem.with_suffix(".json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    markdown = render(report)
    stem.with_suffix(".md").write_text(markdown, encoding="utf-8")
    oldest = f"{datetime.now() - timedelta(days=KEEP_REPORTS):%Y%m%d}"
    for old in out_dir.glob(f"*-{args.device}.*"):  # they name folders and chats, so they do not stay for good
        if re.fullmatch(rf"\d{{8}}-{re.escape(args.device)}\.(?:json|md)", old.name) and old.name[:8] < oldest:
            old.unlink()
    for day, d in report["per_day"].items():  # short, so a chat that runs it reads little
        print(f"{day}: {money(d['total']['usd'])}, {d['total']['requests']} requests")
    print(f"Oldest reply in the chats read: {first_reply}. Written: {stem.with_suffix('.json')} and .md\n")
    print(share_table(report["per_day"]))
    print("\n" + rebuild_table(report["per_day"]))
    if args.history_dir:
        print(f"History: {write_history(report, Path(args.history_dir))}")


# Agents that ship with Claude Code. Any other agent name can name a project or an employer.
BUILT_IN_AGENTS = {"main chat", "subagent (type not recorded)", "fork", "general-purpose", "Explore", "Plan",
                   "web-fetch", "claude", "claude-code-guide", "statusline-setup"}
MODEL_AGENT_SEP = " · "  # a by_model_agent key: "{model} @ {effort} · {who}"
HISTORY_FIELDS = ["date", "pc", "api_usd", "requests", "output", "cache_write", "cache_read", "input", "account"]


def work_free(report):
    """The report without folder names, chat titles or custom agent names: safe for a personal repo."""
    per_day = {}
    for day, d in report["per_day"].items():
        agents = defaultdict(new_bucket)
        for name, bucket in d["by_agent"].items():
            merged = agents[name if name in BUILT_IN_AGENTS else "custom agent"]
            for key, value in bucket.items():
                merged[key] += value
        pairs = defaultdict(new_bucket)
        for name, bucket in d.get("by_model_agent", {}).items():
            model, _, who = name.rpartition(MODEL_AGENT_SEP)
            merged = pairs[f"{model}{MODEL_AGENT_SEP}{who if who in BUILT_IN_AGENTS else 'custom agent'}"]
            for key, value in bucket.items():
                merged[key] += value
        per_day[day] = {k: v for k, v in d.items() if k not in ("by_project", "by_agent", "by_model_agent")}
        per_day[day]["by_agent"] = dict(sorted(agents.items(), key=lambda kv: -kv[1]["usd"]))
        per_day[day]["by_model_agent"] = dict(sorted(pairs.items(), key=lambda kv: -kv[1]["usd"]))
    summary = {k: v for k, v in report.items() if k not in ("per_day", "top_sessions")}
    summary["per_day"] = per_day
    return summary


def write_history(report, folder):
    """Writes the work-free summary and this PC's rows (one per day, or one per account on a day more than one account's
    folder was read and more than one account was used; a new run replaces the day's rows)."""
    reports = folder / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    summary = reports / f"{datetime.now().strftime('%Y%m%d')}-{report['device']}-summary.json"
    summary.write_text(json.dumps(work_free(report), indent=1), encoding="utf-8")
    path = folder / f"history-{report['device']}.csv"
    rows = defaultdict(list)  # date -> its rows: one, or one per account on a day more than one account was used
    if path.exists():
        with path.open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                rows[row["date"]].append(row)

    def row_of(day, bucket, account, hashes=None):
        return {"date": day, "pc": report["device"], "api_usd": f"{bucket['usd']:.2f}", "requests": bucket["requests"],
                "output": bucket["output"], "cache_write": bucket["cache_write"], "cache_read": bucket["cache_read"],
                "input": bucket["input"], "account": account, **({"account_hash": hashes} if hashes is not None else {})}

    for day, d in report["per_day"].items():
        t = d["total"]
        if not report["first_reply_day"] or day < report["first_reply_day"]:
            continue  # no transcript of that day is left, so 0 would be wrong
        if sum(int(row["requests"]) for row in rows.get(day, [])) > t["requests"]:
            continue  # fewer requests means Claude Code deleted transcripts of that day since: keep the rows. A lower $ can be a new price
        accounts = d.get("by_account") or {}
        if report.get("split_accounts") and len(accounts) > 1:  # more than one account that day: one row each, labels and short hashes only
            hashes = report.get("account_hashes") or {}
            rows[day] = [row_of(day, b, label, " ".join(hashes.get(label, []))) for label, b in sorted(accounts.items())]
        else:  # one account: the row as it always was
            rows[day] = [row_of(day, t, " ".join(report["account"]))]
    fields = HISTORY_FIELDS + (["account_hash"] if any("account_hash" in r for rs in rows.values() for r in rs) else [])
    temp = path.with_name(f"{path.name}.tmp")  # a stop mid-write must not lose the days before
    with temp.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fields)
        writer.writeheader()
        writer.writerows(r for day in sorted(rows) for r in rows[day])
    os.replace(temp, path)
    return f"{summary} and {path}"


def same_account(hashes):
    """Returns whether the PCs share a plan, from {pc: set of account hashes}."""
    if len({frozenset(s) for s in hashes.values()}) == 1:
        return "yes, they share one plan"
    used = {h: sorted(pc for pc, s in hashes.items() if h in s) for s in hashes.values() for h in s}
    partly = [f"{h} is used on {', '.join(pcs)}" for h, pcs in sorted(used.items()) if len(pcs) > 1]
    return "partly: " + "; ".join(partly) if partly else "no, the PCs use different accounts"


def history(args):
    """Each PC's API $ and share per day, from every history-*.csv in the folder."""
    files = sorted(Path(args.history_dir).glob("history-*.csv"))
    if not files:
        sys.exit(f"error: no history-*.csv in {args.history_dir}. Run collect with --history-dir on each PC first.")
    usd = defaultdict(dict)
    accounts = defaultdict(set)  # pc -> account hashes
    for path in files:
        with path.open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                usd[row["date"]][row["pc"]] = usd[row["date"]].get(row["pc"], 0.0) + float(row["api_usd"])  # one row per account
                accounts[row["pc"]].update((row.get("account_hash") or row["account"]).split())
    pcs = sorted({pc for day in usd.values() for pc in day})
    out = ["| Day | " + " | ".join(pcs) + " | total |", "|---|" + "---:|" * (len(pcs) + 1)]
    for day in sorted(usd):
        total = sum(usd[day].values())
        cells = [f"{money(usd[day][pc])} ({usd[day][pc] / (total or 1):.0%})" if pc in usd[day] else "not run"
                 for pc in pcs]
        out.append(f"| {day} | " + " | ".join(cells) + f" | {money(total)} |")
    print("\n".join(out) + f"\n\nSame account on every PC: {same_account(accounts)}. API $ is a weight to compare, not a bill.")
    vibe = vibe_history_table(args.history_dir)
    if vibe:
        print("\n" + vibe)


def vibe_history_table(history_dir):
    """Returns the Vibe table of `history`: per day and PC the list-price estimate in the vibe-history-*.csv files, or ""
    without any. n/a: a model of that day has no list price."""
    usd = defaultdict(dict)  # date -> pc -> $, or None
    for path in sorted(Path(history_dir).glob("vibe-history-*.csv")):
        with path.open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                have = usd[row["date"]].get(row["pc"], 0.0)  # one row per model
                usd[row["date"]][row["pc"]] = None if have is None or not row["usd"] else have + float(row["usd"])
    if not usd:
        return ""
    pcs = sorted({pc for day in usd.values() for pc in day})
    cell = lambda value: "n/a" if value is None else money(value)
    out = ["Vibe, list-price estimate $: not money spent (Vibe draws the Pro Vibe Code allowance), and never added to the API $ above.",
           "", "| Day | " + " | ".join(pcs) + " | total |", "|---|" + "---:|" * (len(pcs) + 1)]
    for day in sorted(usd):
        values = usd[day].values()
        total = None if None in values else sum(values)
        cells = [cell(usd[day][pc]) if pc in usd[day] else "-" for pc in pcs]
        out.append(f"| {day} | " + " | ".join(cells) + f" | {cell(total)} |")
    return "\n".join(out)


def money(value):
    return f"${value:,.2f}"


def mtok(value):
    return f"{value / 1_000_000:,.1f}M"


def table(rows, first, limit=None):
    lines = [f"| {first} | API $ | share | requests | output | cache write | cache read |", "|---|---:|---:|---:|---:|---:|---:|"]
    total = sum(b["usd"] for _, b in rows) or 1
    for name, b in rows[:limit]:
        lines.append(f"| {name} | {money(b['usd'])} | {b['usd'] / total:.0%} | {b['requests']} | {mtok(b['output'])} "
                     f"| {mtok(b['cache_write'])} | {mtok(b['cache_read'])} |")
    return "\n".join(lines)


def cause_text(cold):
    """Returns the rebuilds per cause, such as " (first call 12, $3.10; ...)", or "" for a report without causes."""
    causes = [(name, c) for name, c in (cold.get("by_cause") or {}).items() if c["count"]]
    if not causes:
        return ""
    return " (" + "; ".join(f"{name} {c['count']}, {money(c['usd'])}" for name, c in causes) + ")"


def rebuild_table(per_day):
    """Returns a markdown table: per kind of work (rows) and cause (columns) the cache rebuilds and their $, over all days."""
    cells = defaultdict(lambda: defaultdict(lambda: {"count": 0, "usd": 0.0}))
    for d in per_day.values():
        for kind, causes in (d["cold_writes"].get("by_kind") or {}).items():
            for cause, c in causes.items():
                cells[kind][cause]["count"] += c["count"]
                cells[kind][cause]["usd"] += c["usd"]
    if not cells:
        return "Cache rebuilds per kind of work: none."
    days = sorted(per_day)
    cost = lambda causes: sum(c["usd"] for c in causes.values())
    cell = lambda c: f"{c['count']}, {money(c['usd'])}" if c["count"] else "-"
    out = [f"Cache rebuilds per kind of work and cause, {days[0]} to {days[-1]} (count, $ of the cache write):", "",
           "| kind of work | " + " | ".join(COLD_CAUSES) + " | all |", "|---|" + "---:|" * (len(COLD_CAUSES) + 1)]
    for kind, causes in sorted(cells.items(), key=lambda kv: -cost(kv[1])):
        total = {"count": sum(c["count"] for c in causes.values()), "usd": cost(causes)}
        out.append(f"| {kind} | " + " | ".join(cell(causes[c]) if c in causes else "-" for c in COLD_CAUSES) + f" | {cell(total)} |")
    return "\n".join(out)


def render(r):
    out = [f"# Claude Code use on {r['device']}: {', '.join(r['days'])}", "",
           f"Made {r['generated']}. Account {', '.join(r['account']) or '?'}, organisation {', '.join(r['organization']) or '?'} "
           "(short hashes, to tell whether two PCs share one plan). API $ is the API list price of the same tokens: "
           "a weight to compare, not a bill. Not counted: claude.ai chats, the phone app, cloud sessions and cloud scheduled tasks.", ""]
    check = r["cost_state_check"]
    if check["sessions"]:
        out += [f"Check: for the {check['sessions']} chats that started in this window and were not resumed or forked, Claude Code's own estimate is {money(check['claude_code_usd'])}, "
                f"this script counts {money(check['this_script_usd'])}. Claude Code also counts a few small calls that leave no reply in the transcript.", ""]
    for day, d in r["per_day"].items():
        t = d["total"]
        out += [f"## {day}: {money(t['usd'])}", "",
                f"{t['requests']} requests; output {mtok(t['output'])} (thinking {mtok(d['thinking_tokens'])}), "
                f"cache write {mtok(t['cache_write'])}, cache read {mtok(t['cache_read'])}, uncached input {mtok(t['input'])}. "
                f"Cache rebuilds (a write of {COLD_WRITE_TOKENS // 1000}K+ tokens larger than the read): {d['cold_writes']['count']}, "
                f"{money(d['cold_writes']['usd'])}" + cause_text(d["cold_writes"]) + ".", ""]
        for name, label, limit in (("by_model", "Model @ effort", None), ("by_agent", "Who", None),
                                   ("by_model_agent", "Model @ effort · who", 10), ("by_project", "Project folder", 8), ("by_entrypoint", "How started", None),
                                   ("by_context", "Prompt size", None)):
            out += [table(list(d[name].items()), label, limit), ""]
        if r.get("split_accounts") and len(d.get("by_account") or {}) > 1:  # more than one account was used that day
            out += [table(sorted(d["by_account"].items(), key=lambda kv: -kv[1]["usd"]), "Account", None), ""]
        hours = " ".join(f"{h}:{money(b['usd'])}" for h, b in d["by_hour"].items())
        out += [f"Per hour (local): {hours}", ""]
    out += ["## Share of cost and time", "", share_table(r["per_day"]), ""]
    out += ["## Cache rebuilds per kind of work", "", rebuild_table(r["per_day"]), ""]
    out += ["## Most expensive chats", "", "| Chat | Project | API $ per day | requests | peak prompt | models | biggest spender | when |",
            "|---|---|---|---:|---:|---|---|---|"]
    for s in r["top_sessions"]:
        per_day = ", ".join(f"{k[5:]}: {money(v)}" for k, v in s["usd_by_day"].items())
        spender = next(iter(s["usd_by_agent"]), "?")
        models = ", ".join(m.replace("claude-", "") for m in s["models"])
        out.append(f"| {s['title']} | {s['project']} | {per_day} | {s['requests']} | {s['peak_prompt_tokens'] // 1000}K "
                   f"| {models} | {spender} | {s['first'][5:]} to {s['last'][11:]} |")
    return "\n".join(out) + "\n"


def compare(args):
    reports = [json.loads(Path(p).read_text(encoding="utf-8")) for p in args.files]
    days = sorted({d for r in reports for d in r["days"]})
    names = [r["device"] for r in reports]
    out = [f"# Claude Code use per PC: {', '.join(days)}", ""]
    out += [f"Same account on every PC: {same_account({r['device']: set(r['account']) for r in reports})}.", ""]
    out += ["| Day | " + " | ".join(names) + " | total |", "|---|" + "---:|" * (len(names) + 1)]
    for day in days:
        vals = [r["per_day"][day]["total"]["usd"] if day in r["per_day"] else None for r in reports]  # None: not run
        total = sum(v for v in vals if v is not None)
        cells = ["not run" if v is None else f"{money(v)} ({v / (total or 1):.0%})" for v in vals]
        out.append(f"| {day} | " + " | ".join(cells) + f" | {money(total)} |")
    for section, label in (("by_model", "Model @ effort"), ("by_agent", "Who"), ("by_entrypoint", "How started")):
        out += ["", f"## {label}, all days", "", f"| {label} | " + " | ".join(names) + " |", "|---|" + "---:|" * len(names)]
        totals = defaultdict(lambda: [0.0] * len(reports))
        for i, r in enumerate(reports):
            for day in r["per_day"].values():
                for key, bucket in day[section].items():
                    totals[key][i] += bucket["usd"]
        for key, vals in sorted(totals.items(), key=lambda kv: -sum(kv[1])):
            out.append(f"| {key} | " + " | ".join(money(v) for v in vals) + " |")
    out += ["", "## Cache rebuilds, all days", ""]
    for r in reports:
        cw = [d["cold_writes"] for d in r["per_day"].values()]
        out.append(f"- {r['device']}: {sum(c['count'] for c in cw)} rebuilds, {money(sum(c['usd'] for c in cw))}")
    out += ["", "## Most expensive chats per PC", ""]
    for r in reports:
        for s in r.get("top_sessions", [])[:5]:  # a work-free summary has none
            out.append(f"- {r['device']}: {s['title']} ({s['project']}): {money(sum(s['usd_by_day'].values()))}, "
                       f"{s['requests']} requests, peak prompt {s['peak_prompt_tokens'] // 1000}K")
    text = "\n".join(out) + "\n"
    Path(args.out).write_text(text, encoding="utf-8")
    print(text)


def main():
    parser = argparse.ArgumentParser(description=ABOUT, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("collect", help="count this PC's use")
    c.add_argument("--device", required=True, help="a plain label for this PC, such as laptop or desktop")
    c.add_argument("--out-dir", required=True)
    c.add_argument("--days", type=int, default=2, help="today and the days before it (default 2: today and yesterday)")
    c.add_argument("--top", type=int, default=15, help="how many of the most expensive chats to list")
    c.add_argument("--history-dir", help="also write the work-free summary and this PC's history rows here")
    m = sub.add_parser("compare", help="put the JSON files of several PCs side by side")
    m.add_argument("files", nargs="+")
    m.add_argument("--out", required=True)
    h = sub.add_parser("history", help="each PC's share per day, from the history files")
    h.add_argument("--history-dir", required=True)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    {"collect": collect, "compare": compare, "history": history}[args.command](args)


for _addon in sorted((Path(__file__).resolve().parents[1] / "addons").glob("*/claude_usage.py")):
    exec(compile(_addon.read_text(encoding="utf-8"), str(_addon), "exec"), globals())


if __name__ == "__main__":
    main()
