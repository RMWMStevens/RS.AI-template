"""Chat sizes, subagent use per agent type, the biggest Read results, turn times and tool wait times,
from this PC's transcripts.

Usage: python -I transcript-stats.py [--days 14]

Reads ~/.claude/projects/*/*.jsonl (or projects/ of the folder CLAUDE_CONFIG_DIR names): main chats,
and */*/subagents/*.jsonl (subagents, with the agent type from the .meta.json next to each). The folders are
claude-usage.py's: with more than one account's folder, it also counts chats per account.
Only entries with a timestamp inside the window count.
Usage counts each model reply once (by message id);
tool calls and results are counted per content block. A turn runs from a prompt I typed in a
main chat to the last model reply before my next prompt, minus the time a question to me waited
for my answer. Tool wait is the time from the end of the model's message (or the result before it
in the same message: calls run in turn) to a tool's result, in main chats only (a
subagent's own tool calls sit inside its Agent call). Tool calls are counted per tool, per skill
and per MCP server, so tools that every chat loads but no chat uses stand out. `rs-reviewer` runs are
counted per reviewed branch (the first branch name in the run's prompt, else its PR number), split into fix rounds (a prompt
with `since {sha}`, "fix-only", "only the fix commit" or "round 2/3") and other runs, so runs past the cap of 3 rounds per PR stand out; runs started from an autopilot change chat are counted
apart, because a change request starts the count of 3 again. Prints folder and file names, so keep its
output out of anything shared from a work PC.
"""
import argparse
import collections
import glob
import importlib.util
import json
import os
import re
import statistics
import time
from datetime import datetime, timezone

parser = argparse.ArgumentParser()
parser.add_argument('--days', type=int, default=14)
args = parser.parse_args()

def load_usage():
    """claude-usage.py holds the rule for which account a chat belongs to. Loaded by its path: `python -I` gives a script
    no import path of its own."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'claude-usage.py')
    spec = importlib.util.spec_from_file_location('claude_usage', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


claude_usage = load_usage()
folders = claude_usage.transcript_folders()  # [(projects folder, label, login uuid)]
roots = [(str(folder), label) for folder, label, _ in folders]


def chat_account(path, folder_label):
    """A chat's account, from the accountUuid of its session-owner record."""
    uuid = None
    try:
        with open(path, encoding='utf-8', errors='ignore') as f:
            for line in f:
                if '"session-owner"' in line:
                    uuid = json.loads(line).get('accountUuid')
                    break
    except (OSError, ValueError, AttributeError):
        pass
    return claude_usage.account_label(uuid, folder_label, folders)


cut = time.time() - args.days * 86400
cut_iso = datetime.fromtimestamp(cut, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')
skipped = 0
BIG = 20000  # characters in one tool result
# A fix-round prompt; a fix round worded otherwise counts as another run.
FIX_ROUND = re.compile(r'\bsince [0-9a-f]{7,40}\b|fix-only|only the fix commit|\bround [23]\b', re.I)

main = collections.Counter()
agents = collections.defaultdict(collections.Counter)
chats = []  # (peak context, first-call context, folder)
big_reads = collections.Counter()
tool_chars = collections.Counter()
turns = []  # seconds per main-chat turn
tool_secs = collections.Counter()
calls = collections.Counter()  # tool calls by tool, skill and MCP server, main chats and subagents
reviews = collections.defaultdict(lambda: [0, 0, 0])  # branch -> [other runs, fix rounds, runs in a change chat]
change_chats = {}  # main chat file -> True when it is an autopilot change chat
seen_tool_ids = set()  # a resumed or forked chat copies earlier tool calls: count each once


def stamp(d):
    return datetime.fromisoformat(d['timestamp'].replace('Z', '+00:00')).timestamp()


def bash_name(cmd):
    """Returns the program a Bash command runs, past a leading `cd {folder} &&` and `NAME=value`."""
    words = cmd.replace(';', ' ; ').replace('&&', ' && ').split()
    i = 0
    while i < len(words):
        if words[i] == 'cd':
            i += 2
        elif words[i] in ('&&', ';') or ('=' in words[i] and not words[i].startswith('-')):
            i += 1
        else:
            return words[i].replace('\\', '/').split('/')[-1]
    return '?'


def is_prompt(d, m):
    """Returns True for a message I typed: not a tool result, not text that Claude Code adds."""
    if d.get('type') != 'user' or d.get('isMeta') or d.get('isCompactSummary'):
        return False
    if (d.get('origin') or {}).get('kind', 'human') != 'human':  # a task notification or another session
        return False
    c = m.get('content')
    if isinstance(c, str):
        return True
    kinds = {b.get('type') for b in c if isinstance(b, dict)} if isinstance(c, list) else set()
    return 'text' in kinds and 'tool_result' not in kinds


def is_change_chat(path):
    """Returns True when the main chat file starts with the autopilot's change prompt."""
    if path not in change_chats:
        change_chats[path] = False
        try:
            with open(path, encoding='utf-8', errors='ignore') as f:
                for line in f:
                    if '"user"' not in line:
                        continue
                    m = (json.loads(line).get('message') or {})
                    c = m.get('content')
                    text = c if isinstance(c, str) else ' '.join(b.get('text', '') for b in c or [] if isinstance(b, dict))
                    if text.strip():
                        change_chats[path] = bool(re.match(r'Autopilot, .* \(change\):', text))
                        break
        except (OSError, ValueError):
            pass
    return change_chats[path]


def lines(path):
    global skipped
    with open(path, encoding='utf-8', errors='ignore') as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                skipped += 1
                continue
            ts = d.get('timestamp') if isinstance(d, dict) else None
            if isinstance(ts, str) and ts >= cut_iso:
                yield d


for path, folder_label in [(p, label) for root, label in roots
                           for p in glob.glob(root + '/*/*.jsonl') + glob.glob(root + '/*/*/subagents/*.jsonl')]:
    if os.path.getmtime(path) < cut:
        continue
    sub = '/subagents/' in path.replace('\\', '/')
    if sub:
        try:
            with open(path[:-6] + '.meta.json', encoding='utf-8') as f:
                kind = json.load(f).get('agentType', '?')
        except (OSError, ValueError):
            kind = '?'
        counter = agents[kind]
    else:
        counter = main
    seen, tools, peak, first = set(), {}, 0, None
    started, prompt_at, last_at, asked = {}, None, None, 0.0
    msg_end = {}  # message id -> when its last block was written, or its last tool result came
    review_prompt = sub and kind == 'rs-reviewer'
    for d in lines(path):
        m = d.get('message')
        if not isinstance(m, dict):
            continue
        at = stamp(d)
        if review_prompt and d.get('type') == 'user':
            review_prompt = False
            c = m.get('content')
            text = c if isinstance(c, str) else ' '.join(b.get('text', '') for b in c or [] if isinstance(b, dict))
            found = (re.search(r'branch `([^`]+)`', text) or re.search(r'branch ([\w.-]+/[\w./-]+)', text)
                     or re.search(r'(PR #?\d+)', text) or re.search(r'(pull/\d+)', text))
            branch = found.group(1) if found else '?'
            reviews[branch][1 if FIX_ROUND.search(text) else 0] += 1
            if is_change_chat(os.path.dirname(os.path.dirname(path)) + '.jsonl'):
                reviews[branch][2] += 1
        if not sub and is_prompt(d, m):
            if prompt_at is not None and last_at is not None and last_at > prompt_at:
                turns.append(last_at - prompt_at - asked)
            prompt_at, asked = at, 0.0
        elif d.get('type') == 'assistant':
            last_at = at
            msg_end[m.get('id')] = at  # Claude Code writes each block as it streams: the message ends at its last one
        usage = m.get('usage')
        if d.get('type') == 'assistant' and usage and m.get('id') not in seen:
            seen.add(m.get('id'))
            ctx = sum(usage.get(k, 0) for k in ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens'))
            counter['calls'] += 1
            counter['context'] += ctx
            counter['output'] += usage.get('output_tokens', 0)
            peak = max(peak, ctx)
            first = ctx if first is None else first
        if not isinstance(m.get('content'), list):
            continue
        for b in m['content']:
            if not isinstance(b, dict):
                continue
            if b.get('type') == 'tool_use':
                if b.get('id') in seen_tool_ids:
                    continue
                seen_tool_ids.add(b.get('id'))
                i = b.get('input') or {}
                name = b.get('name') or '?'
                if name.startswith('mcp__'):
                    calls['MCP ' + name.split('__')[1]] += 1
                elif name == 'Skill':
                    calls['Skill ' + str(i.get('skill'))] += 1
                else:
                    calls[name] += 1
                if name == 'Bash':
                    name = 'Bash:' + bash_name(i.get('command') or '')
                tools[b.get('id')] = (name, (i.get('file_path') or '').replace('\\', '/'))
                started[b.get('id')] = m.get('id')
            elif b.get('type') == 'tool_result' and b.get('tool_use_id') in tools:
                name, file = tools[b['tool_use_id']]
                size = len(json.dumps(b.get('content')))
                tool_chars[name] += size
                if name == 'Read' and size > BIG:
                    big_reads['/'.join(file.split('/')[-2:])] += 1
                if not sub and started.get(b['tool_use_id']) in msg_end:
                    mid = started[b['tool_use_id']]
                    wait = max(0.0, at - msg_end[mid])  # from the end of the message, or the result before it: calls run in turn
                    msg_end[mid] = max(msg_end[mid], at)
                    tool_secs[name] += wait
                    if name == 'AskUserQuestion':
                        asked += wait
    if prompt_at is not None and last_at is not None and last_at > prompt_at:
        turns.append(last_at - prompt_at - asked)
    if first is not None:
        counter['runs'] += 1
    if not sub and first is not None:
        chats.append((peak, first, path.replace('\\', '/').split('/projects/')[1].split('/')[0],
                      chat_account(path, folder_label) if len(roots) > 1 else None))

M = 1_000_000
print(f"Last {args.days} days")
print(f"Main chats: {main['runs']}, calls {main['calls']}, context {main['context'] // M}M, output {main['output'] // M}M")
if chats:
    peaks = sorted(c[0] for c in chats)
    print(f"  first-call context median {statistics.median(c[1] for c in chats) / 1000:.0f}K; "
          f"peak above 100K: {sum(p > 100_000 for p in peaks)}, above 300K: {sum(p > 300_000 for p in peaks)}, max {peaks[-1] / 1000:.0f}K")
    per_folder = collections.Counter()
    for peak, _, folder, _ in chats:
        per_folder[folder] += 1
    print('  chats per folder:', ', '.join(f'{k} {v}' for k, v in per_folder.most_common(5)))
    if len(roots) > 1:  # more than one account's folder: chats and peaks per account
        per_account = collections.defaultdict(list)
        for peak, _, _, account in chats:
            per_account[account].append(peak)
        print('  chats per account:', ', '.join(f'{k} {len(v)} (peak above 100K: {sum(p > 100_000 for p in v)})'
                                                  for k, v in sorted(per_account.items())))
print('Subagents by type:')
for kind, c in sorted(agents.items(), key=lambda x: -x[1]['context']):
    print(f"  {kind}: runs {c['runs']}, calls {c['calls']}, context {c['context'] // M}M, output {c['output'] // 1000}K")
if reviews:
    runs = sorted(v[0] + v[1] for v in reviews.values())
    print(f"rs-reviewer per branch: {len(runs)} branches, runs median {statistics.median(runs):g}, max {runs[-1]}, "
          f"above 3 runs: {sum(n > 3 for n in runs)}, more than one non-fix run: {sum(v[0] > 1 for v in reviews.values())}")
    for branch, (other, fixes, in_change) in sorted(reviews.items(), key=lambda x: -(x[1][0] + x[1][1]))[:5]:
        print(f"  {other + fixes}  {branch} (other {other}, fix rounds {fixes}, in change chats {in_change})")
print('Tool calls:', ', '.join(f'{k} {v}' for k, v in sorted(calls.items(), key=lambda x: -x[1])))
print('Tool result size (K characters):', ', '.join(f'{k} {v // 1000}' for k, v in tool_chars.most_common(8)))
if turns:
    t = sorted(turns)
    print(f"Turns in main chats: {len(t)}, median {statistics.median(t) / 60:.1f} min, "
          f"90th percentile {t[int(len(t) * 0.9)] / 60:.1f} min, over 15 min: {sum(x > 900 for x in t)}, "
          f"total {sum(t) / 3600:.0f} h")
print('Tool wait in main chats (minutes):', ', '.join(f'{k} {v / 60:.0f}' for k, v in tool_secs.most_common(8)))
print(f'Reads over {BIG // 1000}K characters, by file:')
for file, n in big_reads.most_common(10):
    print(f'  {n}  {file}')
if skipped:
    print(f'Lines that were not JSON, skipped: {skipped}')
print('--- end')
