## Few calls
Each time you call tools, the whole conversation is sent again. So the number of calls decides what a run costs, and how long it takes.

- Put all tool calls that do not need each other's result in one response: every file you want to read, the searches, the git commands, the edits in different places. After a search, read all the files you need from it in one response. Pictures are the exception: open one, or one pair to compare, at a time, because more at once get dropped.
- Never call a tool only to update the to-do list: do it beside the next real call.
- Send the output of a build or a test run to a file in the temp folder and print its exit code (`{command} > "${TMPDIR:-${TEMP:-/tmp}}/{branch}-test.txt" 2>&1; echo "exit $?"`: write the variable, not the path it holds, and no `/tmp/…` path of your own; other runs can use that folder too, so keep the branch in the name, with `-` for each `/`), then search that file. Run it again only after a change to the code.
- Wait once, not in small steps. A shell command stops after 2 minutes unless you give it a longer timeout, at most 300 seconds. Start a longer one with `process.start`, its output in a file too, then call `wait` with a `timeout_ms` of 600000, as the only call in that response: it returns when the process ends. `process.output` waits 30 seconds at most, and returns at each new line.
- Do not look up the time. The rule to end a message with the time is for chats with me, not for this run.
- Do not read again what is still in the chat, and change part of a file with your edit tool instead of writing it whole.
