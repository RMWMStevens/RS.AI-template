#!/usr/bin/env bash
# Rings the terminal bell through the hook output field `terminalSequence`
# (Claude Code 2.1.141+, interactive sessions only), so the terminal's taskbar
# button flashes the moment the chat's last reply ends (nothing runs in the
# background) or Claude asks something. Wired in
# settings.json on Stop, Notification and PreToolUse (AskUserQuestion).
# The built-in bell (preferredNotifChannel terminal_bell) waits about 60 s
# without typing, so it rings after the reply was read; the template turns it off.
# On Stop it stays quiet while `background_tasks` lists any task (a shell,
# subagent, monitor, workflow, teammate, ...): Claude Code wakes the chat when
# such work ends, and the Stop with an empty list rings. A task that runs on,
# such as a dev server, a monitor or a re-armed waiter, keeps it quiet until it
# ends; a question through AskUserQuestion and a permission prompt still ring.
# A scheduled wake-up (`session_crons`) does not keep it quiet. Claude Code
# sends the input as compact JSON, with no space after the colon.
# It starts like time-context.sh: the settings' command sources it in Git Bash
# on Windows and hands over to bash with `exec` under `sh` on Linux. It uses
# only bash builtins (read, printf), so the start adds no process; on Linux it
# loads bash after `sh`.
read -r -N 200000000 input || :
# Each task is an object, so a list with work in it starts as `[{`.
[[ $input == *'"hook_event_name":"Stop"'* && $input == *'"background_tasks":[{'* ]] && exit 0
printf '%s\n' '{"terminalSequence":"\u0007"}'
exit 0
