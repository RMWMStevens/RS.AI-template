# A chat that sets up this PC

For Claude Code chats started in the RS.AI folder (`CLAUDE.md` points here). The setup uses one Claude account. Mistral Vibe is optional.

## Setting up this PC

When I ask you to set RS.AI up (or `~/.claude/rules/rs-ai/` is missing):

1. Tell me that an installer may show a Windows admin prompt, so I can click it.
2. Run `powershell.exe -ExecutionPolicy Bypass -File ./setup.ps1` from this folder. It installs or upgrades Git for Windows, the GitHub CLI and the .NET 10 SDK through winget, handles Python as described below, then runs `setup.py`. If a step fails, it prints the fix: apply it and run the script again.
3. If the script installed or upgraded Git, or removed the old Python install manager, stop there. Until the restart, the Bash tool and the time, bell and Python-check hooks can break, and `python` can be unavailable after alias removal. Tell me what is left for me: `! gh auth login` in the Claude prompt, then a restart of Claude Code. Tell me also that the next chat does the check below when I ask whether the setup worked. Do not run the check in this chat.
4. Otherwise, tell me what is left for me: `! gh auth login` in the Claude prompt, then a restart of Claude Code. Do the check now.

**The check:** the rule copies in `~/.claude/rules/rs-ai/`, the links `~/.claude/commands/rs` and `~/.claude/agents/rs`, and the RS.AI hooks in `~/.claude/settings.json`. When I ask whether the setup worked, do only this check. Never rerun setup just to verify.

**Vibe:** run `python setup.py --vibe` after the setup when I ask for Vibe, or when `setup.py` prints that Vibe is installed but not set up. It needs Mistral Vibe installed, and writes `~/.vibe/AGENTS.md` and the guard `~/.vibe/hooks.toml`. Unless `~/.vibe/config.toml` already names a mode or an agent, or limits them, it also makes my own Vibe chats start in Auto-approve, where Vibe asks nothing and the guards cannot see a delete by a script or program: tell me that, and how to switch to Accept edits (`README.md` → Mistral Vibe), before you run it.

**AMD Software:** when `setup.py` prints that AMD Software tracks `python.exe`, give me the command it prints: I run it myself, because Windows asks for administrator rights.

As the last step of setting up, after the check: run `python scripts/unattended.py state`. On `ask`, follow `scripts/autopilot/chat/unattended.md`. Else the answer is stored: tell me the line it printed and, for a change, point only to `README.md` → Unattended work. Offer no other choices: I made mine. When that line names a guide to set something up, ask me whether that is still to do, and follow the guide only when I say yes.

### Python during setup

- Setup reuses an existing valid machine-wide classic Python 3.15 installation. Only when that installation is absent does setup install classic Python 3.15 machine-wide, without the Python launcher. An admin prompt remains possible.
- Python startup probes have a 60-second limit. A probe that fails or reaches that limit stops setup with the executable path and actionable repair guidance. Cleanup of a timed-out probe is bounded, and a cleanup failure does not hide the original diagnosis.
- Setup removes the old Python install manager only after classic Python runs and its directory is verified on PATH. The manager's runtimes and unrelated Python installations remain.

## Usage data and Remote Control

`setup.py` merges `settings/settings.template.json` into `~/.claude/settings.json`. It sets `DISABLE_TELEMETRY=1`, `DISABLE_ERROR_REPORTING=1` and `CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY=1` in the `env`. This turns off usage metrics, error reports and surveys. Existing values win; setup adds only the opt-outs that are missing. It never sets `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` or `CLAUDE_CODE_DISABLE_FEATURE_FLAGS`, which would stop Remote Control.

Feature-flag fetching is off too, so features that depend on a remote flag can be unavailable. Remote Control's default auto-connect is one. This template leaves Remote Control off. To opt in, use Claude Code 2.1.283 or later and set `remoteControlAtStartup: true`, the setting behind `/config` → **Enable Remote Control for all sessions**. With only `DISABLE_TELEMETRY`, Remote Control works unless your organization requires Trusted Devices.

## Merging this PC's memories and instructions

When I ask to merge what Claude knows on this PC into RS.AI:

1. Read `~/.claude/CLAUDE.md`, the user-level rules outside `~/.claude/rules/rs-ai/` and `~/.claude/rules/rs-me/`, the memory folders `~/.claude/projects/*/memory/` (the files and their `MEMORY.md`), and the `CLAUDE.md` of projects I name.
2. Sort each fact:
   - **generic** (about me, or how Claude should work in every project): goes to a file in `me/` (about me, personality, preferences), a rule or a guardrail, as one plain line in RS.AI's style, stated once;
   - **project-only**: stays where it is, or goes to that project's folder in `projects/` when it is my own project;
   - **already in RS.AI**: a duplicate;
   - **in conflict** with RS.AI.
3. Show me the list grouped that way. Ask which generic facts to take, and which side wins each conflict.
4. Apply my picks. Commit `me/` and `projects/` lines on `main` (the automatic sync pushes them only when it is on: it is off while `settings/me-sync.off` exists). Put the rest on a branch, run the checks in `AGENTS.md` and open a PR.
5. Once the PR is merged, offer to delete the merged facts and duplicates from the local files, so they don't load twice. Delete nothing before I say so.

Keep it generic: leave out names of employers, clients, colleagues and their systems.
