# A chat that sets up this PC

For Claude Code chats started in the RS.AI folder (`CLAUDE.md` points here). The setup uses one Claude account. Mistral Vibe is optional.

## Setting up this PC

When I ask you to set RS.AI up (or `~/.claude/rules/rs-ai/` is missing):

1. Tell me that an installer may show a Windows admin prompt, so I can click it.
2. Run `powershell.exe -ExecutionPolicy Bypass -File ./setup.ps1` from this folder. It installs or upgrades Git for Windows, Python, the GitHub CLI and the .NET 10 SDK through winget, then runs `setup.py`. If a step fails, it prints the fix: apply it and run the script again.
3. Tell me what is left for me: `! gh auth login` in the Claude prompt, then a restart of Claude Code.
4. If the script installed or upgraded Git, stop there: until the restart, the Bash tool and the time and bell hooks can break. The next chat here does the check when I ask whether the setup worked. Otherwise, do the check now.

**The check:** the rule copies in `~/.claude/rules/rs-ai/`, the links `~/.claude/commands/rs` and `~/.claude/agents/rs`, and the RS.AI hooks in `~/.claude/settings.json`. When I ask whether the setup worked, do only this check. Don't run `setup.ps1` again.

**Vibe:** run `python setup.py --vibe` after the setup when I ask for Vibe, or when `setup.py` prints that Vibe is installed but not set up. It needs Mistral Vibe installed, and writes `~/.vibe/AGENTS.md` and the guard `~/.vibe/hooks.toml`.

As the last step of setting up, after the check: run `python scripts/unattended.py state`. On `ask`, follow `scripts/autopilot/chat/unattended.md`. Else the answer is stored: tell me the line it printed and, for a change, point only to `README.md` → Unattended work. Offer no other choices: I made mine. When that line names a guide to set something up, ask me whether that is still to do, and follow the guide only when I say yes.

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
