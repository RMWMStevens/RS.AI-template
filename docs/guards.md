# Guards

The hooks in `hooks/` run from your user-level `~/.claude/settings.json`, so they guard every project on the PC. A blocked call says why. Fix the cause, and never route a write through Bash or PowerShell to get around a check.

**A guard is a safety net, not a sandbox.** It catches common mistakes. A determined command can get around it. Keep your backups and branch protection, and don't give a chat access you would not give it without guards.

## What is blocked

### Writes and edits (`check-write-edit.py write-edit`)

| Check | Blocks | To allow one case |
|---|---|---|
| `check-hardcoded-secrets.py` | a literal secret (API key, password, token, connection string, private key) in a file git would commit | `secret-ok: <reason>` on the line or the line above |
| `check-pii-in-logs.py` | a C# or JS/TS log call that names personal data (such as email, phone or name) or logs a whole request or response body | `// pii-log-ok: <reason>`, for a safe body log or a bare `address` or `phone` |
| `check-comment-rules.py` | commented-out code, change history, references to issues, PRs or working notes, and some formal words in code comments | reword the comment |
| `check-anonymous-endpoints.py` | `AuthorizationLevel.Anonymous` in C# | `// anonymous-ok: <reason>` on the line or the line above |
| `check-iconfiguration-usage.py` | raw `IConfiguration` in a Lib or App project: use `IOptions<T>` (binding options is allowed) | none |
| `check-test-logger-mock.py` | a mocked `ILogger` in C# tests: use `NullLogger<T>.Instance` | none |

### Shell commands (`check-destructive-git.py`)

- `git branch -d` or `-D` and `git worktree remove` that would lose commits, and a forced worktree removal that would lose changed or untracked files. It also blocks a delete whose target it cannot read: write one command per branch or worktree, with the name written out. It logs removals to `~/.claude/logs/git-removals.log`. Recover with `git branch <name> <sha>`.
- Stopping programs by name (`taskkill /IM`, `pkill`, `killall`, `Stop-Process -Name` and the like), because that also stops other chats' programs. Stop your own by its PID.
- `autopilot.py wait`, unless it runs on its own in the background.
- `adb install`, `adb uninstall` and `adb shell am broadcast` while another chat holds the test phone lock (`scripts/phone_lock.py status`).

### Subagents

`check-fork-size.py` blocks a fork when the chat holds more than 100K tokens. A fork copies the whole chat, so use a fresh subagent with a written brief.

### Autopilot chats

The background chats that `/rs:autopilot` starts have a guard of their own, `scripts/autopilot/hooks/guard.py`. It blocks what a stage chat may not do, such as merging a PR, commenting on one, pushing to `main` or forcing a push. See `docs/autopilot.md`.

## Hooks that are not guards

- `me-sync.py` commits and pushes `me/` and `projects/`. It holds back a file that looks like it holds a secret, or a term from `~/.rs-ai/private-terms.txt`. It does nothing while `settings/me-sync.off` exists.
- `sync-rules.py`, `compaction.py`, `time-context.sh` and `bell.sh` copy the rules, prepare compaction, add the local time and ring the bell. For another time zone, set `CLAUDE_TIMESTAMPS_TZ` in the `env` part of `settings.json`, in POSIX form.
- `allow-shell-commands.py` is off unless you run `python setup.py --auto-approve`. It answers every shell permission prompt with "allow". Deny rules and the checks above still apply. Think before you turn it on.

## Adjust or switch off

- **One case:** use the comment in the table, with a real reason.
- **What a check blocks:** edit its script in `hooks/`, then run the tests.
- **One write check:** remove its name from `GROUPS` in `hooks/check-write-edit.py`.
- **A whole hook:** remove its entry from `settings/settings.template.json`, then run `python setup.py`. A change made only in `~/.claude/settings.json` is undone by the next setup run.

## Vibe

`python setup.py --vibe` writes `~/.vibe/hooks.toml`: one `pre_tool` hook that runs `vibe/pre-tool.py`, which applies the same write, edit and shell checks to Mistral Vibe. The fork check and the other hooks are for Claude Code only. A `hooks.toml` of your own is never overwritten. To switch the guard off, delete the generated file.

## When a guard cannot run

The write, edit and shell checks block when they fail. So a crash, or a PC without Python on the PATH, blocks every write and shell call. Run `setup.ps1` first: it installs Python and Git.

## Permissions

The settings template also denies a forced `git push`. A `Bash(...)` permission rule does not cover the PowerShell tool: give each one a `PowerShell(...)` twin, and use `Bash|PowerShell` as a hook matcher.

## Tests

Run from the RS.AI folder:

```
python hooks/tests/run_parallel.py
python hooks/tests/run_pii_fixtures.py
python hooks/tests/run_secrets_fixtures.py
```

After a change to how a guard starts, also run `python hooks/tests/run_claude_guards.py` (live runs, needs a Claude login). For the Vibe guard, run `python hooks/tests/run_vibe_guards.py` (live, needs a Mistral sign-in).
