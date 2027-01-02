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
# Architecture

## Layers

- **Entry point** (HTTP controller, trigger, CLI command): takes input, deserialises it, checks required fields, makes one call to one orchestrator method, answers. No business logic.
- **Orchestrator:** coordinates services and repositories. Accepts only domain types. Owns retries and compensating actions.
- **Service:** one per external system.
- **Repository:** data reads and writes, nothing else.
- Services and repositories return domain types.

## Errors

- Catch at the entry point. It maps the error to a response or dead-letters the message. Deeper layers let exceptions bubble up.
- Inner layers return `null` only when "not found" is a valid domain result.
- One log entry per exception, with the ids needed to trace the case (correlation id and entity id).

## Bulk destructive code

Applies to delete, unpublish and overwrite at scale. A bug here destroys real data.

When a keep-list (expected set) gates the delete, no failure may make the list smaller. A missing entry means a real item gets removed.

- Add each item to the list as the very first action of the loop iteration, before any code that can throw or skip.
- Warn and skip the delete when the list is empty, or far smaller than expected, while the source should have data.
- A source read that fails partway (such as a later page of a paged read) means no delete at all: the list is incomplete.
- Test the failure paths: one item that fails while the list is built is not deleted; an empty or failing source blocks the delete.

```csharp
var keep = new HashSet<string>();

foreach (var product in await catalog.ReadAllAsync(ct))
{
    if (product.Sku is not null)
    {
        keep.Add(product.Sku); // first, before anything can throw or skip
    }

    try
    {
        await shop.UpdateAsync(product, ct);
    }
    catch (Exception ex)
    {
        logger.LogWarning(ex, "Update failed for {ProductId}", product.Id);
    }
}

if (keep.Count == 0)
{
    logger.LogWarning("Keep-list is empty, delete skipped");
    return;
}

await shop.DeleteAllExceptAsync(keep, ct);
```
