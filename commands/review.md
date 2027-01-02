---
description: Review the current branch or a PR with my checklist (RS.AI's own via autopilot.py review, others in a fresh subagent), fix what the branch introduced, list the rest.
argument-hint: "[PR number, branch, or since {sha}]"
---

# Review a change

Target: $ARGUMENTS

- A PR number, a branch, or empty (the current branch against `main`).
- `since {sha}`: only the commits after that sha on the current branch.
  - Use `{sha}...HEAD` in place of `origin/main...HEAD`. The base is `{sha}`.
  - The reviewer still reads the surrounding code, and looks for stale text elsewhere.
  - If those commits include a merge of `main`, the range also holds what `main` brought. After conflicts or big changes in the same files, review the whole branch as round 1. After another merge, use the merge commit as `{sha}` only when every earlier own commit was reviewed; otherwise review the whole branch with the same round number.

## 1. Find the change

- PR (base is `origin/{baseRefName}`):
  - `gh pr view {n} --json number,title,url,headRefName,baseRefName,headRefOid,body`
  - `gh pr diff {n} --name-only`
  - `git fetch origin`
  - `git fetch origin pull/{n}/head`
- Branch:
  - `git fetch origin`
  - `git diff --stat origin/main...HEAD`
  - `git rev-parse HEAD`
- Gather only the file list here. The reviewer reads the diff, and step 3 reads the finding lines.
- Find the work's note with its requirements and decisions (`notes/` or the project's folder; match by branch name, PR text or date).

## 2. Start the reviewer

### RS.AI branches and PRs

Use no subagent. Run this with Bash `timeout: 600000` (see `docs/autopilot.md` → RS.AI reviews):

```bash
python "{RS}/scripts/autopilot/autopilot.py" review {branch} --note "{note}"
```

- `{RS}` is the folder on the first line of `~/.claude/rules/rs-ai/core.md`.
- Later rounds add `--since {sha}`, `--round {n}` and one `--previous "{report}"` for each earlier round, round 1 first. The dedicated PR text check adds `--text`.
- Add `--important "{why}"` for changes to the merge or revert code in `autopilot_body.py`, or when I ask for Claude.
- Add `--claude "{why}"` for a text change that needs Claude.
- Output `Refused`: this computer is interactive only. Keep the PR a draft and tell me its review waits for a computer that is allowed to run it.
- Exit code 3 means still running: run the `--wait` line it prints. Put no shell `timeout` around it, as that kills the reviewer it started.
- Then read the report file it names.
- Output `NO REVIEW`: tell me the change is unreviewed.

### All other repos

- Start a fresh `rs-reviewer` subagent. Set no model or effort on the call, so its Opus and `high` apply even from a chat on another model.
- Pass model `sonnet` for `since` targets (later rounds), for the dedicated PR text check, and when all changed files are docs or only code comments changed. Rule, command, prompt and agent files count as code.
- Agent not available: say so. Use a general-purpose subagent briefed with `agents/reviewer.md`, model `opus`, effort `high`.
- Pass it:
  - target, head, base and note path
  - for changed screens, the mockup and built picture paths of each pair: from `screens.json` in the autopilot's feature folder, else the note's `Screens:` part plus your own picture
  - for a diff with an EF Core migration, the names of the generated files that `agents/reviewer.md` → Read the change leaves out (the reviewer may open them)
  - for `since`, the findings of every earlier round, one line each with its round number (facts, not opinion)
- Do not share your own view of the change. The value of the review is its independence.
- Wait for the result within the same turn. A subagent may go to the background even if you asked for the foreground. Ending the turn can lose its answer, and an unattended stage chat would count the stage as finished.

## 3. Check the findings

- Re-read each finding's line at head. Drop those that do not hold.

## 4. Act

- My own branch:
  - Fix every finding the branch introduced, of any severity.
  - Commit, build and run the tests for the touched code. The full suite comes later (see Rounds).
  - Ask me about trade-offs and problems that were there before.
  - No further round if all those findings concern docs, comments or PR text, and `git diff --name-only --no-renames {head before the fixes} HEAD` lists only `.md` docs (no rule, command, prompt or agent file).
- Someone else's PR: change nothing. Draft comments as `me/on-demand/writing-for-others.md` says. NEVER post.

## 5. Report briefly

- Fixed findings: one line each, with the commit.
- Remaining findings, and why they remain.
- Each requirement: implemented / tested / verified.
- Seen nearby items for me to decide, recorded where Rounds says.

## Rounds

### Count and model

- Max 3 rounds. Up to 5 only for a fix that did not hold.
- Round 1: the whole branch, on Opus. A Vibe build's review runs on Vibe (`docs/autopilot.md` → Review rounds).
- Later rounds: only the fix commits (`/rs:review since {sha}`) and how they interact with the surrounding code, on Sonnet.
- Changes to docs or comments only are still reviewed, on Sonnet, because problems hide in docs. Rule, command, prompt and agent files count as code.
- In RS.AI, its `AGENTS.md` sets the place and model of each round instead of the models named here.

### When it ends

- A round with no findings ends it.
- A round with only docs, comment or PR text findings also ends it once they are fixed, if the fix touched only `.md` docs.
- Fix findings from round 3 on without another review (one exception below).
- Run round 3 only if round 2 had a code finding that the branch introduced, rated 🔴, 🟡 or with a severity you cannot read. Else fix round 2's findings and run the full suite. You are then done, even if a finding was marked `again: yes`.
- Docs, comment and PR text findings are not code findings. Findings in rule, command, prompt or agent files are.
- Fix that did not hold (round 3 finds a code fault from an earlier round still open):
  - Fix it and review only that fix in another round, up to round 5.
  - Still open after 5: ask me at once, with your recommendation first. Choices: merge with the known gap, leave that part out, or try another approach.
  - Unattended: follow `scripts/autopilot/rules/unattended.md` → build.

### Fix and test

- Fix every finding as `me/personality.md` → Autonomy says.
- A change made after a finished review gets only its new commits reviewed, as round 2 from the head that review read. Only a merge with conflicts or big changes in the same files starts again at round 1 with the whole branch.
- A code commit after the last round (such as a CI number) needs its own round before you call the change ready. Fixes from that round need no further review where the rules above end it there.
- A clean merge of `main` adds no round of its own when a round read every code commit of the branch before it.
- Before you merge `main` in after last-round fixes that changed more than docs, review them in one more round (`since` the head that round read), also after round 3. Commit that round's own fixes after the merge. The autopilot's merge gate refuses an unread code commit before a merge.
- After a round's fixes, run only the affected tests.
- Run the full suite once, after the last fixes or after the clean round, before you report ready. Once is enough because it takes time (RS.AI's parallel run takes about 2.5 minutes).

### PR text findings

- Review the text in round 1 and once after the last round. Later fix rounds report nothing about it.
- The dedicated text check reads only the PR text at head: use `--text` in RS.AI, or say that to the `rs-reviewer` subagent in another repo. Skip it when neither code nor text changed since a round that read the text.
- Fix its findings once, without a recheck. They never block a PR or add a code round; a round with only text findings counts as clean.
- Rewrite the PR text once, after all rounds.

### Record

- The note gets one line for the review: final commit, findings fixed, and each dropped finding with a short reason. No round-by-round story, since the fix commits tell it.
- Leftovers are "Seen nearby", for me to decide. Write one line each in the note. In a repo with a folder in RS.AI's `projects/`, write them only in its `-seen-nearby.md` file (line format and naming: `scripts/autopilot/rules/unattended.md` → build).
- Never hand the review itself back to me as a task.
