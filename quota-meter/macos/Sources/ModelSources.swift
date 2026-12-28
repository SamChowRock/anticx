import Foundation

struct ModelOption: Sendable, Identifiable {
    let id: String
    let title: String
    var efforts: [String] = []
    var defaultEffort: String? = nil

    func effectiveEffort(_ preferred: String?) -> String? {
        if let preferred, efforts.contains(preferred) { return preferred }
        if let defaultEffort, efforts.contains(defaultEffort) { return defaultEffort }
        return efforts.first
    }
}

struct ModelCatalog: Sendable {
    var options: [ModelOption] = []
    var selected: String? = nil
    var message: String? = nil
    var effort: String? = nil
    var labelsByID: [String: String] = [:]

    var selectedOption: ModelOption? {
        options.first { $0.id == selected }
    }
}

struct AgyModelEntry: Sendable, Equatable {
    let id: String
    let label: String
}

final class CodexConnection {
    static var executableURL: URL? {
        let bundled = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
        return executable(named: "codex", fallbacks: [bundled])
    }

    private let command: Command
    private var nextID = 1

    init(_ cli: URL) throws {
        command = try Command(cli, ["app-server"], timeout: 15, interactive: true)
        _ = try request("initialize", params: [
            "clientInfo": ["name": "quota_meter", "title": "AI Quota Meter", "version": "1.1"],
        ])
        try command.send(["method": "initialized"])
    }

    func request(_ method: String, params: [String: Any]? = nil) throws -> Data {
        let id = nextID
        nextID += 1
        var message: [String: Any] = ["id": id, "method": method]
        if let params { message["params"] = params }
        try command.send(message)
        return try command.response(id: id)
    }
}

enum CodexModels {
    private struct Page: Decodable {
        let data: [Entry]
        let nextCursor: String?

        struct Entry: Decodable {
            let model: String
            let displayName: String
            let hidden: Bool?
            let isDefault: Bool?
            let defaultReasoningEffort: String?
            let supportedReasoningEfforts: [Effort]?

            struct Effort: Decodable {
                let reasoningEffort: String
            }
        }
    }

    private struct Configuration: Decodable {
        let config: Settings

        struct Settings: Decodable {
            let model: String?
            let modelReasoningEffort: String?

            enum CodingKeys: String, CodingKey {
                case model
                case modelReasoningEffort = "model_reasoning_effort"
            }
        }
    }

    static func read() -> ModelCatalog {
        guard let cli = CodexConnection.executableURL else {
            return ModelCatalog(message: "找不到 Codex CLI。")
        }
        do {
            let connection = try CodexConnection(cli)
            let decoder = JSONDecoder()
            var options: [ModelOption] = []
            var ids = Set<String>()
            var seenCursors = Set<String>()
            var cursor: String?
            var recommended: String?
            repeat {
                var params: [String: Any] = ["includeHidden": false, "limit": 50]
                if let cursor { params["cursor"] = cursor }
                let page = try decoder.decode(Page.self, from: connection.request("model/list", params: params))
                for model in page.data where model.hidden != true && ids.insert(model.model).inserted {
                    options.append(ModelOption(id: model.model, title: model.displayName,
                                               efforts: model.supportedReasoningEfforts?.map(\.reasoningEffort) ?? [],
                                               defaultEffort: model.defaultReasoningEffort))
                    if model.isDefault == true { recommended = model.model }
                }
                cursor = page.nextCursor
                if let cursor, !seenCursors.insert(cursor).inserted { throw CommandError.responseMissing }
            } while cursor != nil

            let settings = try decoder.decode(Configuration.self, from: connection.request(
                "config/read", params: ["includeLayers": false]
            )).config
            let selected = settings.model ?? recommended
            let effort = options.first { $0.id == selected }?.effectiveEffort(settings.modelReasoningEffort)
            return ModelCatalog(options: options, selected: selected,
                                message: options.isEmpty ? "当前账号没有可读的 Codex 模型。" : nil,
                                effort: effort)
        } catch {
            return ModelCatalog(message: "未能读取 Codex 模型列表。")
        }
    }

    static func select(model: String? = nil, effort: String? = nil) throws {
        let settings = [("model", model), ("model_reasoning_effort", effort)]
        let edits = settings.compactMap { key, value in
            value.map { ["keyPath": key, "value": $0, "mergeStrategy": "replace"] }
        }
        guard !edits.isEmpty, let cli = CodexConnection.executableURL else { throw CommandError.responseMissing }
        let connection = try CodexConnection(cli)
        _ = try connection.request("config/batchWrite", params: ["edits": edits])
    }
}

enum AutoOrchestration {
    static var preferencesDirectory: URL {
        if let override = ProcessInfo.processInfo.environment["ANTICX_PREFERENCES_DIR"], !override.isEmpty {
            return URL(fileURLWithPath: (override as NSString).expandingTildeInPath, isDirectory: true)
        }
        return FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/AI Quota Meter", isDirectory: true)
    }

    static var preference: URL {
        preferencesDirectory.appendingPathComponent("auto-orchestration")
    }

    static func isEnabled(at url: URL? = nil) -> Bool {
        guard let raw = try? String(contentsOf: url ?? preference, encoding: .utf8) else {
            return false
        }
        switch raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "on", "true", "1":
            return true
        default:
            return false
        }
    }

    static func setEnabled(_ enabled: Bool, at url: URL? = nil) throws {
        let file = url ?? preference
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data((enabled ? "on\n" : "off\n").utf8).write(to: file, options: .atomic)
        if !enabled && url == nil && !GeminiQuota.readsInBackground {
            GeminiWebOffload.stopWarmHeadless()
        }
    }
}

enum GeminiWebMode: String, CaseIterable, Identifiable {
    case auto = "auto"
    case helium = "helium"
    case neon = "neon"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .auto: "自动"
        case .helium: "Helium (快速)"
        case .neon: "Neon (深度)"
        }
    }
}

enum GeminiWebOffload {
    static var preference: URL {
        AutoOrchestration.preferencesDirectory.appendingPathComponent("gemini-web-offload")
    }

    static var modelPreference: URL {
        AutoOrchestration.preferencesDirectory.appendingPathComponent("gemini-web-model")
    }

    static var endpointURL: URL {
        AutoOrchestration.preferencesDirectory.appendingPathComponent("gemini-web-endpoint.json")
    }

    static var profileDirectory: URL {
        if let override = ProcessInfo.processInfo.environment["ANTICX_GEMINI_WEB_PROFILE_DIR"], !override.isEmpty {
            return URL(fileURLWithPath: (override as NSString).expandingTildeInPath, isDirectory: true)
        }
        return AutoOrchestration.preferencesDirectory.appendingPathComponent("gemini-web-profile", isDirectory: true)
    }

    static func isEnabled(at url: URL? = nil) -> Bool {
        AutoOrchestration.isEnabled(at: url ?? preference)
    }

    static func setEnabled(_ enabled: Bool, at url: URL? = nil) throws {
        try AutoOrchestration.setEnabled(enabled, at: url ?? preference)
        if !enabled && url == nil && !GeminiQuota.readsInBackground {
            stopWarmHeadless()
        }
    }

    static func selectedMode(at url: URL? = nil) -> GeminiWebMode {
        let file = url ?? modelPreference
        guard let raw = try? String(contentsOf: file, encoding: .utf8) else { return .auto }
        return GeminiWebMode(rawValue: raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()) ?? .auto
    }

    static func setSelectedMode(_ mode: GeminiWebMode, at url: URL? = nil) throws {
        let file = url ?? modelPreference
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data("\(mode.rawValue)\n".utf8).write(to: file, options: .atomic)
    }

    private struct EndpointRecord: Codable {
        var cdpUrl: String?
        var port: Int?
        var pid: Int?
        var headful: Bool?
        var profileDir: String?
        var startedAt: String?
        var lastActiveAt: Int64?
        var activeRequests: Int?

        enum CodingKeys: String, CodingKey {
            case port, pid, headful
            case cdpUrl = "cdp_url"
            case profileDir = "profile_dir"
            case startedAt = "started_at"
            case lastActiveAt = "last_active_at"
            case activeRequests = "active_requests"
        }
    }

    private static func readEndpoint() -> EndpointRecord? {
        guard let data = try? Data(contentsOf: endpointURL) else { return nil }
        return try? JSONDecoder().decode(EndpointRecord.self, from: data)
    }

    private static func isPidAlive(_ pid: Int) -> Bool {
        guard pid > 0 else { return false }
        if kill(pid_t(pid), 0) == 0 { return true }
        return errno == EPERM
    }

    static func stopWarmHeadless() {
        guard let ep = readEndpoint(), ep.headful == false else { return }
        if let pid = ep.pid, isPidAlive(pid) {
            _ = kill(pid_t(pid), SIGTERM)
            for _ in 0..<20 {
                if !isPidAlive(pid) { break }
                usleep(60_000)
            }
        }
        try? FileManager.default.removeItem(at: endpointURL)
    }

    private static func allocateLoopbackPort() -> Int? {
        let fd = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP)
        guard fd >= 0 else { return nil }
        defer { close(fd) }
        var reuse: Int32 = 1
        _ = setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &reuse, socklen_t(MemoryLayout<Int32>.size))
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = 0
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        let bound = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bound == 0 else { return nil }
        var outAddr = sockaddr_in()
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        let named = withUnsafeMutablePointer(to: &outAddr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                getsockname(fd, $0, &len)
            }
        }
        guard named == 0 else { return nil }
        return Int(UInt16(bigEndian: outAddr.sin_port))
    }

    static func findBrowserPath() -> String? {
        let env = ProcessInfo.processInfo.environment
        let candidates = [
            env["ANTICX_GEMINI_WEB_BROWSER"],
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/opt/homebrew/bin/chromium",
        ].compactMap { $0 }.filter { !$0.isEmpty }
        return candidates.first { FileManager.default.isExecutableFile(atPath: $0) }
    }

    static func openLoginWindow() throws {
        guard let browser = findBrowserPath() else {
            throw NSError(domain: "GeminiWebOffload", code: 1, userInfo: [
                NSLocalizedDescriptionKey: "未找到 Chrome / Chromium 浏览器。"
            ])
        }
        let dir = profileDirectory
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

        // Release SingletonLock from any warm headless daemon before opening a visible window.
        stopWarmHeadless()

        // If a headful login Chrome process is already alive, ask it to open a new window over SingletonSocket.
        if let existing = readEndpoint(), existing.headful == true, let pid = existing.pid, isPidAlive(pid) {
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: browser)
            proc.arguments = [
                "--user-data-dir=\(dir.path)",
                "--new-window",
                "https://gemini.google.com/app",
            ]
            try proc.run()
            return
        }

        let port = allocateLoopbackPort() ?? 0
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: browser)
        var args = [
            "--remote-debugging-port=\(port)",
            "--remote-debugging-address=127.0.0.1",
            "--user-data-dir=\(dir.path)",
            "--no-first-run",
            "--no-default-browser-check",
            "--new-window",
            "https://gemini.google.com/app",
        ]
        if port == 0 {
            args[0] = "--remote-debugging-port=0"
        }
        proc.arguments = args
        try proc.run()

        if port > 0 {
            let formatter = ISO8601DateFormatter()
            let record = EndpointRecord(
                cdpUrl: "http://127.0.0.1:\(port)",
                port: port,
                pid: Int(proc.processIdentifier),
                headful: true,
                profileDir: dir.path,
                startedAt: formatter.string(from: Date()),
                lastActiveAt: Int64(Date().timeIntervalSince1970 * 1000),
                activeRequests: 0
            )
            if let encoded = try? JSONEncoder().encode(record) {
                try? encoded.write(to: endpointURL, options: .atomic)
            }
        }
    }
}

struct TakeoverItem: Sendable, Identifiable, Equatable {
    let id: String
    let pid: Int?
    let repoName: String
    let branch: String
    let fromAgent: String
    let target: String
    let model: String?
    let mode: String
    let state: String
    let exitCode: Int?
    let updatedAt: Date?
    let summary: String?
    let logPath: String?

    var isActive: Bool { state == "running" || state == "fallback" }
    var isTerminal: Bool { state == "completed" || state == "failed" || state == "interrupted" || state == "cancelled" }

    var directionLabel: String {
        "\(Self.agentName(fromAgent)) → \(Self.agentName(target))"
    }

    var stateBadge: String {
        switch state {
        case "running":
            return mode == "resume" ? "增量续跑中…" : "运行中…"
        case "fallback":
            return "回退新会话…"
        case "completed":
            return "已完成"
        case "failed":
            return exitCode.map { "失败 (\($0))" } ?? "失败"
        case "cancelled": return "已取消"
        case "interrupted":
            return "已中断"
        default:
            return state
        }
    }

    private static func agentName(_ raw: String) -> String {
        switch raw.lowercased() {
        case "agy", "antigravity": "Antigravity"
        case "codex": "Codex"
        default: raw
        }
    }
}

enum TakeoverMonitor {
    static var feedURL: URL {
        AutoOrchestration.preferencesDirectory.appendingPathComponent("active-takeovers.json")
    }

    private struct Feed: Codable {
        var version: Int?
        var updatedAt: String?
        var items: [RawItem]?

        enum CodingKeys: String, CodingKey {
            case version
            case updatedAt = "updated_at"
            case items
        }
    }

    private struct RawItem: Codable {
        var id: String
        var pid: Int?
        var worktree: String?
        var repoName: String?
        var branch: String?
        var fromAgent: String?
        var target: String?
        var model: String?
        var mode: String?
        var state: String?
        var exitCode: Int?
        var startedAt: String?
        var updatedAt: String?
        var completedAt: String?
        var summary: String?
        var logPath: String?

        enum CodingKeys: String, CodingKey {
            case id, pid, worktree, branch, target, model, mode, state, summary
            case repoName = "repo_name"
            case fromAgent = "from_agent"
            case exitCode = "exit_code"
            case startedAt = "started_at"
            case updatedAt = "updated_at"
            case completedAt = "completed_at"
            case logPath = "log_path"
        }
    }

    static func isProcessAlive(_ pid: Int) -> Bool {
        guard pid > 0 else { return false }
        if Darwin.kill(pid_t(pid), 0) == 0 { return true }
        return errno == EPERM
    }

    static func read(at url: URL? = nil, now: Date = .now, maxDisplay: Int = 3,
                     pidChecker: (Int) -> Bool = isProcessAlive) -> [TakeoverItem] {
        let targetURL = url ?? feedURL
        guard let rawData = try? Data(contentsOf: targetURL),
              let feed = try? JSONDecoder().decode(Feed.self, from: rawData),
              let rawItems = feed.items else {
            return []
        }

        let iso = ISO8601DateFormatter()
        let fracISO = ISO8601DateFormatter()
        fracISO.formatOptions.insert(.withFractionalSeconds)
        func parseDate(_ text: String?) -> Date? {
            guard let text else { return nil }
            return iso.date(from: text) ?? fracISO.date(from: text)
        }

        let parsed: [TakeoverItem] = rawItems.compactMap { item in
            guard !item.id.isEmpty else { return nil }
            var effectiveState = (item.state ?? "running").lowercased()
            if (effectiveState == "running" || effectiveState == "fallback"),
               let pid = item.pid, !pidChecker(pid) {
                effectiveState = "interrupted"
            }
            let updated = parseDate(item.completedAt ?? item.updatedAt ?? item.startedAt)
            if (effectiveState == "completed" || effectiveState == "failed" || effectiveState == "interrupted" || effectiveState == "cancelled"),
               let updated, now.timeIntervalSince(updated) > 21_600 {
                return nil
            }
            let repo = item.repoName?.trimmingCharacters(in: .whitespacesAndNewlines)
            let fallbackRepo = item.worktree.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "worktree"
            let target = item.target ?? "agy"
            let fromAgent = item.fromAgent ?? (target == "agy" ? "codex" : "agy")
            return TakeoverItem(
                id: item.id,
                pid: item.pid,
                repoName: (repo?.isEmpty == false ? repo! : fallbackRepo),
                branch: item.branch ?? "",
                fromAgent: fromAgent,
                target: target,
                model: item.model,
                mode: item.mode ?? "fresh",
                state: effectiveState,
                exitCode: item.exitCode,
                updatedAt: updated,
                summary: item.summary?.trimmingCharacters(in: .whitespacesAndNewlines),
                logPath: item.logPath?.trimmingCharacters(in: .whitespacesAndNewlines)
            )
        }

        let sorted = parsed.sorted { lhs, rhs in
            if lhs.isActive != rhs.isActive { return lhs.isActive && !rhs.isActive }
            return (lhs.updatedAt ?? .distantPast) > (rhs.updatedAt ?? .distantPast)
        }
        return Array(sorted.prefix(maxDisplay))
    }

    static func clearFinished(at url: URL? = nil, pidChecker: (Int) -> Bool = isProcessAlive) {
        let targetURL = url ?? feedURL
        let lock = open(targetURL.path + ".lock", O_CREAT | O_RDWR | O_CLOEXEC, 0o600)
        guard lock >= 0 else { return }
        defer { close(lock) }
        var locked = false
        for attempt in 0..<8 {
            if flock(lock, LOCK_EX | LOCK_NB) == 0 {
                locked = true
                break
            }
            if errno != EWOULDBLOCK && errno != EAGAIN { return }
            if attempt < 7 { usleep(25_000) }
        }
        guard locked else { return }
        guard let rawData = try? Data(contentsOf: targetURL),
              var feed = try? JSONSerialization.jsonObject(with: rawData) as? [String: Any],
              let items = feed["items"] as? [[String: Any]] else { return }
        feed["items"] = items.filter { item in
            let state = (item["state"] as? String ?? "").lowercased()
            guard state == "running" || state == "fallback" else { return false }
            if let pid = item["pid"] as? Int { return pidChecker(pid) }
            return false
        }
        if let encoded = try? JSONSerialization.data(withJSONObject: feed) {
            try? encoded.write(to: targetURL, options: .atomic)
        }
    }
}

enum AgyRoute: String, CaseIterable, Sendable {
    case gemini, antigravity

    var preference: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/AI Quota Meter/\(rawValue)-model")
    }

    func accepts(_ id: String) -> Bool {
        id.range(of: #"^[a-z][a-z0-9]+(?:[.-][a-z0-9]+)+$"#, options: .regularExpression) != nil
            && !id.split(separator: "-").contains("orchestrator")
            && (self == .antigravity || id.hasPrefix("gemini-"))
    }

    func selected(at url: URL? = nil) -> String? {
        let value = (try? String(contentsOf: url ?? preference, encoding: .utf8))?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return value.flatMap { accepts($0) ? $0 : nil }
    }

    func select(model: String?, effort: String?, labels: [String: String] = [:], at url: URL? = nil,
                cliSettingsURL: URL? = nil, appStateURL: URL? = nil) throws {
        let id = model.map { AgyModels.modelID($0, effort: effort) }
        if let id, !accepts(id) { throw CommandError.responseMissing }
        let file = url ?? preference
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data(((id ?? "") + "\n").utf8).write(to: file, options: .atomic)
        if self == .antigravity, url == nil || cliSettingsURL != nil || appStateURL != nil {
            try AntigravitySettingsSync.sync(
                modelID: id,
                labels: labels,
                clearAppStateWhenNil: true,
                cliSettingsURL: cliSettingsURL,
                appStateURL: appStateURL
            )
        }
    }

    func catalog(entries: [AgyModelEntry] = [], message: String? = nil, at url: URL? = nil) -> ModelCatalog {
        let availableEntries = entries.filter { accepts($0.id) }
        let available = availableEntries.map(\.id)
        let labelsByID = Dictionary(uniqueKeysWithValues: availableEntries.compactMap { entry in
            entry.label.isEmpty ? nil : (entry.id, entry.label)
        })
        let saved = selected(at: url)
        let selection = saved.map(AgyModels.split)
        return ModelCatalog(
            options: AgyModels.options(availableEntries),
            selected: selection?.model,
            message: message ?? (saved.map { !available.contains($0) } == true
                                  ? "已保存的型号或档位当前不可用，请重新选择。" : nil),
            effort: selection?.effort,
            labelsByID: labelsByID
        )
    }

    func catalog(ids: [String], message: String? = nil, at url: URL? = nil) -> ModelCatalog {
        catalog(entries: ids.map { AgyModelEntry(id: $0, label: "") }, message: message, at: url)
    }
}

enum AntigravitySettingsSync {
    static var defaultCLISettingsURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".gemini/antigravity-cli/settings.json")
    }

    static var defaultAppStateURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".gemini/antigravity/antigravity_state.pbtxt")
    }

    private static let appEnumByLabel: [String: String] = [
        // Consumer Google Account Gemini models
        "Gemini Neon (Low)": "MODEL_PLACEHOLDER_M534",
        "Gemini Neon (Medium)": "MODEL_PLACEHOLDER_M533",
        "Gemini Neon (High)": "MODEL_PLACEHOLDER_M532",
        "Gemini Neon (XHigh)": "MODEL_PLACEHOLDER_M535",
        "Gemini Carbon (Low)": "MODEL_PLACEHOLDER_M438",
        "Gemini Carbon (Medium)": "MODEL_PLACEHOLDER_M437",
        "Gemini Carbon (High)": "MODEL_PLACEHOLDER_M427",
        "Gemini Helium (Low)": "MODEL_PLACEHOLDER_M558",
        "Gemini Helium (Medium)": "MODEL_PLACEHOLDER_M557",
        "Gemini Helium (High)": "MODEL_PLACEHOLDER_M556",
        "Gemini Helium (XHigh)": "MODEL_PLACEHOLDER_M559",
        "Gemini Hydrogen (Low)": "MODEL_PLACEHOLDER_M488",
        "Gemini Hydrogen (Medium)": "MODEL_PLACEHOLDER_M487",
        "Gemini Hydrogen (High)": "MODEL_PLACEHOLDER_M486",
        "Gemini Hydrogen (XHigh)": "MODEL_PLACEHOLDER_M489",
        // BYOK / Gemini 4 labeled variants
        "Gemini 4 Neon (Low)": "MODEL_PLACEHOLDER_M467",
        "Gemini 4 Neon (Medium)": "MODEL_PLACEHOLDER_M466",
        "Gemini 4 Neon (High)": "MODEL_PLACEHOLDER_M465",
        "Gemini 4 Neon (XHigh)": "MODEL_PLACEHOLDER_M468",
        "Gemini 4 Carbon (Low)": "MODEL_PLACEHOLDER_M438",
        "Gemini 4 Carbon (Medium)": "MODEL_PLACEHOLDER_M437",
        "Gemini 4 Carbon (High)": "MODEL_PLACEHOLDER_M427",
        "Gemini 4 Helium (Low)": "MODEL_PLACEHOLDER_M565",
        "Gemini 4 Helium (Medium)": "MODEL_PLACEHOLDER_M564",
        "Gemini 4 Helium (High)": "MODEL_PLACEHOLDER_M563",
        "Gemini 4 Helium (XHigh)": "MODEL_PLACEHOLDER_M566",
        "Gemini 4 Hydrogen (Low)": "MODEL_PLACEHOLDER_M463",
        "Gemini 4 Hydrogen (Medium)": "MODEL_PLACEHOLDER_M462",
        "Gemini 4 Hydrogen (High)": "MODEL_PLACEHOLDER_M461",
        "Gemini 4 Hydrogen (XHigh)": "MODEL_PLACEHOLDER_M464",
        // Argon & Gemini 3.x models
        "Gemini Argon (Low)": "MODEL_PLACEHOLDER_M419",
        "Gemini Argon (Medium)": "MODEL_PLACEHOLDER_M418",
        "Gemini Argon (High)": "MODEL_PLACEHOLDER_M417",
        "Gemini 4 Argon (Low)": "MODEL_PLACEHOLDER_M419",
        "Gemini 4 Argon (Medium)": "MODEL_PLACEHOLDER_M418",
        "Gemini 4 Argon (High)": "MODEL_PLACEHOLDER_M417",
        "Gemini 3.8 Flash (Low)": "MODEL_PLACEHOLDER_M320",
        "Gemini 3.8 Flash (Medium)": "MODEL_PLACEHOLDER_M319",
        "Gemini 3.8 Flash (High)": "MODEL_PLACEHOLDER_M318",
        "Gemini 3.7 Flash (Low)": "MODEL_PLACEHOLDER_M300",
        "Gemini 3.7 Flash (Medium)": "MODEL_PLACEHOLDER_M299",
        "Gemini 3.7 Flash (High)": "MODEL_PLACEHOLDER_M298",
        "Gemini 3.6 Flash (Low)": "MODEL_PLACEHOLDER_M73",
        "Gemini 3.6 Flash (Medium)": "MODEL_PLACEHOLDER_M72",
        "Gemini 3.6 Flash (High)": "MODEL_PLACEHOLDER_M71",
        "Gemini 3.1 Pro": "MODEL_PLACEHOLDER_M36",
        "Gemini 3.1 Pro (Low)": "MODEL_PLACEHOLDER_M36",
        "Gemini 3.1 Pro (High)": "MODEL_PLACEHOLDER_M37",
        "Gemini 3.1 Flash Lite": "MODEL_PLACEHOLDER_M50",
        // Claude & third-party models
        "Claude Opus 5.5 (Low)": "MODEL_PLACEHOLDER_M400",
        "Claude Opus 5.5 (Medium)": "MODEL_PLACEHOLDER_M401",
        "Claude Opus 5.5 (High)": "MODEL_PLACEHOLDER_M402",
        "Claude Opus 5.5 (Max)": "MODEL_PLACEHOLDER_M406",
        "Claude Sonnet 5.5 (Low)": "MODEL_PLACEHOLDER_M403",
        "Claude Sonnet 5.5 (Medium)": "MODEL_PLACEHOLDER_M404",
        "Claude Sonnet 5.5 (High)": "MODEL_PLACEHOLDER_M405",
        "Claude Sonnet 5.5 (Max)": "MODEL_PLACEHOLDER_M407",
        "GPT-OSS 120B (Medium)": "MODEL_OPENAI_GPT_OSS_120B_MEDIUM",
    ]

    private static let fallbackByID: [String: (label: String, appEnum: String)] = [
        "gemini-4-neon-low": ("Gemini Neon (Low)", "MODEL_PLACEHOLDER_M534"),
        "gemini-4-neon-medium": ("Gemini Neon (Medium)", "MODEL_PLACEHOLDER_M533"),
        "gemini-4-neon-high": ("Gemini Neon (High)", "MODEL_PLACEHOLDER_M532"),
        "gemini-4-neon-xhigh": ("Gemini Neon (XHigh)", "MODEL_PLACEHOLDER_M535"),
        "gemini-4-carbon-low": ("Gemini Carbon (Low)", "MODEL_PLACEHOLDER_M438"),
        "gemini-4-carbon-medium": ("Gemini Carbon (Medium)", "MODEL_PLACEHOLDER_M437"),
        "gemini-4-carbon-high": ("Gemini Carbon (High)", "MODEL_PLACEHOLDER_M427"),
        "gemini-helium-low": ("Gemini Helium (Low)", "MODEL_PLACEHOLDER_M558"),
        "gemini-helium-medium": ("Gemini Helium (Medium)", "MODEL_PLACEHOLDER_M557"),
        "gemini-helium-high": ("Gemini Helium (High)", "MODEL_PLACEHOLDER_M556"),
        "gemini-helium-xhigh": ("Gemini Helium (XHigh)", "MODEL_PLACEHOLDER_M559"),
        "gemini-4-hydrogen-low": ("Gemini Hydrogen (Low)", "MODEL_PLACEHOLDER_M488"),
        "gemini-4-hydrogen-medium": ("Gemini Hydrogen (Medium)", "MODEL_PLACEHOLDER_M487"),
        "gemini-4-hydrogen-high": ("Gemini Hydrogen (High)", "MODEL_PLACEHOLDER_M486"),
        "gemini-4-hydrogen-xhigh": ("Gemini Hydrogen (XHigh)", "MODEL_PLACEHOLDER_M489"),
        "gemini-4-argon-low": ("Gemini Argon (Low)", "MODEL_PLACEHOLDER_M419"),
        "gemini-4-argon-medium": ("Gemini Argon (Medium)", "MODEL_PLACEHOLDER_M418"),
        "gemini-4-argon-high": ("Gemini Argon (High)", "MODEL_PLACEHOLDER_M417"),
        "gemini-3.8-flash-low": ("Gemini 3.8 Flash (Low)", "MODEL_PLACEHOLDER_M320"),
        "gemini-3.8-flash-medium": ("Gemini 3.8 Flash (Medium)", "MODEL_PLACEHOLDER_M319"),
        "gemini-3.8-flash-high": ("Gemini 3.8 Flash (High)", "MODEL_PLACEHOLDER_M318"),
        "gemini-3.7-flash-low": ("Gemini 3.7 Flash (Low)", "MODEL_PLACEHOLDER_M300"),
        "gemini-3.7-flash-medium": ("Gemini 3.7 Flash (Medium)", "MODEL_PLACEHOLDER_M299"),
        "gemini-3.7-flash-high": ("Gemini 3.7 Flash (High)", "MODEL_PLACEHOLDER_M298"),
        "gemini-3.6-flash-low": ("Gemini 3.6 Flash (Low)", "MODEL_PLACEHOLDER_M73"),
        "gemini-3.6-flash-medium": ("Gemini 3.6 Flash (Medium)", "MODEL_PLACEHOLDER_M72"),
        "gemini-3.6-flash-high": ("Gemini 3.6 Flash (High)", "MODEL_PLACEHOLDER_M71"),
        "gemini-3.1-pro-low": ("Gemini 3.1 Pro (Low)", "MODEL_PLACEHOLDER_M36"),
        "gemini-3.1-pro-low-thinking": ("Gemini 3.1 Pro", "MODEL_PLACEHOLDER_M36"),
        "gemini-3.1-pro-high": ("Gemini 3.1 Pro (High)", "MODEL_PLACEHOLDER_M37"),
        "gemini-3.1-flash-lite": ("Gemini 3.1 Flash Lite", "MODEL_PLACEHOLDER_M50"),
        "claude-opus-5-5-low": ("Claude Opus 5.5 (Low)", "MODEL_PLACEHOLDER_M400"),
        "claude-opus-5-5-medium": ("Claude Opus 5.5 (Medium)", "MODEL_PLACEHOLDER_M401"),
        "claude-opus-5-5-high": ("Claude Opus 5.5 (High)", "MODEL_PLACEHOLDER_M402"),
        "claude-opus-5-5-max": ("Claude Opus 5.5 (Max)", "MODEL_PLACEHOLDER_M406"),
        "claude-sonnet-5-5-low": ("Claude Sonnet 5.5 (Low)", "MODEL_PLACEHOLDER_M403"),
        "claude-sonnet-5-5-medium": ("Claude Sonnet 5.5 (Medium)", "MODEL_PLACEHOLDER_M404"),
        "claude-sonnet-5-5-high": ("Claude Sonnet 5.5 (High)", "MODEL_PLACEHOLDER_M405"),
        "claude-sonnet-5-5-max": ("Claude Sonnet 5.5 (Max)", "MODEL_PLACEHOLDER_M407"),
        "gpt-oss-120b": ("GPT-OSS 120B (Medium)", "MODEL_OPENAI_GPT_OSS_120B_MEDIUM"),
        "gpt-oss-120b-medium": ("GPT-OSS 120B (Medium)", "MODEL_OPENAI_GPT_OSS_120B_MEDIUM"),
    ]

    static func resolveLabel(for modelID: String, labels: [String: String]) -> String? {
        if let label = labels[modelID], !label.isEmpty { return label }
        return fallbackByID[modelID]?.label
    }

    static func resolveAppModelEnum(for modelID: String, label: String?) -> String? {
        if let label, let mapped = appEnumByLabel[label] { return mapped }
        return fallbackByID[modelID]?.appEnum
    }

    static func sync(modelID: String?, labels: [String: String] = [:], clearAppStateWhenNil: Bool,
                     cliSettingsURL: URL? = nil, appStateURL: URL? = nil) throws {
        let cliURL = cliSettingsURL ?? defaultCLISettingsURL
        let stateURL = appStateURL ?? defaultAppStateURL
        if let modelID {
            let label = resolveLabel(for: modelID, labels: labels)
            let appEnum = resolveAppModelEnum(for: modelID, label: label)
            if let label {
                try syncCLISettings(label: label, at: cliURL)
            }
            if let appEnum {
                try syncAppState(modelEnum: appEnum, clearWhenNil: false, at: stateURL)
            }
        } else {
            try syncCLISettings(label: nil, at: cliURL)
            if clearAppStateWhenNil {
                try syncAppState(modelEnum: nil, clearWhenNil: true, at: stateURL)
            }
        }
    }

    static func syncCLISettings(label: String?, at url: URL) throws {
        let fm = FileManager.default
        let exists = fm.fileExists(atPath: url.path)
        if !exists && label == nil { return }

        var dict: [String: Any] = [:]
        if exists {
            let raw = try Data(contentsOf: url)
            if !raw.isEmpty {
                guard let parsed = try JSONSerialization.jsonObject(with: raw) as? [String: Any] else {
                    return
                }
                dict = parsed
            }
        }
        if (dict["model"] as? String) == label {
            return
        }
        if let label {
            dict["model"] = label
        } else {
            dict.removeValue(forKey: "model")
        }
        try fm.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        var encoded = try JSONSerialization.data(
            withJSONObject: dict,
            options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        )
        encoded.append(10)
        try encoded.write(to: url, options: .atomic)
        _ = Darwin.chmod(url.path, 0o600)
    }

    static func syncAppState(modelEnum: String?, clearWhenNil: Bool, at url: URL) throws {
        let fm = FileManager.default
        let exists = fm.fileExists(atPath: url.path)
        let parentExists = fm.fileExists(atPath: url.deletingLastPathComponent().path)
        if !exists && (!parentExists || modelEnum == nil) { return }

        let existing = exists ? (try String(contentsOf: url, encoding: .utf8)) : ""
        let updated = updateAppStateTextproto(existing, modelEnum: modelEnum, clearWhenNil: clearWhenNil)
        guard updated != existing else { return }
        try Data(updated.utf8).write(to: url, options: .atomic)
        _ = Darwin.chmod(url.path, 0o600)
    }

    static func updateAppStateTextproto(_ content: String, modelEnum: String?, clearWhenNil: Bool) -> String {
        if modelEnum == nil && !clearWhenNil { return content }
        var rawLines = content.components(separatedBy: "\n")
        let hadTrailingNewline = content.hasSuffix("\n")
        if hadTrailingNewline { rawLines.removeLast() }

        var output: [String] = []
        var depth = 0
        var replaced = false
        var insertIndex: Int? = nil

        for line in rawLines {
            let isTopLevel = depth == 0 && !line.hasPrefix(" ") && !line.hasPrefix("\t")
            if isTopLevel {
                let trimmed = line.trimmingCharacters(in: .whitespaces)
                if trimmed.hasPrefix("last_selected_agent_model:") {
                    if let modelEnum, !replaced {
                        output.append("last_selected_agent_model:  \(modelEnum)")
                        replaced = true
                    }
                    depth += braceDelta(in: line)
                    continue
                }
                if trimmed.hasPrefix("last_selected_agent_custom_model_label:") {
                    depth += braceDelta(in: line)
                    continue
                }
                if insertIndex == nil, trimmed.hasPrefix("migrations ") || trimmed.hasPrefix("migrations{") {
                    insertIndex = output.count
                }
            }
            output.append(line)
            depth = max(0, depth + braceDelta(in: line))
        }

        if let modelEnum, !replaced {
            let line = "last_selected_agent_model:  \(modelEnum)"
            if let insertIndex {
                output.insert(line, at: insertIndex)
            } else {
                output.append(line)
            }
        }

        if output.isEmpty { return "" }
        return output.joined(separator: "\n") + (hadTrailingNewline || content.isEmpty ? "\n" : "")
    }

    private static func braceDelta(in line: String) -> Int {
        var delta = 0
        var inQuotes = false
        var escaped = false
        for ch in line {
            if escaped {
                escaped = false
                continue
            }
            if ch == "\\" && inQuotes {
                escaped = true
                continue
            }
            if ch == "\"" {
                inQuotes.toggle()
                continue
            }
            if !inQuotes {
                if ch == "{" { delta += 1 }
                else if ch == "}" { delta -= 1 }
            }
        }
        return delta
    }
}

enum AgyModels {
    private static let efforts: Set<String> = ["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"]

    static func split(_ id: String) -> (model: String, effort: String?) {
        guard let separator = id.lastIndex(of: "-") else { return (id, nil) }
        let suffix = String(id[id.index(after: separator)...])
        return efforts.contains(suffix) ? (String(id[..<separator]), suffix) : (id, nil)
    }

    static func modelID(_ model: String, effort: String?) -> String {
        effort.map { "\(model)-\($0)" } ?? model
    }

    static func parseEntries(_ data: Data) -> [AgyModelEntry] {
        let output = String(decoding: data, as: UTF8.self)
            .replacingOccurrences(of: "\u{001B}\\[[0-9;]*[A-Za-z]", with: "", options: .regularExpression)
        var seen = Set<String>()
        return output.split(whereSeparator: \.isNewline).compactMap { rawLine in
            let line = rawLine.trimmingCharacters(in: .whitespaces)
            guard !line.isEmpty else { return nil }
            let id: String
            let label: String
            if let tab = line.firstIndex(of: "\t") {
                id = line[..<tab].trimmingCharacters(in: .whitespaces)
                label = line[line.index(after: tab)...].trimmingCharacters(in: .whitespaces)
            } else {
                let parts = line.split(maxSplits: 1, whereSeparator: \.isWhitespace)
                guard let first = parts.first else { return nil }
                id = String(first)
                label = parts.count > 1 ? parts[1].trimmingCharacters(in: .whitespaces) : ""
            }
            guard AgyRoute.antigravity.accepts(id), seen.insert(id).inserted else { return nil }
            return AgyModelEntry(id: id, label: label)
        }
    }

    static func parse(_ data: Data) -> [String] {
        parseEntries(data).map(\.id)
    }

    static func options(_ entries: [AgyModelEntry]) -> [ModelOption] {
        var order: [String] = []
        var grouped: [String: ModelOption] = [:]
        for entry in entries {
            let (model, effort) = split(entry.id)
            if grouped[model] == nil {
                order.append(model)
                let title = familyTitle(for: model, label: entry.label)
                grouped[model] = ModelOption(id: model, title: title)
            }
            if let effort { grouped[model]?.efforts.append(effort) }
        }
        return order.compactMap { grouped[$0] }
    }

    static func options(_ ids: [String]) -> [ModelOption] {
        options(ids.map { AgyModelEntry(id: $0, label: "") })
    }

    private static func familyTitle(for model: String, label: String) -> String {
        let stripped = label.replacingOccurrences(of: #"\s*\([^()]+\)\s*$"#, with: "", options: .regularExpression)
            .trimmingCharacters(in: .whitespaces)
        if !stripped.isEmpty { return stripped }
        let parts = model.split(separator: "-").map(String.init)
        var words: [String] = []
        var idx = 0
        while idx < parts.count {
            if idx + 1 < parts.count,
               parts[idx].allSatisfy(\.isNumber),
               parts[idx + 1].allSatisfy(\.isNumber) {
                words.append("\(parts[idx]).\(parts[idx + 1])")
                idx += 2
                continue
            }
            let part = parts[idx]
            words.append(["gpt", "oss"].contains(part) ? part.uppercased() : part.capitalized)
            idx += 1
        }
        return words.joined(separator: " ")
    }

    static func read() -> [AgyRoute: ModelCatalog] {
        guard let cli = AntigravityQuota.executableURL else {
            return catalogs(message: "请安装 Antigravity CLI 后刷新模型列表。")
        }
        do {
            let login = try Command(cli, ["login", "--status"], timeout: 5, combineOutput: true).collect()
            if login.status != 0 {
                let text = String(decoding: login.data, as: UTF8.self).lowercased()
                let message = text.contains("not signed in") || text.contains("not logged in")
                    ? "运行 agy login 后刷新模型列表。"
                    : "未能检查 Antigravity CLI 的登录状态。"
                return catalogs(message: message)
            }
            let result = try Command(cli, ["models"], timeout: 20).collect()
            guard result.status == 0 else { throw CommandError.responseMissing }
            return catalogs(entries: parseEntries(result.data))
        } catch {
            return catalogs(message: "未能读取模型列表。")
        }
    }

    private static func catalogs(entries: [AgyModelEntry] = [], message: String? = nil) -> [AgyRoute: ModelCatalog] {
        Dictionary(uniqueKeysWithValues: AgyRoute.allCases.map { route in
            let unavailable = entries.contains { route.accepts($0.id) } ? nil : "当前账号没有可读的模型。"
            return (route, route.catalog(entries: entries, message: message ?? unavailable))
        })
    }
}
