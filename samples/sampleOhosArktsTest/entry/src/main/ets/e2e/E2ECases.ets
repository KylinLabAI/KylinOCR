// E2ECases.ets — the 13 required ArkTS E2E cases (C01–C08, C10–C12, C17, C18).
//
// Every case drives the four NAPI bridges (libcls/libdet/librec/libocr_napi.so).
// No OCR and no rotation logic lives here: rotation calls the core's
// kylin_image_rotate180 through nativeOcr.rotate180, and a missing .so is a
// hard load error (no fallback).
//
// Detail keys mirror test/e2e/golden.json exactly; the sample is the runner,
// not the oracle.

import { common } from '@kit.AbilityKit';
import { fileIo as fs } from '@kit.CoreFileKit';
import { util } from '@kit.ArkTS';

import nativeCls from 'libcls_napi.so';
import nativeDet from 'libdet_napi.so';
import nativeRec from 'librec_napi.so';
import nativeOcr from 'libocr_napi.so';

import { E2ECaseResult, E2EReport, E2EReportDocument } from './E2EReport';

const CLS_MODEL: string = 'cls/ch_ppocr_mobile_v2.0_cls.onnx';
const DET_MODEL: string = 'det/ch_PP-OCRv4_det_infer.onnx';
const REC_MODEL: string = 'rec/ch_PP-OCRv4_rec_infer.onnx';
const DICT_FILE: string = 'rec/ppocr_keys_v1.txt';

const MAX_RESULTS: number = 256;

interface Fixture {
  width: number;
  height: number;
  rgb: Uint8Array;
}

interface ModelPaths {
  cls: string;
  det: string;
  rec: string;
  dict: string;
}

interface CaseOutcome {
  detail: Object;
  passed: boolean;
  error: string;
}

interface LoadDetail {
  libraries: number;
  symbols: number;
  failures: string[];
}

interface OrientationDetail {
  orientation: number;
}

interface RecDetail {
  text: string;
  confidence: number;
}

interface FixtureDetail {
  text: string;
  blocks: number;
  avgConfidence: number;
}

interface FixtureEntry {
  name: string;
  result: FixtureDetail;
}

interface FixturesDetail {
  fixtures: FixtureEntry[];
}

interface BytesDetail {
  bytes: number;
}

interface RefusedDetail {
  ocrRefused: boolean;
  detRefused: boolean;
}

interface ReferenceBlocksDetail {
  referenceBlocks: number;
}

interface MaxTextLenDetail {
  maxTextLen: number;
}

interface DetBoundDetail {
  detCount: number;
  firstText: string;
}

interface TextDetail {
  text: string;
}

interface DetDetail {
  count: number;
  minScore: number;
  inBounds: boolean;
}

interface CountDetail {
  count: number;
}

interface CaseProducer {
  id: string;
  name: string;
  run: () => Promise<CaseOutcome>;
}

interface DetBoxLike {
  x: number[];
  y: number[];
  score: number;
}

interface RecResultLike {
  text: string;
  confidence: number;
}

interface OcrBlockLike {
  box: number[];
  text: string;
  confidence: number;
}

interface RunContext {
  models: ModelPaths;
  upright: Fixture;
  det: Fixture;
  line: Fixture;
  page: Fixture;
  pageCw180: Fixture;
  mri: Fixture;
}

/// Run every required case, write the report, and return its document.
export async function runAllCases(
  context: common.Context): Promise<E2EReportDocument> {
  const ctx: RunContext = {
    models: E2ECases.materializeModels(context),
    upright: E2ECases.readFixture(context, 'upright'),
    det: E2ECases.readFixture(context, 'det'),
    line: E2ECases.readFixture(context, 'line'),
    page: E2ECases.readFixture(context, 'page'),
    pageCw180: E2ECases.readFixture(context, 'page_cw180'),
    mri: E2ECases.readFixture(context, 'mri')
  };

  const producers: CaseProducer[] = [
    { id: 'C01', name: 'load', run: (): Promise<CaseOutcome> => E2ECases.caseC01() },
    { id: 'C02', name: 'cls upright', run: (): Promise<CaseOutcome> => E2ECases.caseOrientation(ctx, false) },
    { id: 'C03', name: 'cls inverted', run: (): Promise<CaseOutcome> => E2ECases.caseOrientation(ctx, true) },
    { id: 'C04', name: 'det', run: (): Promise<CaseOutcome> => E2ECases.caseC04(ctx) },
    { id: 'C05', name: 'rec', run: (): Promise<CaseOutcome> => E2ECases.caseC05(ctx) },
    { id: 'C06', name: 'ocr', run: (): Promise<CaseOutcome> => E2ECases.caseC06(ctx) },
    { id: 'C07', name: 'rotate180', run: (): Promise<CaseOutcome> => E2ECases.caseC07(ctx) },
    { id: 'C08', name: 'error path', run: (): Promise<CaseOutcome> => E2ECases.caseC08(ctx) },
    { id: 'C10', name: 'concurrency', run: (): Promise<CaseOutcome> => E2ECases.caseC10(ctx) },
    { id: 'C11', name: 'ABI string', run: (): Promise<CaseOutcome> => E2ECases.caseC11(ctx) },
    { id: 'C12', name: 'max bound', run: (): Promise<CaseOutcome> => E2ECases.caseC12(ctx) },
    { id: 'C17', name: 'determinism', run: (): Promise<CaseOutcome> => E2ECases.caseC17(ctx) },
    { id: 'C18', name: 'caller-buffer ownership', run: (): Promise<CaseOutcome> => E2ECases.caseC18(ctx) }
  ];

  const cases: E2ECaseResult[] = [];
  for (const producer of producers) {
    let outcome: CaseOutcome;
    try {
      outcome = await producer.run();
    } catch (error) {
      const emptyDetail: Record<string, Object> = {};
      outcome = {
        detail: emptyDetail,
        passed: false,
        error: (error as Error).message
      };
    }
    cases.push({
      id: producer.id,
      name: producer.name,
      status: outcome.passed ? 'pass' : 'fail',
      detail: outcome.detail,
      error: outcome.passed ? '' : outcome.error
    });
  }
  return await E2EReport.write(context, cases);
}

class E2ECases {

  // ------------------------------------------------------------- fixtures

  static exists(path: string): boolean {
    try {
      return fs.accessSync(path);
    } catch (error) {
      return false;
    }
  }

  static readFixture(context: common.Context, name: string): Fixture {
    const bytes: Uint8Array =
      context.resourceManager.getRawFileContentSync(`fixtures/${name}.rgb`);
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const width: number = view.getInt32(0, true);
    const height: number = view.getInt32(4, true);
    const expected: number = width * height * 3;
    if (width <= 0 || height <= 0 || bytes.byteLength < 8 + expected) {
      throw new Error(`malformed fixture: ${name}.rgb`);
    }
    return {
      width: width,
      height: height,
      rgb: bytes.slice(8, 8 + expected)
    };
  }

  /// Copy the four model files out of rawfile into the sandbox, because the
  /// ONNX Runtime session opens them by path.
  static materializeModels(context: common.Context): ModelPaths {
    const base: string = `${context.filesDir}/kylinocr-e2e/models`;
    return {
      cls: E2ECases.copyRawFile(context, `models/${CLS_MODEL}`, `${base}/${CLS_MODEL}`),
      det: E2ECases.copyRawFile(context, `models/${DET_MODEL}`, `${base}/${DET_MODEL}`),
      rec: E2ECases.copyRawFile(context, `models/${REC_MODEL}`, `${base}/${REC_MODEL}`),
      dict: E2ECases.copyRawFile(context, `models/${DICT_FILE}`, `${base}/${DICT_FILE}`)
    };
  }

  static copyRawFile(context: common.Context, rawPath: string,
                             targetPath: string): string {
    const bytes: Uint8Array =
      context.resourceManager.getRawFileContentSync(rawPath);
    const separator: number = targetPath.lastIndexOf('/');
    const directory: string = targetPath.substring(0, separator);
    if (!E2ECases.exists(directory)) {
      fs.mkdirSync(directory, true);
    }
    const file = fs.openSync(targetPath,
      fs.OpenMode.CREATE | fs.OpenMode.READ_WRITE | fs.OpenMode.TRUNC);
    try {
      fs.writeSync(file.fd, bytes.slice().buffer as ArrayBuffer);
    } finally {
      fs.closeSync(file);
    }
    return targetPath;
  }

  // ------------------------------------------------------------- helpers

  static round(value: number, digits: number): number {
    const factor: number = Math.pow(10, digits);
    return Math.round(value * factor) / factor;
  }

  static joinedText(blocks: OcrBlockLike[]): string {
    const parts: string[] = [];
    for (const block of blocks) {
      parts.push(block.text);
    }
    return parts.join('\n');
  }

  static averageConfidence(blocks: OcrBlockLike[]): number {
    if (blocks.length === 0) {
      return 0.0;
    }
    let sum: number = 0.0;
    for (const block of blocks) {
      sum += block.confidence;
    }
    return sum / blocks.length;
  }

  static recognizeWithNewEngine(
    models: ModelPaths, fixture: Fixture,
    maxResults: number): OcrBlockLike[] {
    const handle: number = nativeOcr.create(models.det, models.rec, models.dict);
    if (handle === 0) {
      throw new Error(nativeOcr.lastError());
    }
    try {
      return nativeOcr.recognize(
        handle, fixture.rgb, fixture.width, fixture.height, maxResults);
    } finally {
      nativeOcr.destroy(handle);
    }
  }

  static countSymbols(moduleName: string, target: Object,
                              names: string[], failures: string[]): number {
    const record = target as Record<string, Object>;
    let count: number = 0;
    for (const name of names) {
      if (typeof record[name] === 'function') {
        count++;
      } else {
        failures.push(`missing symbol ${name} in ${moduleName}`);
      }
    }
    return count;
  }

  // --------------------------------------------------------------- cases

  static async caseC01(): Promise<CaseOutcome> {
    const failures: string[] = [];
    let symbols: number = 0;
    symbols += E2ECases.countSymbols('libcls_napi.so', nativeCls,
      ['createCls', 'clsClassify', 'destroyCls', 'lastError'], failures);
    symbols += E2ECases.countSymbols('libdet_napi.so', nativeDet,
      ['create', 'detect', 'destroy', 'lastError'], failures);
    symbols += E2ECases.countSymbols('librec_napi.so', nativeRec,
      ['create', 'recognize', 'destroy', 'lastError'], failures);
    symbols += E2ECases.countSymbols('libocr_napi.so', nativeOcr,
      ['create', 'recognize', 'rotate180', 'destroy', 'lastError'], failures);

    const libraries: number = 4;
    const detail: LoadDetail = {
      libraries: libraries,
      symbols: symbols,
      failures: failures
    };
    const passed: boolean =
      libraries === 4 && symbols === 17 && failures.length === 0;
    return {
      detail: detail,
      passed: passed,
      error: passed ? '' : `symbols=${symbols} failures=${failures.length}`
    };
  }

  static async caseOrientation(ctx: RunContext,
                                       inverted: boolean): Promise<CaseOutcome> {
    const fixture: Fixture = inverted ? ctx.pageCw180 : ctx.page;
    const expected: number = inverted ? 1 : 0;
    const handle: number = nativeCls.createCls(ctx.models.cls);
    if (handle === 0) {
      const failed: OrientationDetail = { orientation: -1 };
      return {
        detail: failed,
        passed: false,
        error: `KylinCls creation failed: ${nativeCls.lastError()}`
      };
    }
    let orientation: number = -1;
    try {
      orientation = nativeCls.clsClassify(
        handle, fixture.rgb, fixture.width, fixture.height);
    } finally {
      nativeCls.destroyCls(handle);
    }
    const detail: OrientationDetail = { orientation: orientation };
    const passed: boolean = orientation === expected;
    return {
      detail: detail,
      passed: passed,
      error: passed ? '' : `cls reported ${orientation}, expected ${expected}`
    };
  }

  static async caseC04(ctx: RunContext): Promise<CaseOutcome> {
    const handle: number = nativeDet.create(ctx.models.det);
    if (handle === 0) {
      const failed: DetDetail = { count: 0, minScore: 1.0, inBounds: true };
      return {
        detail: failed,
        passed: false,
        error: `KylinDet creation failed: ${nativeDet.lastError()}`
      };
    }
    let boxes: DetBoxLike[] = [];
    try {
      boxes = nativeDet.detect(
        handle, ctx.det.rgb, ctx.det.width, ctx.det.height, MAX_RESULTS);
    } finally {
      nativeDet.destroy(handle);
    }
    const count: number = boxes.length;
    let minScore: number = 1.0;
    let inBounds: boolean = true;
    for (let i: number = 0; i < count; i++) {
      const box: DetBoxLike = boxes[i];
      if (box.score < minScore) {
        minScore = box.score;
      }
      for (let corner: number = 0; corner < 4; corner++) {
        if (box.x[corner] < 0 || box.x[corner] > ctx.det.width ||
          box.y[corner] < 0 || box.y[corner] > ctx.det.height) {
          inBounds = false;
        }
      }
    }
    const detail: DetDetail = {
      count: count,
      minScore: E2ECases.round(minScore, 4),
      inBounds: inBounds
    };
    const passed: boolean = count >= 1 && inBounds && minScore >= 0.5;
    return {
      detail: detail,
      passed: passed,
      error: passed ? '' :
        `det: count=${count} minScore=${minScore} inBounds=${inBounds}`
    };
  }

  static async caseC05(ctx: RunContext): Promise<CaseOutcome> {
    const handle: number = nativeRec.create(ctx.models.rec, ctx.models.dict);
    if (handle === 0) {
      const failed: RecDetail = { text: '', confidence: 0.0 };
      return {
        detail: failed,
        passed: false,
        error: `KylinRec creation failed: ${nativeRec.lastError()}`
      };
    }
    let result: RecResultLike = { text: '', confidence: 0.0 };
    try {
      result = nativeRec.recognize(
        handle, ctx.line.rgb, ctx.line.width, ctx.line.height);
    } finally {
      nativeRec.destroy(handle);
    }
    const detail: RecDetail = {
      text: result.text,
      confidence: E2ECases.round(result.confidence, 4)
    };
    const passed: boolean = result.text.length > 0 && result.confidence >= 0.5;
    return {
      detail: detail,
      passed: passed,
      error: passed ? '' : 'rec returned empty text or low confidence'
    };
  }

  static async caseC06(ctx: RunContext): Promise<CaseOutcome> {
    const handle: number =
      nativeOcr.create(ctx.models.det, ctx.models.rec, ctx.models.dict);
    if (handle === 0) {
      const emptyFixtures: FixtureEntry[] = [];
      const failed: FixturesDetail = { fixtures: emptyFixtures };
      return {
        detail: failed,
        passed: false,
        error: `KylinOcr creation failed: ${nativeOcr.lastError()}`
      };
    }

    const names: string[] = ['det', 'page', 'mri'];
    const inputs: Fixture[] = [ctx.det, ctx.page, ctx.mri];
    const fixtures: FixtureEntry[] = [];
    let firstError: string = '';
    try {
      for (let i = 0; i < names.length; i++) {
        const fixture: Fixture = inputs[i];
        const blocks: OcrBlockLike[] = nativeOcr.recognize(
          handle, fixture.rgb, fixture.width, fixture.height, MAX_RESULTS);
        const text: string = E2ECases.joinedText(blocks);
        fixtures.push({
          name: names[i],
          result: {
            text: text,
            blocks: blocks.length,
            avgConfidence: E2ECases.round(
              E2ECases.averageConfidence(blocks), 4)
          }
        });
        if (blocks.length < 1 && firstError.length === 0) {
          firstError = `${names[i]}: no blocks`;
        }
      }
    } finally {
      nativeOcr.destroy(handle);
    }

    const detail: FixturesDetail = { fixtures: fixtures };
    const passed: boolean = firstError.length === 0;
    return {
      detail: detail,
      passed: passed,
      error: passed ? '' : firstError
    };
  }

  static async caseC07(ctx: RunContext): Promise<CaseOutcome> {
    const source: Fixture = ctx.upright;
    const rotated: Uint8Array =
      nativeOcr.rotate180(source.rgb, source.width, source.height);
    const roundTripped: Uint8Array =
      nativeOcr.rotate180(rotated, source.width, source.height);

    let passed: boolean = rotated.length === source.rgb.length &&
      roundTripped.length === source.rgb.length;
    if (passed) {
      // Direct contract check: 180° rotation swaps the first and last pixels
      // (RGB triplets). The full transform stays in the core.
      const last: number = source.rgb.length - 3;
      passed = rotated[0] === source.rgb[last] &&
        rotated[1] === source.rgb[last + 1] &&
        rotated[2] === source.rgb[last + 2] &&
        rotated[last] === source.rgb[0] &&
        rotated[last + 1] === source.rgb[1] &&
        rotated[last + 2] === source.rgb[2];
    }
    if (passed) {
      for (let i = 0; i < source.rgb.length; i++) {
        if (roundTripped[i] !== source.rgb[i]) {
          passed = false;
          break;
        }
      }
    }

    const detail: BytesDetail = { bytes: source.rgb.length };
    return {
      detail: detail,
      passed: passed,
      error: passed ? '' : 'rotate180 output does not round-trip'
    };
  }

  static async caseC08(ctx: RunContext): Promise<CaseOutcome> {
    const ocrHandle: number = nativeOcr.create(
      `${ctx.models.det}.missing`, `${ctx.models.rec}.missing`,
      `${ctx.models.dict}.missing`);
    const ocrRefused: boolean = ocrHandle === 0;
    const ocrError: string = nativeOcr.lastError();
    if (ocrHandle !== 0) {
      nativeOcr.destroy(ocrHandle);
    }

    const detHandle: number = nativeDet.create(`${ctx.models.det}.missing`);
    const detRefused: boolean = detHandle === 0;
    const detError: string = nativeDet.lastError();
    if (detHandle !== 0) {
      nativeDet.destroy(detHandle);
    }

    const detail: RefusedDetail = {
      ocrRefused: ocrRefused,
      detRefused: detRefused
    };
    const passed: boolean = ocrRefused && detRefused &&
      ocrError.length > 0 && detError.length > 0;
    return {
      detail: detail,
      passed: passed,
      error: passed ? '' : 'invalid model paths did not fail with a message'
    };
  }

  static async caseC10(ctx: RunContext): Promise<CaseOutcome> {
    let reference: OcrBlockLike[] = [];
    try {
      reference = E2ECases.recognizeWithNewEngine(
        ctx.models, ctx.page, MAX_RESULTS);
    } catch (error) {
      const failed: ReferenceBlocksDetail = { referenceBlocks: 0 };
      return {
        detail: failed,
        passed: false,
        error: `reference engine failed: ${(error as Error).message}`
      };
    }

    // ArkTS runs ArkUI work on one thread; four independent engines are
    // exercised concurrently at the promise level so the case proves engine
    // independence and result stability rather than OS-level parallelism.
    const workers: Promise<OcrBlockLike[]>[] = [];
    for (let i = 0; i < 4; i++) {
      workers.push(Promise.resolve().then((): OcrBlockLike[] => {
        return E2ECases.recognizeWithNewEngine(
          ctx.models, ctx.page, MAX_RESULTS);
      }));
    }

    let ok: boolean = reference.length > 0;
    let firstError: string = ok ? '' : 'reference recognize produced no blocks';
    try {
      const results: OcrBlockLike[][] = await Promise.all(workers);
      const referenceText: string = E2ECases.joinedText(reference);
      for (const sample of results) {
        if (sample.length !== reference.length ||
            E2ECases.joinedText(sample) !== referenceText) {
          ok = false;
          if (firstError.length === 0) {
            firstError = 'worker result differs from the reference';
          }
        }
      }
    } catch (error) {
      ok = false;
      firstError = (error as Error).message;
    }

    const detail: ReferenceBlocksDetail = {
      referenceBlocks: reference.length
    };
    return {
      detail: detail,
      passed: ok,
      error: ok ? '' : firstError
    };
  }

  static async caseC11(ctx: RunContext): Promise<CaseOutcome> {
    let blocks: OcrBlockLike[] = [];
    try {
      blocks = E2ECases.recognizeWithNewEngine(
        ctx.models, ctx.page, 64);
    } catch (error) {
      const failed: MaxTextLenDetail = { maxTextLen: 0 };
      return {
        detail: failed,
        passed: false,
        error: (error as Error).message
      };
    }

    const encoder: util.TextEncoder = new util.TextEncoder();
    let maxTextLen: number = 0;
    for (const block of blocks) {
      const bytes: number = encoder.encodeInto(block.text).length;
      if (bytes > maxTextLen) {
        maxTextLen = bytes;
      }
    }
    const detail: MaxTextLenDetail = { maxTextLen: maxTextLen };
    const passed: boolean = maxTextLen > 0 && maxTextLen <= 1023;
    return {
      detail: detail,
      passed: passed,
      error: passed ? '' : 'no text or text beyond the 1023-byte cap'
    };
  }

  static async caseC12(ctx: RunContext): Promise<CaseOutcome> {
    const detHandle: number = nativeDet.create(ctx.models.det);
    if (detHandle === 0) {
      const failed: DetBoundDetail = { detCount: -1, firstText: '' };
      return {
        detail: failed,
        passed: false,
        error: `KylinDet creation failed: ${nativeDet.lastError()}`
      };
    }
    let detCount: number = -1;
    try {
      const boxes: DetBoxLike[] = nativeDet.detect(
        detHandle, ctx.det.rgb, ctx.det.width, ctx.det.height, 1);
      detCount = boxes.length;
    } finally {
      nativeDet.destroy(detHandle);
    }

    let ocrCount: number = -1;
    let firstText: string = '';
    try {
      const blocks: OcrBlockLike[] = E2ECases.recognizeWithNewEngine(
        ctx.models, ctx.det, 1);
      ocrCount = blocks.length;
      firstText = blocks.length > 0 ? blocks[0].text : '';
    } catch (error) {
      const failed: DetBoundDetail = { detCount: detCount, firstText: '' };
      return {
        detail: failed,
        passed: false,
        error: (error as Error).message
      };
    }

    const detail: DetBoundDetail = {
      detCount: detCount,
      firstText: firstText
    };
    const passed: boolean =
      detCount <= 1 && ocrCount <= 1 && firstText.length > 0;
    return {
      detail: detail,
      passed: passed,
      error: passed ? '' : 'a max_* bound was exceeded'
    };
  }

  static async caseC17(ctx: RunContext): Promise<CaseOutcome> {
    let reference: OcrBlockLike[] = [];
    try {
      reference = E2ECases.recognizeWithNewEngine(
        ctx.models, ctx.page, MAX_RESULTS);
    } catch (error) {
      const failed: TextDetail = { text: '' };
      return {
        detail: failed,
        passed: false,
        error: (error as Error).message
      };
    }

    const referenceText: string = E2ECases.joinedText(reference);
    let mismatches: number = reference.length > 0 ? 0 : 1;
    for (let iteration = 0; iteration < 3; iteration++) {
      const sample: OcrBlockLike[] = E2ECases.recognizeWithNewEngine(
        ctx.models, ctx.page, MAX_RESULTS);
      if (sample.length !== reference.length ||
          E2ECases.joinedText(sample) !== referenceText) {
        mismatches++;
        continue;
      }
      for (let i = 0; i < sample.length; i++) {
        if (Math.abs(sample[i].confidence - reference[i].confidence) > 1e-3) {
          mismatches++;
          break;
        }
      }
    }

    const detail: TextDetail = { text: referenceText };
    const passed: boolean = mismatches === 0;
    return {
      detail: detail,
      passed: passed,
      error: passed ? '' : 'repeated runs diverged'
    };
  }

  static async caseC18(ctx: RunContext): Promise<CaseOutcome> {
    let count: number = -1;
    let fullCount: number = -1;
    try {
      const capped: OcrBlockLike[] = E2ECases.recognizeWithNewEngine(
        ctx.models, ctx.page, 3);
      count = capped.length;
      const full: OcrBlockLike[] = E2ECases.recognizeWithNewEngine(
        ctx.models, ctx.page, MAX_RESULTS);
      fullCount = full.length;
    } catch (error) {
      const failed: CountDetail = { count: -1 };
      return {
        detail: failed,
        passed: false,
        error: (error as Error).message
      };
    }

    const detail: CountDetail = { count: count };
    const passed: boolean = count > 0 && count <= 3 && fullCount > count;
    return {
      detail: detail,
      passed: passed,
      error: passed ? '' : 'maxResults=3 did not truncate a larger result set'
    };
  }
}
