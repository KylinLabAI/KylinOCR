#!/usr/bin/env python3
"""Offline contract + E2E tests for the generic OCR facade (TODO-021).

Loads the staged `kylin_ocr_facade` library through ctypes, checks the
catalog/create/recognize/close contract from docs/engineering/api.md, and runs
a real local-AI recognition through the facade without exposing model paths to
the caller. Set KYLIN_OCR_LIB_DIR to override the staged library directory.
"""

import ctypes
import os
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
LIB_DIR = Path(os.environ.get("KYLIN_OCR_LIB_DIR", "") or
               REPO_ROOT / "build" / "windows-x64" / "release" / "stage" / "lib")
DESCRIPTOR_MAX = 96
REASON_MAX = 256
NAME_MAX = 96
TYPE_MAX = 16
VENDOR_MAX = 64
LANG_MAX = 128

OK = 0
INVALID_ARGUMENT = 1
NOT_FOUND = 2
UNAVAILABLE = 3
POLICY_DENIED = 4
BUFFER_TOO_SMALL = 7


class Capabilities(ctypes.Structure):
    _fields_ = [
        ("has_bbox", ctypes.c_int),
        ("has_confidence", ctypes.c_int),
        ("has_reading_order", ctypes.c_int),
        ("supports_tables", ctypes.c_int),
        ("supports_pdf", ctypes.c_int),
        ("has_usage", ctypes.c_int),
        ("max_image_bytes", ctypes.c_int),
        ("max_image_side_px", ctypes.c_int),
        ("orientation_modes", ctypes.c_uint32),
        ("is_offline", ctypes.c_int),
        ("vendor_model_id", ctypes.c_char * VENDOR_MAX),
        ("language_coverage", ctypes.c_char * LANG_MAX),
    ]


class Descriptor(ctypes.Structure):
    _fields_ = [
        ("id", ctypes.c_char * DESCRIPTOR_MAX),
        ("type", ctypes.c_char * TYPE_MAX),
        ("display_name", ctypes.c_char * NAME_MAX),
        ("platforms", ctypes.c_uint32),
        ("available", ctypes.c_int),
        ("skip_reason", ctypes.c_char * REASON_MAX),
        ("payload_bytes", ctypes.c_int),
        ("capabilities", Capabilities),
    ]


class Policy(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("max_image_bytes", ctypes.c_int),
        ("max_image_side_px", ctypes.c_int),
    ]


class Options(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("language_hint", ctypes.c_char_p),
        ("orientation_hint", ctypes.c_int),
    ]


class Block(ctypes.Structure):
    _fields_ = [
        ("fields", ctypes.c_uint32),
        ("box", ctypes.c_float * 8),
        ("confidence", ctypes.c_float),
        ("reading_order", ctypes.c_int),
        ("text_len", ctypes.c_int),
        ("text", ctypes.c_char * 1024),
    ]


class Summary(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("fields", ctypes.c_uint32),
        ("usage_tokens", ctypes.c_int64),
    ]


def facade_path():
    if sys.platform == "win32":
        return LIB_DIR / "kylin_ocr_facade.dll"
    if sys.platform == "darwin":
        return LIB_DIR / "libkylin_ocr_facade.dylib"
    return LIB_DIR / "libkylin_ocr_facade.so"


class FacadeContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not facade_path().is_file():
            raise unittest.SkipTest("staged facade library not present")
        models = REPO_ROOT / "core" / "local" / "models"
        os.environ.setdefault("KYLIN_OCR_MODEL_DIR", str(models))
        if sys.platform == "win32":
            os.add_dll_directory(str(LIB_DIR))
            runtime = os.environ.get("ONNXRUNTIME_LIBDIR", "")
            if runtime and Path(runtime).is_dir():
                os.add_dll_directory(runtime)
        cls.lib = ctypes.CDLL(str(facade_path()))
        cls.bind()
        cls.lib.kylin_ocr_engine_reset_last_error()

    @classmethod
    def bind(cls):
        lib = cls.lib
        lib.kylin_ocr_facade_version.restype = ctypes.c_int
        lib.kylin_ocr_catalog_count.restype = ctypes.c_int
        lib.kylin_ocr_catalog_describe.argtypes = [ctypes.c_int, ctypes.POINTER(Descriptor)]
        lib.kylin_ocr_catalog_describe.restype = ctypes.c_int
        lib.kylin_ocr_catalog_find.argtypes = [ctypes.c_char_p, ctypes.POINTER(Descriptor)]
        lib.kylin_ocr_catalog_find.restype = ctypes.c_int
        lib.kylin_ocr_engine_create.argtypes = [ctypes.c_char_p, ctypes.c_char_p,
                                                ctypes.POINTER(Policy), ctypes.POINTER(ctypes.c_void_p)]
        lib.kylin_ocr_engine_create.restype = ctypes.c_int
        lib.kylin_ocr_engine_recognize.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                   ctypes.c_int, ctypes.c_int,
                                                   ctypes.POINTER(Options), ctypes.POINTER(Block),
                                                   ctypes.c_int, ctypes.POINTER(ctypes.c_int),
                                                   ctypes.POINTER(Summary)]
        lib.kylin_ocr_engine_recognize.restype = ctypes.c_int
        lib.kylin_ocr_engine_capabilities.argtypes = [ctypes.c_void_p]
        lib.kylin_ocr_engine_capabilities.restype = ctypes.POINTER(Capabilities)
        lib.kylin_ocr_engine_destroy.argtypes = [ctypes.c_void_p]
        lib.kylin_ocr_engine_last_error_code.restype = ctypes.c_int
        lib.kylin_ocr_engine_last_error_message.restype = ctypes.c_char_p
        lib.kylin_ocr_engine_reset_last_error.argtypes = []

    def test_version_and_catalog(self):
        self.assertEqual(self.lib.kylin_ocr_facade_version(), 1)
        count = self.lib.kylin_ocr_catalog_count()
        self.assertGreaterEqual(count, 10)  # v4 retired: 10 descriptors
        ids = []
        for index in range(count):
            descriptor = Descriptor()
            self.assertEqual(self.lib.kylin_ocr_catalog_describe(index, ctypes.byref(descriptor)), OK)
            ids.append(descriptor.id.decode("utf-8"))
        self.assertIn("localAi/ppocr-v6-small", ids)
        self.assertNotIn("localAi/ppocr-v4", ids)
        self.assertIn("cloud/qwen", ids)
        self.assertIn("system/apple-vision", ids)

    def test_skip_reason_and_policy_gate(self):
        for implementation in (b"ppocr-v6-tiny", b"ppocr-v6-medium"):
            descriptor = Descriptor()
            self.assertEqual(
                self.lib.kylin_ocr_catalog_find(
                    b"localAi/" + implementation, ctypes.byref(descriptor)), OK)
            self.assertEqual(descriptor.available, 1)
            self.assertEqual(descriptor.skip_reason.decode("utf-8"), "")

        # TODO-037: channel-policy gating removed — cloud engines create with
        # a NULL policy; the flags stay defined but are advisory only.
        engine = ctypes.c_void_p()
        self.lib.kylin_ocr_engine_reset_last_error()
        # TODO-037: the policy gate is gone — the cloud provider's own
        # credential/profile validation decides (CONFIG/AUTH here, never
        # POLICY_DENIED for channel selection).
        rc = self.lib.kylin_ocr_engine_create(b"cloud", b"deepseek", None,
                                              ctypes.byref(engine))
        # The provider's own credential/profile validation decides the outcome
        # (CONFIG/AUTH without a profile) — never POLICY_DENIED for channels.
        self.assertNotEqual(rc, POLICY_DENIED)
        self.lib.kylin_ocr_engine_destroy(engine)
        self.lib.kylin_ocr_engine_reset_last_error()
        self.assertEqual(self.lib.kylin_ocr_engine_last_error_code(), OK)

    def test_discover_create_recognize_close(self):
        policy = Policy(struct_size=ctypes.sizeof(Policy), flags=0,
                        max_image_bytes=0, max_image_side_px=0)
        engine = ctypes.c_void_p()
        rc = self.lib.kylin_ocr_engine_create(b"localAi", b"ppocr-v6-tiny",
                                              ctypes.byref(policy), ctypes.byref(engine))
        self.assertEqual(rc, OK, self.lib.kylin_ocr_engine_last_error_message())
        try:
            capabilities = self.lib.kylin_ocr_engine_capabilities(engine)
            self.assertNotEqual(capabilities, None)
            self.assertEqual(capabilities.contents.has_bbox, 1)
            pixels = (ctypes.c_uint8 * (16 * 16 * 3))()
            count = ctypes.c_int(-1)
            self.assertEqual(self.lib.kylin_ocr_engine_recognize(
                engine, pixels, 16, 16, None, None, 0, ctypes.byref(count), None), OK)
            self.assertGreaterEqual(count.value, 0)
        finally:
            self.lib.kylin_ocr_engine_destroy(engine)

    def test_v6_tiers_create_and_recognize(self):
        policy = Policy(struct_size=ctypes.sizeof(Policy), flags=0,
                        max_image_bytes=0, max_image_side_px=0)
        pixels = (ctypes.c_uint8 * (16 * 16 * 3))()
        for implementation in (b"ppocr-v6-tiny", b"ppocr-v6-medium"):
            engine = ctypes.c_void_p()
            self.lib.kylin_ocr_engine_reset_last_error()
            rc = self.lib.kylin_ocr_engine_create(b"localAi", implementation,
                                                  ctypes.byref(policy),
                                                  ctypes.byref(engine))
            self.assertEqual(rc, OK, self.lib.kylin_ocr_engine_last_error_message())
            try:
                count = ctypes.c_int(-1)
                self.assertEqual(self.lib.kylin_ocr_engine_recognize(
                    engine, pixels, 16, 16, None, None, 0,
                    ctypes.byref(count), None), OK)
                self.assertGreaterEqual(count.value, 0)
            finally:
                self.lib.kylin_ocr_engine_destroy(engine)


if __name__ == "__main__":
    unittest.main(verbosity=2)
