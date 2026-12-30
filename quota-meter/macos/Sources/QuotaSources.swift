import Foundation

enum QuotaWindowKind: Int, Codable, Sendable, Comparable {
    case fiveHour = 0
    case weekly = 1
    case other = 2

    static func < (lhs: QuotaWindowKind, rhs: QuotaWindowKind) -> Bool {
        lhs.rawValue < rhs.rawValue
    }
}

struct QuotaWindow: Identifiable, Sendable {
    let title: String
    var kind: QuotaWindowKind = .other
    var remaining: Double?
    var count: Double? = nil
    var reset: Date? = nil
    var resetText: String? = nil
    var isCached = false
    var sourceUpdatedAt: Date? = nil

    var id: String { title }
    var hasValue: Bool { remaining != nil || count != nil }
    var displayWithSource: String { isCached ? "\(display)（缓存）" : display }

    var display: String {
        if let remaining {
            if remaining > 0 && remaining < 1 { return "<1%" }
            return "\(Int(remaining.rounded(.down)))%"
        }
        if let count {
            return count.formatted(.number.precision(.fractionLength(0...2)))
        }
        return "—"
    }

    static func menuBarSummary(for windows: [QuotaWindow]) -> String {
        let fiveHour = windows.first { $0.kind == .fiveHour && $0.hasValue }
        let weekly = windows.first { $0.kind == .weekly && $0.hasValue }
        switch (fiveHour, weekly) {
        case let (h5?, w?):
            return "5h \(h5.display) w \(w.display)"
        case let (nil, w?):
            return w.display
        case let (h5?, nil):
            return "5h \(h5.display)"
        case (nil, nil):
            return windows.first(where: \.hasValue)?.display ?? "—"
        }
    }
}

enum QuotaGroupKind: Sendable {
    case standard
    case antigravityGemini
    case antigravityCC
}

struct QuotaGroup: Identifiable, Sendable {
    let name: String
    var kind: QuotaGroupKind = .standard
    let windows: [QuotaWindow]

    var id: String { name.isEmpty ? "\(kind)" : name }
    var menuBarSummary: String { QuotaWindow.menuBarSummary(for: windows) }
    var primaryRemaining: Double? {
        windows.first { $0.kind == .fiveHour && $0.remaining != nil }?.remaining
            ?? windows.first { $0.remaining != nil }?.remaining
    }
    var weeklyRemaining: Double? {
        windows.first { $0.kind == .weekly && $0.remaining != nil }?.remaining
    }

    var displayName: String {
        switch kind {
        case .antigravityGemini where !name.isEmpty:
            return "\(name) (A)"
        case .antigravityCC where !name.isEmpty:
            return "\(name) (cc)"
        default:
            return name
        }
    }
}

struct Reading: Sendable {
    var groups: [QuotaGroup] = []
    var message: String? = nil
    var action: QuotaAction? = nil
    var retryAfter: TimeInterval? = nil

    var lowestPercent: QuotaWindow? {
        groups.flatMap(\.windows)
            .filter { $0.remaining != nil }
            .min { ($0.remaining ?? .infinity) < ($1.remaining ?? .infinity) }
    }

    var primaryRemaining: Double? {
        let all = groups.flatMap(\.windows)
        return all.first { $0.kind == .fiveHour && $0.remaining != nil }?.remaining
            ?? all.first { $0.remaining != nil }?.remaining
    }

    var weeklyRemaining: Double? {
        groups.flatMap(\.windows).first { $0.kind == .weekly && $0.remaining != nil }?.remaining
    }

    var menuBarSummary: String {
        QuotaWindow.menuBarSummary(for: groups.flatMap(\.windows))
    }

    var antigravityGeminiGroup: QuotaGroup? {
        groups.first { $0.kind == .antigravityGemini }
            ?? groups.first { $0.kind != .antigravityCC }
    }

    var antigravityCCGroup: QuotaGroup? {
        groups.first { $0.kind == .antigravityCC }
    }

    var antigravityGeminiSummary: String {
        antigravityGeminiGroup?.menuBarSummary ?? "—"
    }

    var antigravityCCSummary: String {
        antigravityCCGroup?.menuBarSummary ?? "—"
    }
}

struct MenuBarEntry: Sendable, Identifiable {
    let code: String
    let title: String
    let summary: String
    let primaryRemaining: Double?
    let weeklyRemaining: Double?

    init(
        code: String,
        title: String,
        summary: String,
        primaryRemaining: Double? = nil,
        weeklyRemaining: Double? = nil
    ) {
        self.code = code
        self.title = title
        self.summary = summary
        self.primaryRemaining = primaryRemaining
        self.weeklyRemaining = weeklyRemaining
    }

    var id: String { code }
    var menuBarText: String { "\(code) \(summary)" }
    var toolTipText: String { "\(title) (\(code)): \(summary)" }

    func formattedPercent(includeSign: Bool = true) -> String {
        guard let value = primaryRemaining else { return "—" }
        if value > 0 && value < 1 { return includeSign ? "<1%" : "<1" }
        let number = "\(Int(value.rounded(.down)))"
        return includeSign ? "\(number)%" : number
    }

    static func entries(from readings: [Provider: Reading], now: Date = .now) -> [MenuBarEntry] {
        let agy = readings[.antigravity]
        let geminiWindows = readings[.gemini]?.groups.flatMap(\.windows).filter { $0.isCurrentGemini(at: now) } ?? []
        let gemini = QuotaGroup(name: "", windows: geminiWindows)
        return [
            MenuBarEntry(
                code: "Cx",
                title: "Codex",
                summary: readings[.codex]?.menuBarSummary ?? "—",
                primaryRemaining: readings[.codex]?.primaryRemaining,
                weeklyRemaining: readings[.codex]?.weeklyRemaining
            ),
            MenuBarEntry(
                code: "A",
                title: "Antigravity",
                summary: agy?.antigravityGeminiSummary ?? "—",
                primaryRemaining: agy?.antigravityGeminiGroup?.primaryRemaining,
                weeklyRemaining: agy?.antigravityGeminiGroup?.weeklyRemaining
            ),
            MenuBarEntry(
                code: "G",
                title: "Gemini",
                summary: gemini.menuBarSummary,
                primaryRemaining: gemini.primaryRemaining,
                weeklyRemaining: gemini.weeklyRemaining
            ),
        ]
    }
}

enum QuotaAction: Sendable {
    case allowAccessibility, openGemini, geminiWebLogin, copyAntigravityLogin, antigravityDocs
}

enum Provider: String, CaseIterable, Sendable {
    case codex = "Codex"
    case antigravity = "Antigravity"
    case gemini = "Gemini"

    var shortName: String {
        switch self {
        case .codex: "Cx"
        case .gemini: "G"
        case .antigravity: "A"
        }
    }

    func read() -> Reading {
        switch self {
        case .codex: CodexQuota.read()
        case .gemini: GeminiQuota.read()
        case .antigravity: AntigravityQuota.read()
        }
    }
}

enum CodexQuota {
    private struct Response: Decodable {
        let rateLimits: Bucket?
        let rateLimitsByLimitId: [String: Bucket]?

        struct Bucket: Decodable {
            let limitId: String?
            let primary: Window?
            let secondary: Window?
        }

        struct Window: Decodable {
            let usedPercent: Double?
            let windowDurationMins: Int?
            let resetsAt: Double?
        }
    }

    static func parse(_ data: Data, now: Date = .now) throws -> Reading {
        let response = try JSONDecoder().decode(Response.self, from: data)
        guard let bucket = response.rateLimitsByLimitId?["codex"] ?? response.rateLimits,
              bucket.limitId == nil || bucket.limitId == "codex"
        else {
            return Reading(message: "当前账号没有可读的 Codex 额度。")
        }
        let reported = [bucket.primary, bucket.secondary].compactMap { $0 }
        let specs: [(Int, String, QuotaWindowKind)] = [
            (300, "5 小时", .fiveHour),
            (10080, "每周", .weekly),
        ]
        let windows = specs.compactMap { duration, title, kind in
            reported.first { $0.windowDurationMins == duration }.flatMap { window -> QuotaWindow? in
                guard let used = window.usedPercent, used.isFinite, used >= 0 else { return nil }
                let reset = window.resetsAt.flatMap { $0 > 0 ? Date(timeIntervalSince1970: $0) : nil }
                guard reset.map({ $0 > now }) ?? true else { return nil }
                return QuotaWindow(title: title, kind: kind, remaining: max(0, 100 - used), reset: reset)
            }
        }
        return windows.isEmpty
            ? Reading(message: "当前没有可读的 5 小时或每周额度。")
            : Reading(groups: [QuotaGroup(name: "", windows: windows)])
    }

    static func read() -> Reading {
        guard let cli = CodexConnection.executableURL else {
            return Reading(message: "找不到 Codex CLI。请安装 ChatGPT 或 Codex CLI。")
        }
        do {
            let connection = try CodexConnection(cli)
            return try parse(connection.request("account/rateLimits/read"))
        } catch {
            return Reading(message: "未能读取 Codex 额度。请确认当前账号已登录，然后重试。")
        }
    }
}

enum AntigravityQuota {
    static var executableURL: URL? {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        return executable(named: "agy", fallbacks: ["\(home)/.gemini/antigravity-cli/bin/agy"])
    }

    private struct Usage: Decodable {
        let status: String?
        let numTurns: Int?
        let command: Report?
        let groups: [Group]?

        struct Report: Decodable {
            let name: String?
            let data: Payload?
        }

        struct Payload: Decodable {
            let groups: [Group]?
        }

        struct Group: Decodable {
            let name: String
            let buckets: [Bucket]
        }

        struct Bucket: Decodable {
            let id: String?
            let name: String?
            let window: String?
            let remainingFraction: Double?
            let remainingAmount: Double?
            let remainingfraction: Double?
            let remainingamount: Double?
            let resetTime: String?
        }
    }

    private static func classifyGroup(name: String, buckets: [Usage.Bucket]) -> QuotaGroupKind {
        let bucketIDs = buckets.compactMap { $0.id?.lowercased() }
        let lowerName = name.lowercased()
        if bucketIDs.contains(where: { $0.hasPrefix("3p-") || $0.hasPrefix("claude") })
            || lowerName.contains("claude")
            || lowerName.contains("gpt")
            || lowerName.contains("third-party")
            || lowerName.contains("third party")
            || lowerName.contains("3p") {
            return .antigravityCC
        }
        if bucketIDs.contains(where: { $0.hasPrefix("gemini-") }) || lowerName.contains("gemini") {
            return .antigravityGemini
        }
        return .standard
    }

    static func parse(_ data: Data, now: Date = .now) throws -> Reading {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let usage = try decoder.decode(Usage.self, from: data)
        guard usage.status.map({ $0.uppercased() == "SUCCESS" }) ?? true,
              usage.numTurns == nil || usage.numTurns == 0,
              usage.command?.name.map({ ["usage", "/usage", "quota", "/quota"].contains($0.lowercased()) }) ?? true
        else { return Reading(message: "Antigravity CLI 未返回有效的额度。") }

        let iso = ISO8601DateFormatter()
        let fractionalISO = ISO8601DateFormatter()
        fractionalISO.formatOptions.insert(.withFractionalSeconds)
        let groups = (usage.command?.data?.groups ?? usage.groups ?? []).compactMap { group -> QuotaGroup? in
            let parsedWindows = group.buckets.compactMap { bucket -> QuotaWindow? in
                let remaining = (bucket.remainingFraction ?? bucket.remainingfraction).flatMap { fraction in
                    (0...1).contains(fraction) ? (fraction * 100_000_000).rounded() / 1_000_000 : nil
                }
                let count = (bucket.remainingAmount ?? bucket.remainingamount).flatMap { amount in
                    amount.isFinite && amount >= 0 ? amount : nil
                }
                guard remaining != nil || count != nil else { return nil }
                let reset = bucket.resetTime.flatMap { iso.date(from: $0) ?? fractionalISO.date(from: $0) }
                    .flatMap { $0.timeIntervalSince1970 > 0 ? $0 : nil }
                guard reset.map({ $0 > now }) ?? true else { return nil }
                let lowerWindow = bucket.window?.lowercased()
                let lowerID = bucket.id?.lowercased() ?? ""
                let (title, kind): (String, QuotaWindowKind) = if lowerWindow == "5h" || lowerID.hasSuffix("-5h") {
                    ("5 小时", .fiveHour)
                } else if lowerWindow == "weekly" || lowerID.hasSuffix("-weekly") {
                    ("每周", .weekly)
                } else {
                    (bucket.name ?? bucket.window ?? "额度", .other)
                }
                return QuotaWindow(title: title, kind: kind, remaining: remaining, count: count, reset: reset)
            }
            let windows = parsedWindows.enumerated().sorted { lhs, rhs in
                lhs.element.kind != rhs.element.kind ? lhs.element.kind < rhs.element.kind : lhs.offset < rhs.offset
            }.map(\.element)
            let kind = classifyGroup(name: group.name, buckets: group.buckets)
            return windows.isEmpty ? nil : QuotaGroup(name: group.name, kind: kind, windows: windows)
        }
        return groups.isEmpty
            ? Reading(message: "当前账号没有可读的 Antigravity 额度。")
            : Reading(groups: groups)
    }

    static func read() -> Reading {
        guard let cli = executableURL else {
            return Reading(message: "请安装 Antigravity CLI。", action: .antigravityDocs)
        }
        do {
            let login = try Command(cli, ["login", "--status"], timeout: 5, combineOutput: true).collect()
            if login.status != 0 {
                let message = String(decoding: login.data, as: UTF8.self).lowercased()
                if message.contains("not signed in") || message.contains("not logged in") {
                    return Reading(message: "请在终端运行 agy login，完成登录后刷新。", action: .copyAntigravityLogin)
                }
                return Reading(message: "未能检查 Antigravity CLI 的登录状态。")
            }
            let report = try Command(cli, ["usage", "--json"], timeout: 15).collect()
            guard report.status == 0 else {
                return Reading(message: "额度查询失败。请检查 agy usage 是否可用。", action: .antigravityDocs)
            }
            return try parse(report.data)
        } catch {
            return Reading(message: "未能读取 Antigravity 额度，请稍后刷新。")
        }
    }
}
