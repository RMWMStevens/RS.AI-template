# Guards

The hooks in `hooks/` run from your user-level `~/.claude/settings.json`, so they guard every project on the PC. A blocked call says why. Fix the cause, and never route a write through Bash or PowerShell to get around a check.

**A guard is a safety net, not a sandbox.** It catches common mistakes. A determined command can get around it. Keep your backups and branch protection, and don't give a chat access you would not give it without guards.

## What is blocked

### Writes and edits (`check-write-edit.py write-edit`)

| Check | Blocks | To allow one case |
|---|---|---|
| `check-hardcoded-secrets.py` | a literal secret in code, JSON, YAML, Python or `.env`, including Python fallbacks and a name plus value in one object. A safe read passes only as the value itself; a literal beside it blocks | `secret-ok: <reason>` on the finding, its name or the line above either; in an Edit, put it in the submitted replacement |
| `check-pii-in-logs.py` | a C# or JS/TS log call that names personal data or logs a whole body, including multiline and `?.` calls, Serilog receivers and factory/context/child chains. Lookalikes such as `logoUrl` and `logon` pass | `// pii-log-ok: <reason>` on the first or final chain link, or directly above either; a middle-link marker does not cover later links |
| `check-comment-rules.py` | commented-out code, change history, issue or PR references, working-note references and formal words. Repeated-digit colours of three or six digits and keyword-led prose pass; a closed block comment ends at `*/`. A comment that was already there passes; a second copy of it does not. | reword the comment |
| `check-anonymous-endpoints.py` | `AuthorizationLevel.Anonymous` in C# code, not in a comment | `// anonymous-ok: <reason>` on the line or above; in an Edit, in the submitted replacement |
| `check-iconfiguration-usage.py` | raw `IConfiguration` in a Lib or App project: use `IOptions<T>` (binding options is allowed) | none |
| `check-test-logger-mock.py` | a mocked `ILogger` in C# test code, not in a comment: use `NullLogger<T>.Instance` | none |

### Shell commands (`check-write-edit.py shell`)

**Deletes (`check-deletes.py`).** A command may delete only inside the git repo of the chat's folder and that repo's other worktrees. It blocks:

- a delete anywhere else, and any delete when the chat's folder is in no git repo;
- a delete of a whole repo or worktree, or of `.git`;
- a delete when it cannot tell what goes, such as an unknown variable or a pipe into `rm`;
- commands that wipe a disk, a backup or the recycle bin.

One exception, on a computer that `addons/vm` set up for unattended work: a Claude chat that you open (not a stage chat, a headless review or Vibe) may delete in `/tmp` and `/dev/shm` when the whole command is one plain `rm` of full paths. It is still refused for the two folders themselves and the dedicated autopilot temp root, the folders of Claude Code, the system and features at work, a link or a mount, what a running program uses, and a copy of a real repo with unsaved work. Unreadable feature, process or Git state also refuses the delete. A real repository with uncommitted files or unpushed commits is never temp output.

Within that exception, and with its other limits, only the `/rs:autopilot` chat may delete more in the temp folder of a merged or dropped feature. A repository there counts as temp output when its Git folder is inside that folder too and none of its remotes points outside it, even if the repository is broken. A repository whose config may not be opened stays. One that Git cannot read may go too, unless its config includes another file or names a remote outside that folder. A readable repository with an outside remote gets the normal check for unsaved work.

A folder delete checks the repository before deciding that no work is lost. An unreadable repository whose `objects` folder holds files or cannot be listed blocks the delete, as does unreadable `git status`. An empty or broken `.git` with no objects can pass. PowerShell hashtable keys are read as keys, not as programs to run. Deletes behind launchers such as `env -S`, `fd -x`, `watch`, `su`, `taskset`, `strace` or `systemd-run` block because their paths cannot be read. A standalone `command -v name` or `command -V name` is only a lookup and passes.

It does not see a delete by a program (a script file in Python or Node, a test, a build). So let agents work alone only where losing files is acceptable (`README.md` → Unattended work).

**Unattended agents (`check-unattended.py`).** It blocks `claude -p`, `claude --bg`, `vibe -p` and either one with its approvals off, unless `python scripts/unattended.py` says that this computer may run one. The autopilot guard also refuses another assistant behind a launcher or started by a Python or Node script.

**Sign-in files (`check-secret-reads.py`).** It blocks reading a private SSH key, gh's `hosts.yml`, Claude Code's `.credentials.json` or Vibe's token files, and commands that print a token, such as `gh auth token` or `git credential fill`. It also runs on Read and Grep. `git push`, `gh`, `ssh` and `ssh-keygen` keep working. A search or packed copy of a folder that holds such a file is blocked too: name a narrower folder. So is a `file:` URL given to a web program such as `curl`: read a local file with `cat` or Read. Paths named through variables, command substitution, `xargs`, `parallel`, heredocs or here-strings get the same check; a path-only program such as `basename` or `realpath` may name one.

**Git, processes and the test phone (`check-destructive-git.py`)** blocks:

- `git branch -d` or `-D` and `git worktree remove` that would lose commits, and a forced worktree removal that would lose changed or untracked files. Deleting a whole folder that is or holds a clone or worktree gets the same checks. It also blocks a git delete whose target it cannot read: write one command per branch or worktree, with the name written out. It logs removals to `~/.claude/logs/git-removals.log`. Recover with `git branch <name> <sha>`.
- Stopping programs by name (`taskkill /IM`, `pkill`, `killall`, `Stop-Process -Name` and the like), because that also stops other chats' programs. Stop your own by its PID.
- `autopilot.py wait`, unless it runs on its own in the background.
- `adb install`, `adb uninstall` and `adb shell am broadcast` while another chat holds the test phone lock (`scripts/phone_lock.py status`). Taking the lock also locks each connected device, so another computer cannot take the same phone. Another computer's device lock holds for three hours after its last `take`.

### Subagents

`check-fork-size.py` blocks a fork when the chat holds more than 100K tokens. A fork copies the whole chat, so use a fresh subagent with a written brief.

### Autopilot chats

The background chats that `/rs:autopilot` starts have a guard of their own, `scripts/autopilot/hooks/guard.py`. It blocks what a stage chat may not do, such as merging a PR, commenting on one, pushing to `main`, forcing a push or starting another Claude or Vibe. A shell, write or edit call of such a chat reaches `guard.py` through `check-write-edit.py`, in the same process as the other checks (`RS_CHAT_STAGE` in the chat's environment names the stage). When that variable is set without what the guard needs, the call is blocked. See `docs/autopilot.md`. A build or change that needs a live Vibe proof runs it with `autopilot.py vibe-check`; see `docs/autopilot.md` → Vibe checks.

## Hooks that are not guards

- `me-sync.py` commits and pushes `me/` and `projects/`. First it moves the lines about your own projects from `~/.rs-ai/inbox.md` to `projects/claude-improvement/inbox/`. It holds back a file that looks like it holds a secret, or a term from `~/.rs-ai/private-terms.txt`. A new PNG over 50,000 bytes also stays back unless `origin/main` already has its path or bytes; save a new image as WebP. It does nothing while `settings/me-sync.off` exists, which is how the template ships.
- `fresh-code.py` runs at a chat's first message and then every 10 minutes at a message, in Claude Code and Vibe. It fetches every git clone in the folder that holds the template, and the chat's own repo, and fast-forwards a checkout that is on its default branch with no changed files and no commits of its own. It leaves the template itself to `me-sync.py`, so `settings/me-sync.off` stops that too. With your account in `settings/github-owner.txt`, it starts `setup.py --trust-clones` in the background when a clone next to the template lacks trust. That trusts your own clones (not forks) for Claude Code and Vibe, so their hooks, allow rules and MCP servers run without asking.
- `sync-rules.py`, `compaction.py`, `time-context.sh` and `bell.sh` copy the rules (a `*-windows.md` file only on Windows), prepare compaction, add the local time and ring the bell. For another time zone, set `CLAUDE_TIMESTAMPS_TZ` in the `env` part of `settings.json`, in POSIX form.
- `hooks/python-check.sh` is a Claude Code-only Bash hook for startup and resume. It is not a Vibe hook or a guard. Healthy Python is silent. A failed probe, malformed output or a probe still running after 10 seconds produces a warning with the interpreter path and the setup remedy. The hook stops waiting at that limit, so a hung child cannot hold it open. It does not replace the fail-closed write, edit, shell and read guards.
- `allow-shell-commands.py` is off unless you run `python setup.py --auto-approve`. It answers every shell permission prompt with "allow". Deny rules and the checks above still apply. Think before you turn it on.

## What this computer takes from the template's remote

A computer runs what it pulls from `main`. So `me-sync.py`, the autopilot, `addons/vm/update_pc.py` and the Windows test task (the last two only when you use that add-on) first run `scripts/main_check.py` on the template's folder. New commits on `origin/main` pass only when each is a PR merged by the account in `settings/github-owner.txt`, or that account's push that changes only `me/` and `projects/` (not a `.claude/` folder). Anything else takes nothing and says why, also when GitHub gives no answer or no account is set. So when `origin` is someone else's GitHub repo, nothing is taken by itself. An `origin` that is a folder on this computer passes. To accept commits, read them and run `git pull` by hand.

It does not stop someone who holds your sign-in and merges a PR.

## Adjust or switch off

- **One case:** use the comment in the table, with a real reason.
- **What a check blocks:** edit its script in `hooks/`, then run the tests.
- **One write check:** remove its name from `GROUPS` in `hooks/check-write-edit.py`.
- **A whole hook:** remove its entry from `settings/settings.template.json`, then run `python setup.py`. A change made only in `~/.claude/settings.json` is undone by the next setup run. Don't delete or rename the script while your settings still name it: a missing script can block every call or message.

## Vibe

`python setup.py --vibe` writes `~/.vibe/hooks.toml` with two hooks:

- a `pre_tool` hook that runs `vibe/pre-tool.py`, which applies the same write, edit, shell and sign-in file checks to Mistral Vibe;
- a `pre_agent` hook that runs `hooks/fresh-code.py` at each message.

The Vibe guard reads the working folder of each call when it judges a script, delete or push. It blocks a push that can reach `main`, including wildcard and mirror routes, an ambiguous move, a write to settings or upstream configuration, and a form it cannot read. Pushes to other branches and `--tags` remain allowed unless the push mirrors. A builder also gets restrictions on writes, pushes and `gh`. Shell calls that override `env` or `shell` are refused. On Windows without Git Bash, the guard reads a call as both Bash and PowerShell so neither reading hides a blocked form.

The fork check and the other hooks are for Claude Code only. Without this file, Vibe has no check at all. A `hooks.toml` of your own is never overwritten. To switch both hooks off, delete the generated file.

## When a guard cannot run

The write, edit, shell and read checks block when they fail. So a crash, or a PC without Python on the PATH, blocks every write, shell and read call. Run `setup.ps1` first: it installs Python and Git.

## Permissions

The settings template also denies a forced `git push`. A `Bash(...)` permission rule does not cover the PowerShell tool: give each one a `PowerShell(...)` twin, and use `Bash|PowerShell` as a hook matcher.

## Tests

Run from the RS.AI folder:

```
python hooks/tests/run_parallel.py
python hooks/tests/run_pii_fixtures.py
python hooks/tests/run_secrets_fixtures.py
```

`run_parallel.py` runs several test processes at once. Each gets its own temp folder, which is removed when it ends. While less than 1 GiB is free there, fewer run at the same time.

After a change to how a guard starts, also run `python hooks/tests/run_claude_guards.py` (live runs, needs a Claude login). Besides each guard alone, it checks that a handler which two settings files define runs once and still blocks, and what a `PostToolBatch` hook sees. For the Vibe guard, run `python hooks/tests/run_vibe_guards.py` (live, needs a Mistral sign-in and `python setup.py --vibe` first). The live checks must show that Vibe:

- reads a file;
- refuses a write that the run did not permit;
- allows a permitted write inside the designated run folder;
- denies a write outside that folder;
- refuses a planted override of the guard hook.

A Vibe probe passes only when the file effect happened and the denial output is present. Missing output, or no execution through the programmatic tool, is a WARN. Folders for failed and WARN probes stay in place for inspection.

The tests give the guards commands as text. Never run one of those commands in a shell, also not to see what it does.
