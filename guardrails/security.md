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
  - "**/*.bicep"
  - "**/*.json"
  - "**/*.yml"
  - "**/*.yaml"
---
# Security

Assume any repo can be public: every commit counts as published.

## Secrets

- None in source or committed config. Use environment variables, user secrets or a key vault. A Claude Code hook blocks literal secrets.
- A pushed secret stays in git history: rotate it. Removing it is not enough.
- Scripts never pass a secret to a child process as a command-line argument: other programs and security tools can read and log command lines. Use a pipe or the environment.
- For commands you type yourself: `rules/way-of-working.md` → 4. Verify.

## Access

- HTTP endpoints require authentication unless anonymous access is intended. Then the PR text says why (the C# hook asks for an `anonymous-ok` reason).
- Azure service to Azure service: managed identity (`DefaultAzureCredential`).
- Outbound API calls: OAuth client-credentials flow. Cache the token until shortly before it expires.
- Azure Function keys: function level only, never the host master key.

## Dependencies

- Commit lock files where the ecosystem has them (`package-lock.json`, `packages.lock.json`, `poetry.lock`).
