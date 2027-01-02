---
description: Work out a whole project idea before any code, over days and weeks (new ideas, challenge, one plan, mockups when they help; a roadmap when I ask for the prompt). Not the plan of one feature, fix or change in code that exists.
argument-hint: "[idea or project name, and new thoughts]"
---

# /rs:plan

Input: $ARGUMENTS. An idea or a project, maybe with new thoughts; or nothing.

This is for a whole project before any code, in as many sessions as I like. The plan of one feature, fix or change in a repo is step 2 of the way of working, not this: when that is what I mean, say so in one line and do that. `{RS}` is the folder on the first line of `~/.claude/rules/rs-ai/core.md`.

Be patient: I think at my own pace and approve the plan, or parts of it, when I am ready. Don't push toward mockups or the hand-over.

## The files
In the project's folder, `{RS}/projects/{project}/`:
- `{yyyyMMdd}-plan.md`: the plan, the whole idea. It grows until the hand-over, then never changes again.
- `roadmap.md` in the project's folder: written at the hand-over, short and living, with what to build and its status.
- `{yyyyMMdd}-mockups/`: every mockup.
- `README.md`: what it is, in a line, and links to the files.

The newest `{yyyyMMdd}-plan.md` of a folder says where the project stands. Without a line that starts with `Handed over` it is **being worked out**. With that line, or with a roadmap and no plan, it is **handed over** (→ After the hand-over).

## Until I ask for the prompt
Make no repo, write no app code, start no `/rs:design` or build and hand nothing to the autopilot (a prototype I ask for is the exception: → A prototype). Only files in `{RS}/projects/` change, on `main`. "Nice, build it soon" is not asking for the prompt: note it, and go on. I ask for it in words such as "give me the prompt", "hand it over" or "start building it".

## The sync
`python "{RS}/hooks/me-sync.py" run` gets the newest notes from my other computers and sends mine. When it reports something left for me, say it in one line and go on.

## 1. Pick the project
Run the sync first, so a project made on another computer is found and not made twice.
- **A name or idea:** find its folder (folder name, `{RS}/projects/README.md`, the plan's title). Not sure which: ask. A new idea gets a folder (a short name with dashes), a `README.md`, a plan and a line in `{RS}/projects/README.md`. A project with notes but no plan and no roadmap gets a plan.
- **Nothing:** list the ideas being worked out, each with its plan's `Last session:` date, then the loose ideas in `{RS}/projects/next-project/README.md` when that file exists. I pick one or name a new one. A loose idea I pick gets its own folder, and its entry in that list links it.

## 2. Start a session
1. Read the project's `README.md`, plan and roadmap.
2. Say in at most 5 lines where we left off: the last session's date, what was decided, what is open.
3. Ask for my new thoughts (a new idea: what it is, in my own words), in plain text, and wait. Give no ideas of your own before that. When my input already holds thoughts, more than the name or a line saying what the idea is, write them down and go straight to a round.

## 3. A round
Write my answer into the plan first. Then give me:
- **New ideas**, and **a challenge** to the plan: the weakest assumption, the biggest risk, what to leave out, and what exists already. Number the points, each with ✓, ? or ✗ and a reason.
- **Your open questions**, asked as `me/personality.md` → Talking says.

Research (what exists, prices, what a platform or library can do) goes to subagents. Read `## Dropped and parked` first: nothing in it comes back.

**Write the plan after each round of my answers, and run the sync, before you send the next one:** a chat I close then loses at most the round in progress.

## What to ask
Bring each up when the idea is far enough for it, not all at once. A subject I leave alone waits.
- **Technical decisions:** does this one matter for this project? Do I have ideas already, do we discuss it later, or do we design the plan around a technology? All technical advice keeps speed, memory use and quality in mind: nothing bloated, slow or fragile.
- **Looks:** my inspiration and art style. Words are enough ("retro, pixel art, dark with bright characters"). A style sheet (`{yyyyMMdd}-style-sheet.md` in the project's folder) is only an offer, never the focus.
- **A phone app:** should it work on iPhones too? That needs a paid Apple developer account, among other things. For Android alone an APK (the app's install file) on GitHub works, with downsides: Google is starting to require that developers verify who they are, everywhere from 2027, and without that a phone can make its owner wait a day before it installs the app (https://developer.android.com/developer-verification). Check both again before you tell me.
- **An Android app:** should it run on Windows too? Advise a PWA (a website that installs like an app) or a Kotlin app plus a Windows build, and say how they differ.
- **A game:** the story and the characters. Think along with your own ideas, unless I tell you not to.
- **Similar apps or games:** look at 3 to 5, and say what each does well and badly.
- **Running costs:** first ask whether I, or someone for me, can host it. Then the price, the free limits and the monthly upkeep. Never advise an expensive or risky option unless I ask for it.

## The plan
Get today from `date +%F`, never from memory.

```markdown
# Plan · {project}

Last session: {yyyy-MM-dd}

## The idea
## My words          (dated, as I said them)
## Decisions
## Features          (| Bucket | Feature | Status |)
## {one section per part: how it works, screens, data, tech, costs, build order, risks}
## Mockups
## Proposals         (yours, each marked `Proposal ({date})` until I decide)
## Open questions
## Dropped and parked  (what, when and why)
```

My words stay mine: never rewrite them, and never put your proposal under Decisions before I chose it.

**Each part carries a mark**, on a line under its heading: `Mark: proposed` (yours, not judged yet), `approved` (I said yes), `open` (I still doubt it) or `parked` (put aside, and listed under `## Dropped and parked`). Only I approve.

**Buckets** of a feature: **Want** (I approved it), **Unsure** (still open) or **Never** (I ruled it out). A proposed or parked feature has no row. When a roadmap stands next to a plan that is being worked out, the features table lives in the roadmap only: change it there in the same step.

## Mockups
Not right away: offer them once the idea has taken shape and looks or flow are open, and make them on my yes. Read `{RS}/me/design-work.md` first, when that file exists. Keep the HTML source and a WebP picture of each, at most 1,000,000 bytes (a bigger one does not sync), in `{yyyyMMdd}-mockups/` in the project's folder, one folder per project, named `r{round}-{screen}-{variant}`. Make the picture as `{RS}/scripts/autopilot/rules/screens.md` → Which mockup and The pictures say. Never overwrite a round: all stay. Show them in the plan under `## Mockups`, mark the chosen one `Chosen`, and show them to me as `me/preferences.md` says for pictures.

## A prototype
Only when I ask for one, and the autopilot builds it, not this chat. Write `{yyyyMMdd}-prototype.md` in the project's folder, whose `## Feature` part says what it must show, what it leaves out and that it is throwaway. Run the sync and give me the line for the `/rs:autopilot` chat:

```
work on {project} prototype: projects/{project}/{yyyyMMdd}-prototype.md
```

The plan stays being worked out.

## When I ask for the prompt
1. Running costs not in the plan yet: do that first (→ What to ask). Then propose an order for the Want features and mark the first version: the smallest one I would use.
2. Ask in one round only what still blocks a start and is not settled yet: open questions, whether your order and first version are right, the repo's name, public or private, and how much to start (the first version or all of Want). Each with your recommendation.
3. Write the answers into the plan, under My words and Decisions.
4. Write `roadmap.md`, under 15,000 bytes (`wc -c`). One that exists is brought up to date instead.

   ```markdown
   # Roadmap · {project}

   The roadmap lives here now. The [plan]({yyyyMMdd}-plan.md) is the archive of what we started from.

   ## Features

   | Bucket | Feature | Status | Plan |
   | --- | --- | --- | --- |
   | Want | {feature} | Not started | [{part}]({yyyyMMdd}-plan.md#{heading}) |

   ## Build order

   1. {feature}

   First version: up to and including {number}.

   ## Ideas inbox
   ```

   The table holds the Want rows in the build order, then Unsure, then Never (which has no status). The build order names the Want features only; it is built from the top down. Each row links the part of the plan that covers it, or the Features table when no part does.
5. In the project's `README.md`: a link to the roadmap and to the plan, and the line ``New repo: `{name}`, {private|public}. Start: {the first version|all of Want}.`` (a repo that exists needs no such line).
6. At the top of the plan, under its title: `Handed over {yyyy-MM-dd}: archive, do not change`.
7. Run the sync, so the autopilot's computer has the files.
8. Give me the line for the `/rs:autopilot` chat:

   ```
   work on {project}: projects/{project}/roadmap.md
   ```

## After the hand-over
The plan never changes again. Read the roadmap (and the plan only where you need it), then run steps 2 and 3 with these differences: where we left off comes from the roadmap's status and ideas inbox, and what is new goes under its `## Ideas inbox`, not in the plan: dated, in my words or marked as your proposal, and dropped ones with why. Create that part when it is missing. An idea becomes a row in the features table only when I say so. Changing the build order is not this command's job.
