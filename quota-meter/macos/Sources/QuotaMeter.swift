import AppKit
import ApplicationServices
import SwiftUI
import UserNotifications

@main
struct QuotaMeter {
    @MainActor static func main() {
        if CommandLine.arguments.dropFirst() == ["--check"] {
            var readings: [Provider: Reading] = [:]
            for provider in Provider.allCases {
                readings[provider] = provider.read()
            }
            print("MenuBar: \(MenuBarEntry.entries(from: readings).map(\.menuBarText).joined(separator: " · "))")
            print("AutoOrchestration: \(AutoOrchestration.isEnabled() ? "on" : "off")")
            print("GeminiBackgroundQuota: \(GeminiQuota.readsInBackground ? "on" : "off")")
            print("GeminiWebOffload: \(GeminiWebOffload.isEnabled() ? "on" : "off")")
            print("GeminiWebModel: \(GeminiWebOffload.selectedMode().rawValue)")
            let takeovers = TakeoverMonitor.read()
            print("ActiveTakeovers: \(takeovers.filter(\.isActive).count)")
            for item in takeovers {
                print("  [\(item.state)] \(item.repoName) (\(item.directionLabel)) \(item.stateBadge)")
            }
            for provider in Provider.allCases {
                let result = readings[provider] ?? Reading()
                print(provider.rawValue)
                if let message = result.message { print("  \(message)") }
                for group in result.groups {
                    if !group.displayName.isEmpty { print("  \(group.displayName)") }
                    for window in group.windows {
                        print("  \(window.title)  \(window.displayWithSource)  \(resetLabel(for: window) ?? "")")
                    }
                }
            }
            return
        }
        if CommandLine.arguments.dropFirst() == ["--models"] {
            let agy = AgyModels.read()
            let codex = CodexModels.read()
            for provider in Provider.allCases {
                let catalog: ModelCatalog
                switch provider {
                case .codex: catalog = codex
                case .antigravity: catalog = agy[.antigravity] ?? ModelCatalog()
                case .gemini: catalog = agy[.gemini] ?? ModelCatalog()
                }
                print(provider.rawValue)
                if let selected = catalog.selected {
                    print("  默认 \(selected) \(catalog.effort ?? "")")
                }
                for model in catalog.options {
                    print("  \(model.id) \(model.efforts.joined(separator: ", "))")
                }
                if let message = catalog.message { print("  \(message)") }
            }
            return
        }
        let app = NSApplication.shared
        let delegate = QuotaAppDelegate()
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        app.run()
        withExtendedLifetime(delegate) {}
    }
}

private func resetLabel(for window: QuotaWindow) -> String? {
    if let reset = window.reset {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.dateFormat = "M月d日 HH:mm"
        return "\(formatter.string(from: reset)) 重置"
    }
    guard let reset = window.resetText else { return nil }
    if let range = reset.range(of: #"^(?:重置时间|重設時間)[：:]\s*"#, options: .regularExpression) {
        let value = reset[range.upperBound...].trimmingCharacters(in: .whitespacesAndNewlines)
        return value.isEmpty ? reset : "\(value) 重置"
    }
    if let time = reset.range(of: "Resets at ", options: [.anchored, .caseInsensitive]) {
        return "\(reset[time.upperBound...]) 重置"
    }
    guard let date = reset.range(
        of: #"^Resets ([A-Za-z]{3}) (\d{1,2}) at (.+)$"#,
        options: [.regularExpression, .caseInsensitive]
    ) else { return reset }
    let parts = reset[date].split(separator: " ", maxSplits: 4)
    let months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    guard let month = months.firstIndex(of: parts[1].lowercased()) else { return reset }
    return "\(month + 1)月\(parts[2])日 \(parts[4]) 重置"
}

enum MenuBarStyle: String, CaseIterable, Identifiable {
    case stacked
    case clean
    case bar

    var id: String { rawValue }

    var shortLabel: String {
        switch self {
        case .stacked: "双行堆叠"
        case .clean: "单行精简"
        case .bar: "数字+周条"
        }
    }
}

@MainActor
final class QuotaStore: ObservableObject {
    private static let menuBarStyleKey = "menuBarStyle"
    private static let geminiLoginWindowMessage = "已打开专用登录窗口，完成后关闭该窗口即可后台运行。"

    @Published private(set) var readings: [Provider: Reading] = [:]
    @Published private(set) var refreshing = false
    @Published private(set) var loadingModels = false
    @Published private(set) var checkedAt: Date?
    @Published private(set) var copiedLogin = false
    @Published private(set) var codexModels = ModelCatalog()
    @Published private var agyModels = Dictionary(uniqueKeysWithValues: AgyRoute.allCases.map {
        ($0, $0.catalog(message: "正在读取模型列表…"))
    })
    @Published private(set) var savingCodexModel = false
    @Published private(set) var openingGemini = false
    @Published private(set) var autoOrchestration = AutoOrchestration.isEnabled()
    @Published private(set) var autoOrchestrationMessage: String?
    @Published private(set) var geminiWebOffload = GeminiWebOffload.isEnabled()
    @Published private(set) var geminiWebMode = GeminiWebOffload.selectedMode()
    @Published private(set) var geminiWebMessage: String?
    @Published private(set) var geminiBackgroundQuota = GeminiQuota.readsInBackground
    @Published private(set) var geminiBackgroundMessage: String?
    @Published private(set) var takeovers: [TakeoverItem] = []
    @Published var menuBarStyle: MenuBarStyle = MenuBarStyle(
        rawValue: UserDefaults.standard.string(forKey: "menuBarStyle") ?? ""
    ) ?? .stacked {
        didSet {
            guard menuBarStyle != oldValue else { return }
            UserDefaults.standard.set(menuBarStyle.rawValue, forKey: Self.menuBarStyleKey)
            onUpdate?()
        }
    }
    private var notifiedTakeoverIDs = Set<String>()
    private var lastTakeoverMtime: Date?
    private var requestedNotificationAuth = false
    private var geminiWebRetryAt: Date?
    private var retryingGeminiWeb = false
    var onUpdate: (() -> Void)?

    init() {
        let initial = TakeoverMonitor.read()
        takeovers = initial
        notifiedTakeoverIDs = Set(initial.filter(\.isTerminal).map(\.id))
        lastTakeoverMtime = Self.feedModificationDate()
    }

    private static func feedModificationDate() -> Date? {
        (try? FileManager.default.attributesOfItem(atPath: TakeoverMonitor.feedURL.path))?[.modificationDate] as? Date
    }

    func pollTakeovers(allowNotifications: Bool = true) {
        let currentMtime = Self.feedModificationDate()
        let hasActive = takeovers.contains(where: \.isActive)
        guard hasActive || currentMtime != lastTakeoverMtime else { return }
        lastTakeoverMtime = currentMtime

        let latest = TakeoverMonitor.read()
        var newlyFinished: [TakeoverItem] = []
        for item in latest where item.isTerminal {
            if notifiedTakeoverIDs.insert(item.id).inserted {
                newlyFinished.append(item)
            }
        }
        if latest != takeovers {
            takeovers = latest
            onUpdate?()
        }
        if allowNotifications, !newlyFinished.isEmpty {
            notifyTakeoverCompletions(newlyFinished)
        }
    }

    func clearFinishedTakeovers() {
        TakeoverMonitor.clearFinished()
        lastTakeoverMtime = Self.feedModificationDate()
        takeovers = TakeoverMonitor.read()
        onUpdate?()
    }

    func expireGeminiWindows(now: Date = .now) {
        guard var reading = readings[.gemini], let group = reading.groups.first else { return }
        let windows = group.windows.compactMap { window -> QuotaWindow? in
            guard !window.geminiCacheExpired(at: now) else { return nil }
            var result = window
            result.isCached = !window.isCurrentGemini(at: now)
            return result
        }
        guard windows.map(\.id) != group.windows.map(\.id)
                || windows.map(\.isCached) != group.windows.map(\.isCached) else { return }
        reading.groups = windows.isEmpty ? [] : [QuotaGroup(name: "", windows: windows)]
        if !windows.contains(where: { !$0.isCached }) {
            reading.message = reading.message ?? "Gemini 读数已到期，等待刷新。"
            if geminiBackgroundQuota {
                if geminiWebRetryAt == nil && !retryingGeminiWeb && !refreshing { geminiWebRetryAt = now }
            } else {
                reading.action = reading.action ?? .openGemini
            }
        }
        readings[.gemini] = reading
        onUpdate?()
    }

    private func publishGeminiWebReading(_ reading: Reading) {
        let now = Date.now
        readings[.gemini] = GeminiQuota.retainingFreshWebWindows(reading, from: readings[.gemini], now: now)
        if let delay = reading.retryAfter {
            let retryAt = now.addingTimeInterval(delay)
            geminiWebRetryAt = min(geminiWebRetryAt ?? retryAt, retryAt)
        } else if !reading.groups.isEmpty && geminiWebRetryAt == nil && geminiWebMessage == Self.geminiLoginWindowMessage {
            geminiWebMessage = nil
        }
    }

    func retryGeminiWebIfDue(now: Date = .now) {
        guard !refreshing, !retryingGeminiWeb, let retryAt = geminiWebRetryAt, now >= retryAt else { return }
        geminiWebRetryAt = nil
        guard geminiBackgroundQuota, GeminiQuota.readsInBackground else { return }
        retryingGeminiWeb = true
        Task {
            let reading = await Task.detached { GeminiQuota.readWeb() }.value
            retryingGeminiWeb = false
            guard geminiBackgroundQuota, GeminiQuota.readsInBackground else { return }
            publishGeminiWebReading(reading)
            onUpdate?()
        }
    }

    private func notifyTakeoverCompletions(_ items: [TakeoverItem]) {
        guard Bundle.main.bundleIdentifier != nil else { return }
        let center = UNUserNotificationCenter.current()
        if !requestedNotificationAuth {
            requestedNotificationAuth = true
            center.requestAuthorization(options: [.alert, .sound]) { _, _ in }
        }
        for item in items {
            let content = UNMutableNotificationContent()
            content.title = item.state == "cancelled" ? "AI 额度：后台接力已取消"
                : item.state == "completed" ? "AI 额度：后台接力已完成" : "AI 额度：后台接力异常结束"
            let branchNote = item.branch.isEmpty ? "" : " (\(item.branch))"
            content.body = "\(item.repoName)\(branchNote)：\(item.directionLabel) \(item.stateBadge)"
            content.sound = .default
            let request = UNNotificationRequest(
                identifier: "anticx-takeover-\(item.id)",
                content: content,
                trigger: nil
            )
            center.add(request, withCompletionHandler: nil)
        }
    }

    func refresh() {
        guard !refreshing, !savingCodexModel, !openingGemini else { return }
        refreshing = true
        loadingModels = true
        autoOrchestration = AutoOrchestration.isEnabled()
        geminiWebOffload = GeminiWebOffload.isEnabled()
        geminiWebMode = GeminiWebOffload.selectedMode()
        let backgroundQuota = GeminiQuota.readsInBackground
        if geminiBackgroundQuota != backgroundQuota { readings[.gemini] = nil }
        geminiBackgroundQuota = backgroundQuota
        let readGemini = !backgroundQuota || !retryingGeminiWeb
        if readGemini { geminiWebRetryAt = nil }
        pollTakeovers()
        Task {
            let modelsTask = Task { @MainActor in
                async let codexCatalog = Task.detached { CodexModels.read() }.value
                async let agyCatalog = Task.detached { AgyModels.read() }.value
                let (codexResult, agyResult) = await (codexCatalog, agyCatalog)
                codexModels = codexResult
                agyModels = agyResult
                loadingModels = false
                onUpdate?()
            }
            await withTaskGroup(of: (Provider, Reading).self) { group in
                for provider in Provider.allCases where provider != .gemini || readGemini {
                    group.addTask { (provider, provider.read()) }
                }
                for await (provider, reading) in group {
                    if provider == .gemini && backgroundQuota {
                        publishGeminiWebReading(reading)
                    } else {
                        readings[provider] = reading
                    }
                    onUpdate?()
                }
            }
            await modelsTask.value
            checkedAt = .now
            refreshing = false
            onUpdate?()
        }
    }

    func selectCodexModel(_ model: String?) {
        guard let model, model != codexModels.selected,
              let option = codexModels.options.first(where: { $0.id == model }) else { return }
        saveCodex(model: model, effort: option.effectiveEffort(codexModels.effort))
    }

    func selectCodexEffort(_ effort: String) {
        guard effort != codexModels.effort, codexModels.selectedOption?.efforts.contains(effort) == true else { return }
        saveCodex(effort: effort)
    }

    private func saveCodex(model: String? = nil, effort: String? = nil) {
        guard !loadingModels, !savingCodexModel else { return }
        savingCodexModel = true
        Task {
            let saved = await Task.detached {
                do {
                    try CodexModels.select(model: model, effort: effort)
                    return true
                } catch {
                    return false
                }
            }.value
            if saved {
                if let model { codexModels.selected = model }
                codexModels.effort = effort
                codexModels.message = nil
            } else {
                codexModels.message = "未能保存 Codex 模型设置。"
            }
            savingCodexModel = false
            onUpdate?()
        }
    }

    func catalog(for route: AgyRoute) -> ModelCatalog {
        agyModels[route] ?? ModelCatalog()
    }

    func selectAgyModel(_ model: String?, for route: AgyRoute) {
        let catalog = catalog(for: route)
        let option = catalog.options.first { $0.id == model }
        guard !loadingModels, model != catalog.selected, model == nil || option != nil else { return }
        saveAgy(route, model: model, effort: option?.effectiveEffort(catalog.effort))
    }

    func selectAgyEffort(_ effort: String, for route: AgyRoute) {
        let catalog = catalog(for: route)
        guard !loadingModels, let model = catalog.selectedOption, effort != catalog.effort,
              model.efforts.contains(effort) else { return }
        saveAgy(route, model: model.id, effort: effort)
    }

    private func saveAgy(_ route: AgyRoute, model: String?, effort: String?) {
        var catalog = catalog(for: route)
        do {
            try route.select(model: model, effort: effort, labels: catalog.labelsByID)
            catalog.selected = model
            catalog.effort = effort
            if !catalog.options.isEmpty { catalog.message = nil }
        } catch {
            catalog.message = "未能保存模型设置。"
        }
        agyModels[route] = catalog
        onUpdate?()
    }

    func copyLoginCommand() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString("agy login", forType: .string)
        copiedLogin = true
    }

    func openGeminiUsageLimits() {
        guard !geminiBackgroundQuota, !openingGemini, !refreshing else { return }
        openingGemini = true
        Task {
            let reading = await Task.detached {
                let opened = await GeminiQuota.openUsageLimits()
                var reading = GeminiQuota.read()
                guard !opened, reading.action == .openGemini else { return reading }
                let hint = "请在 Gemini 中选择「设置 → 用量限制」，然后刷新。"
                reading.message = [reading.message, hint].compactMap { $0 }.joined(separator: " ")
                return reading
            }.value
            readings[.gemini] = reading
            openingGemini = false
            onUpdate?()
        }
    }

    func setGeminiBackgroundQuota(_ enabled: Bool) {
        guard enabled != geminiBackgroundQuota, !refreshing, !savingCodexModel, !openingGemini else { return }
        do {
            try GeminiQuota.setReadsInBackground(enabled)
            geminiBackgroundMessage = nil
            refresh()
        } catch {
            geminiBackgroundMessage = "未能保存 Gemini 后台刷新设置。"
        }
        onUpdate?()
    }

    func setAutoOrchestration(_ enabled: Bool) {
        guard enabled != autoOrchestration else { return }
        do {
            try AutoOrchestration.setEnabled(enabled)
            autoOrchestration = enabled
            autoOrchestrationMessage = nil
        } catch {
            autoOrchestrationMessage = "未能保存自动编排开关。"
        }
        onUpdate?()
    }

    func setGeminiWebOffload(_ enabled: Bool) {
        guard enabled != geminiWebOffload else { return }
        do {
            try GeminiWebOffload.setEnabled(enabled)
            geminiWebOffload = enabled
            geminiWebMessage = nil
        } catch {
            geminiWebMessage = "未能保存 Gemini 网页卸载开关。"
        }
        onUpdate?()
    }

    func setGeminiWebMode(_ mode: GeminiWebMode) {
        guard mode != geminiWebMode else { return }
        do {
            try GeminiWebOffload.setSelectedMode(mode)
            geminiWebMode = mode
            geminiWebMessage = nil
        } catch {
            geminiWebMessage = "未能保存 Gemini 网页模式。"
        }
        onUpdate?()
    }

    func openGeminiWebLogin() {
        do {
            try GeminiWebOffload.openLoginWindow()
            geminiWebMessage = Self.geminiLoginWindowMessage
            if geminiBackgroundQuota {
                geminiWebRetryAt = .now.addingTimeInterval(GeminiQuota.loginWindowRetryDelay)
            }
        } catch {
            geminiWebMessage = error.localizedDescription
        }
        onUpdate?()
    }
}

@MainActor
private final class QuotaPanel: NSPanel {
    override var canBecomeKey: Bool { true }

    override func cancelOperation(_ sender: Any?) {
        orderOut(sender)
    }
}

@MainActor
final class QuotaAppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private let statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    private let store = QuotaStore()
    private lazy var content = NSHostingView(rootView: QuotaPopover(store: store))
    private lazy var panel: QuotaPanel = {
        let panel = QuotaPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel],
                               backing: .buffered, defer: true)
        panel.setAccessibilityTitle("AI 额度")
        panel.isReleasedWhenClosed = false
        panel.isFloatingPanel = true
        panel.level = .popUpMenu
        panel.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.hidesOnDeactivate = false
        panel.delegate = self

        let material = NSVisualEffectView()
        material.material = .popover
        material.state = .active
        material.blendingMode = .behindWindow
        material.wantsLayer = true
        material.layer?.cornerRadius = 13
        material.layer?.masksToBounds = true
        material.addSubview(content)
        content.autoresizingMask = [.width, .height]
        panel.contentView = material
        return panel
    }()
    private var refreshTimer: Timer?
    private var statusTimer: Timer?
    private var appearanceObservation: NSKeyValueObservation?

    func applicationDidFinishLaunching(_ notification: Notification) {
        appearanceObservation = NSApp.observe(\.effectiveAppearance, options: [.initial, .new]) { app, _ in
            Task { @MainActor in
                let isDark = app.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
                if let icon = AppIconAssets.image(isDark: isDark) {
                    app.applicationIconImage = icon
                }
            }
        }
        statusItem.button?.target = self
        statusItem.button?.action = #selector(togglePopover)
        statusItem.button?.setAccessibilityLabel("AI 额度")
        store.onUpdate = { [weak self] in
            self?.updateStatusItem()
            DispatchQueue.main.async { [weak self] in
                guard let self, self.panel.isVisible else { return }
                self.positionPanel()
            }
        }
        updateStatusItem()
        store.refresh()
        refreshTimer = Timer.scheduledTimer(timeInterval: 300, target: self, selector: #selector(refresh),
                                           userInfo: nil, repeats: true)
        statusTimer = Timer.scheduledTimer(timeInterval: 3, target: self, selector: #selector(pollStatus),
                                          userInfo: nil, repeats: true)
    }

    func applicationWillTerminate(_ notification: Notification) {
        appearanceObservation?.invalidate()
        refreshTimer?.invalidate()
        statusTimer?.invalidate()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !panel.isVisible { togglePopover() }
        return true
    }

    func windowDidResignKey(_ notification: Notification) {
        panel.orderOut(nil)
    }

    @objc private func refresh() { store.refresh() }

    @objc private func pollStatus() {
        store.pollTakeovers()
        store.expireGeminiWindows()
        store.retryGeminiWebIfDue()
    }

    @objc private func togglePopover() {
        if panel.isVisible {
            panel.orderOut(nil)
        } else {
            store.expireGeminiWindows()
            if store.readings[.gemini]?.action == .allowAccessibility, AXIsProcessTrusted() {
                store.refresh()
            }
            positionPanel()
            panel.makeKeyAndOrderFront(nil)
        }
    }

    private func positionPanel() {
        guard let button = statusItem.button, let buttonWindow = button.window,
              let screen = buttonWindow.screen ?? NSScreen.main else { return }
        let anchor = buttonWindow.convertToScreen(button.convert(button.bounds, to: nil))
        let safe = screen.visibleFrame.insetBy(dx: 6, dy: 5)
        let size = content.fittingSize
        guard size.width > 0, size.height > 0 else { return }
        let top = min(anchor.minY - 4, safe.maxY)
        let origin = NSPoint(x: min(max(anchor.midX - size.width / 2, safe.minX), safe.maxX - size.width),
                             y: max(safe.minY, top - size.height))
        panel.setFrame(NSRect(origin: origin, size: size), display: true)
        content.frame = NSRect(origin: .zero, size: size)
    }

    private func updateStatusItem() {
        guard let button = statusItem.button else { return }
        let entries = MenuBarEntry.entries(from: store.readings)
        let activeTakeovers = store.takeovers.filter(\.isActive)
        MenuBarRenderer.apply(
            to: button,
            style: store.menuBarStyle,
            entries: entries,
            activeTakeovers: activeTakeovers
        )
        var tips = entries.map(\.toolTipText)
        for item in activeTakeovers {
            let detail = (item.summary?.isEmpty == false) ? " — \(item.summary!)" : ""
            tips.append("后台接力: \(item.repoName) (\(item.directionLabel)) \(item.stateBadge)\(detail)")
        }
        button.toolTip = tips.joined(separator: "\n")
    }
}

@MainActor
private enum MenuBarRenderer {
    private static let warningThreshold = 20.0
    private static let weeklyAlertThreshold = 15.0
    private static let criticalThreshold = 15.0

    static func apply(
        to button: NSStatusBarButton,
        style: MenuBarStyle,
        entries: [MenuBarEntry],
        activeTakeovers: [TakeoverItem]
    ) {
        let takeoverBadge = activeTakeovers.isEmpty
            ? nil
            : (activeTakeovers.count > 1 ? "⇄\(activeTakeovers.count)" : "⇄")

        switch style {
        case .stacked:
            button.image = makeStackedImage(entries: entries)
            button.imagePosition = .imageTrailing
            button.attributedTitle = makeTakeoverPrefix(takeoverBadge)

        case .clean:
            button.image = nil
            button.imagePosition = .noImage
            button.attributedTitle = makeCleanSingleLine(entries: entries, takeoverBadge: takeoverBadge)

        case .bar:
            button.image = makeNumberWithWeeklyBarImage(entries: entries)
            button.imagePosition = .imageTrailing
            button.attributedTitle = makeTakeoverPrefix(takeoverBadge)
        }
    }

    private static func makeTakeoverPrefix(_ badge: String?) -> NSAttributedString {
        guard let badge else { return NSAttributedString(string: "") }
        return NSAttributedString(
            string: badge + " ",
            attributes: [.font: NSFont.monospacedDigitSystemFont(ofSize: 11, weight: .medium)]
        )
    }

    private static func valueColor(for value: Double?, isTemplate: Bool) -> NSColor {
        guard let value else {
            return (isTemplate ? NSColor.black : NSColor.labelColor).withAlphaComponent(0.45)
        }
        if value <= criticalThreshold { return .systemRed }
        if value <= warningThreshold { return .systemOrange }
        return isTemplate ? .black : .labelColor
    }

    private static func hasAnyAlert(_ entries: [MenuBarEntry]) -> Bool {
        entries.contains { entry in
            (entry.primaryRemaining ?? 100) <= warningThreshold
                || (entry.weeklyRemaining ?? 100) <= warningThreshold
        }
    }

    // 方案一：双行堆叠（上行浅色小代号 + 下行 5h 真实百分比，各列工整对齐）
    private static func makeStackedImage(entries: [MenuBarEntry]) -> NSImage {
        let isTemplate = !hasAnyAlert(entries)
        let codeFont = NSFont.systemFont(ofSize: 7.5, weight: .medium)
        let valueFont = NSFont.monospacedDigitSystemFont(ofSize: 10.5, weight: .semibold)
        let colGap: CGFloat = 7.0
        let hPad: CGFloat = 2.0

        let colWidths: [CGFloat] = entries.map { entry in
            let codeW = (entry.code as NSString).size(withAttributes: [.font: codeFont]).width
            let valW = (entry.formattedPercent(includeSign: true) as NSString).size(withAttributes: [.font: valueFont]).width
            return max(22.0, ceil(max(codeW, valW)) + 2.0)
        }
        let totalWidth = hPad * 2 + colWidths.reduce(0, +) + colGap * CGFloat(max(0, entries.count - 1))
        let size = NSSize(width: totalWidth, height: 21)

        let image = NSImage(size: size, flipped: true) { _ in
            let labelColor = (isTemplate ? NSColor.black : NSColor.labelColor).withAlphaComponent(0.55)
            var x = hPad
            for (index, entry) in entries.enumerated() {
                let colW = colWidths[index]
                let codeStr = entry.code as NSString
                let codeSize = codeStr.size(withAttributes: [.font: codeFont])
                let codeX = x + (colW - codeSize.width) / 2
                codeStr.draw(
                    at: NSPoint(x: codeX, y: 0.5),
                    withAttributes: [.font: codeFont, .foregroundColor: labelColor]
                )

                if let weekly = entry.weeklyRemaining, weekly <= warningThreshold {
                    let dotColor: NSColor = weekly <= criticalThreshold ? .systemRed : .systemOrange
                    dotColor.setFill()
                    let dotRect = NSRect(x: codeX + codeSize.width + 1.5, y: 2.5, width: 3.5, height: 3.5)
                    NSBezierPath(ovalIn: dotRect).fill()
                }

                let valStr = entry.formattedPercent(includeSign: true) as NSString
                let valSize = valStr.size(withAttributes: [.font: valueFont])
                valStr.draw(
                    at: NSPoint(x: x + (colW - valSize.width) / 2, y: 8.5),
                    withAttributes: [
                        .font: valueFont,
                        .foregroundColor: valueColor(for: entry.primaryRemaining, isTemplate: isTemplate),
                    ]
                )
                x += colW + colGap
            }
            return true
        }
        image.isTemplate = isTemplate
        return image
    }

    // 方案二：单行轻重分级（小号浅灰代号 + 大号等宽 5h 数字，去掉 5h/w 与 · 噪音）
    private static func makeCleanSingleLine(entries: [MenuBarEntry], takeoverBadge: String?) -> NSAttributedString {
        let result = NSMutableAttributedString()
        let codeFont = NSFont.systemFont(ofSize: 9.5, weight: .regular)
        let valueFont = NSFont.monospacedDigitSystemFont(ofSize: 12.0, weight: .semibold)
        let subFont = NSFont.monospacedDigitSystemFont(ofSize: 9.0, weight: .medium)
        let sepFont = NSFont.systemFont(ofSize: 10.0, weight: .regular)

        if let takeoverBadge {
            result.append(NSAttributedString(
                string: takeoverBadge + "  ",
                attributes: [.font: NSFont.monospacedDigitSystemFont(ofSize: 11.5, weight: .medium)]
            ))
        }

        for (index, entry) in entries.enumerated() {
            if index > 0 {
                result.append(NSAttributedString(string: "  ", attributes: [.font: sepFont]))
            }
            result.append(NSAttributedString(
                string: entry.code + " ",
                attributes: [.font: codeFont, .foregroundColor: NSColor.secondaryLabelColor]
            ))

            var valueAttrs: [NSAttributedString.Key: Any] = [.font: valueFont]
            if let value = entry.primaryRemaining {
                if value <= criticalThreshold {
                    valueAttrs[.foregroundColor] = NSColor.systemRed
                } else if value <= warningThreshold {
                    valueAttrs[.foregroundColor] = NSColor.systemOrange
                }
            } else {
                valueAttrs[.foregroundColor] = NSColor.secondaryLabelColor
            }
            result.append(NSAttributedString(string: entry.formattedPercent(includeSign: true), attributes: valueAttrs))

            if let weekly = entry.weeklyRemaining, weekly <= weeklyAlertThreshold {
                let wText = weekly > 0 && weekly < 1 ? "<1" : "\(Int(weekly.rounded(.down)))"
                let wColor: NSColor = weekly <= criticalThreshold ? .systemRed : .systemOrange
                result.append(NSAttributedString(
                    string: " w\(wText)",
                    attributes: [.font: subFont, .foregroundColor: wColor]
                ))
            }
        }
        return result
    }

    // 方案三：5h 数字 + 周额度贴底细条（数字专注 5h，底条静默表达每周水位）
    private static func makeNumberWithWeeklyBarImage(entries: [MenuBarEntry]) -> NSImage {
        let isTemplate = !hasAnyAlert(entries)
        let codeFont = NSFont.systemFont(ofSize: 9.0, weight: .medium)
        let valueFont = NSFont.monospacedDigitSystemFont(ofSize: 11.0, weight: .semibold)
        let pairGap: CGFloat = 2.0
        let colGap: CGFloat = 8.0
        let hPad: CGFloat = 2.0

        struct Layout {
            let codeSize: NSSize
            let valSize: NSSize
            let width: CGFloat
        }
        let layouts: [Layout] = entries.map { entry in
            let cSize = (entry.code as NSString).size(withAttributes: [.font: codeFont])
            let vSize = (entry.formattedPercent(includeSign: false) as NSString).size(withAttributes: [.font: valueFont])
            return Layout(codeSize: cSize, valSize: vSize, width: ceil(cSize.width + pairGap + vSize.width))
        }
        let totalWidth = hPad * 2 + layouts.map(\.width).reduce(0, +) + colGap * CGFloat(max(0, entries.count - 1))
        let size = NSSize(width: totalWidth, height: 20)

        let image = NSImage(size: size, flipped: true) { _ in
            let labelColor = (isTemplate ? NSColor.black : NSColor.labelColor).withAlphaComponent(0.55)
            let trackColor = (isTemplate ? NSColor.black : NSColor.labelColor).withAlphaComponent(0.20)
            var x = hPad
            for (index, entry) in entries.enumerated() {
                let layout = layouts[index]
                let codeStr = entry.code as NSString
                let valStr = entry.formattedPercent(includeSign: false) as NSString

                codeStr.draw(
                    at: NSPoint(x: x, y: 3.5),
                    withAttributes: [.font: codeFont, .foregroundColor: labelColor]
                )
                valStr.draw(
                    at: NSPoint(x: x + layout.codeSize.width + pairGap, y: 1.5),
                    withAttributes: [
                        .font: valueFont,
                        .foregroundColor: valueColor(for: entry.primaryRemaining, isTemplate: isTemplate),
                    ]
                )

                let barRect = NSRect(x: x, y: 16.5, width: layout.width, height: 2.2)
                trackColor.setFill()
                NSBezierPath(roundedRect: barRect, xRadius: 1.1, yRadius: 1.1).fill()

                let barValue = entry.weeklyRemaining ?? entry.primaryRemaining
                if let barValue {
                    let fraction = max(0.0, min(1.0, barValue / 100.0))
                    let fillW = barValue > 0 ? max(3.0, layout.width * fraction) : 0
                    if fillW > 0 {
                        let fillRect = NSRect(x: x, y: 16.5, width: fillW, height: 2.2)
                        let barFill: NSColor = if barValue <= criticalThreshold {
                            .systemRed
                        } else if barValue <= warningThreshold {
                            .systemOrange
                        } else {
                            (isTemplate ? NSColor.black : NSColor.labelColor).withAlphaComponent(0.65)
                        }
                        barFill.setFill()
                        NSBezierPath(roundedRect: fillRect, xRadius: 1.1, yRadius: 1.1).fill()
                    }
                }
                x += layout.width + colGap
            }
            return true
        }
        image.isTemplate = isTemplate
        return image
    }
}

@MainActor
private enum AppIconAssets {
    private static let lightImage: NSImage? = load("AppIconLight")
    private static let darkImage: NSImage? = load("AppIconDark")

    private static func load(_ name: String) -> NSImage? {
        guard let url = Bundle.main.url(forResource: name, withExtension: "png") else { return nil }
        return NSImage(contentsOf: url)
    }

    static func image(isDark: Bool) -> NSImage? {
        isDark ? (darkImage ?? lightImage) : (lightImage ?? darkImage)
    }
}

private struct QuotaPopover: View {
    @ObservedObject var store: QuotaStore
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 7) {
                if let icon = AppIconAssets.image(isDark: colorScheme == .dark) {
                    Image(nsImage: icon)
                        .resizable()
                        .interpolation(.high)
                        .aspectRatio(contentMode: .fit)
                        .frame(width: 22, height: 22)
                } else {
                    Image(systemName: "gauge")
                        .font(.headline)
                }
                Text("AI 额度")
                    .font(.headline)
                Spacer()
                if store.refreshing {
                    ProgressView().controlSize(.small).accessibilityLabel("正在刷新")
                }
                Button(action: store.refresh) {
                    Label("刷新", systemImage: "arrow.clockwise").labelStyle(.iconOnly)
                }
                .buttonStyle(.borderless)
                .disabled(store.refreshing || store.savingCodexModel)
                .keyboardShortcut("r")
                .help("刷新额度（⌘R）")
            }
            .padding(14)
            Divider()
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 8) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("自动编排")
                            .font(.subheadline.weight(.semibold))
                        Text(store.autoOrchestration ? "已开启：允许跨 Agent 协作与接力" : "已关闭：仅用当前 Agent，忽略其他")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Spacer(minLength: 8)
                    Toggle("自动编排", isOn: Binding(
                        get: { store.autoOrchestration },
                        set: { store.setAutoOrchestration($0) }
                    ))
                    .labelsHidden()
                    .toggleStyle(.switch)
                    .controlSize(.small)
                }
                if let message = store.autoOrchestrationMessage {
                    Text(message).font(.caption).foregroundStyle(.secondary)
                }
                geminiWebSettings.padding(.top, 5)
                HStack(spacing: 8) {
                    Text("顶栏样式")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Spacer(minLength: 4)
                    Picker("顶栏样式", selection: $store.menuBarStyle) {
                        ForEach(MenuBarStyle.allCases) { style in
                            Text(style.shortLabel).tag(style)
                        }
                    }
                    .labelsHidden()
                    .pickerStyle(.segmented)
                    .controlSize(.small)
                    .frame(width: 196)
                }
                .padding(.top, 5)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 9)
            if !store.takeovers.isEmpty {
                Divider()
                takeoverSection
            }
            Divider()
            ViewThatFits(in: .vertical) {
                details.fixedSize(horizontal: false, vertical: true)
                ScrollView { details }
                    .frame(height: 402)
            }
            .frame(maxHeight: 402)
            Divider()
            HStack {
                if let checkedAt = store.checkedAt {
                    Text("检查于 \(checkedAt.formatted(date: .omitted, time: .shortened))")
                } else {
                    Text("每 5 分钟刷新")
                }
                Spacer()
                Button("退出") { NSApp.terminate(nil) }
                    .buttonStyle(.plain)
                    .keyboardShortcut("q")
            }
            .font(.caption)
            .foregroundStyle(.secondary)
            .padding(.horizontal, 14)
            .padding(.vertical, 9)
        }
        .frame(width: 318)
        .fixedSize(horizontal: true, vertical: true)
    }

    private var geminiWebStatus: String {
        var features: [String] = []
        if store.geminiBackgroundQuota { features.append("G 后台刷新已开启") }
        if store.geminiWebOffload {
            features.append(store.autoOrchestration ? "网页卸载已开启" : "网页卸载等待自动编排")
        }
        return features.isEmpty ? "网页功能已关闭" : features.joined(separator: " · ")
    }

    private var geminiWebSettings: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Gemini 网页").font(.subheadline.weight(.semibold))
                    Text(geminiWebStatus).font(.caption).foregroundStyle(.secondary)
                }
                Spacer(minLength: 8)
                Button("登录", action: store.openGeminiWebLogin)
                    .buttonStyle(.bordered)
                    .controlSize(.mini)
                    .help("在专用 Chrome 窗口登录 Gemini，登录后关闭该窗口")
                Menu("设置") {
                    Toggle("后台刷新 G", isOn: Binding(
                        get: { store.geminiBackgroundQuota }, set: store.setGeminiBackgroundQuota
                    ))
                    .disabled(store.refreshing || store.savingCodexModel || store.openingGemini)
                    Toggle("Gemini 网页卸载", isOn: Binding(
                        get: { store.geminiWebOffload }, set: store.setGeminiWebOffload
                    ))
                    if store.geminiWebOffload {
                        Picker("网页模式", selection: Binding(
                            get: { store.geminiWebMode }, set: store.setGeminiWebMode
                        )) {
                            ForEach(GeminiWebMode.allCases) { mode in
                                Text(mode.title).tag(mode)
                            }
                        }
                    }
                }
                .menuStyle(.borderlessButton)
                .controlSize(.small)
                .fixedSize()
                .accessibilityLabel("Gemini 网页设置")
            }
            if let message = store.geminiBackgroundMessage ?? store.geminiWebMessage {
                Text(message).font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private var takeoverSection: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Label("后台接力", systemImage: "arrow.triangle.2.circlepath")
                    .font(.caption.weight(.semibold))
                Spacer()
                if store.takeovers.contains(where: \.isTerminal) {
                    Button("清除已完成", action: store.clearFinishedTakeovers)
                        .buttonStyle(.link)
                        .font(.caption2)
                }
            }
            ForEach(store.takeovers) { item in
                VStack(alignment: .leading, spacing: 2) {
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        VStack(alignment: .leading, spacing: 1) {
                            Text(item.branch.isEmpty ? item.repoName : "\(item.repoName) · \(item.branch)")
                                .font(.caption.weight(.medium))
                                .lineLimit(1)
                            Text(item.directionLabel)
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 6)
                        HStack(spacing: 6) {
                            if let logPath = item.logPath, !logPath.isEmpty {
                                Button("日志") {
                                    NSWorkspace.shared.open(URL(fileURLWithPath: logPath))
                                }
                                .buttonStyle(.link)
                                .font(.caption2)
                                .help("打开实时接力日志")
                            }
                            Text(item.stateBadge)
                                .font(.caption2.weight(.semibold))
                                .foregroundStyle(takeoverBadgeColor(for: item))
                        }
                    }
                    if let summary = item.summary, !summary.isEmpty {
                        Text(summary)
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                            .lineLimit(2)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
    }

    private func takeoverBadgeColor(for item: TakeoverItem) -> Color {
        switch item.state {
        case "running", "fallback": .accentColor
        case "completed": .green
        case "failed", "interrupted": .orange
        default: .secondary
        }
    }

    private var details: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(Provider.allCases, id: \.self) { provider in
                if provider != .codex { Divider() }
                providerSection(provider)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 11)
    }

    private func providerSection(_ provider: Provider) -> some View {
        let reading = store.readings[provider]
        return VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(provider.rawValue).font(.subheadline.weight(.semibold))
                Spacer()
                if reading?.groups.isEmpty != false { Text("—").foregroundStyle(.secondary) }
                if provider == .gemini,
                   let updated = reading?.groups.flatMap(\.windows).filter({ !$0.isCached }).compactMap(\.sourceUpdatedAt).first {
                    let label = store.geminiBackgroundQuota ? "网页更新于" : "数据更新于"
                    Text("\(label) \(updated.formatted(date: .omitted, time: .shortened))")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            ForEach(reading?.groups ?? []) { group in
                if !group.displayName.isEmpty {
                    Text(group.displayName).font(.caption.weight(.medium)).foregroundStyle(.secondary)
                }
                ForEach(group.windows) { window in
                    HStack(alignment: .firstTextBaseline) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(window.title).font(.subheadline)
                            if let reset = resetLabel(for: window) {
                                Text(reset).font(.caption).foregroundStyle(.secondary)
                            }
                        }
                        Spacer()
                        Text(window.displayWithSource)
                            .font(.subheadline.weight(.semibold).monospacedDigit())
                            .foregroundStyle(window.isCached ? Color.secondary :
                                             window.remaining.map { $0 <= 15 } == true ? Color.orange : Color.primary)
                            .accessibilityLabel("剩余 \(window.displayWithSource)")
                    }
                }
            }
            if let message = reading?.message {
                Text(message).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            } else if reading == nil {
                Text("正在读取…").font(.caption).foregroundStyle(.secondary)
            }
            if let action = reading?.action {
                actionButton(action).font(.caption).buttonStyle(.link)
            }
            switch provider {
            case .codex:
                modelPicker("默认模型", catalog: store.codexModels, emptyLabel: "自动",
                            canClear: false, saving: store.savingCodexModel, select: store.selectCodexModel)
                effortPicker(store.codexModels, saving: store.savingCodexModel, select: store.selectCodexEffort)
            case .gemini:
                agyPickers(.gemini)
            case .antigravity:
                agyPickers(.antigravity)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private func agyPickers(_ route: AgyRoute) -> some View {
        let catalog = store.catalog(for: route)
        modelPicker("默认模型", catalog: catalog, emptyLabel: "按协作规则", canClear: true, saving: false) {
            store.selectAgyModel($0, for: route)
        }
        effortPicker(catalog, saving: false) { store.selectAgyEffort($0, for: route) }
    }

    private func effortPicker(_ catalog: ModelCatalog, saving: Bool,
                              select: @escaping (String) -> Void) -> some View {
        let efforts = catalog.selectedOption?.efforts ?? []
        return HStack(spacing: 8) {
            Text("推理档位").font(.caption).foregroundStyle(.secondary)
            Spacer(minLength: 0)
            Picker("推理档位", selection: Binding(get: { catalog.effort }, set: {
                if let value = $0 { select(value) }
            })) {
                if catalog.effort == nil { Text("自动").tag(nil as String?) }
                if let effort = catalog.effort, !efforts.contains(effort) {
                    Text(effortLabel(effort)).tag(Optional(effort))
                }
                ForEach(efforts, id: \.self) { value in
                    Text(effortLabel(value)).tag(Optional(value))
                }
            }
            .labelsHidden()
            .controlSize(.small)
            .frame(maxWidth: 173)
            .disabled(store.loadingModels || saving || efforts.isEmpty)
        }
    }

    private func effortLabel(_ value: String) -> String {
        switch value {
        case "none": "无"
        case "minimal": "最少"
        case "low": "低"
        case "medium": "中"
        case "high": "高"
        case "xhigh": "极高"
        case "max": "最高"
        case "ultra": "Ultra"
        case "persistent": "Persistent"
        default: value
        }
    }

    private func modelPicker(_ title: String, catalog: ModelCatalog, emptyLabel: String,
                             canClear: Bool, saving: Bool, select: @escaping (String?) -> Void) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 8) {
                Text(title).font(.caption).foregroundStyle(.secondary)
                Spacer(minLength: 0)
                Picker(title, selection: Binding(get: { catalog.selected }, set: select)) {
                    if canClear || catalog.selected == nil {
                        Text(emptyLabel).tag(nil as String?)
                    }
                    if let selected = catalog.selected, !catalog.options.contains(where: { $0.id == selected }) {
                        Text(selected).tag(Optional(selected))
                    }
                    ForEach(catalog.options) { option in
                        Text(option.title).tag(Optional(option.id))
                    }
                }
                .labelsHidden()
                .controlSize(.small)
                .frame(maxWidth: 173)
                .disabled(store.loadingModels || saving || (catalog.options.isEmpty && !(canClear && catalog.selected != nil)))
            }
            if let message = catalog.message {
                Text(message).font(.caption).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.top, 3)
    }

    @ViewBuilder private func actionButton(_ action: QuotaAction) -> some View {
        switch action {
        case .allowAccessibility:
            Button("打开辅助功能设置") {
                let options = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true]
                _ = AXIsProcessTrustedWithOptions(options as CFDictionary)
                if let settings = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility") {
                    NSWorkspace.shared.open(settings)
                }
            }
        case .openGemini:
            if NSWorkspace.shared.urlForApplication(withBundleIdentifier: GeminiQuota.bundleID) != nil {
                Button(store.openingGemini ? "正在打开 Gemini 用量限额…" : "打开 Gemini 用量限额") {
                    store.openGeminiUsageLimits()
                }
                .disabled(store.openingGemini || store.refreshing)
            } else if let url = URL(string: "https://gemini.google.com/usage") {
                Link("查看 Gemini 网页额度", destination: url)
            }
        case .geminiWebLogin:
            Button("登录 Gemini 网页", action: store.openGeminiWebLogin)
        case .copyAntigravityLogin:
            Button(store.copiedLogin ? "已复制登录命令" : "复制登录命令", action: store.copyLoginCommand)
        case .antigravityDocs:
            if let url = URL(string: "https://antigravity.google/docs/cli/commands/usage/") {
                Link("查看 Antigravity CLI 说明", destination: url)
            }
        }
    }
}
