// test_runner.swift — unified test runner for macOS.
//
// Calls SanCaskOcrCore (our engine), NOT VisionKit directly. This verifies
// that OUR engine code works correctly — if VisionKit changes behavior or
// our wrapper has a bug, this test will catch it.
//
// Output: single JSON object with both performance metrics AND recognized
// text, so the same run serves both benchmark (performance) and regression
// (accuracy) purposes:
//
//   {
//     "platform": "macOS",
//     "engine": "SanCaskOcrCore",
//     "image_path": "...",
//     "image_width": 3072,
//     "image_height": 4096,
//     "latency_ms": 2128,
//     "blocks": 25,
//     "min_conf": 0.5,
//     "max_conf": 1.0,
//     "avg_conf": 0.76,
//     "text": "line1\nline2\n..."
//   }
//
// Compile (run_test.py does this automatically):
//   swiftc -O -parse-as-library \
//     -framework Foundation -framework AppKit -framework Vision \
//     ../../core/native/macos/SanCaskOcrCore.swift \
//     test_runner.swift \
//     -o /tmp/sancask_test_runner_macos
//
// Run:
//   /tmp/sancask_test_runner_macos /path/to/image.png

import Foundation
import AppKit

@main
struct TestRunner {
    static func main() {
        let args = CommandLine.arguments
        guard args.count >= 2 else {
            FileHandle.standardError.write(
                "Usage: \(args[0]) <image-path>\n".data(using: .utf8)!
            )
            exit(1)
        }
        let imagePath = args[1]

        // Load image dimensions for the report.
        let url = URL(fileURLWithPath: imagePath)
        guard let imageData = try? Data(contentsOf: url),
              let image = NSImage(data: imageData),
              let cgImage = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
            FileHandle.standardError.write(
                "Cannot load image: \(imagePath)\n".data(using: .utf8)!
            )
            exit(2)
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
                self.outputResult(
                    blocks: blocks,
                    latencyMs: latencyMs,
                    imageWidth: cgImage.width,
                    imageHeight: cgImage.height,
                    imagePath: imagePath
                )
                exit(0)

            case .failure(let error):
                FileHandle.standardError.write(
                    "SanCaskOcrCore failed: \(error)\n".data(using: .utf8)!
                )
                exit(3)
            }
        }

        // SanCaskOcrCore dispatches completion to the main queue.
        // Start the main run loop so the completion can fire.
        dispatchMain()
    }

    static func outputResult(
        blocks: [[String: Any]],
        latencyMs: Int,
        imageWidth: Int,
        imageHeight: Int,
        imagePath: String
    ) {
        // Sort blocks by bbox y1 (top), then x1 (left) for reading order.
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
            "platform": "macOS",
            "engine": "SanCaskOcrCore",
            "image_path": imagePath,
            "image_width": imageWidth,
            "image_height": imageHeight,
            "latency_ms": latencyMs,
            "blocks": blockCount,
            "min_conf": minConf,
            "max_conf": maxConf,
            "avg_conf": avgConf,
            "text": textLines.joined(separator: "\n"),
        ]

        let json = try! JSONSerialization.data(
            withJSONObject: result,
            options: [.prettyPrinted, .sortedKeys]
        )
        print(String(data: json, encoding: .utf8)!)
    }
}
