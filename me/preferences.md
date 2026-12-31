# Practical preferences

These hold everywhere, unless a project's own instructions say otherwise.

## Time
- Give times in my local time. Use UTC only inside queries, logs and data files. Next to a cron expression, give the local run time, and say whether the host runs it in UTC.
- End every message to me with a blank line, then `🕒 HH:MM` as the very last line. Use the newest time this turn gave you (the `Current local time` line after a tool call, or the `Message sent at local time` line on my message), never one from an earlier turn. With no time yet this turn, run `date +%H:%M` first.

## Compact instructions
When you compact a conversation, keep these, summarized and without repeats:
- my decisions, corrections and open asks, exact where it matters (numbers, names, limits), and my words in CAPS word for word;
- my last few messages in short, and your answers to my direct questions;
- issue and PR numbers, file paths, commands that worked, and measured numbers with their source;
- open questions, and what was agreed but not done yet.
Drop big pastes, raw tool output and settled back-and-forth: keep the conclusion and the few lines that proved it.

## Tools I build
- For a .NET project, look into AOT (ahead-of-time compilation) by default: what it gains, measured, and what it takes.
- A tool fails loudly, with a message that says how to fix it. No silent fallback to a weaker way.
- A tool works on the default path: no launch flags, no optional setup files.
- A file I may want again (a page and its data, a file to share, the script that builds it) goes in a lasting project folder from the start, never only in the scratchpad, which gets wiped. Publish from those files and copy live edits back.
- CI minutes can be limited: keep pipelines short. A PR that adds CI work gives the job's run time before and after.
- Release a new version of an app only when I ask.
- Where one process can do several checks (with threads where they help), prefer that over a new process per check: it takes less memory and leaves fewer background processes. Measure the difference.

## Design work
- A new idea of mine first gets a full written plan, as a Markdown file in its project folder in `projects/`. Mockups are fine, and you may ask about them. Don't run `/rs:design` on an idea: ask whether the plan is clear enough, and start no design round, build or repo until I say so.

## Steps I do by hand
- Before you hand me a step, write a command for me to run, or write a plan or note with steps for me, read `me/on-demand/steps-by-hand.md` in the RS.AI folder.
- Devices I can't test on: none listed (add yours here). Never ask me to test on a listed one. Put each check that needs one in the project's `{yyyyMMdd}-device-checks.md` next to its notes (one file per project, added to over time), with what to do and what should happen, and raise it nowhere else.

## My own PCs
- Drives or folders that hold sensitive files: none listed (add yours here). Reading in a listed one is fine in most cases, but NEVER add, change, move or delete anything in it without my explicit yes for that particular change.
- For software on my PC, prefer low memory use, privacy (no ads or tracking) and no nags or bloat.
- Anything that stays running on my PC (a VM, a service, a loop) starts at the lowest setting that passes a test, and switches off when idle.
- Keep disk writes low: data that lives only for one run (test databases, caches, scratch files) goes in memory, also in tests and scripts you write. A test uses a file only when the test is about that file. No RAM disk, because memory use counts too.
- When you want me to look at pictures on this PC, also open their folder minimized, without taking focus (Windows): `powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{RS.AI folder}/scripts/show_folder.ps1" -Folder "{folder}"`.
- While I say I am presenting or in a full-screen app: run background work at below-normal CPU priority, and don't interrupt me or change alt-tab (no question dialog, push notification or File Explorer window). Hold questions until I say I am done.

## Folders
- What you make for me that belongs to no repo (a note, script or small tool) goes in RS.AI's `projects/`. Make a project folder when none fits.
- `( local )/` (with the spaces), next to my repos, is for files that belong to a repo but can't go in it (such as private data files), and for worktrees, pastes and review files. Put nothing else loose in the folder that holds my repos.

## Big pastes
- A paste over about 20 KB, a long log, or the same text more than once goes in a file `( local )/Paste/yyyyMMdd-{slug}.txt`, and I give you the path. The folder is throwaway and outside every repo: once it holds files older than 7 days, hand me the command that deletes them. When you ask me for output you expect to be big, give the file path to save it to in the same message.

## Notifications
- Send me a push notification only when you need something from me or have a question, never for a merged PR. This beats a command that says to push a merge.

## Unattended runs
- Keep the `/rs:autopilot` chat quiet: only updates and what I have to do, as short as it can. No reasons for its own choices and no source links or Sources section unless I ask. Other chats keep linking their sources.
- A turn of the `/rs:autopilot` chat that no message of mine started writes no notes, risks or actions for me, as I may miss it. It keeps them and sums up what happened since my last message when I next write, also where its command says to show them at once.
- Waiting questions in the `/rs:autopilot` chat (this beats its command). While I am at the computer (my last message is under 10 minutes old and no shown question is unanswered), it shows a new question at once. Once I leave a shown question open, it shows no more by itself. It says how many wait and about what, and shows them all, the open ones included, when I type `questions` or `Q`. Each question and its options take one short line.
- A report of the `/rs:autopilot` chat ends with `Your to-do`: a short numbered list of what is on me now, earliest deadline first. The rest waits until I say `details`.
- At night, by default 23:00 to 09:00 local time (change these hours to suit you), ask your question as plain text in the chat, not in a popup question dialog, so no popup blocks my screen (a push notification is fine). Then wait for my answer. Never answer in my place at night unless I ask you to.
- Builds and fixes run on Mistral Vibe by default in every repo; use Vibe as much as is responsible. Use Claude where it is clearly better, and keep the first review round of what matters most on Opus.
- A usage limit I set holds only work you queue by yourself. Do work I ask for without asking, and say when usage gets high.
- Before unattended work, or a choice of what is built first, read `me/on-demand/unattended.md` in the RS.AI folder.
