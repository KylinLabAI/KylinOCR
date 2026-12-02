#!/usr/bin/env python3
"""Thin-wrapper parity test for the Python facade binding (TODO-021)."""

import ctypes
import os
import platform
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "wrappers" / "python"))

# Host-native staged lib dir (same convention as test/core/run_test.py);
# never hardcode one platform's slug.
_slug = {
    "Darwin": "darwin-arm64" if platform.machine() == "arm64" else "darwin-x64",
    "Linux": "linux-x64",
}.get(platform.system(), "windows-x64")
stage = REPO_ROOT / "build" / _slug / "release" / "stage" / "lib"
if not os.environ.get("KYLIN_OCR_LIB_DIR") and stage.is_dir():
    os.environ["KYLIN_OCR_LIB_DIR"] = str(stage)
os.environ.setdefault("KYLIN_OCR_MODEL_DIR", str(REPO_ROOT / "core" / "local" / "models"))

from kylin_ocr import facade  # noqa: E402


class PythonFacadeBindingTest(unittest.TestCase):
    def test_catalog_and_typed_error(self):
        self.assertEqual(facade.facade_version(), 1)
        descriptors = facade.catalog()
        ids = {descriptor.id for descriptor in descriptors}
        self.assertIn("localAi/ppocr-v6-small", ids)
        self.assertNotIn("localAi/ppocr-v4", ids)
        self.assertIn("cloud/qwen", ids)
        tiny = facade.find("localAi/ppocr-v6-tiny")
        self.assertEqual(tiny.available, 1)
        self.assertEqual(tiny.skip_reason, "")
        # TODO-037: channel gating removed — a zero-flag policy no longer
        # yields POLICY_DENIED; the provider's own credential validation
        # decides the outcome.
        with self.assertRaises(facade.OcrError) as caught:
            facade.create("cloud", "deepseek")
        self.assertNotEqual(caught.exception.code, facade.OcrError.POLICY_DENIED)


class FakeLib:
    """Minimal native stub: two blocks, one count-probe round trip."""

    def kylin_ocr_engine_recognize(self, _engine, _rgb, _w, _h, _options,
                                   blocks, max_blocks, count, summary):
        count._obj.value = 2
        if blocks is None or max_blocks < 2:
            return facade.OcrError.BUFFER_TOO_SMALL
        for index in range(2):
            block = blocks[index]
            block.fields = facade._BLOCK_FIELD_CONFIDENCE if hasattr(
                facade, "_BLOCK_FIELD_CONFIDENCE") else 0x02
            block.confidence = 0.5
            block.text_len = 1
            ctypes.memmove(block.text, b"a", 1)
        if summary:
            summary._obj.fields = 1
            summary._obj.usage_tokens = 3
        return facade.OcrError.OK

    def kylin_ocr_engine_destroy(self, _engine):
        pass


class PythonFacadeRecognizeTest(unittest.TestCase):
    def test_probe_then_fill(self):
        with mock.patch.object(facade, "_lib", return_value=FakeLib()):
            engine = facade.Engine(ctypes.c_void_p(1))
            blocks, summary = engine.recognize((ctypes.c_uint8 * 12)(), 2, 2)
            engine.close()
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0].text, "a")
        self.assertEqual(summary.usage_tokens, 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
