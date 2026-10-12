// Kylin unified local-file logger (Swift / iOS-macOS native OCR core).
//
// Implements the cross-language contract from skills/logger-architect:
// L0 local rotating JSON file (default, mandatory), envelope fields,
// 32-hex trace_id, PII-safe device_id, sink-level redaction.
//
// Preferred SDK: SwiftLog (backup: CocoaLumberjack). This minimal
// implementation writes JSON lines to ~/.kylin/logs via OSLog-backed file
// writer so it has no third-party dependency and can be embedded by the Dart
// plugin podspec.

import Foundation
#if canImport(OSLog)
import OSLog
#endif
#if canImport(CryptoKit)
import CryptoKit
#endif

public enum KylinLogLevel: String {
    case trace = "TRACE"
    case debug = "DEBUG"
    case info = "INFO"
    case warn = "WARN"
    case error = "ERROR"
    case fatal = "FATAL"
}

public final class KylinLogger {
    public static let shared = KylinLogger()

    private let service: String
    private let fileURL: URL
    private let deviceID: String
    private let queue = DispatchQueue(label: "kylin.logger")
    private var traceID: String = "no-trace"

    #if canImport(OSLog)
    private let oslog: OSLog
    #endif

    private init(service: String = "kylin-ocr-engine") {
        self.service = service
        #if canImport(UIKit)
        let baseDir = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first
            ?? FileManager.default.temporaryDirectory
        #else
        let baseDir = FileManager.default.homeDirectoryForCurrentUser
        #endif
        let logsDir = baseDir.appendingPathComponent(".kylin/logs")
        try? FileManager.default.createDirectory(at: logsDir, withIntermediateDirectories: true)
        let date = KylinLogger.today()
        self.fileURL = logsDir.appendingPathComponent("\(service)-\(date).log")
        self.deviceID = KylinLogger.loadDeviceID(dir: logsDir)
        #if canImport(OSLog)
        self.oslog = OSLog(subsystem: "com.kylin.ocr", category: service)
        #endif
    }

    // MARK: - Public API

    public func setTraceID(_ tid: String) { queue.async { self.traceID = tid } }

    public func log(_ level: KylinLogLevel, _ component: String, _ message: String,
                    _ fields: [String: String] = [:]) {
        queue.async {
            let record: [String: Any] = [
                "timestamp": ISO8601DateFormatter().string(from: Date()),
                "level": level.rawValue,
                "service": self.service,
                "trace_id": self.traceID,
                "span_id": NSNull(),
                "device_id": self.deviceID,
                "logger": component,
                "message": message,
                "fields": KylinLogger.redact(fields),
            ]
            guard let data = try? JSONSerialization.data(withJSONObject: record),
                  let line = String(data: data, encoding: .utf8) else { return }
            self.append(line)
            #if canImport(OSLog)
            os_log("%{public}@", log: self.oslog, type: .default, line)
            #endif
        }
    }

    public func trace(_ c: String, _ m: String, _ f: [String: String] = [:]) { log(.trace, c, m, f) }
    public func debug(_ c: String, _ m: String, _ f: [String: String] = [:]) { log(.debug, c, m, f) }
    public func info(_ c: String, _ m: String, _ f: [String: String] = [:]) { log(.info, c, m, f) }
    public func warn(_ c: String, _ m: String, _ f: [String: String] = [:]) { log(.warn, c, m, f) }
    public func error(_ c: String, _ m: String, _ f: [String: String] = [:]) { log(.error, c, m, f) }
    public func fatal(_ c: String, _ m: String, _ f: [String: String] = [:]) { log(.fatal, c, m, f) }

    // MARK: - Helpers

    private func append(_ line: String) {
        // simple size-based rotation (keep up to 20).
        // NOTE: fileURL already ends in ".log" (e.g. service-YYYY-MM-DD.log).
        // We append the numeric suffix AFTER the existing extension via plain
        // string concatenation, NOT appendingPathExtension, which would
        // collide the main file (.log.1) with the oldest rotated file (.log.1).
        let base = fileURL.path
        if let size = try? FileManager.default.attributesOfItem(atPath: base)[.size] as? Int,
           size > 10 * 1024 * 1024 {
            for i in (1...19).reversed() {
                let old = URL(fileURLWithPath: base + ".\(i)")
                let dest = URL(fileURLWithPath: base + ".\(i + 1)")
                if FileManager.default.fileExists(atPath: old.path) {
                    try? FileManager.default.moveItem(at: old, to: dest)
                }
            }
            if FileManager.default.fileExists(atPath: base) {
                try? FileManager.default.moveItem(at: fileURL, to: URL(fileURLWithPath: base + ".1"))
            }
        }
        if let handle = try? FileHandle(forWritingTo: fileURL) {
            handle.seekToEndOfFile()
            handle.write((line + "\n").data(using: .utf8)!)
            try? handle.close()
        } else {
            try? (line + "\n").write(to: fileURL, atomically: true, encoding: .utf8)
        }
    }

    private static let redactKeys: Set<String> = [
        "password", "token", "authorization", "secret", "cookie",
        "ssn", "id_card", "phone", "email", "api_key",
    ]

    private static func redact(_ fields: [String: String]) -> [String: String] {
        var out: [String: String] = [:]
        for (k, v) in fields {
            out[k] = redactKeys.contains(k.lowercased()) ? "***" : v
        }
        return out
    }

    static func today() -> String {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd"
        return f.string(from: Date())
    }

    static func loadDeviceID(dir: URL) -> String {
        let file = dir.appendingPathComponent(".device_id")
        if let s = try? String(contentsOf: file, encoding: .utf8), !s.isEmpty {
            return s.trimmingCharacters(in: .whitespacesAndNewlines)
        }
        let hostname = ProcessInfo.processInfo.hostName
        let digest = SHA256.hash(data: Data(hostname.utf8)).map { String(format: "%02x", $0) }.joined()
        let id = String(digest.prefix(16))
        try? id.write(to: file, atomically: true, encoding: .utf8)
        return id
    }

    public static func newTraceID() -> String {
        (0..<16).map { _ in String(format: "%02x", UInt8.random(in: 0...255)) }.joined()
    }
}
