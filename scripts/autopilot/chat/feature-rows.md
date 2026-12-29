# Feature lists (part of /rs:autopilot, step 7)

Part of `commands/autopilot.md`: read that command first, `{RS}` means what it says there. Each project's tracker is its Markdown plan, `20261228-plan.md` in its folder in `{RS}/projects/` (its README links it); the old docs on claude.ai are read-only history, no chat changes them. Each project's feature list is compared with the plan's feature table, for rows I changed myself. This hands nothing over and writes no message.

**Projects:** each folder in `{RS}/projects/` whose `README.md` links a Markdown plan (`grep -H "20261228-plan.md" "{RS}"/projects/*/README.md`), also one with no work running.

**Once a day per project:** skip one whose `Checked:` date is today (`grep -H "^Checked:" "{RS}"/projects/*/*-features.md`). Get today in this turn, never from memory, because a chat can run for days: `date +%F`.

**The file:** `{yyyyMMdd}-features.md` in the project's folder, created when missing:

```markdown
# Features
Checked: 2026-12-29

- Must · Not started · {feature}
```

**For each project:**
1. Read the Markdown plan file itself, never the old doc on claude.ai.
2. Compare the feature list with the plan's feature table (the table with a Status column; it may have no Must/Should/Could column): make the list's lines match the table, as step 1 of the command says. A row with no priority, or a table with no such column, gives a line without one: never give a feature a priority the plan does not have. A plan with no such table gets no list.
3. Set the `Checked:` line to today and write the file.
