using System.Globalization;
using System.Text.RegularExpressions;

namespace AiQuota;

/// Each quota window retains its original observation time across partial refreshes.
public sealed partial class GeminiQuotaCache
{
    private sealed record Entry(QuotaRow Row, DateTimeOffset Captured, DateTimeOffset Expires);
    private readonly Dictionary<string, Entry> windows = new();

    public bool Expire(DateTimeOffset now)
    {
        var expired = windows.Where(pair => now < pair.Value.Captured || now >= pair.Value.Expires)
            .Select(pair => pair.Key).ToArray();
        foreach (var key in expired) windows.Remove(key);
        return expired.Length != 0;
    }

    public QuotaReport Merge(QuotaReport reading, DateTimeOffset now)
    {
        Expire(now);
        var fresh = new HashSet<string>();
        foreach (var row in reading.Rows)
        {
            if (row.Remaining is not (>= 0 and <= 100)) continue;
            var cap = now.AddHours(row.Window == "每周" ? 168 : 5);
            var reset = row.Reset ?? ResetTime(row.ResetLabel, now);
            if (reset <= now)
            {
                windows.Remove(row.Window);
                continue;
            }
            var expiry = reset is { } time && time < cap ? time : cap;
            windows[row.Window] = new(row, now, expiry);
            fresh.Add(row.Window);
        }
        if (windows.Count == 0)
            return reading.Rows.Count == 0 ? reading : QuotaReport.Unavailable("Gemini 读数已过期，请刷新用量页面。");
        var cached = windows.Values.Where(entry => !fresh.Contains(entry.Row.Window)).ToArray();
        var status = reading.Status;
        if (cached.Length > 0)
        {
            var timestamps = string.Join("、", cached.Select(entry => $"{entry.Row.Window} {entry.Captured:M/d HH:mm}"));
            status = $"缓存读数（{timestamps}）。{status}";
        }
        return new(windows.Values.Select(entry => entry.Row).OrderBy(row => row.Window == "每周").ToArray(), status);
    }

    // QuotaParsers normalizes English month names to M月d日. Missing or
    // unrecognized reset labels still have the per-window maximum lifetime.
    [GeneratedRegex(@"(?:(?<month>\d{1,2})月\s*(?<day>\d{1,2})日?|(?<relative>今天|明天))?\s*(?<period>上午|下午|晚上)?\s*(?<clock>\d{1,2}:\d{2})\s*(?<suffix>AM|PM)?", RegexOptions.IgnoreCase)]
    private static partial Regex ResetClock();

    private static DateTimeOffset? ResetTime(string? label, DateTimeOffset now)
    {
        if (string.IsNullOrEmpty(label)) return null;
        var match = ResetClock().Match(label);
        if (!match.Success) return null;
        var period = match.Groups["period"].Value switch
        {
            "上午" => "AM",
            "下午" or "晚上" => "PM",
            _ => match.Groups["suffix"].Value.ToUpperInvariant()
        };
        var stamp = match.Groups["clock"].Value + (period.Length == 0 ? "" : " " + period);
        if (!TimeOnly.TryParseExact(stamp, ["H:mm", "HH:mm", "h:mm tt", "hh:mm tt"],
                CultureInfo.InvariantCulture, DateTimeStyles.None, out var clock)) return null;
        var date = DateOnly.FromDateTime(now.DateTime);
        if (match.Groups["month"].Success)
        {
            int month = int.Parse(match.Groups["month"].Value, CultureInfo.InvariantCulture);
            int day = int.Parse(match.Groups["day"].Value, CultureInfo.InvariantCulture);
            int year = date.Year + (date.Month == 12 && month == 1 ? 1 : date.Month == 1 && month == 12 ? -1 : 0);
            if (month is < 1 or > 12 || day < 1 || day > DateTime.DaysInMonth(year, month)) return null;
            date = new DateOnly(year, month, day);
        }
        else if (match.Groups["relative"].Value == "明天" ||
                 (!match.Groups["relative"].Success && clock < TimeOnly.FromDateTime(now.DateTime)
                  && now.Hour >= 19 && clock.Hour < 5))
            date = date.AddDays(1);
        var local = date.ToDateTime(clock);
        var offset = now.Offset == TimeZoneInfo.Local.GetUtcOffset(now)
            ? TimeZoneInfo.Local.GetUtcOffset(local) : now.Offset;
        return new DateTimeOffset(local, offset);
    }
}
