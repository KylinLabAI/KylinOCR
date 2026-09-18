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

/// Thin Swift binding over `libkylin_ocr` + `libkylin_cls` (C ABI).
///
/// All OCR computation happens in the native core. This wrapper only:
///  - locates & loads the prebuilt libraries (via `dlopen`, search path or an
///    explicit directory the consumer staged),
///  - marshals Swift buffers to/from C pointers, and
///  - maps the core's `last_error_message()` into Swift.
///
/// Layout of the C `KylinOcrResult` (must stay in sync with kylin_ocr.h):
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

    private static let structSize = 1064

    // MARK: - Loaded symbols

    private let ocrLib: UnsafeMutableRawPointer
    private let clsLib: UnsafeMutableRawPointer?

    private let create: CCreate
    private let recognize: CRecognize
    private let destroy: CDestroy
    private let lastError: CLastError

    private let clsCreate: ClsCreate?
    private let clsClassify: ClsClassify?
    private let clsDestroy: ClsDestroy?

    private let rotate180: CRotate180

    /// Loads the native libraries.
    /// - Parameter libDir: optional directory containing `libkylin_ocr`
    ///   (+ `libkylin_cls`). When `nil`, the platform loader search path is used.
    public init(libDir: String? = nil) throws {
        guard let handle = KylinOcr.dlopen(name: "libkylin_ocr", dir: libDir) else {
            throw KylinOcrError.libraryNotFound("libkylin_ocr")
        }
        ocrLib = handle
        clsLib = KylinOcr.dlopen(name: "libkylin_cls", dir: libDir)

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
        } else {
            clsCreate = nil; clsClassify = nil; clsDestroy = nil
        }
    }

    deinit {
        if let cls = clsLib { dlclose(cls) }
        dlclose(ocrLib)
    }

    // MARK: - Public API

    /// Last error message from the native ocr module (thread-local).
    public var lastErrorMessage: String? {
        guard let p = lastError() else { return nil }
        return String(cString: p)
    }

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
            let textLen = Int((base + 32).bindMemory(to: CInt.self, capacity: 1).pointee)
            // Defensive clamp: trust the contract (text_len <= 1023) but never
            // read past the 1024-byte text buffer into the neighbouring struct.
            let len = textLen > 0 ? min(textLen, 1024) : 0
            let text: String
            if len > 0 {
                text = String(bytes: UnsafeRawBufferPointer(start: base + 36, count: len),
                              encoding: .utf8) ?? ""
            } else { text = "" }
            let conf = (base + 1060).bindMemory(to: Float.self, capacity: 1).pointee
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
