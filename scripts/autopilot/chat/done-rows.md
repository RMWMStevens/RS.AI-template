# Done bug rows and feature lists (part of /rs:autopilot, step 7)

Part of `commands/autopilot.md`: read that command first, `{RS}` means what it says there. Each project's tracker is its Markdown plan, `20261228-plan.md` in its folder in `{RS}/projects/` (its README links it); the old docs on claude.ai are read-only history, no chat changes them. A row of the plan's Bugs and changes table that has been Done for 7 days is deleted. Each project's feature list is compared with the plan's feature table, for rows I changed myself. This hands nothing over and writes no message.

**Projects:** each folder in `{RS}/projects/` whose `README.md` links a Markdown plan (`grep -H "20261228-plan.md" "{RS}"/projects/*/README.md`), also one with no work running.

**Once a day per project:** skip one whose `Checked:` date is today (`grep -H "^Checked:" "{RS}"/projects/*/*-done-bugs.md`). Get today and the cutoff in this turn, never from memory, because a chat can run for days: `date +%F; date -d '7 days ago' +%F`.

**The file:** `{yyyyMMdd}-done-bugs.md` in the project's folder, created when missing:

```markdown
# Done bug rows
Checked: 2026-12-22

- 2026-12-22 · {row text}
```

**For each project:**
1. Read the Markdown plan file itself, never the old doc on claude.ai. A plan with no Bugs and changes table: write the file with `Checked: {today}` alone, and go on to step 7.
2. Add a line for each Done row whose text the file does not hold. Its date is the day the row was marked Done, from the first of these that gives one:
   1. A date in the row that says when it was done, fixed or merged. Never a date that says when it was reported or asked (`feedback of 13 Dec`).
   2. The merge date of the PR the row names.
   3. When the row names none: the merge date of the PR that did the work, found by its title among the merged PRs, or in the project's notes.
   4. The plan file's git history, when it shows a date for the change to Done.
   5. Today.

   When more than one PR fits, take the newest. Get merge dates, in local time, with one command per repo, only when a row needs it, also for an older repo that the project's `README.md` names. Search from the day before the oldest date of those rows, because GitHub searches in UTC: `gh pr list -R {owner/repo} --state merged --limit 300 --search "merged:>={that day}" --json number,title,mergedAt --jq '.[] | "\(.number) \(.mergedAt | fromdateiso8601 | strflocaltime("%Y-%m-%d")) \(.title)"'`.
3. Remove each line whose text no Done row has (the row is Open or In progress again, was reworded, or is gone). Delete no row for it.
4. A row is due when it is Done in this read and its line has the cutoff date or an earlier one. Delete the due rows from the plan file with Edit: remove their table rows. A row that was not deleted stays, with its line, for the next check.
5. For each deleted row, remove its line.
6. Set the `Checked:` line to today.
7. Compare the feature list, `{yyyyMMdd}-features.md` in the project's folder (created when missing), with the plan's feature table (the table with a Status column, not the Bugs and changes table; it may have no Must/Should/Could column): make the list's lines match the table, as step 1 of the command says, and write only when a line differs. A row with no priority, or a table with no such column, gives a line without one: never give a feature a priority the plan does not have. A plan with no such table gets no list.
