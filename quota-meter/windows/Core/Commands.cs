using System.Diagnostics;
using System.Text;
using System.Text.Json;

namespace AiQuota;

public sealed record ToolCommand(string Executable, string[] Prefix)
{
    internal ProcessStartInfo StartInfo(IEnumerable<string> arguments, bool redirectInput)
    {
        var info = new ProcessStartInfo(Executable)
        {
            WorkingDirectory = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
            CreateNoWindow = true,
            UseShellExecute = false,
            RedirectStandardInput = redirectInput,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8
        };
        if (redirectInput) info.StandardInputEncoding = new UTF8Encoding(false);
        foreach (var argument in Prefix.Concat(arguments)) info.ArgumentList.Add(argument);
        return info;
    }

    public static ToolCommand? FindCodex()
    {
        var local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        var path = FindExecutable("codex", Path.Combine(local, "Programs", "OpenAI", "Codex", "bin", "codex.exe"));
        if (path != null) return new(path, []);
        if (!OperatingSystem.IsWindows()) return null;
        var npm = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "npm",
            "node_modules", "@openai", "codex", "bin", "codex.js");
        return File.Exists(npm) && FindExecutable("node") is { } node ? new(node, [npm]) : null;
    }

    public static ToolCommand? FindAgy()
    {
        var local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        var home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        var path = FindExecutable("agy",
            Path.Combine(local, "agy", "bin", "agy.exe"),
            Path.Combine(home, ".gemini", "antigravity-cli", "bin", "agy.exe"),
            Path.Combine(home, ".local", "bin", "agy"));
        return path is null ? null : new(path, []);
    }

    private static string? FindExecutable(string name, params string[] fallbacks)
    {
        var filename = OperatingSystem.IsWindows() ? name + ".exe" : name;
        var path = (Environment.GetEnvironmentVariable("PATH") ?? "").Split(Path.PathSeparator)
            .Select(item => item.Trim().Trim('"')).Where(Path.IsPathFullyQualified)
            .Select(item => Path.Combine(item, filename));
        return path.Concat(fallbacks).FirstOrDefault(File.Exists);
    }
}

public sealed record CommandResult(int ExitCode, string Output, string Error);

public static class ToolProcess
{
    public static async Task<CommandResult> RunAsync(ToolCommand tool, string[] arguments, TimeSpan timeout)
    {
        using var deadline = new CancellationTokenSource(timeout);
        using var process = Process.Start(tool.StartInfo(arguments, false)) ?? throw new IOException("Failed to start CLI.");
        try
        {
            var output = ReadOutputAsync(process.StandardOutput, deadline.Token);
            var error = ReadOutputAsync(process.StandardError, deadline.Token);
            await Task.WhenAll(output, error, process.WaitForExitAsync(deadline.Token));
            return new(process.ExitCode, output.Result, error.Result);
        }
        finally
        {
            Stop(process);
        }
    }

    private static async Task<string> ReadOutputAsync(StreamReader reader, CancellationToken cancellation)
    {
        var result = new StringBuilder();
        var buffer = new char[4096];
        int length;
        while ((length = await reader.ReadAsync(buffer, cancellation)) > 0)
        {
            if (result.Length + length > 1_048_576) throw new IOException("CLI output exceeded the size limit.");
            result.Append(buffer, 0, length);
        }
        return result.ToString();
    }

    internal static void Stop(Process process)
    {
        try { if (!process.HasExited) process.Kill(entireProcessTree: true); }
        catch (InvalidOperationException) { }
        catch (System.ComponentModel.Win32Exception) { }
    }
}

public sealed class CodexConnection : IAsyncDisposable
{
    private readonly Process process;
    private readonly CancellationTokenSource deadline = new(TimeSpan.FromSeconds(16));
    private readonly Task stderr;
    private int nextId;

    private CodexConnection(Process process)
    {
        this.process = process;
        stderr = process.StandardError.BaseStream.CopyToAsync(Stream.Null, deadline.Token);
    }

    public static async Task<CodexConnection> StartAsync(ToolCommand tool)
    {
        var process = Process.Start(tool.StartInfo(["app-server"], true)) ?? throw new IOException("App Server failed to start.");
        var connection = new CodexConnection(process);
        try
        {
            await connection.RequestAsync("initialize", new
            {
                clientInfo = new { name = "ai_quota_windows", title = "AI 额度", version = "1.0" }
            });
            await connection.SendAsync(new { method = "initialized" });
            return connection;
        }
        catch
        {
            await connection.DisposeAsync();
            throw;
        }
    }

    public async Task<JsonElement> RequestAsync(string method, object? parameters = null)
    {
        var id = ++nextId;
        if (parameters is null) await SendAsync(new { id, method });
        else await SendAsync(new { id, method, @params = parameters });
        while (await process.StandardOutput.ReadLineAsync(deadline.Token) is { } line)
        {
            if (line.Length > 2_097_152) throw new IOException("App Server response exceeded the size limit.");
            using var message = JsonDocument.Parse(line);
            if (message.RootElement.Field("id").Number() != id) continue;
            var result = message.RootElement.Field("result");
            if (result.ValueKind == JsonValueKind.Undefined) throw new IOException("App Server rejected the request.");
            return result.Clone();
        }
        throw new IOException("App Server disconnected.");
    }

    private async Task SendAsync(object message)
    {
        await process.StandardInput.WriteLineAsync(JsonSerializer.Serialize(message).AsMemory(), deadline.Token);
        await process.StandardInput.FlushAsync(deadline.Token);
    }

    public async ValueTask DisposeAsync()
    {
        ToolProcess.Stop(process);
        await deadline.CancelAsync();
        try { await stderr; }
        catch (OperationCanceledException) { }
        catch (IOException) { }
        finally
        {
            process.Dispose();
            deadline.Dispose();
        }
    }
}
