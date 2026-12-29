---
paths:
  - "**/*.py"
  - "**/scripts/**/*.cs"
  - "**/tools/**/*.cs"
  - "**/*.ps1"
  - "**/*.sh"
---
# Scripts: which language

- For scripts you write, pick the language by the job without asking.
- Editing an existing script that clearly belongs in the C# case: rewrite it. If other people or tools run it, only offer in one line, since a rewrite changes how they run it.

## Python (single process)

- For hooks, scripts done within about a minute, and loops that wait on I/O. It starts fastest and uses the least memory.
- Many HTTP requests: a thread pool that reuses connections, one `http.client.HTTPSConnection` per thread. `urllib.request.urlopen` does a new TLS handshake every time.
- A reused connection drops: retry a read once on a new connection. Never retry a write automatically.
- No `multiprocessing` pool: it costs more CPU and memory than threads for this work.

## C# file-based app

- For jobs where Python would take over about a minute to parse or hash many items. Python uses one core; C# needs a fraction of the CPU and is several times faster, with moderate memory.
- One file. Needs the .NET 10 SDK. Run: `DOTNET_GCConserveMemory=9 dotnet run -c Release job.cs`
- Start the file with `#:property PublishAot=false`, else `JsonSerializer` is disabled in file-based apps.
- Base library only (`HttpClient`, `System.Text.Json`). No `#:package`.
- At most 8 items in parallel (`Parallel.ForEachAsync`, `MaxDegreeOfParallelism = 8`). Each item in flight holds memory, and the GC setting returns memory sooner. Above 8, memory grows faster than speed.
- No NativeAOT: for a one-off run, publishing costs more than it saves.
- Speed beats memory within reason: about 200 MB is fine for a several-times speed-up, 500 MB is not.
- Not for short scripts: `dotnet run` on an already built file starts in about 0.6 s, Python in about 0.3 s.
