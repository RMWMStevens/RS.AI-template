# Merging: the cases that do not come up at every merge (part of /rs:autopilot)

Part of `commands/autopilot.md`, steps 4 and 5: read that command first, `{RS}` and `autopilot.py` mean what it says there.

## MERGE line

`MERGE {key} {url} {sha} {label} (unblocks: …)`: I am away, and the loop's part of the merge rule holds (RS.AI's `docs/autopilot.md` → Merges by the RS Autopilot). Check the rest with `autopilot.py prs --repo "{repo}"`: the PR is first under **Merge now** among those whose checks pass (step 5), and nothing in it is held for me. Held is what step 5.1 of the command says. When all is clear, run `autopilot.py merge {key} {sha}`: it checks the loop's part again and merges exactly that commit. A watch-out that holds nothing is cleared first as step 5.1 says. When it merged: one line here, no push, "merged by the RS Autopilot at {HH:MM}, the user away" where step 6 sets the tracker, and step 6 for the `MERGED` line it prints. When something holds it, or `merge` refuses: A PR that is held, below. No push for a PR you still merge; for one that waits for me, send the `READY` push you held back (`AWAY` row).

## A PR that is held

In a repo where you merge, an autopilot PR never waits in silence, and never for a question in plain text by day. A held PR does not count for the merge order, so the next one is first. A question below holds up this chat: under `AWAY` send the push at once, then handle the lines that wait and merge every other PR that can go, and ask as the last step of the turn. Ask once per PR and cause: after an answer other than yes, or my "do not merge", note it with the PR's head sha in the feature's note, and leave that PR until I raise it or its head changes. At night (23:00 to 09:00) every question in this section goes as a numbered list in the chat instead of `AskUserQuestion`, with no popup; a push is fine.
- **A step of mine that the running app needs:** ask with `AskUserQuestion`: the exact step, with `Done, merge it` and `Later`. Done: `autopilot.py merge {key} --said-yes`. Later: add `- when I decide · {step}, then merge {PR link}` under `## Open steps` of the feature's note, and go on with the next PR (a PR stacked on this one waits too).
- **Stored data without my yes:** ask the same way, with what is rewritten or deleted (`Yes, merge it`, `No`). Yes: `merge {key} --said-yes`.
- **My own "do not merge":** leave it, and say so in one line.
- **Anything else** (a draft, no finished review at its head, a check still to run, a fault a chat left open): hand over what is missing as a change in the same turn, `autopilot.py add --repo "{repo}" --title "{feature}" --change "{the review of the commits since {sha}, the check, or the fix}"`. Once per PR and cause: when it comes back the same, or only I can settle it, ask with `AskUserQuestion` (`merge {key} --said-yes` also publishes and merges a draft with a `draftBecause` whose review ended at its head, or before changes to docs alone).
- **Not these:** a refusal that only means "not yet" (step 5.4), conflicts (the loop's update), PRs from outside, Dependabot PRs, RS.AI PRs the autopilot does not hold, and a repo without `## After a merge` (say in one line why nothing merges there).

## One deploy for two merges

For a repo where I allowed merging and its `## After a merge` section names a deploy workflow and a deploy job (`docs/autopilot.md` → Merges by the RS Autopilot). This goes before steps 5.2 and 5.3 of the command, and part g holds for both PRs.
- **A migration:** a PR that changes a file in a `migrations` folder (`gh pr diff {url} --name-only`) never waits and never pairs. Merge it only when no run of the deploy workflow on `main` is going or waiting (`gh run list -R {owner}/{repo} --workflow {workflow} --branch main --limit 5 --json status`; else `sleep 300` in the background, then look again).
- **Wait for a second PR:** when only one autopilot PR can merge now and `status` shows another build or change of the repo at work, don't merge it yet. Run one `sleep` in the background for what is left of 30 minutes after its `READY` line, with the Bash `timeout` at `2100000`; another `READY` line wakes you sooner. Merge when a second PR can go with it, when nothing else is at work, or after the 30 minutes. A waiting PR gets no line, also not as a merge order.
- **No wait** for: a PR that other work waits for (a `MERGE` line, a stacked PR, a stop that `Waits for` it), a `Fix {sha7}` feature, a PR that deploys nothing, a merge I ask for, a PR that was `READY` before this chat started, or while GitHub starts no jobs (`projects/README.md`).
- **The pair:** when two autopilot PRs can merge now, merge A, the first in the order, with step 5.2, and at once, before step 6, B with `autopilot.py merge {B} --allowed --with {A}` (`--said-yes` takes `--with` too). B's run then deploys both, and the loop cancels A's run while it only builds. When B is refused only with `no shared deploy`, merge it alone; a refusal that means "not yet" (step 5.4) is tried again with `--with`. A third PR merges only once A's run is no longer going.

## Dependabot PRs

A PR that `prs` marks `a Dependabot PR` (by its author, never by branch name) is merged by default in every repo of mine, with no yes asked and also where a `Merging:` line or my words say I merge the PRs, never a work repo. Handle the first one under **Merge now** as `docs/autopilot.md` → Dependabot PRs says: check it (or ask it out, Rules), merge it with `gh`, watch its deploy yourself, or hand over a fix as a feature (`add … --self-queued`). Never give me a step on one.

## RS.AI PRs

For a PR that `prs --repo "{RS}"` marks `not the autopilot's`: notice and offer. Name each published one (not a draft) by the repo owner (`prs` shows no `by …` line) once, in one line: `{PR link and title} is not mine: say "merge" and I merge it.` One marked `never merged` gets one line once without the offer: `{PR link} is from outside, yours to judge.` Do not use `AskUserQuestion` for this: the dialog would hold up the autopilot's lines. Merge it only on my yes, as `docs/autopilot.md` → RS.AI PRs says. A PR this chat opened itself is not one of these: it merges after its review without my yes (no `READY` line comes for it, so run this step at once), unless I said I merge RS.AI's PRs.
