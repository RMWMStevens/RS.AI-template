"""Count what Mistral Vibe used on this PC: tokens, cache share and list-price cost, for /rs:improve.

    python scripts/vibe-usage.py report --since yyyy-mm-dd [--runs DIR ...] [--device NAME --history-dir DIR]
    python scripts/vibe-usage.py clean --before yyyy-mm-dd [--dry-run]

report reads every root chat in ~/.vibe/logs/session/unified (the folder VIBE_HOME names, when set): its model and
its total tokens from meta.json (from listing-summary.json when meta.json has none yet: a chat that stopped
mid-run). A chat counts on the local day it started, and a resumed chat is one row, so the fix runs of a build are
in the build's row, which only grows and never moves to another day. The report holds every chat active since
`--since` (last activity), each under the day it started, which can be before `--since`. The tokens of its subagent
chats (`child-*` folders, from their listing-summary.json) are added to that row: a root chat's own total leaves them
out (a probe run on 21 Dec 2026 with Vibe 3.2.7: the root's total was exactly the sum of its own 6 model calls in the
journal, and its one subagent's 3 calls were only in the subagent's total). A subagent is priced at its root chat's
model: every subagent in the autopilot's exports ran on it. A subagent chat whose root chat is gone is not added, and
the report says so in one line.
`--runs DIR` also reads every export.json under DIR (written by `vibe -p --output-dir`): each run is a row on the day
it started, with its outcome, stop reason and exit code, its subagents added, and a chat that has an export is
counted through its exports only. Known limit: the history file can count a chat twice when it is written with
`--runs` once and without it another time, and a run of the chat started on a later day.

The cost is a list-price estimate, never money spent: Vibe runs draw the Pro Vibe Code allowance. The input tokens of
Vibe include the cached ones, so cost = (input - cached) x input price + cached x cached price + output x output
price. Prices: the model prices in an export, else the table below; Vibe lists 0.0 for a model it has no price for,
which counts as no price (the cost shows n/a, with a line).

The report ends with one line of limit hits since `--since`: journal errors with HTTP 429 or 402 (every chat, root and
subagent, per day), and, with --history-dir and --device, the failover rows of `autopilot-costs-{device}.csv` per kind.
With --history-dir the report's days also go to DIR/vibe-history-{device}.csv (one file per PC, one row per day and
model, no project, folder or title), each day with all its chats. A new run replaces a row unless its tokens are
lower: chat folders were deleted since.

clean removes the chats that ended before the day /rs:improve read them: Vibe never prunes them. It keeps those that are open and
those of a feature the autopilot still works on. The history file keeps its rows.

Tested with Vibe 3.2.7 (store format v1, export schema 1). Another format stops the script with a message.
"""

import argparse
import csv
import functools
import importlib.util
import os
import re
import shutil
import stat
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

SCRIPT = "vibe-usage.py"


def load_beside(name: str):
    """The script `name` next to this one. By its path: `python -I` gives a script no import path of its own."""
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


store = load_beside("vibe_store")
fail = functools.partial(store.fail, SCRIPT)
read_json = functools.partial(store.read_json, script=SCRIPT)
EXPORT_SCHEMA = 1
# USD per million tokens: (input, cached input, output). Source: `models` of an export.json written by Vibe 3.2.7
# (config.models.mistral-5-0-flash, read 2026-12-20); the other catalogue models read 0.0 there, so they are not listed.
PRICES = {"mistral-5-0-flash": (0.21, 0.025, 0.60)}
HISTORY_FIELDS = ["date", "pc", "model", "runs", "input", "cached", "output", "usd"]


def local_day(stamp: str) -> str:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone().date().isoformat()


def cost(input_tokens: int, cached: int, output: int, prices):
    if prices is None:
        return None
    price_in, price_cached, price_out = prices
    return ((input_tokens - cached) * price_in + cached * price_cached + output * price_out) / 1e6


META_TOKENS = ("input_tokens", "cached_input_tokens", "output_tokens")
LISTING_TOKENS = ("inputTokens", "cachedInputTokens", "outputTokens")


def tokens(usage: dict, names: tuple, source: Path) -> tuple:
    """(input, cached, output) from a usage record: a missing key stops the script with a message."""
    try:
        return tuple(usage[name] for name in names)
    except (KeyError, TypeError) as error:
        fail(f"{source} lacks {error}: Vibe's store format changed, update this script.")


def listing_session(folder: Path):
    """The session record of a chat's listing-summary.json, or None when the chat has no such file."""
    path = folder / "listing-summary.json"
    if not path.is_file():
        return None
    try:
        return read_json(path)["entry"]["session"]
    except (KeyError, TypeError) as error:
        fail(f"{path} lacks {error}: Vibe's store format changed, update this script.")


def subagent_usage() -> dict:
    """Returns {root chat id: [chats, input, cached, output, last day]}: the tokens of the `child-*` chats, from their
    listing-summary.json, and the local day of the last one's last activity. A child with no summary has made no model
    call yet."""
    totals = {}
    for folder in sorted(store.SESSIONS.glob("child-*")):
        session = listing_session(folder)
        if session is None:
            continue
        try:
            root = session["rootSessionId"]
            day = datetime.fromtimestamp(session["updatedAt"] / 1000).astimezone().date().isoformat()
        except (KeyError, TypeError, ValueError) as error:
            fail(f"{folder / 'listing-summary.json'} lacks {error}: Vibe's store format changed, update this script.")
        if session.get("tokenUsage", "missing") is None:  # stopped before its first model call
            continue
        used = tokens(session.get("tokenUsage"), LISTING_TOKENS, folder / "listing-summary.json")
        have = totals.setdefault(root, [0, 0, 0, 0, day])
        totals[root] = [have[0] + 1] + [a + b for a, b in zip(have[1:4], used)] + [max(have[4], day)]
    return totals


def session_rows(children=None) -> list:
    """One row per root chat with model calls, its subagents' tokens added. `day` is the local day the chat started,
    `last` that of its last activity. `children`: subagent_usage(), read once."""
    children = subagent_usage() if children is None else children
    rows = []
    for folder in store.root_folders():
        store.check_format(folder, SCRIPT)
        meta = read_json(folder / "meta.json")
        if meta.get("token_usage"):
            usage = tokens(meta["token_usage"], META_TOKENS, folder / "meta.json")
        else:  # meta.json has no total yet in a chat that stopped mid-run: its listing summary has one
            record = (listing_session(folder) or {}).get("tokenUsage")
            usage = record and tokens(record, LISTING_TOKENS, folder / "listing-summary.json")
        if meta.get("parent_session_id") or not usage:
            continue
        try:
            model = meta["config"]["active_model"]
            day = local_day(meta["start_time"])  # stays the first start when a chat is resumed
            last = local_day(meta.get("end_time") or meta["start_time"])
        except (KeyError, TypeError, ValueError) as error:
            fail(f"{folder / 'meta.json'} lacks {error}: Vibe's store format changed, update this script.")
        session_id = meta.get("session_id", folder.name)
        sub = children.get(session_id, [0, 0, 0, 0, ""])
        used = tuple(a + b for a, b in zip(usage, sub[1:4]))
        rows.append({"id": session_id, "day": day, "last": last, "model": model, "input": used[0], "cached": used[1],
                     "output": used[2], "usd": cost(*used, PRICES.get(model)), "run": None, "subagents": sub[0]})
    return rows


def export_prices(export: dict, model: str):
    """The (input, cached, output) prices of a model: from the export, else the table. Vibe lists 0.0 for a model it has
    no price for."""
    priced = export["config"]["models"].get(model) or {}
    if priced.get("input_price") and priced.get("output_price"):
        return priced["input_price"], priced.get("cached_input_price") or priced["input_price"], priced["output_price"]
    return PRICES.get(model)


def run_rows(dirs: list) -> list:
    """One row per export.json under the folders, its subagents' tokens added."""
    rows = []
    for directory in dirs:
        for path in sorted(Path(directory).rglob("export.json")):
            export = read_json(path)
            if export.get("schema_version") != EXPORT_SCHEMA:
                fail(f"{path} has schema_version {export.get('schema_version')}, this script reads {EXPORT_SCHEMA} "
                     "(Vibe 3.2.7): update scripts/vibe-usage.py.")
            if export.get("usage") is None and export.get("session_id") is None:
                continue  # Vibe refused the run before any model call (outcome usage_error): no tokens
            try:
                model = export["config"]["active_model"]
                parts = [(model, export["usage"])] + [(s.get("model") or model, s["usage"]) for s in export.get("subagents") or []]
                used, usd = (0, 0, 0), 0.0
                for part_model, usage in parts:
                    part = (usage["input_tokens"], usage["cached_input_tokens"], usage["output_tokens"])
                    used = tuple(a + b for a, b in zip(used, part))
                    part_usd = cost(*part, export_prices(export, part_model))
                    usd = None if usd is None or part_usd is None else usd + part_usd
                rows.append({"id": export["session_id"], "day": local_day(export["started_at"]),
                             "last": local_day(export["ended_at"]), "model": model, "input": used[0], "cached": used[1], "output": used[2], "usd": usd,
                             "subagents": len(parts) - 1,
                             "run": {"outcome": export.get("outcome"), "stop": export.get("stop_reason"),
                                     "exit": export.get("exit_code")}})
            except (KeyError, TypeError, ValueError) as error:
                fail(f"{path} lacks {error}: Vibe's export format changed, update this script.")
    return rows


def money(value) -> str:
    return "n/a" if value is None else f"${value:,.2f}"


def share(cached: int, input_tokens: int) -> str:
    return f"{round(100 * cached / input_tokens)}%" if input_tokens else "-"


def history_rows(rows: list, device: str) -> list:
    days = defaultdict(lambda: dict(runs=0, input=0, cached=0, output=0, usd=0.0))
    for row in rows:
        day = days[(row["day"], row["model"])]
        day["runs"] += 1
        day["input"] += row["input"]
        day["cached"] += row["cached"]
        day["output"] += row["output"]
        day["usd"] = None if row["usd"] is None or day["usd"] is None else day["usd"] + row["usd"]
    return [{"date": d, "pc": device, "model": m, **v, "usd": "" if v["usd"] is None else f"{v['usd']:.4f}"}
            for (d, m), v in sorted(days.items())]


def write_history(rows: list, directory: Path, device: str) -> None:
    path = directory / f"vibe-history-{device}.csv"
    have = {}
    if path.is_file():
        with path.open(encoding="utf-8", newline="") as handle:
            have = {(r["date"], r["model"]): r for r in csv.DictReader(handle)}
    for row in history_rows(rows, device):
        old = have.get((row["date"], row["model"]))
        if old is None or int(row["input"]) + int(row["output"]) >= int(old["input"]) + int(old["output"]):
            have[(row["date"], row["model"])] = row
    directory.mkdir(parents=True, exist_ok=True)
    with open(f"{path}.tmp", "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, HISTORY_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(have[key] for key in sorted(have))
    os.replace(f"{path}.tmp", path)


def table(head: list, body: list) -> str:
    return "\n".join([f"| {' | '.join(head)} |", "|" + "---|" * len(head)] + [f"| {' | '.join(map(str, r))} |" for r in body])


def cmd_report(args) -> None:
    if args.history_dir and not args.device:
        fail("--history-dir needs --device {pc name} (the PC: line of the inbox).")
    since = args.since.isoformat()
    children = subagent_usage() if store.SESSIONS.is_dir() else {}
    rows = session_rows(children) if store.SESSIONS.is_dir() else []
    roots = {r["id"] for r in rows}
    runs = run_rows(args.runs or [])
    exported = {r["id"] for r in runs}
    every = [r for r in rows if r["id"] not in exported] + runs
    rows = [r for r in every if r["last"] >= since]
    if not store.SESSIONS.is_dir() and not runs:
        print(f"No Vibe chats on this PC: {store.SESSIONS} does not exist.")
        return
    if not rows:
        print(f"No Vibe sessions with model calls since {since}.")
        return
    print(f"Vibe use since {since} on this PC. One row per root chat, its subagent chats' tokens added; "
          "chats active since then, each on the day it started. "
          "$ is a list-price estimate, not money spent: Vibe runs draw the Pro Vibe Code allowance.\n")
    body, groups = [], defaultdict(list)
    for row in rows:
        groups[(row["day"], row["model"])].append(row)
    for (day, model), group in sorted(groups.items()):
        total = [sum(r[k] for r in group) for k in ("input", "cached", "output")]
        usd = None if any(r["usd"] is None for r in group) else sum(r["usd"] for r in group)
        body.append((day, model, len(group), f"{total[0]:,}", f"{total[1]:,}", f"{total[2]:,}", share(total[1], total[0]), money(usd)))
    total = [sum(r[k] for r in rows) for k in ("input", "cached", "output")]
    usd = None if any(r["usd"] is None for r in rows) else sum(r["usd"] for r in rows)
    body.append(("total", "", len(rows), f"{total[0]:,}", f"{total[1]:,}", f"{total[2]:,}", share(total[1], total[0]), money(usd)))
    print(table(["day", "model", "chats or runs", "input", "cached", "output", "cache share", "$ list price"], body))
    unpriced = sorted({r["model"] for r in rows if r["usd"] is None})
    for model in unpriced:
        print(f"\nno list price for {model}: add it to PRICES in scripts/vibe-usage.py (its $ shows n/a).")
    added = sum(r.get("subagents", 0) for r in rows)
    if added:
        print(f"\nSubagent chats added to their root chat's row: {added}.")
    gone = [n for root, n in children.items() if root not in roots and n[4] >= since]
    if gone:
        print(f"\nNot added: {sum(n[0] for n in gone)} subagent chat(s) with {sum(n[1] for n in gone):,} input tokens whose "
              "root chat is gone or made no model call, so no model or day to count them on.")
    exports = [r for r in rows if r["run"]]
    if exports:
        print("\nRuns with an export.json:\n")
        print(table(["day", "model", "outcome", "stop reason", "exit code", "$ list price"],
                    [(r["day"], r["model"], r["run"]["outcome"], r["run"]["stop"] or "-", r["run"]["exit"], money(r["usd"]))
                     for r in sorted(exports, key=lambda r: r["day"])]))
    if store.SESSIONS.is_dir():
        failovers = failover_rows(args.history_dir, args.device, since) if args.history_dir else {}
        print("\n" + limit_line(since, limit_hits(since), failovers))
    if args.history_dir:
        days = {r["day"] for r in rows}  # a day before `since` is written whole, not only its chats still active since
        write_history([r for r in every if r["day"] in days], Path(args.history_dir), args.device)


HTTP_STATUS = re.compile(r'"httpStatus":\s*(\d+)')
LIMIT_STATUSES = ("429", "402")  # too many requests; payment or allowance used up


def limit_hits(since: str) -> dict:
    """Returns {local day: {"429": n, "402": n}}: the journal lines of every chat (root and subagent) that carry that
    HTTP status, on the day of the chat's last activity. Vibe writes an error to the journal once."""
    hits = {}
    for folder in sorted(p for p in store.SESSIONS.iterdir() if p.is_dir() and not p.name.startswith(".")):
        journal = folder / "journal"
        if not journal.is_dir():
            continue
        try:
            if (folder / "meta.json").is_file():
                meta = read_json(folder / "meta.json")
                day = local_day(meta.get("end_time") or meta["start_time"])
            elif (session := listing_session(folder)) is None:  # as subagent_usage: no model call yet
                continue
            else:
                day = datetime.fromtimestamp(session["updatedAt"] / 1000).astimezone().date().isoformat()
        except (KeyError, TypeError, ValueError) as error:
            fail(f"{folder} lacks {error}: Vibe's store format changed, update this script.")
        if day < since:  # before the journal is opened: the store holds a lot of journals
            continue
        for path in sorted(journal.glob("*.jsonl")):
            with path.open(encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    for found in HTTP_STATUS.finditer(line):
                        if found.group(1) in LIMIT_STATUSES:
                            hits.setdefault(day, dict.fromkeys(LIMIT_STATUSES, 0))[found.group(1)] += 1
    return hits


def failover_rows(history_dir, device: str, since: str) -> dict:
    """Returns {kind: n}: the autopilot cost rows of this PC since `since` that ended in a Claude failover of a Vibe stage."""
    path = Path(history_dir) / f"autopilot-costs-{device}.csv"
    kinds = defaultdict(int)
    if path.is_file():
        with path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                if row.get("failover") and row["time"][:10] >= since:
                    kinds[row["failover"]] += 1
    return dict(kinds)


def limit_line(since: str, hits: dict, failovers: dict) -> str:
    """Returns one line: the limit hits (HTTP 429 and 402 in the Vibe journals) and the failover rows since `since`."""
    total = {s: sum(day[s] for day in hits.values()) for s in LIMIT_STATUSES}
    per_day = ", ".join(f"{day}: " + " ".join(f"{s} x{n}" for s, n in counts.items() if n) for day, counts in sorted(hits.items()))
    failed = ", ".join(f"{kind} x{n}" for kind, n in sorted(failovers.items())) or "none"
    return (f"Limit hits since {since}: HTTP 429 x{total['429']}, HTTP 402 x{total['402']}" + (f" ({per_day})" if per_day else "")
            + f"; RS Autopilot failover rows: {failed}.")


def folder_size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def autopilot_text() -> str:
    """The text of the autopilot's state file, which names the Vibe chats its open features go on with. "" without an autopilot."""
    text = load_beside("chat_cleanup").autopilot_text(os.environ.get("RS_AUTOPILOT_HOME") or Path.home() / ".rs-autopilot")
    if text is None:
        fail("cannot read the autopilot's state.json. Nothing was removed: a chat that an open feature needs could be among them.")
    return text


def open_chats() -> set:
    """The ids of the chats that are open now, by Vibe's lock files. A lock that stayed behind only keeps a chat longer."""
    return {p.name.removesuffix(".lock.json") for p in (store.SESSIONS.parent / "active").glob("*.lock.json")}


def remove_chat(folder: Path) -> None:
    """Removes one chat folder. Nothing outside the chat store, and never through a link."""
    if folder.parent != store.SESSIONS or folder.is_symlink():
        fail(f"{folder} is no chat folder of {store.SESSIONS}. Nothing in it was removed.")

    for path in folder.rglob("*"):  # Windows refuses to remove a read-only file
        if path.is_file() and not path.is_symlink() and not os.access(path, os.W_OK):
            path.chmod(stat.S_IREAD | stat.S_IWRITE)
    shutil.rmtree(folder)


def cmd_clean(args) -> None:
    """Removes the Vibe chats whose last change is before the day `--before`: the day they were read, so no chat goes unread.
    A chat that is open, or that a feature of the autopilot needs, stays. Settings and the sign-in are in other folders."""
    if not store.SESSIONS.is_dir():
        print(f"No Vibe chats on this PC: {store.SESSIONS} does not exist.")
        return
    if args.before > date.today():
        fail(f"--before {args.before} is in the future: chats that nobody read yet would go.")
    limit = datetime.combine(args.before, datetime.min.time()).timestamp()
    needed, still_open = autopilot_text(), open_chats()
    chats = [p for p in store.SESSIONS.iterdir() if p.is_dir() and not p.is_symlink() and not p.name.startswith(".")]
    for folder in chats:
        if not folder.name.startswith("child-"):
            store.check_format(folder, SCRIPT)

    def stays(folder: Path) -> bool:
        changed = max((f.lstat().st_mtime for f in folder.rglob("*") if not f.is_dir()), default=folder.stat().st_mtime)
        return changed >= limit or folder.name in needed or folder.name in still_open

    # A root chat and its subagent chats stay or go together
    root = {p: (listing_session(p) or {}).get("rootSessionId") or p.name if p.name.startswith("child-") else p.name for p in chats}
    kept = {root[p] for p in chats if stays(p)}
    old = [p for p in chats if root[p] not in kept]
    size = sum(folder_size(p) for p in old)
    if not args.dry_run:
        for folder in old:
            remove_chat(folder)
        gone = {p.name for p in old}
        pointers = store.SESSIONS.parent / "continue-pointers"  # which chat `vibe --continue` takes in a folder
        for pointer in pointers.iterdir() if pointers.is_dir() else ():
            if pointer.is_file() and pointer.read_text(encoding="utf-8", errors="replace").strip() in gone:
                pointer.unlink()
    print(f"{'Would remove' if args.dry_run else 'Removed'} {len(old)} Vibe chats ({size / 1024 ** 2:,.0f} MB); "
          f"{len(chats) - len(old)} stay: changed on or after {args.before}, open, or of a feature the autopilot still works on.")


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    report = sub.add_parser("report", help="tokens, cache share and list-price cost per day and model")
    report.add_argument("--since", required=True, type=date.fromisoformat, help="yyyy-mm-dd, local day")
    report.add_argument("--runs", action="append", metavar="DIR", help="a folder with export.json files; repeat the flag")
    report.add_argument("--device", help="this PC's name, for the history file")
    report.add_argument("--history-dir", help="folder for vibe-history-{device}.csv")
    report.set_defaults(func=cmd_report)
    clean = sub.add_parser("clean", help="remove the Vibe chats that ended before a day")
    clean.add_argument("--before", required=True, type=date.fromisoformat, help="yyyy-mm-dd: the day the chats were read")
    clean.add_argument("--dry-run", action="store_true", help="only say what it would remove")
    clean.set_defaults(func=cmd_clean)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
