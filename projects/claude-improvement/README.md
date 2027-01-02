# Claude improvement

The outcomes of `/rs:improve` runs and other reviews of my Claude setup: instruction audits, and cost, size and speed numbers. Only the outcome goes here, not the discussion, so the next run (on any PC) can compare with it. Keep folder names, chat titles and work names out of the run files.

## One file per run

`{yyyyMMdd}-{pc}-improve.md` (a second run of the day: `-improve-2.md`), with:

- **Before:** the numbers this run measured, the period they cover and the command that gave them. The next run compares with it; a full run compares with the newest full run, and a light run says `Light run` in its first line.
- **What changed and why:** one line per change, with its reason and where it went (file, PR).
- **Left open:** what was proposed but not done, and why. The next run reads this section first and drops what it settles.
- **Tips for me:** habits of mine that cost time, tokens or rework, with the evidence.
- **Experiment:** a full run proposes one when none is open: `Experiment: {lever} · {number that decides} · ends {date}`; every run copies each open experiment's line forward.

## One name per PC

Each PC has a name, used in the run files and in `history-{pc}.csv`, `autopilot-costs-{pc}.csv` and `vibe-history-{pc}.csv` in this folder: one file per PC, so two PCs never edit the same file. `/rs:improve` keeps the name in the `PC:` line of the PC's own inbox (`~/.rs-ai/inbox.md`, not in git).

Scripts: `scripts/claude-usage.py` (Claude Code use per day and PC, weighed at list prices: a weight to compare, not a bill), `scripts/transcript-stats.py` (chat sizes, turn times and tool calls) and `scripts/token-levers.py` (where the tokens go, per kind of work).

## Inbox items

Chats write their misses and my feedback to the local `~/.rs-ai/inbox.md`. They stay there while `settings/me-sync.off` exists. With the sync on, on a main checkout on `main` with the full setup, `hooks/me-sync.py` moves items for my own project folders and `Lokale map:` names to `inbox/`, one `{yyyyMMdd}-{pc}-{short hash of the item text}.md` file per item, and pushes them. Other lines stay local. How `/rs:improve` reads and deletes them: `commands/improve.md`.
