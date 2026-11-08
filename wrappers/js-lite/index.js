'use strict';

/**
 * js-lite binding for the KylinOCR C ABI — the WASM (`wasm32`) path.
 *
 * Unlike `wrappers/node` (koffi over a native shared library), there is no native
 * addon here: this binding loads the Emscripten-built core — the `kylin_ocr.js`
 * glue plus its `kylin_ocr.wasm` — from a caller-supplied directory. Everything
 * that computes stays in the core: OCR, struct layout and 180° rotation
 * (`rotate180()` calls `kylin_image_rotate180`), and `text_len` is the
 * authoritative string length.
 *
 * THE `.wasm` IS REQUIRED. There is deliberately NO JavaScript fallback: a
 * missing glue/wasm artefact raises `KylinWasmError` with code
 * `KYLIN_WASM_MISSING`, and a core built without the expected exports raises
 * `KYLIN_WASM_SYMBOL_MISSING`. A pure-JS OCR path would silently return wrong
 * results, which is the one failure mode this SDK must never have (E2E C14).
 *
 * The wasm32 core is not produced yet (plan R-10: the core links ONNX Runtime and
 * KylinMask, and neither is available to this project as a wasm32 slice; no
 * Emscripten toolchain is provisioned either). Until it is, this package is
 * source-only: consumers can load it, but `loadLibrary()` fails loudly at the
 * missing artefacts — which is the designed behaviour, not a gap.
 *
 * Model files: the core reads model/dictionary files through the Emscripten
 * virtual filesystem, so `open*()` uploads the caller's file into MEMFS before
 * calling `kylin_*_create` with the in-FS path. That upload needs Node's `fs`;
 * the browser variant (fetch → `Module.FS.writeFile`) is deferred with the core.
 */

const fs = require('fs');
const path = require('path');

// Artefact names emitted by an Emscripten build of the combined core:
//   emcc ... -o kylin_ocr.js   ->   kylin_ocr.js + kylin_ocr.wasm
const WASM_ASSETS = Object.freeze({
  glue: 'kylin_ocr.js',
  wasm: 'kylin_ocr.wasm',
});

// ABI layout, pinned from `core/local/**/include/*.h`:
//   KylinTextBox    { float x[4]; float y[4]; float score; }              36 bytes
//   KylinOcrResult  { float box[8]; int text_len; char text[1024];
//                     float confidence; }                                1064 bytes
// Offsets are hardcoded by construction (there is no size-introspection export
// in the C ABI); `test/scripts/test_js_lite_binding.py` pins them against the
// headers so a layout change cannot land silently (drift class F-02).
const ABI = Object.freeze({
  textBoxBytes: 36,
  textBoxYOffset: 16,
  textBoxScoreOffset: 32,
  ocrResultBytes: 1064,
  ocrTextLenOffset: 32,
  ocrTextOffset: 36,
  ocrConfidenceOffset: 1060,
  textCapacity: 1024,
  maxTextLen: 1023,
  modules: 4,
  symbols: 17,
});

// The 17 public C-ABI symbols, plus the two Emscripten allocator entries the
// caller-allocated buffers require. A core that omits any of these cannot be
// wrapped, and must fail before the first call rather than at it.
const C_ABI_SYMBOLS = [
  'kylin_cls_create',
  'kylin_cls_classify',
  'kylin_cls_destroy',
  'kylin_cls_last_error_message',
  'kylin_det_create',
  'kylin_det_detect',
  'kylin_det_destroy',
  'kylin_det_last_error_message',
  'kylin_rec_create',
  'kylin_rec_recognize',
  'kylin_rec_destroy',
  'kylin_rec_last_error_message',
  'kylin_ocr_create',
  'kylin_ocr_recognize',
  'kylin_ocr_destroy',
  'kylin_image_rotate180',
  'kylin_ocr_last_error_message',
];

const MODEL_DIR = '/kylinocr';

// -------------------------------------------------------------------- errors

class KylinWasmError extends Error {
  constructor(code, message) {
    super(message);
    this.name = 'KylinWasmError';
    this.code = code;
  }
}

// ------------------------------------------------------------------- marshalling

function decodeUtf8(bytes) {
  if (typeof TextDecoder !== 'undefined') {
    return new TextDecoder('utf-8').decode(bytes);
  }
  // eslint-disable-next-line global-require
  return Buffer.from(bytes).toString('utf8');
}

/**
 * Read `count` `KylinOcrResult` records out of the wasm heap.
 *
 * `text_len` is authoritative: it is the ONLY length used, and no NUL scan is
 * performed (NUL termination is a convenience field, not the contract). A value
 * beyond the fixed 1024-byte field is clamped so a misbehaving core cannot make
 * `subarray` run into the next record.
 */
function decodeOcrResults(memory, pointer, count) {
  const results = [];
  for (let index = 0; index < count; index += 1) {
    const base = pointer + index * ABI.ocrResultBytes;
    const box = [];
    for (let corner = 0; corner < 8; corner += 1) {
      box.push(memory.HEAPF32[(base >>> 2) + corner]);
    }
    const declared = memory.HEAP32[(base + ABI.ocrTextLenOffset) >>> 2];
    const length = Math.max(0, Math.min(declared, ABI.textCapacity));
    const text = decodeUtf8(
      memory.HEAPU8.subarray(base + ABI.ocrTextOffset, base + ABI.ocrTextOffset + length)
    );
    results.push({
      box,
      text,
      confidence: memory.HEAPF32[(base + ABI.ocrConfidenceOffset) >>> 2],
    });
  }
  return results;
}

/** Read `count` `KylinTextBox` records out of the wasm heap (36-byte stride). */
function decodeTextBoxes(memory, pointer, count) {
  const boxes = [];
  for (let index = 0; index < count; index += 1) {
    const base = pointer + index * ABI.textBoxBytes;
    const x = [];
    const y = [];
    for (let corner = 0; corner < 4; corner += 1) {
      x.push(memory.HEAPF32[(base >>> 2) + corner]);
      y.push(memory.HEAPF32[((base + ABI.textBoxYOffset) >>> 2) + corner]);
    }
    boxes.push({ x, y, score: memory.HEAPF32[(base + ABI.textBoxScoreOffset) >>> 2] });
  }
  return boxes;
}

/**
 * Decode `kylin_rec_recognize`'s caller buffer.
 *
 * This is the ONE place a NUL scan is the contract: `kylin_rec.h` exposes no
 * length out-parameter, so the buffer is documented as NUL-terminated UTF-8.
 * The combined pipeline does better — it reports `text_len` (see above).
 */
function decodeRecText(bytes) {
  let end = bytes.length;
  for (let index = 0; index < bytes.length; index += 1) {
    if (bytes[index] === 0) {
      end = index;
      break;
    }
  }
  return decodeUtf8(bytes.subarray(0, end));
}

function checkImage(rgb, width, height) {
  if (!rgb || typeof rgb.length !== 'number') {
    throw new Error('rgb must be a Buffer, Uint8Array or equivalent');
  }
  if (!Number.isInteger(width) || !Number.isInteger(height) || width <= 0 || height <= 0) {
    throw new Error(`width and height must be positive integers (got ${width}x${height})`);
  }
  const expected = width * height * 3;
  if (rgb.length !== expected) {
    throw new Error(
      `rgb buffer must be exactly ${expected} bytes (width*height*3), got ${rgb.length}`
    );
  }
}

function capacityOf(value, name) {
  if (!Number.isInteger(value) || value < 1) {
    throw new Error(`${name} must be an integer of at least 1`);
  }
  return value;
}

// ---------------------------------------------------------------------- loader

function missingMessage(dir, missing) {
  return (
    `the wasm32 core is not available in '${dir}' (missing ${missing.join(', ')}). ` +
    'This binding cannot run without the Emscripten build of the KylinOCR C ABI, ' +
    'which `scripts/build.py` does not produce yet (plan P4.1: the core links ONNX ' +
    'Runtime and KylinMask, and neither has a wasm32 slice available here). There ' +
    'is no JavaScript fallback — a missing .wasm is a hard error (E2E C14).'
  );
}

function wrapSymbol(module, name, returnType, argTypes) {
  // cwrap resolves the export LAZILY: it returns a closure and only looks up
  // `Module['_<name>']` on the first call. Validating presence here is what makes
  // KYLIN_WASM_SYMBOL_MISSING a load-time error instead of a TypeError in the
  // middle of a recognition call.
  const exported = module[name] !== undefined ? module[name] : module[`_${name}`];
  if (typeof exported !== 'function') {
    throw new KylinWasmError(
      'KYLIN_WASM_SYMBOL_MISSING',
      `the wasm32 core does not export '${name}'. The core must list the 17 ` +
        'kylin_* symbols plus malloc/free in EXPORTED_FUNCTIONS; a core missing ' +
        'them cannot be wrapped.'
    );
  }
  return module.cwrap(name, returnType, argTypes);
}

async function loadLibrary(dir) {
  if (!dir || typeof dir !== 'string') {
    throw new KylinWasmError(
      'KYLIN_WASM_INVALID_ARGS',
      'loadLibrary(dir) requires the directory holding kylin_ocr.js + kylin_ocr.wasm'
    );
  }
  const gluePath = path.join(dir, WASM_ASSETS.glue);
  const wasmPath = path.join(dir, WASM_ASSETS.wasm);
  const missing = [gluePath, wasmPath].filter((file) => !fs.existsSync(file));
  if (missing.length > 0) {
    throw new KylinWasmError('KYLIN_WASM_MISSING', missingMessage(dir, missing));
  }

  let exported;
  try {
    // eslint-disable-next-line global-require, import/no-dynamic-require
    exported = require(gluePath);
  } catch (error) {
    throw new KylinWasmError(
      'KYLIN_WASM_LOAD_FAILED',
      `cannot load the Emscripten glue '${gluePath}': ${String(error.message || error)}`
    );
  }
  const factory = typeof exported === 'function' ? exported : exported && exported.default;
  if (typeof factory !== 'function') {
    throw new KylinWasmError(
      'KYLIN_WASM_LOAD_FAILED',
      `'${gluePath}' does not export an Emscripten module factory; build it with ` +
        '-sMODULARIZE=1 (the glue must be callable, not an already-instantiated Module)'
    );
  }

  let module;
  try {
    module = await factory({
      wasmBinary: fs.readFileSync(wasmPath),
      locateFile: (file) => path.join(dir, file),
    });
  } catch (error) {
    throw new KylinWasmError(
      'KYLIN_WASM_LOAD_FAILED',
      `cannot instantiate '${wasmPath}': ${String(error.message || error)}`
    );
  }

  // String marshalling (char* paths, last_error messages) is what needs these two
  // runtime helpers; without them the first create/last_error call would throw a
  // bare TypeError instead of a diagnosable binding error.
  for (const helper of ['cwrap', 'UTF8ToString']) {
    if (typeof module[helper] !== 'function') {
      throw new KylinWasmError(
        'KYLIN_WASM_SYMBOL_MISSING',
        `the wasm32 core does not expose '${helper}'. Build it with ` +
          "-sEXPORTED_RUNTIME_METHODS=['ccall','cwrap','UTF8ToString']."
      );
    }
  }
  return new Library(module, dir);
}

// --------------------------------------------------------------------- library

class Library {
  constructor(module, dir) {
    this._module = module;
    this.dir = dir;
    this._uploads = new Map();

    this._alloc = wrapSymbol(module, 'malloc', 'number', ['number']);
    this._release = wrapSymbol(module, 'free', null, ['number']);

    this._clsCreate = wrapSymbol(module, 'kylin_cls_create', 'number', ['string']);
    this._clsClassify = wrapSymbol(module, 'kylin_cls_classify', 'number', [
      'number', 'number', 'number', 'number',
    ]);
    this._clsDestroy = wrapSymbol(module, 'kylin_cls_destroy', null, ['number']);
    this._clsLastError = wrapSymbol(module, 'kylin_cls_last_error_message', 'string', []);

    this._detCreate = wrapSymbol(module, 'kylin_det_create', 'number', ['string']);
    this._detDetect = wrapSymbol(module, 'kylin_det_detect', 'number', [
      'number', 'number', 'number', 'number', 'number', 'number', 'number',
    ]);
    this._detDestroy = wrapSymbol(module, 'kylin_det_destroy', null, ['number']);
    this._detLastError = wrapSymbol(module, 'kylin_det_last_error_message', 'string', []);

    this._recCreate = wrapSymbol(module, 'kylin_rec_create', 'number', ['string', 'string']);
    this._recRecognize = wrapSymbol(module, 'kylin_rec_recognize', 'number', [
      'number', 'number', 'number', 'number', 'number', 'number', 'number',
    ]);
    this._recDestroy = wrapSymbol(module, 'kylin_rec_destroy', null, ['number']);
    this._recLastError = wrapSymbol(module, 'kylin_rec_last_error_message', 'string', []);

    this._ocrCreate = wrapSymbol(module, 'kylin_ocr_create', 'number', [
      'string', 'string', 'string',
    ]);
    this._ocrRecognize = wrapSymbol(module, 'kylin_ocr_recognize', 'number', [
      'number', 'number', 'number', 'number', 'number', 'number', 'number',
    ]);
    this._ocrDestroy = wrapSymbol(module, 'kylin_ocr_destroy', null, ['number']);
    this._ocrLastError = wrapSymbol(module, 'kylin_ocr_last_error_message', 'string', []);

    this._rotate180 = wrapSymbol(module, 'kylin_image_rotate180', null, [
      'number', 'number', 'number', 'number',
    ]);
  }

  static get LIBRARY_COUNT() {
    return ABI.modules;
  }

  static get SYMBOL_COUNT() {
    return ABI.symbols;
  }

  static get C_ABI_SYMBOLS() {
    return C_ABI_SYMBOLS.slice();
  }

  _allocBytes(size) {
    const pointer = this._alloc(size);
    if (!pointer) {
      throw new KylinWasmError(
        'KYLIN_WASM_OOM',
        `the wasm heap cannot allocate ${size} bytes; the core was built with ` +
          'an initial-memory too small for this image/capacity'
      );
    }
    return pointer;
  }

  _freeBytes(pointer) {
    if (pointer) {
      this._release(pointer);
    }
  }

  _ensureFilesystem() {
    if (!this._module.FS) {
      throw new KylinWasmError(
        'KYLIN_WASM_NO_FILESYSTEM',
        'the wasm32 core was built without the Emscripten filesystem (FILESYSTEM=0), ' +
          'so model/dictionary files cannot be uploaded; rebuild with the default filesystem'
      );
    }
    if (!this._module.FS.analyzePath(MODEL_DIR).exists) {
      this._module.FS.mkdir(MODEL_DIR);
    }
  }

  /**
   * Upload a host file into the wasm virtual filesystem and return the in-FS
   * path to pass to `kylin_*_create`. Cached per resolved host path: opening two
   * engines on the same model uploads it once.
   */
  upload(hostPath) {
    const resolved = path.resolve(hostPath);
    const cached = this._uploads.get(resolved);
    if (cached) {
      return cached;
    }
    let bytes;
    try {
      bytes = fs.readFileSync(resolved);
    } catch (error) {
      throw new Error(`cannot read '${hostPath}': ${String(error.message || error)}`);
    }
    this._ensureFilesystem();
    const target = `${MODEL_DIR}/${this._uploads.size}-${path.basename(resolved)}`;
    // Copy into the heap-owned view shape Emscripten expects, never sharing the
    // caller's Buffer (FS.writeFile keeps the bytes, a later mutation must not leak).
    this._module.FS.writeFile(target, new Uint8Array(bytes));
    this._uploads.set(resolved, target);
    return target;
  }

  openCls(model) {
    const handle = this._clsCreate(this.upload(model));
    if (!handle) {
      throw new Error(`kylin_cls_create failed: ${this.lastClsError()}`);
    }
    return new Cls(this, handle);
  }

  openDet(model) {
    const handle = this._detCreate(this.upload(model));
    if (!handle) {
      throw new Error(`kylin_det_create failed: ${this.lastDetError()}`);
    }
    return new Det(this, handle);
  }

  openRec(model, dict) {
    const handle = this._recCreate(this.upload(model), this.upload(dict));
    if (!handle) {
      throw new Error(`kylin_rec_create failed: ${this.lastRecError()}`);
    }
    return new Rec(this, handle);
  }

  openOcr(det, rec, dict) {
    const handle = this._ocrCreate(this.upload(det), this.upload(rec), this.upload(dict));
    if (!handle) {
      throw new Error(`kylin_ocr_create failed: ${this.lastOcrError()}`);
    }
    return new Ocr(this, handle);
  }

  rotate180(rgb, width, height) {
    checkImage(rgb, width, height);
    const length = rgb.length;
    const source = this._allocBytes(length);
    const target = this._allocBytes(length);
    try {
      this._module.HEAPU8.set(rgb, source);
      this._rotate180(source, width, height, target);
      return this._module.HEAPU8.slice(target, target + length);
    } finally {
      this._freeBytes(source);
      this._freeBytes(target);
    }
  }

  lastClsError() {
    return this._clsLastError() || '';
  }

  lastDetError() {
    return this._detLastError() || '';
  }

  lastRecError() {
    return this._recLastError() || '';
  }

  lastOcrError() {
    return this._ocrLastError() || '';
  }
}

class Cls {
  constructor(library, handle) {
    this._library = library;
    this._handle = handle;
  }

  classify(rgb, width, height) {
    checkImage(rgb, width, height);
    const length = rgb.length;
    const pointer = this._library._allocBytes(length);
    try {
      this._library._module.HEAPU8.set(rgb, pointer);
      const rc = this._library._clsClassify(this._handle, pointer, width, height);
      if (rc < 0) {
        throw new Error(`kylin_cls_classify failed: ${this._library.lastClsError()}`);
      }
      return rc;
    } finally {
      this._library._freeBytes(pointer);
    }
  }

  close() {
    if (this._handle) {
      this._library._clsDestroy(this._handle);
      this._handle = 0;
    }
  }
}

class Det {
  constructor(library, handle) {
    this._library = library;
    this._handle = handle;
  }

  detect(rgb, width, height, maxBoxes = 256) {
    checkImage(rgb, width, height);
    const capacity = capacityOf(maxBoxes, 'maxBoxes');
    const image = this._library._allocBytes(rgb.length);
    const boxes = this._library._allocBytes(ABI.textBoxBytes * capacity);
    const count = this._library._allocBytes(4);
    try {
      const module = this._library._module;
      module.HEAPU8.set(rgb, image);
      module.HEAP32[count >>> 2] = 0;
      const rc = this._library._detDetect(
        this._handle, image, width, height, boxes, capacity, count
      );
      if (rc !== 0) {
        throw new Error(`kylin_det_detect failed: ${this._library.lastDetError()}`);
      }
      const total = Math.max(0, Math.min(module.HEAP32[count >>> 2], capacity));
      return decodeTextBoxes(module, boxes, total);
    } finally {
      this._library._freeBytes(image);
      this._library._freeBytes(boxes);
      this._library._freeBytes(count);
    }
  }

  close() {
    if (this._handle) {
      this._library._detDestroy(this._handle);
      this._handle = 0;
    }
  }
}

class Rec {
  constructor(library, handle) {
    this._library = library;
    this._handle = handle;
  }

  recognize(rgb, width, height, outTextSize = ABI.textCapacity) {
    checkImage(rgb, width, height);
    const capacity = capacityOf(outTextSize, 'outTextSize');
    const image = this._library._allocBytes(rgb.length);
    const text = this._library._allocBytes(capacity);
    const confidence = this._library._allocBytes(4);
    try {
      const module = this._library._module;
      module.HEAPU8.set(rgb, image);
      module.HEAPF32[confidence >>> 2] = 0;
      const rc = this._library._recRecognize(
        this._handle, image, width, height, text, capacity, confidence
      );
      if (rc !== 0) {
        throw new Error(`kylin_rec_recognize failed: ${this._library.lastRecError()}`);
      }
      return {
        text: decodeRecText(module.HEAPU8.subarray(text, text + capacity)),
        confidence: module.HEAPF32[confidence >>> 2],
      };
    } finally {
      this._library._freeBytes(image);
      this._library._freeBytes(text);
      this._library._freeBytes(confidence);
    }
  }

  close() {
    if (this._handle) {
      this._library._recDestroy(this._handle);
      this._handle = 0;
    }
  }
}

class Ocr {
  constructor(library, handle) {
    this._library = library;
    this._handle = handle;
  }

  recognize(rgb, width, height, maxResults = 256) {
    checkImage(rgb, width, height);
    const capacity = capacityOf(maxResults, 'maxResults');
    const image = this._library._allocBytes(rgb.length);
    const results = this._library._allocBytes(ABI.ocrResultBytes * capacity);
    const count = this._library._allocBytes(4);
    try {
      const module = this._library._module;
      module.HEAPU8.set(rgb, image);
      module.HEAP32[count >>> 2] = 0;
      const rc = this._library._ocrRecognize(
        this._handle, image, width, height, results, capacity, count
      );
      if (rc !== 0) {
        throw new Error(`kylin_ocr_recognize failed: ${this._library.lastOcrError()}`);
      }
      const total = Math.max(0, Math.min(module.HEAP32[count >>> 2], capacity));
      return decodeOcrResults(module, results, total);
    } finally {
      this._library._freeBytes(image);
      this._library._freeBytes(results);
      this._library._freeBytes(count);
    }
  }

  close() {
    if (this._handle) {
      this._library._ocrDestroy(this._handle);
      this._handle = 0;
    }
  }
}

module.exports = {
  loadLibrary,
  KylinWasmError,
  ABI,
  WASM_ASSETS,
  C_ABI_SYMBOLS,
  LIBRARY_COUNT: ABI.modules,
  SYMBOL_COUNT: ABI.symbols,
  checkImage,
  decodeOcrResults,
  decodeTextBoxes,
  decodeRecText,
};
