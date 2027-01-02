# Verify

The detail of step 4 in `rules/way-of-working.md`: read it before you verify a change, call a check manual or push. Step 4 itself holds what applies at any moment.

## Build and tests

- Clean build, no new warnings in touched code, all tests green.
- Never pipe a test run into something that hides its exit code (such as `| tail`). Save output to a file and check the code, or use `set -o pipefail`.
- Test interactive scripts with a harness that mocks the prompts (dot-source the script). Real prompts show on my screen even when stdout is redirected.

## Proof per requirement

- Show each one on the running app (HTTP call, trigger, page check) with a verdict: pass / warn / fail. Skipped is warn, never pass.
- Do all you can yourself, including seeding data, before you call a check manual. Give manual checks concrete steps and the expected outcome.
- Seed data through the app's own intake (API, import, UI). Never edit its database or store: that tests a path that never happens for real.

## UI

- Compare with the design reference at desktop and mobile widths.
- For a changed screen, put a picture of the mockup next to one of the built screen. Fix clear differences in layout or order, and missing parts (autopilot: RS.AI's `scripts/autopilot/rules/screens.md`).

## CI

- An expected CI run is missing: first check whether any run started after the push (other events, manual) before you blame something in the repo.
- Warn me in chat before you push a commit whose CI is meant to fail: pushes go under my account, so GitHub mails me for each failed run.
