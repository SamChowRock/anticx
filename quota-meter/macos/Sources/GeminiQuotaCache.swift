import Foundation

struct GeminiQuotaCache {
    let url: URL

    static let local = GeminiQuotaCache(url: FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/AI Quota Meter/gemini-quota-cache.json"))
    private static let lock = NSLock()

    private struct Entry: Codable {
        let kind: QuotaWindowKind
        let title: String
        let remaining: Double
        let reset: Date?
        let resetText: String?
        let capturedAt: Date

        var window: QuotaWindow {
            QuotaWindow(title: title, kind: kind, remaining: remaining, reset: reset, resetText: resetText)
        }

        func isUsable(at now: Date) -> Bool {
            // Limit the lifetime when the page omits a recognizable reset.
            let maximumAge: TimeInterval = kind == .weekly ? 7 * 24 * 3600 : 5 * 3600
            return (0...100).contains(remaining) && capturedAt <= now
                && now < capturedAt.addingTimeInterval(maximumAge)
                && reset.map { now < $0 } != false
        }
    }

    func merge(_ reading: Reading, now: Date = .now) -> Reading {
        Self.lock.lock()
        defer { Self.lock.unlock() }

        let stored = (try? Data(contentsOf: url)).flatMap { try? JSONDecoder().decode([Entry].self, from: $0) } ?? []
        let fresh = reading.groups.flatMap(\.windows).compactMap { window -> Entry? in
            guard let remaining = window.remaining else { return nil }
            let entry = Entry(kind: window.kind, title: window.title, remaining: remaining,
                              reset: window.reset, resetText: window.resetText, capturedAt: now)
            return entry.isUsable(at: now) ? entry : nil
        }
        let cached = stored.filter { entry in
            entry.isUsable(at: now) && !fresh.contains { $0.kind == entry.kind }
        }
        let entries = (fresh + cached).sorted { $0.kind < $1.kind }
        if !fresh.isEmpty || cached.count != stored.count {
            // Preserve each window's original timestamp when another window refreshes.
            try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(),
                                                     withIntermediateDirectories: true)
            if let data = try? JSONEncoder().encode(entries) { try? data.write(to: url, options: .atomic) }
        }
        guard !entries.isEmpty else {
            return reading.groups.isEmpty ? reading : Reading(message: "Gemini 页面上的读数已过重置时间，请刷新。",
                                                               action: .openGemini)
        }
        var result = reading
        result.groups = [QuotaGroup(name: "", windows: entries.map(\.window))]
        if !cached.isEmpty {
            let hint = "部分或全部为上次读取的额度。"
            result.message = [reading.message, hint].compactMap { $0 }.joined(separator: " ")
            result.action = reading.action ?? .openGemini
        }
        return result
    }
}
