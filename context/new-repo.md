# A new GitHub repo

Run these for each repo you create for me, a fork too, once it has a first commit.

1. Merged branches are deleted, so they don't pile up: `gh repo edit {owner}/{repo} --delete-branch-on-merge`
2. Nobody can force-push to the main branch or delete it, me included. Normal pushes and merges still work:

   ```bash
   gh api repos/{owner}/{repo}/rulesets -f 'name=main: no force push, no delete' -f target=branch -f enforcement=active -F 'conditions[ref_name][include][]=~DEFAULT_BRANCH' -F 'conditions[ref_name][exclude][]' -f 'rules[][type]=deletion' -f 'rules[][type]=non_fast_forward'
   ```

   Check: `gh api repos/{owner}/{repo}/rules/branches/{main branch} -q '[.[].type]'` shows both rules.
3. The repo's instructions go in `AGENTS.md`, with no `CLAUDE.md`, once there is something to say: Claude Code and Vibe both read it. A `CLAUDE.local.md` there makes Claude Code skip `AGENTS.md`, unless the **Project instructions** setting is `claude-md-and-agents-md`. RS.AI keeps its `CLAUDE.md`, which holds the parts for Claude Code only.
