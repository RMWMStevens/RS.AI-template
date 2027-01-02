# Writing a plan

Read this before you write a plan (`rules/way-of-working.md` → 2 says when you stop for a go).

A plan holds:
- what you understood;
- the files to change;
- the approach, numbered;
- integration points: what is called, what can fail, and how you handle it;
- risks and `⚠️ UNCERTAIN` points. A fix that restarts production goes at the top of the risks, after an option without a restart (in code, or done before the deploy), because a restart can drop requests in flight;
- how you verify each requirement;
- for a changed screen: the mockup picture you compare it with, and how you make the picture of the built screen (`scripts/autopilot/rules/screens.md`);
- what is out of scope, and each step I must do by hand.

A note with a `## Code found` part is your starting point: send `Explore` agents only for what it misses, or for what changed on `main` after the sha it names.

Read the code first, through one to three fresh `Explore` subagents in parallel (Vibe: the `explore` agent of the `task` tool). Use fresh ones, not forks, also under 100K tokens: the plan needs their answers, not a copy of the chat. Give each a written brief with the requirements, the repo path and one question (which files change, who calls them, what code already solves this). They answer with `file:line`, not file contents. Read yourself only the files the plan changes. This keeps the plan chat small, so each turn costs less and it does not compact halfway.

When a simpler route isn't clearly wrong, say that you weighed it and why you did or didn't take it. Have an opinion: list options only for a real trade-off.
