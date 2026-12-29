# Claude improvement

The outcomes of `/rs:improve` runs and other reviews of my Claude setup: instruction audits, and cost, size and speed numbers. Only the outcome goes here, not the discussion, so the next run (on any PC) can compare with it. Keep folder names, chat titles and work names out of the run files.

## One file per run

`{yyyyMMdd}-{pc}-improve.md` (a second run of the day: `-improve-2.md`), with:

- **Before:** the numbers this run measured, the period they cover and the command that gave them. The next run compares with it; a full run compares with the newest full run, and a light run says `Light run` in its first line.
- **What changed and why:** one line per change, with its reason and where it went (file, PR).
- **Left open:** what was proposed but not done, and why. The next run reads this section first and drops what it settles.
- **Tips for me:** habits of mine that cost time, tokens or rework, with the evidence.

## One name per PC

Each PC has a name, used in the run files and in `history-{pc}.csv`, `autopilot-costs-{pc}.csv` and `vibe-history-{pc}.csv` in this folder: one file per PC, so two PCs never edit the same file. `/rs:improve` keeps the name in the `PC:` line of the PC's own inbox (`~/.rs-ai/inbox.md`, not in git).

Scripts here: `claude-usage.py` (Claude Code use per day and PC, weighed at list prices: a weight to compare, not a bill) and `transcript-stats.py` (chat sizes, turn times and tool calls).
