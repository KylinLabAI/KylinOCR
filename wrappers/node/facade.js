'use strict';

/**
 * Thin Node binding for the core generic OCR facade (TODO-021).
 * All discovery, selection and OCR happen in the native core; this file only
 * declares the C ABI shapes and marshals calls through koffi.
 */

const fs = require('fs');
const path = require('path');
const koffi = require('koffi');

const OK = 0;
const BUFFER_TOO_SMALL = 7;

const Capabilities = koffi.struct('KylinOcrCapabilities', {
  has_bbox: 'int', has_confidence: 'int', has_reading_order: 'int',
  supports_tables: 'int', supports_pdf: 'int', has_usage: 'int',
  max_image_bytes: 'int', max_image_side_px: 'int',
  orientation_modes: 'uint32_t', is_offline: 'int',
  vendor_model_id: 'char[64]', language_coverage: 'char[128]',
});

const Descriptor = koffi.struct('KylinOcrDescriptor', {
  id: 'char[96]', type: 'char[16]', display_name: 'char[96]',
  platforms: 'uint32_t', available: 'int', skip_reason: 'char[256]',
  payload_bytes: 'int', capabilities: Capabilities,
});

const Policy = koffi.struct('KylinOcrPolicy', {
  struct_size: 'uint32_t', flags: 'uint32_t',
  max_image_bytes: 'int', max_image_side_px: 'int',
});

const Options = koffi.struct('KylinOcrRecognizeOptions', {
  struct_size: 'uint32_t', language_hint: 'char*', orientation_hint: 'int',
});

const Block = koffi.struct('KylinOcrBlock', {
  fields: 'uint32_t', box: 'float[8]', confidence: 'float',
  reading_order: 'int', text_len: 'int', text: 'char[1024]',
});

const Summary = koffi.struct('KylinOcrSummary', {
  struct_size: 'uint32_t', fields: 'uint32_t', usage_tokens: 'int64_t',
});

function libraryNames(base) {
  return process.platform === 'win32'
    ? [`${base}.dll`, `lib${base}.dll`]
    : process.platform === 'darwin'
      ? [`lib${base}.dylib`, `${base}.dylib`]
      : [`lib${base}.so`, `${base}.so`];
}

function platformSlug() {
  const os = process.platform === 'win32' ? 'windows'
    : process.platform === 'darwin' ? 'darwin' : 'linux';
  const arch = process.arch === 'arm64' || process.arch === 'aarch64' ? 'arm64' : 'x64';
  return `${os}-${arch}`;
}

function defaultLibDir() {
  // Package-owned native slice first, then the in-repo app-owned build stage.
  const assembled = path.join(__dirname, '..', '..', 'lib', platformSlug());
  if (fs.existsSync(assembled)) return assembled;
  const repo = path.join(__dirname, '..', '..', '..');
  const buildRoot = path.join(repo, 'build', platformSlug());
  for (const config of ['release', 'debug', 'relwithdebinfo', 'minsizerel', 'asan', 'tsan']) {
    const staged = path.join(buildRoot, config, 'stage', 'lib');
    if (fs.existsSync(staged)) return staged;
  }
  const local = path.join(__dirname, 'lib');
  return fs.existsSync(local) ? local : '';
}

function resolve(libDir, base) {
  const names = libraryNames(base);
  if (!libDir) return names[0];
  for (const name of names) {
    const candidate = path.join(libDir, name);
    if (fs.existsSync(candidate)) return candidate;
  }
  return path.join(libDir, names[0]);
}

class OcrError extends Error {
  constructor(code, message) {
    super(`${message} (code ${code})`);
    this.code = code;
  }
}

/** Load the facade and return the generic surface. */
function createFacade(libDir = defaultLibDir()) {
  const lib = koffi.load(resolve(libDir, 'kylin_ocr_facade'));
  const count = lib.func('int kylin_ocr_catalog_count()');
  const describe = lib.func('int kylin_ocr_catalog_describe(int, _Out_ KylinOcrDescriptor*)');
  const find = lib.func('int kylin_ocr_catalog_find(const char*, _Out_ KylinOcrDescriptor*)');
  const create = lib.func('int kylin_ocr_engine_create(const char*, const char*, const KylinOcrPolicy*, void**)');
  const recognize = lib.func(`int kylin_ocr_engine_recognize(void*, const uint8_t*, int, int,
    const KylinOcrRecognizeOptions*, KylinOcrBlock*, int, int*, KylinOcrSummary*)`);
  const destroy = lib.func('void kylin_ocr_engine_destroy(void*)');
  const lastError = lib.func('const char* kylin_ocr_engine_last_error_message()');

  function check(rc) {
    if (rc !== OK) throw new OcrError(rc, lastError() || 'facade call failed');
  }

  function catalog() {
    const result = [];
    for (let index = 0; index < count(); index++) {
      const descriptor = koffi.alloc(Descriptor);
      check(describe(index, descriptor));
      result.push(descriptor);
    }
    return result;
  }

  function findDescriptor(id) {
    const descriptor = koffi.alloc(Descriptor);
    check(find(id, descriptor));
    return descriptor;
  }

  function createEngine(type, implementationId, policy = {}) {
    const raw = {
      struct_size: koffi.sizeof(Policy),
      flags: policy.flags || 0,
      max_image_bytes: policy.maxImageBytes || 0,
      max_image_side_px: policy.maxImageSidePx || 0,
    };
    const handle = koffi.alloc('void*');
    check(create(type, implementationId, raw, handle));
    const engine = koffi.cast(handle, 'void*');
    return {
      capabilities: () => null,
      recognize(rgb, width, height, options) {
        let n = 0;
        let rc = recognize(engine, rgb, width, height, null, null, 0, [n], null);
        // koffi writes scalar out-params into the array element.
        n = n.value !== undefined ? n.value : n;
        if (rc !== OK && rc !== BUFFER_TOO_SMALL) check(rc);
        if (n === 0) return { blocks: [], summary: { fields: 0, usageTokens: 0 } };
        const blocks = koffi.alloc(Block, n);
        const summary = { struct_size: koffi.sizeof(Summary), fields: 0, usage_tokens: 0n };
        const rawOptions = options ? {
          struct_size: koffi.sizeof(Options),
          language_hint: options.languageHint || null,
          orientation_hint: options.orientationHint === undefined ? -1 : options.orientationHint,
        } : null;
        rc = recognize(engine, rgb, width, height, rawOptions, blocks, n, [n], summary);
        check(rc);
        const result = [];
        for (let i = 0; i < n; i++) {
          const block = blocks[i];
          result.push({
            fields: block.fields,
            box: Array.from(block.box),
            confidence: block.confidence,
            text: koffi.decode(block.text, 'char', block.text_len),
          });
        }
        return { blocks: result, summary };
      },
      close: () => destroy(engine),
    };
  }

  return { catalog, find: findDescriptor, create: createEngine, OcrError };
}

module.exports = { createFacade, OK, BUFFER_TOO_SMALL };
