import Foundation

/// A single OCR result — the Swift-side mirror of the C `KylinOcrResult`.
public struct KylinOcrResult {
    public let box: [Float]        // 8 floats: x0,y0,x1,y1,x2,y2,x3,y3 (clockwise)
    public let text: String        // recognized UTF-8 text
    public let confidence: Float   // 0.0 – 1.0
    public init(box: [Float], text: String, confidence: Float) {
        self.box = box
        self.text = text
        self.confidence = confidence
    }
}

/// Errors surfaced by the thin binding (the native core's own errors are
/// retrievable via `KylinOcr.lastError()`).
public enum KylinOcrError: Error {
    case libraryNotFound(String)
    case symbolNotFound(String)
    case recognizeFailed
}

/// A single detected text box — the Swift-side mirror of the C `KylinTextBox`.
public struct KylinTextBox {
    public let x: [Float]   // 4 corner x coordinates (clockwise from top-left)
    public let y: [Float]   // 4 corner y coordinates
    public let score: Float // detection confidence (0.0 – 1.0)
    public init(x: [Float], y: [Float], score: Float) {
        self.x = x
        self.y = y
        self.score = score
    }
}

/// A single-line recognition result — text + average confidence.
public struct KylinRecResult {
    public let text: String      // recognized UTF-8 text
    public let confidence: Float // 0.0 – 1.0
    public init(text: String, confidence: Float) {
        self.text = text
        self.confidence = confidence
    }
}

/// Thin Swift binding over `libkylin_ocr` + `libkylin_cls` + `libkylin_det`
/// + `libkylin_rec` (C ABI).
///
/// All OCR computation happens in the native core. This wrapper only:
///  - locates & loads the prebuilt libraries (via `dlopen`, search path or an
///    explicit directory the consumer staged),
///  - marshals Swift buffers to/from C pointers, and
///  - maps the core's `last_error_message()` into Swift.
///
/// Layout of the C `KylinOcrResult` (derived from kylin_ocr.h):
///   box[8]    : offset 0   (32 bytes)
///   text_len  : offset 32  (4 bytes, authoritative UTF-8 length)
///   text[1024]: offset 36  (1024 bytes, UTF-8)
///   confidence: offset 1060 (4 bytes)  → structSize = 1064
public final class KylinOcr {

    // MARK: - C function signatures (matching core/local/.../kylin_ocr.h)

    private typealias CCreate = @convention(c) (
        UnsafePointer<CChar>?, UnsafePointer<CChar>?, UnsafePointer<CChar>?
    ) -> OpaquePointer?

    private typealias CRecognize = @convention(c) (
        OpaquePointer?, UnsafePointer<UInt8>?, CInt, CInt,
        UnsafeMutableRawPointer?, CInt, UnsafeMutablePointer<CInt>?
    ) -> CInt

    private typealias CDestroy = @convention(c) (OpaquePointer?) -> Void

    private typealias CLastError = @convention(c) () -> UnsafePointer<CChar>?

    private typealias ClsCreate = @convention(c) (UnsafePointer<CChar>?) -> OpaquePointer?
    private typealias ClsClassify = @convention(c) (
        OpaquePointer?, UnsafePointer<UInt8>?, CInt, CInt
    ) -> CInt
    private typealias ClsDestroy = @convention(c) (OpaquePointer?) -> Void

    private typealias CRotate180 = @convention(c) (
        UnsafePointer<UInt8>?, CInt, CInt, UnsafeMutableRawPointer?
    ) -> Void

    private typealias DetCreate = @convention(c) (UnsafePointer<CChar>?) -> OpaquePointer?
    private typealias DetDetect = @convention(c) (
        OpaquePointer?, UnsafePointer<UInt8>?, CInt, CInt,
        UnsafeMutableRawPointer?, CInt, UnsafeMutablePointer<CInt>?
    ) -> CInt
    private typealias DetDestroy = @convention(c) (OpaquePointer?) -> Void

    private typealias RecCreate = @convention(c) (
        UnsafePointer<CChar>?, UnsafePointer<CChar>?
    ) -> OpaquePointer?
    private typealias RecRecognize = @convention(c) (
        OpaquePointer?, UnsafePointer<UInt8>?, CInt, CInt,
        UnsafeMutableRawPointer?, CInt, UnsafeMutablePointer<Float>?
    ) -> CInt
    private typealias RecDestroy = @convention(c) (OpaquePointer?) -> Void

    // MARK: - C struct layouts (derived from kylin_ocr.h / kylin_det.h)

    private static let floatSize = MemoryLayout<Float>.size
    private static let int32Size = MemoryLayout<Int32>.size

    static let boxBytes = 8 * floatSize
    static let textLenOffset = boxBytes
    static let textOffset = textLenOffset + int32Size
    /// ABI constant: `char text[1024]` in `KylinOcrResult` (kylin_ocr.h).
    static let textCapacity = 1024
    static let confidenceOffset = textOffset + textCapacity
    static let structSize = confidenceOffset + floatSize

    static let textBoxYOffset = 4 * floatSize
    static let textBoxScoreOffset = textBoxYOffset + 4 * floatSize
    static let textBoxSize = textBoxScoreOffset + floatSize

    // MARK: - Loaded symbols

    private let ocrLib: UnsafeMutableRawPointer
    private let clsLib: UnsafeMutableRawPointer?
    private let detLib: UnsafeMutableRawPointer
    private let recLib: UnsafeMutableRawPointer

    private let create: CCreate
    private let recognize: CRecognize
    private let destroy: CDestroy
    private let lastError: CLastError

    private let clsCreate: ClsCreate?
    private let clsClassify: ClsClassify?
    private let clsDestroy: ClsDestroy?
    private let clsLastError: CLastError?

    private let rotate180: CRotate180

    private let detCreate: DetCreate
    private let detDetect: DetDetect
    private let detDestroy: DetDestroy
    private let detLastError: CLastError

    private let recCreate: RecCreate
    private let recRecognize: RecRecognize
    private let recDestroy: RecDestroy
    private let recLastError: CLastError

    /// Loads the native libraries.
    /// - Parameter libDir: optional directory containing `libkylin_ocr`,
    ///   `libkylin_det`, `libkylin_rec` (+ optional `libkylin_cls`). When `nil`,
    ///   the platform loader search path is used.
    public init(libDir: String? = nil) throws {
        guard let handle = KylinOcr.dlopen(name: "libkylin_ocr", dir: libDir) else {
            throw KylinOcrError.libraryNotFound("libkylin_ocr")
        }
        ocrLib = handle
        clsLib = KylinOcr.dlopen(name: "libkylin_cls", dir: libDir)
        // det/rec are required modules: a missing library must fail loudly.
        guard let detHandle = KylinOcr.dlopen(name: "libkylin_det", dir: libDir) else {
            throw KylinOcrError.libraryNotFound("libkylin_det")
        }
        detLib = detHandle
        guard let recHandle = KylinOcr.dlopen(name: "libkylin_rec", dir: libDir) else {
            throw KylinOcrError.libraryNotFound("libkylin_rec")
        }
        recLib = recHandle

        func sym<T>(_ name: String) throws -> T {
            guard let p = dlsym(ocrLib, name) else {
                throw KylinOcrError.symbolNotFound(name)
            }
            return unsafeBitCast(p, to: T.self)
        }
        create = try sym("kylin_ocr_create")
        recognize = try sym("kylin_ocr_recognize")
        destroy = try sym("kylin_ocr_destroy")
        lastError = try sym("kylin_ocr_last_error_message")
        rotate180 = try sym("kylin_image_rotate180")

        if let cls = clsLib {
            func csym<T>(_ name: String) -> T? {
                guard let p = dlsym(cls, name) else { return nil }
                return unsafeBitCast(p, to: T.self)
            }
            clsCreate = csym("kylin_cls_create")
            clsClassify = csym("kylin_cls_classify")
            clsDestroy = csym("kylin_cls_destroy")
            clsLastError = csym("kylin_cls_last_error_message")
        } else {
            clsCreate = nil; clsClassify = nil; clsDestroy = nil; clsLastError = nil
        }

        // det/rec symbols live on their own library handles (never the ocr lib).
        func dsym<T>(_ name: String) throws -> T {
            guard let p = dlsym(detLib, name) else {
                throw KylinOcrError.symbolNotFound(name)
            }
            return unsafeBitCast(p, to: T.self)
        }
        detCreate = try dsym("kylin_det_create")
        detDetect = try dsym("kylin_det_detect")
        detDestroy = try dsym("kylin_det_destroy")
        detLastError = try dsym("kylin_det_last_error_message")

        func rsym<T>(_ name: String) throws -> T {
            guard let p = dlsym(recLib, name) else {
                throw KylinOcrError.symbolNotFound(name)
            }
            return unsafeBitCast(p, to: T.self)
        }
        recCreate = try rsym("kylin_rec_create")
        recRecognize = try rsym("kylin_rec_recognize")
        recDestroy = try rsym("kylin_rec_destroy")
        recLastError = try rsym("kylin_rec_last_error_message")
    }

    deinit {
        if let cls = clsLib { dlclose(cls) }
        dlclose(detLib)
        dlclose(recLib)
        dlclose(ocrLib)
    }

    // MARK: - Public API

    /// Last error message from the native ocr module (thread-local).
    public var lastErrorMessage: String? {
        guard let p = lastError() else { return nil }
        return String(cString: p)
    }

    /// Last error message from the native det module (thread-local).
    public var detLastErrorMessage: String? {
        guard let p = detLastError() else { return nil }
        return String(cString: p)
    }

    /// Last error message from the native rec module (thread-local).
    public var recLastErrorMessage: String? {
        guard let p = recLastError() else { return nil }
        return String(cString: p)
    }

    /// Last error message from the native cls module (nil when cls is unavailable).
    public var clsLastErrorMessage: String? {
        guard let fn = clsLastError, let p = fn() else { return nil }
        return String(cString: p)
    }

    // MARK: - det / rec (kylin_det.h / kylin_rec.h)

    /// Creates a det (text detection) engine from a model path. Returns nil on failure.
    public func makeDetEngine(modelPath: String) -> OpaquePointer? {
        return detCreate((modelPath as NSString).utf8String)
    }

    public func destroyDetEngine(_ engine: OpaquePointer) {
        detDestroy(engine)
    }

    /// Detect text boxes in an RGB HWC uint8 buffer (length == width*height*3).
    /// Returns nil on error.
    public func detect(engine: OpaquePointer, rgb: [UInt8], width: Int, height: Int,
                       maxBoxes: Int) -> [KylinTextBox]? {
        let outPtr = UnsafeMutableRawPointer.allocate(
            byteCount: KylinOcr.textBoxSize * maxBoxes, alignment: 4)
        defer { outPtr.deallocate() }
        var outCount: CInt = 0
        let ret = rgb.withUnsafeBytes { ptr in
            detDetect(engine, ptr.bindMemory(to: UInt8.self), CInt(width), CInt(height),
                      outPtr, CInt(maxBoxes), &outCount)
        }
        if ret != 0 { return nil }

        var boxes: [KylinTextBox] = []
        for i in 0..<Int(outCount) {
            let base = outPtr + i * KylinOcr.textBoxSize
            let xPtr = base.bindMemory(to: Float.self, capacity: 4)
            let yPtr = (base + KylinOcr.textBoxYOffset)
                .bindMemory(to: Float.self, capacity: 4)
            let x = (0..<4).map { xPtr[$0] }
            let y = (0..<4).map { yPtr[$0] }
            let score = (base + KylinOcr.textBoxScoreOffset)
                .bindMemory(to: Float.self, capacity: 1).pointee
            boxes.append(KylinTextBox(x: x, y: y, score: score))
        }
        return boxes
    }

    /// Creates a rec (text recognition) engine. Returns nil on failure.
    public func makeRecEngine(modelPath: String, dictPath: String) -> OpaquePointer? {
        return recCreate((modelPath as NSString).utf8String,
                         (dictPath as NSString).utf8String)
    }

    public func destroyRecEngine(_ engine: OpaquePointer) {
        recDestroy(engine)
    }

    /// Recognize one line of text in an RGB HWC uint8 buffer.
    /// The native buffer is NUL-terminated UTF-8 (rec has no `text_len`).
    /// Returns nil on error.
    public func recognizeLine(engine: OpaquePointer, rgb: [UInt8], width: Int,
                              height: Int, outTextSize: Int) -> KylinRecResult? {
        let textPtr = UnsafeMutableRawPointer.allocate(
            byteCount: outTextSize, alignment: 1)
        defer { textPtr.deallocate() }
        var confidence: Float = 0
        let ret = rgb.withUnsafeBytes { ptr in
            recRecognize(engine, ptr.bindMemory(to: UInt8.self), CInt(width), CInt(height),
                         textPtr, CInt(outTextSize), &confidence)
        }
        if ret != 0 { return nil }

        let chars = textPtr.bindMemory(to: CChar.self, capacity: outTextSize)
        var len = 0
        while len < outTextSize && chars[len] != 0 { len += 1 }
        let bytes = UnsafeRawBufferPointer(start: textPtr, count: len)
        return KylinRecResult(text: String(bytes: bytes, encoding: .utf8) ?? "",
                              confidence: confidence)
    }

    // MARK: - Cls / rotation

    /// Creates a cls (rotation) engine from a model path. Returns nil on failure.
    public func makeClsEngine(modelPath: String) -> OpaquePointer? {
        guard let make = clsCreate else { return nil }
        return make((modelPath as NSString).utf8String)
    }

    /// Classify text direction: 0 = upright, 1 = upside-down, nil = unavailable/error.
    public func classifyDirection(engine: OpaquePointer, rgb: [UInt8], width: Int, height: Int) -> Int? {
        guard let run = clsClassify else { return nil }
        return rgb.withUnsafeBytes { ptr in
            Int(run(engine, ptr.bindMemory(to: UInt8.self), CInt(width), CInt(height)))
        }
    }

    public func destroyClsEngine(_ engine: OpaquePointer) {
        clsDestroy?(engine)
    }

    /// Rotates an RGB HWC image 180° using the **native core**
    /// (`kylin_image_rotate180`). Returns a new buffer of `rgb.count` bytes.
    /// All pixel computation stays in core (kylin-sdk-architecture.md).
    public func rotate180(rgb: [UInt8], width: Int, height: Int) -> [UInt8] {
        let out = UnsafeMutableRawPointer.allocate(
            byteCount: rgb.count, alignment: 1)
        defer { out.deallocate() }
        let ret = rgb.withUnsafeBytes { ptr in
            rotate180(ptr.bindMemory(to: UInt8.self), CInt(width), CInt(height), out)
        }
        _ = ret
        return Array(UnsafeRawBufferPointer(start: out, count: rgb.count))
    }

    /// Recognize text in an RGB HWC uint8 buffer (length == width*height*3).
    public func recognize(detModel: String, recModel: String, dictPath: String,
                          rgb: [UInt8], width: Int, height: Int,
                          maxResults: Int = 256) throws -> [KylinOcrResult] {
        guard let engine = create((detModel as NSString).utf8String,
                                  (recModel as NSString).utf8String,
                                  (dictPath as NSString).utf8String) else {
            throw KylinOcrError.recognizeFailed
        }
        defer { destroy(engine) }

        let outPtr = UnsafeMutableRawPointer.allocate(
            byteCount: KylinOcr.structSize * maxResults, alignment: 4)
        defer { outPtr.deallocate() }
        var outCount: CInt = 0
        let ret = rgb.withUnsafeBytes { ptr in
            recognize(engine, ptr.bindMemory(to: UInt8.self), CInt(width), CInt(height),
                      outPtr, CInt(maxResults), &outCount)
        }
        if ret != 0 { throw KylinOcrError.recognizeFailed }

        var results: [KylinOcrResult] = []
        for i in 0..<Int(outCount) {
            let base = outPtr + i * KylinOcr.structSize
            let boxPtr = base.bindMemory(to: Float.self, capacity: 8)
            let box = (0..<8).map { boxPtr[$0] }
            let textLen = Int((base + KylinOcr.textLenOffset)
                .bindMemory(to: CInt.self, capacity: 1).pointee)
            // Defensive clamp: trust the contract (text_len <= 1023) but never
            // read past the text buffer into the neighbouring struct.
            let len = textLen > 0 ? min(textLen, KylinOcr.textCapacity) : 0
            let text: String
            if len > 0 {
                text = String(bytes: UnsafeRawBufferPointer(
                    start: base + KylinOcr.textOffset, count: len),
                              encoding: .utf8) ?? ""
            } else { text = "" }
            let conf = (base + KylinOcr.confidenceOffset)
                .bindMemory(to: Float.self, capacity: 1).pointee
            results.append(KylinOcrResult(box: box, text: text, confidence: conf))
        }
        return results
    }

    // MARK: - dlopen/dlsym helpers

    /// Opens `name` (e.g. "libkylin_ocr") from `dir` if present, else from the
    /// platform loader search path.
    private static func dlopen(name: String, dir: String?) -> UnsafeMutableRawPointer? {
        if let dir = dir {
            let full = (dir as NSString).appendingPathComponent(name)
            if FileManager.default.fileExists(atPath: full),
               let h = Foundation.dlopen(full, RTLD_NOW) { return h }
        }
        return Foundation.dlopen(name, RTLD_NOW)
    }
}
