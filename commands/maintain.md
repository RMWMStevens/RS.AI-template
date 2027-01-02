---
description: One maintenance pass over the PRs merged to main since the last one: review them in groups, fix small findings in one PR, ask about major ones.
---

# /rs:maintain

The per-PR reviews are capped (`commands/review.md` → Rounds), so late findings reach `main`. This pass looks at `main` itself, as it is now, in groups of related PRs, one reviewer per group, to keep each run small. It works in any repo, with or without the RS Autopilot. In an autopilot build chat it runs as written: the stage rules (`scripts/autopilot/rules/unattended.md` → How you ask) put each question in `questions.json` instead of `AskUserQuestion`.

## 1. Find the repo, the notes and the tracker
- **The repo:** the current folder's git repo. `git fetch origin`; the pass reads `origin/main`, whatever branch the checkout is on.
- **The notes:** `notes/` in the repo, or the repo's folder in RS.AI's `projects/` (its README links the repo with a `Lokale map:` line).
- **The tracker:** the project's README says where its backlog and feature statuses are listed (a doc, an issue list, a file); bug rows go to the project's open-bugs file, not the tracker (step 6). Read that part as it says.
- Keep the pass's own note: the one handed over, else `{notes folder}/{yyyyMMdd}-maintenance.md` with `## Progress` and `## Decisions` (`rules/way-of-working.md` → Notes).

## 2. Find the PRs to look at
```text
gh pr list --state merged --base main --limit 200 --json number,title,mergedAt,mergeCommit,body
```
- A PR's files come from git, `git diff --name-only {merge commit}^1 {merge commit}`: `gh pr list` stops its `files` field at 100 without a message.
- The marker: a line `Covered up to: {sha}`, the `origin/main` head a pass read. Take the newest of two places: the text of the newest PR whose title starts with `Maintenance: ` (exactly; a title with "maintenance" elsewhere does not count), and the pass notes (`{notes folder}/*maintenance*.md`), because a pass that found nothing has no PR. The newest sha is the one furthest along `origin/main` (`git merge-base --is-ancestor {a} {b}` succeeds when `{a}` is the older one). A `Maintenance: ` PR and no marker in either place (for example a PR from an older routine): ask which sha to start from (`AskUserQuestion`; `git log --first-parent` helps to pick one).
- The PRs: those whose merge commit is on `origin/main` after that sha (`git log --first-parent --format=%H {sha}..origin/main`), leaving out every PR whose title starts with `Maintenance: `. A PR that merged while the last pass ran is after the sha, so it is not missed. With no marker and no `Maintenance: ` PR: those merged in the last 14 days (`date -u -d '14 days ago' +%Y-%m-%dT%H:%M:%SZ`).
- No PR left and no open Seen nearby item (step 2b): say so and stop. A pass over nothing new costs a review for no gain. With Seen nearby items only, skip steps 3 and 4.

## 2b. Take the open Seen nearby items along
Why: the per-PR reviews leave Seen nearby items that nobody fixes, and they pile up. A repo with a folder in RS.AI's `projects/` keeps them in the file there whose name ends `-seen-nearby.md` (`commands/review.md` → Rounds; `commands/autopilot.md` → step 1). A repo with no such file: skip this step. Each line is `small` or `major` and counts as a finding of this pass, whatever PR it came from.
- Take the lines out of the file at once: copy them into a file in the pass note's own folder (`rules/way-of-working.md` → Notes: the note itself stays at or under 15,000 bytes; in the repo's `projects/` folder it syncs, so a cancelled pass loses nothing), link it from the note, then delete the lines from the Seen nearby file, so the autopilot's own Seen nearby hand-over (`scripts/autopilot/chat/empty-queue.md`) cannot hand the same item over while the pass runs. Edit the file in RS.AI's main checkout, on `main` (`rules/core.md` → Git), never in the pass's worktree.
- Check each item against `origin/main`. One that is fixed already, or no longer true, is dropped: say so in that file, with the reason.
- Small items are fixed in step 5, major ones asked in step 6. A major item that gets `Design it first` goes to the open-bugs file (step 6), and its line stays out of the file.
- Put a line back, with its reason added, only when a person must do the item (a login on a server) or its files are in flight in another chat. List each one in the PR text, or in the report when no PR opens.

## 3. Group them
Group the PRs by page or type of feature, from each PR's title and changed files (in a repo of commands, hooks and rules: by area). A PR that touches several areas goes with the one that has most of its files. Show the groups in one list (name, PR numbers) and go on. Each group has:
- its PRs, the oldest one by `mergedAt`;
- its base: `git rev-parse {merge commit of the oldest PR}^1`, the state of `main` before that PR. This holds for merge commits and squash merges. A rebase merge leaves the PR's commits on `main` one by one: say so in the note, and take the parent of the PR's first commit instead;
- its files: the changed files of its PRs that still exist on `origin/main` (`git cat-file -e origin/main:{path}`).

## 4. Review the groups in parallel
Start the reviewer as a fresh subagent, also in RS.AI (`autopilot.py review` takes one branch, not a group of merged PRs): the `rs-reviewer` agent, with the fallback of `/rs:review` step 2 when it is not available, in maintenance mode (`agents/reviewer.md` → A maintenance pass), with no model or effort on the call, so its own (Opus at `high`) apply: the pass makes up for the lighter per-PR reviews. Start the groups' reviewers at the same time, at most 4 at once (in the background), and the next one as one ends: one after another, 9 groups took 72 minutes (a maintenance pass, measured in the `/rs:improve` run of 15 Dec 2026). At the first rate-limit or usage-limit error, start no more at once: run the rest one at a time. Pass: the group's PR numbers and titles, the base, the head (`git rev-parse origin/main`), the files, and the notes of those PRs when they exist. Don't pass your own view of the code.

Check what comes back as `/rs:review` step 3 says (read each finding's line again at the head, drop one that doesn't hold, and keep a list of the dropped ones with the reason). Each finding comes back `small` or `major` (`agents/reviewer.md` → A maintenance pass). Its Seen nearby items (flaws outside the group's files) are handled as step 2b says: size each one as `small` or `major` the way `agents/reviewer.md` → A maintenance pass defines it, because the reviewer gives them no size. One that is not a code fix (a step after the merge, a note outside the repo) goes into the seen-nearby file, or the report in a repo without one, with its reason. Write the group's findings and dropped ones into a file in the note's folder, and one line per group into the note: how many findings, and the tokens and time of its reviewer run (from the agent's result).

## 5. Fix the small findings in one PR
When every group is done, fix all small findings of the whole pass together, the small Seen nearby items too. With none, go to step 6.
- One worktree and branch from `origin/main`: `maintenance-{yyyyMMdd}` in `{parent folder of the checkout}/( local )/worktrees/{repo name}/`, beside the checkout, never inside it (`rules/way-of-working.md` → 3. Build). One commit per group, and one for the Seen nearby items.
- On a computer that is interactive only (`python "{RS.AI folder}/scripts/unattended.py"` says so), make the fixes in this chat. Elsewhere, in a repo of mine whose notes README has a line `Builder checks: {command}` and no line starting `Builder: claude` (`docs/autopilot.md` → The Vibe builder), one fresh Flash run makes the fixes instead of this chat: write the findings (each with its file and line, the effect and the exact fix) and the small Seen nearby items to `{parent folder of the checkout}/( local )/worktrees/{repo name}/maintenance-{yyyyMMdd}-vibe/prompt.md` (outside the worktree), with the instructions: one commit per group, one for the Seen nearby items, run the checks until they pass, no push and no `gh`, change nothing else, and below them the text of `{RS.AI folder}/scripts/autopilot/rules/vibe-calls.md`. Then run it with `run_in_background: true` (a Flash run can take longer than the 10 minutes one Bash call allows) and wait for its end, with a new uuid as the session id: `python "{RS.AI folder}/scripts/vibe_run.py" run --cwd "{worktree}" --prompt-file "{that prompt.md}" --out "{that folder}/run" --session-id {uuid} --thinking high --branch maintenance-{yyyyMMdd} --checks "{the Builder checks command}"`. It is the autopilot's launcher: the same hook (it denies `git push` and `gh`), the same re-run of the checks, the same check that only the branch moved and the same write bound (the worktree, the run folder, the prompt folder and the temp folder (`TMPDIR` when it is set); `vibe_run.py` sets it). Its exit code and `run/exit.json` say what happened: 0 is done (read `git diff origin/main...HEAD` yourself and confirm each finding is fixed); 1 means Vibe failed (`kind`: missing, guard, project-files, signin, 402, limit or crash): fix the findings yourself, and say in the PR text that Flash failed and why; 2 means the check found a mismatch (`problems`): look at `git status` and `git log origin/main..`, fix the findings yourself on top of what is right, and say so in the PR text.
- Run the repo's build and tests, as its `CLAUDE.md`, `AGENTS.md` or README says, with no new warnings in the code you touched. Do not write a check kit that nothing asked for.

## 6. Ask about the major findings
Ask one question per major finding (a major Seen nearby item too), all of them in one round after the small fixes are committed: in an autopilot build chat all in one `questions.json` (no limit on how many), at the keyboard as `me/personality.md` → Talking says. A second round only for what the answers raise. Say the finding, its location and effect, and what the fix would change. Options, your recommendation first and marked `(Recommended)`:
- `Fix it in this PR`: fix it on the same branch (make the worktree first when step 5 made none) and say so in the PR text.
- `Design it first`: add the row to the project's open-bugs file (`commands/autopilot.md` → step 1, The small files), when the repo has a folder in RS.AI's `projects/`: a bug row goes to that file only, not to the tracker. In a repo with no such folder: a new note `{notes folder}/{yyyyMMdd}-{slug}.md` with the finding under `## My note`. Say where it went.

With nothing left to fix in code, open no PR: write the marker into the note (step 7), remove the worktree and branch if there is one, and report that the pass found nothing to fix.

## 7. Verify, review, open the PR
- **The marker:** at the end of every pass, with or without a PR, write the line `Covered up to: {sha}` (the head, `git rev-parse origin/main`, read in step 2) into the pass note, on a line of its own that stays when the note is trimmed. Step 2 of the next pass reads it. A note in the repo's `notes/` with no PR: write it into the main checkout's copy, which stays when the worktree goes.
- When step 6 fixed something, run the repo's build and tests again, with no new warnings in the code you touched.
- Title `Maintenance: {what it covers}`, for example `Maintenance: autopilot and hooks, 6 PRs`. The exact prefix is what step 2 reads.
- Review the PR through `/rs:review`, in the rounds of `commands/review.md`, and write its cost (tokens, from the transcript or `cost-state`) into the note.
- Open the PR as `rules/way-of-working.md` → 6. Pull request says. Its text: what the pass covered (the groups and PR numbers), what was fixed, the marker line `Covered up to: {sha}`, the Seen nearby items fixed, dropped and left (each left one with its reason), and in a `<details>` block the major findings with their answers.
- Report: the PRs and groups covered, the findings fixed, the majors and where each went, the findings dropped in step 4, the Seen nearby items fixed, dropped and left with their reasons, the cost per reviewer run, and what is on me.
