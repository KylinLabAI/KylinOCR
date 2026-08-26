// test_runner.swift — unified test runner for iOS.
//
// Calls SanCaskOcrCore (our engine), NOT VisionKit directly.
// This verifies that OUR iOS engine code works correctly.
//
// IMPORTANT: iOS cannot run standalone command-line executables. This file
// is compiled into an iOS test app (or run via `xcodebuild test`) that:
//   1. Loads a test image from the app bundle
//   2. Calls SanCaskOcrCore.recognize()
//   3. Outputs JSON with the same format as other platforms
//
// The JSON output is identical to macOS test_runner.swift — see that file
// for the output schema.
//
// How to run on iOS:
//   1. Create an iOS Test App target in Xcode
//   2. Add core/native/ios/SanCaskOcrCore.swift to the target
//   3. Add this file to the target
//   4. Add test images to the app bundle (copy from test/testfiles/)
//   5. Run on a physical device (Vision framework requires real hardware
//      for best results; simulator works but is slower)
//   6. The test app writes JSON to its Documents directory — retrieve via
//      Xcode > Window > Devices and Simulators > [device] > App Container
//
// Compile (within Xcode test target — not a standalone command):
//   This file + ../../core/native/ios/SanCaskOcrCore.swift are compiled
//   together as part of the iOS test app target.

import Foundation
import UIKit

/// iOS test runner — runs on-device, not from a shell script.
///
/// Usage from the test app's view controller:
///   let runner = IOSTestRunner()
///   runner.runAllTests(testfilesDir: bundlePath) { results in
///       // results: [TestResult] — one per test image
///   }
class IOSTestRunner {

    /// Run OCR on a single image and return JSON-compatible result.
    ///
    /// - Parameters:
    ///   - imagePath: Path to the image file in the app bundle or Documents.
    ///   - completion: Called with a dictionary matching the cross-platform
    ///     JSON output schema (platform/engine/latency_ms/blocks/text/etc.).
    func runTest(imagePath: String, completion: @escaping ([String: Any]) -> Void) {
        let url = URL(fileURLWithPath: imagePath)
        guard let imageData = try? Data(contentsOf: url),
              let image = UIImage(data: imageData),
              let cgImage = image.cgImage else {
            completion(["error": "Cannot load image: \(imagePath)"])
            return
        }

        // --- Call OUR engine, not VisionKit directly ---
        let core = SanCaskOcrCore()
        let startTime = DispatchTime.now()

        core.recognize(imagePath: imagePath) { result in
            let endTime = DispatchTime.now()
            let latencyMs = Int(
                (endTime.uptimeNanoseconds - startTime.uptimeNanoseconds) / 1_000_000
            )

            switch result {
            case .success(let blocks):
                // Sort blocks by bbox y1 (top), then x1 (left).
                let sorted = blocks.sorted { a, b in
                    let ay = (a["bbox"] as? [Int])?[1] ?? 0
                    let by = (b["bbox"] as? [Int])?[1] ?? 0
                    if abs(ay - by) > 5 { return ay < by }
                    let ax = (a["bbox"] as? [Int])?[0] ?? 0
                    let bx = (b["bbox"] as? [Int])?[0] ?? 0
                    return ax < bx
                }

                // Confidence may be Float (VNConfidence) or Double — handle both.
                let confidences: [Double] = sorted.compactMap {
                    if let d = $0["confidence"] as? Double { return d }
                    if let f = $0["confidence"] as? Float { return Double(f) }
                    if let n = $0["confidence"] as? NSNumber { return n.doubleValue }
                    return nil
                }
                let textLines: [String] = sorted.compactMap { $0["text"] as? String }
                let blockCount = confidences.count
                let minConf = confidences.min() ?? 0
                let maxConf = confidences.max() ?? 0
                let avgConf = blockCount > 0
                    ? confidences.reduce(0, +) / Double(blockCount)
                    : 0

                let result: [String: Any] = [
                    "platform": "iOS",
                    "engine": "SanCaskOcrCore",
                    "image_path": imagePath,
                    "image_width": cgImage.width,
                    "image_height": cgImage.height,
                    "latency_ms": latencyMs,
                    "blocks": blockCount,
                    "min_conf": minConf,
                    "max_conf": maxConf,
                    "avg_conf": avgConf,
                    "text": textLines.joined(separator: "\n"),
                ]
                completion(result)

            case .failure(let error):
                completion(["error": "SanCaskOcrCore failed: \(error)"])
            }
        }
    }

    /// Run OCR on all test images in the given directory.
    ///
    /// - Parameters:
    ///   - testfilesDir: Path to a directory containing .jpg/.png/.jpeg files.
    ///   - completion: Called with an array of results (one per image).
    func runAllTests(testfilesDir: String, completion: @escaping ([[String: Any]]) -> Void) {
        let fm = FileManager.default
        guard let files = try? fm.contentsOfDirectory(atPath: testfilesDir) else {
            completion([])
            return
        }

        let imageFiles = files.filter { name in
            name.lowercased().hasSuffix(".jpg")
                || name.lowercased().hasSuffix(".jpeg")
                || name.lowercased().hasSuffix(".png")
        }.sorted()

        var results: [[String: Any]] = []
        let group = DispatchGroup()

        for file in imageFiles {
            let imagePath = (testfilesDir as NSString).appendingPathComponent(file)
            group.enter()
            runTest(imagePath: imagePath) { result in
                results.append(result)
                group.leave()
            }
        }

        group.notify(queue: .main) {
            completion(results)
        }
    }

    /// Save results as JSON to the app's Documents directory.
    func saveResults(_ results: [[String: Any]], filename: String = "test_results.json") {
        let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        let url = docs.appendingPathComponent(filename)

        if let data = try? JSONSerialization.data(
            withJSONObject: results,
            options: [.prettyPrinted, .sortedKeys]
        ) {
            try? data.write(to: url)
            print("Results saved to: \(url.path)")
        }
    }
}
