# Hook that adds the current local time to Claude's context.
#
# Usage: . time-context.sh [event]   (the event defaults to PostToolUse; hook input JSON on stdin)
#
# CLAUDE_TIMESTAMPS_TZ sets the time zone; unset or empty means the system's own. Give it in POSIX
# form, such as EST5EDT,M3.2.0,M11.1.0: Git Bash on Windows may not know a name like America/New_York
# and then shows UTC without a warning.
#
# This runs after every tool call: use bash builtins only, with no external program and no subshell.

event=${1:-PostToolUse}

# Read all of stdin, in large blocks because tool output can be big.
input=
while LC_ALL=C read -r -N 65536 block || [[ $block ]]; do
    # Only a sent message is looked at later.
    [[ $event == UserPromptSubmit ]] && input+=$block
done

label='Current local time'
title=
if [[ $event == UserPromptSubmit ]]; then
    label='Message sent at local time'
    # A quote inside a JSON string is escaped, so this only matches the start of the prompt itself.
    if [[ $input == *'"prompt":"/rs:autopilot'* || $input == *'"prompt": "/rs:autopilot'* ]]; then
        title=',"sessionTitle":"RS Autopilot"'
    fi
fi

# printf only sees TZ when it is exported.
[[ $CLAUDE_TIMESTAMPS_TZ ]] && export TZ="$CLAUDE_TIMESTAMPS_TZ"
printf -v now '%(%H:%M:%S %Z)T' -1

printf '{"hookSpecificOutput":{"hookEventName":"%s","additionalContext":"%s %s"%s}}\n' \
    "$event" "$label" "$now" "$title"
