import Foundation
import AppKit
import Vision

/// SanCaskOcrCore — platform-native OCR implementation for macOS.
///
/// Uses the same Vision framework as iOS (VNRecognizeTextRequest), but
/// loads images via NSImage instead of UIImage. macOS 12+ supports the
/// same recognitionLevel = .accurate and language set as iOS.
///
/// This module has NO Flutter dependency — it only uses Apple's Vision
/// framework. The Dart wrapper's Flutter plugin calls this class via a
/// thin binding layer (or a future macOS Swift SDK wrapper calls it
/// directly).
///
/// Rotation detection (PaddleOCR cls):
///   Before Vision OCR runs, the PaddleOCR cls direction classifier
///   (sancask_cls C API, backed by `ch_ppocr_mobile_v2.0_cls.onnx`)
///   classifies whether the text in the image is upright (0°) or
///   upside-down (180°). If 180° is detected, the CGImage is rotated
///   180° before being handed to VNRecognizeTextRequest, so Vision
///   always sees upright text. The cls model is loaded lazily from
///   `models/cls/` inside the framework bundle. If the model is
///   missing or the cls call fails, rotation detection is silently
///   skipped (graceful degradation — OCR proceeds on the original image).
///   The native cls handle is released in `deinit`.
public class SanCaskOcrCore {

    // MARK: - C interop for sancask_cls.h
    //
    // PaddleOCR cls (direction classification) C API. The shared C++
    // implementation lives in sancask_ocr_engine/core/local/RotationDetect/PaddleDetect/cls and is
    // linked into this target via a bridging header. We redeclare the
    // C symbols here with `@_silgen_name` so Swift can call them without
    // needing a ClangImporter module map.

    /// Create a cls engine instance. Returns NULL on failure.
    @_silgen_name("sancask_cls_create")
    private func _sancask_cls_create(_ modelPath: UnsafePointer<CChar>) -> OpaquePointer?

    /// Classify text direction.
    /// Returns 0 = upright (0°), 1 = upside-down (180°), -1 = error.
    @_silgen_name("sancask_cls_classify")
    private func _sancask_cls_classify(
        _ handle: OpaquePointer?,
        _ rgbData: UnsafePointer<UInt8>,
        _ width: Int32,
        _ height: Int32
    ) -> Int32

    /// Destroy a cls engine instance (safe no-op on NULL).
    @_silgen_name("sancask_cls_destroy")
    private func _sancask_cls_destroy(_ handle: OpaquePointer?)

    /// Cached cls engine handle. Lazily initialized on first
    /// `detectRotation(imagePath:)` call. Destroyed in `deinit`.
    private var clsHandle: OpaquePointer?

    public init() {}

    deinit {
        // Release the cls engine (if loaded) when this core is deallocated.
        if let handle = clsHandle {
            _sancask_cls_destroy(handle)
            clsHandle = nil
        }
    }

    /// Recognize text in an image file.
    ///
    /// - Parameters:
    ///   - imagePath: Absolute filesystem path or `file://` URL to the image.
    ///   - completion: Called on the main thread with `[[String: Any]]` on
    ///     success (each dict has `text`, `bbox: [Int]`, `confidence: Double`)
    ///     or `Error` on failure.
    public func recognize(
        imagePath: String,
        completion: @escaping (Result<[[String: Any]], Error>) -> Void
    ) {
        let url: URL
        if imagePath.hasPrefix("file://") || imagePath.contains("://") {
            guard let parsed = URL(string: imagePath) else {
                completion(.failure(NSError(
                    domain: "SanCaskOcrCore", code: 1,
                    userInfo: [NSLocalizedDescriptionKey: "Cannot parse path: \(imagePath)"]
                )))
                return
            }
            url = parsed
        } else {
            url = URL(fileURLWithPath: imagePath)
        }

        guard let imageData = try? Data(contentsOf: url),
              let image = NSImage(data: imageData),
              let cgImage = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
            completion(.failure(NSError(
                domain: "SanCaskOcrCore", code: 2,
                userInfo: [NSLocalizedDescriptionKey: "Cannot load image: \(imagePath)"]
            )))
            return
        }

        // === cls rotation detection ===
        // Run the PaddleOCR cls model BEFORE Vision OCR. If the text is
        // upside-down (180°), rotate the CGImage 180° so Vision sees
        // upright text. On any cls failure (missing model, decode error,
        // classify error) `detectRotation` returns 0 and we proceed with
        // the original image — OCR still works, just without rotation
        // correction.
        var workingImage = cgImage
        if detectRotation(imagePath: imagePath) == 1 {
            if let rotated = rotateCGImage180(cgImage) {
                workingImage = rotated
            }
        }

        let request = VNRecognizeTextRequest { request, error in
            if let error = error {
                DispatchQueue.main.async { completion(.failure(error)) }
                return
            }
            let observations = request.results as? [VNRecognizedTextObservation] ?? []
            let blocks: [[String: Any]] = observations.compactMap { obs in
                guard let candidate = obs.topCandidates(1).first else { return nil }
                let bbox = self.normalizedToPixelBBox(obs.boundingBox, imageSize: workingImage)
                return [
                    "text": candidate.string,
                    "bbox": bbox,
                    "confidence": candidate.confidence,
                ]
            }
            DispatchQueue.main.async { completion(.success(blocks)) }
        }
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["zh-Hans", "zh-Hant", "en-US"]
        request.usesLanguageCorrection = true

        let handler = VNImageRequestHandler(cgImage: workingImage, options: [:])
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                try handler.perform([request])
            } catch {
                DispatchQueue.main.async { completion(.failure(error)) }
            }
        }
    }

    // MARK: - cls (direction classification)

    /// Detect text rotation using the PaddleOCR cls model.
    ///
    /// - Parameter imagePath: Absolute filesystem path or `file://` URL to
    ///   the image (same path passed to `recognize(imagePath:completion:)`).
    /// - Returns: 0 = upright (0°), 1 = upside-down (180°). Returns 0 on
    ///   any error (graceful degradation — skip rotation if cls fails).
    private func detectRotation(imagePath: String) -> Int {
        // Lazily initialize the cls engine on first call.
        if clsHandle == nil {
            guard let modelPath = clsModelPath() else {
                // Model not bundled — skip rotation detection.
                return 0
            }
            clsHandle = modelPath.withCString { _sancask_cls_create($0) }
            if clsHandle == nil {
                return 0
            }
        }

        // Decode the image file into a CGImage.
        guard let cgImage = loadCGImageForCls(imagePath: imagePath) else {
            return 0
        }
        let width = cgImage.width
        let height = cgImage.height
        guard width > 0, height > 0 else { return 0 }

        // Render the CGImage into a tightly-packed RGB (HWC, uint8) buffer
        // for the cls C API. CGImageAlphaInfo.none gives a pure 3-channel
        // RGB context (no alpha) which matches the `rgb_data` layout in
        // the sancask_cls_classify signature.
        let bytesPerRow = width * 3
        var rgbData = [UInt8](repeating: 0, count: bytesPerRow * height)
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        guard let context = CGContext(
            data: &rgbData,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: bytesPerRow,
            space: colorSpace,
            bitmapInfo: CGImageAlphaInfo.none.rawValue
        ) else {
            return 0
        }
        context.draw(cgImage, in: CGRect(x: 0, y: 0, width: width, height: height))

        // Hand the raw RGB bytes to the cls C API.
        let result: Int32 = rgbData.withUnsafeBufferPointer { buffer -> Int32 in
            guard let base = buffer.baseAddress else { return -1 }
            return _sancask_cls_classify(
                clsHandle,
                base,
                Int32(width),
                Int32(height)
            )
        }

        // Only treat 1 (upside-down) as a real signal; 0 (upright) and -1
        // (error) both fall through to 0 so OCR proceeds without rotation.
        return result == 1 ? 1 : 0
    }

    /// Locate the PaddleOCR cls ONNX model in the bundled resources.
    /// Looks for `models/cls/ch_ppocr_mobile_v2.0_cls.onnx` inside the
    /// framework bundle. Returns nil if not present (cls disabled).
    private func clsModelPath() -> String? {
        let bundle = Bundle(for: Self.self)
        if let path = bundle.path(
            forResource: "ch_ppocr_mobile_v2.0_cls",
            ofType: "onnx",
            inDirectory: "models/cls"
        ) {
            return path
        }
        // Fallback: some bundlers flatten the directory structure.
        return bundle.path(
            forResource: "ch_ppocr_mobile_v2.0_cls",
            ofType: "onnx"
        )
    }

    /// Load an image file (file:// URL or path) into a CGImage for cls.
    /// Uses the same path-parsing rules as `recognize(imagePath:completion:)`.
    private func loadCGImageForCls(imagePath: String) -> CGImage? {
        let url: URL
        if imagePath.hasPrefix("file://") || imagePath.contains("://") {
            guard let parsed = URL(string: imagePath) else { return nil }
            url = parsed
        } else {
            url = URL(fileURLWithPath: imagePath)
        }
        guard let data = try? Data(contentsOf: url),
              let image = NSImage(data: data),
              let cg = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
            return nil
        }
        return cg
    }

    /// Rotate a CGImage by 180° (flip upside-down text to upright).
    /// Returns nil if the rotation context cannot be created.
    private func rotateCGImage180(_ image: CGImage) -> CGImage? {
        let width = image.width
        let height = image.height
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        guard let context = CGContext(
            data: nil,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: 0,
            space: colorSpace,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else { return nil }
        context.translateBy(x: CGFloat(width), y: CGFloat(height))
        context.rotate(by: .pi)
        context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        return context.makeImage()
    }

    /// Convert Vision's normalized bounding box (origin lower-left, 0–1) to
    /// pixel coordinates [x1, y1, x2, y2] with origin upper-left.
    private func normalizedToPixelBBox(_ normalized: CGRect, imageSize: CGImage) -> [Int] {
        let width = CGFloat(imageSize.width)
        let height = CGFloat(imageSize.height)
        let x1 = Int((normalized.origin.x * width).rounded())
        let y1 = Int(((1 - normalized.origin.y - normalized.height) * height).rounded())
        let x2 = Int(((normalized.origin.x + normalized.width) * width).rounded())
        let y2 = Int(((1 - normalized.origin.y) * height).rounded())
        return [x1, y1, x2, y2]
    }
}
