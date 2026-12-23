import Darwin
import Foundation

enum CommandError: Error {
    case timeout, io, outputTooLarge, responseMissing
}

/// Runs a local CLI with a deadline, bounded stdout and private stderr.
final class Command {
    private let process = Process()
    private let output = Pipe()
    private let input: Pipe?
    private let deadline: TimeInterval
    private var buffer = Data()
    private var bytesRead = 0

    init(_ executable: URL, _ arguments: [String], timeout: TimeInterval, interactive: Bool = false,
         combineOutput: Bool = false) throws {
        deadline = ProcessInfo.processInfo.systemUptime + timeout
        let pipe = interactive ? Pipe() : nil
        input = pipe
        process.executableURL = executable
        process.arguments = arguments
        process.currentDirectoryURL = FileManager.default.homeDirectoryForCurrentUser
        process.standardInput = pipe as Any? ?? FileHandle.nullDevice
        process.standardOutput = output
        process.standardError = combineOutput ? output : FileHandle.nullDevice
        if let pipe {
            _ = fcntl(pipe.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
        }
        try process.run()
    }

    deinit {
        if process.isRunning {
            Darwin.kill(process.processIdentifier, SIGKILL)
            process.waitUntilExit()
        }
    }

    func send(_ message: [String: Any]) throws {
        guard let input else { throw CommandError.io }
        var data = try JSONSerialization.data(withJSONObject: message)
        data.append(10)
        try input.fileHandleForWriting.write(contentsOf: data)
    }

    func response(id: Int) throws -> Data {
        while true {
            if let newline = buffer.firstIndex(of: 10) {
                let line = buffer.prefix(upTo: newline)
                buffer.removeSubrange(...newline)
                let message = (try? JSONSerialization.jsonObject(with: line)) as? [String: Any]
                guard message?["id"] as? Int == id else { continue }
                guard let result = message?["result"] else { throw CommandError.responseMissing }
                return try JSONSerialization.data(withJSONObject: result, options: .fragmentsAllowed)
            }
            guard let chunk = try readChunk() else { throw CommandError.responseMissing }
            buffer.append(chunk)
        }
    }

    func collect() throws -> (status: Int32, data: Data) {
        while let chunk = try readChunk() { buffer.append(chunk) }
        while process.isRunning {
            guard deadline > ProcessInfo.processInfo.systemUptime else { throw CommandError.timeout }
            Thread.sleep(forTimeInterval: 0.02)
        }
        return (process.terminationStatus, buffer)
    }

    private func readChunk() throws -> Data? {
        let descriptor = output.fileHandleForReading.fileDescriptor
        var events = pollfd(fd: descriptor, events: Int16(POLLIN), revents: 0)
        var bytes = [UInt8](repeating: 0, count: 8192)
        while true {
            let timeLeft = deadline - ProcessInfo.processInfo.systemUptime
            guard timeLeft > 0 else { throw CommandError.timeout }
            let ready = Darwin.poll(&events, 1, Int32((timeLeft * 1000).rounded(.up)))
            if ready == 0 { throw CommandError.timeout }
            if ready < 0 {
                if errno == EINTR { continue }
                throw CommandError.io
            }
            let count = Darwin.read(descriptor, &bytes, bytes.count)
            if count == 0 { return nil }
            if count < 0 {
                if errno == EINTR { continue }
                throw CommandError.io
            }
            bytesRead += count
            guard bytesRead <= 1_048_576 else { throw CommandError.outputTooLarge }
            return Data(bytes.prefix(count))
        }
    }
}

func executable(named name: String, fallbacks: [String] = []) -> URL? {
    let home = FileManager.default.homeDirectoryForCurrentUser.path
    let environment = ProcessInfo.processInfo.environment
    let path = (environment["PATH"] ?? "").split(separator: ":")
    let directories = path.map(String.init) + ["\(home)/.local/bin", "/opt/homebrew/bin", "/usr/local/bin"]
    return (directories.filter { $0.hasPrefix("/") }.map { "\($0)/\(name)" } + fallbacks)
        .first(where: FileManager.default.isExecutableFile(atPath:))
        .map { URL(fileURLWithPath: $0) }
}
