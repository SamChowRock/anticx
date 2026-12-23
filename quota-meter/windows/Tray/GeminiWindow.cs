using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Automation;

namespace AiQuota;

internal static class GeminiWindow
{
    public const string UsageUrl = "https://gemini.google.com/usage";
    private static readonly object Gate = new();
    private static Task<QuotaReport>? pending;
    private const string Hint = "请打开 Gemini 的用量限制页面，再点刷新。";

    public static async Task<QuotaReport> ReadAsync()
    {
        Task<QuotaReport> read;
        lock (Gate)
            read = pending is { IsCompleted: false } ? pending : (pending = Task.Run(Read));
        try { return await read.WaitAsync(TimeSpan.FromSeconds(5)); }
        catch (TimeoutException) { return QuotaReport.Unavailable("Gemini 页面仍在加载，请稍后刷新。"); }
    }

    private static QuotaReport Read()
    {
        foreach (var candidate in Windows())
        {
            try
            {
                var window = AutomationElement.FromHandle(candidate.Handle);
                AutomationElement? scope;
                if (candidate.Browser)
                {
                    if (!IsUsageUrl(Address(window))) continue;
                    scope = window.FindFirst(TreeScope.Descendants,
                        new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Document));
                }
                else
                {
                    if (!IsUsageTitle(candidate.Title)
                        && window.FindFirst(TreeScope.Descendants,
                            new OrCondition(
                                UsageHeading("Usage limits"), UsageHeading("用量限制"),
                                UsageHeading("使用限制"), UsageHeading("使用量限制"))) is null)
                        continue;
                    scope = window;
                }
                if (scope is null) continue;
                if (scope.TryGetCurrentPattern(TextPattern.Pattern, out var raw) && raw is TextPattern text)
                {
                    var report = QuotaParsers.Gemini(text.DocumentRange.GetText(24_000));
                    if (report.Rows.Count > 0) return report;
                }
                var elements = scope.FindAll(TreeScope.Descendants,
                    new OrCondition(new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Text),
                        new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.ProgressBar)));
                var labels = elements.Cast<AutomationElement>().Take(600)
                    .Select(element => element.Current.Name).Where(name => !string.IsNullOrWhiteSpace(name));
                var reading = QuotaParsers.Gemini(string.Join("\n", labels));
                if (reading.Rows.Count > 0) return reading;
            }
            catch (Exception error) when (error is ElementNotAvailableException or ElementNotEnabledException
                or InvalidOperationException or COMException or UnauthorizedAccessException) { }
        }
        return QuotaReport.Unavailable(Hint);
    }

    private static Condition UsageHeading(string name) =>
        new AndCondition(new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Text),
            new PropertyCondition(AutomationElement.NameProperty, name, PropertyConditionFlags.IgnoreCase));

    private static bool IsUsageTitle(string title) =>
        title.Contains("usage limits", StringComparison.OrdinalIgnoreCase) ||
        title.Contains("用量限制") || title.Contains("使用限制") || title.Contains("使用量限制");

    private static string? Address(AutomationElement window)
    {
        var controls = window.FindAll(TreeScope.Descendants,
            new AndCondition(new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Edit),
                new OrCondition(
                    new PropertyCondition(AutomationElement.AutomationIdProperty, "addressEditBox"),
                    new PropertyCondition(AutomationElement.NameProperty, "Address and search bar"),
                    new PropertyCondition(AutomationElement.NameProperty, "Search or enter web address"),
                    new PropertyCondition(AutomationElement.NameProperty, "地址和搜索栏"),
                    new PropertyCondition(AutomationElement.NameProperty, "搜索或输入网址"))));
        return controls.Cast<AutomationElement>()
            .Select(control => control.TryGetCurrentPattern(ValuePattern.Pattern, out var value)
                ? ((ValuePattern)value).Current.Value : null)
            .FirstOrDefault(IsUsageUrl);
    }

    internal static bool IsUsageUrl(string? value)
    {
        if (value is null) return false;
        value = value.Trim();
        if (value.StartsWith("gemini.google.com/", StringComparison.OrdinalIgnoreCase))
            value = "https://" + value;
        return Uri.TryCreate(value, UriKind.Absolute, out var uri) && uri.Scheme == Uri.UriSchemeHttps
            && uri.IsDefaultPort && string.IsNullOrEmpty(uri.UserInfo)
            && uri.Host.Equals("gemini.google.com", StringComparison.OrdinalIgnoreCase)
            && Regex.IsMatch(uri.AbsolutePath, @"^/(?:u/\d+/)?usage/?$");
    }

    private static IEnumerable<(IntPtr Handle, string Title, bool Browser)> Windows()
    {
        var candidates = new List<(IntPtr, string, bool)>();
        foreach (var process in Process.GetProcesses())
        {
            using (process)
            {
                try
                {
                    var name = process.ProcessName.ToLowerInvariant();
                    var browser = name is "chrome" or "msedge";
                    if (!browser && !name.StartsWith("gemini", StringComparison.Ordinal) && name != "applicationframehost")
                        continue;
                    var handle = process.MainWindowHandle;
                    var title = process.MainWindowTitle;
                    if (handle != IntPtr.Zero && (browser || name != "applicationframehost"
                        || title.StartsWith("Gemini", StringComparison.OrdinalIgnoreCase)))
                        candidates.Add((handle, title, browser));
                }
                catch (Exception error) when (error is InvalidOperationException or System.ComponentModel.Win32Exception) { }
            }
        }
        return candidates.OrderBy(candidate => candidate.Item3);
    }
}
