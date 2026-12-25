using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace AiQuota;

internal static class Program
{
    [STAThread]
    private static void Main()
    {
        ApplicationConfiguration.Initialize();
        using var singleInstance = new Mutex(true, "Local\\AIQuotaMeter-Windows", out var owns);
        if (!owns) return;
        Application.Run(new Tray());
    }
}

internal sealed record PanelEntry(QuotaReport Quota, ModelCatalog Models);

internal sealed class Tray : ApplicationContext
{
    private readonly Preferences preferences = new();
    private readonly QuotaPanel panel = new();
    private readonly NotifyIcon icon = new();
    private readonly System.Windows.Forms.Timer updates = new() { Interval = 300_000 };
    private readonly System.Windows.Forms.Timer takeoverUpdates = new() { Interval = 3_000 };
    private readonly Dictionary<Provider, PanelEntry> entries = Enum.GetValues<Provider>()
        .ToDictionary(provider => provider, _ => new PanelEntry(QuotaReport.Unavailable("正在读取…"), new([], new(null, null))));
    private readonly ToolStripMenuItem orchestrationMenuItem = new("自动编排");
    private readonly HashSet<string> notifiedTakeoverIds = new(StringComparer.Ordinal);
    private IReadOnlyList<TakeoverItem> takeovers = [];
    private DateTime lastTakeoverWriteUtc;
    private Icon? renderedIcon;
    private DateTimeOffset? checkedAt;
    private readonly GeminiQuotaCache geminiCache = new();
    private bool autoOrchestration;
    private string? orchestrationStatus;
    private bool busy;
    private bool exiting;

    public Tray()
    {
        autoOrchestration = preferences.ReadAutoOrchestration();
        takeovers = preferences.ReadTakeovers();
        foreach (var finished in takeovers.Where(t => t.IsTerminal))
            notifiedTakeoverIds.Add(finished.Id);
        lastTakeoverWriteUtc = GetTakeoverWriteUtc();
        var menu = new ContextMenuStrip();
        menu.Items.Add("打开 AI 额度", null, (_, _) => ShowPanel());
        orchestrationMenuItem.Click += (_, _) => SetAutoOrchestration(!autoOrchestration);
        menu.Items.Add(orchestrationMenuItem);
        menu.Items.Add("刷新", null, async (_, _) => await RefreshAsync());
        menu.Items.Add("退出", null, (_, _) => ExitThread());
        icon.ContextMenuStrip = menu;
        icon.MouseClick += (_, args) =>
        {
            if (args.Button != MouseButtons.Left) return;
            if (panel.Visible) panel.Hide();
            else ShowPanel();
        };
        panel.RefreshRequested += async () => await RefreshAsync();
        panel.ModelRequested += async (provider, model, effort) => await SelectAsync(provider, model, effort);
        panel.AutoOrchestrationChanged += SetAutoOrchestration;
        panel.ClearTakeoversRequested += ClearFinishedTakeovers;
        panel.ImportRequested += ImportGemini;
        panel.ExitRequested += ExitThread;
        updates.Tick += async (_, _) => await RefreshAsync();
        updates.Start();
        takeoverUpdates.Tick += (_, _) => { ExpireGemini(); PollTakeovers(); };
        takeoverUpdates.Start();
        Render();
        icon.Visible = true;
        Application.Idle += LoadOnce;
    }

    private async void LoadOnce(object? sender, EventArgs args)
    {
        Application.Idle -= LoadOnce;
        await RefreshAsync();
    }

    private void ShowPanel()
    {
        ExpireGemini();
        var workArea = Screen.FromPoint(Cursor.Position).WorkingArea;
        panel.Place(workArea);
        panel.Show();
        panel.Place(workArea);
        panel.Activate();
    }

    private async Task RefreshAsync()
    {
        if (busy || exiting) return;
        busy = true;
        autoOrchestration = preferences.ReadAutoOrchestration();
        PollTakeovers();
        Render();
        try
        {
            var codex = Codex.ReadAsync(ToolCommand.FindCodex());
            var agy = Agy.ReadAsync(ToolCommand.FindAgy(), preferences);
            var gemini = GeminiWindow.ReadAsync();
            await Task.WhenAll(codex, agy, gemini);
            if (exiting) return;
            var codexData = await codex;
            var google = await agy;
            var geminiQuota = await gemini;
            geminiQuota = geminiCache.Merge(geminiQuota, DateTimeOffset.Now);
            entries[Provider.Codex] = new(codexData.Quota, codexData.Models);
            entries[Provider.Gemini] = new(geminiQuota, google.Gemini);
            entries[Provider.Antigravity] = new(google.Quota, google.Antigravity);
            checkedAt = DateTimeOffset.Now;
        }
        finally
        {
            busy = false;
            if (!exiting) Render();
        }
    }

    private async Task SelectAsync(Provider provider, ModelOption? model, Effort? effort)
    {
        if (busy || exiting || (provider == Provider.Codex && model is null)) return;
        var entry = entries[provider];
        busy = true;
        Render();
        try
        {
            if (provider == Provider.Codex)
            {
                var command = ToolCommand.FindCodex() ?? throw new IOException("Codex CLI unavailable.");
                await Codex.SaveAsync(command, model!, effort);
            }
            else preferences.Save(provider, effort?.Argument ?? model?.StandaloneArgument);
            var selection = new ModelSelection(model?.Id, effort?.Id);
            entries[provider] = entry with { Models = entry.Models with
                { Selection = selection, Status = entry.Models.Options.Count > 0 ? null : entry.Models.Status } };
        }
        catch (Exception error) when (Codex.Expected(error))
        {
            entries[provider] = entry with { Models = entry.Models with { Status = "未能保存模型设置。" } };
        }
        finally
        {
            busy = false;
            if (!exiting) Render();
        }
    }

    private void ImportGemini()
    {
        if (busy) return;
        QuotaReport report;
        try { report = QuotaParsers.Gemini(Clipboard.GetText()); }
        catch (ExternalException) { report = QuotaReport.Unavailable("暂时无法访问剪贴板。"); }
        var entry = entries[Provider.Gemini];
        if (report.Rows.Count == 0)
        {
            entries[Provider.Gemini] = entry with { Quota = entry.Quota with
                { Status = "请复制用量限制页中的百分比和重置时间。" } };
        }
        else
        {
            var now = DateTimeOffset.Now;
            entries[Provider.Gemini] = entry with { Quota = geminiCache.Merge(
                report with { Status = $"从剪贴板读取于 {now:HH:mm}。" }, now) };
        }
        Render();
    }

    private void ExpireGemini()
    {
        var now = DateTimeOffset.Now;
        if (exiting || !geminiCache.Expire(now)) return;
        var expired = QuotaReport.Unavailable("读数已过重置时间，请刷新 Gemini 用量页面。");
        entries[Provider.Gemini] = entries[Provider.Gemini] with { Quota = geminiCache.Merge(expired, now) };
        Render();
    }

    private void SetAutoOrchestration(bool enabled)
    {
        if (exiting || enabled == autoOrchestration) return;
        try
        {
            preferences.SaveAutoOrchestration(enabled);
            autoOrchestration = enabled;
            orchestrationStatus = null;
        }
        catch (Exception error) when (Codex.Expected(error))
        {
            orchestrationStatus = "未能保存自动编排开关。";
        }
        Render();
    }

    private DateTime GetTakeoverWriteUtc() =>
        File.Exists(preferences.ActiveTakeoversPath) ? File.GetLastWriteTimeUtc(preferences.ActiveTakeoversPath) : DateTime.MinValue;

    private void PollTakeovers()
    {
        if (exiting) return;
        var currentWrite = GetTakeoverWriteUtc();
        var hasActive = takeovers.Any(t => t.IsActive);
        if (!hasActive && currentWrite == lastTakeoverWriteUtc) return;
        lastTakeoverWriteUtc = currentWrite;

        var latest = preferences.ReadTakeovers();
        var newlyFinished = latest.Where(t => t.IsTerminal && notifiedTakeoverIds.Add(t.Id)).ToArray();
        var changed = !takeovers.SequenceEqual(latest);
        takeovers = latest;
        if (changed) Render();

        foreach (var item in newlyFinished)
        {
            var title = item.State == "cancelled" ? "AI 额度：后台接力已取消"
                : item.State == "completed" ? "AI 额度：后台接力已完成" : "AI 额度：后台接力异常结束";
            var branchNote = string.IsNullOrEmpty(item.Branch) ? "" : $" ({item.Branch})";
            var body = $"{item.RepoName}{branchNote}：{item.DirectionLabel} {item.StateBadge}";
            icon.ShowBalloonTip(5000, title, body, item.State is "completed" or "cancelled" ? ToolTipIcon.Info : ToolTipIcon.Warning);
        }
    }

    private void ClearFinishedTakeovers()
    {
        preferences.ClearFinishedTakeovers();
        lastTakeoverWriteUtc = GetTakeoverWriteUtc();
        takeovers = preferences.ReadTakeovers();
        Render();
    }

    private void Render()
    {
        orchestrationMenuItem.Checked = autoOrchestration;
        panel.Render(entries, busy, checkedAt, autoOrchestration, orchestrationStatus, takeovers);
        var values = Enum.GetValues<Provider>().Select(provider => entries[provider].Quota.Lowest).ToArray();
        var nextIcon = MeterIcon.Create(values);
        icon.Icon = nextIcon;
        renderedIcon?.Dispose();
        renderedIcon = nextIcon;
        var activeCount = takeovers.Count(t => t.IsActive);
        var prefix = activeCount == 0 ? "" : (activeCount > 1 ? $"⇄{activeCount} · " : "⇄ · ");
        var labels = Enum.GetValues<Provider>().Select((provider, index) =>
            $"{provider} {(values[index] is { } percentage ? QuotaRow.FormatPercent(percentage) : "—")}");
        var tooltip = prefix + string.Join(" · ", labels);
        icon.Text = tooltip.Length <= 127 ? tooltip : tooltip[..127];
    }

    protected override void ExitThreadCore()
    {
        exiting = true;
        updates.Dispose();
        takeoverUpdates.Dispose();
        icon.Visible = false;
        icon.ContextMenuStrip?.Dispose();
        icon.Dispose();
        renderedIcon?.Dispose();
        panel.Dispose();
        base.ExitThreadCore();
    }
}

internal static partial class MeterIcon
{
    internal static readonly Color[] Accents = [Color.FromArgb(67, 199, 167), Color.FromArgb(245, 173, 110), Color.FromArgb(116, 163, 255)];

    [LibraryImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static partial bool DestroyIcon(IntPtr handle);

    public static Icon Create(double?[] values)
    {
        using var canvas = new Bitmap(32, 32);
        using var graphics = Graphics.FromImage(canvas);
        using var track = new SolidBrush(Color.FromArgb(100, 132, 145, 162));
        for (var i = 0; i < values.Length; i++)
        {
            var x = 3 + i * 10;
            graphics.FillRectangle(track, x, 4, 6, 24);
            if (values[i] is not { } value) continue;
            var height = Math.Max(2, (float)(value / 100 * 24));
            using var fill = new SolidBrush(Accents[i]);
            graphics.FillRectangle(fill, x, 28 - height, 6, height);
        }
        var handle = canvas.GetHicon();
        try { using var native = Icon.FromHandle(handle); return (Icon)native.Clone(); }
        finally { DestroyIcon(handle); }
    }
}
