"""kylin_ocr — thin Python (ctypes) binding for the KylinOCR native core.

Iron rule (kylin-sdk-architecture.md): zero OCR logic. This package only
marshals native types and bridges lifecycle over ``libkylin_ocr`` /
``libkylin_cls`` — the C ABI declared in
``core/local/OCR/PaddleOCR/include/kylin_ocr.h`` and
``core/local/RotationDetect/PaddleDetect/cls/include/kylin_cls.h``.

The native libraries are platform-specific and published as separate
per-platform assets (``kylinocr-<ver>-<os>-<arch>.tar.gz``). Set
``KYLIN_OCR_LIB_DIR`` to the directory holding ``libkylin_ocr.{so,dylib,dll}``
and ``libkylin_cls.{so,dylib,dll}`` before calling the API, or drop the libs
next to this package / under a ``lib/`` subdir.
"""

import ctypes
import os

__all__ = [
    "KylinOcr", "KylinCls", "KylinOcrResult", "rotate180",
    "last_ocr_error", "last_cls_error", "set_lib_dir",
]

_LIB_DIR = os.environ.get("KYLIN_OCR_LIB_DIR", "").strip()
_libs = {"kylin_ocr": None, "kylin_cls": None}


def set_lib_dir(path):
    """Override the directory searched for the native shared libraries."""
    global _LIB_DIR
    _LIB_DIR = path
    for key in list(_libs):
        _libs[key] = None  # force re-resolution on next use


def _find_lib(name):
    candidates = []
    if _LIB_DIR:
        candidates.append(_LIB_DIR)
    here = os.path.dirname(os.path.abspath(__file__))
    candidates.append(here)
    candidates.append(os.path.join(here, "lib"))
    candidates.append("")  # system loader path
    for base in candidates:
        for ext in (".dylib", ".so", ".dll"):
            p = os.path.join(base, "lib" + name + ext) if base else "lib" + name + ext
            if os.path.exists(p):
                return p
    return None


def _load(name):
    if _libs[name] is None:
        path = _find_lib(name)
        if path is None:
            raise RuntimeError(
                "cannot locate lib%s — set KYLIN_OCR_LIB_DIR to the directory "
                "holding lib%s.{so,dylib,dll}" % (name, name))
        _libs[name] = ctypes.CDLL(path)
    return _libs[name]


# The C ABI takes `const uint8_t*`, which ctypes declares as POINTER(c_uint8);
# that prototype accepts ONLY an exact c_uint8 array — bytes, bytearray,
# memoryview and create_string_buffer are all rejected with
# "expected LP_c_ubyte instance instead of ...". So every ordinary Python
# buffer is marshalled here, exactly once, at the boundary.
_BYTE_ARRAYS = (ctypes.c_uint8, ctypes.c_char)


def _buf(data):
    """Return a `uint8*` image buffer ctypes will accept (copying if needed)."""
    if isinstance(data, ctypes.Array):
        if type(data)._type_ not in _BYTE_ARRAYS:
            raise TypeError("image buffer array must be c_uint8, not %s"
                            % type(data)._type_.__name__)
        return data
    try:
        n = memoryview(data).nbytes
    except TypeError:
        raise TypeError("image buffer must support the buffer protocol, got %s"
                        % type(data).__name__)
    return (ctypes.c_uint8 * n).from_buffer_copy(data)


class KylinOcrResult(ctypes.Structure):
    # Mirror of `struct KylinOcrResult` in kylin_ocr.h (no padding: char[1024]
    # is 1-byte aligned, float after it lands on a 4-byte boundary).
    _fields_ = [
        ("box", ctypes.c_float * 8),
        ("text_len", ctypes.c_int),
        ("text", ctypes.c_char * 1024),
        ("confidence", ctypes.c_float),
    ]


def _ocr_lib():
    lib = _load("kylin_ocr")
    if not hasattr(lib, "_wrapped"):
        lib.kylin_ocr_create.restype = ctypes.c_void_p
        lib.kylin_ocr_create.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p]
        lib.kylin_ocr_recognize.restype = ctypes.c_int
        lib.kylin_ocr_recognize.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8), ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(KylinOcrResult), ctypes.c_int, ctypes.POINTER(ctypes.c_int),
        ]
        lib.kylin_ocr_destroy.restype = None
        lib.kylin_ocr_destroy.argtypes = [ctypes.c_void_p]
        lib.kylin_image_rotate180.restype = None
        lib.kylin_image_rotate180.argtypes = [
            ctypes.POINTER(ctypes.c_uint8), ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_uint8),
        ]
        lib.kylin_ocr_last_error_message.restype = ctypes.c_char_p
        lib.kylin_ocr_last_error_message.argtypes = []
        lib._wrapped = True
    return lib


def _enc(p):
    return p.encode("utf-8") if isinstance(p, str) else p


class KylinOcr:
    """Combined det+rec OCR engine (wraps ``KylinOcr*`` from kylin_ocr.h)."""

    def __init__(self, det_model_path, rec_model_path, dict_path):
        lib = _ocr_lib()
        self._handle = lib.kylin_ocr_create(
            _enc(det_model_path), _enc(rec_model_path), _enc(dict_path))
        if not self._handle:
            raise RuntimeError("kylin_ocr_create failed: %s" % last_ocr_error())

    def recognize(self, rgb_data, width, height, max_results=256):
        """Run det+rec on RGB HWC uint8 data; returns a list of result dicts."""
        lib = _ocr_lib()
        out = (KylinOcrResult * max_results)()
        count = ctypes.c_int(0)
        rc = lib.kylin_ocr_recognize(
            self._handle, _buf(rgb_data), width, height, out, max_results,
            ctypes.byref(count))
        if rc != 0:
            raise RuntimeError("kylin_ocr_recognize failed: %s" % last_ocr_error())
        results = []
        for i in range(count.value):
            r = out[i]
            results.append({
                "box": [r.box[j] for j in range(8)],
                "text": r.text[:r.text_len].decode("utf-8", "replace"),
                "confidence": r.confidence,
            })
        return results

    def __del__(self):
        handle = getattr(self, "_handle", None)
        if handle:
            try:
                _ocr_lib().kylin_ocr_destroy(handle)
            except Exception:
                pass


def rotate180(src_rgb, width, height):
    """Rotate an RGB HWC uint8 buffer 180° (core compute — never reimplement)."""
    lib = _ocr_lib()
    out = (ctypes.c_uint8 * (width * height * 3))()
    lib.kylin_image_rotate180(_buf(src_rgb), width, height, out)
    return bytes(out)


def last_ocr_error():
    return _ocr_lib().kylin_ocr_last_error_message().decode("utf-8", "replace")


# --- rotation classification (kylin_cls.h) ---

def _cls_lib():
    lib = _load("kylin_cls")
    if not hasattr(lib, "_wrapped"):
        lib.kylin_cls_create.restype = ctypes.c_void_p
        lib.kylin_cls_create.argtypes = [ctypes.c_char_p]
        lib.kylin_cls_classify.restype = ctypes.c_int
        lib.kylin_cls_classify.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8), ctypes.c_int, ctypes.c_int]
        lib.kylin_cls_destroy.restype = None
        lib.kylin_cls_destroy.argtypes = [ctypes.c_void_p]
        lib.kylin_cls_last_error_message.restype = ctypes.c_char_p
        lib.kylin_cls_last_error_message.argtypes = []
        lib._wrapped = True
    return lib


class KylinCls:
    """Direction classifier (wraps ``KylinCls*`` from kylin_cls.h)."""

    def __init__(self, model_path):
        lib = _cls_lib()
        self._handle = lib.kylin_cls_create(_enc(model_path))
        if not self._handle:
            raise RuntimeError("kylin_cls_create failed: %s" % last_cls_error())

    def classify(self, rgb_data, width, height):
        """Return 0 = upright (0°), 1 = upside-down (180°); raises on error (-1)."""
        lib = _cls_lib()
        rc = lib.kylin_cls_classify(self._handle, _buf(rgb_data), width, height)
        if rc == -1:
            raise RuntimeError("kylin_cls_classify failed: %s" % last_cls_error())
        return rc

    def __del__(self):
        handle = getattr(self, "_handle", None)
        if handle:
            try:
                _cls_lib().kylin_cls_destroy(handle)
            except Exception:
                pass


def last_cls_error():
    return _cls_lib().kylin_cls_last_error_message().decode("utf-8", "replace")
