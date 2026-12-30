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

        let screenshotTime = calendar.date(from: DateComponents(year: 2026, month: 12, day: 27, hour: 13, minute: 24))!
        let reported = GeminiQuota.parse("""
            Your plan's limits determine how much you can use Gemini over time. Learn more Updated 826 min ago Current usage
            6% used
            Resets at 01:51 Weekly limit 2% used Resets Dec 29 at 08:51 Use AI credits
            """, now: screenshotTime)
        let reportedWindows = reported.groups.flatMap(\.windows)
        precondition(reportedWindows.map(\.display) == ["94%", "98%"])
        precondition(reportedWindows[0].reset == calendar.date(from: DateComponents(year: 2026, month: 12, day: 27,
                                                                                    hour: 1, minute: 51)))
        precondition(MenuBarEntry.entries(from: [.gemini: reported], now: screenshotTime).last?.menuBarText == "G —")

        let chinese = GeminiQuota.parse("""
            更新于 2 分钟前 当前用量 当前用量
            已使用 100％
            重置时间：今天 22:51 每週上限 90,5％ 已使用 12月29日下午 8:51 重設
            """, now: now).groups.flatMap(\.windows)
        precondition(chinese.map(\.remaining) == [0, 9.5])
        precondition(chinese.map(\.sourceUpdatedAt) == [now.addingTimeInterval(-120), now.addingTimeInterval(-120)])
        precondition(chinese[0].reset == windows[0].reset)
        precondition(chinese[1].reset == calendar.date(from: DateComponents(year: 2026, month: 12, day: 29,
                                                                            hour: 20, minute: 51)))
        let webText = "刚刚更新\n当前用量\ninfo\n已使用 8%\n重置时间：16:51\n每周限额\n重置时间：12月29日8:51\n已使用 4%"
        let web = GeminiQuota.readWebUsage(webText, now: screenshotTime)
        precondition(MenuBarEntry.entries(from: [.gemini: web], now: screenshotTime).last?.menuBarText == "G 5h 92% w 96%")
        let outdatedWeb = GeminiQuota.readWebUsage(
            webText.replacingOccurrences(of: "刚刚更新", with: "更新于 11 分钟前"), now: screenshotTime)
        precondition(outdatedWeb.groups.isEmpty)
        precondition(outdatedWeb.retryAfter != nil)
        let loginWindow = GeminiQuota.webReading(status: "close_login_window", now: screenshotTime)
        let transientFailure = GeminiQuota.webReading(status: "unavailable", now: screenshotTime)
        precondition(loginWindow.retryAfter == GeminiQuota.loginWindowRetryDelay)
        precondition(transientFailure.retryAfter != nil)
        for failure in [loginWindow, transientFailure, outdatedWeb] {
            let retried = GeminiQuota.retainingFreshWebWindows(failure, from: web, now: screenshotTime)
            precondition(MenuBarEntry.entries(from: [.gemini: retried], now: screenshotTime).last?.menuBarText == "G 5h 92% w 96%")
            precondition(retried.message == failure.message && retried.retryAfter == failure.retryAfter)
            precondition(retried.groups.flatMap(\.windows).map(\.sourceUpdatedAt) == [screenshotTime, screenshotTime])
            let expired = GeminiQuota.retainingFreshWebWindows(
                failure, from: web, now: screenshotTime.addingTimeInterval(GeminiQuota.maximumLiveAge))
            precondition(expired.groups.isEmpty)
        }
        let loginRequired = GeminiQuota.webReading(status: "login", now: screenshotTime)
        precondition(loginRequired.action == .geminiWebLogin && loginRequired.retryAfter == nil)
        precondition(GeminiQuota.parse("Current usage 3000% used Weekly limit Loading").groups.isEmpty)
        precondition(GeminiQuota.parse("Current usage Loading Use AI credits 99% used").groups.isEmpty)

        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let url = directory.appendingPathComponent("quota.json")
        let staleCache = GeminiQuotaCache(url: directory.appendingPathComponent("stale.json"))
        let stale = staleCache.merge(reported, now: screenshotTime)
        precondition(stale.groups.flatMap(\.windows).map(\.displayWithSource) == ["98%（缓存）"])
        let unknown = GeminiQuota.parse("Current usage 0% used Weekly limit 0% used", now: screenshotTime)
        let unknownResult = staleCache.merge(unknown, now: screenshotTime)
        precondition(unknownResult.groups.flatMap(\.windows).map(\.displayWithSource) == ["98%（缓存）"])
        precondition(GeminiQuotaCache(url: url).merge(english, now: now).groups.flatMap(\.windows).count == 2)
        let cache = GeminiQuotaCache(url: url)
        let staleAfter = now.addingTimeInterval(8 * 60)
        precondition(MenuBarEntry.entries(from: [.gemini: english], now: now).last?.menuBarText == "G 5h 100% w 83%")
        precondition(MenuBarEntry.entries(from: [.gemini: english], now: staleAfter).last?.menuBarText == "G —")
        let unavailable = Reading(message: "授权提示", action: .allowAccessibility)
        let restored = cache.merge(unavailable, now: now.addingTimeInterval(60))
        precondition(restored.groups.flatMap(\.windows).map(\.displayWithSource) == ["100%（缓存）", "83%（缓存）"])
        precondition(MenuBarEntry.entries(from: [.gemini: restored]).last?.menuBarText == "G —")
        precondition(restored.action == .allowAccessibility && restored.message?.contains("授权提示") == true)

        let firstReset = windows[0].reset!
        let afterReset = cache.merge(unavailable, now: firstReset)
        precondition(afterReset.groups.flatMap(\.windows).map(\.kind) == [.weekly])
        let partial = GeminiQuota.parse("Updated just now Current usage 25% used", now: firstReset)
        let updated = cache.merge(partial, now: firstReset)
        precondition(updated.groups.flatMap(\.windows).map(\.displayWithSource) == ["75%", "83%（缓存）"])
        let entry = MenuBarEntry.entries(from: [.gemini: updated], now: firstReset).last
        precondition(entry?.menuBarText == "G 5h 75%" && entry?.weeklyRemaining == nil)
        let afterMaximumAge = cache.merge(unavailable, now: firstReset.addingTimeInterval(5 * 3600))
        precondition(afterMaximumAge.groups.flatMap(\.windows).map(\.kind) == [.weekly])
        precondition(cache.merge(unavailable, now: windows[1].reset!).groups.isEmpty)
        try Data("corrupt".utf8).write(to: url)
        precondition(cache.merge(unavailable, now: now).groups.isEmpty)

        precondition(Provider.allCases == [.codex, .antigravity, .gemini])
        precondition(MenuBarEntry.entries(from: [:]).map(\.code) == ["Cx", "A", "G"])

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
