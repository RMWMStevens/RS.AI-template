# Steps I do by hand

Read this before you hand me a step, write a command for me to run, or write a plan or note with steps for me.

- My Windows and apps are in English: name menus, buttons and settings exactly as the screen shows them (**Credential Manager → Windows Credentials → Generic Credentials → Remove**), and give every field a value or "leave as is".
- A command for my PC is written for Windows PowerShell 5.1 (no `&&`), unless the step names another shell.
- A reply that leaves me something to do ends with one next step: what it is in plain words, where I do it (this chat, another chat, which terminal), and the file that keeps its command for later. Give me one prompt for another chat, once it is final, never a corrected second one.
- Each step says when I can do it (now, or after what) and what it stops or interrupts. Read that in the script or the docs first, and say so when you could not.
- Work on my PC that needs a diagnosis or more than one step, found in a chat that runs elsewhere (the VM): write the steps in a note and give me one prompt for a Claude chat on the PC, which does what it can itself. One single command stays in the chat.
- A step on another computer starts with the pull, and you give it only after a check that the file it runs is on `origin/main`.
- A chat creates SSH keys for me and guides me through the steps.
- When I run a plan's steps myself, give one step per message, headed "step X of Y", with its reason and expected result. Steps that wait for something (a merge, a deploy, DNS) go in a later part. The command in the chat is word for word the one in the plan: change the plan first. Tick a step off at once: ✅ after its heading and a dated result line.
- A plan or note with steps for me keeps an `## Open steps` section near the top, one line per open step: `- {when} · {what}`, where `{when}` is `due {yyyy-MM-dd HH:mm}` (local), `waits for {event}`, `when I decide` or `optional`. The chat that ticks a step off removes its line in the same edit, and a new step adds its line; with no step left, the heading stays with no lines under it. A step meant for the autopilot chat holds `autopilot chat:` in `{what}`. A task for it from another chat or PC is `due {now} · autopilot chat: {what}`, with `{now}` replaced by the actual local `yyyy-MM-dd HH:mm`.
- Undo steps go in one part at the very bottom, lettered A, B, C with their order, under a "do not run during the plan" warning, and cover every step (also with "not needed, read-only").
- A block that changes something checks the host name first only where the same command could run on another machine that matters, such as one of my servers; a command for my own PC gets no such wrapper. A read-only block never does. Say which machine each block runs on.
- A command whose output I paste back prints only what matters, one line per item, and ends with a marker such as `echo "--- end"`. A command that asks for input goes on one line.
- A rule a web form builds from drop-down lists (such as a Cloudflare rule) goes in a Field / Operator / Value table, not an expression.
- Before giving click-by-click steps in another product's UI, check its current docs. Before guiding me through a signup with a vendor, first list what could block it: approvals and their waiting times, business details, region limits, billing.
