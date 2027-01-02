# Windows

## Paths and backslashes on Windows
- Write Windows paths with forward slashes in notes and commands: a backslash gets dropped or read as an escape.
- A backslash escape in a tool call can arrive decoded (a backslash, then `u002B`, arrived as a plain `+`). Build a literal backslash in a script with `chr(92)`, then check the stored text.
- Git Bash turns an argument that starts with `/` into a Windows path (`/subscriptions/abc` became `C:/Program Files/Git/subscriptions/abc`): set `MSYS_NO_PATHCONV=1` for that command. Put only `cygpath -u` paths on `PATH`: a `C:` colon splits the entry, so a test's stand-in program is skipped and the real one runs.
- Git Bash has no time-zone data, so `TZ=…` and the zone label of `date` are wrong. Convert a UTC time with `powershell.exe -NoProfile -Command`: `[TimeZoneInfo]::ConvertTimeBySystemTimeZoneId([DateTime]::Parse('2026-12-09T12:00:00Z').ToUniversalTime(), '{Windows time zone id}')`.
