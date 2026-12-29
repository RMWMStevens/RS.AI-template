# MCP servers

The setup needs no MCP server. Read this page when a project of yours does.

## First look for a command-line tool

Try a CLI such as `gh`, `az` or `dotnet` before an MCP server. A CLI costs nothing until Claude runs it: no extra process per session, nothing to configure and no tool list.

An MCP server is worth it only when no good CLI does the job, or when the server gives clearly better access. Examples are driving a live browser and searching documentation.

## Why a wrapper

A stdio server is an MCP server that runs as a local program. Claude Code starts every enabled one when a session opens, in every open session. It has no option to start a server on first use. Claude cannot use a disabled server until you enable it through `/mcp`.

LazyMcp, the small wrapper in `mcp/`, sits between Claude Code and the server:

- It answers the MCP handshake and the tool list request from a cache. So every session has the tools at nearly no cost.
- It starts the real server on the first tool call.
- It stops the server after some minutes without calls.
- It runs the server inside a Windows job object. Stopping the server also ends every process the server started.
- It passes these on to Claude Code: elicitation (consent prompts and pickers), progress and log messages, and cancellation of calls.

Its limits:

- Windows only.
- The real command must be `node` or an `.exe`. It starts without a shell, so `npx` and `.cmd` shims do not work.
- It passes on tools only. Claude does not see a server's prompts and resources.

If the autopilot is set to use no plan doc (`planDoc` false), its stage chats start with no MCP servers at all (`docs/autopilot.md`). Any check such a chat does must use a CLI or a script.

## What it saves and costs

- **Memory:** an idle wrapper is small next to a running server, which matters because each open session has its own.
- **Delay:** the first call after an idle stop waits for the server to start, and longer from a cold disk.
- **Context:** Claude Code loads MCP tools on demand (deferred), so only the tool names take context until a tool is used. The wrapper serves the same tool list, so this stays true.

## Add a server

In the commands below, `{MCPs}` is the folder named `MCPs` next to this repo's folder, written with forward slashes. For a repo at `C:/Dev/RS.AI` it is `C:/Dev/MCPs`.

### 1. Install the prerequisites

- For a Node server, Node LTS: `winget install OpenJS.NodeJS.LTS`
- To build the wrapper, the .NET 10 SDK: `winget install Microsoft.DotNet.SDK.10`
- To build the wrapper, also the Visual Studio C++ build tools. The wrapper is NativeAOT (.NET compiled ahead of time to native code), which needs the Windows linker.

### 2. Build the wrapper

```
python mcp/build-lazy-mcp.py
```

If it reports that the C++ tools are missing, run it with `--install-cpp-tools`. That downloads several GB and needs admin rights. The script tests the build and installs it in `{MCPs}/lazy-mcp/`.

### 3. Install the server locally

Do not start the server with `npx`. `npx -y` asks the npm registry at every start. On one Windows PC, a start took about 23 s through `npx` and about 1 s from a local install. All servers share one 30 s connection window in Claude Code, so with several sessions open they can all time out at once.

1. Make the folder `{MCPs}/{name}-mcp`.
2. Add a `package.json` that pins one exact version:

   ```json
   { "private": true, "dependencies": { "{package}": "{exact version}" } }
   ```

3. Run `npm install` in that folder.

An upgrade is then your own choice: change the version and run `npm install` again.

### 4. Register it behind the wrapper

For all projects (user scope):

```
claude mcp add --scope user {name} -- "{MCPs}/lazy-mcp/LazyMcp.exe" --name {name} --idle-minutes 5 -- node "{MCPs}/{name}-mcp/node_modules/{package}/{entry}" {server args}
```

`{entry}` is the server's start script inside its package.

For one project only, put the same command and arguments (`command`, `args`) in that project's `.mcp.json`. Keep secrets out of that file: write `${VAR}` and set the variable on the PC.

### 5. Check it

1. Run `python mcp/test-lazy-mcp.py`. It runs 12 checks on the wrapper against a fake server.
2. Start a new session. `/mcp` lists your server as connected.
3. Use one of its tools. That first call starts the real process.

The wrapper writes to Claude Code's MCP log. It never logs the server's arguments.

## Example: a browser for page checks

Make `{MCPs}/playwright-mcp` with a `package.json` that pins `@playwright/mcp`, run `npm install` there, then:

```
claude mcp add --scope user playwright -- "{MCPs}/lazy-mcp/LazyMcp.exe" --name playwright --idle-minutes 5 -- node "{MCPs}/playwright-mcp/node_modules/@playwright/mcp/cli.js"
```

## Remote servers

A remote (HTTP) server needs no wrapper, because nothing runs on your PC. An example with a public documentation server:

```
claude mcp add --scope user --transport http mslearn https://learn.microsoft.com/api/mcp
```

## Upkeep

**Upgrade a server.** Change the pinned version, run `npm install`, then delete `{MCPs}/lazy-mcp/cache/{name}.json`. The registration command stays the same, so without the delete you get the old tool list until the real server has started once.

**Upgrade the wrapper.** After you pull changes under `mcp/lazy-mcp/`, run `python mcp/build-lazy-mcp.py` again. With `--check` it only reports and builds nothing. Open sessions keep the old build until you close them. A later run removes the leftover `.old` files.

**Idle timeout.** `--idle-minutes 5` keeps memory low when many sessions are open. `--idle-minutes 0` never stops the server. Without the flag, the wrapper waits 30 minutes.
