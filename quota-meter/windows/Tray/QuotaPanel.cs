using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Linq;
using System.Windows.Forms;
using Microsoft.Win32;

namespace AiQuota;

internal sealed class QuotaPanel : Form
{
    private static bool Dark =>
        Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            "AppsUseLightTheme", 1) is 0 && !SystemInformation.HighContrast;
    private static Color Canvas => Dark ? Color.FromArgb(28, 32, 39) : SystemColors.Window;
    private static Color Surface => Dark ? Color.FromArgb(38, 44, 53) : Color.FromArgb(243, 246, 249);
    private static Color Primary => Dark ? Color.FromArgb(235, 240, 245) : SystemColors.WindowText;
    private static Color Muted => Dark ? Color.FromArgb(168, 181, 196) : Color.FromArgb(74, 88, 104);
    private static Color Rule => Dark ? Color.FromArgb(58, 68, 80) : Color.FromArgb(211, 221, 231);
    private static Color Low => Dark ? Color.FromArgb(255, 178, 128) : Color.FromArgb(161, 58, 21);
    private static Color Ok => Dark ? Color.FromArgb(108, 214, 158) : Color.FromArgb(27, 118, 68);
    private static Color Active => Dark ? Color.FromArgb(116, 175, 255) : Color.FromArgb(22, 92, 188);

    private readonly TableLayoutPanel root = Stack();
    private readonly TableLayoutPanel header = Pair();
    private readonly TableLayoutPanel orchestration = Stack();
    private readonly TableLayoutPanel footer = Pair();
    private readonly Label headerTitle = Label("AI 额度", bold: true, large: true);
    private readonly Label orchestrationTitle = Label("自动编排", bold: true);
    private readonly Panel viewport = new() { AutoScroll = true, Dock = DockStyle.Fill, Margin = Padding.Empty };
    private readonly Label checkedLabel = Label("每 5 分钟刷新", muted: true);
    private readonly Label orchestrationHint = Label("已关闭：仅用当前 Agent，忽略其他", muted: true);
    private readonly CheckBox orchestrationToggle = new()
    {
        Text = "启用", AutoSize = true, ForeColor = Primary, Margin = new Padding(8, 4, 0, 0),
        Anchor = AnchorStyles.Right, AccessibleName = "自动编排"
    };
    private sealed record GeminiWebModeItem(string Id, string Title)
    {
        public override string ToString() => Title;
    }

    private static readonly GeminiWebModeItem[] GeminiWebModes =
    [
        new("auto", "自动"),
        new("helium", "Helium (快速)"),
        new("neon", "Neon (深度)")
    ];

    private readonly Label geminiWebTitle = Label("Gemini 网页卸载", bold: true);
    private readonly Label geminiWebHint = Label("已关闭：不调用 Gemini 网页独立额度", muted: true);
    private readonly Button geminiWebLogin = Button("登录");
    private readonly CheckBox geminiWebToggle = new()
    {
        Text = "启用", AutoSize = true, ForeColor = Primary, Margin = new Padding(6, 4, 0, 0),
        Anchor = AnchorStyles.Right, AccessibleName = "Gemini 网页卸载"
    };
    private readonly TableLayoutPanel geminiWebModeRow = Pair();
    private readonly Label geminiWebModeLabel = Label("网页模式", muted: true);
    private readonly ComboBox geminiWebModeCombo = Combo("网页模式");
    private readonly Button refresh = Button("刷新");
    private readonly Button closeButton = Button("退出");
    private readonly TableLayoutPanel details = Stack();
    private Rectangle anchor;
    private bool syncingToggle;

    public event Action? RefreshRequested;
    public event Action<Provider, ModelOption?, Effort?>? ModelRequested;
    public event Action<bool>? AutoOrchestrationChanged;
    public event Action<bool>? GeminiWebOffloadChanged;
    public event Action<string>? GeminiWebModelChanged;
    public event Action? GeminiWebLoginRequested;
    public event Action? ClearTakeoversRequested;
    public event Action? ImportRequested;
    public event Action? ExitRequested;
    public event Action? ThemeChanged;

    public QuotaPanel()
    {
        Text = "AI 额度";
        AccessibleName = Text;
        AutoScaleMode = AutoScaleMode.Dpi;
        Font = SystemFonts.MessageBoxFont ?? SystemFonts.DefaultFont;
        BackColor = Canvas;
        ForeColor = Primary;
        ShowInTaskbar = false;
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        Padding = new Padding(1);
        KeyPreview = true;
        KeyDown += (_, args) =>
        {
            if (args.KeyCode == Keys.Escape && !AnyOpenList(details)) Hide();
            if (args.Control && args.KeyCode == Keys.R && refresh.Enabled) RefreshRequested?.Invoke();
        };
        Deactivate += (_, _) => { if (!AnyOpenList(details)) Hide(); };

        root.AutoSize = false;
        root.Dock = DockStyle.Fill;
        root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        root.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        root.RowStyles.Add(new RowStyle(SizeType.AutoSize));

        header.BackColor = Surface;
        header.Padding = new Padding(14, 11, 14, 11);
        header.Controls.Add(headerTitle, 0, 0);
        refresh.Click += (_, _) => RefreshRequested?.Invoke();
        header.Controls.Add(refresh, 1, 0);
        root.Controls.Add(header, 0, 0);

        orchestration.BackColor = Canvas;
        orchestration.Padding = new Padding(14, 8, 14, 8);
        var autoRow = Pair();
        var orchestrationText = Stack();
        Add(orchestrationText, orchestrationTitle);
        Add(orchestrationText, orchestrationHint);
        autoRow.Controls.Add(orchestrationText, 0, 0);
        orchestrationToggle.CheckedChanged += (_, _) =>
        {
            if (!syncingToggle) AutoOrchestrationChanged?.Invoke(orchestrationToggle.Checked);
        };
        autoRow.Controls.Add(orchestrationToggle, 1, 0);
        Add(orchestration, autoRow);

        var geminiRow = Pair();
        geminiRow.Margin = new Padding(0, 6, 0, 0);
        var geminiText = Stack();
        Add(geminiText, geminiWebTitle);
        Add(geminiText, geminiWebHint);
        geminiRow.Controls.Add(geminiText, 0, 0);
        var geminiActions = new FlowLayoutPanel
        {
            AutoSize = true, WrapContents = false, FlowDirection = FlowDirection.LeftToRight,
            Anchor = AnchorStyles.Right, Margin = Padding.Empty, Padding = Padding.Empty
        };
        geminiWebLogin.Click += (_, _) => GeminiWebLoginRequested?.Invoke();
        geminiWebToggle.CheckedChanged += (_, _) =>
        {
            if (!syncingToggle) GeminiWebOffloadChanged?.Invoke(geminiWebToggle.Checked);
        };
        geminiActions.Controls.Add(geminiWebLogin);
        geminiActions.Controls.Add(geminiWebToggle);
        geminiRow.Controls.Add(geminiActions, 1, 0);
        Add(orchestration, geminiRow);

        geminiWebModeRow.Margin = new Padding(0, 3, 0, 0);
        geminiWebModeCombo.Items.AddRange(GeminiWebModes);
        geminiWebModeCombo.SelectedIndex = 0;
        geminiWebModeCombo.SelectionChangeCommitted += (_, _) =>
        {
            if (!syncingToggle && geminiWebModeCombo.SelectedItem is GeminiWebModeItem selected)
                GeminiWebModelChanged?.Invoke(selected.Id);
        };
        geminiWebModeRow.Controls.Add(geminiWebModeLabel, 0, 0);
        geminiWebModeRow.Controls.Add(geminiWebModeCombo, 1, 0);
        geminiWebModeRow.Visible = false;
        Add(orchestration, geminiWebModeRow);
        root.Controls.Add(orchestration, 0, 1);

        details.Dock = DockStyle.Top;
        details.Padding = new Padding(12, 9, 12, 9);
        viewport.Controls.Add(details);
        root.Controls.Add(viewport, 0, 2);

        footer.BackColor = Surface;
        footer.Padding = new Padding(14, 7, 14, 7);
        footer.Controls.Add(checkedLabel, 0, 0);
        closeButton.Click += (_, _) => ExitRequested?.Invoke();
        footer.Controls.Add(closeButton, 1, 0);
        root.Controls.Add(footer, 0, 3);
        Controls.Add(root);
        SystemEvents.UserPreferenceChanged += OnUserPreferenceChanged;
    }

    private void OnUserPreferenceChanged(object? sender, UserPreferenceChangedEventArgs args)
    {
        if (args.Category is not (UserPreferenceCategory.General or UserPreferenceCategory.Color or UserPreferenceCategory.Accessibility))
            return;
        if (IsDisposed || !IsHandleCreated) return;
        void RefreshTheme()
        {
            if (IsDisposed) return;
            ApplyChromeTheme();
            ThemeChanged?.Invoke();
        }
        if (InvokeRequired) BeginInvoke(RefreshTheme);
        else RefreshTheme();
    }

    private void ApplyChromeTheme()
    {
        BackColor = Canvas;
        ForeColor = Primary;
        viewport.BackColor = Canvas;
        header.BackColor = Surface;
        headerTitle.ForeColor = Primary;
        orchestration.BackColor = Canvas;
        orchestrationTitle.ForeColor = Primary;
        orchestrationHint.ForeColor = Muted;
        orchestrationToggle.ForeColor = Primary;
        geminiWebTitle.ForeColor = Primary;
        geminiWebHint.ForeColor = Muted;
        geminiWebToggle.ForeColor = Primary;
        geminiWebModeLabel.ForeColor = Muted;
        geminiWebModeCombo.BackColor = Canvas;
        geminiWebModeCombo.ForeColor = Primary;
        footer.BackColor = Surface;
        checkedLabel.ForeColor = Muted;
        foreach (var btn in new[] { refresh, closeButton, geminiWebLogin })
        {
            btn.ForeColor = Primary;
            btn.BackColor = Canvas;
            btn.FlatAppearance.BorderColor = Rule;
        }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing) SystemEvents.UserPreferenceChanged -= OnUserPreferenceChanged;
        base.Dispose(disposing);
    }

    protected override CreateParams CreateParams
    {
        get
        {
            var parameters = base.CreateParams;
            parameters.ClassStyle |= 0x00020000; // CS_DROPSHADOW
            return parameters;
        }
    }

    public void Place(Rectangle workArea)
    {
        anchor = workArea;
        var width = Math.Min(Scale(352), workArea.Width - Scale(12));
        var contentHeight = details.GetPreferredSize(new Size(width - 2, 0)).Height;
        var height = Math.Min(contentHeight + Scale(204), workArea.Height - Scale(18));
        Bounds = new Rectangle(workArea.Right - width - Scale(6), workArea.Bottom - height - Scale(6), width, height);
    }

    public void Render(IReadOnlyDictionary<Provider, PanelEntry> state, bool busy, DateTimeOffset? checkedAt,
        bool autoOrchestration, string? orchestrationStatus = null, IReadOnlyList<TakeoverItem>? takeovers = null,
        bool? modelBusy = null, bool geminiWebOffload = false, string? geminiWebStatus = null,
        string geminiWebModel = "auto")
    {
        var scroll = -viewport.AutoScrollPosition.Y;
        var modelsDisabled = modelBusy ?? busy;
        ApplyChromeTheme();
        syncingToggle = true;
        orchestrationToggle.Checked = autoOrchestration;
        geminiWebToggle.Checked = geminiWebOffload;
        geminiWebModeRow.Visible = geminiWebOffload;
        geminiWebModeCombo.SelectedItem = GeminiWebModes.FirstOrDefault(m => m.Id == geminiWebModel) ?? GeminiWebModes[0];
        syncingToggle = false;
        orchestrationHint.Text = orchestrationStatus ?? (autoOrchestration
            ? "已开启：允许跨 Agent 协作与接力"
            : "已关闭：仅用当前 Agent，忽略其他");
        geminiWebHint.Text = geminiWebStatus ?? (geminiWebOffload
            ? (autoOrchestration
                ? "已开启：只读思考与盲审可走无头网页"
                : "已开启（需同时打开上方「自动编排」）")
            : "已关闭：不调用 Gemini 网页独立额度");
        refresh.Enabled = !busy;
        refresh.Text = busy ? "刷新中…" : "刷新";
        checkedLabel.Text = checkedAt is { } checkedTime ? $"检查于 {checkedTime:HH:mm}" : "每 5 分钟刷新";
        details.SuspendLayout();
        foreach (var old in details.Controls.Cast<Control>().ToArray()) old.Dispose();
        details.RowStyles.Clear();
        details.RowCount = 0;
        if (takeovers is { Count: > 0 })
            Add(details, TakeoverCard(takeovers));
        foreach (var provider in Enum.GetValues<Provider>())
            Add(details, Card(provider, state[provider], busy, modelsDisabled));
        details.ResumeLayout(performLayout: true);
        if (Visible && !anchor.IsEmpty) Place(anchor);
        viewport.AutoScrollPosition = new Point(0, scroll);
    }

    private Control TakeoverCard(IReadOnlyList<TakeoverItem> takeovers)
    {
        var card = Stack();
        card.BackColor = Surface;
        card.Padding = new Padding(12, 8, 12, 8);
        card.Margin = new Padding(0, 0, 0, 8);
        var head = Pair();
        head.Controls.Add(Label("后台接力", bold: true), 0, 0);
        if (takeovers.Any(item => item.IsTerminal))
        {
            var clear = Button("清除已完成");
            clear.Click += (_, _) => ClearTakeoversRequested?.Invoke();
            head.Controls.Add(clear, 1, 0);
        }
        Add(card, head);
        foreach (var item in takeovers)
        {
            var row = Pair();
            var left = Stack();
            var repoTitle = string.IsNullOrEmpty(item.Branch) ? item.RepoName : $"{item.RepoName} · {item.Branch}";
            Add(left, Label(repoTitle, bold: true));
            Add(left, Label(item.DirectionLabel, muted: true));
            row.Controls.Add(left, 0, 0);
            var right = new FlowLayoutPanel
            {
                AutoSize = true, WrapContents = false, FlowDirection = FlowDirection.LeftToRight,
                Margin = Padding.Empty, Anchor = AnchorStyles.Right
            };
            if (!string.IsNullOrWhiteSpace(item.LogPath))
            {
                var logButton = Button("日志");
                var logPath = item.LogPath!;
                logButton.Click += (_, _) =>
                {
                    try { Process.Start(new ProcessStartInfo(logPath) { UseShellExecute = true }); }
                    catch { }
                };
                right.Controls.Add(logButton);
            }
            var badge = Label(item.StateBadge, bold: true);
            badge.ForeColor = item.IsActive ? Active : item.State == "completed" ? Ok : Low;
            right.Controls.Add(badge);
            row.Controls.Add(right, 1, 0);
            Add(card, row);
            if (!string.IsNullOrWhiteSpace(item.Summary))
            {
                var summary = Label(item.Summary!, muted: true);
                summary.MaximumSize = new Size(Scale(300), 0);
                Add(card, summary);
            }
        }
        return card;
    }

    private Control Card(Provider provider, PanelEntry entry, bool busy, bool modelsDisabled)
    {
        var card = Stack();
        card.BackColor = Surface;
        card.Padding = new Padding(12, 8, 12, 9);
        card.Margin = new Padding(0, 0, 0, 8);
        var title = Label(provider.ToString(), bold: true, large: true);
        title.ForeColor = Dark ? MeterIcon.Accents[(int)provider] : Primary;
        Add(card, title);
        string? group = null;
        foreach (var row in entry.Quota.Rows)
        {
            if (row.Group is { Length: > 0 } name && name != group)
            {
                group = name;
                var displayGroup = row.GroupKind switch
                {
                    QuotaGroupKind.AntigravityGemini => $"{name} (A)",
                    QuotaGroupKind.AntigravityCC => $"{name} (cc)",
                    _ => name
                };
                Add(card, Label(displayGroup, muted: true));
            }
            var pair = Pair();
            var left = Stack();
            Add(left, Label(row.Window));
            if (row.ResetDisplay is { } reset) Add(left, Label(reset, muted: true));
            pair.Controls.Add(left, 0, 0);
            var value = Label(row.Display, bold: true);
            value.AccessibleName = $"剩余 {row.Display}";
            if (row.Remaining <= 15) value.ForeColor = Low;
            pair.Controls.Add(value, 1, 0);
            Add(card, pair);
        }
        if (entry.Quota.Status is { } quotaStatus) Add(card, Label(quotaStatus, muted: true));
        if (provider == Provider.Gemini)
        {
            var controls = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, Margin = Padding.Empty };
            var open = Button("打开用量页");
            open.Click += (_, _) => Process.Start(new ProcessStartInfo(GeminiWindow.UsageUrl) { UseShellExecute = true });
            controls.Controls.Add(open);
            var import = Button("读取剪贴板");
            import.Enabled = !busy;
            import.Click += (_, _) => ImportRequested?.Invoke();
            controls.Controls.Add(import);
            Add(card, controls);
        }
        Add(card, new Panel { Height = 1, Dock = DockStyle.Top, BackColor = Rule, Margin = new Padding(0, 5, 0, 5) });
        AddSelectors(card, provider, entry.Models, modelsDisabled);
        return card;
    }

    private void AddSelectors(TableLayoutPanel card, Provider provider, ModelCatalog catalog, bool busy)
    {
        var options = catalog.Options.ToArray();
        var slot = catalog.Selection;
        var current = options.FirstOrDefault(option => option.Id == slot.Model);
        var models = Combo("默认模型");
        var baseLabel = provider == Provider.Codex ? "自动" : "按协作规则";
        if (provider != Provider.Codex || slot.Model is null) models.Items.Add(baseLabel);
        if (slot.Model is not null && current is null) models.Items.Add(slot.Model);
        models.Items.AddRange(options);
        models.SelectedItem = (object?)current ?? slot.Model ?? baseLabel;
        models.Enabled = !busy && (options.Length > 0 || (provider != Provider.Codex && slot.Model != null));
        models.SelectionChangeCommitted += (_, _) =>
        {
            if (models.SelectedItem is ModelOption next)
                ModelRequested?.Invoke(provider, next, next.ChooseEffort(slot.Effort));
            else if (provider != Provider.Codex && Equals(models.SelectedItem, baseLabel))
                ModelRequested?.Invoke(provider, null, null);
        };
        Add(card, Selector("默认模型", models));
        var efforts = Combo("推理档位");
        var levels = current?.Efforts ?? [];
        if (slot.Effort is null) efforts.Items.Add("自动");
        else if (!levels.Any(level => level.Id == slot.Effort)) efforts.Items.Add(new Effort(slot.Effort, ""));
        efforts.Items.AddRange(levels.ToArray());
        efforts.SelectedItem = (object?)levels.FirstOrDefault(tier => tier.Id == slot.Effort)
            ?? (efforts.Items.Count > 0 ? efforts.Items[0] : null);
        efforts.Enabled = !busy && levels.Count > 0;
        efforts.SelectionChangeCommitted += (_, _) =>
        {
            if (efforts.SelectedItem is Effort { Argument.Length: > 0 } effort && current is not null)
                ModelRequested?.Invoke(provider, current, effort);
        };
        Add(card, Selector("推理档位", efforts));
        if (catalog.Status is { } status) Add(card, Label(status, muted: true));
    }

    private int Scale(int px) => (int)Math.Round(px * DeviceDpi / 96.0);

    private static Control Selector(string caption, ComboBox value)
    {
        var line = Pair();
        line.Controls.Add(Label(caption, muted: true), 0, 0);
        line.Controls.Add(value, 1, 0);
        return line;
    }

    private static bool AnyOpenList(Control parent) => parent.Controls.Cast<Control>()
        .Any(child => child is ComboBox { DroppedDown: true } || AnyOpenList(child));

    private static TableLayoutPanel Stack()
    {
        var table = new TableLayoutPanel { ColumnCount = 1, AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink,
            Dock = DockStyle.Fill, Margin = Padding.Empty, GrowStyle = TableLayoutPanelGrowStyle.AddRows };
        table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        return table;
    }

    private static TableLayoutPanel Pair()
    {
        var table = new TableLayoutPanel { ColumnCount = 2, AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink,
            Dock = DockStyle.Fill, Margin = Padding.Empty };
        table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        table.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        return table;
    }

    private static void Add(TableLayoutPanel list, Control item)
    {
        var row = list.RowCount++;
        list.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        list.Controls.Add(item, 0, row);
    }

    private static Label Label(string text, bool muted = false, bool bold = false, bool large = false)
    {
        var label = new Label { Text = text, AutoSize = true, ForeColor = muted ? Muted : Primary,
            Margin = new Padding(0, 3, 4, 3), Anchor = AnchorStyles.Left };
        if (bold || large)
        {
            var baseFont = SystemFonts.MessageBoxFont ?? SystemFonts.DefaultFont;
            var font = new Font(baseFont.FontFamily, baseFont.Size + (large ? 2 : 0), bold ? FontStyle.Bold : baseFont.Style);
            label.Font = font;
            label.Disposed += (_, _) => font.Dispose();
        }
        return label;
    }

    private static Button Button(string text)
    {
        var button = new Button { Text = text, AutoSize = true, FlatStyle = FlatStyle.Flat, ForeColor = Primary,
            BackColor = Canvas, Margin = new Padding(0, 1, 6, 1), Padding = new Padding(4, 1, 4, 1) };
        button.FlatAppearance.BorderColor = Rule;
        return button;
    }

    private static ComboBox Combo(string caption) => new()
    {
        AccessibleName = caption, Width = 151, DropDownWidth = 210, DropDownStyle = ComboBoxStyle.DropDownList,
        Margin = new Padding(0, 2, 0, 2), FlatStyle = FlatStyle.Flat, BackColor = Canvas, ForeColor = Primary
    };
}
