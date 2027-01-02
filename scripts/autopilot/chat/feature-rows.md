# Feature lists (part of /rs:autopilot, step 7)

Part of `commands/autopilot.md`: read that command first, `{RS}` means what it says there. Each project's tracker is its roadmap, `roadmap.md` in its folder in `{RS}/projects/`; the old docs on claude.ai are read-only history, no chat changes them. Each project's feature list is compared with the roadmap's feature table, for rows I changed myself. This hands nothing over and writes no message.

**Projects:** each folder in `{RS}/projects/` that holds a roadmap, also one with no work running.

**Once a day per project:** skip one whose `Checked:` date is today (`grep -H "^Checked:" "{RS}"/projects/*/*-features.md`). Get today in this turn, never from memory, because a chat can run for days: `date +%F`.

**The file:** `{yyyyMMdd}-features.md` in the project's folder, created when missing:

```markdown
# Features
Checked: 2026-12-29

- Want · Not started · {feature}
```

**For each project:**
1. Read the roadmap file itself, never the old doc on claude.ai.
2. Compare the feature list with the roadmap's feature table (the table with a Status column; it may have no Bucket column): make the list's lines match the table, as step 1 of the command says. A row with no bucket, or a table with no such column, gives a line without one: never give a feature a bucket the roadmap does not have. A roadmap with no such table gets no list.
3. Set the `Checked:` line to today and write the file.
