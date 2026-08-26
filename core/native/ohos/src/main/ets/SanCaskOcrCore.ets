import { textRecognitionBase, textRecognition } from '@kit.ArkTS';
import { image } from '@kit.ImageKit';
import { fileIo } from '@kit.CoreFileKit';

const TAG = 'SanCaskOcrCore';

/**
 * SanCaskOcrCore — platform-native OCR implementation for HarmonyOS NEXT.
 *
 * This is the **core** OCR module. It has NO Flutter dependency — it only
 * uses HarmonyOS Core Vision (@kit.ArkTS textRecognition). The Dart wrapper's
 * Flutter plugin calls this class via a thin binding layer.
 *
 * Other language wrappers (ArkTS SDK) can also call this class directly.
 *
 * Recognition: HarmonyOS Core Vision textRecognition with Chinese + Latin.
 *
 * ## Rotation detection strategy (optimized for ~90% upright images)
 *
 * Approximately 90% of incoming images carry zero rotational offset, so we
 * always try 0° first and only invoke rotation detection when validation
 * fails. Core Vision is a system engine (fast, low resource usage), so we
 * use multi-pass text scanning:
 *
 *   0° → CCW90° (rotate −90°) → CW90° (rotate +90°) → 180°.
 *
 * After each pass, `OcrResultValidator` checks whether the recognized text
 * has plausible reading order (header keywords at top, footer keywords at
 * bottom). The first orientation that passes validation is returned. If none
 * pass, the best-scoring result is returned as best-effort.
 *
 * The validator is a port of the labeling tool's `scoreByReadingOrder`
 * algorithm (see `bingli_label/docs/ocr-algorithm.md`): it uses Chinese
 * medical-document header/footer keyword lists and position-based scoring
 * to detect whether the OCR output has a sensible reading order. This is a
 * pure text heuristic — no AI model — and consumes negligible resources.
 *
 * PaddleOCR cls (direction classification) is NOT used on HarmonyOS NEXT
 * because Core Vision is already a cheap system engine and multi-pass
 * scanning is more accurate (cls only detects 0°/180°, while multi-pass
 * scanning detects all 4 orientations). cls is reserved for the local
 * PaddleOCR engine on Android, where multi-pass det + rec would be too
 * expensive.
 *
 * NOTE: Targets HarmonyOS NEXT only. Old HarmonyOS (1~4) lacks
 * CoreVisionKit.textRecognition (only HiAI Engine OCR), so those devices are
 * served by the Android APK build (core/native/android/SanCaskOcrCore.kt)
 * with a multi-engine fallback: HMS ML Kit → Google ML Kit → PaddleOCR.
 * HarmonyOS NEXT ships as an independent HAP.
 */
export class SanCaskOcrCore {

  /**
   * OcrResultValidator — text-based orientation validator.
   *
   * Port of the labeling tool's `scoreByReadingOrder` algorithm
   * (see `bingli_label/docs/ocr-algorithm.md`).
   *
   * At the correct orientation, medical documents have predictable structure:
   * header keywords (医院, 病历, …) appear at the TOP, and footer keywords
   * (签名, 医师, …) appear at the BOTTOM. We sort OCR blocks in reading order
   * (top-to-bottom, left-to-right) and score by checking if keywords appear
   * in their expected positions.
   *
   * This is a pure text heuristic — no AI model — and consumes negligible
   * resources.
   */
  private static readonly HEADER_KEYWORDS: string[] = [
    '医院', '病历', '报告单', '处方', '门诊',
    '住院', '体检', '医疗', '诊断', '发票',
    '收据', '费用', '证明', '申请单', '影像',
    '病理', '检验报告', '检查报告'
  ];

  private static readonly FOOTER_KEYWORDS: string[] = [
    '签名', '流水号', '医师', '审核',
    '报告日期', '报告时间', '检验日期',
    '送检', '就诊日期', '就诊时间',
    '操作者', '检验师', '打印',
    '收款人', '終款人', '交款人', '收款'
  ];

  /** Page-number pattern: line contains both "第" and "页". */
  private static isPageNumber(line: string): boolean {
    return line.includes('第') && line.includes('页');
  }

  /**
   * Sort OCR blocks in reading order: top-to-bottom, left-to-right within
   * the same row (using ~50% of average block height as row tolerance).
   */
  private static sortByReadingOrder(blocks: Array<Map<string, Object>>): Array<Map<string, Object>> {
    if (blocks.length <= 1) return blocks;

    // Compute average block height for row-grouping tolerance.
    let heightSum = 0;
    let heightCount = 0;
    for (const block of blocks) {
      const bbox = block.get('bbox') as number[];
      if (bbox && bbox.length >= 4) {
        const h = bbox[3] - bbox[1];
        if (h > 0) { heightSum += h; heightCount++; }
      }
    }
    const avgHeight = heightCount > 0 ? heightSum / heightCount : 20;
    const rowTolerance = Math.max(1, Math.floor(avgHeight * 0.5));

    return blocks.slice().sort((a, b) => {
      const aBbox = (a.get('bbox') as number[]) ?? [0, 0, 0, 0];
      const bBbox = (b.get('bbox') as number[]) ?? [0, 0, 0, 0];
      const aRow = Math.floor((aBbox[1] ?? 0) / rowTolerance);
      const bRow = Math.floor((bBbox[1] ?? 0) / rowTolerance);
      if (aRow !== bRow) return aRow - bRow;
      return (aBbox[0] ?? 0) - (bBbox[0] ?? 0);
    });
  }

  /**
   * Score OCR results by reading order.
   *
   * Higher score = more likely correct orientation. Header keywords in the
   * header zone (first 3 lines / top third) add points; footer keywords
   * there subtract points (and vice versa for the footer zone). Page numbers
   * at the bottom add points; at the top, they subtract.
   *
   * Weights: header/footer zones (first/last 3 lines) = 3x; top/bottom
   * thirds = 1x.
   */
  private static scoreBlocks(blocks: Array<Map<string, Object>>): number {
    if (blocks.length < 2) return 0;

    const sorted = SanCaskOcrCore.sortByReadingOrder(blocks);
    const lines: string[] = sorted.map(b => (b.get('text') as string) ?? '');

    let s = 0;

    // --- Header zone: first 3 lines (3x weight) ---
    const headerZone = lines.slice(0, Math.min(3, lines.length));
    for (const line of headerZone) {
      for (const kw of SanCaskOcrCore.HEADER_KEYWORDS) { if (line.includes(kw)) s += 3; }
      for (const kw of SanCaskOcrCore.FOOTER_KEYWORDS) { if (line.includes(kw)) s -= 3; }
      if (SanCaskOcrCore.isPageNumber(line)) s -= 3;
    }

    // --- Footer zone: last 3 lines (3x weight) ---
    const footerZone = lines.slice(-Math.min(3, lines.length));
    for (const line of footerZone) {
      for (const kw of SanCaskOcrCore.FOOTER_KEYWORDS) { if (line.includes(kw)) s += 3; }
      for (const kw of SanCaskOcrCore.HEADER_KEYWORDS) { if (line.includes(kw)) s -= 3; }
      if (SanCaskOcrCore.isPageNumber(line)) s += 3;
    }

    // --- Top third (1x weight, supporting signal) ---
    const third = Math.max(1, Math.floor(lines.length / 3));
    const topLines = lines.slice(0, third);
    for (const line of topLines) {
      for (const kw of SanCaskOcrCore.HEADER_KEYWORDS) { if (line.includes(kw)) s += 1; }
      for (const kw of SanCaskOcrCore.FOOTER_KEYWORDS) { if (line.includes(kw)) s -= 1; }
      if (SanCaskOcrCore.isPageNumber(line)) s -= 1;
    }

    // --- Bottom third (1x weight, supporting signal) ---
    const bottomLines = lines.slice(-third);
    for (const line of bottomLines) {
      for (const kw of SanCaskOcrCore.FOOTER_KEYWORDS) { if (line.includes(kw)) s += 1; }
      for (const kw of SanCaskOcrCore.HEADER_KEYWORDS) { if (line.includes(kw)) s -= 1; }
      if (SanCaskOcrCore.isPageNumber(line)) s += 1;
    }

    return s;
  }

  /**
   * Check whether OCR results indicate a correct orientation.
   *
   * - Empty results → invalid (likely wrong rotation or blank image).
   * - Score > 0 → valid (header/footer keywords in expected positions).
   * - Score < 0 → invalid (keywords in wrong positions → rotated).
   * - Score == 0 → ambiguous; fall back to text quality: if we got enough
   *   recognizable Chinese characters, assume correct.
   */
  private static isValid(blocks: Array<Map<string, Object>>): boolean {
    if (blocks.length === 0) return false;
    const s = SanCaskOcrCore.scoreBlocks(blocks);
    if (s > 0) return true;
    if (s < 0) return false;
    // Score == 0: no keywords found — check text quality.
    let totalText = '';
    for (const b of blocks) { totalText += (b.get('text') as string) ?? ''; }
    let chineseCount = 0;
    for (const ch of totalText) {
      const code = ch.charCodeAt(0);
      if (code >= 0x4e00 && code <= 0x9fff) chineseCount++;
    }
    return chineseCount >= 5;
  }

  // Rotation angles to try (in order) for multi-pass scanning.
  // 0° is tried first because ~90% of images are upright.
  // CCW90° (rotate −90) tests images rotated CW90°.
  // CW90°  (rotate +90) tests images rotated CCW90°.
  // 180°   tests upside-down images.
  private static readonly ROTATION_ANGLES: number[] = [0, -90, 90, 180];

  /**
   * Recognize text in an image file.
   *
   * Uses multi-pass rotation scanning: tries 0° → CCW90° → CW90° → 180°,
   * validating each pass with `OcrResultValidator`. The first orientation
   * that passes validation is returned. If none pass, the best-scoring
   * result is returned as best-effort.
   *
   * @param imagePath File path to the image (sandbox or cache path).
   * @returns Promise resolving to an array of result maps. Each map has:
   *          - "text":       string
   *          - "bbox":       number[] = [x1, y1, x2, y2]
   *          - "confidence": number
   * @throws Error if the image cannot be loaded or recognition fails.
   */
  async recognize(imagePath: string): Promise<Array<Map<string, Object>>> {
    const file = fileIo.openSync(imagePath, fileIo.OpenMode.READ_ONLY);
    const imageSource = image.createImageSource(file.fd);

    let bestBlocks: Array<Map<string, Object>> | null = null;
    let bestScore = -Infinity;

    // --- Multi-pass rotation scanning ---
    // Create a fresh PixelMap for each pass because PixelMap.rotate() is
    // in-place (compounds if reused). Re-decoding is cheap vs. OCR cost.
    for (const angle of SanCaskOcrCore.ROTATION_ANGLES) {
      let pixelMap: image.PixelMap | null = null;
      try {
        pixelMap = await imageSource.createPixelMap();

        // Rotate in-place for this pass (0° = no rotation).
        if (angle !== 0) {
          // PixelMap.rotate() rotates clockwise; convert negative to positive.
          const positiveDegrees = ((angle % 360) + 360) % 360;
          await pixelMap.rotate(positiveDegrees);
        }

        const blocks = await this.runCoreVisionOcr(pixelMap);
        const s = SanCaskOcrCore.scoreBlocks(blocks);
        if (s > bestScore) {
          bestScore = s;
          bestBlocks = blocks;
        }
        if (SanCaskOcrCore.isValid(blocks)) {
          // Valid orientation found — return immediately.
          pixelMap.release();
          imageSource.release();
          fileIo.closeSync(file);
          return blocks;
        }
      } catch (e) {
        // This rotation's OCR failed — try the next angle.
      } finally {
        if (pixelMap !== null) {
          try { pixelMap.release(); } catch (e) {}
        }
      }
    }

    // All rotations tried, none clearly valid.
    imageSource.release();
    fileIo.closeSync(file);

    if (bestBlocks !== null && bestBlocks.length > 0) {
      return bestBlocks;
    }
    throw new Error('All rotations produced no valid results');
  }

  /**
   * Run a single Core Vision OCR pass on a (possibly rotated) PixelMap.
   */
  private async runCoreVisionOcr(pixelMap: image.PixelMap): Promise<Array<Map<string, Object>>> {
    const visionInfo: textRecognitionBase.VisionInfo = {
      pixelMap: pixelMap
    };

    const textInfo = await textRecognition.recognizeText(visionInfo);

    const blocks: Array<Map<string, Object>> = [];
    if (textInfo && textInfo.textBlocks) {
      for (const block of textInfo.textBlocks) {
        for (const line of block.lineList) {
          const rect = line.boundingBox;
          const m = new Map<string, Object>();
          m.set('text', line.value);
          m.set('bbox', [rect.left, rect.top, rect.left + rect.width, rect.top + rect.height]);
          // Core Vision doesn't expose per-line confidence; report 1.0.
          m.set('confidence', 1.0);
          blocks.push(m);
        }
      }
    }
    return blocks;
  }
}
