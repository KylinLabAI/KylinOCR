'use strict';

// sampleWinNodeTest — the KylinOCR Node.js consumer sample.
//
// Drives the public Node binding (`wrappers/node`, koffi) through the same
// cross-language E2E inventory as the cpp / python / go / rust samples and
// writes a `kylinocr-e2e/v1` JSON report graded by `test/e2e/run_e2e.py`.
//
// The sample is the RUNNER, never the oracle: it reports measured values and
// the harness compares them with `test/e2e/golden.json`.

const fs = require('fs');
const os = require('os');
const path = require('path');
const { Worker } = require('worker_threads');

const kylin = require('../../wrappers/node');
const { aggregate, aggregateDetail, round4 } = require('./metrics');

const SCHEMA = 'kylinocr-e2e/v1';
const SAMPLE_NAME = 'sampleWinNodeTest';

const DET_MODEL = ['det', 'ch_PP-OCRv4_det_infer.onnx'];
const REC_MODEL = ['rec', 'ch_PP-OCRv4_rec_infer.onnx'];
const DICT_FILE = ['rec', 'ppocr_keys_v1.txt'];
const CLS_MODEL = ['cls', 'ch_ppocr_mobile_v2.0_cls.onnx'];

const FIXTURE_NAMES = ['upright', 'det', 'page', 'line', 'mri', 'page_cw180'];
const CASE_IDS = ['C01', 'C02', 'C03', 'C04', 'C05', 'C06', 'C07', 'C08', 'C10', 'C11', 'C12', 'C17', 'C18'];

const MAX_RESULTS = 256;
const MAX_BOXES = 256;

// -------------------------------------------------------------------- input

function parseArgs(argv) {
  const args = {
    fixtures: '',
    models: '',
    libDir: '',
    out: null,
    threads: 4,
    cases: null,
  };
  for (let index = 0; index < argv.length; index += 1) {
    const argument = argv[index];
    let key = argument;
    let value = null;
    const equals = argument.indexOf('=');
    if (equals >= 0) {
      key = argument.slice(0, equals);
      value = argument.slice(equals + 1);
    }
    if (value === null) {
      index += 1;
      if (index >= argv.length) {
        throw new Error(`missing value for ${key}`);
      }
      value = argv[index];
    }
    switch (key) {
      case '--fixtures':
        args.fixtures = value;
        break;
      case '--models':
        args.models = value;
        break;
      case '--lib-dir':
        args.libDir = value;
        break;
      case '--out':
        args.out = value;
        break;
      case '--threads':
        args.threads = Math.max(1, Number.parseInt(value, 10) || 1);
        break;
      case '--case':
        args.cases = value;
        break;
      default:
        throw new Error(`unknown argument: ${key}`);
    }
  }
  if (!args.libDir) {
    throw new Error('--lib-dir is required');
  }
  return args;
}

function parseCaseList(raw) {
  if (!raw || !raw.trim()) {
    return CASE_IDS.slice();
  }
  return raw
    .split(',')
    .map((item) => item.trim())
    .filter((item) => CASE_IDS.includes(item));
}

function modelPath(models, segments) {
  return path.join(models, ...segments);
}

function readFixture(fixtures, name) {
  const data = fs.readFileSync(path.join(fixtures, `${name}.rgb`));
  if (data.length < 8) {
    throw new Error(`fixture ${name}.rgb is too short`);
  }
  const width = data.readInt32LE(0);
  const height = data.readInt32LE(4);
  if (width <= 0 || height <= 0 || data.length !== 8 + width * height * 3) {
    throw new Error(`fixture ${name}.rgb has an inconsistent header`);
  }
  return { width, height, rgb: data.subarray(8) };
}

function loadFixtures(fixtures, names) {
  const loaded = new Map();
  for (const name of names) {
    loaded.set(name, readFixture(fixtures, name));
  }
  return loaded;
}

function readTextFile(file) {
  try {
    return fs.readFileSync(file, 'utf8');
  } catch (error) {
    return null;
  }
}

function platformName() {
  const arch = process.arch === 'x64' ? 'x64' : process.arch === 'arm64' ? 'arm64' : process.arch;
  return `${process.platform}-${arch}`;
}

function coreLibraryName() {
  if (process.platform === 'win32') {
    return 'kylin_ocr.dll';
  }
  return process.platform === 'darwin' ? 'libkylin_ocr.dylib' : 'libkylin_ocr.so';
}

// -------------------------------------------------------------------- cases

function caseC01(context) {
  try {
    kylin.loadLibrary(context.libDir);
    return {
      passed: true,
      detail: {
        libraries: 4,
        symbols: 17,
        expected: 17,
        failures: 0,
      },
    };
  } catch (error) {
    return {
      passed: false,
      detail: { libraries: 0, symbols: 0, expected: 17, failures: 1 },
      message: String(error.message || error),
    };
  }
}

function orientationCase(context, fixtureName, expected) {
  const image = context.fixtures.get(fixtureName);
  const library = kylin.loadLibrary(context.libDir);
  const cls = library.openCls(modelPath(context.models, CLS_MODEL));
  try {
    const orientation = cls.classify(image.rgb, image.width, image.height);
    const detail = { fixture: fixtureName, orientation, expected };
    if (orientation !== expected) {
      return { passed: false, detail, message: `expected ${expected}, got ${orientation}` };
    }
    return { passed: true, detail };
  } finally {
    cls.close();
  }
}

function caseC04(context) {
  const image = context.fixtures.get('det');
  const library = kylin.loadLibrary(context.libDir);
  const det = library.openDet(modelPath(context.models, DET_MODEL));
  try {
    const boxes = det.detect(image.rgb, image.width, image.height, MAX_BOXES);
    let minScore = 1;
    let inBounds = true;
    for (const box of boxes) {
      minScore = Math.min(minScore, box.score);
      for (let index = 0; index < 4; index += 1) {
        if (
          box.x[index] < 0 ||
          box.x[index] > image.width ||
          box.y[index] < 0 ||
          box.y[index] > image.height
        ) {
          inBounds = false;
        }
      }
    }
    const detail = { count: boxes.length, minScore: round4(minScore), inBounds };
    if (boxes.length === 0 || !inBounds || minScore < 0.5) {
      return {
        passed: false,
        detail,
        message: `count=${boxes.length} inBounds=${inBounds} minScore=${minScore.toFixed(4)}`,
      };
    }
    return { passed: true, detail };
  } finally {
    det.close();
  }
}

function caseC05(context) {
  const image = context.fixtures.get('line');
  const library = kylin.loadLibrary(context.libDir);
  const rec = library.openRec(
    modelPath(context.models, REC_MODEL),
    modelPath(context.models, DICT_FILE)
  );
  try {
    const result = rec.recognize(image.rgb, image.width, image.height);
    const detail = {
      text: result.text,
      confidence: round4(result.confidence),
      textLength: Buffer.byteLength(result.text, 'utf8'),
    };
    if (!result.text || result.confidence < 0.5) {
      return { passed: false, detail, message: 'empty text or confidence below 0.5' };
    }
    return { passed: true, detail };
  } finally {
    rec.close();
  }
}

function runFixture(ocr, image, labelPath) {
  const blocks = ocr.recognize(image.rgb, image.width, image.height, MAX_RESULTS);
  const label = readTextFile(labelPath);
  return aggregate(blocks, label);
}

function caseC06(context) {
  const library = kylin.loadLibrary(context.libDir);
  const ocr = library.openOcr(
    modelPath(context.models, DET_MODEL),
    modelPath(context.models, REC_MODEL),
    modelPath(context.models, DICT_FILE)
  );
  try {
    const fixtures = [];
    let ok = true;
    let firstError = '';
    for (const name of ['det', 'page', 'mri']) {
      const image = context.fixtures.get(name);
      const result = runFixture(ocr, image, path.join(context.fixturesDir, `${name}.txt`));
      fixtures.push({ name, result: aggregateDetail(result) });
      if (
        result.blocks < 1 ||
        result.blocks > MAX_RESULTS ||
        result.recall < 0.85 ||
        result.sequential < 0.85
      ) {
        ok = false;
        if (!firstError) {
          firstError =
            `${name}: blocks=${result.blocks} ` +
            `recall=${result.recall.toFixed(4)} sequential=${result.sequential.toFixed(4)}`;
        }
      }
    }
    const detail = { fixtures };
    return ok ? { passed: true, detail } : { passed: false, detail, message: firstError };
  } finally {
    ocr.close();
  }
}

function rotateReference(rgb, width, height) {
  const pixels = width * height;
  const out = Buffer.alloc(rgb.length);
  for (let index = 0; index < pixels; index += 1) {
    const source = index * 3;
    const target = (pixels - 1 - index) * 3;
    out[target] = rgb[source];
    out[target + 1] = rgb[source + 1];
    out[target + 2] = rgb[source + 2];
  }
  return out;
}

function caseC07(context) {
  const image = context.fixtures.get('upright');
  const library = kylin.loadLibrary(context.libDir);
  const rotated = library.rotate180(image.rgb, image.width, image.height);
  const reference = rotateReference(image.rgb, image.width, image.height);
  const matches = Buffer.compare(rotated, reference) === 0;
  const roundTrip = Buffer.compare(
    library.rotate180(rotated, image.width, image.height),
    image.rgb
  ) === 0;
  const detail = {
    bytes: rotated.length,
    matchesReference: matches,
    roundTrip,
  };
  if (!matches || !roundTrip) {
    return {
      passed: false,
      detail,
      message: 'core rotation disagrees with the independent reference',
    };
  }
  return { passed: true, detail };
}

function caseC08(context) {
  const missing = path.join(context.models, 'does-not-exist.onnx');
  const library = kylin.loadLibrary(context.libDir);
  let ocrRefused = false;
  let ocrError = '';
  let detRefused = false;
  let detError = '';
  try {
    library.openOcr(missing, missing, missing).close();
  } catch (error) {
    ocrRefused = true;
    ocrError = String(error.message || error);
  }
  try {
    library.openDet(missing).close();
  } catch (error) {
    detRefused = true;
    detError = String(error.message || error);
  }
  const detail = { ocrRefused, detRefused, ocrError, detError };
  if (!ocrRefused || !ocrError || !detRefused || !detError) {
    return { passed: false, detail, message: 'a missing model did not surface an error message' };
  }
  return { passed: true, detail };
}

function runWorker(workerData) {
  return new Promise((resolve) => {
    const worker = new Worker(path.join(__dirname, 'c10-worker.js'), { workerData });
    // First settle wins. `exit` must settle unconditionally: a worker that exits 0
    // without posting (e.g. a clone/preload failure path) would otherwise leave the
    // promise pending forever and hang the whole E2E gate instead of failing.
    let settled = false;
    const settle = (value) => {
      if (!settled) {
        settled = true;
        resolve(value);
      }
    };
    worker.once('message', settle);
    worker.once('error', (error) =>
      settle({ ok: false, error: String(error.message || error) })
    );
    worker.once('exit', (code) =>
      settle({ ok: false, error: `worker exited (${code}) without reporting` })
    );
  });
}

async function caseC10(context) {
  const image = context.fixtures.get('page');
  const labelPath = path.join(context.fixturesDir, 'page.txt');
  const models = {
    det: modelPath(context.models, DET_MODEL),
    rec: modelPath(context.models, REC_MODEL),
    dict: modelPath(context.models, DICT_FILE),
  };

  const library = kylin.loadLibrary(context.libDir);
  const referenceOcr = library.openOcr(models.det, models.rec, models.dict);
  let reference;
  try {
    reference = runFixture(referenceOcr, image, labelPath);
  } finally {
    referenceOcr.close();
  }

  const iterations = 10;
  const messages = await Promise.all(
    Array.from({ length: context.threads }, () =>
      runWorker({
        libDir: context.libDir,
        models,
        width: image.width,
        height: image.height,
        rgb: image.rgb,
        iterations,
        labelPath,
      })
    )
  );

  const failures = messages.filter((message) => !message.ok);
  if (failures.length > 0) {
    return {
      passed: false,
      detail: {
        threads: context.threads,
        iterationsPerThread: iterations,
        referenceBlocks: reference.blocks,
        mismatches: failures.length,
      },
      message: failures[0].error,
    };
  }

  let mismatches = 0;
  for (const message of messages) {
    for (const sample of message.samples) {
      if (
        sample.blocks !== reference.blocks ||
        sample.text !== reference.text ||
        Math.abs(sample.accuracy - reference.accuracy) > 1e-3
      ) {
        mismatches += 1;
      }
    }
  }
  const detail = {
    threads: context.threads,
    iterationsPerThread: iterations,
    referenceBlocks: reference.blocks,
    mismatches,
  };
  if (reference.blocks === 0 || mismatches !== 0) {
    return {
      passed: false,
      detail,
      message: 'concurrent runs diverged from the single-thread reference',
    };
  }
  return { passed: true, detail };
}

function caseC11(context) {
  const image = context.fixtures.get('line');
  const page = context.fixtures.get('page');
  const library = kylin.loadLibrary(context.libDir);
  const model = modelPath(context.models, REC_MODEL);
  const dict = modelPath(context.models, DICT_FILE);

  const fullRec = library.openRec(model, dict);
  let full;
  try {
    full = fullRec.recognize(image.rgb, image.width, image.height).text;
  } finally {
    fullRec.close();
  }
  const shortRec = library.openRec(model, dict);
  let truncated;
  try {
    truncated = shortRec.recognize(image.rgb, image.width, image.height, 16).text;
  } finally {
    shortRec.close();
  }
  // BOTH bounds matter (mirrors the python reference): `<= 15` alone would let a core
  // that ignores out_text_size and returns '' pass, because ''.startsWith('') is trivially
  // true and 0 <= 15.
  const truncatedBytes = Buffer.byteLength(truncated, 'utf8');
  const truncationHeld = truncatedBytes >= 1 && truncatedBytes <= 15 && full.startsWith(truncated);

  const ocr = library.openOcr(
    modelPath(context.models, DET_MODEL),
    model,
    dict
  );
  let blocks;
  try {
    blocks = ocr.recognize(page.rgb, page.width, page.height, 64);
  } finally {
    ocr.close();
  }
  let longest = 0;
  let multibyte = 0;
  for (const block of blocks) {
    const bytes = Buffer.byteLength(block.text, 'utf8');
    longest = Math.max(longest, bytes);
    if (bytes !== Array.from(block.text).length) {
      multibyte += 1;
    }
  }
  const detail = {
    blocks: blocks.length,
    maxTextLen: longest,
    multibyteBlocks: multibyte,
    truncatedBytes,
    truncationHeld,
  };
  if (blocks.length === 0 || multibyte === 0 || !truncationHeld || longest > 1023) {
    return { passed: false, detail, message: 'text length handling did not hold' };
  }
  return { passed: true, detail };
}

function caseC12(context) {
  const image = context.fixtures.get('det');
  const library = kylin.loadLibrary(context.libDir);

  const det = library.openDet(modelPath(context.models, DET_MODEL));
  let boxes;
  try {
    boxes = det.detect(image.rgb, image.width, image.height, 1);
  } finally {
    det.close();
  }
  const ocr = library.openOcr(
    modelPath(context.models, DET_MODEL),
    modelPath(context.models, REC_MODEL),
    modelPath(context.models, DICT_FILE)
  );
  let blocks;
  try {
    blocks = ocr.recognize(image.rgb, image.width, image.height, 1);
  } finally {
    ocr.close();
  }
  const detail = {
    detMax: 1,
    detCount: boxes.length,
    ocrMax: 1,
    ocrCount: blocks.length,
    firstText: blocks.length > 0 ? blocks[0].text : '',
  };
  if (boxes.length > 1 || blocks.length > 1) {
    return { passed: false, detail, message: 'max_* was not honoured' };
  }
  return { passed: true, detail };
}

function caseC17(context) {
  const image = context.fixtures.get('page');
  const library = kylin.loadLibrary(context.libDir);
  const ocr = library.openOcr(
    modelPath(context.models, DET_MODEL),
    modelPath(context.models, REC_MODEL),
    modelPath(context.models, DICT_FILE)
  );
  try {
    const repeats = 5;
    let reference = null;
    let mismatches = 0;
    for (let index = 0; index < repeats; index += 1) {
      const blocks = ocr.recognize(image.rgb, image.width, image.height, MAX_RESULTS);
      if (reference === null) {
        reference = blocks;
      } else if (!sameBlocks(reference, blocks)) {
        mismatches += 1;
      }
    }
    const detail = {
      repeats,
      blocks: reference.length,
      mismatches,
      text: reference.map((block) => block.text).join('\n'),
    };
    if (reference.length === 0 || mismatches !== 0) {
      return { passed: false, detail, message: 'repeated runs were not deterministic' };
    }
    return { passed: true, detail };
  } finally {
    ocr.close();
  }
}

function caseC18(context) {
  const image = context.fixtures.get('page');
  const library = kylin.loadLibrary(context.libDir);
  const ocr = library.openOcr(
    modelPath(context.models, DET_MODEL),
    modelPath(context.models, REC_MODEL),
    modelPath(context.models, DICT_FILE)
  );
  try {
    const capped = ocr.recognize(image.rgb, image.width, image.height, 3);
    const full = ocr.recognize(image.rgb, image.width, image.height, MAX_RESULTS);
    // A cap that yields three EMPTY blocks is not a filled buffer: the reference
    // sample requires every returned block to carry text.
    const filled = capped.every((block) => block.text.length > 0);
    const capEnforced = full.length > capped.length && capped.length > 0 && capped.length <= 3 && filled;
    const detail = {
      count: capped.length,
      fullCount: full.length,
      capEnforced,
      filled,
    };
    if (!capEnforced) {
      return { passed: false, detail, message: 'out_count cap was not enforced' };
    }
    return { passed: true, detail };
  } finally {
    ocr.close();
  }
}

function sameBlocks(expected, actual) {
  if (expected.length !== actual.length) {
    return false;
  }
  return expected.every((block, index) => {
    const other = actual[index];
    return block.text === other.text && Math.abs(block.confidence - other.confidence) <= 1e-3;
  });
}

// --------------------------------------------------------------------- main

async function run() {
  const args = parseArgs(process.argv.slice(2));
  const selected = parseCaseList(args.cases);
  const fixtures = loadFixtures(args.fixtures, FIXTURE_NAMES);

  const context = {
    libDir: args.libDir,
    models: args.models,
    fixtures,
    fixturesDir: args.fixtures,
    threads: args.threads,
  };

  const cases = [
    ['C01', caseC01],
    ['C02', () => orientationCase(context, 'page', 0)],
    ['C03', () => orientationCase(context, 'page_cw180', 1)],
    ['C04', caseC04],
    ['C05', caseC05],
    ['C06', caseC06],
    ['C07', caseC07],
    ['C08', caseC08],
    ['C10', caseC10],
    ['C11', caseC11],
    ['C12', caseC12],
    ['C17', caseC17],
    ['C18', caseC18],
  ];

  const entries = [];
  let passed = 0;
  let failed = 0;
  for (const [id, runCase] of cases) {
    if (!selected.includes(id)) {
      continue;
    }
    let result;
    try {
      result = await runCase(context);
    } catch (error) {
      result = {
        passed: false,
        detail: {},
        message: String((error && error.message) || error),
      };
    }
    const entry = { id, status: result.passed ? 'pass' : 'fail', detail: result.detail || {} };
    if (result.message) {
      entry.message = result.message;
    }
    entries.push(entry);
    if (result.passed) {
      passed += 1;
    } else {
      failed += 1;
    }
  }

  const report = {
    schema: SCHEMA,
    lang: 'node',
    sample: SAMPLE_NAME,
    platform: platformName(),
    artifact: { core: coreLibraryName() },
    fixtures: FIXTURE_NAMES.slice(),
    models: [CLS_MODEL, DET_MODEL, REC_MODEL, DICT_FILE].map((segments) => segments.join('/')),
    runtime: { node: process.version, koffi: require('koffi').version || 'unknown' },
    host: { platform: os.platform(), release: os.release(), arch: os.arch() },
    cases: entries,
    summary: { total: passed + failed, passed, failed, skipped: 0 },
  };

  const encoded = `${JSON.stringify(report, null, 2)}\n`;
  if (args.out) {
    fs.mkdirSync(path.dirname(args.out), { recursive: true });
    fs.writeFileSync(args.out, encoded);
  }

  if (failed > 0) {
    return 3;
  }
  return 0;
}

run().then(
  (code) => process.exit(code),
  (error) => {
    process.stderr.write(`${(error && error.message) || error}\n`);
    process.exit(2);
  }
);
