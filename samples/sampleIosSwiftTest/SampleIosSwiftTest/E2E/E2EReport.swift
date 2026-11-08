import Foundation

// MARK: - JSON

/// Minimal ordered JSON value. Key order follows insertion so the report reads
/// like the Python sample's output; the harness only parses, so ordering is
/// cosmetic but keeps diffs stable.
enum JSONValue: Sendable {
    case string(String)
    case int(Int)
    case double(Double)
    case bool(Bool)
    case array([JSONValue])
    case object([(String, JSONValue)])

    var intValue: Int? {
        if case .int(let value) = self { return value }
        return nil
    }

    var doubleValue: Double? {
        switch self {
        case .double(let value): return value
        case .int(let value): return Double(value)
        default: return nil
        }
    }

    var stringValue: String? {
        if case .string(let value) = self { return value }
        return nil
    }

    var boolValue: Bool? {
        if case .bool(let value) = self { return value }
        return nil
    }

    var arrayValue: [JSONValue]? {
        if case .array(let value) = self { return value }
        return nil
    }

    var objectValue: [String: JSONValue]? {
        guard case .object(let pairs) = self else { return nil }
        return Dictionary(uniqueKeysWithValues: pairs)
    }

    subscript(key: String) -> JSONValue? {
        objectValue?[key]
    }

    func serialized(depth: Int = 0) -> String {
        let pad = String(repeating: "  ", count: depth)
        let childPad = String(repeating: "  ", count: depth + 1)
        switch self {
        case .string(let value):
            return JSONValue.quote(value)
        case .int(let value):
            return String(value)
        case .double(let value):
            return JSONValue.decimal(value)
        case .bool(let value):
            return value ? "true" : "false"
        case .array(let items):
            guard !items.isEmpty else { return "[]" }
            let body = items
                .map { childPad + $0.serialized(depth: depth + 1) }
                .joined(separator: ",\n")
            return "[\n" + body + "\n" + pad + "]"
        case .object(let pairs):
            guard !pairs.isEmpty else { return "{}" }
            let body = pairs
                .map { childPad + JSONValue.quote($0.0) + ": "
                    + $0.1.serialized(depth: depth + 1) }
                .joined(separator: ",\n")
            return "{\n" + body + "\n" + pad + "}"
        }
    }

    private static func quote(_ raw: String) -> String {
        var out = "\""
        for scalar in raw.unicodeScalars {
            switch scalar.value {
            case 0x22: out += "\\\""
            case 0x5C: out += "\\\\"
            case 0x08: out += "\\b"
            case 0x0C: out += "\\f"
            case 0x0A: out += "\\n"
            case 0x0D: out += "\\r"
            case 0x09: out += "\\t"
            default:
                if scalar.value < 0x20 {
                    out += String(format: "\\u%04x", scalar.value)
                } else {
                    out.append(String(scalar))
                }
            }
        }
        out += "\""
        return out
    }

    private static func decimal(_ value: Double) -> String {
        String(format: "%.4f", locale: Locale(identifier: "en_US_POSIX"), value)
    }
}

// MARK: - Streaming SHA-256

/// Incremental SHA-256 so a staged core archive can be hashed without loading
/// it whole (it is produced by build.py and may never reach the device).
struct SHA256Streaming {
    private static let constants: [UInt32] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
        0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
        0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
        0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
        0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
        0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
        0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
        0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
        0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
    ]

    private var state: [UInt32] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
    ]
    private var pending: [UInt8] = []
    private var totalBytes: UInt64 = 0

    mutating func update(_ data: Data) {
        totalBytes &+= UInt64(data.count)
        pending.append(contentsOf: data)
        var offset = 0
        var block = [UInt8](repeating: 0, count: 64)
        while pending.count - offset >= 64 {
            for index in 0..<64 {
                block[index] = pending[offset + index]
            }
            compress(block)
            offset += 64
        }
        if offset > 0 {
            pending.removeFirst(offset)
        }
    }

    mutating func finalizeHex() -> String {
        let bitLength = totalBytes &* 8
        var padding: [UInt8] = [0x80]
        while (pending.count + padding.count) % 64 != 56 {
            padding.append(0)
        }
        for shift in stride(from: 56, through: 0, by: -8) {
            padding.append(UInt8(truncatingIfNeeded: bitLength >> UInt64(shift)))
        }
        pending.append(contentsOf: padding)
        var block = [UInt8](repeating: 0, count: 64)
        var offset = 0
        while offset + 64 <= pending.count {
            for index in 0..<64 {
                block[index] = pending[offset + index]
            }
            compress(block)
            offset += 64
        }
        pending.removeAll()
        return state.map { String(format: "%08x", $0) }.joined()
    }

    private mutating func compress(_ block: [UInt8]) {
        var schedule = [UInt32](repeating: 0, count: 64)
        for index in 0..<16 {
            let base = index * 4
            schedule[index] = (UInt32(block[base]) << 24)
                | (UInt32(block[base + 1]) << 16)
                | (UInt32(block[base + 2]) << 8)
                | UInt32(block[base + 3])
        }
        for index in 16..<64 {
            let previous15 = schedule[index - 15]
            let previous2 = schedule[index - 2]
            let s0 = SHA256Streaming.rotateRight(previous15, 7)
                ^ SHA256Streaming.rotateRight(previous15, 18) ^ (previous15 >> 3)
            let s1 = SHA256Streaming.rotateRight(previous2, 17)
                ^ SHA256Streaming.rotateRight(previous2, 19) ^ (previous2 >> 10)
            schedule[index] = schedule[index - 16] &+ s0 &+ schedule[index - 7] &+ s1
        }
        var a = state[0], b = state[1], c = state[2], d = state[3]
        var e = state[4], f = state[5], g = state[6], h = state[7]
        for index in 0..<64 {
            let s1 = SHA256Streaming.rotateRight(e, 6)
                ^ SHA256Streaming.rotateRight(e, 11) ^ SHA256Streaming.rotateRight(e, 25)
            let choose = (e & f) ^ ((~e) & g)
            let temp1 = h &+ s1 &+ choose &+ SHA256Streaming.constants[index]
                &+ schedule[index]
            let s0 = SHA256Streaming.rotateRight(a, 2)
                ^ SHA256Streaming.rotateRight(a, 13) ^ SHA256Streaming.rotateRight(a, 22)
            let majority = (a & b) ^ (a & c) ^ (b & c)
            let temp2 = s0 &+ majority
            h = g
            g = f
            f = e
            e = d &+ temp1
            d = c
            c = b
            b = a
            a = temp1 &+ temp2
        }
        state[0] = state[0] &+ a
        state[1] = state[1] &+ b
        state[2] = state[2] &+ c
        state[3] = state[3] &+ d
        state[4] = state[4] &+ e
        state[5] = state[5] &+ f
        state[6] = state[6] &+ g
        state[7] = state[7] &+ h
    }

    private static func rotateRight(_ value: UInt32, _ bits: UInt32) -> UInt32 {
        (value >> bits) | (value << (32 - bits))
    }
}

// MARK: - Core artifact

enum CoreArtifact {
    /// iOS links the core statically; the archive is the published core file.
    static let name = "libkylin_ocr.a"

    static func sha256Hex() -> String {
        guard let path = locatePath() else { return "" }
        guard let handle = FileHandle(forReadingAtPath: path) else { return "" }
        defer { try? handle.close() }
        var hasher = SHA256Streaming()
        do {
            while let chunk = try handle.read(upToCount: 1 << 16), !chunk.isEmpty {
                hasher.update(chunk)
            }
        } catch {
            return ""
        }
        return hasher.finalizeHex()
    }

    private static func locatePath() -> String? {
        let environment = ProcessInfo.processInfo.environment
        let fileManager = FileManager.default
        if let raw = environment["KYLIN_E2E_CORE_ARCHIVE"], !raw.isEmpty,
           fileManager.fileExists(atPath: raw) {
            return raw
        }
        if let raw = environment["KYLIN_CORE_DIR"], !raw.isEmpty {
            let candidate = URL(fileURLWithPath: raw)
                .appendingPathComponent("lib")
                .appendingPathComponent(name)
                .path
            if fileManager.fileExists(atPath: candidate) {
                return candidate
            }
        }
        return nil
    }
}

// MARK: - Report

struct E2EReport: Sendable {
    static let schema = "kylinocr-e2e/v1"
    static let language = "swift"
    static let sample = "sampleIosSwiftTest"
    /// The harness pins a mobile surface to an exact lang/platform pair; a
    /// simulator capture must not masquerade as the device surface (C16 na).
    #if targetEnvironment(simulator)
    static let platform = "ios-arm64-sim"
    #else
    static let platform = "ios-arm64"
    #endif

    let coreName: String
    let coreSHA256: String
    let cases: [E2ECaseResult]

    init(cases: [E2ECaseResult]) {
        self.coreName = CoreArtifact.name
        self.coreSHA256 = CoreArtifact.sha256Hex()
        self.cases = cases
    }

    init(coreName: String, coreSHA256: String, cases: [E2ECaseResult]) {
        self.coreName = coreName
        self.coreSHA256 = coreSHA256
        self.cases = cases
    }

    var passedCount: Int {
        cases.filter { $0.status == .pass }.count
    }

    var failedCount: Int {
        cases.count - passedCount
    }

    /// The report a run that could not start writes: C01 fails with the loader
    /// error and no other case is reported, so nothing is faked.
    static func failureReport(error: Error) -> E2EReport {
        failureReport(message: error.localizedDescription)
    }

    static func failureReport(message: String) -> E2EReport {
        let detail = JSONValue.object([
            ("libraries", .int(0)),
            ("symbols", .int(0)),
            ("failures", .array([.string(message)])),
        ])
        let caseResult = E2ECaseResult(id: "C01", name: E2ECase.name(for: "C01"),
                                       status: .fail, detail: detail, error: message)
        return E2EReport(coreName: CoreArtifact.name, coreSHA256: "", cases: [caseResult])
    }

    func jsonText() -> String {
        let caseValues: [JSONValue] = cases.map { caseResult in
            .object([
                ("id", .string(caseResult.id)),
                ("name", .string(caseResult.name)),
                ("status", .string(caseResult.status.rawValue)),
                ("detail", caseResult.detail),
                ("error", .string(caseResult.error)),
            ])
        }
        let root = JSONValue.object([
            ("schema", .string(E2EReport.schema)),
            ("lang", .string(E2EReport.language)),
            ("sample", .string(E2EReport.sample)),
            ("artifact", .object([
                ("core", .string(coreName)),
                ("sha256", .string(coreSHA256)),
            ])),
            ("platform", .string(E2EReport.platform)),
            ("cases", .array(caseValues)),
            ("summary", .object([
                ("total", .int(cases.count)),
                ("passed", .int(passedCount)),
                ("failed", .int(failedCount)),
                ("skipped", .int(0)),
            ])),
        ])
        return root.serialized() + "\n"
    }

    func write(to url: URL) throws {
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(),
                                                withIntermediateDirectories: true)
        try Data(jsonText().utf8).write(to: url)
    }

    /// `Documents/kylinocr-e2e/swift.json`, as required by the mobile contract.
    @discardableResult
    func writeToDocuments() throws -> URL {
        let documents = try FileManager.default.url(for: .documentDirectory,
                                                    in: .userDomainMask,
                                                    appropriateFor: nil, create: true)
        let url = documents
            .appendingPathComponent("kylinocr-e2e", isDirectory: true)
            .appendingPathComponent("swift.json")
        try write(to: url)
        return url
    }
}
