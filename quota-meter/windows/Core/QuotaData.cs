using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace AiQuota;

public enum Provider { Codex, Antigravity, Gemini }

public enum QuotaGroupKind { Standard, AntigravityGemini, AntigravityCC }

public sealed record QuotaRow(string Window, double? Remaining, double? Count = null,
    DateTimeOffset? Reset = null, string? ResetLabel = null, string? Group = null,
    QuotaGroupKind GroupKind = QuotaGroupKind.Standard)
{
    public string Display => Remaining is { } percent ? FormatPercent(percent)
        : Count?.ToString("0.##", CultureInfo.CurrentCulture) ?? "—";

    public string? ResetDisplay => Reset is { } date
        ? date.ToLocalTime().ToString("M月d日 HH:mm", CultureInfo.InvariantCulture) + " 重置"
        : ResetLabel;

    public static string FormatPercent(double percent) =>
        percent is > 0 and < 1 ? "<1%" : $"{Math.Floor(percent + 0.000000001)}%";
}

public sealed record QuotaReport(IReadOnlyList<QuotaRow> Rows, string? Status = null)
{
    public double? Lowest => Rows.Select(row => row.Remaining).Min();
    public double? LowestFor(QuotaGroupKind kind) =>
        Rows.Where(row => row.GroupKind == kind).Select(row => row.Remaining).Min();
    public bool HasGroup(QuotaGroupKind kind) => Rows.Any(row => row.GroupKind == kind);
    public static QuotaReport Unavailable(string status) => new([], status);
}

public sealed record Effort(string Id, string Argument)
{
    public override string ToString() => Id switch
    {
        "none" => "无",
        "minimal" => "最少",
        "low" => "低",
        "medium" => "中",
        "high" => "高",
        "xhigh" => "极高",
        "max" => "最高",
        "ultra" => "Ultra",
        "persistent" => "Persistent",
        _ => Id
    };
}

public sealed record ModelOption(string Id, string Name, IReadOnlyList<Effort> Efforts,
    string? RecommendedEffort = null, string? StandaloneArgument = null)
{
    public override string ToString() => Name;

    public Effort? ChooseEffort(string? current) =>
        Efforts.FirstOrDefault(effort => effort.Id == current)
        ?? Efforts.FirstOrDefault(effort => effort.Id == RecommendedEffort)
        ?? Efforts.FirstOrDefault();
}

public sealed record ModelSelection(string? Model, string? Effort);
public sealed record ModelCatalog(IReadOnlyList<ModelOption> Options, ModelSelection Selection, string? Status = null)
{
    public static ModelCatalog Unavailable(string status, ModelSelection? selection = null) =>
        new([], selection ?? new(null, null), status);
}

public sealed record TakeoverItem(string Id, int? Pid, string RepoName, string Branch,
    string FromAgent, string Target, string? Model, string Mode, string State,
    int? ExitCode = null, DateTimeOffset? UpdatedAt = null, string? Summary = null, string? LogPath = null)
{
    public bool IsActive => State is "running" or "fallback";
    public bool IsTerminal => State is "completed" or "failed" or "interrupted" or "cancelled";
    public string DirectionLabel => $"{AgentName(FromAgent)} → {AgentName(Target)}";

    public string StateBadge => State switch
    {
        "running" => Mode == "resume" ? "增量续跑中…" : "运行中…",
        "fallback" => "回退新会话…",
        "completed" => "已完成",
        "failed" => ExitCode is { } code ? $"失败 ({code})" : "失败",
        "cancelled" => "已取消",
        "interrupted" => "已中断",
        _ => State
    };

    private static string AgentName(string raw) => raw.ToLowerInvariant() switch
    {
        "agy" or "antigravity" => "Antigravity",
        "codex" => "Codex",
        _ => raw
    };
}

public static class TakeoverParsers
{
    public static IReadOnlyList<TakeoverItem> Parse(JsonElement root, DateTimeOffset now,
        Func<int, bool>? isPidAlive = null, int maxDisplay = 3)
    {
        var items = new List<TakeoverItem>();
        foreach (var raw in root.Field("items").Items())
        {
            if (raw.Field("id").Text() is not { Length: > 0 } id) continue;
            var pid = raw.Field("pid").Number() is { } p && p > 0 ? (int?)p : null;
            var state = (raw.Field("state").Text() ?? "running").ToLowerInvariant();
            if (state is "running" or "fallback" && pid is { } procId && isPidAlive is not null && !isPidAlive(procId))
                state = "interrupted";

            var timestampText = raw.Field("completed_at").Text()
                ?? raw.Field("updated_at").Text()
                ?? raw.Field("started_at").Text();
            DateTimeOffset? updatedAt = timestampText is not null
                && DateTimeOffset.TryParse(timestampText, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var parsed)
                ? parsed : null;

            if (state is "completed" or "failed" or "interrupted" or "cancelled"
                && updatedAt is { } ts && (now - ts) > TimeSpan.FromHours(6))
                continue;

            var repo = raw.Field("repo_name").Text()?.Trim();
            if (string.IsNullOrEmpty(repo))
            {
                var wt = raw.Field("worktree").Text();
                repo = !string.IsNullOrEmpty(wt) ? Path.GetFileName(wt.TrimEnd('\\', '/')) : "worktree";
            }
            var target = raw.Field("target").Text() ?? "agy";
            var fromAgent = raw.Field("from_agent").Text() ?? (target == "agy" ? "codex" : "agy");
            var exitCode = raw.Field("exit_code").Number() is { } ec ? (int?)ec : null;

            items.Add(new TakeoverItem(
                id,
                pid,
                repo!,
                raw.Field("branch").Text() ?? "",
                fromAgent,
                target,
                raw.Field("model").Text(),
                raw.Field("mode").Text() ?? "fresh",
                state,
                exitCode,
                updatedAt,
                raw.Field("summary").Text()?.Trim(),
                raw.Field("log_path").Text()?.Trim()));
        }

        return items
            .OrderByDescending(item => item.IsActive)
            .ThenByDescending(item => item.UpdatedAt ?? DateTimeOffset.MinValue)
            .Take(Math.Max(1, maxDisplay))
            .ToArray();
    }
}

public static partial class Catalogs
{
    private static readonly HashSet<string> Efforts = ["none", "minimal", "low", "medium",
        "high", "xhigh", "max", "ultra", "persistent"];

    [GeneratedRegex(@"^[a-z][a-z0-9]+(?:[.-][a-z0-9]+)+$")]
    private static partial Regex ModelId();
    [GeneratedRegex(@"\x1B\[[0-?]*[ -/]*[@-~]")]
    private static partial Regex TerminalCodes();

    public static bool ValidAgyId(string id) =>
        ModelId().IsMatch(id) && !id.Split('-').Contains("orchestrator", StringComparer.Ordinal);

    public static ModelSelection DecodeAgyId(string? id)
    {
        if (id is null || !ValidAgyId(id)) return new(null, null);
        var split = id.LastIndexOf('-');
        var tail = id[(split + 1)..];
        return Efforts.Contains(tail) ? new(id[..split], tail) : new(id, null);
    }

    public static ModelCatalog Agy(string output, Provider provider, string? savedId)
    {
        var identifiers = TerminalCodes().Replace(output, "").Split('\n')
            .Select(line =>
            {
                var trimmed = line.Trim();
                if (trimmed.Length == 0) return "";
                var tab = trimmed.IndexOf('\t');
                if (tab >= 0) return trimmed[..tab].Trim();
                var parts = trimmed.Split((char[]?)null, 2, StringSplitOptions.RemoveEmptyEntries);
                return parts.Length > 0 ? parts[0] : "";
            })
            .Where(ValidAgyId)
            .Where(id => provider != Provider.Gemini || id.StartsWith("gemini-", StringComparison.Ordinal))
            .Distinct(StringComparer.Ordinal).ToArray();

        var models = identifiers.Select(id => (Id: id, Selection: DecodeAgyId(id)))
            .GroupBy(item => item.Selection.Model!)
            .Select(group => new ModelOption(group.Key, PrettyModel(group.Key),
                group.Where(item => item.Selection.Effort != null)
                    .Select(item => new Effort(item.Selection.Effort!, item.Id)).ToArray(),
                StandaloneArgument: group.FirstOrDefault(item => item.Selection.Effort == null).Id))
            .ToArray();
        var message = models.Length == 0 ? "当前账号没有可读的模型。"
            : savedId != null && !identifiers.Contains(savedId) ? "已保存的型号或档位当前不可用。" : null;
        return new(models, DecodeAgyId(savedId), message);
    }

    private static string PrettyModel(string id) =>
        string.Join(" ", id.Split('-').Select(part => part is "gpt" or "oss"
            ? part.ToUpperInvariant() : CultureInfo.InvariantCulture.TextInfo.ToTitleCase(part)));
}

public static partial class QuotaParsers
{
    public static QuotaReport Codex(JsonElement result, DateTimeOffset now)
    {
        var bucket = result.Field("rateLimitsByLimitId").Field("codex");
        if (bucket.ValueKind != JsonValueKind.Object) bucket = result.Field("rateLimits");
        if (bucket.Field("limitId").Text() is { } limit && limit != "codex")
            return QuotaReport.Unavailable("当前账号没有可读的 Codex 额度。");

        var rows = new SortedDictionary<int, QuotaRow>();
        foreach (var name in new[] { "primary", "secondary" })
        {
            var window = bucket.Field(name);
            var duration = window.Field("windowDurationMins").Number();
            var used = window.Field("usedPercent").Number();
            var reset = Time(window.Field("resetsAt"));
            if (duration is not (300 or 10080) || used is null or < 0 || reset <= now) continue;
            rows[(int)duration.Value] = new(duration == 300 ? "5 小时" : "每周", Math.Max(0, 100 - used.Value), Reset: reset);
        }
        return rows.Count == 0 ? QuotaReport.Unavailable("当前没有可读的 5 小时或每周额度。") : new(rows.Values.ToArray());
    }

    public static QuotaReport Antigravity(JsonElement report, DateTimeOffset now)
    {
        if (report.Field("status").Text() is { } status && !status.Equals("SUCCESS", StringComparison.OrdinalIgnoreCase)
            || report.Field("num_turns").Number() is not (null or 0))
            return QuotaReport.Unavailable("Antigravity CLI 未返回有效的额度。");

        var groups = report.Field("command").Field("data").Field("groups");
        if (groups.ValueKind != JsonValueKind.Array) groups = report.Field("groups");
        var rows = new List<QuotaRow>();
        foreach (var group in groups.Items())
        {
            var groupName = group.Field("name").Text();
            var buckets = group.Field("buckets").Items().ToArray();
            var bucketIds = buckets.Select(bucket => bucket.Field("id").Text()?.ToLowerInvariant() ?? "").ToArray();
            var groupKind = ClassifyAntigravityGroup(groupName, bucketIds);
            foreach (var bucket in buckets)
            {
                var fraction = bucket.Field("remaining_fraction").Number() ?? bucket.Field("remainingfraction").Number();
                var count = bucket.Field("remaining_amount").Number() ?? bucket.Field("remainingamount").Number();
                var reset = Time(bucket.Field("reset_time"));
                var remaining = fraction is >= 0 and <= 1 ? Math.Round(fraction.Value * 100, 8) : (double?)null;
                if (count < 0) count = null;
                if (reset <= now || (remaining is null && count is null)) continue;
                var windowName = bucket.Field("window").Text();
                var lowerWindow = windowName?.ToLowerInvariant();
                var lowerId = bucket.Field("id").Text()?.ToLowerInvariant() ?? "";
                var title = lowerWindow == "5h" || lowerId.EndsWith("-5h", StringComparison.Ordinal) ? "5 小时"
                    : lowerWindow == "weekly" || lowerId.EndsWith("-weekly", StringComparison.Ordinal) ? "每周"
                    : bucket.Field("name").Text() ?? windowName ?? "额度";
                rows.Add(new(title, remaining, count, reset, Group: groupName, GroupKind: groupKind));
            }
        }
        return rows.Count == 0 ? QuotaReport.Unavailable("当前账号没有可读的 Antigravity 额度。") : new(rows);
    }

    private static QuotaGroupKind ClassifyAntigravityGroup(string? name, IReadOnlyList<string> bucketIds)
    {
        var lowerName = (name ?? "").ToLowerInvariant();
        if (bucketIds.Any(id => id.StartsWith("3p-", StringComparison.Ordinal) || id.StartsWith("claude", StringComparison.Ordinal))
            || lowerName.Contains("claude", StringComparison.Ordinal)
            || lowerName.Contains("gpt", StringComparison.Ordinal)
            || lowerName.Contains("third-party", StringComparison.Ordinal)
            || lowerName.Contains("third party", StringComparison.Ordinal)
            || lowerName.Contains("3p", StringComparison.Ordinal))
            return QuotaGroupKind.AntigravityCC;
        if (bucketIds.Any(id => id.StartsWith("gemini-", StringComparison.Ordinal))
            || lowerName.Contains("gemini", StringComparison.Ordinal))
            return QuotaGroupKind.AntigravityGemini;
        return QuotaGroupKind.Standard;
    }

    [GeneratedRegex(@"\bcurrent usage\b|当前使用量|当前用量|目前用量|5\s*小时(?:用量|额度|限制)|\bweekly limit\b|每周(?:用量)?(?:限制|上限|额度)|周(?:限额|额度)", RegexOptions.IgnoreCase)]
    private static partial Regex GeminiHeadings();
    [GeneratedRegex(@"\buse (?:google )?ai credits\b|\badvanced settings\b|使用\s*AI\s*(?:点数|积分)|高级设置", RegexOptions.IgnoreCase)]
    private static partial Regex GeminiEnd();
    [GeneratedRegex(@"(?<used>\d{1,3}(?:[.,]\d+)?)\s*%\s*(?:used\b|已使用|已用)|(?:已使用|已用)\s*(?<used>\d{1,3}(?:[.,]\d+)?)\s*%", RegexOptions.IgnoreCase)]
    private static partial Regex Used();
    [GeneratedRegex(@"(?m)\bResets?[^\r\n]+|[^\r\n]*(?:重置|刷新)[^\r\n]*", RegexOptions.IgnoreCase)]
    private static partial Regex ResetText();
    [GeneratedRegex(@"^Resets? (?:(?<month>[A-Za-z]{3}) (?<day>\d{1,2}) )?at (?<time>.+)$", RegexOptions.IgnoreCase)]
    private static partial Regex EnglishReset();

    public static QuotaReport Gemini(string visiblePage)
    {
        if (visiblePage.Length > 200_000) return QuotaReport.Unavailable("未能读取 Gemini 用量限制。");
        var text = visiblePage.Normalize(NormalizationForm.FormKC);
        var headings = GeminiHeadings().Matches(text);
        var rows = new List<QuotaRow>();
        for (var i = 0; i < headings.Count; ++i)
        {
            var heading = headings[i];
            var start = heading.Index + heading.Length;
            var end = i + 1 < headings.Count ? headings[i + 1].Index : text.Length;
            var body = text[start..end];
            var tail = GeminiEnd().Match(body);
            if (tail.Success) body = body[..tail.Index];
            var used = Used().Match(body).Groups["used"].Value.Replace(',', '.');
            if (!double.TryParse(used, NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out var value)
                || value is < 0 or > 100) continue;
            var weekly = heading.Value.Contains("weekly", StringComparison.OrdinalIgnoreCase)
                || heading.Value.Contains('周');
            var title = weekly ? "每周" : "5 小时";
            if (rows.Any(row => row.Window == title)) continue;
            var resets = ResetText().Match(body);
            rows.Add(new(title, 100 - value, ResetLabel: resets.Success ? LocalResetLabel(resets.Value.Trim()) : null));
        }
        return rows.Count == 0 ? QuotaReport.Unavailable("未在 Gemini 用量限制页面找到百分比。")
            : new(rows.OrderBy(row => row.Window == "每周").ToArray());
    }

    private static string LocalResetLabel(string reset)
    {
        var match = EnglishReset().Match(reset);
        if (!match.Success) return reset;
        var time = match.Groups["time"].Value;
        if (match.Groups["month"].Success && DateTime.TryParseExact(match.Groups["month"].Value, "MMM",
                CultureInfo.InvariantCulture, DateTimeStyles.None, out var month))
            return $"{month.Month}月{match.Groups["day"].Value}日 {time} 重置";
        return $"{time} 重置";
    }

    private static DateTimeOffset? Time(JsonElement value)
    {
        if (value.Text() is { } text && DateTimeOffset.TryParse(text, CultureInfo.InvariantCulture,
                DateTimeStyles.AssumeUniversal, out var parsed)) return parsed.ToUnixTimeSeconds() > 0 ? parsed : null;
        var seconds = value.Number();
        return seconds is > 0 and <= 253402300799 ? DateTimeOffset.FromUnixTimeSeconds((long)seconds.Value) : null;
    }
}

internal static class Json
{
    public static JsonElement Field(this JsonElement value, string name) =>
        value.ValueKind == JsonValueKind.Object && value.TryGetProperty(name, out var child) ? child : default;
    public static string? Text(this JsonElement value) => value.ValueKind == JsonValueKind.String ? value.GetString() : null;
    public static double? Number(this JsonElement value) =>
        value.ValueKind == JsonValueKind.Number && value.TryGetDouble(out var number) && double.IsFinite(number) ? number : null;
    public static IEnumerable<JsonElement> Items(this JsonElement value) =>
        value.ValueKind == JsonValueKind.Array ? value.EnumerateArray() : [];
}
