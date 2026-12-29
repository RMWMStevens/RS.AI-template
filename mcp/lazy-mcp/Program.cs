// Stands in for a stdio MCP server. It answers the handshake and the tool list from a cache,
// starts the real server on the first tool call, and stops it when no calls come in.
// stdout carries the protocol only. Logging goes to stderr.
using System.Buffers;
using System.ComponentModel;
using System.Diagnostics;
using System.Diagnostics.CodeAnalysis;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Channels;
using Microsoft.Win32.SafeHandles;

namespace LazyMcp;

static class Program
{
    static async Task<int> Main(string[] args)
    {
        if (!Options.TryParse(args, out var options, out var problem))
        {
            Console.Error.WriteLine($"[lazy-mcp] {problem}");
            Console.Error.WriteLine(Options.Usage);
            return 2;
        }

        Log.Name = options.Name;
        var proxy = new Proxy(options, new ClientOutput());
        using var input = new StreamReader(Console.OpenStandardInput(), Wire.Utf8);
        while (ReadLine(input) is { } line)
            proxy.HandleClientLine(line);
        await proxy.ShutdownAsync();
        return 0;
    }

    static string? ReadLine(StreamReader input)
    {
        try { return input.ReadLine(); }
        catch (IOException) { return null; }
    }
}

sealed record Options(string Name, double IdleMinutes, string CacheDir, string[] Command)
{
    public const string Usage =
        "usage: LazyMcp.exe --name <server> [--idle-minutes N] [--cache-dir <dir>] -- <command> [args...]";

    public static bool TryParse(string[] args, [NotNullWhen(true)] out Options? options, out string problem)
    {
        options = null;
        var split = Array.IndexOf(args, "--");
        if (split < 0 || split == args.Length - 1)
        {
            problem = "the server's command is missing: put it after --";
            return false;
        }

        string? name = null;
        var idle = "30";
        var cacheDir = Path.Combine(AppContext.BaseDirectory, "cache");
        for (var i = 0; i < split; i += 2)
        {
            var option = args[i];
            if (option is not ("--name" or "--idle-minutes" or "--cache-dir"))
            {
                problem = $"unknown option {option}";
                return false;
            }
            if (i + 1 >= split)
            {
                problem = $"{option} needs a value";
                return false;
            }

            var value = args[i + 1];
            if (option == "--name") name = value;
            else if (option == "--idle-minutes") idle = value;
            else cacheDir = value;
        }

        if (!double.TryParse(idle, NumberStyles.Float, CultureInfo.InvariantCulture, out var minutes)
            || !double.IsFinite(minutes) || minutes < 0)
            problem = "--idle-minutes must be a number, 0 or more";
        else if (string.IsNullOrWhiteSpace(name))
            problem = "--name is required";
        else if (string.IsNullOrWhiteSpace(cacheDir))
            problem = "--cache-dir needs a value";
        else
        {
            options = new(name, minutes, cacheDir, args[(split + 1)..]);
            problem = "";
        }
        return options is not null;
    }
}

static class Log
{
    public static string Name = "";

    // NEVER pass the server's arguments to this: they can hold credentials.
    public static void Write(string text)
    {
        try { Console.Error.WriteLine($"[lazy-mcp:{Name}] {text.ReplaceLineEndings(" ")}"); }
        catch (IOException) { }
    }
}

// JSON on the wire and on disk. Only the node and writer APIs: the serializer needs reflection.
static class Wire
{
    const int MaxDepth = 512;

    public static readonly Encoding Utf8 = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false);

    // The cache key is built from this output. Changing the escaping drops every cache.
    public static readonly JsonWriterOptions Compact = new()
    {
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
        MaxDepth = MaxDepth,
    };

    public static readonly JsonWriterOptions Indented = Compact with { Indented = true, NewLine = "\n" };

    // A repeated property inside a result passes through, as the server sent it.
    static readonly JsonDocumentOptions Reading = new() { MaxDepth = MaxDepth };

    public static JsonNode? Parse(string text) => JsonNode.Parse(text, documentOptions: Reading);

    // Returns null for a line that needs no handling.
    public static JsonObject? Message(string line, string sender)
    {
        if (string.IsNullOrWhiteSpace(line)) return null;
        try { return Parse(line) as JsonObject; }
        catch (JsonException)
        {
            Log.Write($"dropped a line from the {sender} that is not JSON");
            return null;
        }
    }

    // Returns the JSON followed by a newline.
    public static byte[] Line(JsonNode node, JsonWriterOptions? options = null)
    {
        var buffer = new ArrayBufferWriter<byte>();
        using (var writer = new Utf8JsonWriter(buffer, options ?? Compact))
            node.WriteTo(writer);
        buffer.Write("\n"u8);
        return buffer.WrittenSpan.ToArray();
    }

    // The exact JSON of a value, so the ids 1 and "1" stay apart.
    public static string Exact(JsonNode node) => Utf8.GetString(Line(node));

    public static string? Text(JsonNode? node) =>
        node is JsonValue value && value.TryGetValue(out string? text) ? text : null;
}

static class Rpc
{
    public static JsonObject Result(JsonNode id, JsonNode? result) =>
        new() { ["jsonrpc"] = "2.0", ["id"] = id.DeepClone(), ["result"] = result };

    public static JsonObject Error(JsonNode id, JsonNode code, string message) => new()
    {
        ["jsonrpc"] = "2.0",
        ["id"] = id.DeepClone(),
        ["error"] = new JsonObject { ["code"] = code.DeepClone(), ["message"] = message },
    };

    public static JsonObject Request(long id, string method, JsonNode? parameters)
    {
        var request = new JsonObject { ["jsonrpc"] = "2.0", ["id"] = id, ["method"] = method };
        if (parameters is not null) request["params"] = parameters;
        return request;
    }

    public static JsonObject Notification(string method, JsonNode? parameters = null)
    {
        var notification = new JsonObject { ["jsonrpc"] = "2.0", ["method"] = method };
        if (parameters is not null) notification["params"] = parameters;
        return notification;
    }

    // Returns the result of a response, or throws the error it carries.
    public static JsonNode? ResultOf(JsonObject response)
    {
        if (response["error"] is JsonObject error)
            throw new ServerError(error["code"]?.DeepClone() ?? -32603, Wire.Text(error["message"]) ?? "error");
        return response["result"]?.DeepClone();
    }
}

// The server answered with a JSON-RPC error.
sealed class ServerError(JsonNode code, string message) : Exception(message)
{
    public JsonNode Code { get; } = code;
}

// Anything else that ends a request without an answer: no start, a timeout, an exit.
sealed class ServerFailure(string message) : Exception(message);

sealed class ClientOutput
{
    readonly Stream _stdout = Console.OpenStandardOutput();
    readonly Lock _sync = new();
    bool _closed;

    public void Send(JsonObject message)
    {
        var line = Wire.Line(message);
        lock (_sync)
        {
            if (_closed) return;
            try
            {
                _stdout.Write(line);
                _stdout.Flush();
            }
            catch (IOException) { } // the end of stdin ends the program
        }
    }

    public void Close()
    {
        lock (_sync) _closed = true;
    }
}

sealed record Cached(JsonArray Tools, string? Instructions);

// The tool list of one server command, kept between sessions.
sealed class ToolCache(string directory, string name, string[] command)
{
    readonly string _path = Path.Combine(directory, name + ".json");
    readonly string _key = KeyOf(command);

    // Returns null when there is no usable cache for this command.
    public Cached? Load()
    {
        try
        {
            if (Wire.Parse(File.ReadAllText(_path, Wire.Utf8)) is JsonObject file
                && Wire.Text(file["configKey"]) == _key
                && file["tools"] is JsonArray tools)
                return new((JsonArray)tools.DeepClone(), Wire.Text(file["instructions"]));
        }
        catch (Exception) { } // a missing or damaged cache only costs one server start
        return null;
    }

    public bool Save(Cached content)
    {
        var file = new JsonObject
        {
            ["configKey"] = _key,
            ["savedAt"] = DateTime.UtcNow.ToString("O", CultureInfo.InvariantCulture),
            ["instructions"] = content.Instructions,
            ["tools"] = content.Tools.DeepClone(),
        };
        try
        {
            Directory.CreateDirectory(directory);
            File.WriteAllBytes(_path, Wire.Line(file, Wire.Indented));
            return true;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException
                                      or ArgumentException or NotSupportedException)
        {
            Log.Write($"could not write the tool cache: {e.Message}");
            return false;
        }
    }

    static string KeyOf(string[] command)
    {
        var parts = new JsonArray(command.Select(part => (JsonNode?)JsonValue.Create(part)).ToArray());
        var json = Wire.Line(parts);
        return Convert.ToHexStringLower(SHA256.HashData(json.AsSpan(0, json.Length - 1)));
    }
}

// Answers the client, and decides when the real server runs.
sealed class Proxy
{
    static readonly TimeSpan StartLimit = TimeSpan.FromSeconds(90);
    const string FallbackProtocol = "2025-06-18";
    const double LongestIdleMinutes = 40 * 24 * 60; // Task.Delay takes about 49 days at most

    readonly Options _options;
    readonly ClientOutput _client;
    readonly ToolCache _cache;

    // Guards every field below.
    readonly Lock _gate = new();
    readonly List<ServerRun> _runs = [];
    // Tool calls at a server, by the client's request id.
    readonly Dictionary<string, (ServerRun Run, long Id)> _calls = [];
    // Server requests at the client, by the id the client got.
    readonly Dictionary<long, (ServerRun Run, JsonNode Id)> _asks = [];
    ServerRun? _current;
    Cached? _cached;
    JsonArray? _tools;
    JsonNode? _initializeParams;
    CancellationTokenSource? _idle;
    int _running;
    long _lastServerId;
    long _lastAskId;
    bool _closing;

    public Proxy(Options options, ClientOutput client)
    {
        _options = options;
        _client = client;
        _cache = new(options.CacheDir, options.Name, options.Command);
        _cached = _cache.Load();
        _tools = (JsonArray?)_cached?.Tools.DeepClone();
    }

    public void HandleClientLine(string line)
    {
        if (Wire.Message(line, "client") is not { } message) return;
        try { Dispatch(message); }
        catch (Exception e) { Log.Write($"could not handle a message from the client: {e.Message}"); }
    }

    public async Task ShutdownAsync()
    {
        Log.Write("the client closed the connection");
        _client.Close(); // unfinished requests get no answer
        ServerRun[] runs;
        lock (_gate)
        {
            _closing = true;
            _current = null;
            HaltIdle();
            runs = [.. _runs];
        }
        await Task.WhenAll(runs.Select(run => run.StopAsync()));
    }

    // Runs on the thread that reads the client, so nothing here may wait for the server.
    void Dispatch(JsonObject message)
    {
        if (!message.ContainsKey("method"))
        {
            AnswerServer(message);
            return;
        }

        var method = Wire.Text(message["method"]);
        if (method == "notifications/cancelled")
        {
            Cancel(message["params"]);
            return;
        }
        if (message["id"] is not { } id) return;

        switch (method)
        {
            case "initialize":
                Initialize(id, message["params"]);
                break;
            case "ping":
                Reply(id, new JsonObject());
                break;
            case "tools/list":
                _ = ListToolsAsync(id.DeepClone());
                break;
            case "tools/call":
                _ = CallToolAsync(id.DeepClone(), message["params"]?.DeepClone());
                break;
            case "resources/list":
                Reply(id, new JsonObject { ["resources"] = new JsonArray() });
                break;
            case "resources/templates/list":
                Reply(id, new JsonObject { ["resourceTemplates"] = new JsonArray() });
                break;
            case "prompts/list":
                Reply(id, new JsonObject { ["prompts"] = new JsonArray() });
                break;
            default:
                _client.Send(Rpc.Error(id, -32601, $"Method not found: {method}"));
                break;
        }
    }

    void Reply(JsonNode id, JsonNode? result) => _client.Send(Rpc.Result(id, result));

    void Initialize(JsonNode id, JsonNode? parameters)
    {
        Cached? cached;
        lock (_gate)
        {
            _initializeParams = parameters?.DeepClone();
            cached = _cached;
        }

        var result = new JsonObject
        {
            ["protocolVersion"] = Wire.Text((parameters as JsonObject)?["protocolVersion"]) ?? FallbackProtocol,
            ["capabilities"] = new JsonObject { ["tools"] = new JsonObject { ["listChanged"] = true } },
            ["serverInfo"] = new JsonObject { ["name"] = _options.Name, ["version"] = "lazy-mcp" },
        };
        if (cached?.Instructions is { } instructions) result["instructions"] = instructions;
        Reply(id, result);
        Log.Write(cached is null
            ? "answered initialize, no cache yet"
            : $"answered initialize, {cached.Tools.Count} tools cached");
    }

    async Task ListToolsAsync(JsonNode id)
    {
        try
        {
            if (CopyTools() is not { } tools)
            {
                await EnsureServerAsync();
                tools = CopyTools()!;
            }
            Reply(id, new JsonObject { ["tools"] = tools });
            lock (_gate)
            {
                if (_running == 0) RestartIdle();
            }
        }
        catch (OperationCanceledException) { } // shutting down
        catch (Exception e)
        {
            _client.Send(Rpc.Error(id, -32603, $"{_options.Name}: {e.Message}"));
        }
    }

    JsonArray? CopyTools()
    {
        lock (_gate) return (JsonArray?)_tools?.DeepClone();
    }

    async Task CallToolAsync(JsonNode id, JsonNode? parameters)
    {
        var key = Wire.Exact(id);
        lock (_gate)
        {
            _running++;
            HaltIdle();
        }

        long sent = 0;
        try
        {
            var run = await EnsureServerAsync();
            Task<JsonObject> reply;
            lock (_gate)
            {
                sent = NextServerId();
                _calls[key] = (run, sent);
                reply = run.RequestAsync(sent, "tools/call", parameters);
            }
            Reply(id, Rpc.ResultOf(await reply));
        }
        catch (OperationCanceledException) { } // cancelled: the client expects no answer
        catch (ServerError e)
        {
            _client.Send(Rpc.Error(id, e.Code, e.Message));
        }
        catch (Exception e)
        {
            var text = new JsonObject { ["type"] = "text", ["text"] = $"{_options.Name}: {e.Message}" };
            Reply(id, new JsonObject { ["content"] = new JsonArray((JsonNode)text), ["isError"] = true });
        }
        finally
        {
            lock (_gate)
            {
                if (_calls.TryGetValue(key, out var call) && call.Id == sent) _calls.Remove(key);
                if (--_running == 0) RestartIdle();
            }
        }
    }

    // A cancelled call gets no reply from the server, so stop waiting here.
    // Else it counts as running forever and the server never idles out.
    void Cancel(JsonNode? parameters)
    {
        if (parameters is not JsonObject given || given["requestId"] is not { } requestId) return;
        var key = Wire.Exact(requestId);
        lock (_gate)
        {
            if (!_calls.TryGetValue(key, out var call) || !call.Run.Abandon(call.Id)) return;
            _calls.Remove(key);
            var forwarded = (JsonObject)given.DeepClone();
            forwarded["requestId"] = call.Id;
            call.Run.Post(Rpc.Notification("notifications/cancelled", forwarded));
        }
    }

    // The client's answer to a server request goes to the run that asked, under its own id.
    void AnswerServer(JsonObject message)
    {
        if (message["id"] is not JsonValue value || !value.TryGetValue(out long id)) return;
        (ServerRun Run, JsonNode Id) ask;
        lock (_gate)
        {
            if (!_asks.Remove(id, out ask)) return;
        }

        var answer = new JsonObject { ["jsonrpc"] = "2.0", ["id"] = ask.Id };
        if (message["error"] is JsonObject error) answer["error"] = error.DeepClone();
        else answer["result"] = message["result"]?.DeepClone();
        ask.Run.Post(answer);
    }

    long NextServerId() => Interlocked.Increment(ref _lastServerId);

    // All callers share the current run, and with it the outcome of its start.
    Task<ServerRun> EnsureServerAsync()
    {
        lock (_gate)
        {
            if (_closing) return Task.FromCanceled<ServerRun>(new CancellationToken(canceled: true));
            if (_current is { } current) return current.Started!;

            var run = new ServerRun(OnServerMessage, Forget);
            _runs.RemoveAll(old => old.IsStopped);
            _runs.Add(run);
            _current = run;
            return run.Started = StartAsync(run);
        }
    }

    async Task<ServerRun> StartAsync(ServerRun run)
    {
        await Task.Yield(); // the caller holds the lock and may be the thread that reads the client
        var watch = Stopwatch.StartNew();
        using var limit = new CancellationTokenSource(StartLimit);
        try
        {
            Log.Write("starting the server");
            run.Launch(_options.Command);

            JsonNode parameters;
            lock (_gate) parameters = _initializeParams?.DeepClone() ?? OwnInitializeParams();
            var initialized = Rpc.ResultOf(
                await run.RequestAsync(NextServerId(), "initialize", parameters).WaitAsync(limit.Token));
            run.Post(Rpc.Notification("notifications/initialized"));

            var tools = await ReadToolsAsync(run, limit.Token);
            var count = tools.Count;
            Adopt(tools, Wire.Text((initialized as JsonObject)?["instructions"]));
            var seconds = watch.Elapsed.TotalSeconds.ToString("0.0", CultureInfo.InvariantCulture);
            Log.Write($"server ready after {seconds} s with {count} tools");
            return run;
        }
        catch (Exception e)
        {
            var reason = e is OperationCanceledException && limit.IsCancellationRequested
                ? $"the server did not answer within {StartLimit.TotalSeconds} s"
                : e.Message;
            Log.Write($"server start failed: {ForLog(e, reason)}");
            Forget(run); // the next request tries again
            await run.StopAsync();
            if (e is ServerError) throw;
            throw new ServerFailure(reason);
        }
    }

    // A server's own error text can quote its arguments, so it stays out of the log.
    static string ForLog(Exception e, string reason) => e is ServerError ? "it answered with an error" : reason;

    static JsonObject OwnInitializeParams() => new()
    {
        ["protocolVersion"] = FallbackProtocol,
        ["capabilities"] = new JsonObject(),
        ["clientInfo"] = new JsonObject { ["name"] = "lazy-mcp", ["version"] = "1" },
    };

    async Task<JsonArray> ReadToolsAsync(ServerRun run, CancellationToken limit)
    {
        var tools = new JsonArray();
        string? cursor = null;
        do
        {
            var parameters = new JsonObject();
            if (cursor is not null) parameters["cursor"] = cursor;
            var page = Rpc.ResultOf(
                await run.RequestAsync(NextServerId(), "tools/list", parameters).WaitAsync(limit)) as JsonObject;
            if (page?["tools"] is not JsonArray items)
                throw new ServerFailure("the server's answer to tools/list holds no tools");
            foreach (var tool in items)
                tools.Add(tool?.DeepClone());
            cursor = Wire.Text(page["nextCursor"]);
        }
        while (cursor is not null);
        return tools;
    }

    // After a start: bring the cache and the list the client has up to date.
    void Adopt(JsonArray tools, string? instructions)
    {
        bool changed;
        lock (_gate)
        {
            if (_cached is null
                || _cached.Instructions != instructions
                || !JsonNode.DeepEquals(_cached.Tools, tools))
            {
                var fresh = new Cached((JsonArray)tools.DeepClone(), instructions);
                if (_cache.Save(fresh)) _cached = fresh;
            }
            changed = _tools is not null && !JsonNode.DeepEquals(_tools, tools);
            _tools = tools;
        }
        if (changed) AnnounceTools();
    }

    void AnnounceTools() => _client.Send(Rpc.Notification("notifications/tools/list_changed"));

    // Runs on the thread that reads the server, which keeps its messages in order.
    void OnServerMessage(ServerRun run, JsonObject message)
    {
        if (message["id"] is { } original)
        {
            long id;
            lock (_gate)
            {
                id = ++_lastAskId;
                _asks[id] = (run, original.DeepClone());
            }
            message["id"] = id;
            _client.Send(message);
            return;
        }

        switch (Wire.Text(message["method"]))
        {
            case "notifications/progress":
            case "notifications/message":
                _client.Send(message);
                break;
            case "notifications/tools/list_changed":
                run.Reloaded = ReloadToolsAsync(run, run.Reloaded);
                break;
        }
    }

    // One reload at a time, so the newest list wins. It is not cached.
    async Task ReloadToolsAsync(ServerRun run, Task previous)
    {
        await previous;
        try
        {
            Task<ServerRun> started;
            lock (_gate) started = run.Started!;
            await started;
            using var limit = new CancellationTokenSource(StartLimit);
            var tools = await ReadToolsAsync(run, limit.Token);
            lock (_gate)
            {
                if (_current != run) return;
                _tools = tools;
            }
            AnnounceTools();
        }
        catch (Exception e)
        {
            Log.Write($"could not reload the tool list: {ForLog(e, e.Message)}");
        }
    }

    // A run that failed or ended is not reused, and its questions to the client are dropped.
    void Forget(ServerRun run)
    {
        lock (_gate)
        {
            if (_current == run) _current = null;
            foreach (var id in _asks.Where(ask => ask.Value.Run == run).Select(ask => ask.Key).ToList())
                _asks.Remove(id);
        }
    }

    // Call with the lock held.
    void HaltIdle()
    {
        _idle?.Cancel();
        _idle = null;
    }

    // Call with the lock held.
    void RestartIdle()
    {
        HaltIdle();
        if (_options.IdleMinutes <= 0 || _closing) return;
        _idle = new CancellationTokenSource();
        _ = StopWhenIdleAsync(_idle.Token);
    }

    async Task StopWhenIdleAsync(CancellationToken halted)
    {
        try
        {
            await Task.Delay(TimeSpan.FromMinutes(Math.Min(_options.IdleMinutes, LongestIdleMinutes)), halted);
        }
        catch (OperationCanceledException) { return; }

        ServerRun run;
        lock (_gate)
        {
            // A server that is still starting has a request waiting for it.
            if (halted.IsCancellationRequested || _running > 0
                || _current is not { Started.IsCompletedSuccessfully: true } idle)
                return;
            run = idle;
            _current = null; // a call from here on starts a new server
        }
        Log.Write($"no tool call for {_options.IdleMinutes.ToString(CultureInfo.InvariantCulture)} min, "
                  + "stopping the server");
        await run.StopAsync();
    }
}

// One run of the real server: its process, its job and the requests sent to it.
sealed class ServerRun(Action<ServerRun, JsonObject> onMessage, Action<ServerRun> onGone)
{
    static readonly TimeSpan ExitWait = TimeSpan.FromSeconds(3);
    static readonly TimeSpan DrainWait = TimeSpan.FromSeconds(2);

    readonly Lock _sync = new();
    readonly Dictionary<long, TaskCompletionSource<JsonObject>> _waiting = [];
    // A server that does not read its input must not block whoever sends.
    readonly Channel<byte[]> _outbox = Channel.CreateUnbounded<byte[]>();
    Process? _process;
    KillOnCloseJob? _job;
    Task _reading = Task.CompletedTask;
    Task? _stopping;
    string? _gone;

    public Task<ServerRun>? Started { get; set; }
    public Task Reloaded { get; set; } = Task.CompletedTask;

    public bool IsStopped
    {
        get { lock (_sync) return _stopping is { IsCompleted: true }; }
    }

    public void Launch(string[] command)
    {
        // No shell: the arguments arrive as they are. stderr is not redirected, so it goes to ours.
        var info = new ProcessStartInfo(command[0])
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            StandardInputEncoding = Wire.Utf8,
            StandardOutputEncoding = Wire.Utf8,
        };
        foreach (var argument in command.AsSpan(1))
            info.ArgumentList.Add(argument);

        lock (_sync)
        {
            if (_stopping is not null) throw new ServerFailure("the server was stopped before it started");
            Process process;
            try { process = Process.Start(info)!; }
            catch (Win32Exception e)
            {
                var why = new Win32Exception(e.NativeErrorCode).Message;
                throw new ServerFailure($"could not start '{command[0]}': {why}");
            }
            _process = process;
            _job = KillOnCloseJob.TryAssign(process);
            _ = Task.Run(() => WriteAsync(process));
            _reading = Task.Run(() => ReadAsync(process));
            _ = Task.Run(() => WatchExitAsync(process));
        }
    }

    public Task<JsonObject> RequestAsync(long id, string method, JsonNode? parameters)
    {
        var reply = new TaskCompletionSource<JsonObject>(TaskCreationOptions.RunContinuationsAsynchronously);
        lock (_sync)
        {
            if (_gone is not null) return Task.FromException<JsonObject>(Stopped(_gone));
            _waiting[id] = reply;
        }
        Post(Rpc.Request(id, method, parameters));
        return reply.Task;
    }

    // Returns false when the request is already answered or failed.
    public bool Abandon(long id)
    {
        TaskCompletionSource<JsonObject>? reply;
        lock (_sync)
        {
            if (!_waiting.Remove(id, out reply)) return false;
        }
        reply.TrySetCanceled();
        return true;
    }

    public void Post(JsonObject message) => _outbox.Writer.TryWrite(Wire.Line(message));

    // Safe to call more than once: every caller gets the same stop.
    public Task StopAsync()
    {
        lock (_sync) return _stopping ??= Task.Run(StopOnceAsync);
    }

    async Task StopOnceAsync()
    {
        _outbox.Writer.TryComplete(); // the writer then closes the server's stdin
        Process? process;
        lock (_sync) process = _process;
        if (process is not null)
        {
            await WaitForExitAsync(process, ExitWait);
            if (_job is not null) _job.Dispose();
            else KillTree(process);
            await Task.WhenAny(_reading, Task.Delay(DrainWait));
        }
        Gone("it was stopped");
    }

    async Task WriteAsync(Process process)
    {
        try
        {
            var stdin = process.StandardInput.BaseStream;
            await foreach (var line in _outbox.Reader.ReadAllAsync())
            {
                await stdin.WriteAsync(line);
                await stdin.FlushAsync();
            }
            process.StandardInput.Close();
        }
        catch (Exception e) when (e is IOException or ObjectDisposedException)
        {
            Log.Write($"could not write to the server: {e.Message}");
            _ = StopAsync(); // a server that takes no input cannot answer
        }
    }

    async Task ReadAsync(Process process)
    {
        string? problem = null;
        try
        {
            while (await process.StandardOutput.ReadLineAsync() is { } line)
            {
                if (Wire.Message(line, "server") is not { } message) continue;
                try { Receive(message); }
                catch (Exception e) { Log.Write($"could not handle a message from the server: {e.Message}"); }
            }
        }
        catch (Exception e)
        {
            problem = $"reading its output failed: {e.Message}";
        }

        await WaitForExitAsync(process, DrainWait);
        Gone(problem ?? (process.HasExited ? $"exit code {process.ExitCode}" : "its output closed"));
        _ = StopAsync(); // closes the job, which ends what the server left behind
    }

    // A child of the server can hold the output open after the server exits.
    // Stopping closes the job, which ends that child.
    async Task WatchExitAsync(Process process)
    {
        await process.WaitForExitAsync();
        if (await Task.WhenAny(_reading, Task.Delay(DrainWait)) != _reading)
            await StopAsync();
    }

    void Receive(JsonObject message)
    {
        if (message.ContainsKey("method"))
        {
            onMessage(this, message);
            return;
        }
        if (message["id"] is not JsonValue value || !value.TryGetValue(out long id)) return;
        TaskCompletionSource<JsonObject>? reply;
        lock (_sync) _waiting.Remove(id, out reply);
        reply?.TrySetResult(message);
    }

    void Gone(string reason)
    {
        onGone(this); // before the requests fail, so that a retry gets a new run
        TaskCompletionSource<JsonObject>[] waiting;
        bool launched;
        lock (_sync)
        {
            if (_gone is not null) return;
            _gone = reason;
            launched = _process is not null;
            waiting = [.. _waiting.Values];
            _waiting.Clear();
        }
        if (launched) Log.Write($"server stopped ({reason})");
        foreach (var reply in waiting)
            reply.TrySetException(Stopped(reason));
    }

    static ServerFailure Stopped(string reason) => new($"the server stopped ({reason})");

    static async Task WaitForExitAsync(Process process, TimeSpan limit)
    {
        try { await process.WaitForExitAsync().WaitAsync(limit); }
        catch (TimeoutException) { }
    }

    static void KillTree(Process process)
    {
        try
        {
            if (!process.HasExited) process.Kill(entireProcessTree: true);
        }
        catch (Exception e) when (e is InvalidOperationException or Win32Exception or AggregateException) { }
    }
}

// Windows ends every process in a job when the last handle to it closes,
// also when this wrapper is killed.
sealed class KillOnCloseJob : IDisposable
{
    const int ExtendedLimitClass = 9;
    const uint KillOnJobClose = 0x2000;

    readonly SafeFileHandle _handle;

    KillOnCloseJob(SafeFileHandle handle) => _handle = handle;

    public static KillOnCloseJob? TryAssign(Process process)
    {
        // No security attributes: the handle is not inherited, so ours stays the only one.
        var handle = new SafeFileHandle(CreateJobObjectW(IntPtr.Zero, null), ownsHandle: true);
        var limits = new ExtendedLimits { Basic = { LimitFlags = KillOnJobClose } };
        if (!handle.IsInvalid
            && SetInformationJobObject(handle, ExtendedLimitClass, ref limits, Marshal.SizeOf<ExtendedLimits>())
            && AssignProcessToJobObject(handle, process.SafeHandle))
            return new(handle);

        var error = Marshal.GetLastPInvokeError();
        handle.Dispose();
        Log.Write($"could not set up a job object (error {error}): the server's own child processes may survive");
        return null;
    }

    public void Dispose() => _handle.Dispose();

    // The layouts below are Windows' own. Keep every field and its order.
    [StructLayout(LayoutKind.Sequential)]
    struct BasicLimits
    {
        public long PerProcessUserTimeLimit;
        public long PerJobUserTimeLimit;
        public uint LimitFlags;
        public nuint MinimumWorkingSetSize;
        public nuint MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public nuint Affinity;
        public uint PriorityClass;
        public uint SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct IoCounters
    {
        public ulong ReadOperations, WriteOperations, OtherOperations;
        public ulong ReadBytes, WriteBytes, OtherBytes;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct ExtendedLimits
    {
        public BasicLimits Basic;
        public IoCounters Io;
        public nuint ProcessMemoryLimit;
        public nuint JobMemoryLimit;
        public nuint PeakProcessMemoryUsed;
        public nuint PeakJobMemoryUsed;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    static extern IntPtr CreateJobObjectW(IntPtr attributes, string? name);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool SetInformationJobObject(SafeFileHandle job, int infoClass, ref ExtendedLimits info, int length);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool AssignProcessToJobObject(SafeFileHandle job, SafeProcessHandle process);
}
