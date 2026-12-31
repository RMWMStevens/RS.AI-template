---
description: Turn my note into a plan-ready feature. Read the code first, settle what evidence can, ask only open points.
argument-hint: "[note file, issue number or short description]"
---

# Design a feature

Input: $ARGUMENTS

- It is a note file, a GitHub issue number or a short description. With none, ask me which note.
- A paragraph after it about where plan changes go, or how to show a mockup, is an instruction for this run only. Follow it and keep it out of the note.

## Steps

1. **Get the note.**
   - Note file given: use it.
   - Issue number: read it with `gh issue view {n} --json title,body,comments`. Without `--json`, an old `gh` fails.
   - No note yet: create `notes/{yyyyMMdd}-{slug}.md`. For my own project with a folder in `projects/`, create `projects/{project}/{yyyyMMdd}-{slug}.md` instead. Put my description on top, in my words, under `## My note`.
2. **Read before you ask.**
   - A start pack named in the prompt: read that first.
   - No start pack: run `python "{RS.AI folder}/scripts/notes.py" find "{words for the feature}"` and open only the notes and docs that match. Notes live in `notes/`, or in the project's folder in `projects/`.
   - Then read the touched code and the recent commits on those files.
   - Bug: find the line that causes it. Search for the same flaw elsewhere.
   - Bug seen on a phone: first find out which browser the app was opened or installed in (project notes, else ask). Reproduce it there, since an installed web app runs in the browser that installed it. If it does not reproduce there, it stays open. Never call it fixed based on another browser.
3. **Settle the readiness points.** Mark each one settled (with source), assumed (with reason) or open.
   - Scope: what is in and what is out.
   - Testable requirements R1, R2 and so on. Never reuse the number of a dropped one.
   - Proof for each requirement: unit test, local run, or manual with a reason.
   - Data or test data each check needs. Decide it now, not at build.
   - Clashes with existing callers, contracts and stored data.
   - Stored data the work rewrites or deletes (additive migrations do not count):
     - Ask me before the build what may change. In an unattended chat, this is a `needsUser` question.
     - Record it under `## Feature`: `Stored data: {what may change} (user, {yyyy-MM-dd})`.
     - With that line, the PR needs no extra yes from me at merge.
   - UI work: the design reference. Look at it before the first mockup. In a repo with a folder in RS.AI's `projects/`, each screen also gets a mockup picture and a requirement that names it (`scripts/autopilot/rules/screens.md` → Before the build).
   - Risks.
   - Bugs: whether the flaw exists elsewhere.
4. **Ask only open points.**
   - Ask them all together, as `me/personality.md` → Talking says.
   - Ground each one in something you read (file or line), because a question round blocks the work.
   - Ask again if my answers open new points.
   - Leftovers that do not block go to open questions.
   - Never end with a general "is this design right?".
5. **Write the note.** Add these sections:

   ```markdown
   ## Feature

   Problem: {1 or 2 sentences}

   Scope: {what is in}
   Out of scope: {what is out}

   Requirements:
   - R1: {testable behaviour}. Proof: {unit test, local run, or manual because ...}

   Screens: none

   Stored data: {what may change} (user, {yyyy-MM-dd})

   Assumptions:
   - {assumption}, because {reason}

   Open questions:
   - {question}

   ## Decisions
   - {decision}, because {why}

   ## Code found
   Seen on `main` at {sha}. For each place: file and lines, what it does, who calls it, its tests, and the commands that worked. Keep this part within about 2,000 bytes.
   ```

   - `Screens:` is `none`, or one line per screen in the format of the `Screens:` part in `scripts/autopilot/rules/screens.md` → Before the build.
   - Keep the `Stored data:` line only when step 3 calls for it.
   - Each decision is one line, max 250 characters.
   - Repo with decision records: also write every decision of mine (an answered question or my own words) to `## Decisions`, flagged as mine, with the question, all options, why, and whether it can be reversed. These may pass 250 characters. The build writes pages from them, and the trim after merge (step 6 of `rules/way-of-working.md`) cuts them.
   - Not known whether the repo keeps records: ask once, as `context/doc-templates.md` → Decision record page says.
6. **Stop.** Report the note path and requirements briefly. Next comes planning, in the shape of `context/plan.md`. Do not start coding.
