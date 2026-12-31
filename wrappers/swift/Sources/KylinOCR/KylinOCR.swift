import Foundation
#if canImport(Darwin)
import Darwin
#elseif canImport(Glibc)
import Glibc
#endif

// The public C ABI surface — struct layouts, function signatures, the frozen
// ABI contract (kylin/common/kylin_abi.h). Everything the old hand-written
// binding mirrored (offset constants, @convention(c) typealiases) comes from
// this module now; nothing here re-declares the ABI.
import CKylinOCR

// The C-side types under module-qualified aliases: the public Swift structs
// below deliberately keep the consumer-facing names (`KylinOcrResult` …), so
// the C struct is referenced through these aliases everywhere in this file.
typealias COcrResult = CKylinOCR.KylinOcrResult
typealias CTextBox = CKylinOCR.KylinTextBox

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
    public let score: Float // detection confidence (0.0–1.0)
    public init(x: [Float], y: [Float], score: Float) {
        self.x = x
        self.y = y
        self.score = score
    }
}

/// A single-line recognition result — text + average confidence.
public struct KylinRecResult {
    public let text: String      // recognized text
    public let confidence: Float // average confidence
    public init(text: String, confidence: Float) {
        self.text = text
        self.confidence = confidence
    }
}

/// Thin Swift binding over `libkylin_ocr` + `libkylin_cls` + `libkylin_det`
/// + `libkylin_rec` (C ABI, imported through the CKylinOCR clang module).
///
/// All OCR computation happens in the native core. This wrapper only:
///  - locates & loads the prebuilt libraries (via `dlopen`, search path or an
///    explicit directory the consumer staged),
///  - marshals Swift buffers to/from C, and
///  - maps the core's `last_error_message()` into Swift.
///
/// The ABI layout (`KylinOcrResult` / `KylinTextBox` sizes and offsets) is read
/// from the module — a layout change that forgets this binding breaks the
/// load-time probe instead of corrupting results at runtime (kylin-sdk-
/// architecture.md §2.2 / §4). The per-symbol `@convention(c)` call types are
/// transcribed once in ABI order; the C-side export set they mirror (25
/// symbols, version-1 contract) is pinned by `test/scripts/test_abi_contract.py`
/// and the e2e C19 case.
public final class KylinOcr {

    // MARK: - Layout primitives (from the module — no hardcoded offsets)

    /// `sizeof(KylinOcrResult)` and the field offsets, as the compiler sees
    /// them for the target being built.
    static var ocrResultSize: Int { MemoryLayout<COcrResult>.size }
    static var textBoxSize: Int { MemoryLayout<CTextBox>.size }
    private static var textOffset: Int {
        MemoryLayout<COcrResult>.offset(of: \COcrResult.text)!
    }

    /// `char text[1024]` in `KylinOcrResult` (the contract's byte capacity).
    private static var textCapacity: Int {
        // The `text` field is exactly the bytes between it and the trailing
        // `confidence` field — layout-queried, never a pasted 1024.
        MemoryLayout<COcrResult>.offset(of: \COcrResult.confidence)!
            - KylinOcr.textOffset
    }

    // MARK: - Loaded libraries

    private let ocrLib: UnsafeMutableRawPointer
    private let clsLib: UnsafeMutableRawPointer?
    private let detLib: UnsafeMutableRawPointer
    private let recLib: UnsafeMutableRawPointer

    // MARK: - Resolved symbols (cast to the ABI's C-call form)

    // The stored type of each `let` is the ABI signature in `@convention(c)`
    // form: the C loader can only hand out a thin C function pointer, and
    // Swift's *generic* metadata for a module-imported C function is a thick
    // (context) value, so the cast target must come from the assignment's
    // `@convention(c)` type here — never from a generic function-value anchor.
    // Signatures stay transcribed in ABI order; `test_abi_contract.py` + the
    // e2e C19 case keep the 25-symbol export set pinned from the core side.
    private let create: @convention(c) (
        UnsafePointer<CChar>?, UnsafePointer<CChar>?,
        UnsafePointer<CChar>?) -> OpaquePointer?
    private let recognize: @convention(c) (
        OpaquePointer?, UnsafePointer<UInt8>?, Int32, Int32,
        UnsafeMutablePointer<COcrResult>?, Int32,
        UnsafeMutablePointer<Int32>?) -> Int32
    private let destroy: @convention(c) (OpaquePointer?) -> Void
    private let lastError: @convention(c) () -> UnsafePointer<CChar>?
    private let abiVersionFn: @convention(c) () -> Int32
    private let resetLastErrorFn: @convention(c) () -> Void
    private let rotate180: @convention(c) (
        UnsafePointer<UInt8>?, Int32, Int32,
        UnsafeMutablePointer<UInt8>?) -> Void

    private let clsCreate: (@convention(c) (
        UnsafePointer<CChar>?) -> OpaquePointer?)?
    private let clsClassify: (@convention(c) (
        OpaquePointer?, UnsafePointer<UInt8>?, Int32, Int32) -> Int32)?
    private let clsDestroy: (@convention(c) (OpaquePointer?) -> Void)?
    private let clsLastError: (@convention(c) () -> UnsafePointer<CChar>?)?

    private let detCreate: @convention(c) (
        UnsafePointer<CChar>?) -> OpaquePointer?
    private let detDetect: @convention(c) (
        OpaquePointer?, UnsafePointer<UInt8>?, Int32, Int32,
        UnsafeMutablePointer<CTextBox>?, Int32,
        UnsafeMutablePointer<Int32>?) -> Int32
    private let detDestroy: @convention(c) (OpaquePointer?) -> Void
    private let detLastError: @convention(c) () -> UnsafePointer<CChar>?

    private let recCreate: @convention(c) (
        UnsafePointer<CChar>?, UnsafePointer<CChar>?) -> OpaquePointer?
    private let recRecognize: @convention(c) (
        OpaquePointer?, UnsafePointer<UInt8>?, Int32, Int32,
        UnsafeMutablePointer<CChar>?, Int32,
        UnsafeMutablePointer<Float>?) -> Int32
    private let recDestroy: @convention(c) (OpaquePointer?) -> Void
    private let recLastError: @convention(c) () -> UnsafePointer<CChar>?

    /// Resolves `name` on `handle` and casts the thin C function pointer to
    /// `T`. `T` is supplied by the assignment context (a `@convention(c)`
    /// bound property type) — a plain/thick Swift function type can never be
    /// the bit-cast target of a dlsym pointer, so the only valid inference is
    /// the caller's declared C-call form.
    private static func symbol<T>(
        _ name: String, on handle: UnsafeMutableRawPointer
    ) throws -> T {
        guard let pointer = dlsym(handle, name) else {
            throw KylinOcrError.symbolNotFound(name)
        }
        return unsafeBitCast(pointer, to: T.self)
    }

    /// Loads the native libraries.
    /// - Parameter libDir: optional directory containing `libkylin_ocr`,
    ///   `libkylin_det`, `libkylin_rec` (+ optional `libkylin_cls`). When `nil`,
    ///   package/app-owned paths are tried before the platform loader.
    public init(libDir: String? = nil) throws {
        let dir = libDir ?? KylinOcr.defaultLibDir()
        guard let handle = KylinOcr.dlopen(name: "libkylin_ocr", dir: dir) else {
            throw KylinOcrError.libraryNotFound("libkylin_ocr")
        }
        ocrLib = handle
        clsLib = KylinOcr.dlopen(name: "libkylin_cls", dir: dir)
        // det/rec are required modules: a missing library must fail loudly.
        guard let detHandle = KylinOcr.dlopen(name: "libkylin_det", dir: dir) else {
            throw KylinOcrError.libraryNotFound("libkylin_det")
        }
        detLib = detHandle
        guard let recHandle = KylinOcr.dlopen(name: "libkylin_rec", dir: dir) else {
            throw KylinOcrError.libraryNotFound("libkylin_rec")
        }
        recLib = recHandle

        create = try KylinOcr.symbol("kylin_ocr_create", on: ocrLib)
        recognize = try KylinOcr.symbol("kylin_ocr_recognize", on: ocrLib)
        destroy = try KylinOcr.symbol("kylin_ocr_destroy", on: ocrLib)
        lastError = try KylinOcr.symbol("kylin_ocr_last_error_message", on: ocrLib)
        // TODO-003's frozen-contract surface: wrong-version-core detection at
        // load time, and an explicit error reset for bracketing a call.
        abiVersionFn = try KylinOcr.symbol("kylin_ocr_abi_version", on: ocrLib)
        resetLastErrorFn = try KylinOcr.symbol("kylin_ocr_reset_last_error",
                                               on: ocrLib)
        rotate180 = try KylinOcr.symbol("kylin_image_rotate180", on: ocrLib)

        if let cls = clsLib {
            clsCreate = try? KylinOcr.symbol("kylin_cls_create", on: cls)
            clsClassify = try? KylinOcr.symbol("kylin_cls_classify", on: cls)
            clsDestroy = try? KylinOcr.symbol("kylin_cls_destroy", on: cls)
            clsLastError = try? KylinOcr.symbol("kylin_cls_last_error_message",
                                                on: cls)
        } else {
            clsCreate = nil; clsClassify = nil; clsDestroy = nil
            clsLastError = nil
        }

        // det/rec symbols live on their own library handles (never the ocr lib).
        detCreate = try KylinOcr.symbol("kylin_det_create", on: detLib)
        detDetect = try KylinOcr.symbol("kylin_det_detect", on: detLib)
        detDestroy = try KylinOcr.symbol("kylin_det_destroy", on: detLib)
        detLastError = try KylinOcr.symbol("kylin_det_last_error_message",
                                           on: detLib)

        recCreate = try KylinOcr.symbol("kylin_rec_create", on: recLib)
        recRecognize = try KylinOcr.symbol("kylin_rec_recognize", on: recLib)
        recDestroy = try KylinOcr.symbol("kylin_rec_destroy", on: recLib)
        recLastError = try KylinOcr.symbol("kylin_rec_last_error_message",
                                           on: recLib)
    }

    deinit {
        if let cls = clsLib { dlclose(cls) }
        dlclose(detLib)
        dlclose(recLib)
        dlclose(ocrLib)
    }

    // MARK: - Public API

    /// The frozen C ABI major version of the loaded core
    /// (`KYLIN_ABI_VERSION_MAJOR`, kylin/common/kylin_abi.h). Consumers may
    /// assert it to detect a wrong-version core at load time.
    public var abiVersionValue: Int32 { abiVersionFn() }

    /// Last error message from the native ocr module (thread-local).
    public var lastErrorMessage: String? {
        guard let p = lastError() else { return nil }
        return String(cString: p)
    }

    /// Clears the ocr module's thread-local last error, so a caller can
    /// bracket a call and test whether it failed on this thread.
    public func resetLastError() { resetLastErrorFn() }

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
        // The buffer and its stride come from the module's view of KylinTextBox;
        // nothing here assumes 36 bytes or a 16-byte y offset.
        let boxes = UnsafeMutablePointer<CTextBox>.allocate(capacity: maxBoxes)
        defer { boxes.deallocate() }
        var outCount: Int32 = 0
        let ret = rgb.withUnsafeBufferPointer { ptr in
            detDetect(engine, ptr.baseAddress, Int32(width), Int32(height),
                      boxes, Int32(maxBoxes), &outCount)
        }
        if ret != 0 { return nil }

        var converted: [KylinTextBox] = []
        for i in 0..<Int(outCount) {
            let box = boxes[i]
            converted.append(KylinTextBox(x: [box.x.0, box.x.1, box.x.2, box.x.3],
                                      y: [box.y.0, box.y.1, box.y.2, box.y.3],
                                      score: box.score))
        }
        return converted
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
        let textPtr = UnsafeMutablePointer<CChar>.allocate(capacity: outTextSize)
        defer { textPtr.deallocate() }
        var confidence: Float = 0
        let ret = rgb.withUnsafeBufferPointer { ptr in
            recRecognize(engine, ptr.baseAddress, Int32(width), Int32(height),
                         textPtr, Int32(outTextSize), &confidence)
        }
        if ret != 0 { return nil }

        var len = 0
        while len < outTextSize && textPtr[len] != 0 { len += 1 }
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
        return rgb.withUnsafeBufferPointer { ptr in
            Int(run(engine, ptr.baseAddress, Int32(width), Int32(height)))
        }
    }

    public func destroyClsEngine(_ engine: OpaquePointer) {
        clsDestroy?(engine)
    }

    /// Rotates an RGB HWC image 180° using the **native core**
    /// (`kylin_image_rotate180`). Returns a new buffer of `rgb.count` bytes.
    /// All pixel computation stays in core (kylin-sdk-architecture.md).
    public func rotate180(rgb: [UInt8], width: Int, height: Int) -> [UInt8] {
        let out = UnsafeMutablePointer<UInt8>.allocate(capacity: max(rgb.count, 1))
        defer { out.deallocate() }
        rgb.withUnsafeBufferPointer { ptr in
            rotate180(ptr.baseAddress, Int32(width), Int32(height), out)
        }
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

        let results = UnsafeMutablePointer<COcrResult>.allocate(
            capacity: max(maxResults, 1))
        defer { results.deallocate() }
        var outCount: Int32 = 0
        let ret = rgb.withUnsafeBufferPointer { ptr in
            recognize(engine, ptr.baseAddress, Int32(width), Int32(height),
                      results, Int32(maxResults), &outCount)
        }
        if ret != 0 { throw KylinOcrError.recognizeFailed }

        var converted: [KylinOcrResult] = []
        // Decode by raw pointer arithmetic over the C-written buffer (stride +
        // field offsets from the module) instead of copying each imported
        // struct value: the 1024-byte `text` tuple made value copies unreliable
        // under -O (scalars survived; the tuple blob read back as garbage), so
        // the bytes are now read exactly where the core wrote them.
        let stride = MemoryLayout<COcrResult>.stride
        let textLenOff = MemoryLayout<COcrResult>.offset(
            of: \COcrResult.text_len)!
        let textOff = KylinOcr.textOffset
        let confOff = MemoryLayout<COcrResult>.offset(
            of: \COcrResult.confidence)!
        let boxOff = MemoryLayout<COcrResult>.offset(of: \COcrResult.box)!
        let buffer = UnsafeRawPointer(results)
        for i in 0..<Int(outCount) {
            let base = buffer.advanced(by: i * stride)
            let textLen = Int(base.loadUnaligned(fromByteOffset: textLenOff,
                                                 as: Int32.self))
            // Defensive clamp: trust the contract (text_len <= 1023) but never
            // read past the text buffer into the neighbouring struct.
            let len = textLen > 0 ? min(textLen, KylinOcr.textCapacity) : 0
            let text: String
            if len > 0 {
                // The `text` field's byte address comes from the module's
                // layout query, and the bytes are read at the AUTHORITATIVE
                // text_len — never by scanning for a NUL. Strict UTF-8 first;
                // a lossy decode is the fallback for malformed bytes.
                let bytes = UnsafeRawBufferPointer(
                    start: base.advanced(by: textOff), count: len)
                text = String(bytes: bytes, encoding: .utf8)
                    ?? String(decoding: bytes, as: UTF8.self)
            } else { text = "" }
            var box = [Float]()
            box.reserveCapacity(8)
            for f in 0..<8 {
                box.append(base.loadUnaligned(
                    fromByteOffset: boxOff + f * MemoryLayout<Float>.size,
                    as: Float.self))
            }
            converted.append(KylinOcrResult(
                box: box,
                text: text,
                confidence: base.loadUnaligned(fromByteOffset: confOff,
                                               as: Float.self)))
        }
        return converted
    }

    // MARK: - dlopen helper

    /// Package/app-owned candidates, never a module-location environment variable.
    private static func defaultLibDir() -> String? {
        let fm = FileManager.default
        #if arch(arm64)
        let slug = "darwin-arm64"
        #else
        let slug = "darwin-x64"
        #endif
        let configs = ["release", "debug", "relwithdebinfo", "minsizerel", "asan", "tsan"]
        let starts = [
            URL(fileURLWithPath: CommandLine.arguments[0]).deletingLastPathComponent(),
            URL(fileURLWithPath: fm.currentDirectoryPath),
        ]
        for start in starts {
            var cursor = start
            for _ in 0..<6 {
                for config in configs {
                    let candidate = cursor
                        .appendingPathComponent("build")
                        .appendingPathComponent(slug)
                        .appendingPathComponent(config)
                        .appendingPathComponent("stage")
                        .appendingPathComponent("lib")
                    if fm.fileExists(atPath: candidate.path) { return candidate.path }
                }
                if cursor.path == "/" { break }
                cursor = cursor.deletingLastPathComponent()
            }
        }
        let bundleLib = URL(fileURLWithPath: Bundle.main.bundlePath)
            .appendingPathComponent("lib")
            .appendingPathComponent(slug)
            .path
        return fm.fileExists(atPath: bundleLib) ? bundleLib : nil
    }

    /// Opens `name` (e.g. "libkylin_ocr") from `dir` if present, else from the
    /// platform loader search path.
    private static func dlopen(name: String, dir: String?) -> UnsafeMutableRawPointer? {
        if let dir = dir {
            // The staged core dir carries the platform file NAMES the loader
            // expects ("libkylin_ocr.dylib" / "libkylin_ocr.so"), so the
            // candidate must carry the suffix before `fileExists` is
            // trustworthy; a unchecked bare name silently misses the file and
            // falls back to the search path (libraryNotFound on macOS —
            // surfaced by the sample's first real run, 2026-11-10).
            let suffix: String
            #if canImport(Darwin)
            suffix = ".dylib"
            #else
            suffix = ".so"
            #endif
            let full = (dir as NSString).appendingPathComponent(name + suffix)
            if FileManager.default.fileExists(atPath: full),
               let h = Foundation.dlopen(full, RTLD_NOW) { return h }
        }
        return Foundation.dlopen(name, RTLD_NOW)
    }
}
