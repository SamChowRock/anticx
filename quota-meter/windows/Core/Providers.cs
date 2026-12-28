using System.Diagnostics;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;

namespace AiQuota;

public sealed record CodexData(QuotaReport Quota, ModelCatalog Models);
public sealed record AgyData(QuotaReport Quota, ModelCatalog Gemini, ModelCatalog Antigravity);

public static class Codex
{
    public static async Task<CodexData> ReadAsync(ToolCommand? tool)
    {
        if (tool is null) return new(QuotaReport.Unavailable("请安装并登录本机 Windows Codex CLI。"),
            ModelCatalog.Unavailable("找不到 Codex CLI。"));
        var quota = QuotaReport.Unavailable("暂时无法读取 Codex 额度。");
        var models = ModelCatalog.Unavailable("暂时无法读取 Codex 模型。");
        try
        {
            await using var server = await CodexConnection.StartAsync(tool);
            try { quota = QuotaParsers.Codex(await server.RequestAsync("account/rateLimits/read"), DateTimeOffset.UtcNow); }
            catch (IOException) { }

            var options = new Dictionary<string, ModelOption>(StringComparer.Ordinal);
            var cursors = new HashSet<string>(StringComparer.Ordinal);
            string? cursor = null, recommended = null;
            do
            {
                var page = await server.RequestAsync("model/list", new { limit = 50, includeHidden = false, cursor });
                foreach (var entry in page.Field("data").Items())
                {
                    if (entry.Field("hidden").ValueKind == JsonValueKind.True || entry.Field("model").Text() is not { } id)
                        continue;
                    var efforts = entry.Field("supportedReasoningEfforts").Items()
                        .Select(item => item.Field("reasoningEffort").Text())
                        .OfType<string>().Distinct().Select(effort => new Effort(effort, effort)).ToArray();
                    options.TryAdd(id, new(id, entry.Field("displayName").Text() ?? id,
                        efforts, entry.Field("defaultReasoningEffort").Text()));
                    if (entry.Field("isDefault").ValueKind == JsonValueKind.True) recommended = id;
                }
                cursor = page.Field("nextCursor").Text();
                if (cursor != null && !cursors.Add(cursor)) throw new IOException("Repeated model list page.");
            } while (cursor != null);

            var config = (await server.RequestAsync("config/read", new { includeLayers = false })).Field("config");
            var model = config.Field("model").Text() ?? recommended;
            var effort = model is not null && options.TryGetValue(model, out var current)
                ? current.ChooseEffort(config.Field("model_reasoning_effort").Text())?.Id : null;
            models = new(options.Values.ToArray(), new(model, effort),
                options.Count == 0 ? "当前账号没有可读的 Codex 模型。" : null);
        }
        catch (Exception error) when (Expected(error)) { }
        return new(quota, models);
    }

    public static async Task SaveAsync(ToolCommand tool, ModelOption model, Effort? effort)
    {
        await using var server = await CodexConnection.StartAsync(tool);
        var edits = new List<object> { new { keyPath = "model", value = model.Id, mergeStrategy = "replace" } };
        if (effort != null) edits.Add(new { keyPath = "model_reasoning_effort", value = effort.Argument, mergeStrategy = "replace" });
        await server.RequestAsync("config/batchWrite", new { edits });
    }

    public static bool Expected(Exception error) => error is IOException or UnauthorizedAccessException
        or OperationCanceledException or JsonException or System.ComponentModel.Win32Exception;
}

public sealed class Preferences
{
    public string DirectoryPath { get; }

    public Preferences(string? directory = null) => DirectoryPath = directory
        ?? (Environment.GetEnvironmentVariable("ANTICX_PREFERENCES_DIR") is { Length: > 0 } envDir ? envDir : null)
        ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "AI Quota Meter");

    private string ModelPath(Provider provider) => Path.Combine(DirectoryPath,
        provider == Provider.Gemini ? "gemini-model" : "antigravity-model");

    private string AutoOrchestrationPath => Path.Combine(DirectoryPath, "auto-orchestration");
    private string GeminiWebOffloadPath => Path.Combine(DirectoryPath, "gemini-web-offload");
    private string GeminiWebModelPath => Path.Combine(DirectoryPath, "gemini-web-model");
    public string GeminiWebEndpointPath => Path.Combine(DirectoryPath, "gemini-web-endpoint.json");
    public string GeminiWebProfilePath => Path.Combine(DirectoryPath, "gemini-web-profile");
    public string ActiveTakeoversPath => Path.Combine(DirectoryPath, "active-takeovers.json");

    public static bool IsProcessAlive(int pid)
    {
        if (pid <= 0) return false;
        try
        {
            using var proc = Process.GetProcessById(pid);
            return !proc.HasExited;
        }
        catch (ArgumentException) { return false; }
        catch (InvalidOperationException) { return false; }
        catch (System.ComponentModel.Win32Exception) { return true; }
    }

    public IReadOnlyList<TakeoverItem> ReadTakeovers(DateTimeOffset? now = null, Func<int, bool>? isPidAlive = null)
    {
        try
        {
            if (!File.Exists(ActiveTakeoversPath)) return [];
            using var doc = JsonDocument.Parse(File.ReadAllText(ActiveTakeoversPath));
            return TakeoverParsers.Parse(doc.RootElement, now ?? DateTimeOffset.UtcNow, isPidAlive ?? IsProcessAlive);
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
        {
            return [];
        }
    }

    public void ClearFinishedTakeovers(Func<int, bool>? isPidAlive = null)
    {
        try
        {
            if (!File.Exists(ActiveTakeoversPath)) return;
            using var gate = new FileStream(ActiveTakeoversPath + ".lock", FileMode.OpenOrCreate,
                FileAccess.ReadWrite, FileShare.ReadWrite);
            // Match msvcrt.locking in the supervisor. Closing the handle releases the lock.
            if (OperatingSystem.IsWindows()) gate.Lock(0, 1);
            using var doc = JsonDocument.Parse(File.ReadAllText(ActiveTakeoversPath));
            var checker = isPidAlive ?? IsProcessAlive;
            var activeRaw = doc.RootElement.Field("items").Items()
                .Where(item =>
                {
                    var st = (item.Field("state").Text() ?? "").ToLowerInvariant();
                    if (st is not ("running" or "fallback")) return false;
                    return item.Field("pid").Number() is { } p && p > 0 && checker((int)p);
                })
                .Select(item => JsonSerializer.Deserialize<JsonElement>(item.GetRawText()))
                .ToArray();

            var updated = JsonSerializer.Serialize(new
            {
                version = 1,
                updated_at = DateTimeOffset.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ"),
                items = activeRaw
            }, new JsonSerializerOptions { WriteIndented = true });

            Directory.CreateDirectory(DirectoryPath);
            var temporary = Path.Combine(DirectoryPath, $"{Guid.NewGuid():N}.tmp");
            try
            {
                File.WriteAllText(temporary, updated + "\n", new UTF8Encoding(false));
                File.Move(temporary, ActiveTakeoversPath, overwrite: true);
            }
            finally { File.Delete(temporary); }
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException) { }
    }

    public bool ReadAutoOrchestration()
    {
        try
        {
            var value = File.ReadAllText(AutoOrchestrationPath).Trim();
            return value.Equals("on", StringComparison.OrdinalIgnoreCase)
                || value.Equals("true", StringComparison.OrdinalIgnoreCase)
                || value == "1";
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException) { return false; }
    }

    public void SaveAutoOrchestration(bool enabled)
    {
        SaveToggle(AutoOrchestrationPath, enabled);
        if (!enabled) StopWarmHeadlessIfNeeded();
    }

    public bool ReadGeminiWebOffload()
    {
        return ReadToggle(GeminiWebOffloadPath);
    }

    public void SaveGeminiWebOffload(bool enabled)
    {
        SaveToggle(GeminiWebOffloadPath, enabled);
        if (!enabled) StopWarmHeadlessIfNeeded();
    }

    public string ReadGeminiWebModel()
    {
        try
        {
            var raw = File.ReadAllText(GeminiWebModelPath).Trim().ToLowerInvariant();
            return raw is "helium" or "neon" or "auto" ? raw : "auto";
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException) { return "auto"; }
    }

    public void SaveGeminiWebModel(string? mode)
    {
        var normalized = (mode ?? "auto").Trim().ToLowerInvariant();
        if (normalized is not ("auto" or "helium" or "neon"))
            throw new IOException("Unsupported Gemini web mode.");
        Directory.CreateDirectory(DirectoryPath);
        var temporary = Path.Combine(DirectoryPath, $"{Guid.NewGuid():N}.tmp");
        try
        {
            File.WriteAllText(temporary, normalized + "\n", new UTF8Encoding(false));
            File.Move(temporary, GeminiWebModelPath, overwrite: true);
        }
        finally { File.Delete(temporary); }
    }

    public void StopWarmHeadlessIfNeeded()
    {
        try
        {
            if (!File.Exists(GeminiWebEndpointPath)) return;
            using var doc = JsonDocument.Parse(File.ReadAllText(GeminiWebEndpointPath));
            var headful = doc.RootElement.TryGetProperty("headful", out var hf) && hf.ValueKind == JsonValueKind.True;
            if (headful) return;
            if (doc.RootElement.Field("pid").Number() is { } p && p > 0 && IsProcessAlive((int)p))
            {
                try
                {
                    using var proc = Process.GetProcessById((int)p);
                    proc.Kill(entireProcessTree: true);
                    proc.WaitForExit(1200);
                }
                catch { }
            }
            File.Delete(GeminiWebEndpointPath);
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException) { }
    }

    private static int AllocateLoopbackPort()
    {
        try
        {
            using var listener = new TcpListener(IPAddress.Loopback, 0);
            listener.Start();
            return ((IPEndPoint)listener.LocalEndpoint).Port;
        }
        catch { return 0; }
    }

    private bool ReadToggle(string path)
    {
        try
        {
            var value = File.ReadAllText(path).Trim();
            return value.Equals("on", StringComparison.OrdinalIgnoreCase)
                || value.Equals("true", StringComparison.OrdinalIgnoreCase)
                || value == "1";
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException) { return false; }
    }

    private void SaveToggle(string path, bool enabled)
    {
        Directory.CreateDirectory(DirectoryPath);
        var temporary = Path.Combine(DirectoryPath, $"{Guid.NewGuid():N}.tmp");
        try
        {
            File.WriteAllText(temporary, (enabled ? "on" : "off") + "\n", new UTF8Encoding(false));
            File.Move(temporary, path, overwrite: true);
        }
        finally { File.Delete(temporary); }
    }

    public static string? FindChromeBrowser()
    {
        string?[] candidates =
        [
            Environment.GetEnvironmentVariable("ANTICX_GEMINI_WEB_BROWSER"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Google", "Chrome", "Application", "chrome.exe"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86), "Google", "Chrome", "Application", "chrome.exe"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Google", "Chrome", "Application", "chrome.exe"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Microsoft", "Edge", "Application", "msedge.exe"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86), "Microsoft", "Edge", "Application", "msedge.exe"),
        ];
        return candidates.FirstOrDefault(path => !string.IsNullOrWhiteSpace(path) && File.Exists(path));
    }

    public void OpenGeminiWebLogin()
    {
        var browser = FindChromeBrowser() ?? throw new IOException("未找到 Chrome 或 Edge 浏览器。");
        Directory.CreateDirectory(GeminiWebProfilePath);
        StopWarmHeadlessIfNeeded();

        try
        {
            if (File.Exists(GeminiWebEndpointPath))
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(GeminiWebEndpointPath));
                var headful = doc.RootElement.TryGetProperty("headful", out var hf) && hf.ValueKind == JsonValueKind.True;
                if (headful && doc.RootElement.Field("pid").Number() is { } existingPid && existingPid > 0 && IsProcessAlive((int)existingPid))
                {
                    var reusePsi = new ProcessStartInfo(browser) { UseShellExecute = false };
                    reusePsi.ArgumentList.Add($"--user-data-dir={GeminiWebProfilePath}");
                    reusePsi.ArgumentList.Add("--new-window");
                    reusePsi.ArgumentList.Add("https://gemini.google.com/app");
                    Process.Start(reusePsi);
                    return;
                }
            }
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException) { }

        var port = AllocateLoopbackPort();
        var psi = new ProcessStartInfo(browser) { UseShellExecute = false };
        psi.ArgumentList.Add($"--remote-debugging-port={port}");
        psi.ArgumentList.Add("--remote-debugging-address=127.0.0.1");
        psi.ArgumentList.Add($"--user-data-dir={GeminiWebProfilePath}");
        psi.ArgumentList.Add("--no-first-run");
        psi.ArgumentList.Add("--no-default-browser-check");
        psi.ArgumentList.Add("--new-window");
        psi.ArgumentList.Add("https://gemini.google.com/app");
        var started = Process.Start(psi);
        if (port > 0)
        {
            var payload = JsonSerializer.Serialize(new
            {
                cdp_url = $"http://127.0.0.1:{port}",
                port,
                pid = started?.Id,
                headful = true,
                profile_dir = GeminiWebProfilePath,
                started_at = DateTimeOffset.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ"),
                last_active_at = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds(),
                active_requests = 0
            }, new JsonSerializerOptions { WriteIndented = true });
            var temporary = Path.Combine(DirectoryPath, $"{Guid.NewGuid():N}.tmp");
            try
            {
                File.WriteAllText(temporary, payload + "\n", new UTF8Encoding(false));
                File.Move(temporary, GeminiWebEndpointPath, overwrite: true);
            }
            finally { File.Delete(temporary); }
        }
    }

    public string? Read(Provider provider)
    {
        try
        {
            var value = File.ReadAllText(ModelPath(provider)).Trim();
            return Catalogs.ValidAgyId(value) ? value : null;
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException) { return null; }
    }

    public void Save(Provider provider, string? value)
    {
        if (provider == Provider.Codex || (value is not null && (!Catalogs.ValidAgyId(value)
            || (provider == Provider.Gemini && !value.StartsWith("gemini-", StringComparison.Ordinal)))))
            throw new IOException("Unsupported model preference.");
        Directory.CreateDirectory(DirectoryPath);
        var path = ModelPath(provider);
        var temporary = Path.Combine(DirectoryPath, $"{Guid.NewGuid():N}.tmp");
        try
        {
            File.WriteAllText(temporary, (value ?? "") + "\n", new UTF8Encoding(false));
            File.Move(temporary, path, overwrite: true);
        }
        finally { File.Delete(temporary); }
    }
}

public static class Agy
{
    public static async Task<AgyData> ReadAsync(ToolCommand? tool, Preferences preferences)
    {
        var gemini = preferences.Read(Provider.Gemini);
        var anti = preferences.Read(Provider.Antigravity);
        if (tool is null) return Unavailable("请安装 Windows 版 Antigravity CLI。");
        try
        {
            var login = await ToolProcess.RunAsync(tool, ["login", "--status"], TimeSpan.FromSeconds(6));
            if (login.ExitCode != 0)
            {
                var message = login.Error + login.Output;
                return Unavailable(message.Contains("sign in", StringComparison.OrdinalIgnoreCase)
                    || message.Contains("signed in", StringComparison.OrdinalIgnoreCase)
                    || message.Contains("logged in", StringComparison.OrdinalIgnoreCase)
                    ? "请运行 agy login，登录后刷新。" : "暂时无法检查 Antigravity CLI 登录状态。");
            }
            var usage = ReadQuota(tool);
            var listing = ReadModelList(tool);
            await Task.WhenAll(usage, listing);
            return new(await usage,
                await listing is { } available ? Catalogs.Agy(available, Provider.Gemini, gemini) :
                    ModelCatalog.Unavailable("暂时无法读取 Gemini 模型。", Catalogs.DecodeAgyId(gemini)),
                await listing is { } models ? Catalogs.Agy(models, Provider.Antigravity, anti) :
                    ModelCatalog.Unavailable("暂时无法读取 Antigravity 模型。", Catalogs.DecodeAgyId(anti)));
        }
        catch (Exception error) when (Codex.Expected(error)) { return Unavailable("暂时无法连接 Antigravity CLI。"); }

        AgyData Unavailable(string status) => new(QuotaReport.Unavailable(status),
            ModelCatalog.Unavailable(status, Catalogs.DecodeAgyId(gemini)),
            ModelCatalog.Unavailable(status, Catalogs.DecodeAgyId(anti)));
    }

    private static async Task<string?> ReadModelList(ToolCommand tool)
    {
        try
        {
            var result = await ToolProcess.RunAsync(tool, ["models"], TimeSpan.FromSeconds(20));
            return result.ExitCode == 0 ? result.Output : null;
        }
        catch (Exception error) when (Codex.Expected(error)) { return null; }
    }

    private static async Task<QuotaReport> ReadQuota(ToolCommand tool)
    {
        try
        {
            var result = await ToolProcess.RunAsync(tool, ["usage", "--json"], TimeSpan.FromSeconds(16));
            if (result.ExitCode == 0)
            {
                using var parsed = JsonDocument.Parse(result.Output);
                return QuotaParsers.Antigravity(parsed.RootElement, DateTimeOffset.UtcNow);
            }
        }
        catch (Exception error) when (Codex.Expected(error)) { }
        return QuotaReport.Unavailable("暂时无法读取 Antigravity 额度。");
    }
}
