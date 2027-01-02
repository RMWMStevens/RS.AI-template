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
---
# Code standards

## Comments

- Say briefly what code does when that is not obvious.
- Say why where a later reader might "correct" the code and break it.
- Never: change history, issue or PR numbers, commented-out code (a hook catches the obvious cases).
- Code makes sense on its own: no mention of Claude, its notes folder or local tools.
- Use short, everyday words and one idea per sentence. Start with `Returns` by default; use `Yields` only for an iterator that uses `yield`.

## Naming and files

- One class per file, named after the type.
- Use domain words a newcomer can follow. Avoid `Manager`, `Helper`, `Utils` unless it truly is a utility.
- Use the suffixes already in use, which show the layer: `Options`, `Orchestrator`, `Service`, `Repository`, `Factory`, `Handler`, `Validator`, `Extensions`, `Tests`, and trigger suffixes like `HttpFunction`, `TimerFunction`. A new suffix makes readers learn a layer that does not exist.

## Design restraint

- Keep the class count low. Add a class only when its logic is worth its own tests, or no existing class owns the concept.
- For testable time, use the platform's clock type (.NET: `TimeProvider`), not your own.
- On a message or contract mismatch, the receiver adapts to what the sender sends.
- Invalidate caches only as widely as the data that changed.
- Before you add a flag or a new return shape, check what the caller does next. It often handles the case already.
- A tool built for others does not have my personal choices as defaults. Make them options.

## Control flow and checks

- Guard clauses first, return early. No `else` after `return` or `throw`.
- Braces around every `if`/`else`/loop body. Only exception: a one-line condition whose body is just one `return`, `yield break`, `break`, `continue` or `throw` goes on the next line without braces:

```csharp
if (order is null)
    return;
```

- No null guard (such as `ArgumentNullException.ThrowIfNull`) on a non-nullable parameter: with nullable reference types the compiler already warns the caller.
- Validate a value once, where it enters the code and can really be absent or wrong (a setting, a request).
