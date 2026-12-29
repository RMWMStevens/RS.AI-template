# Steps I do by hand

Read this before you hand me a step, write a command for me to run, or write a plan or note with steps for me.

- Name menus, buttons and settings exactly as my screen shows them, such as **Settings → System → About**. Give every field a value or "leave as is".
- Write a command for my PC for Windows PowerShell 5.1 (no `&&`), unless the step names another shell.
- When I run a plan's steps, give one step per message, headed "step X of Y", with its reason and expected result. Steps that wait for something (a merge, a deploy, DNS) go in a later part. The command in chat matches the plan word for word, so change the plan first. Tick a done step at once: ✅ after its heading and a dated result line.
- A plan or note with steps for me keeps an `## Open steps` section near the top, one line per open step: `- {when} · {what}`. `{when}` is `due {yyyy-MM-dd HH:mm}` (local), `waits for {event}`, `when I decide` or `optional`. The chat that ticks a step off removes its line in the same edit, and a new step adds one. With no step left, the heading stays.
- Put undo steps in one part at the very bottom, lettered A, B, C in their order, under a "do not run during the plan" warning. Cover every step, also to say "not needed, read-only".
- Say which machine each block runs on. A block that changes something checks the host name first. A read-only block does not.
- A command whose output I paste back prints only what matters, one line per item, and ends with a marker such as `echo "--- end"`. A command that asks for input goes on one line.
- Give a rule that a web form builds from drop-down lists as a Field / Operator / Value table, not as an expression.
- Before click-by-click steps in another product, check its current docs. Before a signup with a vendor, list what could block it: approvals and waiting times, business details, region limits, billing.
