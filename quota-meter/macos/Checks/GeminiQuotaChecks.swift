import Foundation

@main
struct GeminiQuotaChecks {
    static func main() throws {
        let calendar = Calendar(identifier: .gregorian)
        let now = calendar.date(from: DateComponents(year: 2026, month: 12, day: 24, hour: 20))!
        let english = GeminiQuota.parse("""
            Your plan's limits determine how much you can use Gemini over time. Learn more Updated 2 min ago Current usage
            0% used
            Resets at 10:51 PM Weekly limit 17% used Resets Dec 29 at 08:51 Use AI credits 0 credits remaining
            Advanced settings
            """, now: now)
        let windows = english.groups.flatMap(\.windows)
        precondition(windows.map(\.display) == ["100%", "83%"])
        precondition(windows[0].reset == calendar.date(from: DateComponents(year: 2026, month: 12, day: 24,
                                                                            hour: 22, minute: 51)))
        precondition(windows[1].reset == calendar.date(from: DateComponents(year: 2026, month: 12, day: 29,
                                                                            hour: 8, minute: 51)))

        let chinese = GeminiQuota.parse("""
            当前用量 当前用量
            已使用 100％
            重置时间：今天 22:51 每週上限 90,5％ 已使用 12月29日下午 8:51 重設
            """, now: now).groups.flatMap(\.windows)
        precondition(chinese.map(\.remaining) == [0, 9.5])
        precondition(chinese[0].reset == windows[0].reset)
        precondition(chinese[1].reset == calendar.date(from: DateComponents(year: 2026, month: 12, day: 29,
                                                                            hour: 20, minute: 51)))
        precondition(GeminiQuota.parse("Current usage 3000% used Weekly limit Loading").groups.isEmpty)
        precondition(GeminiQuota.parse("Current usage Loading Use AI credits 99% used").groups.isEmpty)

        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let url = directory.appendingPathComponent("quota.json")
        precondition(GeminiQuotaCache(url: url).merge(english, now: now).groups.flatMap(\.windows).count == 2)
        let cache = GeminiQuotaCache(url: url)
        let unavailable = Reading(message: "授权提示", action: .allowAccessibility)
        let restored = cache.merge(unavailable, now: now.addingTimeInterval(60))
        precondition(restored.groups.flatMap(\.windows).map(\.display) == ["100%", "83%"])
        precondition(restored.action == .allowAccessibility && restored.message?.contains("授权提示") == true)

        let firstReset = windows[0].reset!
        let afterReset = cache.merge(unavailable, now: firstReset)
        precondition(afterReset.groups.flatMap(\.windows).map(\.kind) == [.weekly])
        let partial = GeminiQuota.parse("Current usage 25% used", now: firstReset)
        let updated = cache.merge(partial, now: firstReset)
        precondition(updated.groups.flatMap(\.windows).map(\.display) == ["75%", "83%"])
        let afterMaximumAge = cache.merge(unavailable, now: firstReset.addingTimeInterval(5 * 3600))
        precondition(afterMaximumAge.groups.flatMap(\.windows).map(\.kind) == [.weekly])
        precondition(cache.merge(unavailable, now: windows[1].reset!).groups.isEmpty)
        try Data("corrupt".utf8).write(to: url)
        precondition(cache.merge(unavailable, now: now).groups.isEmpty)

        precondition(Provider.allCases == [.codex, .antigravity, .gemini])
        precondition(MenuBarEntry.entries(from: [:]).map(\.code) == ["Cx", "A", "cc", "G"])

        let feedURL = directory.appendingPathComponent("active-takeovers.json")
        try Data("""
            {
              "version": 1,
              "items": [
                {
                  "id": "run-cancel", "state": "cancelled", "exit_code": 130
                },
                {
                  "id": "run-live",
                  "pid": 100,
                  "repo_name": "anticx",
                  "branch": "main",
                  "from_agent": "agy",
                  "target": "codex",
                  "mode": "fresh",
                  "state": "running",
                  "summary": "修改文件：QuotaMeter.swift",
                  "log_path": "/tmp/progress.log",
                  "updated_at": "2026-12-24T20:00:00Z"
                }
              ]
            }
            """.utf8).write(to: feedURL)
        let takeovers = TakeoverMonitor.read(at: feedURL, now: now, pidChecker: { $0 == 100 })
        precondition(takeovers.count == 2)
        precondition(takeovers[1].isTerminal && takeovers[1].stateBadge == "已取消")
        precondition(takeovers[0].summary == "修改文件：QuotaMeter.swift")
        precondition(takeovers[0].logPath == "/tmp/progress.log")
        let lock = open(feedURL.path + ".lock", O_CREAT | O_RDWR, 0o600)
        precondition(lock >= 0 && flock(lock, LOCK_EX | LOCK_NB) == 0)
        TakeoverMonitor.clearFinished(at: feedURL, pidChecker: { _ in false })
        precondition(TakeoverMonitor.read(at: feedURL, now: now, pidChecker: { _ in true }).count == 2)
        close(lock)
        TakeoverMonitor.clearFinished(at: feedURL, pidChecker: { _ in false })
        precondition(TakeoverMonitor.read(at: feedURL, now: now).isEmpty)

        // Read-only catalog refresh must not rewrite Antigravity's app state file.
        let modelPref = directory.appendingPathComponent("antigravity-model")
        try Data("gemini-4-carbon-medium\n".utf8).write(to: modelPref)
        let appState = directory.appendingPathComponent("antigravity_state.pbtxt")
        let cliSettings = directory.appendingPathComponent("settings.json")
        try Data("last_selected_agent_model:  MODEL_PLACEHOLDER_M401\n".utf8).write(to: appState)
        _ = AgyRoute.antigravity.catalog(ids: ["gemini-4-carbon-medium"], at: modelPref)
        let beforeSelect = try String(contentsOf: appState, encoding: .utf8)
        precondition(beforeSelect.contains("MODEL_PLACEHOLDER_M401"))
        try AgyRoute.antigravity.select(model: "gemini-4-carbon", effort: "medium", at: modelPref,
                                        cliSettingsURL: cliSettings, appStateURL: appState)
        let afterSelect = try String(contentsOf: appState, encoding: .utf8)
        precondition(afterSelect.contains("MODEL_PLACEHOLDER_M437"))

        print("Gemini English and Chinese parsing, cache expiry and recovery, takeover feed, and provider order passed.")
    }
}
