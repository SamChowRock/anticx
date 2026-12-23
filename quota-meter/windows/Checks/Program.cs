using AiQuota;
using System.Text.Json;

static void Check(bool condition, string name)
{
    if (!condition) throw new InvalidOperationException(name);
}

var now = DateTimeOffset.FromUnixTimeSeconds(1000);
using var codex = JsonDocument.Parse("""
    {"rateLimitsByLimitId":{"codex":{"limitId":"codex","primary":{"usedPercent":78,"windowDurationMins":300,"resetsAt":2000},
    "secondary":{"usedPercent":100,"windowDurationMins":10080,"resetsAt":2500}}}}
    """);
var codeQuota = QuotaParsers.Codex(codex.RootElement, now);
Check(codeQuota.Rows.Count == 2 && codeQuota.Lowest == 0 && codeQuota.Rows[0].Reset?.ToUnixTimeSeconds() == 2000,
    "Codex windows and real zero");
Check(QuotaParsers.Codex(codex.RootElement, now.AddHours(1)).Lowest is null, "Expired Codex windows");

using var agy = JsonDocument.Parse("""
    {"status":"SUCCESS","num_turns":0,"command":{"data":{"groups":[{"name":"Gemini Models","buckets":[
    {"window":"5h","remaining_fraction":0.29,"reset_time":"2099-12-22T18:00:00Z"},
    {"window":"weekly","remaining_fraction":0},{"window":"daily","remaining_amount":14},{"window":"monthly"}]}]}}}
    """);
var agyQuota = QuotaParsers.Antigravity(agy.RootElement, now);
Check(agyQuota.Lowest == 0 && agyQuota.Rows.Select(row => row.Display).SequenceEqual(["29%", "0%", "14"]),
    "Antigravity counts, percentages and missing buckets");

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

var models = """
    Fetching available models...
    gemini-4-neon-low	Gemini 4 Neon (Low)
    gemini-4-neon-high	Gemini 4 Neon (High)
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
