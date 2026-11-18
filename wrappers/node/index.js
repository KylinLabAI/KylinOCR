'use strict';

/**
 * Node.js binding for the KylinOCR C ABI.
 *
 * Mirrors `wrappers/python`, `wrappers/go` and `wrappers/rust`: the four
 * `kylin_*` module libraries are resolved from a caller-supplied directory, the
 * engines are thin handles and the OCR itself stays in the native core. Nothing
 * in this file decodes text or rotates pixels — `rotate180()` calls the core's
 * `kylin_image_rotate180`, and the core-written `text_len` is authoritative.
 *
 * koffi is the only dependency; it owns the FFI marshalling.
 */

const fs = require('fs');
const path = require('path');
const koffi = require('koffi');
const { createFacade } = require('./facade');

const OCR_TEXT_CAPACITY = 1024;
const MODULES = ['kylin_cls', 'kylin_det', 'kylin_rec', 'kylin_ocr'];
const SYMBOL_COUNT = 17;

const KylinTextBox = koffi.struct('KylinTextBox', {
  x: 'float[4]',
  y: 'float[4]',
  score: 'float',
});

const KylinOcrResult = koffi.struct('KylinOcrResult', {
  box: 'float[8]',
  text_len: 'int',
  text: 'uint8_t[1024]',
  confidence: 'float',
});

// ------------------------------------------------------------------ loader

function libraryCandidates(base) {
  if (process.platform === 'win32') {
    return [`${base}.dll`, `lib${base}.dll`];
  }
  if (process.platform === 'darwin') {
    return [`lib${base}.dylib`, `${base}.dylib`];
  }
  return [`lib${base}.so`, `${base}.so`];
}

function resolveLibrary(dir, base) {
  const candidates = libraryCandidates(base);
  for (const name of candidates) {
    const candidate = path.join(dir, name);
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }
  return path.join(dir, candidates[0]);
}

/**
 * Windows 11 ships its own onnxruntime.dll (Windows ML, API 17) in System32 and
 * the loader prefers System32 over PATH, while the core targets a newer ONNX
 * Runtime. Register the user directories that actually hold the runtime so they
 * are searched first — the same fix the Python / Go / Rust samples carry.
 */
function registerLoaderDirs(libDir) {
  if (process.platform !== 'win32') {
    return;
  }
  const kernel32 = koffi.load('kernel32.dll');
  const setDefaultDllDirectories = kernel32.func(
    'int __stdcall SetDefaultDllDirectories(uint32_t flags)'
  );
  const addDllDirectory = kernel32.func(
    'void *__stdcall AddDllDirectory(const wchar_t *path)'
  );
  setDefaultDllDirectories(0x00001000); // LOAD_LIBRARY_SEARCH_DEFAULT_DIRS

  const seen = new Set();
  const entries = [libDir, ...(process.env.PATH || '').split(path.delimiter)];
  for (const entry of entries) {
    if (!entry) {
      continue;
    }
    const key = entry.toLowerCase();
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    if (/[\\/]windows[\\/](system32|syswow64)$/.test(key)) {
      continue;
    }
    if (fs.existsSync(path.join(entry, 'onnxruntime.dll'))) {
      addDllDirectory(entry);
    }
  }
}

function checkImage(rgb, width, height) {
  if (!rgb || typeof rgb.length !== 'number') {
    throw new Error('rgb must be a Buffer or Uint8Array');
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

function decodeText(result) {
  const raw = Buffer.isBuffer(result.text) ? result.text : Buffer.from(result.text);
  const length = Math.max(0, Math.min(result.text_len, raw.length));
  return raw.subarray(0, length).toString('utf8');
}

// ----------------------------------------------------------------- library

class Library {
  constructor(dir) {
    registerLoaderDirs(dir);
    this.dir = dir;
    const loaded = {};
    for (const module of MODULES) {
      const member = module.replace(/^kylin_/, '');
      loaded[member] = koffi.load(resolveLibrary(dir, module));
    }
    this._cls = loaded.cls;
    this._det = loaded.det;
    this._rec = loaded.rec;
    this._ocr = loaded.ocr;

    this._clsCreate = this._cls.func('void *kylin_cls_create(const char *model)');
    this._clsClassify = this._cls.func(
      'int kylin_cls_classify(void *handle, const uint8_t *rgb, int width, int height)'
    );
    this._clsDestroy = this._cls.func('void kylin_cls_destroy(void *handle)');
    this._clsLastError = this._cls.func('const char *kylin_cls_last_error_message()');

    this._detCreate = this._det.func('void *kylin_det_create(const char *model)');
    this._detDetect = this._det.func(
      'int kylin_det_detect(void *handle, const uint8_t *rgb, int width, int height, ' +
        'KylinTextBox *out, int max_boxes, _Out_ int *out_count)'
    );
    this._detDestroy = this._det.func('void kylin_det_destroy(void *handle)');
    this._detLastError = this._det.func('const char *kylin_det_last_error_message()');

    this._recCreate = this._rec.func(
      'void *kylin_rec_create(const char *model, const char *dict)'
    );
    this._recRecognize = this._rec.func(
      'int kylin_rec_recognize(void *handle, const uint8_t *rgb, int width, int height, ' +
        'uint8_t *out_text, int out_text_size, _Out_ float *out_confidence)'
    );
    this._recDestroy = this._rec.func('void kylin_rec_destroy(void *handle)');
    this._recLastError = this._rec.func('const char *kylin_rec_last_error_message()');

    this._ocrCreate = this._ocr.func(
      'void *kylin_ocr_create(const char *det, const char *rec, const char *dict)'
    );
    this._ocrRecognize = this._ocr.func(
      'int kylin_ocr_recognize(void *handle, const uint8_t *rgb, int width, int height, ' +
        'KylinOcrResult *out, int max_results, _Out_ int *out_count)'
    );
    this._ocrDestroy = this._ocr.func('void kylin_ocr_destroy(void *handle)');
    this._ocrLastError = this._ocr.func('const char *kylin_ocr_last_error_message()');
    this._rotate180 = this._ocr.func(
      'void kylin_image_rotate180(const uint8_t *src, int width, int height, uint8_t *dst)'
    );
  }

  static get LIBRARY_COUNT() {
    return MODULES.length;
  }

  static get SYMBOL_COUNT() {
    return SYMBOL_COUNT;
  }

  openCls(model) {
    const handle = this._clsCreate(model);
    if (!handle) {
      throw new Error(`kylin_cls_create failed: ${this.lastClsError()}`);
    }
    return new Cls(this, handle);
  }

  openDet(model) {
    const handle = this._detCreate(model);
    if (!handle) {
      throw new Error(`kylin_det_create failed: ${this.lastDetError()}`);
    }
    return new Det(this, handle);
  }

  openRec(model, dict) {
    const handle = this._recCreate(model, dict);
    if (!handle) {
      throw new Error(`kylin_rec_create failed: ${this.lastRecError()}`);
    }
    return new Rec(this, handle);
  }

  openOcr(det, rec, dict) {
    const handle = this._ocrCreate(det, rec, dict);
    if (!handle) {
      throw new Error(`kylin_ocr_create failed: ${this.lastOcrError()}`);
    }
    return new Ocr(this, handle);
  }

  rotate180(rgb, width, height) {
    checkImage(rgb, width, height);
    const out = Buffer.alloc(rgb.length);
    this._rotate180(rgb, width, height, out);
    return out;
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
    const rc = this._library._clsClassify(this._handle, rgb, width, height);
    if (rc < 0) {
      throw new Error(`kylin_cls_classify failed: ${this._library.lastClsError()}`);
    }
    return rc;
  }

  close() {
    if (this._handle) {
      this._library._clsDestroy(this._handle);
      this._handle = null;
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
    const pointer = koffi.alloc(KylinTextBox, capacity);
    const count = [0];
    try {
      const rc = this._library._detDetect(
        this._handle,
        rgb,
        width,
        height,
        pointer,
        capacity,
        count
      );
      if (rc !== 0) {
        throw new Error(`kylin_det_detect failed: ${this._library.lastDetError()}`);
      }
      const total = Math.max(0, Math.min(count[0], capacity));
      return koffi.decode(pointer, KylinTextBox, total).map((box) => ({
        x: [box.x[0], box.x[1], box.x[2], box.x[3]],
        y: [box.y[0], box.y[1], box.y[2], box.y[3]],
        score: box.score,
      }));
    } finally {
      koffi.free(pointer);
    }
  }

  close() {
    if (this._handle) {
      this._library._detDestroy(this._handle);
      this._handle = null;
    }
  }
}

class Rec {
  constructor(library, handle) {
    this._library = library;
    this._handle = handle;
  }

  recognize(rgb, width, height, outTextSize = OCR_TEXT_CAPACITY) {
    checkImage(rgb, width, height);
    const capacity = capacityOf(outTextSize, 'outTextSize');
    const text = Buffer.alloc(capacity);
    const confidence = [0];
    const rc = this._library._recRecognize(
      this._handle,
      rgb,
      width,
      height,
      text,
      capacity,
      confidence
    );
    if (rc !== 0) {
      throw new Error(`kylin_rec_recognize failed: ${this._library.lastRecError()}`);
    }
    const end = text.indexOf(0);
    return {
      text: text.subarray(0, end < 0 ? text.length : end).toString('utf8'),
      confidence: confidence[0],
    };
  }

  close() {
    if (this._handle) {
      this._library._recDestroy(this._handle);
      this._handle = null;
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
    const pointer = koffi.alloc(KylinOcrResult, capacity);
    const count = [0];
    try {
      const rc = this._library._ocrRecognize(
        this._handle,
        rgb,
        width,
        height,
        pointer,
        capacity,
        count
      );
      if (rc !== 0) {
        throw new Error(`kylin_ocr_recognize failed: ${this._library.lastOcrError()}`);
      }
      const total = Math.max(0, Math.min(count[0], capacity));
      return koffi.decode(pointer, KylinOcrResult, total).map((result) => ({
        box: [
          result.box[0],
          result.box[1],
          result.box[2],
          result.box[3],
          result.box[4],
          result.box[5],
          result.box[6],
          result.box[7],
        ],
        text: decodeText(result),
        confidence: result.confidence,
      }));
    } finally {
      koffi.free(pointer);
    }
  }

  close() {
    if (this._handle) {
      this._library._ocrDestroy(this._handle);
      this._handle = null;
    }
  }
}

function loadLibrary(dir) {
  return new Library(dir);
}

module.exports = {
  loadLibrary,
  libraryCandidates,
  resolveLibrary,
  OCR_TEXT_CAPACITY,
  KylinTextBox,
  KylinOcrResult,
  createFacade,
};
