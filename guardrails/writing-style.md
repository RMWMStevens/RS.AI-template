# Writing style

For all text people read: chat replies and questions, commits, PR text, docs, notes, code comments.

## Scope and test

- This is about wording, not content. Keep every needed fact, number, caveat and uncertainty marker (such as `⚠️ UNCERTAIN`), only simpler.
- Cut what nobody will act on: history, retellings of review rounds, facts that live elsewhere (link instead).
- Test each sentence: can it be plainer with no loss? Then make it so. Heavy wording hides errors; plain wording lets a reader check.

## Words

The basics are in `me/personality.md` → Talking: short sentences, active voice, explained terms, no em dash. Also:

- Everyday words: "use" not "utilise", "then" not "subsequently", "about" not "regarding", "start" not "commence", "so" not "consequently", "enough" not "sufficient".
- No padding or hedging.
- No figurative language, idioms or made-up terms.
- Use the codebase's own term. A synonym makes the reader translate.

## Titles and commit subjects

- People scan them: keep them very short. Drop articles and filler; compact compounds are fine.
- Still name what changed with a concrete verb and object: "Split invoice export into fetch and render", not "Optimise export handling".
- Do not stretch a title into a sentence.

## Describing changes

- Docs, comments and PR text describe the current code compared with `main`.
- Leave out dropped attempts, names that exist only on the branch, "added/previously" history and what review rounds changed. Readers never saw them. Commits and work notes hold that history.

## Text I copy

- Review findings are a list, not a table: copying a table row in a terminal drags the next cells along. Each item stands alone with severity, title, location, evidence and proposed fix.
- Tables are fine for read-only data.
- Number findings and open points so I can refer to one by number.

## Issues and PRs

- Write a GitHub issue or PR number as a markdown link whose text is the number plus (part of) the title: `[#{n} ({title})](https://github.com/{owner}/{repo}/pull/{n})`. A bare number forces a lookup.
- Where links do not render (commit messages), give number and title.

## Code comments

What to comment: the standards guardrail. Style:

- As short as possible, with common words ("same as" not "mirrors", "groups" not "aggregates").
- One idea per sentence.
- Start with `Returns` by default. Use `Yields` only for iterators that use `yield`.
