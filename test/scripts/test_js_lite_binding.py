#!/usr/bin/env python3
"""Regression tests for the js-lite (WASM) binding in `wrappers/js-lite`.

The wasm32 core cannot be built on this host — there is no Emscripten toolchain
and ONNX Runtime / KylinMask have no wasm32 slice (plan R-10) — so the binding
cannot be exercised end to end here. What IS verifiable without the core, and
what this file pins down:

1. the ABI layout the binding hardcodes (struct size / field offsets / text
   capacity), cross-checked against the C headers so a layout change cannot land
   silently (the drift class F-02 that E2E C11 exists for);
2. the marshalling maths — `KylinOcrResult` decoded by the authoritative
   `text_len` (never a NUL scan), `KylinTextBox` at its 36-byte stride, and the
   rec buffer's documented NUL scan;
3. a missing glue/.wasm raising the DISTINCT `KYLIN_WASM_MISSING` error, and an
   unusable glue raising `KYLIN_WASM_LOAD_FAILED` — C14: a hard error, never a
   JS fallback.

Node runs the JavaScript assertions (the binding is JavaScript); when `node` is
absent the suite skips rather than fails, so a toolchain-less agent still runs
it. Stdlib only, no network, no build — fixtures live in the system temp folder.

    python3 test/scripts/test_js_lite_binding.py
"""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
WRAPPER_DIR = REPO_ROOT / "wrappers" / "js-lite"
OCR_HEADER = REPO_ROOT / "core" / "local" / "OCR" / "PaddleOCR" / "include" / "kylin_ocr.h"
DET_HEADER = REPO_ROOT / "core" / "local" / "OCR" / "PaddleOCR" / "det" / "include" / "kylin_det.h"

# What the E2E harness requires of the binding report: lang token, and the
# sample's `--lib-dir` contract (the directory holding the two artefacts).
EXPECTED_ABI = {
    "textBoxBytes": 36,
    "textBoxYOffset": 16,
    "textBoxScoreOffset": 32,
    "ocrResultBytes": 1064,
    "ocrTextLenOffset": 32,
    "ocrTextOffset": 36,
    "ocrConfidenceOffset": 1060,
    "textCapacity": 1024,
    "maxTextLen": 1023,
    "modules": 4,
    "symbols": 17,
}

# One Node run produces every observation; Python asserts on the values. Written
# as a plain script (not `node -e`) so Windows argument quoting cannot corrupt it.
_DRIVER = r"""
'use strict';
const assert = require('assert');
const fs = require('fs');
const os = require('os');
const path = require('path');

const kylin = require(%(wrapper)s);

const observations = {};

(async () => {

// ── ABI ───────────────────────────────────────────────────────────────────────
observations.abi = kylin.ABI;
observations.symbols = kylin.C_ABI_SYMBOLS.length;

// ── fake wasm heap (same view layout Emscripten exposes) ─────────────────────
function heap(bytes) {
  const buffer = new ArrayBuffer(bytes);
  return {
    buffer,
    HEAPU8: new Uint8Array(buffer),
    HEAP32: new Int32Array(buffer),
    HEAPF32: new Float32Array(buffer),
  };
}

// ── KylinOcrResult: text_len is authoritative ────────────────────────────────
const OCR = kylin.ABI.ocrResultBytes;
const ocrMemory = heap(OCR * 4);
function putResult(index, box, textBytes, declaredLength, confidence) {
  const base = index * OCR;
  for (let corner = 0; corner < 8; corner += 1) {
    ocrMemory.HEAPF32[(base >>> 2) + corner] = box[corner];
  }
  ocrMemory.HEAP32[(base + kylin.ABI.ocrTextLenOffset) >>> 2] = declaredLength;
  ocrMemory.HEAPU8.set(textBytes, base + kylin.ABI.ocrTextOffset);
  ocrMemory.HEAPF32[(base + kylin.ABI.ocrConfidenceOffset) >>> 2] = confidence;
}

const utf8 = (text) => Array.from(Buffer.from(text, 'utf8'));
putResult(0, [1.5, 2.25, 3, 4, 5, 6, 7, 8.125], utf8('abcde'), 5, 0.875);
// Same declared length, but a NUL in the MIDDLE: a NUL scan would return 'ab'.
putResult(1, [9, 10, 11, 12, 13, 14, 15, 16], utf8('ab\u0000cd'), 5, 0.25);
putResult(2, [0, 0, 0, 0, 0, 0, 0, 0], utf8('中文'), 6, 0.5);
// Declared length beyond the fixed 1024-byte field must clamp, not overrun.
putResult(3, [0, 0, 0, 0, 0, 0, 0, 0], utf8('x'.repeat(1024)), 5000, 0.1);

const decoded = kylin.decodeOcrResults(ocrMemory, 0, 4);
observations.ocr = {
  plain: decoded[0].text,
  plainBox: decoded[0].box,
  plainConfidence: decoded[0].confidence,
  embeddedNul: decoded[1].text,
  multibyte: decoded[2].text,
  clampedLength: decoded[3].text.length,
};

// ── KylinTextBox: 36-byte stride ─────────────────────────────────────────────
const BOX = kylin.ABI.textBoxBytes;
const boxMemory = heap(BOX * 2);
for (let corner = 0; corner < 4; corner += 1) {
  boxMemory.HEAPF32[(0 >>> 2) + corner] = 1 + corner;
  boxMemory.HEAPF32[(BOX >>> 2) + corner] = 11 + corner;
  boxMemory.HEAPF32[((BOX + kylin.ABI.textBoxYOffset) >>> 2) + corner] = 21 + corner;
}
boxMemory.HEAPF32[kylin.ABI.textBoxScoreOffset >>> 2] = 0.9;
boxMemory.HEAPF32[(BOX + kylin.ABI.textBoxScoreOffset) >>> 2] = 0.5;
observations.boxes = kylin.decodeTextBoxes(boxMemory, 0, 2);

// ── rec buffer: the ONE documented NUL scan ────────────────────────────────
observations.rec = {
  nul: kylin.decodeRecText(new Uint8Array([0x68, 0x69, 0x00, 0x78, 0x78])),
  multibyte: kylin.decodeRecText(new Uint8Array(utf8('中文\u0000'))),
};

// ── image shape validation (a bad caller buffer never reaches the core) ─────
try {
  kylin.checkImage(new Uint8Array(5), 2, 2);
  observations.imageError = null;
} catch (error) {
  observations.imageError = String(error.message || error);
}

// ── missing artefacts = hard error, no fallback (C14) ───────────────────────
const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'kylinocr-js-lite-'));
try {
  const emptyDir = path.join(scratch, 'empty');
  fs.mkdirSync(emptyDir);
  try {
    await kylin.loadLibrary(emptyDir);
    observations.missing = { code: null, message: 'loadLibrary resolved — WRONG' };
  } catch (error) {
    observations.missing = { code: error.code, message: String(error.message || error) };
  }

  const glueOnlyDir = path.join(scratch, 'glue-only');
  fs.mkdirSync(glueOnlyDir);
  fs.writeFileSync(path.join(glueOnlyDir, kylin.WASM_ASSETS.glue), 'module.exports = 1;\n');
  try {
    await kylin.loadLibrary(glueOnlyDir);
    observations.glueOnly = { code: null, message: 'loadLibrary resolved — WRONG' };
  } catch (error) {
    observations.glueOnly = { code: error.code, message: String(error.message || error) };
  }

  const brokenGlueDir = path.join(scratch, 'broken-glue');
  fs.mkdirSync(brokenGlueDir);
  fs.writeFileSync(path.join(brokenGlueDir, kylin.WASM_ASSETS.glue), 'module.exports = {};\n');
  fs.writeFileSync(path.join(brokenGlueDir, kylin.WASM_ASSETS.wasm), 'not-a-wasm\n');
  try {
    await kylin.loadLibrary(brokenGlueDir);
    observations.brokenGlue = { code: null, message: 'loadLibrary resolved — WRONG' };
  } catch (error) {
    observations.brokenGlue = { code: error.code, message: String(error.message || error) };
  }

  // A core that exports everything EXCEPT one C-ABI symbol must fail at load time.
  // cwrap resolves lazily, so without the explicit export check this would load
  // "successfully" and only throw a TypeError on the first recognize call.
  const symbolGapDir = path.join(scratch, 'symbol-gap');
  fs.mkdirSync(symbolGapDir);
  const symbolNames = kylin.C_ABI_SYMBOLS.concat(['malloc', 'free']);
  fs.writeFileSync(
    path.join(symbolGapDir, kylin.WASM_ASSETS.glue),
    'module.exports = async () => {' +
      'const names = ' + JSON.stringify(symbolNames) + ';' +
      'const fake = { cwrap: () => () => 0, UTF8ToString: () => "" };' +
      'for (const name of names) fake["_" + name] = () => 0;' +
      'delete fake["_kylin_ocr_recognize"];' +
      'return fake;' +
      '};'
  );
  fs.writeFileSync(path.join(symbolGapDir, kylin.WASM_ASSETS.wasm), 'dummy\n');
  try {
    await kylin.loadLibrary(symbolGapDir);
    observations.symbolGap = { code: null, message: 'loadLibrary resolved — WRONG' };
  } catch (error) {
    observations.symbolGap = { code: error.code, message: String(error.message || error) };
  }
} finally {
  fs.rmSync(scratch, { recursive: true, force: true });
}

process.stdout.write('@@OBSERVATIONS@@' + JSON.stringify(observations) + '\n');

})().catch((error) => {
  process.stderr.write(String((error && error.stack) || error) + '\n');
  process.exit(1);
});
"""


_FIELD_RE = re.compile(
    r"\b(float|int|char)\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:\[(\d+)\])?\s*;"
)


def _struct_layout(header, struct_name):
    """Derive `({field: offset}, total_size)` for a POD struct from its header.

    Every field in these two structs is 4-byte aligned, so natural alignment is
    enough to reproduce the ABI the binding hardcodes. This is what makes the
    assertion meaningful: reordering, inserting or resizing a field changes the
    derived offsets (unlike an order-only regex check, which an inserted padding
    field would slip past).
    """
    end = header.index("} %s;" % struct_name)
    start = header.rindex("typedef struct {", 0, end)
    body = header[start:end]
    fields = _FIELD_RE.findall(body)
    if not fields:
        raise AssertionError("no fields found in %s" % struct_name)
    offsets = {}
    offset = 0
    for ctype, name, count in fields:
        size = (1 if ctype == "char" else 4) * (int(count) if count else 1)
        offset = (offset + 3) // 4 * 4
        offsets[name] = offset
        offset += size
    return offsets, (offset + 3) // 4 * 4


class JsLiteBindingTest(unittest.TestCase):
    """Drive the JavaScript binding once and assert on what it observed."""

    @classmethod
    def setUpClass(cls):
        node = shutil.which("node")
        if node is None:
            raise unittest.SkipTest("node is not on PATH — the js-lite binding is JavaScript")
        cls.node = node
        cls.observations = cls._run_driver()

    @classmethod
    def _run_driver(cls):
        with tempfile.TemporaryDirectory(prefix="kylinocr-js-lite-test-") as scratch:
            driver = Path(scratch) / "driver.js"
            driver.write_text(
                _DRIVER % {"wrapper": json.dumps(str(WRAPPER_DIR))},
                encoding="utf-8",
            )
            completed = subprocess.run(
                [cls.node, str(driver)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                # Node writes stdout as UTF-8; Windows would otherwise decode with
                # the ANSI code page (GBK here) and kill the reader thread.
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
        if completed.returncode != 0:
            raise AssertionError(
                "the js-lite driver failed (exit %d):\n%s"
                % (completed.returncode, (completed.stderr or completed.stdout).strip())
            )
        marker = "@@OBSERVATIONS@@"
        line = [row for row in completed.stdout.splitlines() if marker in row]
        if not line:
            raise AssertionError("the driver printed no observations:\n%s" % completed.stdout)
        return json.loads(line[-1].split(marker, 1)[1])

    # ── ABI layout ──────────────────────────────────────────────────────────

    def test_abi_constants_match_the_declared_layout(self):
        self.assertEqual(self.observations["abi"], EXPECTED_ABI)

    def test_wrapper_wraps_the_seventeen_c_abi_symbols(self):
        self.assertEqual(self.observations["symbols"], EXPECTED_ABI["symbols"])

    def test_ocr_result_layout_derives_to_the_binding_offsets(self):
        """`box[8]` (32 B) -> `text_len` -> `text[1024]` -> `confidence` -> 1064 B."""
        offsets, total = _struct_layout(
            OCR_HEADER.read_text(encoding="utf-8"), "KylinOcrResult")
        abi = self.observations["abi"]
        self.assertEqual(total, abi["ocrResultBytes"])
        self.assertEqual(offsets["box"], 0)
        self.assertEqual(offsets["text_len"], abi["ocrTextLenOffset"])
        self.assertEqual(offsets["text"], abi["ocrTextOffset"])
        self.assertEqual(offsets["confidence"], abi["ocrConfidenceOffset"])
        self.assertEqual(
            offsets["confidence"] - offsets["text"], abi["textCapacity"],
            "char text[N] no longer matches the binding's text capacity",
        )

    def test_text_box_layout_derives_to_the_binding_offsets(self):
        offsets, total = _struct_layout(
            DET_HEADER.read_text(encoding="utf-8"), "KylinTextBox")
        abi = self.observations["abi"]
        self.assertEqual(total, abi["textBoxBytes"])
        self.assertEqual(offsets["x"], 0)
        self.assertEqual(offsets["y"], abi["textBoxYOffset"])
        self.assertEqual(offsets["score"], abi["textBoxScoreOffset"])

    # ── marshalling ─────────────────────────────────────────────────────────

    def test_ocr_text_uses_the_authoritative_text_len(self):
        ocr = self.observations["ocr"]
        self.assertEqual(ocr["plain"], "abcde")
        # A NUL scan would yield 'ab'; text_len says 5, so the NUL is data.
        self.assertEqual(ocr["embeddedNul"], "ab\u0000cd")
        self.assertEqual(ocr["multibyte"], "中文")

    def test_ocr_reports_float_and_int_fields_at_their_offsets(self):
        ocr = self.observations["ocr"]
        self.assertEqual(ocr["plainBox"], [1.5, 2.25, 3, 4, 5, 6, 7, 8.125])
        self.assertAlmostEqual(ocr["plainConfidence"], 0.875, places=6)

    def test_ocr_text_len_beyond_the_struct_is_clamped(self):
        self.assertEqual(self.observations["ocr"]["clampedLength"], EXPECTED_ABI["textCapacity"])

    def test_text_boxes_decode_at_the_thirty_six_byte_stride(self):
        boxes = self.observations["boxes"]
        self.assertEqual(len(boxes), 2)
        self.assertEqual(boxes[0]["x"], [1, 2, 3, 4])
        self.assertEqual(boxes[0]["y"], [0, 0, 0, 0])
        self.assertEqual(boxes[1]["x"], [11, 12, 13, 14])
        self.assertEqual(boxes[1]["y"], [21, 22, 23, 24])
        self.assertAlmostEqual(boxes[0]["score"], 0.9, places=6)
        self.assertAlmostEqual(boxes[1]["score"], 0.5, places=6)

    def test_rec_buffer_is_nul_terminated_by_contract(self):
        rec = self.observations["rec"]
        self.assertEqual(rec["nul"], "hi")
        self.assertEqual(rec["multibyte"], "中文")

    def test_inconsistent_image_buffer_never_reaches_the_core(self):
        message = self.observations["imageError"]
        self.assertIsNotNone(message, "a 5-byte RGB buffer for 2x2 must be rejected")
        self.assertIn("12", message)

    # ── missing core = hard error (C14) ─────────────────────────────────────

    def test_missing_glue_and_wasm_is_a_distinct_hard_error(self):
        missing = self.observations["missing"]
        self.assertEqual(missing["code"], "KYLIN_WASM_MISSING")
        self.assertIn("kylin_ocr.js", missing["message"])
        self.assertIn("kylin_ocr.wasm", missing["message"])
        self.assertIn("no JavaScript fallback", missing["message"])

    def test_glue_without_wasm_names_the_absent_artefact(self):
        glue_only = self.observations["glueOnly"]
        self.assertEqual(glue_only["code"], "KYLIN_WASM_MISSING")
        self.assertIn("kylin_ocr.wasm", glue_only["message"])
        self.assertNotIn("kylin_ocr.js", glue_only["message"])

    def test_unusable_glue_is_a_load_failure_not_a_missing_artefact(self):
        broken = self.observations["brokenGlue"]
        self.assertEqual(broken["code"], "KYLIN_WASM_LOAD_FAILED")
        self.assertIn("MODULARIZE", broken["message"])

    def test_core_missing_one_symbol_fails_at_load_time(self):
        """cwrap is lazy, so a missing export must be detected by the binding."""
        gap = self.observations["symbolGap"]
        self.assertEqual(gap["code"], "KYLIN_WASM_SYMBOL_MISSING")
        self.assertIn("kylin_ocr_recognize", gap["message"])
        self.assertIn("EXPORTED_FUNCTIONS", gap["message"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
