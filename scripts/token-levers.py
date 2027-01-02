"""Shows, per kind of work, where the Claude tokens of this PC go and what two changes would save. Reads transcripts only
and prints no chat text. Run: python -I token-levers.py [days, default 14]

- split: the list-price $ of cache writes, cache reads and output.
- 5m: what the main chats' calls would have cost with the 5-minute cache (writes 1.25x input, but a gap over 5 minutes writes
  the whole prompt again) against the 1-hour cache (writes 2x). Calls that already use the 5-minute cache are left out.
  The gap runs from reply to reply, so it is a little too long.
- tools: the estimated $ of tool results (characters / 3.6), written once and read again by each later call of that chat.
- one action: the share of calls that hold exactly one tool call.
- read again: file reads (Read, or cat/sed/head/tail in the shell) of a file that chat had opened before, also another part of it.
- design to build: of the files a Claude build chat opened, the share the design chat of the same feature had opened too.
"""
import collections, datetime as dt, importlib.util, json, pathlib, re, sys

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("usage", HERE / "claude-usage.py")
usage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usage)

GROUPS = (("file read in the shell", r"cat|sed|head|tail|ls|wc|awk"), ("search in the shell", r"grep|rg|find"), ("git and gh", r"git|gh"),
          ("build and test", r"dotnet|gradlew|npm|node|pytest"))
FILE = re.compile(r"[\w./()\[\]~-]*[\w-]+\.(?:md|py|json|cs|cshtml|razor|js|ts|css|html|kt|kts|xml|yml|yaml|csproj|sql)\b")
READS = re.compile(r"\b(?:cat|sed -n|head|tail)\b")
WORD = r"(?:^|[;&|(\n]\s*)(?:\S*/)?(?:%s)\b"


def group(name, given):
    if name != "Bash":
        return name
    return next((g for g, words in GROUPS if re.search(WORD % words, given.get("command", ""))), "other shell")


def files_read(name, given):
    """The names of the files a call opens. A name, not a path: a design and a build work in other folders."""
    if name == "Read":
        return {given.get("file_path", "").replace("\\", "/").split("/")[-1]}
    if name == "Bash" and READS.search(given.get("command", "")):
        return {f.split("/")[-1] for f in FILE.findall(given["command"])}
    return set()


def length(content):
    if isinstance(content, str):
        return len(content)
    return sum(len(b.get("text") or "") if b.get("type") == "text" else 6000 for b in content or [])


def cache_lever(write, read, short, gap, price, cached):
    """The hypothetical 1-hour and 5-minute cost; a call already on 5m has no saving to show."""
    if short:
        return 0.0, 0.0
    one_hour = (write * 2 * price + read * cached) / 1e6
    five_minute = ((write + read) * 1.25 * price if gap else write * 1.25 * price + read * cached) / 1e6
    return one_hour, five_minute


def main():
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 14
    cutoff = dt.datetime.now().timestamp() - days * 86400
    folders = [pathlib.Path.home() / n / "projects" for n in (".claude",)]
    files = [p for f in folders if f.is_dir() for p in f.rglob("*.jsonl") if p.stat().st_mtime > cutoff]
    work, chats, seen = usage.Work(), [], set()
    opened, again, title = collections.defaultdict(collections.Counter), collections.Counter(), {}
    for path in files:
        calls, at, names, results = [], {}, {}, []
        for line in path.read_text(encoding="utf-8", errors="replace").split("\n"):
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            work.see(path, rec)
            msg, kind = rec.get("message") or {}, rec.get("type")
            if kind in ("agent-name", "custom-title") and path.parent.name != "subagents":
                title[path.stem] = rec.get("customTitle") or rec.get("agentName") or title.get(path.stem)
            if kind == "assistant" and msg.get("usage") and msg.get("model") != "<synthetic>":
                if msg["id"] not in at:
                    at[msg["id"]] = len(calls)
                    calls.append({"id": msg["id"], "t": dt.datetime.fromisoformat(rec["timestamp"]), "model": msg["model"], "n": 0})
                call = calls[at[msg["id"]]]
                call["u"] = msg["usage"]
                for b in msg.get("content") or []:
                    if b.get("type") == "tool_use":
                        names[b["id"]] = group(b["name"], b["input"])
                        call["n"] += 1
                        for f in files_read(b["name"], b["input"]):
                            again[path] += opened[path][f] > 0
                            opened[path][f] += 1
            elif rec.get("subtype") == "compact_boundary":
                for r in results:
                    r["end"] = r["end"] or len(calls)
            elif kind == "user" and isinstance(msg.get("content"), list):
                results += [{"id": b.get("tool_use_id"), "at": len(calls), "tool": names.get(b.get("tool_use_id"), "?"),
                             "len": length(b.get("content")), "end": None}
                            for b in msg["content"] if isinstance(b, dict) and b.get("type") == "tool_result"]
        if calls:
            chats.append((path, calls, results))

    money, tools = collections.defaultdict(collections.Counter), collections.defaultdict(collections.Counter)
    counted = set()  # tool results: a resumed or forked chat copies them too
    for path, calls, results in chats:
        sub = path.parent.name == "subagents"
        kind = work.kind(usage.chat_of(path)) + (" · subagents" if sub else "")
        m, before = money[kind], None
        m["reads"] += sum(opened[path].values())
        m["again"] += again[path]
        for c in calls:
            u = c["u"]
            write, read = u.get("cache_creation_input_tokens") or 0, u.get("cache_read_input_tokens") or 0
            prices = usage.price_for(c["model"], write + read)
            if not prices:
                sys.exit(f"error: no price for {c['model']}. Add it to PRICES in scripts/claude-usage.py, then run it again.")
            price, out, cached = prices
            c["price"], c["cached"] = price, cached
            gap = before and (c["t"] - before).total_seconds() > 300
            before = c["t"]
            if c["id"] in seen:  # a resumed or forked chat copies replies
                continue
            seen.add(c["id"])
            made = u.get("cache_creation") or {}
            short = made.get("ephemeral_5m_input_tokens") or 0
            m["calls"] += 1
            m["one"] += c["n"] == 1
            if not short:
                m["gaps"] += bool(gap)
            m["write"] += ((write - short) * 2 + short * 1.25) * price / 1e6
            m["read"] += read * cached / 1e6
            m["output"] += u["output_tokens"] * out / 1e6
            if not sub:
                one_hour, five_minute = cache_lever(write, read, short, gap, price, cached)
                m["1h"] += one_hour
                m["5m"] += five_minute
        for r in results:
            if r["id"]:
                if r["id"] in counted:
                    continue
                counted.add(r["id"])
            c = calls[min(r["at"], len(calls) - 1)]
            later = max(0, (r["end"] or len(calls)) - r["at"] - 1)
            cost = r["len"] / 3.6 * (c["price"] * (1.25 if sub else 2) + c["cached"] * later) / 1e6
            tools[kind][r["tool"]] += cost
            tools[kind]["~all"] += cost
            tools[kind]["~above 15K characters"] += cost * max(0, r["len"] - 15000) / max(1, r["len"])

    total = sum(m["write"] + m["read"] + m["output"] for m in money.values())
    print(f"{len(chats)} transcripts, last {days} days, ${total:.2f} at list price")
    for kind, m in sorted(money.items(), key=lambda x: -(x[1]["write"] + x[1]["read"] + x[1]["output"])):
        cost = m["write"] + m["read"] + m["output"]
        if not m["calls"]:  # all its replies are copies of another chat's
            continue
        line = f"{kind}: ${cost:.2f} ({cost / total:.0%}), {m['calls']} calls · write {m['write'] / cost:.0%}, read {m['read'] / cost:.0%}, output {m['output'] / cost:.0%} · one action {m['one'] / m['calls']:.0%}"
        if m["reads"]:
            line += f" · read again {m['again'] / m['reads']:.0%} of {m['reads']} file reads"
        if m["1h"]:
            line += f" · gaps over 5 min {m['gaps']}, 5m instead of 1h {(m['5m'] - m['1h']):+.2f} $ ({(m['5m'] - m['1h']) / cost:+.0%})"
        print(line)
        t = tools[kind]
        print("   tools " + ", ".join(f"{k.strip('~')} {v / cost:.0%}" for k, v in t.most_common(7)))

    by_feature = collections.defaultdict(lambda: collections.defaultdict(set))
    for path, _, _ in chats:
        chat = usage.chat_of(path)
        feature, _, stage = (title.get(chat) or "").rpartition(" · ")
        if stage in ("design", "build"):
            by_feature[feature][stage] |= set(opened[path])
    pairs = [(f["design"], f["build"]) for f in by_feature.values() if f["design"] and f["build"]]
    if pairs:
        both, built = sum(len(d & b) for d, b in pairs), sum(len(b) for _, b in pairs)
        print(f"design to build: {len(pairs)} features with both on Claude, {both} of the {built} files the builds opened ({both / built:.0%}) the design had opened too")
    else:
        print("design to build: no feature with both chats here")


if __name__ == "__main__":
    main()
