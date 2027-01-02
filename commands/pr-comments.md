---
description: Sort a GitHub PR's review comments into code changes and draft replies, make the changes I pick, never post.
argument-hint: "[PR number]"
---

# Handle PR review comments

PR: $ARGUMENTS

With no number, take the current branch's PR (`gh pr view --json number`). Never post anything to GitHub.

1. **Read everything.**
   - Conversation: `gh api --paginate repos/{owner}/{repo}/issues/{n}/comments` (unlike `gh pr view --comments`, this also works on an old `gh`)
   - Line comments: `gh api --paginate repos/{owner}/{repo}/pulls/{n}/comments`
   - Review summaries: `gh api --paginate repos/{owner}/{repo}/pulls/{n}/reviews`
   - Resolved state, which only GraphQL gives (`--paginate` needs the name `$endCursor`):

     ```bash
     gh api graphql --paginate -F owner={owner} -F repo={repo} -F n={n} -f query='
     query($owner: String!, $repo: String!, $n: Int!, $endCursor: String) {
       repository(owner: $owner, name: $repo) {
         pullRequest(number: $n) {
           reviewThreads(first: 100, after: $endCursor) {
             pageInfo { hasNextPage endCursor }
             nodes { isResolved comments(first: 1) { nodes { databaseId } } }
           }
         }
       }
     }'
     ```

   - Read whole threads, and the code they point at as it is at the PR head.
2. **Give each thread a verdict.**
   - Worth it: change the code.
   - Valid but out of scope: reply, and add it to the note's follow-ups.
   - Question: reply with the answer.
   - Already done: reply saying where (commit or file:line).
   - No merit: reply with a reason based on the code or a rule.
   - Resolved: nothing.
   - A point settled in the note's `## Decisions` stays closed unless the comment adds a new fact.
3. **Show two lists and ask which changes to make**, as `me/personality.md` → Talking says, with a recommendation on each.
   - Changes: thread, file:line, fix.
   - Replies: a short draft, answer first, that quotes the reviewer's point. Put each in its own fenced block, ready to paste. Follow the guidance on review comments in `me/on-demand/writing-for-others.md`.
   - Changes to docs or PR text only: just make them and list them as done. Ask only about the rest.
4. **Make the picked changes.** Commit, build, test and push. Add one `## Decisions` line per settled point.
