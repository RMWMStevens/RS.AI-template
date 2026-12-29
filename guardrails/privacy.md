---
paths:
  - "**/*.cs"
  - "**/*.ts"
  - "**/*.tsx"
  - "**/*.js"
  - "**/*.jsx"
  - "**/*.mjs"
  - "**/*.cjs"
  - "**/*.py"
  - "**/*.ps1"
---
# Privacy

## Where personal data and secrets must not go

- **Logs:** no personal data, secrets or tokens. Log an entity id instead.
- **Logs:** no full request or response bodies. Sooner or later one holds personal data.
- A Claude Code hook enforces the two log rules for PII and secret field names and for body logging, in C# and JavaScript/TypeScript.
- Also not in URLs, error responses or client-side logs.
- Diagnostic and check scripts never print cookies or tokens: the chat transcript keeps their output.
- No real personal data in prompts. To look at data, use a masked or made-up sample.

## Lifecycle

- Build retention and clean-up at the same time as the first storage of the personal data, with a fixed retention period.
- Deleting a person really removes their data. A "deleted" flag alone is not enough.
