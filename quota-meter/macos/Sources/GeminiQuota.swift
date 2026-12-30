import AppKit
import ApplicationServices

enum GeminiQuota {
    static let bundleID = "com.google.GeminiMacOS"
    // Allow two polling intervals before treating Gemini's own timestamp as stale.
    static let maximumLiveAge: TimeInterval = 10 * 60
    static let loginWindowRetryDelay: TimeInterval = 10
    private static let webRetryDelay: TimeInterval = 30
    private static let webUnavailable = Reading(message: "Gemini 网页用量暂时无法读取，将自动重试。",
                                                retryAfter: webRetryDelay)
    private static let webNodeRequired = Reading(message: "Gemini 网页后台刷新需要 Node.js 22 或更高版本。")
    private static let panelNames = [
        "usage limits", "usage",
        "用量限额", "用量限制", "使用限制", "使用量限制", "使用额度", "用量上限",
    ]
    private static let reloadNames = ["reload", "refresh", "刷新", "重新载入", "重新加载", "重新載入"]
    private static let settingsPrefixes = ["settings", "设置", "設定"]
    private static var backgroundPreference: URL {
        AutoOrchestration.preferencesDirectory.appendingPathComponent("gemini-background-quota")
    }

    static var readsInBackground: Bool { AutoOrchestration.isEnabled(at: backgroundPreference) }

    static func setReadsInBackground(_ enabled: Bool) throws {
        try AutoOrchestration.setEnabled(enabled, at: backgroundPreference)
        if !enabled && !(AutoOrchestration.isEnabled() && GeminiWebOffload.isEnabled()) {
            GeminiWebOffload.stopWarmHeadless()
        }
    }

    static func read() -> Reading {
        readsInBackground ? readWeb() : GeminiQuotaCache.local.merge(readPage())
    }

    private struct WebResponse: Decodable {
        let status: String
        let text: String?
    }

    private static func backgroundNode() -> URL? {
        let home = FileManager.default.homeDirectoryForCurrentUser
        let nvm = home.appendingPathComponent(".nvm/versions/node", isDirectory: true)
        let versions = (try? FileManager.default.contentsOfDirectory(at: nvm, includingPropertiesForKeys: nil)) ?? []
        let managedNodes = versions.sorted {
            $0.lastPathComponent.compare($1.lastPathComponent, options: .numeric) == .orderedDescending
        }
            .map { $0.appendingPathComponent("bin/node") }
        let standardNodes = ["/opt/homebrew/bin/node", "/usr/local/bin/node"].map { URL(fileURLWithPath: $0) }
        let search = [executable(named: "node")].compactMap { $0 } + managedNodes + standardNodes
        var checked = Set<URL>()
        return search.first { node in
            guard checked.insert(node).inserted, FileManager.default.isExecutableFile(atPath: node.path),
                  let response = try? Command(node, ["--version"], timeout: 2).collect(), response.status == 0,
                  let version = String(data: response.data, encoding: .utf8), version.hasPrefix("v"),
                  let major = version.dropFirst().split(separator: ".").first.flatMap({ Int($0) })
            else { return false }
            return major >= 22
        }
    }

    static func readWeb() -> Reading {
        guard let node = backgroundNode() else { return webNodeRequired }
        guard let runner = Bundle.main.url(forResource: "gemini_web", withExtension: "mjs") else { return webUnavailable }
        guard let result = try? Command(node, [runner.path, "quota", "--timeout", "20"], timeout: 30).collect(),
              result.status == 0, let response = try? JSONDecoder().decode(WebResponse.self, from: result.data)
        else { return webUnavailable }
        return webReading(status: response.status, text: response.text)
    }

    static func webReading(status: String, text: String? = nil, now: Date = .now) -> Reading {
        switch status {
        case "ok":
            return text.map { readWebUsage($0, now: now) } ?? webUnavailable
        case "login":
            return Reading(message: "请在专用 Chrome 窗口登录用于查询额度的 Google 账号，完成后关闭该窗口。",
                           action: .geminiWebLogin)
        case "close_login_window":
            return Reading(message: "请关闭专用 Gemini 登录窗口，关闭后会自动读取用量。",
                           retryAfter: loginWindowRetryDelay)
        case "node_version":
            return webNodeRequired
        default:
            return webUnavailable
        }
    }

    static func readWebUsage(_ text: String, now: Date = .now) -> Reading {
        let windows = parse(text, now: now).groups.flatMap(\.windows).filter { $0.isCurrentGemini(at: now) }
        guard !windows.isEmpty else {
            return Reading(message: "Gemini 网页尚未提供可确认的最新用量，将自动重试。", retryAfter: webRetryDelay)
        }
        return Reading(groups: [QuotaGroup(name: "", windows: windows)])
    }

    static func retainingFreshWebWindows(_ reading: Reading, from previous: Reading?, now: Date = .now) -> Reading {
        guard reading.retryAfter != nil, reading.groups.isEmpty else { return reading }
        let windows = previous?.groups.flatMap(\.windows).filter { $0.isCurrentGemini(at: now) } ?? []
        guard !windows.isEmpty else { return reading }
        var result = reading
        result.groups = [QuotaGroup(name: "", windows: windows)]
        return result
    }

    private static func readPage() -> Reading {
        guard AXIsProcessTrusted() else {
            return Reading(message: "读取 Gemini 需要辅助功能权限。如果开关已打开，请在系统设置中重新添加并允许当前版本的「AI 额度」。", action: .allowAccessibility)
        }
        let apps = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
            .filter { !$0.isTerminated }
        var lastError: AXError = .success

        for app in apps {
            let application = accessibilityApplication(for: app)
            let (windows, result) = candidateWindowsWithRetry(of: application)
            if let page = findUsagePage(in: windows) {
                let initial = parse(page.contents.text)
                guard let reload = page.contents.reload else { return initial }
                if page.contents.reloadEnabled {
                    guard AXUIElementPerformAction(reload, kAXPressAction as CFString) == .success else { return initial }
                }
                let reloadDeadline = ProcessInfo.processInfo.systemUptime + 6
                while true {
                    let remaining = reloadDeadline - ProcessInfo.processInfo.systemUptime
                    guard remaining > 0 else { break }
                    Thread.sleep(forTimeInterval: min(0.45, remaining))
                    let current = panelContents(page.window)
                    let now = Date.now
                    let reading = parse(current.text, now: now)
                    if current.reload != nil && current.reloadEnabled,
                       reading.groups.flatMap(\.windows).contains(where: { $0.isCurrentGemini(at: now) }) {
                        return reading
                    }
                }
                if !initial.groups.isEmpty { return initial }
                return Reading(message: "Gemini 页面仍在加载，请稍后刷新。", action: .openGemini)
            }
            if result != .success { lastError = result }
        }

        switch lastError {
        case .apiDisabled:
            return Reading(message: "辅助功能授权不可用，请在设置中重新允许「AI 额度」。", action: .allowAccessibility)
        case .cannotComplete:
            return Reading(message: "Gemini 窗口暂时无响应，请稍后刷新。", action: .openGemini)
        default:
            return Reading(message: "请打开 Gemini 用量限额页面以读取额度。", action: .openGemini)
        }
    }

    static func openUsageLimits() async -> Bool {
        guard AXIsProcessTrusted() else { return false }
        let workspace = NSWorkspace.shared
        guard let url = workspace.urlForApplication(withBundleIdentifier: bundleID) else { return false }
        let config = NSWorkspace.OpenConfiguration()
        config.activates = true
        // Reopen an already running app, which may have no windows or menu yet.
        guard let app = try? await workspace.openApplication(at: url, configuration: config) else { return false }
        let application = accessibilityApplication(for: app)

        let (windows, _) = candidateWindows(of: application)
        if let page = findUsagePage(in: windows) {
            _ = AXUIElementPerformAction(page.window, kAXRaiseAction as CFString)
            return true
        }

        var openedSettings = false
        for _ in 0..<12 {
            if let window = findSettingsWindow(in: application) {
                if isUsagePanel(window) { return true }
                _ = AXUIElementPerformAction(window, kAXRaiseAction as CFString)
                if selectUsageLimitsRow(in: window) {
                    for _ in 0..<12 {
                        try? await Task.sleep(for: .milliseconds(200))
                        let (updated, _) = candidateWindows(of: application)
                        if findUsagePage(in: updated) != nil { return true }
                    }
                    return false
                }
            }
            if !openedSettings { openedSettings = openSettingsMenu(in: application, appName: app.localizedName) }
            try? await Task.sleep(for: .milliseconds(200))
        }
        return false
    }

    private static func accessibilityApplication(for app: NSRunningApplication) -> AXUIElement {
        let application = AXUIElementCreateApplication(app.processIdentifier)
        AXUIElementSetMessagingTimeout(application, 0.75)
        return application
    }

    private static func candidateWindowsWithRetry(of application: AXUIElement) -> ([AXUIElement], AXError) {
        var lastResult: AXError = .success
        for attempt in 0..<3 {
            let (windows, result) = candidateWindows(of: application)
            if result == .success || !windows.isEmpty {
                return (windows, .success)
            }
            lastResult = result
            guard result == .cannotComplete else { break }
            if attempt < 2 { Thread.sleep(forTimeInterval: 0.3) }
        }
        return ([], lastResult)
    }

    private static func candidateWindows(of application: AXUIElement) -> ([AXUIElement], AXError) {
        var windowValue: CFTypeRef?
        let windowResult = AXUIElementCopyAttributeValue(application, kAXWindowsAttribute as CFString, &windowValue)
        let windows = windowValue as? [AXUIElement] ?? []
        let extra = [kAXFocusedWindowAttribute, kAXMainWindowAttribute]
            .compactMap { key -> AXUIElement? in
                guard let value = attribute(application, key), CFGetTypeID(value) == AXUIElementGetTypeID()
                else { return nil }
                return unsafeBitCast(value, to: AXUIElement.self)
            }
        var unique: [AXUIElement] = []
        for window in extra + windows where !unique.contains(where: { CFEqual($0, window) }) {
            unique.append(window)
        }
        return (unique, windowResult)
    }

    private static func normalizedLabel(_ text: String) -> String {
        text.precomposedStringWithCompatibilityMapping
            .trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }

    private static func isUsagePanel(_ window: AXUIElement) -> Bool {
        let title = normalizedLabel(attribute(window, kAXTitleAttribute) as? String ?? "")
        return panelNames.contains { title == $0 || title.hasSuffix(" — \($0)") }
    }

    private struct PanelContents {
        let text: String
        let reload: AXUIElement?
        let reloadEnabled: Bool
    }

    private static func findUsagePage(in windows: [AXUIElement]) -> (window: AXUIElement, contents: PanelContents)? {
        if let window = windows.first(where: isUsagePanel) {
            return (window, panelContents(window))
        }
        for window in windows.prefix(5) where isSettingsWindow(window) {
            let contents = panelContents(window)
            if !parse(contents.text).groups.isEmpty { return (window, contents) }
        }
        return nil
    }

    private static func openSettingsMenu(in application: AXUIElement, appName: String?) -> Bool {
        guard let menu = elementAttribute(application, kAXMenuBarAttribute) else { return false }
        let items = attribute(menu, kAXChildrenAttribute) as? [AXUIElement] ?? []
        let appMenu = items.first {
            let title = normalizedLabel(attribute($0, kAXTitleAttribute) as? String ?? "")
            return title == "gemini" || title == appName.map(normalizedLabel)
        } ?? items.dropFirst().first
        guard let appMenu else { return false }

        let keys = [kAXRoleAttribute, kAXTitleAttribute, kAXChildrenAttribute]
        func pressSettings() -> Bool {
            visit(appMenu, keys: keys, limit: 120, timeout: 1.5) { node, values in
                guard values[0] as? String == kAXMenuItemRole,
                      let title = values[1] as? String,
                      settingsPrefixes.contains(where: { normalizedLabel(title).hasPrefix($0) })
                else { return false }
                return AXUIElementPerformAction(node, kAXPressAction as CFString) == .success
            }
        }
        if pressSettings() { return true }
        guard AXUIElementPerformAction(appMenu, kAXPressAction as CFString) == .success else { return false }
        if pressSettings() { return true }
        _ = AXUIElementPerformAction(appMenu, kAXCancelAction as CFString)
        return false
    }

    private static func findSettingsWindow(in application: AXUIElement) -> AXUIElement? {
        let (windows, _) = candidateWindows(of: application)
        if let usage = windows.first(where: isUsagePanel) { return usage }
        return windows.first(where: isSettingsWindow)
    }

    private static func isSettingsWindow(_ window: AXUIElement) -> Bool {
        let title = normalizedLabel(attribute(window, kAXTitleAttribute) as? String ?? "")
        if settingsPrefixes.contains(title) { return true }
        return visit(window, keys: [kAXIdentifierAttribute, kAXChildrenAttribute], limit: 100, timeout: 0.4) {
            _, values in values[0] as? String == "settings_search_field"
        }
    }

    private static func findUsageLimitsNode(in window: AXUIElement) -> AXUIElement? {
        let keys = [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute, kAXChildrenAttribute]
        var found: AXUIElement?
        _ = visit(window, keys: keys, limit: 800, timeout: 1.5) { node, values in
            let labels = values.dropLast().compactMap { ($0 as? String).map(normalizedLabel) }
            guard labels.contains(where: panelNames.contains) else { return false }
            found = node
            return true
        }
        return found
    }

    private static func selectUsageLimitsRow(in window: AXUIElement) -> Bool {
        guard let node = findUsageLimitsNode(in: window) else { return false }
        var current: AXUIElement? = node
        var usageRow: AXUIElement?
        for _ in 0..<8 {
            guard let element = current else { break }
            let role = attribute(element, kAXRoleAttribute) as? String ?? ""
            if role == kAXRowRole { usageRow = element }
            if let usageRow, [kAXOutlineRole, kAXTableRole, kAXListRole].contains(role),
               AXUIElementSetAttributeValue(element, kAXSelectedRowsAttribute as CFString, [usageRow] as CFArray) == .success {
                return true
            }
            if CFEqual(element, window) { break }
            current = elementAttribute(element, kAXParentAttribute)
        }
        if let usageRow,
           AXUIElementSetAttributeValue(usageRow, kAXSelectedAttribute as CFString, kCFBooleanTrue) == .success {
            return true
        }
        return AXUIElementPerformAction(node, kAXPressAction as CFString) == .success
    }

    static func parse(_ text: String, now: Date = .now) -> Reading {
        let text = text.precomposedStringWithCompatibilityMapping
        let updatedAt = sourceUpdateDate(in: text, now: now)
        let sections: [(String, QuotaWindowKind, String)] = [
            ("5 小时", .fiveHour, #"(?i)\bcurrent usage\b|\b5[ -]hour (?:usage|limit)\b|当前用量|当前使用量|目前用量|目前使用量|5\s*小[時时](?:用量|额度|額度|限额|限額|限制)"#),
            ("每周", .weekly, #"(?i)\bweekly (?:limit|usage)\b|每[周週](?:用量)?(?:限[制额額]|上限|[额額]度)|[周週](?:限[额額]|[额額]度)"#),
        ]
        let headings = sections.flatMap { title, kind, pattern -> [(String, QuotaWindowKind, Range<String.Index>)] in
            guard let regex = try? NSRegularExpression(pattern: pattern) else { return [] }
            return regex.matches(in: text, range: NSRange(text.startIndex..., in: text)).compactMap { heading in
                Range(heading.range, in: text).map { (title, kind, $0) }
            }
        }.sorted { $0.2.lowerBound < $1.2.lowerBound }

        var windows: [QuotaWindowKind: QuotaWindow] = [:]
        for (index, heading) in headings.enumerated() {
            let end = index + 1 < headings.count ? headings[index + 1].2.lowerBound : text.endIndex
            let reported = String(text[heading.2.upperBound..<end])
            let endOfQuota = reported.range(
                of: #"(?i)\buse (?:google )?ai credits\b|\badvanced settings\b|使用\s*AI\s*(?:点数|點數|积分|積分)|高级设置|進階設定"#,
                options: .regularExpression
            )?.lowerBound ?? reported.endIndex
            let body = String(reported[..<endOfQuota])
            let usedPatterns = [
                #"(?i)(?<![\d.,])(\d{1,3}(?:[.,]\d+)?)\s*%\s*used\b"#,
                #"(?:已使用|已用|使用了)\s*(\d{1,3}(?:[.,]\d+)?)\s*%"#,
                #"(?<![\d.,])(\d{1,3}(?:[.,]\d+)?)\s*%\s*(?:已使用|已用)"#,
            ]
            let used = usedPatterns.lazy.compactMap { match($0, in: body) }.first
            guard let value = used.flatMap({ Double($0.replacingOccurrences(of: ",", with: ".")) }),
                  (0...100).contains(value)
            else { continue }
            let reset = match(#"(?i)(\bResets?[ \t]+[^\r\n]+|[^\r\n]*(?:重置|重設|刷新)[^\r\n]*)"#, in: body)?
                .trimmingCharacters(in: .whitespacesAndNewlines)
            windows[heading.1] = QuotaWindow(title: heading.0, kind: heading.1, remaining: 100 - value,
                                            reset: reset.flatMap { resetDate($0, kind: heading.1, now: updatedAt ?? now) },
                                            resetText: reset, sourceUpdatedAt: updatedAt)
        }
        guard !windows.isEmpty else {
            return Reading(message: "Gemini 用量限额页面暂未显示可读的百分比。", action: .openGemini)
        }
        let ordered = windows.values.sorted { $0.kind < $1.kind }
        return Reading(groups: [QuotaGroup(name: "", windows: ordered)])
    }

    private static func sourceUpdateDate(in text: String, now: Date) -> Date? {
        if text.range(of: #"(?i)\bupdated\s+just now\b|刚刚更新|剛剛更新|更新[于於]?\s*刚刚|更新[于於]?\s*剛剛"#,
                      options: .regularExpression) != nil { return now }
        let chineseAge = #"(\d+)\s*(秒|分钟|分鐘|分|小时|小時|天)\s*前"#
        let elapsed = captures(#"(?i)\bupdated\s+(\d+)\s*(seconds?|secs?|s|minutes?|mins?|hours?|hrs?|days?)\s+ago\b"#, in: text)
            ?? captures(#"更新[于於]?:?\s*"# + chineseAge, in: text)
            ?? captures(chineseAge + #"\s*更新"#, in: text)
        guard let elapsed, let amount = elapsed[0], let count = Int(amount), let unit = elapsed[1] else { return nil }
        let scale: TimeInterval
        switch unit.lowercased().first {
        case "s", "秒": scale = 1
        case "m", "分": scale = 60
        case "h", "小": scale = 3600
        case "d", "天": scale = 86400
        default: return nil
        }
        let age = Double(count) * scale
        guard age <= 365 * 86400 else { return nil }
        return now.addingTimeInterval(-age)
    }

    private static func resetDate(_ text: String, kind: QuotaWindowKind, now: Date) -> Date? {
        guard let clock = captures(#"(?i)(?:(上午|下午)\s*)?(?<!\d)(\d{1,2}):(\d{2})(?:[ \t]*(AM|PM))?"#, in: text),
              let hourText = clock[1], var hour = Int(hourText),
              let minuteText = clock[2], let minute = Int(minuteText), minute < 60 else { return nil }
        if let meridiem = clock[0] ?? clock[3] {
            guard (1...12).contains(hour) else { return nil }
            hour = hour % 12 + (["pm", "下午"].contains(meridiem.lowercased()) ? 12 : 0)
        }
        guard hour < 24 else { return nil }

        let calendar = Calendar(identifier: .gregorian)
        var day = calendar.dateComponents([.year, .month, .day], from: now)
        day.hour = hour
        day.minute = minute
        let months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
        let english = captures(#"(?i)\b([a-z]{3})[a-z]*\s+(\d{1,2})\s+at\b"#, in: text)
        let chinese = captures(#"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号號]"#, in: text)
        if let date = english ?? chinese, let monthText = date[0],
           let month = Int(monthText) ?? months.firstIndex(of: monthText.lowercased()).map({ $0 + 1 }),
           let dayText = date[1], let dayOfMonth = Int(dayText),
           let currentYear = day.year, let currentMonth = day.month {
            day.month = month
            day.day = dayOfMonth
            // Usage resets can cross New Year and the labels omit the year.
            if currentMonth == 12 && month == 1 { day.year = currentYear + 1 }
            if currentMonth == 1 && month == 12 { day.year = currentYear - 1 }
            return day.isValidDate(in: calendar) ? calendar.date(from: day) : nil
        }

        guard let today = calendar.date(from: day) else { return nil }
        if text.range(of: #"(?i)\btomorrow\b|明天|明日"#, options: .regularExpression) != nil {
            return calendar.date(byAdding: .day, value: 1, to: today)
        }
        if today >= now || text.range(of: #"(?i)\btoday\b|今天|今日"#, options: .regularExpression) != nil {
            return today
        }
        guard let tomorrow = calendar.date(byAdding: .day, value: 1, to: today) else { return nil }
        // A time-only five-hour reset can roll past midnight, within its own window.
        if kind == .fiveHour, tomorrow.timeIntervalSince(now) > 5 * 3600 + 60 { return today }
        return tomorrow
    }

    private static func match(_ pattern: String, in text: String) -> String? {
        captures(pattern, in: text)?.first ?? nil
    }

    private static func captures(_ pattern: String, in text: String) -> [String?]? {
        guard let regex = try? NSRegularExpression(pattern: pattern),
              let match = regex.firstMatch(in: text, range: NSRange(text.startIndex..., in: text)) else { return nil }
        return (1..<match.numberOfRanges).map { index in
            Range(match.range(at: index), in: text).map { String(text[$0]) }
        }
    }

    private static func attribute(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(element, key as CFString, &value) == .success else { return nil }
        return value
    }

    private static func elementAttribute(_ element: AXUIElement, _ key: String) -> AXUIElement? {
        guard let value = attribute(element, key), CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
        return unsafeBitCast(value, to: AXUIElement.self)
    }

    private static func visit(_ root: AXUIElement, keys: [String], limit: Int, timeout: TimeInterval,
                              until found: (AXUIElement, [Any]) -> Bool) -> Bool {
        let deadline = ProcessInfo.processInfo.systemUptime + timeout
        let attributes = keys as CFArray
        var pending = [root]
        var visited = Set<AXUIElement>()
        while let node = pending.popLast(), visited.count < limit,
              ProcessInfo.processInfo.systemUptime < deadline {
            guard visited.insert(node).inserted else { continue }
            var result: CFArray?
            guard AXUIElementCopyMultipleAttributeValues(node, attributes, [], &result) == .success,
                  let values = result as? [Any], values.count == keys.count else { continue }
            if found(node, values) { return true }
            let children = values.last as? [AXUIElement] ?? []
            if children.isEmpty, keys.first == kAXRoleAttribute, let role = values[0] as? String,
               [kAXGroupRole, kAXScrollAreaRole, "AXWebArea"].contains(role) {
                let visible = attribute(node, kAXVisibleChildrenAttribute) as? [AXUIElement] ?? []
                pending.append(contentsOf: visible.reversed())
                continue
            }
            pending.append(contentsOf: children.reversed())
        }
        return false
    }

    private static func panelContents(_ window: AXUIElement) -> PanelContents {
        let keys = [kAXRoleAttribute, kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute,
                    kAXValueDescriptionAttribute, kAXChildrenAttribute]
        var texts: [String] = []
        var reload: AXUIElement?
        _ = visit(window, keys: keys, limit: 1_200, timeout: 2.5) { node, values in
            let role = values[0] as? String ?? ""
            let labels = values[1...4].compactMap { $0 as? String }.filter { !$0.isEmpty }
            switch role {
            case kAXStaticTextRole, "AXHeading":
                if let text = (values[3] as? String).flatMap({ $0.isEmpty ? nil : $0 }) ?? labels.first {
                    texts.append(text)
                }
            case kAXGroupRole, kAXProgressIndicatorRole, kAXTextAreaRole, "AXWebArea":
                for text in labels where text.contains("%") || text.contains("％") {
                    if texts.last != text { texts.append(text) }
                }
            case kAXButtonRole:
                if reload == nil && labels.map(normalizedLabel).contains(where: reloadNames.contains) {
                    reload = node
                }
            default: break
            }
            return false
        }
        let enabled = reload.flatMap { attribute($0, kAXEnabledAttribute) as? Bool } ?? true
        return PanelContents(text: texts.joined(separator: "\n"), reload: reload, reloadEnabled: enabled)
    }
}

extension QuotaWindow {
    func geminiCacheExpired(at now: Date, legacyCapture: Date? = nil) -> Bool {
        let maximumAge: TimeInterval = kind == .weekly ? 7 * 24 * 3600 : 5 * 3600
        return reset.map { now >= $0 } == true || (sourceUpdatedAt ?? legacyCapture).map {
            now.timeIntervalSince($0) >= maximumAge
        } == true
    }

    func isCurrentGemini(at now: Date) -> Bool {
        guard !isCached, let sourceUpdatedAt, sourceUpdatedAt <= now,
              now.timeIntervalSince(sourceUpdatedAt) < GeminiQuota.maximumLiveAge else { return false }
        return reset.map { now < $0 } ?? true
    }
}
