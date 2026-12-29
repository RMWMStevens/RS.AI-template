# Accounts: working without a plan doc (part of /rs:autopilot)

Part of `commands/autopilot.md`: read that command first, `{RS}` and `autopilot.py` mean what it says there.

## Step 7: an account with no plan doc
- **An account with no plan doc** (this chat runs on an account whose entry in `~/.rs-autopilot/accounts.json` has `"planDoc": false`; add it once when I say I switched, the email is in `status`, keep its other values): the tracker is the Markdown plan in `{RS}/projects/`, which this account reads like any other, so designs, builds, the bug check and the hand-over of unfinished features go on as usual. What stays different is the write routing: a stage chat (design too) writes the plan changes it would have made to `plan-changes.md` instead of the plan, and the `/rs:autopilot` chat applies them (step 7). When I give an idea that is not handed over as a feature (no `work on`), also add the line `{project}: add row: Ideas inbox: {text}` to `plan-changes.md` (never a bugs row: the bug check would hand it over by itself), so the next chat adds it without being asked.
