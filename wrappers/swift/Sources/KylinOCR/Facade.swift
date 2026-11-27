import CKylinOCR
import Foundation

/// Thin Swift binding over the core generic OCR facade (TODO-021).
/// No OCR or provider-selection logic belongs in this layer.
public enum OcrFacadeError: Error {
    case failure(code: Int32, message: String)
}

/// The facade header declares return codes as the C enum `KylinOcrError`,
/// while every facade function returns them as `Int32`. Swift imports the
/// constants with the enum type, so compare through their raw values.
private let facadeOk = Int32(KYLIN_OCR_OK.rawValue)
private let facadeBufferTooSmall = Int32(KYLIN_OCR_ERR_BUFFER_TOO_SMALL.rawValue)

public struct FacadePolicy {
    public let flags: UInt32
    public let maxImageBytes: Int32
    public let maxImageSidePx: Int32

    public init(flags: UInt32 = 0, maxImageBytes: Int32 = 0, maxImageSidePx: Int32 = 0) {
        self.flags = flags
        self.maxImageBytes = maxImageBytes
        self.maxImageSidePx = maxImageSidePx
    }
}

public struct FacadeOptions {
    public let languageHint: String?
    public let orientationHint: Int32

    public init(languageHint: String? = nil, orientationHint: Int32 = -1) {
        self.languageHint = languageHint
        self.orientationHint = orientationHint
    }
}

public final class Facade {
    public init() {}

    public var version: Int32 { kylin_ocr_facade_version() }

    private func check(_ code: Int32) throws {
        guard code == facadeOk else {
            let message = String(cString: kylin_ocr_engine_last_error_message())
            throw OcrFacadeError.failure(code: code, message: message)
        }
    }

    public func catalog() throws -> [KylinOcrDescriptor] {
        var result: [KylinOcrDescriptor] = []
        for index in 0..<kylin_ocr_catalog_count() {
            var descriptor = KylinOcrDescriptor()
            try check(withUnsafeMutablePointer(to: &descriptor) {
                kylin_ocr_catalog_describe(index, $0)
            })
            result.append(descriptor)
        }
        return result
    }

    public func find(_ id: String) throws -> KylinOcrDescriptor {
        var descriptor = KylinOcrDescriptor()
        try check(id.withCString { cId in
            withUnsafeMutablePointer(to: &descriptor) { kylin_ocr_catalog_find(cId, $0) }
        })
        return descriptor
    }

    public func create(_ type: String, _ implementationId: String,
                       policy: FacadePolicy = FacadePolicy()) throws -> FacadeEngine {
        var raw = KylinOcrPolicy()
        raw.struct_size = UInt32(MemoryLayout<KylinOcrPolicy>.size)
        raw.flags = policy.flags
        raw.max_image_bytes = policy.maxImageBytes
        raw.max_image_side_px = policy.maxImageSidePx
        var handle: OpaquePointer?
        try check(type.withCString { t in
            implementationId.withCString { i in
                withUnsafeMutablePointer(to: &handle) { h in
                    kylin_ocr_engine_create(t, i, &raw, h)
                }
            }
        })
        guard let handle else { throw OcrFacadeError.failure(code: 1, message: "NULL engine") }
        return FacadeEngine(handle: handle)
    }
}

public final class FacadeEngine {
    private let handle: OpaquePointer

    init(handle: OpaquePointer) {
        self.handle = handle
    }

    deinit {
        kylin_ocr_engine_destroy(handle)
    }

    public func recognize(_ rgb: UnsafePointer<UInt8>, width: Int32, height: Int32,
                          options: FacadeOptions? = nil) throws -> ([KylinOcrBlock], KylinOcrSummary) {
        var count: Int32 = 0
        let probe = kylin_ocr_engine_recognize(handle, rgb, width, height, nil,
                                               nil, 0, &count, nil)
        guard probe == facadeOk || probe == facadeBufferTooSmall else {
            let message = String(cString: kylin_ocr_engine_last_error_message())
            throw OcrFacadeError.failure(code: probe, message: message)
        }
        if count == 0 { return ([], KylinOcrSummary()) }
        var blocks = [KylinOcrBlock](repeating: KylinOcrBlock(), count: Int(count))
        var summary = KylinOcrSummary()
        summary.struct_size = UInt32(MemoryLayout<KylinOcrSummary>.size)
        var rawOptions = KylinOcrRecognizeOptions()
        rawOptions.struct_size = UInt32(MemoryLayout<KylinOcrRecognizeOptions>.size)
        rawOptions.orientation_hint = options?.orientationHint ?? -1
        let recognize: (UnsafePointer<CChar>?) -> Int32 = { cHint in
            rawOptions.language_hint = cHint
            return blocks.withUnsafeMutableBufferPointer { buffer in
                kylin_ocr_engine_recognize(self.handle, rgb, width, height, &rawOptions,
                                           buffer.baseAddress, count, &count, &summary)
            }
        }
        let rc: Int32
        if let hint = options?.languageHint {
            rc = hint.withCString(recognize)
        } else {
            rc = recognize(nil)
        }
        guard rc == facadeOk else {
            let message = String(cString: kylin_ocr_engine_last_error_message())
            throw OcrFacadeError.failure(code: rc, message: message)
        }
        return (Array(blocks.prefix(Int(max(0, count)))), summary)
    }
}
