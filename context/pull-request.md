# Pull request

The detail of step 6 in `rules/way-of-working.md`: read it before you open a PR, write PR or issue text, handle a review comment or clean up after a merge.

## Open it

- Push and open a draft PR with `gh`. My repos have no second human reviewer, so your review is the review.
- A PR is for a change that ends up on `main`. Work for another branch, such as a feature branch that is not merged yet, is a commit pushed to that branch. The exception is a stacked PR of the autopilot (`scripts/autopilot/rules/unattended.md` → build).

## Text

- PR text is short:
  - one sentence on what and why
  - a verification part: each requirement marked ✅ verified, 🟡 partly or manual, or ⬜ not verified, with the commit
  - the effect of a revert
  - a heads-up only if needed (a setting, a step after merge)
  - follow-ups inside a `<details>` block
- No file lists, no "tests pass" filler, no empty headings. Paths in code formatting.
- GitHub reads "close", "fix" or "resolve" (also ending in -s, -d or -es) before a PR or issue number or link as an order, and closes that one at the merge. So use those words only for the issue this PR solves (`fixes`). For any other, write `follows #12` or `the bug of #12`, in PR text and commit messages.
- To replace a PR or issue body: write the new text to a file with the branch in its name (parallel subagents share the scratch folder), check it is not empty, then overwrite. Piping a failed command into `gh pr edit --body-file -` would blank the text.

## Issues and comments

- An issue you made for me, or that I gave you to work on, is yours to edit without asking: add new facts once proven and say what you changed. Never delete it or empty its text.
- A human comment on my PR that concerns only docs or PR text: fix it right away.

## Trim and clean up

- After the merge, without being asked: pull `main` in the main checkout if that checkout is on `main` (`rules/core.md` → Git). Do not switch its branch, since another chat may be working there. Delete the branch and its worktree.
- Then trim a note in RS.AI's `projects/` to: feature, decisions (max 250 characters each, linking a decision record page), one line per finished step, and what is still unbuilt.
- Check the note size (`rules/way-of-working.md` → Notes). If the work changed the project `README.md`, check its size too (`rules/core.md` → My own projects).
- A note in the repo's own `notes/` is trimmed the same way inside the PR, before `gh pr ready`, so it merges with the code.
