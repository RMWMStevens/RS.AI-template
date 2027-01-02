# Way of working

- Match the process to the job: a one-line fix needs no note or plan; larger work gets a note; a new feature also gets a plan.
- `/rs:autopilot` runs steps 1-6 for one or more features: a separate background chat per stage, all questions go to one chat.
- When you propose work for a new chat in a repo the autopilot handles, also give the line to type into its running chat (`work on {feature}` plus the note path). Check with `autopilot.py status` whether that chat is open (`ListAgents` can miss it). Never propose a prompt that starts with `/rs:autopilot`: it would take over a busy chat.

## Notes

- One note per piece of noted work: `notes/{yyyyMMdd}-{slug}.md` in the project, committed with the code. It holds my writing and yours: feature, plan, decisions, open questions, verification.
- My own projects with a folder in RS.AI's `projects/`: the note is `projects/{project}/{yyyyMMdd}-{slug}.md`, with its files beside it. Commit it on `main`, no branch or PR. The automatic sync pushes it only when it is on (it is off while `settings/me-sync.off` exists); else tell me to push.
- Other files for the work (test script, log extract) go in the note's own folder, `notes/{yyyyMMdd}-{slug}/`.
- Read the note before you start or resume: it is the hand-off between chats. After that, re-read only parts that may have changed, since each re-read stays in context.
- It is a temporary hand-off, not documentation. Each stage rewrites its own section and adds no dated ones. Shrink finished steps to a one-line result that points to repo docs.
- Max 15,000 bytes (`wc -c {note}`). Check before `gh pr ready`; trim finished steps if over.
- `## Decisions`: what and why, max 250 characters per line.
- `## Progress`: keep it brief and update it at each milestone (plan step, checks run, review round, next action). Compaction keeps only a summary, and a new chat starts from the file.
- Lessons go into the note first. Move one to a rule, guardrail or project doc only when proven.

**Hand-off** (when I ask):

- Write state, decisions, open steps, what is still running and the next step into `## Progress` (create it if missing).
- Tell me to continue in a new chat with `/rs:takeover`. Start nothing more in this chat.
- An `/rs:autopilot` chat restarts the way its command says. Background stage chats ignore hand-off.

## Decision records

- In a repo that keeps them, every decision I make during design or build gets one.
- `context/doc-templates.md` → Decision record page says how to tell, when to ask, where to store the answer, and the format. Read it in every chat before you design or build in a repo.

## 1. Design (`/rs:design`)

- Steps and readiness points: `commands/design.md`.

## 2. Plan

- The plan goes into the note first, before anything changes. Vibe has no plan mode, and the same order holds there.
- With the plan written, carry on and build it: work I asked for needs no second go from me.
- Two cases end at the plan: I asked for a plan and nothing more, or the idea is new. Code, settings and servers then stay as they are until I say go.
- This step plans one feature. Use `/rs:plan` for a whole project idea before any code (Claude Code).
- Before you write a plan, read `context/plan.md` (in the RS.AI folder): what a plan contains and how to read code for it.

## 3. Build

- One branch per piece of work. Parallel work uses a worktree at `{parent folder of the checkout}/( local )/worktrees/{repo name}/{slug}`: beside the checkout, never inside it.
  - Quote the path (spaces and brackets).
  - Give `git -C "{repo}" worktree add` an absolute path: relative ones resolve against the repo.
- Build what the plan says. If the plan proves wrong, stop and tell me; no silent fixes.
- Call out signature changes, new dependencies and new patterns.
- Before you commit a change to behaviour or settings, search README and docs for the changed name and update them in that commit.
- Commit messages: use `#n` only for the commit's own issue (GitHub lists the commit on it; `fixes #n` closes it on the default branch). Refer to other issues without `#`, with their title (`issue 12, Retry failed uploads`).

## 4. Verify

Before you verify, call a check manual or push, read `context/verify.md` (in the RS.AI folder). What follows applies at any moment.

**Processes**

- Record the PID of any local app you start.
- Stop it and its whole process tree by PID (Git Bash: `MSYS_NO_PATHCONV=1 taskkill /PID {pid} /T /F`). Never by image name (such as all `dotnet.exe`): that kills other chats' runs.
- On Linux, start it with `setsid sh -c 'echo $$; exec {command}'` and stop the whole tree with `kill -- -{number}`.
- Then confirm its URL no longer answers, so a later run does not hit an old leftover.

**Secrets**

- No secrets on command lines: other software can read and log them. Pipe them:

```bash
{ printf 'Authorization: Bearer '; tool get-token; } | curl -sS -H @- https://api.github.com/user
```

- Never use command substitution inside `-H`, or pass a `$TOKEN` variable as an argument.
- The pipe carries the header, so send a body inline or from a file.

**Production**

- No experiments in production. Test on dev; get production numbers from existing logs.
- After a deploy, allow an hour of warm-up before you judge, and compare with the same earlier period. Restart production only if needed.

## 5. Review (`/rs:review`)

- All change reviews go through `/rs:review` (Vibe: follow `commands/review.md` in the RS.AI folder).
- Its Rounds section sets the number of rounds, the model, what gets fixed and what the note records.

## 6. Pull request

- Before you open a PR, write PR or issue text, handle a review comment or clean up after a merge, read `context/pull-request.md` (in the RS.AI folder).
