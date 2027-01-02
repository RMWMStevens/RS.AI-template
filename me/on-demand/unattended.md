# Unattended work

Read this before unattended work, or a choice of what is built first. The autopilot's loop reads the build priority line below: put your repo folder names in it, with commas between, and keep its wording. Each name needs a `Lokale map:` line in `projects/`.

- Keep the PC from sleeping only while on mains power, and never hold the screen on. After a sleep, recap what happened.
- Builds must not fail for lack of memory. When memory runs low, ask before you close a program of mine. Programs you may close without asking, overnight or after 30 idle minutes, the normal way and never by force: none.
- Default build priority, most important first: example, then any other repo; strictly in that order.

## Autopilot status
In the `/rs:autopilot` chat; this beats the command's wording.

- Keep status short (`commands/autopilot.md` → What I see). Name building, waiting or tested work only when it is slower than usual or needs my input, and name it once. Give usage as one short line per enabled account or tool, with the percent used and when it resets.
- Give the full status only when I ask: my to-dos, news since my last message, open questions, current work and interruptions, usage, and the next timed step. In a turn I start, answer my request first, then give one short line per news item.
- On a computer that must stay available, send a keep-warm message at least every 55 minutes, also when the chat is idle or only my answers are open.
- On a computer that must stay available, the autopilot chat checks temp space, memory and free disk space at each wake-up, clears files of finished work before they fill the disk, gets a repeating cause fixed, and brings only what needs my hands or a choice.
