# Usage and costs

What the usage scripts count, what their dollars mean, and how to read the numbers. Run the commands below from the setup's folder (the root of this repo).

## Why count

The plan's own meter says how much you have used, not what it went to. The scripts count the use from the transcripts on this PC, per day, per model and per kind of work. A saved "before" shows whether a change helped.

## What the dollars mean

The scripts weigh tokens at API list prices: a weight to compare kinds of work and models. On a subscription the dollars are not a bill: you pay a fixed price. Vibe's dollars are an estimate too.

## The scripts

`/rs:improve` runs them all and turns the numbers into a pick list, so most people need only that. On their own:

- `python projects/claude-improvement/claude-usage.py collect --device laptop --days 7 --out-dir projects/claude-improvement/work --history-dir projects/claude-improvement` counts this PC's use per day. `python projects/claude-improvement/claude-usage.py history --history-dir projects/claude-improvement` shows each PC's share per day, and `compare` puts the files of several PCs side by side.
- `python projects/claude-improvement/transcript-stats.py --days 7` gives chat sizes, subagents, the biggest reads, waits, and tools no chat calls.
- `python scripts/vibe-usage.py report --since yyyy-mm-dd` counts what Mistral Vibe used.
- `python scripts/autopilot/autopilot.py costs report` shows what each autopilot stage cost, when the autopilot runs.
- The status line shows the plan's 5-hour and weekly use and the size of this chat.

Each script's docstring at the top of the file lists its flags.

## How to use the numbers

Start with the biggest kind of work. Change one thing, for example a cheaper model for that work, a new chat per task, or an MCP server you do not use turned off. Then count again over the same kind of days and compare. Compare the review findings too: a cheaper model that causes more fixes saves nothing.

## Compare like with like

Use averages per day, the same PC, and keep the days after a change apart from the days before it.

## What stays private

The full report in `--out-dir` names folders and chats. `projects/**/work/` is in `.gitignore`, so git leaves it out. The history and summary files have no such names, but they do show your use: keep them in a private copy. The scripts are for your own setup, not for comparing people.

## Limits

Chats on claude.ai, cloud sessions and scheduled cloud tasks leave no transcript on this PC, so the scripts cannot see them. Claude Code deletes old transcripts (`cleanupPeriodDays`, 30 days by default), so count before that. A new model needs a line in `PRICES`: `claude-usage.py` stops with an error until every model has one (a Vibe model's line goes in `scripts/vibe-usage.py`); `vibe-usage.py` shows n/a with a line and keeps running. `transcript-stats.py` counts no dollars.
