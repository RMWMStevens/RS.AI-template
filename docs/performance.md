# Performance

Why the setup is built to be fast, and what could still get faster.

This page holds no timings: they differ per PC, so measure on yours.

## Priorities

Reliability comes first, then function, then speed. A speed-up must never weaken a guard. A speed idea is always worth raising, also one that was put off before.

## Hooks

Hooks run on every file edit and shell command, so their start time counts. Measure it with `python hooks/tests/time_hooks.py`. Add a number to set how often each one runs, for example `python hooks/tests/time_hooks.py 10`. The script starts each hook as a fresh process with sample input on stdin, as Claude Code does.

### One process per hook group

- `check-write-edit.py` runs the six Write/Edit checks in one Python interpreter, which is much faster than six processes.
- It reuses compiled bytecode from `hooks/__pycache__`, which Python refreshes when a source file changes. So the checks are not compiled on each call.
- An autopilot stage chat's shell and write calls run the autopilot's guard in that same process, ahead of the checks. The chat's settings hold the same hook handler as yours, and Claude Code runs a handler that two settings files define only once (docs: hooks). The guard is a second process only for `AskUserQuestion` and `NotebookEdit`.

### Less work per call

- The time hook and the context size check run once per batch of tool calls (`PostToolBatch`), so calls made side by side start them once.
- Heavy standard modules (`traceback`, `tempfile`, `subprocess`, `shlex`, `datetime`) are imported only by the checks that need them.
- The shell checks do their costly reading only when the command holds a word that calls for it, such as a delete, a git branch or worktree removal, a kill, `claude`, `vibe` or a path near a sign-in file. Most commands pass at once.
- Matchers are narrow. Glob starts no Python guard. Read and Grep start one small one, the sign-in file check. The write checks run only for `Write|Edit`, and the shell checks only for `Bash|PowerShell`.

### No shell in between

- Python hooks run as `python -I` (isolated mode, which starts clean).
- In the settings they use the exec form (`command` = `python`, plus `args`), so no Git Bash sits between Claude Code and Python. That is a large part of a guard's time.

### The Bash hooks

The time, bell and Python-check hooks are Bash scripts.

- In Git Bash the hook command sources the time script (`. script`) into the bash it already started; `sh` on Linux first hands over to bash with `exec`. The script uses only bash builtins. So the cost is mostly bash starting. Running it as `bash script` with `cat` and `date` would start extra processes.
- `bell.sh` runs the same way.
- `python-check.sh` starts the same way too. It runs at startup and resume, and waits at most 10 seconds for `python --version`.
- Do not mark the time hook `async: true`. Context from an async hook does not reach the model in the same turn.

## Chat start

- `sync-rules.py` runs once and writes only the files that changed. With nothing to copy it only compares, and starts the sync of `me/` and `projects/`.
- That sync runs as a detached process, so the chat never waits for git, and a `claude -p` run can end before the push is done.
- An `async: true` hook does not work for this: `claude -p` killed it at the end of the run, before the push.
- While it looks for project links, the hook skips dated work note folders (`{yyyyMMdd}-{slug}/`) and folders named `work`. So a growing `projects/` does not slow chat start much.
- Generating Vibe's `AGENTS.md` costs next to nothing, so it is not cached.

## Messages

`fresh-code.py` runs at each message. It sits there and not at chat start, so a long chat also sees new code.

- With no check due it only reads its state file.
- With a check due it fetches the repos side by side and waits at most 5 s. A slower fetch keeps running, and the next check uses it.
- Trusting a new clone asks GitHub, so it runs in the background and no message waits for it.

## Autopilot

`docs/autopilot.md`, under "When the loop looks", has the details.

- `autopilot.py` only loads `autopilot_body.py`, so Python keeps that big file's compiled form instead of compiling it at each start. That saves time and memory in the loop and the waiter.
- A chat that ends, a Vibe or review run that finishes and a command that creates work all wake the loop at once, without waiting for the 60-second tick.
- When there is room for several items, they start 2 seconds apart, not one per minute.
- State is split over three files, and each is written only when its text changed (`docs/autopilot.md`, "Files"). This keeps SSD writes down.
- The waiter polls every 2 seconds and takes the lock only if a file changed. A published PR is first read about a minute after its chat ends.
- There is at most one `git fetch` per repo per 60 seconds. The checks before a start and the conflict check share it.
- Stage chats start without six tools that none of them used, so their first call is smaller.
- Rarely needed steps of the `/rs:autopilot` command live in `scripts/autopilot/chat/`, so they are not part of every call. `wait` and `status` say which file to read.

## Context size

Every model call pays for what the chat started with, so a smaller start is a gain. Measure it as the input plus cache tokens of the first call of `claude -p --model sonnet --output-format json`.

- **Load rules late.** A rule with a `paths:` frontmatter loads only when a matching file is touched, and a file named `*-windows.md` in `rules/` or `me/` only on Windows. Text needed only at certain moments sits in a file that is read at that moment (such as `context/merging.md`, `context/plan.md` and `me/on-demand/`), with one always-loaded line that names the moment. This is the largest single way to shrink what a new chat carries.
- **Switch off what is unused.** The settings template turns off the PowerShell tool (`CLAUDE_CODE_USE_POWERSHELL_TOOL` = `0`) and unused built-in skills (`skillOverrides`). PowerShell still works from Git Bash as `powershell.exe -Command ...`.
- `workflow-authoring` is off because its `Workflow` tool is denied. `claude-api` is `user-invocable-only`: automatic invocation is hidden, while `/claude-api` remains available.
- **claude.ai connectors.** The template denies Miro, Meetings and Claude Data by URL under `deniedMcpServers` (see Claude Code's MCP docs on disabling claude.ai connectors). Where they are connected, their tool names and server text add to each chat start. Claude Code warns at start that they are "blocked by enterprise policy". That warning comes from this setting. To use one of them, delete its line from the settings template and from `settings.json`.
- **Synced claude.ai skills** are off (`syncClaudeAiSkills: false`), so their names and descriptions are not in each chat.
- **Autopilot stage rules** are injected once per chat start, resume and compaction, not with every prompt.

Two habits help too:

- Read files with the Read tool, not with a shell command. It starts no shell and only one small check.
- Use subagents only for broad or parallel work. Small lookups are quicker in the main chat.

## Compaction

Compaction is Claude Code summarizing a long chat to free context.

- From Claude Code v2.1.334, a 1M-context model compacts near 367K tokens by default (window 400K; docs: model-config). That can happen in the middle of work.
- The settings template sets `autoCompactWindow` to `283000` for the Sonnet models, so those compact near 250K. Opus keeps the default, because it does the designs, reviews and long chats, where a summary loses more. The docs give no formula. The gap of 33K below the window is inferred from their two examples (400K compacts near 367K, 1M near 967K).
- Idle compaction stays on, at Claude Code's default threshold of 200K (`idleCompaction`; `CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS`, default 200000). A long chat then compacts while you are away, shortly before its prompt cache expires, and not in the middle of a task.
- A bigger chat costs more per message. That is why research goes to subagents.
- A compaction in the middle of a task keeps only a summary. So `hooks/compaction.py` turns it into a planned handover: a warning at 300K (215K in a Sonnet chat) to write the work note's `## Progress`, instructions for the summary, and a new read of the note afterwards (`docs/guards.md`). Its size check runs after each batch of tool calls.

## Chat size

The status line (`scripts/statusline.py`) shows the prompt size, such as `256K context`, and gives no advice. The colour is the only signal, and you decide.

| When | What it shows, for example | Meaning |
|---|---|---|
| Below 300K, or below 215K in a Sonnet chat | `256K context`, no colour | Nothing of note. |
| From 300K, or from 215K in a Sonnet chat | `320K context` in yellow | A handoff plus take-over can pay for itself when much work is left. |
| From 350K, or from 235K in a Sonnet chat | `360K context` in red | The chat is close to compaction. |
| Prompt cache expired, from 150K | `180K context, no cache` in red | Move the remaining work to a new chat. |
| Prompt cache expired, below 150K | `120K context, no cache`, no colour | The cache is cold, but the chat is small. |

The status line learns about expiry from the `prompt_cache` field of its input, and Claude Code runs the script again at that moment. The 150K threshold assumes the 1-hour cache that a subscription has within plan usage. With a 5-minute cache (API key, usage credits, or over plan usage), a cache write is cheaper and the cache goes cold after any short pause, so the line has no colour then.

### Why those sizes

- **Switching in the middle of a task** costs the new chat's start and the reading it does to take over. Each later call then saves the cache reads of the smaller chat. So it pays off only with many calls still to come.
- **Switching between tasks** needs no take-over, so a new chat pays off much sooner. The status line gives no colour for that switch: it cannot tell whether a task is done, so you decide when to switch.
- **A chat idle for over an hour** has lost its 1-hour cache, so the next message writes all of it again. Between about 150K and 200K, take it over with `/rs:takeover` in a new chat instead of messaging it. Above 200K, idle compaction has already shrunk it.

### Forks

A fork is a subagent that copies the whole chat, so it is cheap only while the chat is small. `me/personality.md` uses forks below about 100K tokens, and `hooks/check-fork-size.py` blocks them above 100K.

## Scripts

The rule is in `rules/scripts.md`.

- Python stays in one process. For many HTTP calls it uses a thread pool with one `http.client.HTTPSConnection` per thread. A dropped connection is retried once, for reads only. No `multiprocessing`.
- When Python would spend over a minute parsing or hashing, the work moves to a C# file-based app (one `.cs` file that runs directly) on .NET 10: `DOTNET_GCConserveMemory=9 dotnet run -c Release job.cs`. It takes at most 8 items at once, sets `#:property PublishAot=false`, uses the base class library only and uses no NativeAOT.

The reasons, for a job that downloads, parses and hashes many small files:

- Reusing one HTTPS connection per thread cuts Python's time a lot, compared with a new connection per file.
- A Python process pool is faster than threads, but uses far more CPU and memory.
- The C# app with 8 items in parallel finishes much faster than a Python variant, with less CPU.
- Beyond 8 items, memory grows faster than speed.
- `DOTNET_GCConserveMemory=9` cuts peak memory at equal speed.
- C# starts slower than Python, though still well under a second. So short scripts stay in Python.

## AMD Software and Python

AMD Software (Adrenalin, the driver app of an AMD graphics card) can track `python.exe` as an app. Starts of Python can then stall for about a second, and the guards start Python at each tool call.

- `python scripts/amd_python.py` says whether AMD Software tracks Python. `apply` stops it and `undo` takes that out again. Run `apply` in a normal terminal: Windows asks for administrator rights, AMD Software (`RadeonSoftware.exe`) stops for a moment and starts again. What it changes, and where the copies go, is at the top of the script. AMD does not document these files, so the script stops without a change when their form is new.
- An update of AMD Software turns the tracking on again. `setup.py` and an add-on that updates this setup from a terminal profile then say so in one line with the command. Nothing repairs it by itself: a scheduled task with administrator rights that runs a script from a user folder is a way in for any other program of that user.

## Ideas for later

- **A smaller waiter:** a small program of its own for `autopilot.py wait` would use less memory, at the price of a second copy of the code that reads the state.
- **MCP servers:** start them only through the lazy wrapper in `mcp/`. It pays off from the first server.
- **Token caching:** if an MCP server or script runs `az account get-access-token` for every request, cache the token until shortly before it expires. Later calls then skip starting `az`.
- **Parallel setup checks:** if `setup.py` gains slow checks (tests, `claude --version`), run 4 at once, so the total is about the time of the slowest one.
- **Offline tests:** replace live service calls with fakes and shorten poll intervals in tests.
- **Many open chats:** each CLI chat holds several hundred MB. Windows memory compression (SysMain running, `Enable-MMAgent -MemoryCompression`) keeps the PC responsive under pressure, though the in-use figure does not drop.
- **Search-only subagents:** try a lower effort level, if their time starts to dominate. This is untried.
