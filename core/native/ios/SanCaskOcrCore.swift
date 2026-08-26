import Foundation
import UIKit
import Vision

/// SanCaskOcrCore — platform-native OCR implementation for iOS.
///
/// This is the **core** OCR module. It has NO Flutter dependency — it only
/// uses Apple's Vision framework. The Dart wrapper's Flutter plugin calls
/// this class via a thin binding layer.
///
/// Other language wrappers (Swift framework, Java SDK) can also call this
/// class directly without going through Flutter.
///
/// Recognition: VNRecognizeTextRequest at `.accurate` level with
/// Simplified Chinese, Traditional Chinese, and English support.
///
/// ## Rotation detection strategy (optimized for ~90% upright images)
///
/// Approximately 90% of incoming images carry zero rotational offset, so we
/// always try 0° first and only invoke rotation detection when validation
/// fails. Vision is a system engine (fast, low resource usage), so we use
/// multi-pass text scanning:
///
///   0° → CCW90° (rotate −90°) → CW90° (rotate +90°) → 180°.
///
/// After each pass, `OcrResultValidator` checks whether the recognized text
/// has plausible reading order (header keywords at top, footer keywords at
/// bottom). The first orientation that passes validation is returned. If none
/// pass, the best-scoring result is returned as best-effort.
///
/// The validator is a port of the labeling tool's `scoreByReadingOrder`
/// algorithm (see `bingli_label/docs/ocr-algorithm.md`): it uses Chinese
/// medical-document header/footer keyword lists and position-based scoring
/// to detect whether the OCR output has a sensible reading order. This is a
/// pure text heuristic — no AI model — and consumes negligible resources.
///
/// PaddleOCR cls (direction classification) is NOT used on iOS because Vision
/// is already a cheap system engine and multi-pass scanning is more accurate
/// (cls only detects 0°/180°, while multi-pass scanning detects all 4
/// orientations). cls is reserved for the local PaddleOCR engine on Android,
/// where multi-pass det + rec would be too expensive.
///
/// - Important: This is the source of truth. For iOS Flutter builds,
///   `scripts/sync_ios_core.sh` copies this file into
///   `wrappers/dart/ios/Classes/` (gitignored) because CocoaPods cannot
///   reference files outside the pod's root. Always edit THIS file.
public class SanCaskOcrCore {

    // MARK: - OcrResultValidator

    /// Text-based orientation validator.
    ///
    /// Port of the labeling tool's `scoreByReadingOrder` algorithm
    /// (see `bingli_label/docs/ocr-algorithm.md` and `pre_label.swift`).
    ///
    /// At the correct orientation, medical documents have predictable
    /// structure: header keywords (医院, 病历, …) appear at the TOP, and
    /// footer keywords (签名, 医师, …) appear at the BOTTOM. We sort OCR
    /// blocks in reading order (top-to-bottom, left-to-right) and score by
    /// checking if keywords appear in their expected positions.
    ///
    /// This is a pure text heuristic — no AI model — and consumes negligible
    /// resources.
    private enum OcrResultValidator {

        // Keywords that almost always appear at the TOP of a medical document.
        static let headerKeywords: [String] = [
            "医院", "病历", "报告单", "处方", "门诊",
            "住院", "体检", "医疗", "诊断", "发票",
            "收据", "费用", "证明", "申请单", "影像",
            "病理", "检验报告", "检查报告"
        ]

        // Keywords that almost always appear at the BOTTOM of a medical document.
        static let footerKeywords: [String] = [
            "签名", "流水号", "医师", "审核",
            "报告日期", "报告时间", "检验日期",
            "送检", "就诊日期", "就诊时间",
            "操作者", "检验师", "打印",
            "收款人", "終款人", "交款人", "收款"
        ]

        /// Page-number pattern: line contains both "第" and "页".
        static func isPageNumber(_ line: String) -> Bool {
            return line.contains("第") && line.contains("页")
        }

        /// Sort OCR blocks in reading order: top-to-bottom, left-to-right
        /// within the same row (using ~50% of average block height as row
        /// tolerance, matching the labeling tool's 1% image-height heuristic).
        static func sortByReadingOrder(_ blocks: [[String: Any]]) -> [[String: Any]] {
            guard blocks.count > 1 else { return blocks }

            // Compute average block height for row-grouping tolerance.
            let heights = blocks.compactMap { block -> Int? in
                guard let bbox = block["bbox"] as? [Int], bbox.count >= 4 else { return nil }
                let h = bbox[3] - bbox[1]
                return h > 0 ? h : nil
            }
            let avgHeight = heights.isEmpty
                ? 20.0
                : Double(heights.reduce(0, +)) / Double(heights.count)
            let rowTolerance = max(1, Int(avgHeight * 0.5))

            return blocks.sorted { a, b in
                let aBbox = (a["bbox"] as? [Int]) ?? [0, 0, 0, 0]
                let bBbox = (b["bbox"] as? [Int]) ?? [0, 0, 0, 0]
                let aRow = aBbox.count > 1 ? aBbox[1] / rowTolerance : 0
                let bRow = bBbox.count > 1 ? bBbox[1] / rowTolerance : 0
                if aRow != bRow { return aRow < bRow }
                return (aBbox.first ?? 0) < (bBbox.first ?? 0)
            }
        }

        /// Score OCR results by reading order.
        ///
        /// Higher score = more likely correct orientation. Header keywords
        /// in the header zone (first 3 lines / top third) add points; footer
        /// keywords there subtract points (and vice versa for the footer zone).
        /// Page numbers at the bottom add points; at the top, they subtract.
        ///
        /// Weights: header/footer zones (first/last 3 lines) = 3x; top/bottom
        /// thirds = 1x.
        static func score(_ blocks: [[String: Any]]) -> Double {
            guard blocks.count >= 2 else { return 0 }

            let sorted = sortByReadingOrder(blocks)
            let lines = sorted.map { ($0["text"] as? String) ?? "" }

            var s: Double = 0

            // --- Header zone: first 3 lines (3x weight) ---
            for line in lines.prefix(min(3, lines.count)) {
                for kw in headerKeywords where line.contains(kw) { s += 3 }
                for kw in footerKeywords where line.contains(kw) { s -= 3 }
                if isPageNumber(line) { s -= 3 }
            }

            // --- Footer zone: last 3 lines (3x weight) ---
            for line in lines.suffix(min(3, lines.count)) {
                for kw in footerKeywords where line.contains(kw) { s += 3 }
                for kw in headerKeywords where line.contains(kw) { s -= 3 }
                if isPageNumber(line) { s += 3 }
            }

            // --- Top third (1x weight, supporting signal) ---
            let third = max(1, lines.count / 3)
            for line in lines.prefix(third) {
                for kw in headerKeywords where line.contains(kw) { s += 1 }
                for kw in footerKeywords where line.contains(kw) { s -= 1 }
                if isPageNumber(line) { s -= 1 }
            }

            // --- Bottom third (1x weight, supporting signal) ---
            for line in lines.suffix(third) {
                for kw in footerKeywords where line.contains(kw) { s += 1 }
                for kw in headerKeywords where line.contains(kw) { s -= 1 }
                if isPageNumber(line) { s += 1 }
            }

            return s
        }

        /// Check whether OCR results indicate a correct orientation.
        ///
        /// - Empty results → invalid (likely wrong rotation or blank image).
        /// - Score > 0 → valid (header/footer keywords in expected positions).
        /// - Score < 0 → invalid (keywords in wrong positions → rotated).
        /// - Score == 0 → ambiguous; fall back to text quality: if we got
        ///   enough recognizable Chinese characters, assume correct.
        static func isValid(_ blocks: [[String: Any]]) -> Bool {
            guard !blocks.isEmpty else { return false }
            let s = score(blocks)
            if s > 0 { return true }
            if s < 0 { return false }
            // Score == 0: no keywords found — check text quality.
            let totalText = blocks.map { ($0["text"] as? String) ?? "" }.joined()
            let chineseCount = totalText.filter { $0 >= "\u{4e00}" && $0 <= "\u{9fff}" }.count
            return chineseCount >= 5
        }
    }

    // MARK: - Constants

    /// Rotation angles to try (in order) for multi-pass scanning.
    /// 0° is tried first because ~90% of images are upright.
    /// CCW90° (rotate −90) tests images rotated CW90°.
    /// CW90°  (rotate +90) tests images rotated CCW90°.
    /// 180°   tests upside-down images.
    private static let rotationAngles = [0, -90, 90, 180]

    // MARK: - Initialization

    public init() {}

    // MARK: - Public API

    /// Recognize text in an image file.
    ///
    /// Uses multi-pass rotation scanning: tries 0° → CCW90° → CW90° → 180°,
    /// validating each pass with `OcrResultValidator`. The first orientation
    /// that passes validation is returned. If none pass, the best-scoring
    /// result is returned as best-effort.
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
        // Unified local-file logger (skills/logger-architect contract).
        let tid = SancaskLogger.newTraceID()
        SancaskLogger.shared.setTraceID(tid)
        SancaskLogger.shared.info("ocr", "recognize start", ["image_path": imagePath])
        guard let cgImage = loadCGImage(imagePath: imagePath) else {
            completion(.failure(NSError(
                domain: "SanCaskOcrCore", code: 2,
                userInfo: [NSLocalizedDescriptionKey: "Cannot load image: \(imagePath)"]
            )))
            return
        }

        tryRotation(
            cgImage: cgImage,
            angleIndex: 0,
            bestBlocks: nil,
            bestScore: -Double.infinity,
            completion: completion
        )
    }

    // MARK: - Multi-pass rotation scanning

    /// Try OCR at the rotation angle indexed by `angleIndex`. If validation
    /// passes, deliver results. If not, advance to the next angle. If all
    /// angles are exhausted, return the best-scoring result as best-effort.
    private func tryRotation(
        cgImage: CGImage,
        angleIndex: Int,
        bestBlocks: [[String: Any]]?,
        bestScore: Double,
        completion: @escaping (Result<[[String: Any]], Error>) -> Void
    ) {
        if angleIndex >= Self.rotationAngles.count {
            // All rotations tried, none clearly valid.
            if let best = bestBlocks, !best.isEmpty {
                DispatchQueue.main.async {
                    completion(.success(best))
                }
            } else {
                DispatchQueue.main.async {
                    completion(.failure(NSError(
                        domain: "SanCaskOcrCore", code: 3,
                        userInfo: [NSLocalizedDescriptionKey:
                            "All rotations produced no valid results"]
                    )))
                }
            }
            return
        }

        let angle = Self.rotationAngles[angleIndex]
        let rotated: CGImage = (angle == 0)
            ? cgImage
            : (rotateCGImage(cgImage, degrees: angle) ?? cgImage)

        runVisionOcr(cgImage: rotated) { result in
            switch result {
            case .success(let blocks):
                let s = OcrResultValidator.score(blocks)
                let newBestBlocks = s > bestScore ? blocks : bestBlocks
                let newBestScore = max(s, bestScore)

                if OcrResultValidator.isValid(blocks) {
                    DispatchQueue.main.async {
                        completion(.success(blocks))
                    }
                } else {
                    self.tryRotation(
                        cgImage: cgImage,
                        angleIndex: angleIndex + 1,
                        bestBlocks: newBestBlocks,
                        bestScore: newBestScore,
                        completion: completion
                    )
                }

            case .failure:
                // This rotation's OCR failed — try the next angle.
                self.tryRotation(
                    cgImage: cgImage,
                    angleIndex: angleIndex + 1,
                    bestBlocks: bestBlocks,
                    bestScore: bestScore,
                    completion: completion
                )
            }
        }
    }

    /// Run a single Vision OCR pass on a (possibly rotated) CGImage.
    /// Reports results via completion on a background queue (NOT main queue).
    private func runVisionOcr(
        cgImage: CGImage,
        completion: @escaping (Result<[[String: Any]], Error>) -> Void
    ) {
        let request = VNRecognizeTextRequest { request, error in
            if let error = error {
                completion(.failure(error))
                return
            }
            let observations = request.results as? [VNRecognizedTextObservation] ?? []
            let blocks: [[String: Any]] = observations.compactMap { obs in
                guard let candidate = obs.topCandidates(1).first else { return nil }
                let bbox = self.normalizedToPixelBBox(obs.boundingBox, imageSize: cgImage)
                return [
                    "text": candidate.string,
                    "bbox": bbox,
                    "confidence": candidate.confidence,
                ] as [String: Any]
            }
            completion(.success(blocks))
        }
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["zh-Hans", "zh-Hant", "en-US"]
        request.usesLanguageCorrection = true

        let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                try handler.perform([request])
            } catch {
                completion(.failure(error))
            }
        }
    }

    // MARK: - Image utilities

    /// Load an image file (file:// URL or path) into a CGImage.
    private func loadCGImage(imagePath: String) -> CGImage? {
        let url: URL
        if imagePath.hasPrefix("file://") || imagePath.contains("://") {
            guard let parsed = URL(string: imagePath) else { return nil }
            url = parsed
        } else {
            url = URL(fileURLWithPath: imagePath)
        }
        guard let data = try? Data(contentsOf: url),
              let image = UIImage(data: data),
              let cg = image.cgImage else {
            return nil
        }
        return cg
    }

    /// Rotate a CGImage by the given degrees (positive = clockwise).
    /// Returns nil if the rotation context cannot be created.
    /// Supports 0°, ±90°, 180° (the angles used by the multi-pass scanner).
    private func rotateCGImage(_ image: CGImage, degrees: Int) -> CGImage? {
        if degrees == 0 { return image }

        let width = image.width
        let height = image.height
        let colorSpace = CGColorSpaceCreateDeviceRGB()

        // For 90°/270° rotations, the output dimensions are swapped.
        let outWidth: Int
        let outHeight: Int
        if degrees == 90 || degrees == -90 || degrees == 270 || degrees == -270 {
            outWidth = height
            outHeight = width
        } else {
            outWidth = width
            outHeight = height
        }

        guard let context = CGContext(
            data: nil,
            width: outWidth,
            height: outHeight,
            bitsPerComponent: 8,
            bytesPerRow: 0,
            space: colorSpace,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else { return nil }

        let radians = CGFloat(degrees) * .pi / 180.0

        // Move the origin so the image stays in view after rotation.
        if degrees == 90 {
            context.translateBy(x: CGFloat(outWidth), y: 0)
        } else if degrees == -90 || degrees == 270 {
            context.translateBy(x: 0, y: CGFloat(outHeight))
        } else if degrees == 180 || degrees == -180 {
            context.translateBy(x: CGFloat(outWidth), y: CGFloat(outHeight))
        } else {
            // General case (not used by multi-pass, but supported).
            context.translateBy(x: CGFloat(outWidth) / 2, y: CGFloat(outHeight) / 2)
            context.rotate(by: radians)
            context.translateBy(x: -CGFloat(width) / 2, y: -CGFloat(height) / 2)
            context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
            return context.makeImage()
        }

        context.rotate(by: radians)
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
