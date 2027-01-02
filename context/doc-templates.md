# Doc templates

- Four templates for lasting docs: overview, runbook, ADR and decision record page. In a repo that keeps decision records, the record page replaces ADRs.
- Write plain English (`guardrails/writing-style.md`). Docs live in the project's `docs/`.
- Mark what the code does not reveal: `⚠️ UNCERTAIN: ... (requires human review)`.
- A doc generated from code may open with a confidence level:
  - ✅ HIGH: clear from the code.
  - ⚠️ MEDIUM: inferred, verify it.
  - ❌ LOW: real doubt, needs human review.

## Overview

- Name failure modes and branches in the flow. Silence suggests nothing can fail.

```markdown
# {System}: overview

Last updated: {yyyy-MM-dd}

{One paragraph: what the system does from end to end, and who uses it.}

![{System} overview](images/{yyyyMMdd}-{system}-overview.png)

## Entry points

| Trigger | What it starts |
|---|---|
| {HTTP call, timer, message} | {flow} |

## Main flow

1. {Step}
   - Fails when {failure}: {what happens then}
2. {Step}
   - If {condition}: {other path}

## Dependencies

| Service | Why we need it | What breaks if it is down |
|---|---|---|
| {service} | {reason} | {effect} |
```

## Runbook

```markdown
# {System}: {topic} runbook

Use this for {topic} in {environment}. Last updated: {yyyy-MM-dd}

## {Credential, job or failure}

- What it does: {purpose}
- Used by: {part of the system}
- How failure shows: `{exact error message}` in {where it appears}

Fix:

1. Open [{page}]({direct link}) and {action}.
2. {Next action}

> ⚠️ {Gotcha, such as: issued tokens keep the old secret in use for up to an hour.}

## Related links

- Key vault: {link}
- Pipeline: {link}
- Dashboard: {link}
```

## ADR

- List every option that was seriously considered, early rejects too, so later readers know why.

```markdown
# ADR {nnn}: We decided to {decision}

| Status | Date |
|---|---|
| {Proposed, Accepted or Superseded by ADR nnn} | {yyyy-MM-dd} |

## Context

{2 to 4 sentences: what forced the choice, and the limits (time, money, skills, existing systems).}

## Drivers

- {driver}

## Options

1. **{Option}**: {one sentence}
   - Pros: {pros}
   - Cons: {cons}
2. **{Option}**: {one sentence}
   - Pros: {pros}
   - Cons: {cons}

## Decision

{Chosen option}, because {reason tied to the drivers}. {If it was close: what broke the tie.}

## Consequences

- Good: {effect}
- Bad: {effect}
- Open: ⚠️ UNCERTAIN: {question} (requires human review)

## Links

- {spike branch, benchmark, related ADR}
```

## Decision record page

### Does the repo keep records?

- Yes, if its README or `CLAUDE.local.md` has `Decision records: yes`, or `docs/decisions/README.md` exists in the format below. The folder alone proves nothing.
- No, if either file has `Decision records: no`. That line beats the presence of `docs/decisions/README.md`.
- No answer (no such line, no such file): ask me once, at the first design or build in the repo. Options: Yes (marked recommended) or No.
- Save my answer:
  - My own project with a folder in RS.AI's `projects/`: in that project's `README.md`.
  - Else: as the line in the repo's `CLAUDE.local.md` (see `rules/core.md` → When I correct how you work).

### Layout

- `docs/decisions/` has one page per topic: `{yyyyMMdd}-{topic}.md`, dated by the topic's first decision.
- `docs/decisions/README.md` holds the rule and an index table (page, topic).
- Later decisions on a topic go on the same page, each with its own date. Add a page only for a new topic.
- In a repo that just opted in, the first PR creates `docs/decisions/` and its `README.md`.
- Record only decisions made by the project owner.
- Be short but exact: keep all numbers, prices, dates and option names. Drop the prose around them. About 10 lines max per record.

### When a record is due

- Each decision the owner makes in design or build (answers a question or states something) gets a record in the same PR as the code.
- A design chat has no PR. It puts each such decision in the note's `## Decisions`, flagged as the owner's, with all parts of the record. These lines may pass the 250-character limit until the trim that `context/pull-request.md` describes. The build or change chat writes the pages from them.
- Your own small choices stay in the note's `## Decisions`. If one changes app behaviour and the owner might want it reversed, ask. The answer becomes a record.

### Page format

```markdown
# {Topic}

Source: {features covered}. Only the project owner's decisions are listed.

## 1. {Question in plain words?}

**Answer:** {chosen option} (user, {yyyy-MM-dd})

Alternatives:

- **{Option A}** (chosen): {what it is}. {trade-off}
- **{Option B}**: {what it is}. {trade-off}

Why: {one or two sentences}

Cost of undoing: {a few words}
```

- List the chosen option first. Give each option one or two short sentences.
- Cite a source under Why only if a reader needs it.
- Options not recorded: state that alternatives were not recorded and are to be filled in with the owner.
- Add no empty review line. A reviewer who has something to say adds one: name, then agrees, disagrees or a comment.
- Write for a non-developer who tries the app. No code or file names in the question, answer or options.
