import AppKit
import ApplicationServices

enum GeminiQuota {
    static let bundleID = "com.google.GeminiMacOS"
    private static let panelNames = [
        "usage limits", "usage",
        "用量限额", "用量限制", "使用限制", "使用量限制", "使用额度", "用量上限",
    ]
    private static let reloadNames = ["reload", "refresh", "刷新", "重新载入", "重新加载", "重新載入"]
    private static let settingsPrefixes = ["settings", "设置", "設定"]

    private static let cacheLock = NSLock()
    private static var cachedPanel: (pid: pid_t, element: AXUIElement)?

    private static func getCachedPanel(for pid: pid_t) -> AXUIElement? {
        cacheLock.lock()
        defer { cacheLock.unlock() }
        guard let cached = cachedPanel, cached.pid == pid else { return nil }
        return cached.element
    }

    private static func setCachedPanel(_ element: AXUIElement?, for pid: pid_t) {
        cacheLock.lock()
        defer { cacheLock.unlock() }
        cachedPanel = element.map { (pid, $0) }
    }

    static func read() -> Reading {
        guard AXIsProcessTrusted() else {
            return Reading(message: "允许辅助功能访问后，即可读取 Gemini 用量限额页面。", action: .allowAccessibility)
        }
        let apps = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
            .filter { !$0.isTerminated }
        guard !apps.isEmpty else {
            setCachedPanel(nil, for: 0)
            return Reading(message: "点击下方按钮打开 Gemini 用量限额页面，并保留该窗口。", action: .openGemini)
        }

        var foundPanel: AXUIElement?
        var lastError: AXError = .success

        for app in apps {
            let pid = app.processIdentifier
            if let cached = getCachedPanel(for: pid) {
                AXUIElementSetMessagingTimeout(cached, 2.0)
                if isUsagePanel(cached) {
                    foundPanel = cached
                    break
                }
                setCachedPanel(nil, for: pid)
            }

            let application = AXUIElementCreateApplication(pid)
            AXUIElementSetMessagingTimeout(application, 2.0)
            let (windows, windowResult) = candidateWindowsWithRetry(of: application)
            if let panel = windows.first(where: isUsagePanel) {
                setCachedPanel(panel, for: pid)
                foundPanel = panel
                break
            }
            if windowResult != .success {
                lastError = windowResult
            }
        }

        guard let panel = foundPanel else {
            if lastError == .apiDisabled {
                return Reading(message: "辅助功能授权已失效（重新构建后需在设置中移除并重新添加「AI 额度」）。",
                               action: .allowAccessibility)
            }
            if lastError == .cannotComplete {
                return Reading(message: "Gemini 窗口暂时无响应，请稍后刷新。", action: .openGemini)
            }
            return Reading(message: "点击下方按钮打开 Gemini 用量限额页面，并保留该窗口。", action: .openGemini)
        }

        let initial = panelContents(panel)
        var lastVisible = parse(initial.text)
        if let reload = initial.reload, AXUIElementPerformAction(reload, kAXPressAction as CFString) == .success {
            for _ in 0..<8 {
                Thread.sleep(forTimeInterval: 0.45)
                let current = panelContents(panel)
                let reading = parse(current.text)
                if !reading.groups.isEmpty {
                    if current.reloadEnabled { return reading }
                    lastVisible = reading
                }
            }
            if !lastVisible.groups.isEmpty {
                lastVisible.message = "显示 Gemini 页面最近一次读数。"
                return lastVisible
            }
        } else {
            return lastVisible
        }
        return Reading(message: "Gemini 页面仍在加载，请稍后刷新。")
    }

    @discardableResult
    static func openUsageLimits() -> Bool {
        guard AXIsProcessTrusted() else { return false }
        var running = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
            .first(where: { !$0.isTerminated })
        if running == nil, let appURL = NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundleID) {
            let semaphore = DispatchSemaphore(value: 0)
            let config = NSWorkspace.OpenConfiguration()
            config.activates = true
            NSWorkspace.shared.openApplication(at: appURL, configuration: config) { app, _ in
                running = app
                semaphore.signal()
            }
            _ = semaphore.wait(timeout: .now() + 5)
            for _ in 0..<15 where running == nil {
                Thread.sleep(forTimeInterval: 0.2)
                running = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
                    .first(where: { !$0.isTerminated })
            }
        }
        guard let app = running else { return false }
        let pid = app.processIdentifier
        let application = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(application, 2.0)

        let (initialWindows, _) = candidateWindowsWithRetry(of: application)
        if let existing = initialWindows.first(where: isUsagePanel) {
            setCachedPanel(existing, for: pid)
            return true
        }

        if findSettingsWindow(in: application) == nil {
            openSettingsMenu(in: application)
        }

        var settingsWindow: AXUIElement?
        for _ in 0..<12 {
            if let window = findSettingsWindow(in: application) {
                settingsWindow = window
                break
            }
            Thread.sleep(forTimeInterval: 0.2)
        }
        guard let settingsWindow else { return false }
        if isUsagePanel(settingsWindow) {
            setCachedPanel(settingsWindow, for: pid)
            return true
        }
        guard selectUsageLimitsRow(in: settingsWindow) else { return false }

        for _ in 0..<12 {
            if isUsagePanel(settingsWindow) {
                setCachedPanel(settingsWindow, for: pid)
                Thread.sleep(forTimeInterval: 0.6)
                return true
            }
            Thread.sleep(forTimeInterval: 0.2)
        }
        if isUsagePanel(settingsWindow) {
            setCachedPanel(settingsWindow, for: pid)
            return true
        }
        return false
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
        return (windows + extra, windowResult)
    }

    private static func isUsagePanel(_ window: AXUIElement) -> Bool {
        let title = attribute(window, kAXTitleAttribute) as? String ?? ""
        let plainTitle = title.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return panelNames.contains { plainTitle == $0 || plainTitle.hasSuffix(" — \($0)") }
    }

    private static func openSettingsMenu(in application: AXUIElement) {
        guard let mb = attribute(application, kAXMenuBarAttribute),
              CFGetTypeID(mb) == AXUIElementGetTypeID() else { return }
        let menuBar = unsafeBitCast(mb, to: AXUIElement.self)
        let items = attribute(menuBar, kAXChildrenAttribute) as? [AXUIElement] ?? []
        guard items.count > 1 else { return }
        // Index 0 is the Apple menu; index 1 is the Gemini app menu.
        var pending = [items[1]]
        var visited = 0
        while let node = pending.popLast(), visited < 120 {
            visited += 1
            let role = attribute(node, kAXRoleAttribute) as? String ?? ""
            let title = (attribute(node, kAXTitleAttribute) as? String ?? "")
                .trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if role == kAXMenuItemRole && settingsPrefixes.contains(where: { title.hasPrefix($0) }) {
                _ = AXUIElementPerformAction(node, kAXPressAction as CFString)
                return
            }
            if let children = attribute(node, kAXChildrenAttribute) as? [AXUIElement] {
                pending.append(contentsOf: children.reversed())
            }
        }
    }

    private static func findSettingsWindow(in application: AXUIElement) -> AXUIElement? {
        let (windows, _) = candidateWindows(of: application)
        if let usage = windows.first(where: isUsagePanel) { return usage }
        return windows.first { findUsageLimitsNode(in: $0) != nil }
    }

    private static func findUsageLimitsNode(in window: AXUIElement) -> AXUIElement? {
        let keys = [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute, kAXChildrenAttribute]
        let deadline = ProcessInfo.processInfo.systemUptime + 1.5
        var pending = [window]
        var visited = 0
        while let node = pending.popLast(), visited < 400,
              ProcessInfo.processInfo.systemUptime < deadline {
            visited += 1
            var attributes: CFArray?
            guard AXUIElementCopyMultipleAttributeValues(node, keys as CFArray, [], &attributes) == .success,
                  let values = attributes as? [Any], values.count == keys.count else { continue }
            let labels = [values[0] as? String, values[1] as? String, values[2] as? String]
                .compactMap { $0?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() }
                .filter { !$0.isEmpty }
            if labels.contains(where: { panelNames.contains($0) }) {
                return node
            }
            pending.append(contentsOf: (values[3] as? [AXUIElement] ?? []).reversed())
        }
        return nil
    }

    private static func selectUsageLimitsRow(in window: AXUIElement) -> Bool {
        guard let node = findUsageLimitsNode(in: window) else { return false }
        var current: AXUIElement? = node
        for _ in 0..<8 {
            guard let element = current else { break }
            let role = attribute(element, kAXRoleAttribute) as? String ?? ""
            var settable: DarwinBoolean = false
            if role == kAXRowRole,
               AXUIElementIsAttributeSettable(element, kAXSelectedAttribute as CFString, &settable) == .success,
               settable.boolValue {
                return AXUIElementSetAttributeValue(element, kAXSelectedAttribute as CFString, kCFBooleanTrue) == .success
            }
            if let parent = attribute(element, kAXParentAttribute), CFGetTypeID(parent) == AXUIElementGetTypeID() {
                current = unsafeBitCast(parent, to: AXUIElement.self)
            } else {
                break
            }
        }
        return AXUIElementPerformAction(node, kAXPressAction as CFString) == .success
    }

    static func parse(_ text: String) -> Reading {
        let text = text.precomposedStringWithCompatibilityMapping
        let sections: [(String, QuotaWindowKind, String)] = [
            ("5 小时", .fiveHour, #"(?i)\bcurrent usage\b|当前用量|当前使用量|目前用量|目前使用量|5\s*小时(?:用量|额度|限额|限制)"#),
            ("每周", .weekly, #"(?i)\bweekly limit\b|每[周週](?:用量)?(?:限[制额額]|上限|[额額]度)|[周週](?:限[额額]|[额額]度)"#),
        ]
        let headings = sections.compactMap { title, kind, pattern -> (String, QuotaWindowKind, Range<String.Index>)? in
            text.range(of: pattern, options: .regularExpression).map { (title, kind, $0) }
        }.sorted { $0.2.lowerBound < $1.2.lowerBound }

        let parsedWindows = headings.enumerated().compactMap { index, heading -> QuotaWindow? in
            let end = index + 1 < headings.count ? headings[index + 1].2.lowerBound : text.endIndex
            let reported = String(text[heading.2.upperBound..<end])
            let endOfQuota = reported.range(
                of: #"(?i)\buse (?:google )?ai credits\b|\badvanced settings\b|使用\s*AI\s*(?:点数|點數|积分|積分)|高级设置|進階設定"#,
                options: .regularExpression
            )?.lowerBound ?? reported.endIndex
            let window = String(reported[..<endOfQuota])
            let usedPatterns = [
                #"(?i)(\d{1,3}(?:[.,]\d+)?)\s*%\s*used\b"#,
                #"(?:已使用|已用|使用了)\s*(\d{1,3}(?:[.,]\d+)?)\s*%"#,
                #"(\d{1,3}(?:[.,]\d+)?)\s*%\s*(?:已使用|已用)"#,
            ]
            let used = usedPatterns.lazy.compactMap { match($0, in: window) }.first
            guard let value = used.flatMap({ Double($0.replacingOccurrences(of: ",", with: ".")) }),
                  (0...100).contains(value)
            else { return nil }
            let reset = match(#"(?i)(\bResets?[^\r\n]+|[^\r\n]*(?:重置|重設|刷新)[^\r\n]*)"#, in: window)?
                .trimmingCharacters(in: .whitespacesAndNewlines)
            return QuotaWindow(title: heading.0, kind: heading.1, remaining: 100 - value, resetText: reset)
        }
        let windows = parsedWindows.enumerated().sorted { lhs, rhs in
            lhs.element.kind != rhs.element.kind ? lhs.element.kind < rhs.element.kind : lhs.offset < rhs.offset
        }.map(\.element)
        guard !windows.isEmpty else {
            return Reading(message: "Gemini 用量限额页面暂未显示可读的百分比。", action: .openGemini)
        }
        return Reading(groups: [QuotaGroup(name: "", windows: windows)])
    }

    private static func match(_ pattern: String, in text: String) -> String? {
        guard let regex = try? NSRegularExpression(pattern: pattern),
              let match = regex.firstMatch(in: text, range: NSRange(text.startIndex..., in: text)),
              let range = Range(match.range(at: 1), in: text)
        else { return nil }
        return String(text[range])
    }

    private static func attribute(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(element, key as CFString, &value) == .success else { return nil }
        return value
    }

    private static func panelContents(_ window: AXUIElement)
        -> (text: String, reload: AXUIElement?, reloadEnabled: Bool) {
        let keys = [kAXRoleAttribute, kAXTitleAttribute, kAXDescriptionAttribute,
                    kAXValueAttribute, kAXChildrenAttribute]
        let deadline = ProcessInfo.processInfo.systemUptime + 3
        var pending = [window]
        var texts: [String] = []
        var reload: AXUIElement?
        var visited = 0
        while let node = pending.popLast(), visited < 400,
              ProcessInfo.processInfo.systemUptime < deadline {
            visited += 1
            var attributes: CFArray?
            guard AXUIElementCopyMultipleAttributeValues(node, keys as CFArray, [], &attributes) == .success,
                  let values = attributes as? [Any], values.count == keys.count
            else { continue }
            let role = values[0] as? String ?? ""
            let title = values[1] as? String
            let description = values[2] as? String
            let value = values[3] as? String
            if role == kAXStaticTextRole, let text = [value, title, description].compactMap({ $0 })
                .first(where: { !$0.isEmpty }) {
                texts.append(text)
            }
            if role == kAXButtonRole,
               [title, description].compactMap({ $0?.lowercased() }).contains(where: reloadNames.contains) {
                reload = node
            }
            pending.append(contentsOf: (values[4] as? [AXUIElement] ?? []).reversed())
        }
        let enabled = reload.flatMap { attribute($0, kAXEnabledAttribute) as? Bool } ?? true
        return (texts.joined(separator: "\n"), reload, enabled)
    }
}
