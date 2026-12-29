---
paths:
  - "**/*.cs"
  - "**/*.csproj"
  - "**/host.json"
  - "**/local.settings*.json"
  - "**/appsettings*.json"
---
# .NET Azure Function App layout

The usual shape of an isolated-worker Function App. If a project does it another way, follow the project. Layering and errors: the architecture guardrail.

## Folders

- `App/{Domain}/`: function classes (trigger boundary). `App` also holds `Program.cs`, `host.json`, settings and EF migrations.
- `Lib/{Domain}/`: orchestrators, their interfaces, domain models.
- `Lib/Services/{ExternalSystem}/`: one service per external system, plus repositories.
- `DAL/`: the EF Core `AppDbContext` and SQL repositories.
- `Lib.Tests/` (and `App.Tests/` if needed): same folder structure as the tested project.

## Function classes

- They are the entry-point layer (architecture guardrail → Layers). A missing required field gives a 400, or a log and stop. No SDK calls, no retry logic.
- Names: `{Noun}HttpFunction`, `{Noun}TopicHandler`, `{Noun}QueueTrigger`, `{Noun}TimerFunction`, `{Noun}BlobTrigger`.
- Attribute `[Function(nameof(ClassName))]`, method `Run`.
- HTTP: answer 400/404/409 for expected cases. On an unexpected exception, log and throw a wrapping exception. Never return 500 by hand: it counts as a successful invocation and hides the failure from metrics.
- Service Bus: `AutoCompleteMessages = false`. Complete on success. Dead-letter with a reason on processing errors. Empty body: log and return.
- Trigger types (`HttpRequestData`, `ServiceBusReceivedMessage`, `TimerInfo`) never reach orchestrators.

## Dependency injection

- Keep `Program.cs` simple. Each project has one `ServiceCollectionExtensions` (`AddLib`, `AddDal`).

```csharp
var builder = FunctionsApplication.CreateBuilder(args);
builder.ConfigureFunctionsWebApplication();
builder.Services
    .AddLib(builder.Configuration)
    .AddDal(builder.Configuration);
builder.Build().Run();
```

- Lifetimes: singleton for caches and SDK clients, transient for small stateless helpers, scoped for the rest (orchestrators, services, repositories, factories).
- Inject dependencies, never `new` them.
- Cache with a decorator: `Cached{Name}Repository` wraps `{Name}Repository`. The interface resolves to the cached one, so callers do not know.

## Configuration

- Bind each section to an options class through `IOptions<T>`. Business classes never take raw `IConfiguration`. A hook blocks it; it relies on folders or projects named `App` and `Lib` (or ending in `.App` / `.Lib`).
- One key naming scheme across the app, one section per options class.
- "Make it configurable" means an `appsettings.json` entry and an options property in the same commit. A default only in code does not count.
- `appsettings.{Environment}.json` holds only the differences from the base file.
- Names used in trigger attributes (`%Name%`, `Connection`) must be app settings (`local.settings.json`, Azure app settings). The Functions host does not read them from `appsettings.json`.
- Turn a repeated string literal into a constant right away.

## Data layer

- EF Core. Migrations and the design-time factory live in `App/`. Apply migrations at start-up.
- New migration: `dotnet ef migrations add {Name} --project App`.

## Tests

- xUnit and Moq. Mocks in `readonly` fields.
- A `Create*` method builds the system under test.
- Arrange / Act / Assert.
