"""Print what I typed in past Mistral Vibe chats, and how each chat ended, for /rs:improve.

    python scripts/mine-vibe-chats.py [yyyy-mm-dd]

Like mine-chats.py, for Vibe. It reads the chats in ~/.vibe/logs/session/unified (the folder VIBE_HOME names, when
set), prints one block per chat with its date, working folder and model, and keeps only text a person typed. Left out:
the prompts of `vibe -p` runs (their ids start `message-`), subagent chats (`child-*` folders), the model's own
context and all tool results. Pasted blocks in tags become "[pasted]". After the typed lines each block has one line
with the chat's outcome: its last reply (cut to 300 characters) and how many tool calls a hook denied.

Then two sections from the autopilot's own records (~/.rs-autopilot, or RS_AUTOPILOT_HOME), for runs since the start date:
- "RS Autopilot Vibe runs": one line per `vibe -p` step of the Vibe builder (items/{key}/vibe/{nn}-{step}/), from its
  exit.json (start, end, kind, exit code, stop reason, problems, checks), export.json (model steps, subagents, tokens at
  list price with the subagents' added, as vibe-usage.py counts them), out.json (tool calls; denials by the guard hook)
  and final.md (the last reply, cut to 200 characters; for a review step, its findings). A Claude Opus review round 1
  (claude.json) is a line too. "failover" marks a run after which autopilot.log reports a FAILOVER. Then per project:
  runs, median and total minutes, $, denials, failovers, checks that failed after a run, and the run kinds counted.
  A step that only ran the checks is no run: it counts in the failed checks and the time per step.
- "RS Autopilot Claude stage chats": one line per stage chat in autopilot.log: stage, $, models, first-round findings,
  resumes, the questions, permission prompts and held results it reported, and how it ended. Its work time is in
  claude-usage.py's share table, so it is not repeated here.
A project is named as the autopilot's cost file names it (autopilot.py project_of): a repo with no folder in RS.AI's
projects/ is `work` and a hash, and its lines leave out reply and report text. Nothing is written to a file; a
one-line count goes to stderr.

The start date is the argument, else the "Last run:" date in ~/.rs-ai/inbox.md, else 30 days ago.

Tested with Vibe 3.2.7 (store format v1). Another store format, or a chat folder with no meta.json, stops the script
with a message: the format changed and this script needs the same change. A message id of an unknown kind, or a user
message with no time, is left out and counted on stderr.
"""

import functools
import importlib.util
import json
import os
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

SCRIPT = "mine-vibe-chats.py"
OUTCOME_CHARS = 300
RUN_REPLY_CHARS = 200
AUTOPILOT_HOME = Path(os.environ.get("RS_AUTOPILOT_HOME") or Path.home() / ".rs-autopilot")
TYPED_ID = "rs-"  # typed in the terminal app
PROMPT_ID = "message-"  # the prompt of a `vibe -p` run


def load(file_name: str):
    """A script in this folder or below it, loaded by its path: `python -I` gives a script no import path of its own.
    vibe-usage.py has the same loader inline: it cannot live in the file it loads."""
    path = Path(__file__).parent / file_name
    spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


chats_of_claude = load("mine-chats.py")  # the start date rule and the cleaning of typed text are the same
store = load("vibe_store.py")
start_date, clean = chats_of_claude.start_date, chats_of_claude.clean
fail = functools.partial(store.fail, SCRIPT)
read_json = functools.partial(store.read_json, script=SCRIPT)


def entry_text(entry: dict) -> str:
    content = entry.get("content")
    if isinstance(content, list):
        return "\n".join(item.get("text", "") for item in content if isinstance(item, dict) and item.get("type") == "text")
    return content if isinstance(content, str) else ""


def local_day(created_ms) -> date:
    return datetime.fromtimestamp(created_ms / 1000).astimezone().date()


def read_chat(folder: Path) -> dict:
    """The typed messages, the last reply and the denial count of one chat folder. `prompts` and `unknown` hold the time
    of each message left out, None when it has none."""
    store.check_format(folder, SCRIPT)
    meta = read_json(folder / "meta.json")
    chat = {"meta": meta, "typed": [], "prompts": [], "unknown": [], "last_reply": (0, ""), "denials": 0}
    for index_file in sorted((folder / "history-index").glob("*.json")):  # a chunk with no index is the model's context
        entries = read_json(folder / "chunks" / index_file.name)
        if not isinstance(entries, list):
            fail(f"{folder / 'chunks' / index_file.name} is not a list of entries: Vibe's store format changed.")
        for entry in entries:
            kind, role, created = entry.get("type"), entry.get("role"), entry.get("createdAt")
            detail = entry.get("detail") or {}
            if kind == "notice" and detail.get("kind") == "hook_completed" and detail.get("scope") == "pre_tool" \
                    and detail.get("status") == "error":  # the other hook points also report `error`: only a pre_tool one is a denial
                chat["denials"] += 1
            elif kind == "message" and role == "assistant" and isinstance(created, int):
                if created >= chat["last_reply"][0] and entry_text(entry):
                    chat["last_reply"] = (created, entry_text(entry))
            elif kind == "message" and role == "user":
                entry_id = str(entry.get("id", ""))
                if not isinstance(created, int):
                    chat["unknown"].append(None)
                elif entry_id.startswith(TYPED_ID):
                    text = clean(entry_text(entry))
                    if text not in ("", "[pasted]"):
                        chat["typed"].append((created, text))
                elif entry_id.startswith(PROMPT_ID):
                    chat["prompts"].append(created)
                else:
                    chat["unknown"].append(created)
    return chat


def local_time(stamp):
    """A UTC ISO stamp as naive local time (autopilot.log writes local time), or None."""
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
    except (AttributeError, TypeError, ValueError):
        return None


def read_optional(path: Path):
    """A JSON file of an autopilot run, or None when it is not there or empty (the run has not written it, or died
    first). An unreadable one stops the script."""
    return read_json(path) if path.is_file() and path.stat().st_size else None


def log_lines(since: date) -> list:
    """(local time, text) of each autopilot.log line on or after `since`."""
    path = AUTOPILOT_HOME / "autopilot.log"
    lines = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                when = datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue  # the rest of a line with a line break in it
            if when.date() >= since:
                lines.append((when, line[20:]))
    return lines


def out_counts(path: Path, started, vibe_run):
    """(tool calls, [denied tool names]) of a run's out.json: each `effect` entry is a tool call; a denial is a guard
    notice as `vibe_run.guard_notices` reads it. The output of a resumed run also holds the entries of the runs before
    it, so only entries from `started` (an ISO time) on count. None when the run has no out.json, or an empty one (Vibe
    refused the run)."""
    if not path.is_file() or path.stat().st_size == 0:
        return None
    entries = read_json(path)
    if not isinstance(entries, list):
        fail(f"{path} is not a list of entries: Vibe's output format changed.")
    if started:
        start_ms = datetime.fromisoformat(started.replace("Z", "+00:00")).timestamp() * 1000
        entries = [e for e in entries if not isinstance(e, dict) or not isinstance(e.get("createdAt"), int)
                   or e["createdAt"] >= start_ms]
    calls = sum(1 for e in entries if isinstance(e, dict) and e.get("type") == "effect")
    found = {}
    vibe_run.guard_notices(entries, found)
    return calls, [tool for _, tool in sorted((c if isinstance(c, int) else 0, tool) for c, tool in found.values())]


def vibe_runs(since: date, autopilot, vibe_run, vibe_usage) -> list:
    """One dict per step folder of the Vibe builder that started on or after `since`."""
    runs = []
    for folder in sorted(AUTOPILOT_HOME.glob("items/*/vibe/*/")):
        key, step = folder.parent.parent.name, folder.name
        exit_data, claude = read_optional(folder / "exit.json"), read_optional(folder / "claude.json")
        number = int(step.split("-")[0]) if step[:2].isdigit() else 0
        # answers-{n}.md holds the answers that run n resumes with (autopilot_body.py), so run n - 1 asked the questions
        run = {"key": key, "step": step, "phase": re.sub(r"^\d+-|\d+$", "", step), "denied": [], "subagents": 0,
               "questions": (folder.parent / f"answers-{number + 1}.md").is_file(),
               "answers": (folder.parent / f"answers-{number}.md").is_file()}
        if exit_data:
            run.update(start=local_time(exit_data.get("started")), end=local_time(exit_data.get("ended")),
                       kind=exit_data.get("kind"), exit=exit_data.get("exit"), stop=exit_data.get("stop_reason"),
                       outcome=exit_data.get("outcome"), problems=exit_data.get("problems") or [],
                       checks=exit_data.get("checks") or {}, usd=exit_data.get("usd"), denied=exit_data.get("denied") or [])
            export = read_optional(folder / "export.json")
            if export:
                run["turns"] = export.get("steps")
                run["subagents"] = len(export.get("subagents") or [])
                priced = vibe_usage.run_rows([folder])
                run["usd"] = None if not priced or priced[0]["usd"] is None else priced[0]["usd"]
            counts = out_counts(folder / "out.json", exit_data.get("started"), vibe_run)
            if counts:
                run["tools"], run["denied"] = counts
            final = (folder / "final.md").read_text(encoding="utf-8", errors="replace") if (folder / "final.md").is_file() else ""
            run["reply"] = final
            if run["phase"] == "review" and final:
                run["findings"] = len(vibe_run.findings(final)["findings"])
        elif claude:
            seconds = (claude.get("duration_ms") or 0) / 1000
            end = datetime.fromtimestamp((folder / "claude.json").stat().st_mtime)
            run.update(model="claude", start=end - timedelta(seconds=seconds), end=end,
                       kind="error" if claude.get("is_error") else "ok", exit=None,
                       stop=claude.get("terminal_reason") or claude.get("stop_reason"), problems=[], checks={},
                       usd=claude.get("total_cost_usd"), turns=claude.get("num_turns"),
                       denied=[d.get("tool_name", "?") for d in claude.get("permission_denials") or [] if isinstance(d, dict)])
            run["reply"] = str(claude.get("result") or "")
            run["findings"] = len(vibe_run.findings(run["reply"])["findings"])
        else:
            prompt = folder / "prompt.md"
            when = datetime.fromtimestamp(prompt.stat().st_mtime) if prompt.is_file() else None
            run.update(start=when, end=None, kind="running or never ended", problems=[], checks={}, usd=None, reply="")
        if run["start"] and run["start"].date() >= since:
            run["project"], run["feature"] = autopilot.project_of(key)
            runs.append(run)
    failovers = [(when, text.split()[2]) for when, text in log_lines(since) if text.startswith("REPORT FAILOVER ")]
    for when, key in failovers:  # the run of that item that ended last before the report
        ended = [r for r in runs if r["key"] == key and r.get("end") and r["end"] <= when]
        if ended:
            max(ended, key=lambda r: r["end"])["failover"] = True
    return runs


def minutes(run):
    return (run["end"] - run["start"]).total_seconds() / 60 if run.get("end") and run.get("start") else None


def run_line(run) -> str:
    parts = [f"{run['start']:%Y-%m-%d %H:%M}", f"{run['project']}/{run['feature']}", run["step"]]
    if run.get("model") == "claude":
        parts.append("Claude Opus review")
    took = minutes(run)
    parts.append("-" if took is None else f"{took:.0f} min")
    for name, label in (("turns", "turns"), ("tools", "tool calls"), ("subagents", "subagents")):
        if run.get(name):
            parts.append(f"{run[name]} {label}")
    if run["denied"]:
        parts.append(f"{len(run['denied'])} denied ({', '.join(sorted(set(run['denied'])))})")
    end = run["kind"] + (f" exit {run['exit']}" if run.get("exit") not in (None, 0) else "")
    end += "".join(f", {v}" for v in (run.get("outcome"), run.get("stop")) if v and v not in ("finished", "completed"))
    parts.append(end)
    if run.get("problems"):
        parts.append(f"{len(run['problems'])} problem(s): {clean(run['problems'][0], 80)}" if run["project"] != "work"
                     else f"{len(run['problems'])} problem(s)")
    if run.get("checks", {}).get("ran") and not run["checks"].get("ok"):
        parts.append("checks failed")
    if "findings" in run:
        parts.append(f"{run['findings']} findings")
    if run.get("answers"):
        parts.append("resumed with answers")
    if run.get("questions"):
        parts.append("asked questions")
    parts.append("n/a" if run.get("usd") is None else f"${run['usd']:.2f}")
    if run.get("failover"):
        parts.append("FAILOVER followed")
    reply = "" if run["project"] == "work" else clean(run.get("reply") or "", RUN_REPLY_CHARS).replace("\n", " ")
    return "- " + " · ".join(parts) + (f" -> {reply}" if reply else "")


def run_summary(runs: list) -> list:
    lines = []
    groups = defaultdict(list)
    for run in runs:
        groups[run["project"]].append(run)
    for project, group in sorted(groups.items()):
        ran = [r for r in group if r["phase"] != "checks"]  # a checks-only step is no Vibe run
        took = [m for m in map(minutes, ran) if m is not None]
        usd = sum(r["usd"] for r in group if r.get("usd") and r.get("model") != "claude")
        claude_usd = sum(r["usd"] for r in group if r.get("usd") and r.get("model") == "claude")
        kinds = Counter(r["kind"] + (f"/{r['stop']}" if r.get("stop") and r["kind"] != "ok" else "") for r in ran)
        phases = defaultdict(list)
        for r in group:
            if minutes(r) is not None:
                phases[r["phase"]].append(minutes(r))
        lines.append(
            f"- {project}: {len(ran)} runs, median {statistics.median(took) if took else 0:.0f} min, "
            f"total {sum(took) / 60:.1f} h, Vibe ${usd:.2f} list price, Claude reviews ${claude_usd:.2f}; denials {sum(len(r['denied']) for r in group)} in "
            f"{sum(1 for r in group if r['denied'])} runs; failovers {sum(1 for r in group if r.get('failover'))}; "
            f"checks failed {sum(1 for r in group if r.get('checks', {}).get('ran') and not r['checks'].get('ok'))}; "
            f"questions {sum(1 for r in group if r.get('questions'))}; ended: "
            + ", ".join(f"{k} x{n}" for k, n in kinds.most_common())
            + "; time per step: " + ", ".join(f"{p} {len(m)}x median {statistics.median(m):.0f} min"
                                              for p, m in sorted(phases.items())))
    return lines


def claude_chats(since: date, autopilot) -> list:
    """One dict per Claude stage chat of the autopilot, from autopilot.log: its start, stage, resumes, cost line and the
    reports of its item while it was open."""
    chats, root_of, open_of, last_of = {}, {}, {}, {}
    started = re.compile(r"^(\S+): started the (design|build|change|ask) chat (\w+)$")
    copied = re.compile(r"^(\S+): the resume started a copy (\w+) of chat (\w+)$")
    stopped = re.compile(r"^(\S+): stopped the \w+ chat (\w+)$")
    for when, text in log_lines(since):
        if m := started.match(text):
            key, stage, chat = m.groups()
            chats[chat] = {"key": key, "stage": stage, "start": when, "resumes": 0, "reports": Counter(), "ended": None}
            root_of[chat], open_of[key] = chat, chat
            last_of.pop(key, None)
        elif (m := copied.match(text)) and m.group(3) in root_of:
            root_of[m.group(2)] = root_of[m.group(3)]
            chats[root_of[m.group(3)]]["resumes"] += 1
        elif (m := stopped.match(text)) and m.group(2) in root_of:
            chat = chats[root_of[m.group(2)]]
            chat["stopped"] = when
            if open_of.get(chat["key"]) == root_of[m.group(2)]:
                last_of[chat["key"]] = (open_of.pop(chat["key"]), when)
        elif text.endswith(" dropped by hand") and text.split()[0] in open_of:
            chats[open_of[text.split()[0]]]["ended"] = "dropped by hand"
        elif text.startswith("REPORT "):
            kind, key = (text.split() + ["", ""])[1:3]
            chat = chats.get(open_of.get(key))
            if chat is None and key in last_of and (when - last_of[key][1]).total_seconds() <= 5:
                chat = chats[last_of[key][0]]  # the loop logs the stop of a chat just before its report
            if chat and kind in ("QUESTIONS", "PERMISSION", "HELD"):
                chat["reports"][kind] += 1
            elif chat and kind in ("READY", "STOPPED"):
                words = text.split(maxsplit=4)
                chat["ended"] = f"READY {words[4].split()[0]}" if kind == "READY" and len(words) > 4 else \
                    f"STOPPED: {words[4] if len(words) > 4 else ''}"
        elif (row := autopilot.COST_LINE.match(f"{when:%Y-%m-%d %H:%M:%S} {text}")) and row["chat"] in root_of:
            chat = chats[root_of[row["chat"]]]
            chat.update(usd=float(row["usd"]), models=" ".join(n for n, _ in autopilot.COST_MODEL.findall(row["models"] or "")),
                        findings=row["findings"])
    for chat in chats.values():
        chat["project"], chat["feature"] = autopilot.project_of(chat["key"])
    return sorted(chats.values(), key=lambda c: c["start"])


def ending(chat) -> str:
    return chat["ended"] or ("stopped" if chat.get("stopped") else "still open")


def chat_line(chat) -> str:
    parts = [f"{chat['start']:%Y-%m-%d %H:%M}", f"{chat['project']}/{chat['feature']}", chat["stage"],
             chat.get("models") or "no cost line yet", "n/a" if chat.get("usd") is None else f"${chat['usd']:.2f}"]
    if chat.get("findings"):
        parts.append(f"{chat['findings']} first-round findings")
    if chat["resumes"]:
        parts.append(f"{chat['resumes']} resumes")
    parts += [f"{n} {kind}" for kind, n in sorted(chat["reports"].items())]
    ended = ending(chat)
    if chat["project"] == "work":
        ended = ended.split(":")[0]
    parts.append("ended: " + clean(ended, 120))
    return "- " + " · ".join(parts)


def chat_summary(chats: list) -> list:
    groups = defaultdict(list)
    for chat in chats:
        groups[(chat["project"], chat["stage"])].append(chat)
    lines = []
    for (project, stage), group in sorted(groups.items()):
        found = [int(c["findings"]) for c in group if c.get("findings")]
        reports = sum((c["reports"] for c in group), Counter())
        ended = Counter(ending(c).split(":")[0].split(" http")[0] for c in group)
        lines.append(f"- {project} {stage}: {len(group)} chats, ${sum(c.get('usd') or 0 for c in group):.2f}, "
                     f"resumes {sum(c['resumes'] for c in group)}"
                     + (f", first-round findings median {statistics.median(found):.0f}" if found else "")
                     + "".join(f", {kind} {n}" for kind, n in sorted(reports.items()))
                     + "; ended: " + ", ".join(f"{k} x{n}" for k, n in ended.most_common()))
    return lines


def print_autopilot(since: date) -> tuple:
    """Prints the two autopilot sections. Returns (Vibe runs, Claude chats) counted."""
    if not (AUTOPILOT_HOME / "items").is_dir():
        print(f"No RS Autopilot runs on this PC: {AUTOPILOT_HOME / 'items'} does not exist.", file=sys.stderr)
        return 0, 0
    autopilot, vibe_run, vibe_usage = load("autopilot/autopilot.py"), load("vibe_run.py"), load("vibe-usage.py")
    runs = vibe_runs(since, autopilot, vibe_run, vibe_usage)
    print(f"## RS Autopilot Vibe runs since {since.isoformat()} (minutes are wall time; $ is a list-price estimate)")
    for run in sorted(runs, key=lambda r: r["start"]):
        print(run_line(run))
    print("\nPer project:")
    for line in run_summary(runs):
        print(line)
    chats = claude_chats(since, autopilot)
    print(f"\n## RS Autopilot Claude stage chats since {since.isoformat()} (work time: claude-usage.py's share table)")
    for chat in chats:
        print(chat_line(chat))
    print("\nPer project and stage:")
    for line in chat_summary(chats):
        print(line)
    return len(runs), len(chats)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    since = start_date(sys.argv)
    if not store.SESSIONS.is_dir():
        print(f"No Vibe chats on this PC: {store.SESSIONS} does not exist.", file=sys.stderr)
        print_autopilot(since)
        return
    chats, prompts, unknown = [], 0, 0
    for folder in store.root_folders():
        chat = read_chat(folder)
        if chat["meta"].get("parent_session_id"):
            continue
        prompts += sum(local_day(created) >= since for created in chat["prompts"])
        unknown += sum(created is None or local_day(created) >= since for created in chat["unknown"])
        typed = sorted((created, text) for created, text in chat["typed"] if local_day(created) >= since)
        if typed:
            chats.append((typed[0][0], chat, typed))
    chats.sort(key=lambda item: item[0])
    total = 0
    for _, chat, typed in chats:
        meta = chat["meta"]
        folder = re.split(r"[\\/]", (meta.get("environment") or {}).get("working_directory") or "?")[-1]
        model = (meta.get("config") or {}).get("active_model", "?")
        print(f"## {local_day(typed[0][0])} {folder} [{model}]")
        for created, text in typed:
            print(f"- {local_day(created)}: {text}")
        ended = clean(chat["last_reply"][1], OUTCOME_CHARS).replace("\n", " ") or "(no reply)"
        denials = chat["denials"]
        print(f"-> outcome: {ended}" + (f" ({denials} tool call{'' if denials == 1 else 's'} denied by a hook)" if denials else ""))
        print()
        total += len(typed)
    left_out = (f"; left out: {prompts} prompt{'' if prompts == 1 else 's'} of a `vibe -p` run" if prompts else "") \
        + (f"; {unknown} message{'' if unknown == 1 else 's'} with an unknown id kind or no time (format changed?)" if unknown else "")
    runs, stage_chats = print_autopilot(since)
    print(f"{total} messages in {len(chats)} Vibe chats since {since.isoformat()}{left_out}; {runs} RS Autopilot Vibe runs "
          f"and {stage_chats} Claude stage chats", file=sys.stderr)


if __name__ == "__main__":
    main()
