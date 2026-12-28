import Foundation

struct GeminiQuotaCache {
    let url: URL

    static var local: GeminiQuotaCache {
        GeminiQuotaCache(url: AutoOrchestration.preferencesDirectory.appendingPathComponent("gemini-quota-cache.json"))
    }
    private static let lock = NSLock()

    private struct Entry: Codable {
        let kind: QuotaWindowKind
        let title: String
        let remaining: Double
        let reset: Date?
        let resetText: String?
        let capturedAt: Date
        let sourceUpdatedAt: Date?

        var window: QuotaWindow {
            QuotaWindow(title: title, kind: kind, remaining: remaining, reset: reset, resetText: resetText,
                        sourceUpdatedAt: sourceUpdatedAt)
        }

        func isUsable(at now: Date) -> Bool {
            (0...100).contains(remaining) && capturedAt <= now && !window.geminiCacheExpired(at: now, legacyCapture: capturedAt)
        }
    }

    func merge(_ reading: Reading, now: Date = .now) -> Reading {
        Self.lock.lock()
        defer { Self.lock.unlock() }

        let stored = (try? Data(contentsOf: url)).flatMap { try? JSONDecoder().decode([Entry].self, from: $0) } ?? []
        let reported = reading.groups.flatMap(\.windows)
        let usable = stored.filter { $0.isUsable(at: now) }
        let incoming = reported.compactMap { window -> Entry? in
            guard let remaining = window.remaining, let updatedAt = window.sourceUpdatedAt, updatedAt <= now else { return nil }
            let entry = Entry(kind: window.kind, title: window.title, remaining: remaining,
                              reset: window.reset, resetText: window.resetText, capturedAt: now, sourceUpdatedAt: updatedAt)
            return entry.isUsable(at: now) ? entry : nil
        }
        let accepted = incoming.filter { candidate in
            let candidateTime = candidate.sourceUpdatedAt ?? candidate.capturedAt
            return candidate.window.isCurrentGemini(at: now) || !usable.contains { saved in
                saved.kind == candidate.kind && saved.sourceUpdatedAt.map { $0 > candidateTime } == true
            }
        }
        let cached = usable.filter { saved in !accepted.contains { saved.kind == $0.kind } }
        let entries = (accepted + cached).sorted { $0.kind < $1.kind }
        if !accepted.isEmpty || usable.count != stored.count {
            try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(),
                                                     withIntermediateDirectories: true)
            if let data = try? JSONEncoder().encode(entries) { try? data.write(to: url, options: .atomic) }
        }
        var result = reading
        let windows = entries.map { entry in
            var window = entry.window
            window.isCached = !window.isCurrentGemini(at: now) || cached.contains { $0.kind == entry.kind }
            return window
        }
        result.groups = windows.isEmpty ? [] : [QuotaGroup(name: "", windows: windows)]
        if !reported.isEmpty && !windows.contains(where: { !$0.isCached }) {
            result.message = reported.contains { $0.sourceUpdatedAt != nil }
                ? "Gemini 尚未提供新的用量读数。"
                : "Gemini 页面未显示可识别的更新时间。"
            result.action = .openGemini
        } else if windows.contains(where: \.isCached) {
            result.action = reading.action ?? .openGemini
        }
        return result
    }
}
