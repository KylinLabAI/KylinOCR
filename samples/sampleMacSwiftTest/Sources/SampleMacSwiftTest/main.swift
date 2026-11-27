// sampleMacSwiftTest — the Swift wrapper-driven E2E runner (Phase 1).
//
// Mirrors sampleLinuxCppTest's case semantics through the public `KylinOCR`
// Swift wrapper (P1.1 det/rec/last-error surface). It is the RUNNER, not the
// oracle: it reports measured values and test/e2e/run_e2e.py compares them
// with golden.json.
//
// Exit codes: 0 all cases pass, 3 at least one case failed (JSON still written),
// 2 usage/load/infrastructure failure.
#if canImport(Darwin)
import Darwin
#elseif canImport(Glibc)
import Glibc
#endif
import Foundation
import Dispatch

// The wrapper-under-test (SwiftPM path dependency, package "swift").
import KylinOCR

let schemaName = "kylinocr-e2e/v1"
let sampleName = "sampleMacSwiftTest"

let detModelRelative = "det/ch_PP-OCRv4_det_infer.onnx"
let recModelRelative = "rec/ch_PP-OCRv4_rec_infer.onnx"
let dictModelRelative = "rec/ppocr_keys_v1.txt"
let clsModelRelative = "cls/ch_ppocr_mobile_v2.0_cls.onnx"

// ---------------------------------------------------------------- diagnostics

func log(_ message: String) {
    FileHandle.standardError.write(Data((message + "\n").utf8))
}

func die(_ message: String) -> Never {
    log("sampleMacSwiftTest: \(message)")
    exit(2)
}

func usage() {
    log("usage: sampleMacSwiftTest --fixtures DIR --models DIR --lib-dir DIR "
        + "--out FILE [--threads N] [--case ID]")
}

// ---------------------------------------------------------------- path/util

func joinPath(_ base: String, _ name: String) -> String {
    if base.isEmpty { return name }
    if base.hasSuffix("/") { return base + name }
    return base + "/" + name
}

func coreLibraryName() -> String {
    #if os(macOS)
    return "libkylin_ocr.dylib"
    #elseif os(Linux)
    return "libkylin_ocr.so"
    #else
    return "kylin_ocr.dll"
    #endif
}

func moduleFileName(_ module: String) -> String {
    #if os(macOS)
    return "lib\(module).dylib"
    #elseif os(Linux)
    return "lib\(module).so"
    #else
    return "\(module).dll"
    #endif
}

func platformName() -> String {
    #if os(macOS)
    #if arch(arm64)
    return "darwin-arm64"
    #else
    return "darwin-x64"
    #endif
    #elseif os(Linux)
    return "linux-x64"
    #else
    return "windows-x64"
    #endif
}

func caseSelected(_ selection: String, _ id: String) -> Bool {
    if selection.isEmpty { return true }
    for token in selection.split(separator: ",") {
        if token.trimmingCharacters(in: .whitespaces) == id { return true }
    }
    return false
}

// ---------------------------------------------------------------- JSON

func jsonEscape(_ raw: String) -> String {
    var out = ""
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
    return out
}

func jstr(_ raw: String) -> String { "\"" + jsonEscape(raw) + "\"" }

func num(_ value: Double) -> String { String(format: "%.4f", value) }

func jbool(_ value: Bool) -> String { value ? "true" : "false" }

// ---------------------------------------------------------------- SHA-256

func rotr(_ value: UInt32, _ bits: UInt32) -> UInt32 {
    return (value >> bits) | (value << (32 - bits))
}

func sha256Hex(_ input: [UInt8]) -> String {
    let k: [UInt32] = [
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
    var h: [UInt32] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
    ]
    var message = input
    let bitLength = UInt64(input.count) * 8
    message.append(0x80)
    while message.count % 64 != 56 {
        message.append(0)
    }
    var shift = 56
    while shift >= 0 {
        message.append(UInt8(truncatingIfNeeded: bitLength >> UInt64(shift)))
        shift -= 8
    }
    for offset in stride(from: 0, to: message.count, by: 64) {
        var w = [UInt32](repeating: 0, count: 64)
        for i in 0..<16 {
            let j = offset + i * 4
            w[i] = (UInt32(message[j]) << 24)
                | (UInt32(message[j + 1]) << 16)
                | (UInt32(message[j + 2]) << 8)
                | UInt32(message[j + 3])
        }
        for i in 16..<64 {
            let s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3)
            let s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10)
            w[i] = w[i - 16] &+ s0 &+ w[i - 7] &+ s1
        }
        var a = h[0], b = h[1], c = h[2], d = h[3]
        var e = h[4], f = h[5], g = h[6], hh = h[7]
        for i in 0..<64 {
            let s1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)
            let choose = (e & f) ^ ((~e) & g)
            let temp1 = hh &+ s1 &+ choose &+ k[i] &+ w[i]
            let s0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)
            let majority = (a & b) ^ (a & c) ^ (b & c)
            let temp2 = s0 &+ majority
            hh = g
            g = f
            f = e
            e = d &+ temp1
            d = c
            c = b
            b = a
            a = temp1 &+ temp2
        }
        h[0] = h[0] &+ a
        h[1] = h[1] &+ b
        h[2] = h[2] &+ c
        h[3] = h[3] &+ d
        h[4] = h[4] &+ e
        h[5] = h[5] &+ f
        h[6] = h[6] &+ g
        h[7] = h[7] &+ hh
    }
    return h.map { String(format: "%08x", $0) }.joined()
}

func readFileBytes(_ path: String) -> [UInt8]? {
    guard let data = try? Data(contentsOf: URL(fileURLWithPath: path)) else {
        return nil
    }
    return [UInt8](data)
}

func sha256File(_ path: String) -> String {
    guard let bytes = readFileBytes(path) else { return "" }
    return sha256Hex(bytes)
}

// ---------------------------------------------------------------- text metrics

let ignorablePunctuation: [UInt32] = [
    0xFF0C, 0x3002, 0xFF1A, 0xFF1B, 0x3001, 0xFF08, 0xFF09, 0x28, 0x29,
    0x00B7, 0x2022, 0x25AA, 0x2E, 0x22, 0x27, 0x60, 0x2026, 0xFF0D, 0x2D,
    0x2014,
]

func isIgnorable(_ cp: UInt32) -> Bool {
    if cp == 0x20 || cp == 0x09 || cp == 0x0A || cp == 0x0D { return true }
    return ignorablePunctuation.contains(cp)
}

func normalize(_ text: String) -> [UInt32] {
    var out: [UInt32] = []
    for scalar in text.unicodeScalars where !isIgnorable(scalar.value) {
        out.append(scalar.value)
    }
    return out
}

func charSetRecall(_ expected: [UInt32], _ actual: [UInt32]) -> Double {
    if expected.isEmpty { return 1.0 }
    var expectedCounts: [UInt32: Int] = [:]
    var actualCounts: [UInt32: Int] = [:]
    for cp in expected { expectedCounts[cp, default: 0] += 1 }
    for cp in actual { actualCounts[cp, default: 0] += 1 }
    var matched = 0
    for (cp, count) in expectedCounts {
        if let other = actualCounts[cp] {
            matched += min(count, other)
        }
    }
    return Double(matched) / Double(expected.count)
}

func levenshtein(_ expected: [UInt32], _ actual: [UInt32]) -> Int {
    let n = expected.count
    let m = actual.count
    if n == 0 { return m }
    if m == 0 { return n }
    var previous = Array(0...m)
    var current = [Int](repeating: 0, count: m + 1)
    for i in 1...n {
        current[0] = i
        for j in 1...m {
            let substitution = previous[j - 1]
                + (expected[i - 1] == actual[j - 1] ? 0 : 1)
            let insertion = current[j - 1] + 1
            let deletion = previous[j] + 1
            current[j] = min(substitution, min(insertion, deletion))
        }
        swap(&previous, &current)
    }
    return previous[m]
}

// ---------------------------------------------------------------- fixtures

struct Fixture {
    let width: Int
    let height: Int
    let rgb: [UInt8]
}

func loadFixture(_ path: String) throws -> Fixture {
    guard let data = try? Data(contentsOf: URL(fileURLWithPath: path)) else {
        throw NSError(domain: "sample", code: 1,
                      userInfo: [NSLocalizedDescriptionKey: "cannot read \(path)"])
    }
    let bytes = [UInt8](data)
    guard bytes.count >= 8 else {
        throw NSError(domain: "sample", code: 1,
                      userInfo: [NSLocalizedDescriptionKey: "malformed fixture header: \(path)"])
    }
    func int32LE(_ offset: Int) -> Int32 {
        let value = UInt32(bytes[offset])
            | (UInt32(bytes[offset + 1]) << 8)
            | (UInt32(bytes[offset + 2]) << 16)
            | (UInt32(bytes[offset + 3]) << 24)
        return Int32(bitPattern: value)
    }
    let width = Int(int32LE(0))
    let height = Int(int32LE(4))
    guard width > 0, height > 0 else {
        throw NSError(domain: "sample", code: 1,
                      userInfo: [NSLocalizedDescriptionKey: "malformed fixture header: \(path)"])
    }
    let expected = width * height * 3
    guard bytes.count >= 8 + expected else {
        throw NSError(domain: "sample", code: 1,
                      userInfo: [NSLocalizedDescriptionKey: "truncated fixture: \(path)"])
    }
    return Fixture(width: width, height: height, rgb: Array(bytes[8..<(8 + expected)]))
}

func readTextFile(_ path: String) -> String? {
    return try? String(contentsOfFile: path, encoding: .utf8)
}

// ---------------------------------------------------------------- runner types

struct CaseResult {
    let id: String
    let name: String
    var pass = false
    var detail = "{}"
    var error = ""
}

struct Aggregate {
    var blocks = 0
    var text = ""
    var accuracy = 0.0
    var sequential = 0.0
    var recall = 0.0
    var avgConfidence = 0.0
    var hasLabel = false
}

final class Context {
    let fixtureDir: String
    let modelsDir: String
    let libDir: String
    let onlyCase: String
    let threads: Int
    var fixtures: [String: Fixture] = [:]

    init(fixtureDir: String, modelsDir: String, libDir: String,
         onlyCase: String, threads: Int) {
        self.fixtureDir = fixtureDir
        self.modelsDir = modelsDir
        self.libDir = libDir
        self.onlyCase = onlyCase
        self.threads = threads
    }

    func modelPath(_ relative: String) -> String {
        return joinPath(modelsDir, relative)
    }
}

func aggregateJson(_ aggregate: Aggregate) -> String {
    return "{\"blocks\":\(aggregate.blocks),"
        + "\"hasLabel\":\(jbool(aggregate.hasLabel)),"
        + "\"accuracy\":\(num(aggregate.accuracy)),"
        + "\"sequential\":\(num(aggregate.sequential)),"
        + "\"recall\":\(num(aggregate.recall)),"
        + "\"avgConfidence\":\(num(aggregate.avgConfidence)),"
        + "\"text\":\(jstr(aggregate.text))}"
}

func runOcr(_ ocr: KylinOcr, detModel: String, recModel: String, dictPath: String,
            fixture: Fixture, maxResults: Int, labelPath: String?) -> Aggregate {
    var aggregate = Aggregate()
    do {
        let results = try ocr.recognize(detModel: detModel, recModel: recModel,
                                        dictPath: dictPath, rgb: fixture.rgb,
                                        width: fixture.width, height: fixture.height,
                                        maxResults: maxResults)
        aggregate.blocks = results.count
        aggregate.text = results.map { $0.text }.joined(separator: "\n")
        let sum = results.reduce(Float(0)) { $0 + $1.confidence }
        aggregate.avgConfidence = results.isEmpty
            ? 0.0 : Double(sum) / Double(results.count)
        var actual: [UInt32] = []
        for item in results {
            actual.append(contentsOf: normalize(item.text))
        }
        if let labelPath = labelPath, let label = readTextFile(labelPath) {
            aggregate.hasLabel = true
            let expected = normalize(label)
            aggregate.recall = charSetRecall(expected, actual)
            let maxLen = max(expected.count, actual.count)
            aggregate.sequential = maxLen > 0
                ? 1.0 - Double(levenshtein(expected, actual)) / Double(maxLen)
                : 1.0
            aggregate.accuracy = max(aggregate.sequential, aggregate.recall)
        } else {
            aggregate.accuracy = 1.0
            aggregate.sequential = 1.0
            aggregate.recall = 1.0
        }
    } catch {
        aggregate.blocks = -1
    }
    return aggregate
}

// ---------------------------------------------------------------- cases

func caseC01(_ ctx: Context) -> CaseResult {
    var result = CaseResult(id: "C01", name: "load")
    let modules: [(String, [String])] = [
        ("kylin_cls", [
            "kylin_cls_create", "kylin_cls_classify",
            "kylin_cls_destroy", "kylin_cls_last_error_message",
        ]),
        ("kylin_det", [
            "kylin_det_create", "kylin_det_detect",
            "kylin_det_destroy", "kylin_det_last_error_message",
        ]),
        ("kylin_rec", [
            "kylin_rec_create", "kylin_rec_recognize",
            "kylin_rec_destroy", "kylin_rec_last_error_message",
        ]),
        ("kylin_ocr", [
            "kylin_ocr_create", "kylin_ocr_recognize",
            "kylin_ocr_destroy", "kylin_ocr_last_error_message",
            "kylin_image_rotate180",
        ]),
    ]
    var libraries = 0
    var symbols = 0
    var failures: [String] = []
    for (module, names) in modules {
        let path = joinPath(ctx.libDir, moduleFileName(module))
        guard let handle = dlopen(path, RTLD_NOW) else {
            failures.append("cannot load \(path)")
            continue
        }
        libraries += 1
        for name in names {
            if dlsym(handle, name) != nil {
                symbols += 1
            } else {
                failures.append("missing symbol \(name) in \(module)")
            }
        }
    }
    result.detail = "{\"libraries\":\(libraries),\"symbols\":\(symbols),"
        + "\"failures\":[\(failures.map(jstr).joined(separator: ","))]}"
    result.pass = failures.isEmpty && libraries == 4
    if !result.pass {
        result.error = failures.isEmpty
            ? "only \(libraries) libraries loaded" : failures[0]
    }
    return result
}

func caseCls(_ ctx: Context, _ ocr: KylinOcr, _ inverted: Bool) -> CaseResult {
    var result = CaseResult(id: inverted ? "C03" : "C02",
                            name: inverted ? "cls inverted" : "cls upright")
    guard let engine = ocr.makeClsEngine(modelPath: ctx.modelPath(clsModelRelative)) else {
        result.error = "kylin_cls_create failed: \(ocr.clsLastErrorMessage ?? "")"
        return result
    }
    defer { ocr.destroyClsEngine(engine) }
    let fixture = ctx.fixtures[inverted ? "page_cw180" : "page"]!
    let orientation = ocr.classifyDirection(engine: engine, rgb: fixture.rgb,
                                            width: fixture.width, height: fixture.height)
    let expected = inverted ? 1 : 0
    let reported = orientation ?? -1
    result.detail = "{\"orientation\":\(reported),\"expected\":\(expected)}"
    result.pass = reported == expected
    if !result.pass {
        result.error = "cls reported \(reported), expected \(expected)"
    }
    return result
}

func caseC04(_ ctx: Context, _ ocr: KylinOcr) -> CaseResult {
    var result = CaseResult(id: "C04", name: "det")
    guard let engine = ocr.makeDetEngine(modelPath: ctx.modelPath(detModelRelative)) else {
        result.error = "kylin_det_create failed: \(ocr.detLastErrorMessage ?? "")"
        return result
    }
    defer { ocr.destroyDetEngine(engine) }
    let fixture = ctx.fixtures["det"]!
    let maxBoxes = 256
    guard let boxes = ocr.detect(engine: engine, rgb: fixture.rgb,
                                 width: fixture.width, height: fixture.height,
                                 maxBoxes: maxBoxes) else {
        result.error = "kylin_det_detect failed: \(ocr.detLastErrorMessage ?? "")"
        return result
    }
    let count = boxes.count
    var minScore: Float = 1.0
    var inBounds = true
    for box in boxes {
        minScore = min(minScore, box.score)
        for corner in 0..<4 {
            if box.x[corner] < 0 || box.x[corner] > Float(fixture.width)
                || box.y[corner] < 0 || box.y[corner] > Float(fixture.height) {
                inBounds = false
            }
        }
    }
    result.detail = "{\"count\":\(count),\"minScore\":\(num(Double(minScore))),"
        + "\"inBounds\":\(jbool(inBounds))}"
    result.pass = count >= 1 && inBounds && minScore >= 0.5
    if !result.pass {
        result.error = "det: count=\(count) minScore=\(num(Double(minScore))), "
            + "inBounds=\(jbool(inBounds))"
    }
    return result
}

func caseC05(_ ctx: Context, _ ocr: KylinOcr) -> CaseResult {
    var result = CaseResult(id: "C05", name: "rec")
    guard let engine = ocr.makeRecEngine(modelPath: ctx.modelPath(recModelRelative),
                                         dictPath: ctx.modelPath(dictModelRelative)) else {
        result.error = "kylin_rec_create failed: \(ocr.recLastErrorMessage ?? "")"
        return result
    }
    defer { ocr.destroyRecEngine(engine) }
    let fixture = ctx.fixtures["line"]!
    guard let value = ocr.recognizeLine(engine: engine, rgb: fixture.rgb,
                                        width: fixture.width, height: fixture.height,
                                        outTextSize: 1024) else {
        result.error = "kylin_rec_recognize failed: \(ocr.recLastErrorMessage ?? "")"
        return result
    }
    result.detail = "{\"text\":\(jstr(value.text)),"
        + "\"confidence\":\(num(Double(value.confidence))),"
        + "\"textLength\":\(value.text.utf8.count)}"
    result.pass = !value.text.isEmpty && value.confidence >= 0.5
    if !result.pass {
        result.error = "rec: empty text or low confidence \(num(Double(value.confidence)))"
    }
    return result
}

func caseC06(_ ctx: Context, _ ocr: KylinOcr) -> CaseResult {
    var result = CaseResult(id: "C06", name: "ocr")
    let inputs = ["det", "page", "mri"]
    var buffer = "{\"fixtures\":["
    var ok = true
    var firstError = ""
    for (index, name) in inputs.enumerated() {
        let aggregate = runOcr(ocr, detModel: ctx.modelPath(detModelRelative),
                               recModel: ctx.modelPath(recModelRelative),
                               dictPath: ctx.modelPath(dictModelRelative),
                               fixture: ctx.fixtures[name]!,
                               maxResults: 256,
                               labelPath: joinPath(ctx.fixtureDir, "\(name).txt"))
        if index > 0 { buffer += "," }
        buffer += "{\"name\":\(jstr(name)),\"result\":\(aggregateJson(aggregate))}"
        if aggregate.blocks < 1 || aggregate.blocks > 256
            || aggregate.recall < 0.85 || aggregate.sequential < 0.85 {
            ok = false
            if firstError.isEmpty {
                firstError = "\(name): blocks=\(aggregate.blocks) "
                    + "recall=\(num(aggregate.recall)) "
                    + "sequential=\(num(aggregate.sequential))"
            }
        }
    }
    buffer += "]}"
    result.detail = buffer
    result.pass = ok
    if !ok { result.error = firstError }
    return result
}

func caseC07(_ ctx: Context, _ ocr: KylinOcr) -> CaseResult {
    var result = CaseResult(id: "C07", name: "rotate180")
    let source = ctx.fixtures["upright"]!
    let bytes = source.rgb.count
    let rotated = ocr.rotate180(rgb: source.rgb, width: source.width,
                               height: source.height)
    var matches = true
    if rotated.count != bytes { matches = false }
    if matches {
        for y in 0..<source.height {
            for x in 0..<source.width {
                let destination = ((source.height - 1 - y) * source.width
                    + (source.width - 1 - x)) * 3
                let origin = (y * source.width + x) * 3
                if rotated[destination] != source.rgb[origin]
                    || rotated[destination + 1] != source.rgb[origin + 1]
                    || rotated[destination + 2] != source.rgb[origin + 2] {
                    matches = false
                    break
                }
            }
            if !matches { break }
        }
    }
    let doubleRotated = ocr.rotate180(rgb: rotated, width: source.width,
                                     height: source.height)
    var roundTrip = doubleRotated.count == bytes
    if roundTrip {
        for index in 0..<bytes where doubleRotated[index] != source.rgb[index] {
            roundTrip = false
            break
        }
    }
    result.detail = "{\"bytes\":\(bytes),"
        + "\"matchesReference\":\(jbool(matches)),"
        + "\"roundTrip\":\(jbool(roundTrip))}"
    result.pass = matches && roundTrip
    if !result.pass {
        result.error = "rotation does not match the reference transform"
    }
    return result
}

func caseC08(_ ctx: Context, _ ocr: KylinOcr) -> CaseResult {
    var result = CaseResult(id: "C08", name: "error path")
    let badDet = ctx.modelPath("does/not/exist_det.onnx")
    let badRec = ctx.modelPath("does/not/exist_rec.onnx")
    let badDict = ctx.modelPath("does/not/exist_dict.txt")

    var ocrRefused = false
    do {
        _ = try ocr.recognize(detModel: badDet, recModel: badRec, dictPath: badDict,
                              rgb: [], width: 0, height: 0, maxResults: 1)
    } catch {
        ocrRefused = true
    }
    let ocrError = ocr.lastErrorMessage ?? ""
    ocrRefused = ocrRefused && !ocrError.isEmpty

    let det = ocr.makeDetEngine(modelPath: badDet)
    let detError = ocr.detLastErrorMessage ?? ""
    let detRefused = det == nil && !detError.isEmpty
    if let det = det { ocr.destroyDetEngine(det) }

    result.detail = "{\"ocrRefused\":\(jbool(ocrRefused)),"
        + "\"detRefused\":\(jbool(detRefused)),"
        + "\"ocrError\":\(jstr(ocrError))}"
    result.pass = ocrRefused && detRefused
    if !result.pass {
        result.error = "invalid model paths did not fail with a message"
    }
    return result
}

typealias WorkerOutcome = (ok: Bool, mismatches: Int, error: String)

final class LockedOutcomes {
    private let lock = NSLock()
    private var items: [WorkerOutcome] = []

    func append(_ outcome: WorkerOutcome) {
        lock.lock()
        items.append(outcome)
        lock.unlock()
    }

    func snapshot() -> [WorkerOutcome] {
        lock.lock()
        defer { lock.unlock() }
        return items
    }
}

func caseC10(_ ctx: Context, _ ocr: KylinOcr) -> CaseResult {
    var result = CaseResult(id: "C10", name: "concurrency")
    let labelPath = joinPath(ctx.fixtureDir, "page.txt")
    let fixture = ctx.fixtures["page"]!
    let reference = runOcr(ocr, detModel: ctx.modelPath(detModelRelative),
                           recModel: ctx.modelPath(recModelRelative),
                           dictPath: ctx.modelPath(dictModelRelative),
                           fixture: fixture, maxResults: 256,
                           labelPath: labelPath)
    let iterations = 10
    let outcomes = LockedOutcomes()
    DispatchQueue.concurrentPerform(iterations: ctx.threads) { _ in
        var mismatches = 0
        var error = ""
        for _ in 0..<iterations {
            let sample = runOcr(ocr, detModel: ctx.modelPath(detModelRelative),
                                recModel: ctx.modelPath(recModelRelative),
                                dictPath: ctx.modelPath(dictModelRelative),
                                fixture: fixture, maxResults: 256,
                                labelPath: labelPath)
            if sample.blocks != reference.blocks
                || sample.text != reference.text
                || abs(sample.accuracy - reference.accuracy) > 1e-3 {
                mismatches += 1
                if error.isEmpty {
                    error = "thread result differs from the single-thread reference"
                }
            }
        }
        outcomes.append((ok: mismatches == 0 && error.isEmpty,
                         mismatches: mismatches, error: error))
    }
    var ok = reference.blocks > 0
    var totalMismatches = 0
    var firstError = ""
    for outcome in outcomes.snapshot() {
        if !outcome.ok {
            ok = false
            if firstError.isEmpty { firstError = outcome.error }
        }
        totalMismatches += outcome.mismatches
    }
    if totalMismatches > 0 {
        ok = false
        if firstError.isEmpty { firstError = "concurrent results diverged" }
    }
    result.detail = "{\"threads\":\(ctx.threads),"
        + "\"iterationsPerThread\":\(iterations),"
        + "\"referenceBlocks\":\(reference.blocks),"
        + "\"mismatches\":\(totalMismatches)}"
    result.pass = ok
    if !ok { result.error = firstError }
    return result
}

func caseC11(_ ctx: Context, _ ocr: KylinOcr) -> CaseResult {
    var result = CaseResult(id: "C11", name: "ABI string")
    var truncationHeld = true
    var truncatedBytes = 0

    if let engine = ocr.makeRecEngine(modelPath: ctx.modelPath(recModelRelative),
                                      dictPath: ctx.modelPath(dictModelRelative)) {
        defer { ocr.destroyRecEngine(engine) }
        let fixture = ctx.fixtures["line"]!
        if let full = ocr.recognizeLine(engine: engine, rgb: fixture.rgb,
                                        width: fixture.width, height: fixture.height,
                                        outTextSize: 1024) {
            if let truncated = ocr.recognizeLine(engine: engine, rgb: fixture.rgb,
                                                 width: fixture.width, height: fixture.height,
                                                 outTextSize: 16) {
                truncatedBytes = truncated.text.utf8.count
                if truncatedBytes < 1 || truncatedBytes >= 16 { truncationHeld = false }
                if !full.text.hasPrefix(truncated.text) { truncationHeld = false }
            } else {
                truncationHeld = false
            }
        } else {
            truncationHeld = false
        }
    } else {
        truncationHeld = false
    }

    var results: [KylinOcrResult] = []
    do {
        results = try ocr.recognize(detModel: ctx.modelPath(detModelRelative),
                                    recModel: ctx.modelPath(recModelRelative),
                                    dictPath: ctx.modelPath(dictModelRelative),
                                    rgb: ctx.fixtures["page"]!.rgb,
                                    width: ctx.fixtures["page"]!.width,
                                    height: ctx.fixtures["page"]!.height,
                                    maxResults: 64)
    } catch {
        result.error = "recognize failed"
        return result
    }
    if results.isEmpty {
        result.error = "recognize returned no blocks"
        return result
    }
    var ok = true
    var maxTextLen = 0
    var multibyteBlocks = 0
    for item in results {
        let length = item.text.utf8.count
        maxTextLen = max(maxTextLen, length)
        if length > 1023 { ok = false }
        var multibyte = false
        for byte in item.text.utf8 where byte >= 0x80 {
            multibyte = true
            break
        }
        if multibyte { multibyteBlocks += 1 }
    }
    if !truncationHeld { ok = false }
    result.detail = "{\"blocks\":\(results.count),\"maxTextLen\":\(maxTextLen),"
        + "\"multibyteBlocks\":\(multibyteBlocks),"
        + "\"truncatedBytes\":\(truncatedBytes),"
        + "\"truncationHeld\":\(jbool(truncationHeld))}"
    result.pass = ok && multibyteBlocks > 0
    if !result.pass {
        result.error = firstErrorOrFallback(truncationHeld, multibyteBlocks)
    }
    return result
}

func firstErrorOrFallback(_ truncationHeld: Bool, _ multibyteBlocks: Int) -> String {
    if !truncationHeld { return "truncation contract violated" }
    if multibyteBlocks == 0 { return "no multi-byte (CJK) text observed" }
    return "ABI string contract violated"
}

func caseC12(_ ctx: Context, _ ocr: KylinOcr) -> CaseResult {
    var result = CaseResult(id: "C12", name: "max bound")
    guard let det = ocr.makeDetEngine(modelPath: ctx.modelPath(detModelRelative)) else {
        result.error = "det creation failed"
        return result
    }
    let fixture = ctx.fixtures["det"]!
    let boxes = ocr.detect(engine: det, rgb: fixture.rgb, width: fixture.width,
                           height: fixture.height, maxBoxes: 1)
    ocr.destroyDetEngine(det)
    guard let detected = boxes else {
        result.error = "det with max_boxes=1 failed"
        return result
    }
    let detCount = detected.count

    var ocrCount = 0
    var firstText = ""
    do {
        let results = try ocr.recognize(detModel: ctx.modelPath(detModelRelative),
                                        recModel: ctx.modelPath(recModelRelative),
                                        dictPath: ctx.modelPath(dictModelRelative),
                                        rgb: fixture.rgb, width: fixture.width,
                                        height: fixture.height, maxResults: 1)
        ocrCount = results.count
        if let first = results.first { firstText = first.text }
    } catch {
        result.error = "ocr with max_results=1 failed"
        return result
    }
    result.detail = "{\"detMax\":1,\"detCount\":\(detCount),"
        + "\"ocrMax\":1,\"ocrCount\":\(ocrCount),"
        + "\"firstText\":\(jstr(firstText))}"
    result.pass = detCount <= 1 && ocrCount <= 1
    if !result.pass { result.error = "a max_* bound was exceeded" }
    return result
}

func caseC17(_ ctx: Context, _ ocr: KylinOcr) -> CaseResult {
    var result = CaseResult(id: "C17", name: "determinism")
    let fixture = ctx.fixtures["page"]!
    let maxBlocks = 256
    let repeats = 5
    var reference: [KylinOcrResult] = []
    do {
        reference = try ocr.recognize(detModel: ctx.modelPath(detModelRelative),
                                      recModel: ctx.modelPath(recModelRelative),
                                      dictPath: ctx.modelPath(dictModelRelative),
                                      rgb: fixture.rgb, width: fixture.width,
                                      height: fixture.height, maxResults: maxBlocks)
    } catch {
        result.error = "reference recognize failed"
        return result
    }
    if reference.isEmpty {
        result.error = "reference recognize produced no blocks"
        return result
    }
    let referenceText = reference.map { $0.text }
    let referenceConfidence = reference.map { $0.confidence }
    let joined = referenceText.joined(separator: "\n")
    var mismatches = 0
    for _ in 0..<repeats {
        var run: [KylinOcrResult] = []
        do {
            run = try ocr.recognize(detModel: ctx.modelPath(detModelRelative),
                                    recModel: ctx.modelPath(recModelRelative),
                                    dictPath: ctx.modelPath(dictModelRelative),
                                    rgb: fixture.rgb, width: fixture.width,
                                    height: fixture.height, maxResults: maxBlocks)
        } catch {
            mismatches += 1
            continue
        }
        if run.count != reference.count {
            mismatches += 1
            continue
        }
        for index in 0..<run.count {
            if run[index].text != referenceText[index]
                || abs(Double(run[index].confidence - referenceConfidence[index]) ) > 1e-3 {
                mismatches += 1
                break
            }
        }
    }
    result.detail = "{\"repeats\":\(repeats),\"blocks\":\(reference.count),"
        + "\"mismatches\":\(mismatches),\"text\":\(jstr(joined))}"
    result.pass = mismatches == 0 && !reference.isEmpty
    if !result.pass { result.error = "repeated runs diverged across blocks" }
    return result
}

func caseC18(_ ctx: Context, _ ocr: KylinOcr) -> CaseResult {
    var result = CaseResult(id: "C18", name: "caller-buffer ownership")
    let fixture = ctx.fixtures["page"]!
    var results: [KylinOcrResult] = []
    var full: [KylinOcrResult] = []
    do {
        results = try ocr.recognize(detModel: ctx.modelPath(detModelRelative),
                                    recModel: ctx.modelPath(recModelRelative),
                                    dictPath: ctx.modelPath(dictModelRelative),
                                    rgb: fixture.rgb, width: fixture.width,
                                    height: fixture.height, maxResults: 3)
        // The cap is only meaningful if the image has more blocks than the cap:
        // without this control, "count <= 3" would pass on an empty result.
        full = try ocr.recognize(detModel: ctx.modelPath(detModelRelative),
                                 recModel: ctx.modelPath(recModelRelative),
                                 dictPath: ctx.modelPath(dictModelRelative),
                                 rgb: fixture.rgb, width: fixture.width,
                                 height: fixture.height, maxResults: 256)
    } catch {
        result.error = "recognize with max_results=3 failed"
        return result
    }
    let count = results.count
    let fullCount = full.count
    let allNonEmpty = results.allSatisfy { !$0.text.isEmpty }
    // The public wrapper returns only [0,count); slots beyond count cannot be
    // inspected here, so the observable part of the contract is that the caller's
    // cap TRUNCATES: 3 is honoured while 256 returns more.
    let capEnforced = fullCount > count && count > 0 && count <= 3
    result.detail = "{\"count\":\(count),\"fullCount\":\(fullCount),"
        + "\"capEnforced\":\(capEnforced)}"
    result.pass = allNonEmpty && capEnforced
    if !result.pass {
        result.error = "max_results=3 did not truncate a larger result set "
            + "(count=\(count), full=\(fullCount))"
    }
    return result
}

// ---------------------------------------------------------------- main

struct Options {
    var fixtures = ""
    var models = ""
    var libDir = ""
    var out = ""
    var onlyCase = ""
    var threads = 4
}

func parseOptions() -> Options {
    var options = Options()
    var iterator = CommandLine.arguments.dropFirst().makeIterator()
    // Swift 6: `?? die(...)` no longer typechecks (Never is not inferred as
    // the Wrapped type), so the missing-value bail lives in this helper.
    func next(_ message: String) -> String {
        guard let value = iterator.next() else { die(message) }
        return value
    }
    while let arg = iterator.next() {
        switch arg {
        case "--fixtures":
            options.fixtures = next("missing value for \(arg)")
        case "--models":
            options.models = next("missing value for \(arg)")
        case "--lib-dir":
            options.libDir = next("missing value for \(arg)")
        case "--out":
            options.out = next("missing value for \(arg)")
        case "--case":
            options.onlyCase = next("missing value for \(arg)")
        case "--threads":
            options.threads = Int(iterator.next() ?? "") ?? 4
        case "--help", "-h":
            usage()
            exit(0)
        default:
            die("unknown argument: \(arg)")
        }
    }
    return options
}

func writeReport(_ path: String, _ text: String) {
    let parent = (path as NSString).deletingLastPathComponent
    if !parent.isEmpty {
        try? FileManager.default.createDirectory(atPath: parent,
                                                 withIntermediateDirectories: true)
    }
    guard let data = text.data(using: .utf8) else {
        die("cannot encode the report as UTF-8")
    }
    do {
        try data.write(to: URL(fileURLWithPath: path))
    } catch {
        die("cannot write \(path): \(error)")
    }
}

let options = parseOptions()
if options.fixtures.isEmpty || options.models.isEmpty
    || options.libDir.isEmpty || options.out.isEmpty {
    usage()
    exit(2)
}
let threads = max(1, options.threads)
let ctx = Context(fixtureDir: options.fixtures, modelsDir: options.models,
                  libDir: options.libDir, onlyCase: options.onlyCase,
                  threads: threads)

for name in ["upright", "det", "page", "line", "mri", "page_cw180"] {
    do {
        ctx.fixtures[name] = try loadFixture(joinPath(ctx.fixtureDir, name + ".rgb"))
    } catch {
        die("\(error.localizedDescription)")
    }
}

let ocr: KylinOcr = {
    do {
        return try KylinOcr(libDir: ctx.libDir)
    } catch {
        die("cannot load the native libraries: \(error)")
    }
}()

var cases: [CaseResult] = []

func add(_ id: String, _ producer: () -> CaseResult) {
    if !caseSelected(ctx.onlyCase, id) { return }
    let result = producer()
    cases.append(result)
    let trimmed = result.name
    let padding = String(repeating: " ", count: max(0, 22 - trimmed.count))
    log("[\(result.id)] \(trimmed)\(padding) "
        + (result.pass ? "pass" : "FAIL"))
    if !result.pass && !result.error.isEmpty {
        log("      \(result.error)")
    }
}

add("C01", { caseC01(ctx) })
add("C02", { caseCls(ctx, ocr, false) })
add("C03", { caseCls(ctx, ocr, true) })
add("C04", { caseC04(ctx, ocr) })
add("C05", { caseC05(ctx, ocr) })
add("C06", { caseC06(ctx, ocr) })
add("C07", { caseC07(ctx, ocr) })
add("C08", { caseC08(ctx, ocr) })
add("C10", { caseC10(ctx, ocr) })
add("C11", { caseC11(ctx, ocr) })
add("C12", { caseC12(ctx, ocr) })
add("C17", { caseC17(ctx, ocr) })
add("C18", { caseC18(ctx, ocr) })

var passed = 0
var failed = 0
for result in cases {
    if result.pass { passed += 1 } else { failed += 1 }
}

let coreName = coreLibraryName()
let coreSha = sha256File(joinPath(ctx.libDir, coreName))

var json = "{\n"
json += "  \"schema\": \(jstr(schemaName)),\n"
json += "  \"lang\": \"swift\",\n"
json += "  \"sample\": \(jstr(sampleName)),\n"
json += "  \"artifact\": {\"core\": \(jstr(coreName)), \"sha256\": \(jstr(coreSha))},\n"
json += "  \"platform\": \(jstr(platformName())),\n"
json += "  \"cases\": [\n"
for (index, result) in cases.enumerated() {
    json += "    {\"id\": \(jstr(result.id)), \"name\": \(jstr(result.name)), "
    json += "\"status\": \(jstr(result.pass ? "pass" : "fail")), "
    json += "\"detail\": \(result.detail), \"error\": \(jstr(result.error))}"
    json += index + 1 == cases.count ? "\n" : ",\n"
}
json += "  ],\n"
json += "  \"summary\": {\"total\": \(cases.count), \"passed\": \(passed), "
json += "\"failed\": \(failed), \"skipped\": 0},\n"
json += "  \"fixtures\": \(jstr(ctx.fixtureDir)),\n"
json += "  \"models\": \(jstr(ctx.modelsDir))\n"
json += "}\n"

writeReport(options.out, json)
log("wrote \(options.out) (\(passed)/\(cases.count) cases pass)")
exit(failed == 0 ? 0 : 3)
