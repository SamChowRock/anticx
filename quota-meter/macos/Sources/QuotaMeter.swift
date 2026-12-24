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
                        print("  \(window.title)  \(window.display)  \(resetLabel(for: window) ?? "")")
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

@MainActor
final class QuotaStore: ObservableObject {
    @Published private(set) var readings: [Provider: Reading] = [:]
    @Published private(set) var refreshing = false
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
    @Published private(set) var takeovers: [TakeoverItem] = []
    private var notifiedTakeoverIDs = Set<String>()
    private var lastTakeoverMtime: Date?
    private var requestedNotificationAuth = false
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

    private func notifyTakeoverCompletions(_ items: [TakeoverItem]) {
        guard Bundle.main.bundleIdentifier != nil else { return }
        let center = UNUserNotificationCenter.current()
        if !requestedNotificationAuth {
            requestedNotificationAuth = true
            center.requestAuthorization(options: [.alert, .sound]) { _, _ in }
        }
        for item in items {
            let content = UNMutableNotificationContent()
            content.title = item.state == "completed" ? "AI 额度：后台接力已完成" : "AI 额度：后台接力异常结束"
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
        autoOrchestration = AutoOrchestration.isEnabled()
        pollTakeovers()
        Task {
            let codexCatalog = Task.detached { CodexModels.read() }
            let agyCatalog = Task.detached { AgyModels.read() }
            await withTaskGroup(of: (Provider, Reading).self) { group in
                for provider in Provider.allCases {
                    group.addTask { (provider, provider.read()) }
                }
                for await (provider, reading) in group {
                    readings[provider] = reading
                    onUpdate?()
                }
            }
            codexModels = await codexCatalog.value
            agyModels = await agyCatalog.value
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
        guard !refreshing, !savingCodexModel else { return }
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
        guard !refreshing, model != catalog.selected, model == nil || option != nil else { return }
        saveAgy(route, model: model, effort: option?.effectiveEffort(catalog.effort))
    }

    func selectAgyEffort(_ effort: String, for route: AgyRoute) {
        let catalog = catalog(for: route)
        guard !refreshing, let model = catalog.selectedOption, effort != catalog.effort,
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
        guard !openingGemini, !refreshing else { return }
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
    private var takeoverTimer: Timer?

    func applicationDidFinishLaunching(_ notification: Notification) {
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
        takeoverTimer = Timer.scheduledTimer(timeInterval: 3, target: self, selector: #selector(pollTakeovers),
                                            userInfo: nil, repeats: true)
    }

    func applicationWillTerminate(_ notification: Notification) {
        refreshTimer?.invalidate()
        takeoverTimer?.invalidate()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !panel.isVisible { togglePopover() }
        return true
    }

    func windowDidResignKey(_ notification: Notification) {
        panel.orderOut(nil)
    }

    @objc private func refresh() { store.refresh() }

    @objc private func pollTakeovers() { store.pollTakeovers() }

    @objc private func togglePopover() {
        if panel.isVisible {
            panel.orderOut(nil)
        } else {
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
        let entries = MenuBarEntry.entries(from: store.readings)
        let activeTakeovers = store.takeovers.filter(\.isActive)
        let prefix = activeTakeovers.isEmpty ? "" : (activeTakeovers.count > 1 ? "⇄\(activeTakeovers.count) · " : "⇄ · ")
        statusItem.button?.attributedTitle = NSAttributedString(
            string: prefix + entries.map(\.menuBarText).joined(separator: " · "),
            attributes: [.font: NSFont.monospacedDigitSystemFont(ofSize: 12, weight: .medium)]
        )
        var tips = entries.map(\.toolTipText)
        for item in activeTakeovers {
            tips.append("后台接力: \(item.repoName) (\(item.directionLabel)) \(item.stateBadge)")
        }
        statusItem.button?.toolTip = tips.joined(separator: "\n")
    }
}

private struct QuotaPopover: View {
    @ObservedObject var store: QuotaStore

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Label("AI 额度", systemImage: "gauge")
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
                    Text(item.stateBadge)
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(takeoverBadgeColor(for: item))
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
                        Text(window.display)
                            .font(.subheadline.weight(.semibold).monospacedDigit())
                            .foregroundStyle(window.remaining.map { $0 <= 10 } == true ? Color.orange : Color.primary)
                            .accessibilityLabel("剩余 \(window.display)")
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
            .disabled(store.refreshing || saving || efforts.isEmpty)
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
                .disabled(store.refreshing || saving || (catalog.options.isEmpty && !(canClear && catalog.selected != nil)))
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
        case .copyAntigravityLogin:
            Button(store.copiedLogin ? "已复制登录命令" : "复制登录命令", action: store.copyLoginCommand)
        case .antigravityDocs:
            if let url = URL(string: "https://antigravity.google/docs/cli/commands/usage/") {
                Link("查看 Antigravity CLI 说明", destination: url)
            }
        }
    }
}
