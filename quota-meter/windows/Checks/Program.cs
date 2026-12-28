using AiQuota;
using System.Text.Json;

static void Check(bool condition, string name)
{
    if (!condition) throw new InvalidOperationException(name);
}

var now = DateTimeOffset.FromUnixTimeSeconds(1000);
Check(Enum.GetValues<Provider>().SequenceEqual([Provider.Codex, Provider.Antigravity, Provider.Gemini]),
    "Provider order in the panel and tray");
using var codex = JsonDocument.Parse("""
    {"rateLimitsByLimitId":{"codex":{"limitId":"codex","primary":{"usedPercent":78,"windowDurationMins":300,"resetsAt":2000},
    "secondary":{"usedPercent":100,"windowDurationMins":10080,"resetsAt":2500}}}}
    """);
var codeQuota = QuotaParsers.Codex(codex.RootElement, now);
Check(codeQuota.Rows.Count == 2 && codeQuota.Lowest == 0 && codeQuota.Rows[0].Reset?.ToUnixTimeSeconds() == 2000,
    "Codex windows and real zero");
Check(QuotaParsers.Codex(codex.RootElement, now.AddHours(1)).Lowest is null, "Expired Codex windows");

using var agy = JsonDocument.Parse("""
    {"status":"SUCCESS","num_turns":0,"command":{"data":{"groups":[
    {"name":"Gemini Models","buckets":[
    {"id":"gemini-5h","window":"5h","remaining_fraction":0.29,"reset_time":"2099-12-22T18:00:00Z"},
    {"id":"gemini-weekly","remaining_fraction":0},{"window":"daily","remaining_amount":14},{"window":"monthly"}]},
    {"name":"Claude / Third-Party","buckets":[{"id":"3p-5h","remaining_fraction":0.5}]}]}}}
    """);
var agyQuota = QuotaParsers.Antigravity(agy.RootElement, now);
Check(agyQuota.Lowest == 0 && agyQuota.HasGroup(QuotaGroupKind.AntigravityGemini)
    && agyQuota.HasGroup(QuotaGroupKind.AntigravityCC)
    && agyQuota.LowestFor(QuotaGroupKind.AntigravityCC) == 50
    && agyQuota.Rows.Select(row => row.Display).SequenceEqual(["29%", "0%", "14", "50%"])
    && agyQuota.Rows[1].Window == "每周" && agyQuota.Rows[3].Window == "5 小时",
    "Antigravity counts, percentages, ID suffixes, group classification and missing buckets");

var gemini = QuotaParsers.Gemini("""
    Current usage
    0% used
    Resets at 21:51 Weekly limit 17% used Resets Dec 29 at 08:51 Use AI credits
    """);
Check(gemini.Rows.Select(row => row.Display).SequenceEqual(["100%", "83%"])
    && gemini.Rows[0].ResetDisplay == "21:51 重置" && gemini.Rows[1].ResetDisplay == "12月29日 08:51 重置",
    "Gemini visible labels and reset formatting");
Check(QuotaParsers.Gemini("当前用量 已使用 100％ 明天重置 每周限制 90％ 已使用").Lowest == 0,
    "Gemini simplified Chinese and full-width percent");
Check(QuotaParsers.Gemini("Current usage Loading Weekly limit Loading").Lowest is null, "Unavailable Gemini windows");

var captured = new DateTimeOffset(2026, 12, 24, 20, 0, 0, TimeSpan.FromHours(8));
var missing = QuotaReport.Unavailable("offline");
var cache = new GeminiQuotaCache();
Check(cache.Merge(gemini, captured).Rows.Count == 2, "Gemini captures both windows");
Check(cache.Merge(missing, captured.AddMinutes(110)).Rows.Count == 2, "Gemini fallback before reset");
Check(cache.Merge(missing, captured.AddMinutes(111)).Rows.Single().Window == "每周", "5h expires at reset");
Check(cache.Merge(QuotaParsers.Gemini("Current usage 20% used"), captured.AddHours(2)).Rows.Count == 2,
    "Partial read retains only unexpired missing windows");
Check(cache.Merge(missing, captured.AddHours(7)).Rows.Single().Remaining == 83, "No reset: five-hour cap");
Check(cache.Merge(missing, captured.AddDays(4).AddHours(12).AddMinutes(51)).Rows.Count == 0, "Weekly reset");
cache.Merge(QuotaParsers.Gemini("Weekly limit 90% used"), captured);
cache.Merge(QuotaParsers.Gemini("Current usage 10% used"), captured.AddDays(6));
Check(cache.Merge(missing, captured.AddDays(7)).Rows.Count == 0, "Partial reads never extend weekly TTL");
cache.Merge(QuotaParsers.Gemini("当前用量 已使用 15% 今天 下午 9:15 重置"), captured);
Check(cache.Merge(missing, captured.AddMinutes(75)).Rows.Count == 0, "Chinese reset time");
cache.Merge(QuotaParsers.Gemini("Current usage 95% used Resets at 10:30 PM"), captured);
Check(cache.Merge(missing, captured.AddMinutes(149)).Rows.Count == 1 && cache.Expire(captured.AddMinutes(150)),
    "Timer expiry without a refresh");
Check(cache.Merge(new QuotaReport([new("5 小时", 1, Reset: captured)]), captured).Rows.Count == 0,
    "Already reset data is discarded");
cache.Merge(QuotaParsers.Gemini("Weekly limit 1% used Resets Jan 2 at 01:00"), captured.AddDays(6));
Check(cache.Merge(missing, captured.AddDays(8)).Rows.Count == 1
    && cache.Merge(missing, captured.AddDays(8).AddHours(5)).Rows.Count == 0, "Weekly year boundary");
var janFirst = new DateTimeOffset(2027, 1, 1, 0, 10, 0, TimeSpan.FromHours(8));
Check(cache.Merge(QuotaParsers.Gemini("Weekly limit 50% used Resets Dec 31 at 23:55"), janFirst).Rows.Count == 0,
    "Stale December reset on Jan 1 expires immediately");

var models = """
    Fetching available models...
    gemini-4-neon-low	Gemini 4 Neon (Low)
    gemini-4-neon-high  Gemini 4 Neon (High)
    gemini-4-neon-high	Duplicate
    gemini-4-carbon-max	Gemini 4 Carbon (Max)
    gemini-pro-orchestrator	Orchestrator
    claude-opus-5-5-high	Claude Opus 5.5 (High)
    claude-opus-5-5-xhigh	Claude Opus 5.5 (Extra High)
    gpt-oss-120b	GPT OSS
    """;
var geminiCatalog = Catalogs.Agy(models, Provider.Gemini, "gemini-4-neon-high");
Check(geminiCatalog.Options.Select(option => option.Id).SequenceEqual(["gemini-4-neon", "gemini-4-carbon"])
    && geminiCatalog.Selection == new ModelSelection("gemini-4-neon", "high")
    && geminiCatalog.Options[0].Efforts.Select(effort => effort.Id).SequenceEqual(["low", "high"]),
    "Gemini compatible effort variants");
var antiCatalog = Catalogs.Agy(models, Provider.Antigravity, "claude-opus-5-5-xhigh");
Check(antiCatalog.Options.Any(option => option.StandaloneArgument == "gpt-oss-120b")
    && antiCatalog.Options.Single(option => option.Id == "claude-opus-5-5").Efforts.Count == 2,
    "Antigravity model groups");
Check(Catalogs.Agy(models, Provider.Antigravity, "claude-opus-5-5-low").Status is not null,
    "Removed effort does not silently replace a saved selection");

var directory = Directory.CreateTempSubdirectory("quota-win-fixture").FullName;
try
{
    var preferences = new Preferences(directory);
    preferences.Save(Provider.Gemini, "gemini-4-neon-high");
    preferences.Save(Provider.Antigravity, "claude-opus-5-5-xhigh");
    Check(preferences.Read(Provider.Gemini) == "gemini-4-neon-high"
        && preferences.Read(Provider.Antigravity) == "claude-opus-5-5-xhigh", "Independent selections");
    preferences.Save(Provider.Gemini, null);
    Check(preferences.Read(Provider.Gemini) is null && preferences.Read(Provider.Antigravity) is not null, "Clearing one selection");
    Check(!preferences.ReadAutoOrchestration(), "Auto orchestration defaults to off");
    preferences.SaveAutoOrchestration(true);
    Check(preferences.ReadAutoOrchestration(), "Auto orchestration enables cleanly");
    preferences.SaveAutoOrchestration(false);
    Check(!preferences.ReadAutoOrchestration(), "Auto orchestration disables cleanly");
    Check(!preferences.ReadGeminiWebOffload(), "Gemini web offload defaults to off");
    preferences.SaveGeminiWebOffload(true);
    Check(preferences.ReadGeminiWebOffload(), "Gemini web offload enables cleanly");
    Check(preferences.ReadGeminiWebModel() == "auto", "Gemini web mode defaults to auto");
    preferences.SaveGeminiWebModel("neon");
    Check(preferences.ReadGeminiWebModel() == "neon", "Gemini web mode persists neon");
    File.WriteAllText(preferences.GeminiWebEndpointPath, """{"cdp_url":"http://127.0.0.1:9222","port":9222,"pid":-1,"headful":false}""");
    preferences.SaveGeminiWebOffload(false);
    Check(!preferences.ReadGeminiWebOffload() && !File.Exists(preferences.GeminiWebEndpointPath),
        "Disabling Gemini web offload stops and clears warm headless endpoint");

    File.WriteAllText(preferences.ActiveTakeoversPath, """
        {
          "version": 1,
          "items": [
            {"id": "run-live", "pid": 100, "repo_name": "anticx", "branch": "main", "from_agent": "codex", "target": "agy", "mode": "resume", "state": "running", "summary": "执行：run_command", "log_path": "C:\\temp\\progress.log", "updated_at": "2099-12-24T07:00:00Z"},
            {"id": "run-dead", "pid": 200, "repo_name": "anticx", "branch": "main", "from_agent": "agy", "target": "codex", "mode": "fresh", "state": "running", "updated_at": "2099-12-24T06:55:00Z"},
            {"id": "run-done", "pid": 300, "repo_name": "demo", "branch": "feat", "from_agent": "codex", "target": "agy", "mode": "fresh", "state": "completed", "exit_code": 0, "completed_at": "2099-12-24T06:50:00Z"}
          ]
        }
        """);
    var parsedTakeovers = preferences.ReadTakeovers(
        now: DateTimeOffset.Parse("2099-12-24T07:05:00Z"),
        isPidAlive: pid => pid == 100);
    var cancelled = parsedTakeovers[0] with { State = "cancelled", ExitCode = 130 };
    Check(cancelled.IsTerminal && cancelled.StateBadge == "已取消", "User cancellation is terminal");
    Check(parsedTakeovers.Count == 3
        && parsedTakeovers[0].Id == "run-live" && parsedTakeovers[0].IsActive && parsedTakeovers[0].StateBadge == "增量续跑中…"
        && parsedTakeovers[0].Summary == "执行：run_command" && parsedTakeovers[0].LogPath == "C:\\temp\\progress.log"
        && parsedTakeovers.Single(x => x.Id == "run-dead").State == "interrupted"
        && parsedTakeovers.Single(x => x.Id == "run-done").StateBadge == "已完成",
        "Takeover feed parsing and dead-PID reconciliation");
    preferences.ClearFinishedTakeovers(isPidAlive: pid => pid == 100);
    Check(preferences.ReadTakeovers(now: DateTimeOffset.Parse("2099-12-24T07:05:00Z"), isPidAlive: pid => pid == 100).Count == 1,
        "Clear finished takeovers retains active PID");
}
finally { Directory.Delete(directory, recursive: true); }
Console.WriteLine("Quota windows, Gemini visible usage, eligible reasoning levels, and separate model preferences passed.");

if (args is ["--codex", var binary])
{
    var live = await Codex.ReadAsync(new ToolCommand(binary, []));
    Check(live.Quota.Rows.Count > 0, "Live Codex quota read");
    Check(live.Models.Options.Count > 0 && live.Models.Options.Any(model => model.Efforts.Count > 1),
        "Live Codex model and reasoning directory");
    Console.WriteLine($"Codex App Server returned {live.Quota.Rows.Count} quota windows and {live.Models.Options.Count} available models.");
}
