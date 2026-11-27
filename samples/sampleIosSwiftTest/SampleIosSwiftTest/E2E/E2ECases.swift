import Foundation
import Dispatch

// MARK: - Configuration and outcome

struct E2EConfiguration {
    let modelsDirectory: URL
    let fixturesDirectory: URL
    let threads: Int
}

struct E2ERunOutcome: Sendable {
    let cases: [E2ECaseResult]
    let failureMessage: String?
}

// MARK: - C ABI marshalling

/// Every call into the core ABI goes through this namespace. iOS links the core
/// statically, so the functions are resolved by the linker; there is no dlopen.
enum KylinABI {
    struct TextBox {
        let x: [Float]
        let y: [Float]
        let score: Float
    }

    struct OcrBlock {
        let box: [Float]
        let text: String
        let confidence: Float
    }

    // Mirrors of the public structs, kept here so the field offsets are derived
    // from MemoryLayout instead of hard-coded magic numbers.
    private struct TextBoxMirror {
        var x: (Float, Float, Float, Float)
        var y: (Float, Float, Float, Float)
        var score: Float
    }

    private struct OcrResultPrefixMirror {
        var box: (Float, Float, Float, Float, Float, Float, Float, Float)
        var textLen: Int32
    }

    /// KylinOcrResult.text is a fixed 1024-byte UTF-8 field (ABI contract).
    static let textCapacity = 1024
    static let textLenOffset = 8 * MemoryLayout<Float>.size
    static let textOffset = textLenOffset + MemoryLayout<Int32>.size
    static let confidenceOffset = textOffset + textCapacity
    static let resultStride = confidenceOffset + MemoryLayout<Float>.size
    static let textBoxStride = MemoryLayout<TextBoxMirror>.stride

    /// Verifies that the Swift mirror describes the actual C layout.
    static var layoutIsConsistent: Bool {
        MemoryLayout<TextBoxMirror>.size == 36
            && MemoryLayout<OcrResultPrefixMirror>.size == 36
            && MemoryLayout<KylinTextBox>.size == textBoxStride
            && MemoryLayout<KylinOcrResult>.size == resultStride
    }

    // MARK: engine lifecycle

    static func createCls(modelPath: String) -> OpaquePointer? {
        modelPath.withCString { kylin_cls_create($0) }
    }

    static func createDet(modelPath: String) -> OpaquePointer? {
        modelPath.withCString { kylin_det_create($0) }
    }

    static func createRec(modelPath: String, dictPath: String) -> OpaquePointer? {
        modelPath.withCString { modelPointer in
            dictPath.withCString { dictPointer in
                kylin_rec_create(modelPointer, dictPointer)
            }
        }
    }

    static func createOcr(detPath: String, recPath: String, dictPath: String) -> OpaquePointer? {
        detPath.withCString { detPointer in
            recPath.withCString { recPointer in
                dictPath.withCString { dictPointer in
                    kylin_ocr_create(detPointer, recPointer, dictPointer)
                }
            }
        }
    }

    // MARK: calls

    static func classify(handle: OpaquePointer, image: RgbImage) -> Int {
        let value = image.rgb.withUnsafeBytes { buffer -> Int32 in
            kylin_cls_classify(handle,
                               buffer.bindMemory(to: UInt8.self).baseAddress,
                               Int32(image.width), Int32(image.height))
        }
        return Int(value)
    }

    static func detect(handle: OpaquePointer, image: RgbImage, maxBoxes: Int) -> [TextBox]? {
        guard maxBoxes > 0 else { return nil }
        let raw = UnsafeMutableRawPointer.allocate(
            byteCount: textBoxStride * maxBoxes,
            alignment: MemoryLayout<Float>.alignment)
        defer { raw.deallocate() }
        var count: Int32 = 0
        let status = image.rgb.withUnsafeBytes { buffer -> Int32 in
            kylin_det_detect(handle,
                             buffer.bindMemory(to: UInt8.self).baseAddress,
                             Int32(image.width), Int32(image.height),
                             raw.assumingMemoryBound(to: KylinTextBox.self),
                             Int32(maxBoxes), &count)
        }
        guard status == 0, count >= 0, Int(count) <= maxBoxes else { return nil }
        var boxes: [TextBox] = []
        boxes.reserveCapacity(Int(count))
        let cornerStride = MemoryLayout<Float>.size
        let yOffset = 4 * cornerStride
        let scoreOffset = 8 * cornerStride
        for index in 0..<Int(count) {
            let base = raw.advanced(by: index * textBoxStride)
            let x = (0..<4).map { base.load(fromByteOffset: $0 * cornerStride, as: Float.self) }
            let y = (0..<4).map { base.load(fromByteOffset: yOffset + $0 * cornerStride, as: Float.self) }
            let score = base.load(fromByteOffset: scoreOffset, as: Float.self)
            boxes.append(TextBox(x: x, y: y, score: score))
        }
        return boxes
    }

    static func recognize(handle: OpaquePointer, image: RgbImage, maxResults: Int) -> [OcrBlock]? {
        guard maxResults > 0 else { return nil }
        let raw = UnsafeMutableRawPointer.allocate(
            byteCount: resultStride * maxResults,
            alignment: MemoryLayout<Float>.alignment)
        defer { raw.deallocate() }
        var count: Int32 = 0
        let status = image.rgb.withUnsafeBytes { buffer -> Int32 in
            kylin_ocr_recognize(handle,
                                buffer.bindMemory(to: UInt8.self).baseAddress,
                                Int32(image.width), Int32(image.height),
                                raw.assumingMemoryBound(to: KylinOcrResult.self),
                                Int32(maxResults), &count)
        }
        guard status == 0, count >= 0, Int(count) <= maxResults else { return nil }
        var blocks: [OcrBlock] = []
        blocks.reserveCapacity(Int(count))
        for index in 0..<Int(count) {
            let base = UnsafeRawPointer(raw).advanced(by: index * resultStride)
            let box = (0..<8).map {
                base.load(fromByteOffset: $0 * MemoryLayout<Float>.size, as: Float.self)
            }
            let textLen = Int(base.load(fromByteOffset: textLenOffset, as: Int32.self))
            let length = min(max(textLen, 0), textCapacity - 1)
            var text = ""
            if length > 0 {
                let bytes = UnsafeRawBufferPointer(start: base.advanced(by: textOffset),
                                                   count: length)
                text = String(bytes: bytes, encoding: .utf8) ?? ""
            }
            let confidence = base.load(fromByteOffset: confidenceOffset, as: Float.self)
            blocks.append(OcrBlock(box: box, text: text, confidence: confidence))
        }
        return blocks
    }

    static func recognizeLine(handle: OpaquePointer, image: RgbImage,
                              capacity: Int) -> (text: String, confidence: Float)? {
        guard capacity > 0 else { return nil }
        let raw = UnsafeMutableRawPointer.allocate(byteCount: capacity, alignment: 1)
        defer { raw.deallocate() }
        _ = raw.initializeMemory(as: UInt8.self, repeating: 0, count: capacity)
        var confidence: Float = 0
        let status = image.rgb.withUnsafeBytes { buffer -> Int32 in
            kylin_rec_recognize(handle,
                                buffer.bindMemory(to: UInt8.self).baseAddress,
                                Int32(image.width), Int32(image.height),
                                raw.assumingMemoryBound(to: CChar.self),
                                Int32(capacity), &confidence)
        }
        guard status == 0 else { return nil }
        // rec has no length out-parameter, so the documented NUL termination is
        // the only available boundary here.
        let characters = raw.bindMemory(to: CChar.self, capacity: capacity)
        var length = 0
        while length < capacity, characters[length] != 0 {
            length += 1
        }
        let bytes = UnsafeRawBufferPointer(start: raw, count: length)
        return (String(bytes: bytes, encoding: .utf8) ?? "", confidence)
    }

    static func rotate180(_ image: RgbImage) -> [UInt8] {
        var output = [UInt8](repeating: 0, count: image.rgb.count)
        image.rgb.withUnsafeBytes { source in
            output.withUnsafeMutableBytes { destination in
                kylin_image_rotate180(source.bindMemory(to: UInt8.self).baseAddress,
                                      Int32(image.width), Int32(image.height),
                                      destination.bindMemory(to: UInt8.self).baseAddress)
            }
        }
        return output
    }

    // MARK: diagnostics

    static func clsLastError() -> String { message(from: kylin_cls_last_error_message()) }
    static func detLastError() -> String { message(from: kylin_det_last_error_message()) }
    static func recLastError() -> String { message(from: kylin_rec_last_error_message()) }
    static func ocrLastError() -> String { message(from: kylin_ocr_last_error_message()) }

    private static func message(from pointer: UnsafePointer<CChar>?) -> String {
        guard let pointer = pointer else { return "" }
        return String(cString: pointer)
    }
}

// MARK: - Text metrics (same normalisation as the other language runners)

private let ignorablePunctuation: [UInt32] = [
    0xFF0C, 0x3002, 0xFF1A, 0xFF1B, 0x3001, 0xFF08, 0xFF09, 0x28, 0x29,
    0x00B7, 0x2022, 0x25AA, 0x2E, 0x22, 0x27, 0x60, 0x2026, 0xFF0D, 0x2D,
    0x2014,
]

private func isIgnorable(_ scalar: UInt32) -> Bool {
    if scalar == 0x20 || scalar == 0x09 || scalar == 0x0A || scalar == 0x0D {
        return true
    }
    return ignorablePunctuation.contains(scalar)
}

private func normalizedScalars(_ text: String) -> [UInt32] {
    var output: [UInt32] = []
    for scalar in text.unicodeScalars where !isIgnorable(scalar.value) {
        output.append(scalar.value)
    }
    return output
}

private func charSetRecall(_ expected: [UInt32], _ actual: [UInt32]) -> Double {
    guard !expected.isEmpty else { return 1.0 }
    var expectedCounts: [UInt32: Int] = [:]
    var actualCounts: [UInt32: Int] = [:]
    for scalar in expected { expectedCounts[scalar, default: 0] += 1 }
    for scalar in actual { actualCounts[scalar, default: 0] += 1 }
    var matched = 0
    for (scalar, count) in expectedCounts {
        if let other = actualCounts[scalar] {
            matched += min(count, other)
        }
    }
    return Double(matched) / Double(expected.count)
}

private func levenshteinDistance(_ expected: [UInt32], _ actual: [UInt32]) -> Int {
    let rows = expected.count
    let columns = actual.count
    if rows == 0 { return columns }
    if columns == 0 { return rows }
    var previous = Array(0...columns)
    var current = [Int](repeating: 0, count: columns + 1)
    for row in 1...rows {
        current[0] = row
        for column in 1...columns {
            let substitution = previous[column - 1]
                + (expected[row - 1] == actual[column - 1] ? 0 : 1)
            let insertion = current[column - 1] + 1
            let deletion = previous[column] + 1
            current[column] = min(substitution, min(insertion, deletion))
        }
        swap(&previous, &current)
    }
    return previous[columns]
}

private struct Aggregate {
    let blocks: Int
    let text: String
    let avgConfidence: Double
    let recall: Double
    let sequential: Double
    let accuracy: Double
}

private typealias WorkerOutcome = (ok: Bool, mismatches: Int, error: String)

private final class LockedOutcomes {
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

// MARK: - Runner

final class E2ERunner {
    let configuration: E2EConfiguration
    private let fixtures: [String: RgbImage]

    init(configuration: E2EConfiguration) throws {
        self.configuration = configuration
        var loaded: [String: RgbImage] = [:]
        for name in E2ECase.fixtureNames {
            let url = configuration.fixturesDirectory.appendingPathComponent(name + ".rgb")
            guard FileManager.default.fileExists(atPath: url.path) else {
                throw E2EError.fixtureMissing(url.path)
            }
            loaded[name] = try RgbImage.load(from: url)
        }
        self.fixtures = loaded
    }

    static func makeDefault() throws -> E2ERunner {
        let models = try resolveDirectory(key: "KYLIN_E2E_MODELS", bundleName: "models")
        let fixtures = try resolveDirectory(key: "KYLIN_E2E_FIXTURES", bundleName: "fixtures")
        return try E2ERunner(configuration: E2EConfiguration(
            modelsDirectory: models,
            fixturesDirectory: fixtures,
            threads: 4))
    }

    /// Resolves models/fixtures from the process environment first, then from
    /// the app bundle's folder references.
    static func resolveDirectory(key: String, bundleName: String) throws -> URL {
        let fileManager = FileManager.default
        var isDirectory: ObjCBool = false
        if let raw = ProcessInfo.processInfo.environment[key], !raw.isEmpty,
           fileManager.fileExists(atPath: raw, isDirectory: &isDirectory),
           isDirectory.boolValue {
            return URL(fileURLWithPath: raw, isDirectory: true)
        }
        if let resourceRoot = Bundle.main.resourceURL {
            let bundled = resourceRoot.appendingPathComponent(bundleName, isDirectory: true)
            if fileManager.fileExists(atPath: bundled.path, isDirectory: &isDirectory),
               isDirectory.boolValue {
                return bundled
            }
        }
        throw E2EError.directoryUnavailable(key: key, bundleName: bundleName)
    }

    static func runDefault() -> E2ERunOutcome {
        do {
            return E2ERunOutcome(cases: try makeDefault().runAll(), failureMessage: nil)
        } catch {
            return E2ERunOutcome(cases: [], failureMessage: error.localizedDescription)
        }
    }

    func runAll() -> [E2ECaseResult] {
        E2ECase.order.map { run($0) }
    }

    private func run(_ id: String) -> E2ECaseResult {
        switch id {
        case "C01": return runC01()
        case "C02": return runCls(id: "C02", fixture: "page", expected: 0)
        case "C03": return runCls(id: "C03", fixture: "page_cw180", expected: 1)
        case "C04": return runC04()
        case "C05": return runC05()
        case "C06": return runC06()
        case "C07": return runC07()
        case "C08": return runC08()
        case "C10": return runC10()
        case "C11": return runC11()
        case "C12": return runC12()
        case "C17": return runC17()
        case "C18": return runC18()
        default:
            return E2ECaseResult(id: id, name: E2ECase.name(for: id), status: .na,
                                 detail: .object([]), error: "unknown case id")
        }
    }

    // MARK: C01

    private func runC01() -> E2ECaseResult {
        // Each closure references a linked symbol. A missing symbol is a link
        // error, so reaching this code already proves the four archives were
        // linked; the table also gives the report its expected counts.
        let modules: [(String, [(String, () -> Bool)])] = [
            ("kylin_cls", [
                ("kylin_cls_create", { _ = kylin_cls_create; return true }),
                ("kylin_cls_classify", { _ = kylin_cls_classify; return true }),
                ("kylin_cls_destroy", { _ = kylin_cls_destroy; return true }),
                ("kylin_cls_last_error_message", { _ = kylin_cls_last_error_message; return true }),
            ]),
            ("kylin_det", [
                ("kylin_det_create", { _ = kylin_det_create; return true }),
                ("kylin_det_detect", { _ = kylin_det_detect; return true }),
                ("kylin_det_destroy", { _ = kylin_det_destroy; return true }),
                ("kylin_det_last_error_message", { _ = kylin_det_last_error_message; return true }),
            ]),
            ("kylin_rec", [
                ("kylin_rec_create", { _ = kylin_rec_create; return true }),
                ("kylin_rec_recognize", { _ = kylin_rec_recognize; return true }),
                ("kylin_rec_destroy", { _ = kylin_rec_destroy; return true }),
                ("kylin_rec_last_error_message", { _ = kylin_rec_last_error_message; return true }),
            ]),
            ("kylin_ocr", [
                ("kylin_ocr_create", { _ = kylin_ocr_create; return true }),
                ("kylin_ocr_recognize", { _ = kylin_ocr_recognize; return true }),
                ("kylin_ocr_destroy", { _ = kylin_ocr_destroy; return true }),
                ("kylin_ocr_last_error_message", { _ = kylin_ocr_last_error_message; return true }),
                ("kylin_image_rotate180", { _ = kylin_image_rotate180; return true }),
            ]),
        ]
        var libraries = 0
        var symbols = 0
        var failures: [String] = []
        for (module, entries) in modules {
            var moduleComplete = true
            for (name, present) in entries {
                if present() {
                    symbols += 1
                } else {
                    moduleComplete = false
                    failures.append("missing symbol \(name) in \(module)")
                }
            }
            if moduleComplete {
                libraries += 1
            } else {
                failures.append("cannot load \(module)")
            }
        }
        if !KylinABI.layoutIsConsistent {
            failures.append("KylinTextBox/KylinOcrResult layout does not match the Swift mirror")
        }
        let detail = JSONValue.object([
            ("libraries", .int(libraries)),
            ("symbols", .int(symbols)),
            ("failures", .array(failures.map { .string($0) })),
        ])
        let error = failures.first ?? ""
        return result(id: "C01", detail: detail, error: error)
    }

    // MARK: C02 / C03

    private func runCls(id: String, fixture fixtureName: String, expected: Int) -> E2ECaseResult {
        guard let fixture = fixtures[fixtureName] else {
            return failure(id: id, detail: .object([("orientation", .int(-1))]),
                           error: E2EError.fixtureMissing(fixtureName).localizedDescription)
        }
        guard let engine = KylinABI.createCls(modelPath: modelPath("cls/ch_ppocr_mobile_v2.0_cls.onnx")) else {
            return failure(id: id, detail: .object([("orientation", .int(-1))]),
                           error: "kylin_cls_create failed: \(KylinABI.clsLastError())")
        }
        defer { kylin_cls_destroy(engine) }
        let orientation = KylinABI.classify(handle: engine, image: fixture)
        let detail = JSONValue.object([("orientation", .int(orientation))])
        let error = orientation == expected ? "" : "cls reported \(orientation), expected \(expected)"
        return result(id: id, detail: detail, error: error)
    }

    // MARK: C04

    private func runC04() -> E2ECaseResult {
        let id = "C04"
        let fallback = JSONValue.object([
            ("count", .int(-1)),
            ("minScore", .double(1.0)),
            ("inBounds", .bool(true)),
        ])
        guard let fixture = fixtures["det"] else {
            return failure(id: id, detail: fallback,
                           error: E2EError.fixtureMissing("det").localizedDescription)
        }
        guard let engine = KylinABI.createDet(modelPath: modelPath("det/ch_PP-OCRv4_det_infer.onnx")) else {
            return failure(id: id, detail: fallback,
                           error: "kylin_det_create failed: \(KylinABI.detLastError())")
        }
        defer { kylin_det_destroy(engine) }
        guard let boxes = KylinABI.detect(handle: engine, image: fixture, maxBoxes: 256) else {
            return failure(id: id, detail: fallback,
                           error: "kylin_det_detect failed: \(KylinABI.detLastError())")
        }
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
        let detail = JSONValue.object([
            ("count", .int(boxes.count)),
            ("minScore", .double(Double(minScore))),
            ("inBounds", .bool(inBounds)),
        ])
        let ok = boxes.count >= 1 && inBounds && minScore >= 0.5
        let error = ok ? "" : "det: count=\(boxes.count), minScore=\(minScore), inBounds=\(inBounds)"
        return result(id: id, detail: detail, error: error)
    }

    // MARK: C05

    private func runC05() -> E2ECaseResult {
        let id = "C05"
        let fallback = JSONValue.object([("text", .string("")), ("confidence", .double(0.0))])
        guard let fixture = fixtures["line"] else {
            return failure(id: id, detail: fallback,
                           error: E2EError.fixtureMissing("line").localizedDescription)
        }
        guard let engine = KylinABI.createRec(
            modelPath: modelPath("rec/ch_PP-OCRv4_rec_infer.onnx"),
            dictPath: modelPath("rec/ppocr_keys_v1.txt")) else {
            return failure(id: id, detail: fallback,
                           error: "kylin_rec_create failed: \(KylinABI.recLastError())")
        }
        defer { kylin_rec_destroy(engine) }
        guard let value = KylinABI.recognizeLine(handle: engine, image: fixture, capacity: 1024) else {
            return failure(id: id, detail: fallback,
                           error: "kylin_rec_recognize failed: \(KylinABI.recLastError())")
        }
        let detail = JSONValue.object([
            ("text", .string(value.text)),
            ("confidence", .double(Double(value.confidence))),
        ])
        let ok = !value.text.isEmpty && value.confidence >= 0.5
        let error = ok ? "" : "rec: empty text or low confidence \(value.confidence)"
        return result(id: id, detail: detail, error: error)
    }

    // MARK: C06

    private func runC06() -> E2ECaseResult {
        let id = "C06"
        let emptyDetail = JSONValue.object([("fixtures", .array([]))])
        guard let engine = KylinABI.createOcr(
            detPath: modelPath("det/ch_PP-OCRv4_det_infer.onnx"),
            recPath: modelPath("rec/ch_PP-OCRv4_rec_infer.onnx"),
            dictPath: modelPath("rec/ppocr_keys_v1.txt")) else {
            return failure(id: id, detail: emptyDetail,
                           error: "kylin_ocr_create failed: \(KylinABI.ocrLastError())")
        }
        defer { kylin_ocr_destroy(engine) }

        var entries: [JSONValue] = []
        var ok = true
        var firstError = ""
        for name in ["det", "page", "mri"] {
            guard let fixture = fixtures[name] else {
                ok = false
                if firstError.isEmpty {
                    firstError = E2EError.fixtureMissing(name).localizedDescription
                }
                continue
            }
            guard let blocks = KylinABI.recognize(handle: engine, image: fixture, maxResults: 256) else {
                ok = false
                if firstError.isEmpty {
                    firstError = "\(name): kylin_ocr_recognize failed: \(KylinABI.ocrLastError())"
                }
                continue
            }
            let aggregate = self.aggregate(blocks: blocks, label: label(named: name))
            entries.append(.object([
                ("name", .string(name)),
                ("result", .object([
                    ("text", .string(aggregate.text)),
                    ("blocks", .int(aggregate.blocks)),
                    ("avgConfidence", .double(aggregate.avgConfidence)),
                ])),
            ]))
            if aggregate.blocks < 1 || aggregate.blocks > 256
                || aggregate.recall < 0.85 || aggregate.sequential < 0.85 {
                ok = false
                if firstError.isEmpty {
                    firstError = "\(name): blocks=\(aggregate.blocks) "
                        + "recall=\(aggregate.recall) sequential=\(aggregate.sequential)"
                }
            }
        }
        let detail = JSONValue.object([("fixtures", .array(entries))])
        return result(id: id, detail: detail, error: ok ? "" : firstError)
    }

    // MARK: C07

    private func runC07() -> E2ECaseResult {
        let id = "C07"
        guard let source = fixtures["upright"] else {
            return failure(id: id, detail: .object([("bytes", .int(0))]),
                           error: E2EError.fixtureMissing("upright").localizedDescription)
        }
        let bytes = source.rgb.count
        let rotated = KylinABI.rotate180(source)
        var matches = rotated.count == bytes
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
        let roundTripImage = RgbImage(width: source.width, height: source.height, rgb: rotated)
        let roundTrip = KylinABI.rotate180(roundTripImage) == source.rgb
        let ok = matches && roundTrip
        let detail = JSONValue.object([("bytes", .int(bytes))])
        let error = ok ? "" : "rotation does not match the reference transform"
        return result(id: id, detail: detail, error: error)
    }

    // MARK: C08

    private func runC08() -> E2ECaseResult {
        let id = "C08"
        let badDet = modelPath("does/not/exist_det.onnx")
        let badRec = modelPath("does/not/exist_rec.onnx")
        let badDict = modelPath("does/not/exist_dict.txt")

        var ocrRefused = false
        if let engine = KylinABI.createOcr(detPath: badDet, recPath: badRec, dictPath: badDict) {
            kylin_ocr_destroy(engine)
        } else {
            ocrRefused = !KylinABI.ocrLastError().isEmpty
        }

        var detRefused = false
        if let engine = KylinABI.createDet(modelPath: badDet) {
            kylin_det_destroy(engine)
        } else {
            detRefused = !KylinABI.detLastError().isEmpty
        }

        let detail = JSONValue.object([
            ("ocrRefused", .bool(ocrRefused)),
            ("detRefused", .bool(detRefused)),
        ])
        let ok = ocrRefused && detRefused
        let error = ok ? "" : "invalid model paths did not fail with a message"
        return result(id: id, detail: detail, error: error)
    }

    // MARK: C10

    private func runC10() -> E2ECaseResult {
        let id = "C10"
        let fallback = JSONValue.object([("referenceBlocks", .int(0))])
        guard let fixture = fixtures["page"] else {
            return failure(id: id, detail: fallback,
                           error: E2EError.fixtureMissing("page").localizedDescription)
        }
        let labelPath = label(named: "page")
        let detModel = modelPath("det/ch_PP-OCRv4_det_infer.onnx")
        let recModel = modelPath("rec/ch_PP-OCRv4_rec_infer.onnx")
        let dictModel = modelPath("rec/ppocr_keys_v1.txt")

        let reference: Aggregate
        if let engine = KylinABI.createOcr(detPath: detModel, recPath: recModel, dictPath: dictModel) {
            if let blocks = KylinABI.recognize(handle: engine, image: fixture, maxResults: 256) {
                reference = aggregate(blocks: blocks, label: labelPath)
            } else {
                kylin_ocr_destroy(engine)
                return failure(id: id, detail: fallback,
                               error: "reference recognize failed: \(KylinABI.ocrLastError())")
            }
            kylin_ocr_destroy(engine)
        } else {
            return failure(id: id, detail: fallback,
                           error: "reference engine creation failed: \(KylinABI.ocrLastError())")
        }

        let iterations = 10
        let outcomes = LockedOutcomes()
        DispatchQueue.concurrentPerform(iterations: configuration.threads) { _ in
            var mismatches = 0
            var firstError = ""
            guard let engine = KylinABI.createOcr(detPath: detModel, recPath: recModel,
                                                  dictPath: dictModel) else {
                outcomes.append((ok: false, mismatches: iterations,
                                 error: "concurrent engine creation failed: \(KylinABI.ocrLastError())"))
                return
            }
            defer { kylin_ocr_destroy(engine) }
            for _ in 0..<iterations {
                guard let blocks = KylinABI.recognize(handle: engine, image: fixture,
                                                      maxResults: 256) else {
                    mismatches += 1
                    if firstError.isEmpty {
                        firstError = "concurrent recognize failed: \(KylinABI.ocrLastError())"
                    }
                    continue
                }
                let sample = self.aggregate(blocks: blocks, label: labelPath)
                if sample.blocks != reference.blocks || sample.text != reference.text
                    || abs(sample.accuracy - reference.accuracy) > 1e-3 {
                    mismatches += 1
                    if firstError.isEmpty {
                        firstError = "thread result differs from the single-thread reference"
                    }
                }
            }
            outcomes.append((ok: mismatches == 0 && firstError.isEmpty,
                             mismatches: mismatches, error: firstError))
        }

        var totalMismatches = 0
        var firstError = ""
        var ok = reference.blocks > 0
        for outcome in outcomes.snapshot() {
            totalMismatches += outcome.mismatches
            if !outcome.ok {
                ok = false
                if firstError.isEmpty { firstError = outcome.error }
            }
        }
        if totalMismatches > 0 {
            ok = false
            if firstError.isEmpty { firstError = "concurrent results diverged" }
        }
        if !ok && firstError.isEmpty {
            firstError = "reference run returned no blocks"
        }
        let detail = JSONValue.object([("referenceBlocks", .int(reference.blocks))])
        return result(id: id, detail: detail, error: ok ? "" : firstError)
    }

    // MARK: C11

    private func runC11() -> E2ECaseResult {
        let id = "C11"
        let emptyDetail = JSONValue.object([("maxTextLen", .int(0))])
        guard let line = fixtures["line"], let page = fixtures["page"] else {
            return failure(id: id, detail: emptyDetail, error: "line/page fixture missing")
        }
        let recModel = modelPath("rec/ch_PP-OCRv4_rec_infer.onnx")
        let dictModel = modelPath("rec/ppocr_keys_v1.txt")

        var truncationHeld = true
        if let engine = KylinABI.createRec(modelPath: recModel, dictPath: dictModel) {
            defer { kylin_rec_destroy(engine) }
            if let full = KylinABI.recognizeLine(handle: engine, image: line, capacity: 1024),
               let truncated = KylinABI.recognizeLine(handle: engine, image: line, capacity: 16) {
                let truncatedBytes = truncated.text.utf8.count
                if truncatedBytes < 1 || truncatedBytes >= 16 { truncationHeld = false }
                if !full.text.hasPrefix(truncated.text) { truncationHeld = false }
            } else {
                truncationHeld = false
            }
        } else {
            truncationHeld = false
        }

        guard let engine = KylinABI.createOcr(
            detPath: modelPath("det/ch_PP-OCRv4_det_infer.onnx"),
            recPath: recModel,
            dictPath: dictModel) else {
            return failure(id: id, detail: emptyDetail,
                           error: "kylin_ocr_create failed: \(KylinABI.ocrLastError())")
        }
        defer { kylin_ocr_destroy(engine) }
        guard let blocks = KylinABI.recognize(handle: engine, image: page, maxResults: 64),
              !blocks.isEmpty else {
            return failure(id: id, detail: emptyDetail,
                           error: "recognize with max_results=64 failed or returned no blocks")
        }
        var maxTextLen = 0
        var multibyteBlocks = 0
        var lengthWithinContract = true
        for block in blocks {
            let length = block.text.utf8.count
            maxTextLen = max(maxTextLen, length)
            if length > 1023 { lengthWithinContract = false }
            if block.text.utf8.contains(where: { $0 >= 0x80 }) {
                multibyteBlocks += 1
            }
        }
        let detail = JSONValue.object([("maxTextLen", .int(maxTextLen))])
        let ok = lengthWithinContract && truncationHeld && multibyteBlocks > 0
        var error = ""
        if !ok {
            if !truncationHeld {
                error = "truncation contract violated"
            } else if multibyteBlocks == 0 {
                error = "no multi-byte (CJK) text observed"
            } else {
                error = "ABI string contract violated"
            }
        }
        return result(id: id, detail: detail, error: error)
    }

    // MARK: C12

    private func runC12() -> E2ECaseResult {
        let id = "C12"
        let emptyDetail = JSONValue.object([("detCount", .int(-1)), ("firstText", .string(""))])
        guard let fixture = fixtures["det"] else {
            return failure(id: id, detail: emptyDetail,
                           error: E2EError.fixtureMissing("det").localizedDescription)
        }
        let detModel = modelPath("det/ch_PP-OCRv4_det_infer.onnx")
        var detCount = -1
        if let engine = KylinABI.createDet(modelPath: detModel) {
            if let boxes = KylinABI.detect(handle: engine, image: fixture, maxBoxes: 1) {
                detCount = boxes.count
            }
            kylin_det_destroy(engine)
        }
        guard detCount >= 0 else {
            return failure(id: id, detail: emptyDetail, error: "det with max_boxes=1 failed")
        }

        var ocrCount = -1
        var firstText = ""
        if let engine = KylinABI.createOcr(
            detPath: detModel,
            recPath: modelPath("rec/ch_PP-OCRv4_rec_infer.onnx"),
            dictPath: modelPath("rec/ppocr_keys_v1.txt")) {
            if let blocks = KylinABI.recognize(handle: engine, image: fixture, maxResults: 1) {
                ocrCount = blocks.count
                firstText = blocks.first?.text ?? ""
            }
            kylin_ocr_destroy(engine)
        }
        guard ocrCount >= 0 else {
            return failure(id: id, detail: emptyDetail, error: "ocr with max_results=1 failed")
        }

        let detail = JSONValue.object([
            ("detCount", .int(detCount)),
            ("firstText", .string(firstText)),
        ])
        let ok = detCount <= 1 && ocrCount <= 1
        return result(id: id, detail: detail, error: ok ? "" : "a max_* bound was exceeded")
    }

    // MARK: C17

    private func runC17() -> E2ECaseResult {
        let id = "C17"
        let emptyDetail = JSONValue.object([("text", .string(""))])
        guard let fixture = fixtures["page"] else {
            return failure(id: id, detail: emptyDetail,
                           error: E2EError.fixtureMissing("page").localizedDescription)
        }
        let detModel = modelPath("det/ch_PP-OCRv4_det_infer.onnx")
        let recModel = modelPath("rec/ch_PP-OCRv4_rec_infer.onnx")
        let dictModel = modelPath("rec/ppocr_keys_v1.txt")
        guard let engine = KylinABI.createOcr(detPath: detModel, recPath: recModel,
                                              dictPath: dictModel) else {
            return failure(id: id, detail: emptyDetail,
                           error: "kylin_ocr_create failed: \(KylinABI.ocrLastError())")
        }
        defer { kylin_ocr_destroy(engine) }
        guard let reference = KylinABI.recognize(handle: engine, image: fixture, maxResults: 256),
              !reference.isEmpty else {
            return failure(id: id, detail: emptyDetail, error: "reference recognize produced no blocks")
        }
        let referenceText = reference.map { $0.text }
        let referenceConfidence = reference.map { $0.confidence }
        let joined = referenceText.joined(separator: "\n")
        var mismatches = 0
        for _ in 0..<5 {
            guard let sample = KylinABI.recognize(handle: engine, image: fixture,
                                                  maxResults: 256) else {
                mismatches += 1
                continue
            }
            if sample.count != reference.count {
                mismatches += 1
                continue
            }
            for index in 0..<sample.count {
                if sample[index].text != referenceText[index]
                    || abs(Double(sample[index].confidence - referenceConfidence[index])) > 1e-3 {
                    mismatches += 1
                    break
                }
            }
        }
        let detail = JSONValue.object([("text", .string(joined))])
        let ok = mismatches == 0
        return result(id: id, detail: detail,
                      error: ok ? "" : "repeated runs diverged across blocks")
    }

    // MARK: C18

    private func runC18() -> E2ECaseResult {
        let id = "C18"
        let emptyDetail = JSONValue.object([("count", .int(-1))])
        guard let fixture = fixtures["page"] else {
            return failure(id: id, detail: emptyDetail,
                           error: E2EError.fixtureMissing("page").localizedDescription)
        }
        let detModel = modelPath("det/ch_PP-OCRv4_det_infer.onnx")
        let recModel = modelPath("rec/ch_PP-OCRv4_rec_infer.onnx")
        let dictModel = modelPath("rec/ppocr_keys_v1.txt")
        guard let engine = KylinABI.createOcr(detPath: detModel, recPath: recModel,
                                              dictPath: dictModel) else {
            return failure(id: id, detail: emptyDetail,
                           error: "kylin_ocr_create failed: \(KylinABI.ocrLastError())")
        }
        defer { kylin_ocr_destroy(engine) }
        guard let capped = KylinABI.recognize(handle: engine, image: fixture, maxResults: 3) else {
            return failure(id: id, detail: emptyDetail, error: "recognize with max_results=3 failed")
        }
        guard let full = KylinABI.recognize(handle: engine, image: fixture, maxResults: 256) else {
            return failure(id: id, detail: emptyDetail, error: "recognize with max_results=256 failed")
        }
        let count = capped.count
        let fullCount = full.count
        let allNonEmpty = capped.allSatisfy { !$0.text.isEmpty }
        // The caller owns the buffer; the only observable cap behaviour is that
        // 3 is honoured while a larger request returns more blocks.
        let capEnforced = fullCount > count && count > 0 && count <= 3
        let detail = JSONValue.object([("count", .int(count))])
        let ok = allNonEmpty && capEnforced
        let error = ok ? "" : "max_results=3 did not truncate a larger result set "
            + "(count=\(count), full=\(fullCount))"
        return result(id: id, detail: detail, error: error)
    }

    // MARK: helpers

    private func modelPath(_ relative: String) -> String {
        configuration.modelsDirectory.appendingPathComponent(relative).path
    }

    private func label(named name: String) -> String? {
        let url = configuration.fixturesDirectory.appendingPathComponent(name + ".txt")
        guard FileManager.default.fileExists(atPath: url.path) else { return nil }
        return try? String(contentsOf: url, encoding: .utf8)
    }

    private func aggregate(blocks: [KylinABI.OcrBlock], label: String?) -> Aggregate {
        let text = blocks.map { $0.text }.joined(separator: "\n")
        let confidenceSum = blocks.reduce(Float(0)) { $0 + $1.confidence }
        let avgConfidence = blocks.isEmpty ? 0.0 : Double(confidenceSum) / Double(blocks.count)
        var actual: [UInt32] = []
        for block in blocks {
            actual.append(contentsOf: normalizedScalars(block.text))
        }
        guard let label = label else {
            return Aggregate(blocks: blocks.count, text: text, avgConfidence: avgConfidence,
                             recall: 1.0, sequential: 1.0, accuracy: 1.0)
        }
        let expected = normalizedScalars(label)
        let recall = charSetRecall(expected, actual)
        let longest = max(expected.count, actual.count)
        let sequential = longest > 0
            ? 1.0 - Double(levenshteinDistance(expected, actual)) / Double(longest)
            : 1.0
        return Aggregate(blocks: blocks.count, text: text, avgConfidence: avgConfidence,
                         recall: recall, sequential: sequential,
                         accuracy: max(sequential, recall))
    }

    private func result(id: String, detail: JSONValue, error: String) -> E2ECaseResult {
        E2ECaseResult(id: id, name: E2ECase.name(for: id),
                      status: error.isEmpty ? .pass : .fail,
                      detail: detail, error: error)
    }

    private func failure(id: String, detail: JSONValue, error: String) -> E2ECaseResult {
        E2ECaseResult(id: id, name: E2ECase.name(for: id),
                      status: .fail, detail: detail, error: error)
    }
}
