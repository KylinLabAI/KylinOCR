#!/usr/bin/env python3
"""Internal provider SPI regression test for the core OCR facade (TODO-021)."""

import ctypes
import os
import platform
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
_arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
_os = {"Darwin": "darwin", "Linux": "linux"}.get(platform.system(), "windows")
LIB_DIR = REPO_ROOT / "build" / (_os + "-" + _arch) / "release" / "stage" / "lib"

OK = 0
INVALID_ARGUMENT = 1
BUFFER_TOO_SMALL = 7


class Capabilities(ctypes.Structure):
    _fields_ = [("has_bbox", ctypes.c_int), ("has_confidence", ctypes.c_int),
                ("has_reading_order", ctypes.c_int), ("supports_tables", ctypes.c_int),
                ("supports_pdf", ctypes.c_int), ("has_usage", ctypes.c_int),
                ("max_image_bytes", ctypes.c_int), ("max_image_side_px", ctypes.c_int),
                ("orientation_modes", ctypes.c_uint32), ("is_offline", ctypes.c_int),
                ("vendor_model_id", ctypes.c_char * 64),
                ("language_coverage", ctypes.c_char * 128)]


class Descriptor(ctypes.Structure):
    _fields_ = [("id", ctypes.c_char * 96), ("type", ctypes.c_char * 16),
                ("display_name", ctypes.c_char * 96), ("platforms", ctypes.c_uint32),
                ("available", ctypes.c_int), ("skip_reason", ctypes.c_char * 256),
                ("payload_bytes", ctypes.c_int), ("capabilities", Capabilities)]


class Policy(ctypes.Structure):
    _fields_ = [("struct_size", ctypes.c_uint32), ("flags", ctypes.c_uint32),
                ("max_image_bytes", ctypes.c_int), ("max_image_side_px", ctypes.c_int)]


class Block(ctypes.Structure):
    _fields_ = [("fields", ctypes.c_uint32), ("box", ctypes.c_float * 8),
                ("confidence", ctypes.c_float), ("reading_order", ctypes.c_int),
                ("text_len", ctypes.c_int), ("text", ctypes.c_char * 1024)]


class Summary(ctypes.Structure):
    _fields_ = [("struct_size", ctypes.c_uint32), ("fields", ctypes.c_uint32),
                ("usage_tokens", ctypes.c_int64)]


CREATE = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(Policy),
                          ctypes.POINTER(ctypes.c_void_p))
RECOGNIZE = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                             ctypes.c_int, ctypes.c_int, ctypes.c_void_p,
                             ctypes.POINTER(Block), ctypes.c_int,
                             ctypes.POINTER(ctypes.c_int), ctypes.POINTER(Summary))
DESTROY = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
LAST_ERROR = ctypes.CFUNCTYPE(ctypes.c_char_p, ctypes.c_void_p)


class Vtable(ctypes.Structure):
    _fields_ = [("struct_size", ctypes.c_uint32), ("spi_version", ctypes.c_uint32),
                ("create", CREATE), ("recognize", RECOGNIZE), ("destroy", DESTROY),
                ("last_error", LAST_ERROR)]


@CREATE
def provider_create(_user_data, _policy, out_state):
    out_state[0] = ctypes.c_void_p(1)
    return OK


@RECOGNIZE
def provider_recognize(_state, _rgb, _w, _h, _options, blocks, max_blocks,
                       out_count, summary):
    out_count[0] = 2
    if not blocks or max_blocks < 2:
        return BUFFER_TOO_SMALL
    for index in range(2):
        block = blocks[index]
        block.fields = 0x07
        for i in range(8):
            block.box[i] = 1.0
        block.confidence = 0.75
        block.reading_order = -1
        block.text_len = 1
        ctypes.memmove(block.text, b"x", 1)
    if summary:
        summary.contents.fields = 1
        summary.contents.usage_tokens = 7
    return OK


@DESTROY
def provider_destroy(_state):
    pass


@LAST_ERROR
def provider_last_error(_state):
    return None


class FacadeSpiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = LIB_DIR / ("kylin_ocr_facade.dll" if sys.platform == "win32" else
                          ("libkylin_ocr_facade.dylib" if sys.platform == "darwin" else
                           "libkylin_ocr_facade.so"))
        if not path.is_file():
            raise unittest.SkipTest("staged facade library not present")
        if sys.platform == "win32":
            os.add_dll_directory(str(LIB_DIR))
        cls.lib = ctypes.CDLL(str(path))
        lib = cls.lib
        lib.kylin_ocr_catalog_find.argtypes = [ctypes.c_char_p, ctypes.POINTER(Descriptor)]
        lib.kylin_ocr_catalog_find.restype = ctypes.c_int
        lib.kylin_ocr_engine_create.argtypes = [ctypes.c_char_p, ctypes.c_char_p,
                                                ctypes.POINTER(Policy), ctypes.POINTER(ctypes.c_void_p)]
        lib.kylin_ocr_engine_create.restype = ctypes.c_int
        lib.kylin_ocr_engine_recognize.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                   ctypes.c_int, ctypes.c_int,
                                                   ctypes.c_void_p, ctypes.POINTER(Block),
                                                   ctypes.c_int, ctypes.POINTER(ctypes.c_int),
                                                   ctypes.POINTER(Summary)]
        lib.kylin_ocr_engine_recognize.restype = ctypes.c_int
        lib.kylin_ocr_engine_destroy.argtypes = [ctypes.c_void_p]
        lib.kylin_ocr_register_provider.argtypes = [ctypes.POINTER(Descriptor),
                                                    ctypes.POINTER(Vtable), ctypes.c_void_p]
        lib.kylin_ocr_register_provider.restype = ctypes.c_int

        descriptor = Descriptor()
        descriptor.id = b"system/apple-vision"
        descriptor.type = b"system"
        descriptor.display_name = b"Test provider"
        descriptor.available = 1
        descriptor.capabilities.has_confidence = 1
        descriptor.capabilities.has_usage = 1
        descriptor.capabilities.is_offline = 0
        vtable = Vtable(ctypes.sizeof(Vtable), 1, provider_create, provider_recognize,
                        provider_destroy, provider_last_error)
        rc = lib.kylin_ocr_register_provider(
            ctypes.byref(descriptor), ctypes.byref(vtable), None)
        if rc != OK:
            raise RuntimeError("provider SPI registration failed: %d" % rc)
        duplicate = lib.kylin_ocr_register_provider(
            ctypes.byref(descriptor), ctypes.byref(vtable), None)
        if duplicate != INVALID_ARGUMENT:
            raise RuntimeError("duplicate provider id was not rejected: %d" % duplicate)

    def test_spi_registration_buffer_gating_and_late_registration(self):
        found = Descriptor()
        self.assertEqual(self.lib.kylin_ocr_catalog_find(b"system/apple-vision",
                                                         ctypes.byref(found)), OK)
        self.assertEqual(found.available, 1)

        policy = Policy(ctypes.sizeof(Policy), 1, 0, 0)
        engine = ctypes.c_void_p()
        self.assertEqual(self.lib.kylin_ocr_engine_create(
            b"system", b"apple-vision",
                                                          ctypes.byref(policy),
                                                          ctypes.byref(engine)), OK)
        try:
            rgb = (ctypes.c_uint8 * 12)()
            count = ctypes.c_int(0)
            self.assertEqual(self.lib.kylin_ocr_engine_recognize(
                engine, rgb, 2, 2, None, None, 0, ctypes.byref(count), None),
                BUFFER_TOO_SMALL)
            self.assertEqual(count.value, 2)

            blocks = (Block * 2)()
            summary = Summary(struct_size=ctypes.sizeof(Summary))
            self.assertEqual(self.lib.kylin_ocr_engine_recognize(
                engine, rgb, 2, 2, None, blocks, 2, ctypes.byref(count),
                ctypes.byref(summary)), OK)
            self.assertEqual(summary.struct_size, ctypes.sizeof(Summary))
            self.assertEqual(summary.usage_tokens, 7)
            for block in blocks:
                self.assertEqual(block.fields & 0x01, 0)
                self.assertNotEqual(block.fields & 0x02, 0)
                self.assertEqual(sum(block.box), 0.0)
        finally:
            self.lib.kylin_ocr_engine_destroy(engine)

        late = Descriptor()
        late.id = b"system/late-provider"
        late.type = b"system"
        late.available = 1
        self.assertEqual(self.lib.kylin_ocr_register_provider(
            ctypes.byref(late), ctypes.byref(Vtable(ctypes.sizeof(Vtable), 1,
                provider_create, provider_recognize, provider_destroy, provider_last_error)),
            None), INVALID_ARGUMENT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
