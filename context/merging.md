# Merging PRs

Read this before you merge or hold a PR, handle a Dependabot PR or say who merges. Merges are the user's, except as below, in the user's own repos only, never a work repo. `gh` and the branch rules are in `rules/core.md` → Git.

Claude merges only in repos of the GitHub account in `settings/github-owner.txt` (RS.AI folder). Without that file it merges nothing.

## When Claude merges

1. The `/rs:autopilot` chat merges under the merge rule and the RS.AI PR limits in `docs/autopilot.md`.
2. Any chat the user works in (not an RS Autopilot stage chat) may merge a PR it opened, with `gh pr merge --merge --match-head-commit {sha}` at the commit where its review finished, when all of this holds:
   - every finding is fixed;
   - its checks pass (a repo without checks passes);
   - in RS.AI, only while the Windows test is on (no `settings/windows-test.off`), when it changes a file that is not `.md`: the commit status `Windows test` on its head is `success` (`addons/windows-test/README.md`); no status yet is not a pass, so wait for it;
   - it holds no step only the user can do without which the live site or app does not run well (an optional step holds nothing);
   - it, its deploy and any job it adds that runs by itself rewrite or delete no stored data, unless the user approved that change (the note's `Stored data:` line);
   - in RS.AI: the user did not say that the user merges its PRs;
   - the project's notes have an `## After a merge` section: then watch and restore as `docs/autopilot.md` → After a merge says. Without that section, the user merges.
3. Dependabot PRs, below.

None of these covers a PR from a fork, or by an account other than the user's or Dependabot's.

Where the rules above allow a merge, merge the published PR, always: never hand the user the merge or say it waits for the user. A hold that comes from a docs, comment or PR text finding is no reason to wait: fix it or judge it yourself, publish, merge. Only a real code problem still open after the last review round (then ask at once, `commands/review.md` → Rounds), a step of the user's that the running app needs, the user's "do not merge" or stored data the user did not approve holds a PR: never docs or PR text, after any number of rounds (the user, 2026-12-21 and 2026-12-25). A real hold is asked at once, never in plain text (`docs/autopilot.md` → What holds a PR).

- Don't hold a PR and wait for the user to notice: make it ready (review, fixes) and merge it. When you are unsure about a risk, or whether a step is optional, ask the user and send a push.
- Before a PR merges, every check it names that can run before the merge has run. One a guard blocks is not left as "not run": give the user the command, or fix the guard. A check that can only run after the deploy never holds a PR: list it as an after-deploy check.

## Dependabot PRs

A Dependabot PR is one with author `app/dependabot` and not from a fork (`gh pr view --json author,isCrossRepository`), never judged by its branch name. In any repo of the user's, Claude merges one by default, any size of bump, once it has checked there is no big issue: release notes read for breaking changes, and checks green, or a local build and test run when the repo has no PR checks. A problem becomes a follow-up PR with the bump and the fix, which Claude merges under the rules above: never a step for the user.
