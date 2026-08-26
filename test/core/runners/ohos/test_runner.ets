// test_runner.ets — unified test runner for HarmonyOS (鸿蒙).
//
// Calls SanCaskOcrCore (our engine), NOT Core Vision directly.
// This verifies that OUR HarmonyOS engine code works correctly.
//
// IMPORTANT: HarmonyOS cannot run standalone command-line executables.
// This file is compiled into a HarmonyOS test module (Hypium UI test)
// that runs on a device or emulator:
//   1. Add core/native/ohos/src/main/ets/SanCaskOcrCore.ets to the
//      test module's source set (or reference via ohpm dependency)
//   2. Add this file to the test module's ets Pages
//   3. Add test images to the test module's resources/rawfile/
//      (copy from test/testfiles/)
//   4. Run: hvigorw assembleHap + hdc install + hdc test
//
// The JSON output schema is identical to other platforms
// (platform/engine/latency_ms/blocks/text/etc.).

import { SanCaskOcrCore } from '../../core/native/ohos/src/main/ets/SanCaskOcrCore';
import { image } from '@kit.ImageKit';
import { fileIo } from '@kit.CoreFileKit';

const TAG = 'OhosTestRunner';

/// HarmonyOS test runner — runs on-device via instrumented tests.
///
/// Usage from a test case:
///   const runner = new OhosTestRunner();
///   const results = await runner.runAllTests(testfilesDir);
///   // results: Array<Object> — one per test image
export class OhosTestRunner {

  /// Run OCR on a single image and return a JSON-compatible result object.
  async runTest(imagePath: string): Promise<Record<string, Object>> {
    // Load image dimensions
    const file = fileIo.openSync(imagePath, fileIo.OpenMode.READ_ONLY);
    const imageSource = image.createImageSource(file.fd);
    const imageInfo = await imageSource.getImageInfo();
    const imageWidth = imageInfo.size.width;
    const imageHeight = imageInfo.size.height;

    // --- Call OUR engine, not Core Vision directly ---
    const core = new SanCaskOcrCore();
    const startTime = Date.now();

    try {
      const blocks = await core.recognize(imagePath);
      const latencyMs = Date.now() - startTime;

      // Sort blocks by bbox y1 (top), then x1 (left)
      const sorted = blocks.sort((a: Map<string, Object>, b: Map<string, Object>) => {
        const bboxA = a.get('bbox') as number[];
        const bboxB = b.get('bbox') as number[];
        const ay = bboxA[1] ?? 0;
        const by = bboxB[1] ?? 0;
        if (Math.abs(ay - by) > 5) return ay - by;
        const ax = bboxA[0] ?? 0;
        const bx = bboxB[0] ?? 0;
        return ax - bx;
      });

      const confidences: number[] = sorted.map((b: Map<string, Object>) =>
        (b.get('confidence') as number) ?? 0
      );
      const textLines: string[] = sorted.map((b: Map<string, Object>) =>
        (b.get('text') as string) ?? ''
      );
      const blockCount = confidences.length;
      const minConf = blockCount > 0 ? Math.min(...confidences) : 0;
      const maxConf = blockCount > 0 ? Math.max(...confidences) : 0;
      const avgConf = blockCount > 0
        ? confidences.reduce((s: number, c: number) => s + c, 0) / blockCount
        : 0;

      return {
        platform: 'HarmonyOS',
        engine: 'SanCaskOcrCore',
        image_path: imagePath,
        image_width: imageWidth,
        image_height: imageHeight,
        latency_ms: latencyMs,
        blocks: blockCount,
        min_conf: minConf,
        max_conf: maxConf,
        avg_conf: avgConf,
        text: textLines.join('\n'),
      } as Record<string, Object>;
    } catch (e) {
      const error = e as Error;
      return { error: `SanCaskOcrCore failed: ${error.message}` } as Record<string, Object>;
    } finally {
      imageSource.release();
      fileIo.closeSync(file);
    }
  }

  /// Run OCR on all test images in the given directory.
  async runAllTests(testfilesDir: string): Promise<Array<Record<string, Object>>> {
    const dir = fileIo.opendirSync(testfilesDir);
    if (!dir) return [];

    const results: Array<Record<string, Object>> = [];
    let entry: fileIo.Dirent | null;

    while ((entry = dir.readSync()) !== null) {
      const name = entry.name;
      const lower = name.toLowerCase();
      if (lower.endsWith('.jpg') || lower.endsWith('.jpeg') || lower.endsWith('.png')) {
        const imagePath = `${testfilesDir}/${name}`;
        const result = await this.runTest(imagePath);
        results.push(result);
      }
    }
    dir.closeSync();

    return results;
  }
}
