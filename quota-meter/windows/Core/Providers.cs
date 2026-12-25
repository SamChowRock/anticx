using System.Diagnostics;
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
        Directory.CreateDirectory(DirectoryPath);
        var temporary = Path.Combine(DirectoryPath, $"{Guid.NewGuid():N}.tmp");
        try
        {
            File.WriteAllText(temporary, (enabled ? "on" : "off") + "\n", new UTF8Encoding(false));
            File.Move(temporary, AutoOrchestrationPath, overwrite: true);
        }
        finally { File.Delete(temporary); }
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
