# Guards

The hooks in `hooks/` run from your user-level `~/.claude/settings.json`, so they guard every project on the PC. A blocked call says why. Fix the cause, and never route a write through Bash or PowerShell to get around a check.

**A guard is a safety net, not a sandbox.** It catches common mistakes. A determined command can get around it. Keep your backups and branch protection, and don't give a chat access you would not give it without guards.

## What is blocked

### Writes and edits (`check-write-edit.py write-edit`)

| Check | Blocks | To allow one case |
|---|---|---|
| `check-hardcoded-secrets.py` | a literal secret (API key, password, token, connection string, private key) in a file git would commit | `secret-ok: <reason>` on the line or the line above |
| `check-pii-in-logs.py` | a C# or JS/TS log call that names personal data (such as email, phone or name) or logs a whole request or response body | `// pii-log-ok: <reason>`, for a safe body log or a bare `address` or `phone` |
| `check-comment-rules.py` | commented-out code, change history, references to issues, PRs or working notes, and some formal words in code comments (a comment that was already there passes, a second copy of it does not) | reword the comment |
| `check-anonymous-endpoints.py` | `AuthorizationLevel.Anonymous` in C# | `// anonymous-ok: <reason>` on the line or the line above |
| `check-iconfiguration-usage.py` | raw `IConfiguration` in a Lib or App project: use `IOptions<T>` (binding options is allowed) | none |
| `check-test-logger-mock.py` | a mocked `ILogger` in C# tests: use `NullLogger<T>.Instance` | none |

### Shell commands (`check-write-edit.py shell`)

**Deletes (`check-deletes.py`).** A command may delete only inside the git repo of the chat's folder and that repo's other worktrees. It blocks:

- a delete anywhere else, and any delete when the chat's folder is in no git repo;
- a delete of a whole repo or worktree, or of `.git`;
- a delete when it cannot tell what goes, such as an unknown variable or a pipe into `rm`;
- commands that wipe a disk, a backup or the recycle bin.

It does not see a delete by a program (a script file in Python or Node, a test, a build). So let agents work alone only where losing files is acceptable (`README.md` → Unattended work).

**Unattended agents (`check-unattended.py`).** It blocks `claude -p`, `claude --bg`, `vibe -p` and either one with its approvals off, unless `python scripts/unattended.py` says that this computer may run one.

**Sign-in files (`check-secret-reads.py`).** It blocks reading a private SSH key, gh's `hosts.yml`, Claude Code's `.credentials.json` or Vibe's token files, and commands that print a token, such as `gh auth token` or `git credential fill`. It also runs on Read and Grep. `git push`, `gh`, `ssh` and `ssh-keygen` keep working. A search or packed copy of a folder that holds such a file is blocked too: name a narrower folder. So is a `file:` URL given to a web program such as `curl`: read a local file with `cat` or Read.

**Git, processes and the test phone (`check-destructive-git.py`)** blocks:

- `git branch -d` or `-D` and `git worktree remove` that would lose commits, and a forced worktree removal that would lose changed or untracked files. Deleting a whole folder that is or holds a clone or worktree gets the same checks. It also blocks a git delete whose target it cannot read: write one command per branch or worktree, with the name written out. It logs removals to `~/.claude/logs/git-removals.log`. Recover with `git branch <name> <sha>`.
- Stopping programs by name (`taskkill /IM`, `pkill`, `killall`, `Stop-Process -Name` and the like), because that also stops other chats' programs. Stop your own by its PID.
- `autopilot.py wait`, unless it runs on its own in the background.
- `adb install`, `adb uninstall` and `adb shell am broadcast` while another chat holds the test phone lock (`scripts/phone_lock.py status`).

### Subagents

`check-fork-size.py` blocks a fork when the chat holds more than 100K tokens. A fork copies the whole chat, so use a fresh subagent with a written brief.

### Autopilot chats

The background chats that `/rs:autopilot` starts have a guard of their own, `scripts/autopilot/hooks/guard.py`. It blocks what a stage chat may not do, such as merging a PR, commenting on one, pushing to `main`, forcing a push or starting another Claude or Vibe. A shell, write or edit call of such a chat reaches `guard.py` through `check-write-edit.py`, in the same process as the other checks (`RS_CHAT_STAGE` in the chat's environment names the stage). When that variable is set without what the guard needs, the call is blocked. See `docs/autopilot.md`.

## Hooks that are not guards

- `me-sync.py` commits and pushes `me/` and `projects/`. First it moves the lines about your own projects from `~/.rs-ai/inbox.md` to `projects/claude-improvement/inbox/`. It holds back a file that looks like it holds a secret, or a term from `~/.rs-ai/private-terms.txt`. It does nothing while `settings/me-sync.off` exists, which is how the template ships.
- `fresh-code.py` runs at a chat's first message and then every 10 minutes at a message, in Claude Code and Vibe. It fetches every git clone in the folder that holds the template, and the chat's own repo, and fast-forwards a checkout that is on its default branch with no changed files and no commits of its own. It leaves the template itself to `me-sync.py`, so `settings/me-sync.off` stops that too. With your account in `settings/github-owner.txt`, it starts `setup.py --trust-clones` in the background when a clone next to the template lacks trust. That trusts your own clones (not forks) for Claude Code and Vibe, so their hooks, allow rules and MCP servers run without asking.
- `sync-rules.py`, `compaction.py`, `time-context.sh` and `bell.sh` copy the rules (a `*-windows.md` file only on Windows), prepare compaction, add the local time and ring the bell. For another time zone, set `CLAUDE_TIMESTAMPS_TZ` in the `env` part of `settings.json`, in POSIX form.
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

After a change to how a guard starts, also run `python hooks/tests/run_claude_guards.py` (live runs, needs a Claude login). Besides each guard alone, it checks that a handler which two settings files define runs once and still blocks, and what a `PostToolBatch` hook sees. For the Vibe guard, run `python hooks/tests/run_vibe_guards.py` (live, needs a Mistral sign-in and `python setup.py --vibe` first).

The tests give the guards commands as text. Never run one of those commands in a shell, also not to see what it does.
