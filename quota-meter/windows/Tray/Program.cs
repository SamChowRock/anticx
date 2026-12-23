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
    private readonly Dictionary<Provider, PanelEntry> entries = Enum.GetValues<Provider>()
        .ToDictionary(provider => provider, _ => new PanelEntry(QuotaReport.Unavailable("正在读取…"), new([], new(null, null))));
    private readonly ToolStripMenuItem orchestrationMenuItem = new("自动编排");
    private Icon? renderedIcon;
    private DateTimeOffset? checkedAt;
    private DateTimeOffset? geminiRecordedAt;
    private bool autoOrchestration;
    private string? orchestrationStatus;
    private bool busy;
    private bool exiting;

    public Tray()
    {
        autoOrchestration = preferences.ReadAutoOrchestration();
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
        panel.ImportRequested += ImportGemini;
        panel.ExitRequested += ExitThread;
        updates.Tick += async (_, _) => await RefreshAsync();
        updates.Start();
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
            if (geminiQuota.Rows.Count > 0) geminiRecordedAt = DateTimeOffset.Now;
            else if (geminiRecordedAt is { } last)
                geminiQuota = entries[Provider.Gemini].Quota with { Status = $"上次读取于 {last:HH:mm}。请保留用量限制页面。" };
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
            geminiRecordedAt = DateTimeOffset.Now;
            entries[Provider.Gemini] = entry with { Quota = report with
                { Status = $"从剪贴板读取于 {geminiRecordedAt:HH:mm}。" } };
        }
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

    private void Render()
    {
        orchestrationMenuItem.Checked = autoOrchestration;
        panel.Render(entries, busy, checkedAt, autoOrchestration, orchestrationStatus);
        var values = Enum.GetValues<Provider>().Select(provider => entries[provider].Quota.Lowest).ToArray();
        var nextIcon = MeterIcon.Create(values);
        icon.Icon = nextIcon;
        renderedIcon?.Dispose();
        renderedIcon = nextIcon;
        var labels = Enum.GetValues<Provider>().Select((provider, index) =>
            $"{provider} {(values[index] is { } percentage ? QuotaRow.FormatPercent(percentage) : "—")}");
        icon.Text = string.Join(" · ", labels);
    }

    protected override void ExitThreadCore()
    {
        exiting = true;
        updates.Dispose();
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
    internal static readonly Color[] Accents = [Color.FromArgb(67, 199, 167), Color.FromArgb(116, 163, 255), Color.FromArgb(245, 173, 110)];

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
