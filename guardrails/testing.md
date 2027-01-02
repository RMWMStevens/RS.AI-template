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
---
# Testing

## What must have a test

- Every requirement in the work note.
- Every bug fix, with a test that failed before the fix.
- Every error path that protects data. For a destructive operation, write the failure test first.

## Coverage per layer

- Orchestrator: all public methods, all branches.
- Service: per method, the success path and at least one error path.
- Repository: the success path. If it caches, the cache behaviour too.
- Entry point: only its input validation, not what the hosting framework does.

## Queue and topic consumers: three cases

- Success completes the message and does not dead-letter it.
- Failure dead-letters it with a reason and does not complete it.
- An empty or unreadable body never reaches the orchestrator.

## Writing tests

- Assert what a caller can observe. Verify a mock call only when the call is the result (message completed, record saved).
- Invent all test data (`user@example.test`, a fictional person, made-up ids).
- Name: `{Method}_{Condition}_{Outcome}`, such as `GetOrder_UnknownId_ReturnsNull`. Drop the condition if there is only one path.
- Fake the interfaces to outside systems and the direct dependencies of the unit under test.
- Use real ones for:
  - loggers (.NET `NullLogger<T>`; a hook blocks mocking a logger)
  - JSON serialisers
  - pure mapping functions
  - in-memory caches in cache tests (a real `MemoryCache`, proving that two identical calls hit the inner source once)

## .NET build gate

- `dotnet build --no-incremental`, then `dotnet test --no-build`.
- Turn on `-warnaserror` once the project has no legacy warnings.
