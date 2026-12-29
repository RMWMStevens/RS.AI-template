# RS.AI: core rules

For every project on a PC with the full RS.AI setup. Change rules in RS.AI, never in the copies under `~/.claude/rules/`: the next sync overwrites them.

## How to decide
- Take the simplest safe route. Add a layer, type, flag, retry, cache or file only when a requirement or measured data needs it; reuse what the codebase does for the same problem. Before showing a plan or diff, ask whether it can be simpler.
- Numbers come from a named run. Never derive or predict one: write "not measured", or run it again. Compare like with like, and say which period the data covers before you call it a baseline. A claim about how CI or another service will behave gets a docs source or a run, or stays out.
- When behaviour is unclear, say so with `⚠️ UNCERTAIN: {what is unclear} (requires human review)`. State only what is unknown.
- Say whether behaviour is standard behaviour of a library, framework or service, or custom code in the project: they get fixed in different places.

## Git
- NEVER force-push, and never push to `main` directly: every change goes through a GitHub PR. Merges are mine, unless `context/merging.md` (RS.AI folder) allows it: read it before you merge a PR, handle a Dependabot PR or say who merges.
- Edit `me/` and `projects/` on `main`, without a PR: the automatic sync pushes them only when it is on (it is off while `settings/me-sync.off` exists). A Vibe chat's edits sync (and get the secret scan) only at the next Claude chat start or end. Anything else waits for me to push it by hand.
- Pull RS.AI and the repo you work in only when that checkout is on `main`: `git pull --rebase --autostash`, so local commits and changes stay on top.
- Before you move or delete a folder, or call it no repo, search it for `.git` at every depth.
- NEVER delete a branch or worktree that has uncommitted changes or commits that exist nowhere else.
- When you create a GitHub repo for me, run `gh repo edit {owner}/{repo} --delete-branch-on-merge` (GitHub has no account-wide default), so merged branches don't pile up.

## When I correct how you work
A correction to how Claude works goes into RS.AI, not Claude's memory: a `me/` line on `main`, anything else as a branch and PR. Memory stays on one machine. A rule line needed only at some moments goes into the on-demand file for that moment, and an always-on line gets no date tag. A preference for one project only stays with that project (→ My own projects; else that repo's `CLAUDE.local.md`, listed in its `info/exclude` (`git rev-parse --git-path info/exclude`)): Claude Code loads that file as instructions, memory is only background.

When I say it is for later, when I catch a wrong or misleading claim of yours, or when you notice a miss of your own or a gap in a rule RS.AI should have covered, add a line to `~/.rs-ai/inbox.md` at once, without asking: `- {yyyy-MM-dd} · {project} · {what happened} · {the change you suggest}`. A Vibe chat adds its misses there too. For a caught claim, first correct it and find its cause; a tool that printed something misleading gets fixed as `me/personality.md` → Autonomy says, instead of a line. When the file is missing, create it with `Last run: never` as its first line. It is local to this PC, not in git; `/rs:improve` works through it.

The outcome, not the discussion, of `/rs:improve` and other reviews of my Claude setup (past chats, usage, instruction audits) goes in RS.AI's `projects/claude-improvement/`, as its README says.

## My own projects
RS.AI's `projects/` holds my notes on my own servers, sites and projects; `projects/README.md` lists them. When a chat works on one of them, from any folder, read `projects/README.md` and that project's `README.md` first, and keep both up to date as the work goes on, the project's `README.md` at or under 10,000 bytes (`wc -c`): history goes in a dated note the README links. Write what you learn there, not in Claude's memory. A preference I state for one of them goes into its `README.md` in the same chat; say where. Before you write a CLI command for a server, grep that server's notes for the command and its earlier result, and prefer a route that worked there.

When you make a `projects/` folder for a repo of mine, add a line `` Lokale map: `{folder name}` `` to its `README.md`: a chat that starts in or below that folder then gets a pointer to the notes.

## Tools on this PC
When I ask for a tool, or a task needs a missing one (Python, .NET SDK, Node, gh, a CLI), install it with winget at its newest version (`winget install --id {id} --exact`), reload PATH in your shell, check it runs, and name each install on its own line in the turn's final report. Tell me first when an installer needs an admin prompt or a restart.

## Paths and backslashes on Windows
- Write Windows paths with forward slashes in notes and commands: a backslash gets dropped or read as an escape.
- A backslash escape in a tool call can arrive decoded (a backslash, then `u002B`, arrived as a plain `+`). Build a literal backslash in a script with `chr(92)`, then check the stored text.
- Git Bash turns an argument that starts with `/` into a Windows path (`/subscriptions/abc` became `C:/Program Files/Git/subscriptions/abc`, `/x` became `X:/`): set `MSYS_NO_PATHCONV=1` for that command. Put only `cygpath -u` paths on `PATH`: a `C:` colon splits the entry, so a test's stand-in program is skipped and the real one runs.
- Git Bash has no time-zone data: `TZ={area}/{city} date` prints UTC labelled GMT, and plain `date` prints the clock time with a wrong zone label. Convert with `powershell.exe -NoProfile -Command`: `[TimeZoneInfo]::ConvertTimeBySystemTimeZoneId([DateTime]::Parse('2026-12-09T12:00:00Z').ToUniversalTime(), '{Windows time zone id}')`.

## Where things are
The first line of this file names the RS.AI folder; its `README.md` says what is where. Read on demand from there: `context/doc-templates.md` when you write a doc, and `docs/` for hooks, MCP servers, performance and updates.
