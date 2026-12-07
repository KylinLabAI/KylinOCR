"""kylin_ocr — thin Python (ctypes) binding for the KylinOCR native core.

Iron rule (kylin-sdk-architecture.md): zero OCR logic. This package only
marshals native types and bridges lifecycle over ``libkylin_ocr`` /
``libkylin_cls`` / ``libkylin_det`` / ``libkylin_rec`` — the C ABI declared in
``core/local/OCR/PaddleOCR/include/kylin_ocr.h``,
``core/local/OCR/PaddleOCR/det/include/kylin_det.h``,
``core/local/OCR/PaddleOCR/rec/include/kylin_rec.h`` and
``core/local/RotationDetect/PaddleDetect/cls/include/kylin_cls.h``.

The native libraries are platform-specific and published as separate
per-platform assets (``kylinocr-<ver>-<os>-<arch>.tar.gz``). This binding
resolves them from the application package (``<version>/lib/<os>-<arch>/``),
the package directory, or the in-repo app-owned stage
(``build/<os>-<arch>/<config>/stage/lib``). Use ``set_lib_dir()`` for an
explicit in-process override; no module-location environment variable is
required.
"""

import ctypes
import os
import platform
from pathlib import Path

__all__ = [
    "KylinOcr", "KylinCls", "KylinDet", "KylinRec",
    "KylinOcrResult", "KylinTextBox", "rotate180",
    "last_ocr_error", "last_cls_error", "last_det_error", "last_rec_error",
    "set_lib_dir", "KylinCloud", "last_cloud_error", "cloud_available",
]

_LIB_DIR = ""
_libs = {"kylin_ocr": None, "kylin_cls": None,
         "kylin_det": None, "kylin_rec": None, "kylin_cloud": None}


def set_lib_dir(path):
    """Override the directory searched for the native shared libraries.

    Must be called BEFORE creating any engine. Existing engines keep the library
    image they were created with; switching underneath them would destroy a
    handle through a different library's heap, and switching to a directory with
    no libraries at all makes ``__del__`` unable to release them.
    """
    global _LIB_DIR
    _LIB_DIR = path
    for key in list(_libs):
        _libs[key] = None  # force re-resolution on next use


# CMake emits a `lib` prefix everywhere EXCEPT Windows, where the artifact is
# `kylin_ocr.dll` (the Dart loader names this case explicitly). Probe both spellings.
_LIB_EXTS = (".dll",) if os.name == "nt" else (".dylib", ".so")
_LIB_PREFIXES = ("", "lib") if os.name == "nt" else ("lib", "")
_LIB_NAMES = [prefix + "{name}" + ext
              for ext in _LIB_EXTS for prefix in _LIB_PREFIXES]


def _store_slug():
    """The store's `<os>-<arch>` slug for THIS host.

    Must match publish.py / dedup.py (`darwin`, `linux`, `windows`, `android`,
    `ios`, `ohos`; `x64`, `arm64`): the core slice is materialized under exactly
    this name, so the binding looks for that directory.
    """
    system = platform.system().lower()
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
    if system == "windows":
        return "windows-" + arch
    if system == "darwin":
        return "darwin-" + arch
    rel = ""
    if hasattr(os, "uname"):
        rel = (os.uname().release or "").lower()
    if "android" in rel:
        return "android-" + arch
    if "ohos" in rel or "harmony" in rel:
        return "ohos-" + arch
    return "linux-" + arch


def _repo_stage_dirs():
    """App-owned build stage candidates used by in-repo tests and samples."""
    repo = Path(__file__).resolve().parent.parents[2]
    slug = _store_slug()
    configs = ("release", "debug", "relwithdebinfo", "minsizerel", "asan", "tsan")
    return [repo / "build" / slug / config / "stage" / "lib" for config in configs]


def _find_lib(name):
    names = [n.format(name=name) for n in _LIB_NAMES]
    bases = []
    if _LIB_DIR:
        bases.append(_LIB_DIR)
    here = os.path.dirname(os.path.abspath(__file__))
    # Assembled version root (layered model / A'): this binding is published at
    # <version>/python/, and the core slice for this host is assembled at
    # <version>/lib/<slug>/ — i.e. ../../lib/<slug> from the package directory.
    bases.append(os.path.normpath(
        os.path.join(here, "..", "..", "lib", _store_slug())))
    bases.extend(str(directory) for directory in _repo_stage_dirs())
    bases.append(here)
    bases.append(os.path.join(here, "lib"))
    for base in bases:
        for filename in names:
            path = os.path.join(base, filename)
            if os.path.exists(path):
                return path
    # Nothing on disk: hand the platform loader a bare name so it can use its
    # standard search path (`os.path.exists` cannot see that path). `_load`
    # turns a failure into our own message.
    return names[0]


def _load(name):
    if _libs[name] is None:
        path = _find_lib(name)
        try:
            _libs[name] = ctypes.CDLL(path)
        except OSError as exc:
            raise RuntimeError(
                "cannot load lib%s (%s) — install the core slice beside the package "
                "or build it into the app-owned stage: %s" % (name, path, exc))
    return _libs[name]


def _buf(data, expected_len):
    """Return a `uint8*` image buffer ctypes will accept.

    The C ABI takes `const uint8_t*`, which ctypes declares as POINTER(c_uint8);
    that prototype accepts ONLY an exact c_uint8 array — bytes, bytearray,
    memoryview and create_string_buffer are all rejected with
    "expected LP_c_ubyte instance instead of ...". So every ordinary Python
    buffer is marshalled here, exactly once, at the boundary.

    `expected_len` is `width * height * 3`: it is what keeps a ctypes scalar or
    pointer (whose buffer view reports raw address/value bytes) from being
    passed to native code as pixel data.
    """
    if isinstance(data, ctypes.Array):
        element = type(data)._type_
        if element is ctypes.c_char:
            data = bytes(data)  # byte-for-byte identical, wrong ctypes type
        elif element is not ctypes.c_uint8:
            raise TypeError("image buffer array must be c_uint8, not %s"
                            % element.__name__)
    try:
        view = memoryview(data)
    except TypeError:
        raise TypeError("image buffer must support the buffer protocol, got %s"
                        % type(data).__name__)
    if view.ndim != 1 or view.itemsize != 1:
        # ctypes scalars and pointers report ndim=0 / itemsize>1 here: they are
        # addresses and values, never image data.
        raise TypeError("image buffer must be a flat byte view, got %s "
                        "(ndim=%d, itemsize=%d)" % (type(data).__name__,
                                                    view.ndim, view.itemsize))
    if not view.c_contiguous:
        data = bytes(view)  # strided views cannot be copied by ctypes
        view = memoryview(data)
    if view.nbytes != expected_len:
        raise TypeError("image buffer must be exactly %d bytes "
                        "(width * height * 3), got %d" % (expected_len,
                                                          view.nbytes))
    return (ctypes.c_uint8 * expected_len).from_buffer_copy(view)


class KylinOcrResult(ctypes.Structure):
    # Mirror of `struct KylinOcrResult` in kylin_ocr.h (no padding: char[1024]
    # is 1-byte aligned, float after it lands on a 4-byte boundary).
    _fields_ = [
        ("box", ctypes.c_float * 8),
        ("text_len", ctypes.c_int),
        ("text", ctypes.c_char * 1024),
        ("confidence", ctypes.c_float),
    ]


class KylinTextBox(ctypes.Structure):
    # Mirror of `struct KylinTextBox` in kylin_det.h (16 + 16 + 4 = 36 bytes).
    _fields_ = [
        ("x", ctypes.c_float * 4),
        ("y", ctypes.c_float * 4),
        ("score", ctypes.c_float),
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
    if isinstance(p, str):
        return p.encode("utf-8")
    if isinstance(p, os.PathLike):  # pathlib.Path etc.
        return os.fspath(p).encode("utf-8")
    return p


class KylinOcr:
    """Combined det+rec OCR engine (wraps ``KylinOcr*`` from kylin_ocr.h)."""

    def __init__(self, det_model_path, rec_model_path, dict_path):
        lib = _ocr_lib()
        self._handle = lib.kylin_ocr_create(
            _enc(det_model_path), _enc(rec_model_path), _enc(dict_path))
        if not self._handle:
            raise RuntimeError("kylin_ocr_create failed: %s" % last_ocr_error())

    def recognize(self, rgb_data, width, height, max_results=256):
        """Run det+rec on RGB HWC uint8 data; returns a list of result dicts.

        `rgb_data` must be exactly ``width * height * 3`` bytes.
        """
        lib = _ocr_lib()
        out = (KylinOcrResult * max_results)()
        count = ctypes.c_int(0)
        rc = lib.kylin_ocr_recognize(
            self._handle, _buf(rgb_data, width * height * 3), width, height, out,
            max_results, ctypes.byref(count))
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
    """Rotate an RGB HWC uint8 buffer 180° (core compute — never reimplement).

    `src_rgb` must be exactly ``width * height * 3`` bytes; the return value is
    a `bytes` of the same length.
    """
    lib = _ocr_lib()
    out = (ctypes.c_uint8 * (width * height * 3))()
    lib.kylin_image_rotate180(_buf(src_rgb, width * height * 3), width, height, out)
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
        """Return 0 = upright (0°), 1 = upside-down (180°); raises on error (-1).

        `rgb_data` must be exactly ``width * height * 3`` bytes.
        """
        lib = _cls_lib()
        rc = lib.kylin_cls_classify(self._handle,
                                    _buf(rgb_data, width * height * 3),
                                    width, height)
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


# --- text detection (kylin_det.h) ---

def _det_lib():
    lib = _load("kylin_det")
    if not hasattr(lib, "_wrapped"):
        lib.kylin_det_create.restype = ctypes.c_void_p
        lib.kylin_det_create.argtypes = [ctypes.c_char_p]
        lib.kylin_det_detect.restype = ctypes.c_int
        lib.kylin_det_detect.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8), ctypes.c_int,
            ctypes.c_int, ctypes.POINTER(KylinTextBox), ctypes.c_int,
            ctypes.POINTER(ctypes.c_int),
        ]
        lib.kylin_det_destroy.restype = None
        lib.kylin_det_destroy.argtypes = [ctypes.c_void_p]
        lib.kylin_det_last_error_message.restype = ctypes.c_char_p
        lib.kylin_det_last_error_message.argtypes = []
        lib._wrapped = True
    return lib


class KylinDet:
    """Text detector (wraps ``KylinDet*`` from kylin_det.h)."""

    def __init__(self, model_path):
        lib = _det_lib()
        self._handle = lib.kylin_det_create(_enc(model_path))
        if not self._handle:
            raise RuntimeError("kylin_det_create failed: %s" % last_det_error())

    def detect(self, rgb_data, width, height, max_boxes=256):
        """Detect text boxes on RGB HWC uint8 data.

        Returns a list of dicts ``{"x": [4 floats], "y": [4 floats],
        "score": float}``. `rgb_data` must be exactly ``width * height * 3``
        bytes.
        """
        lib = _det_lib()
        out = (KylinTextBox * max_boxes)()
        count = ctypes.c_int(0)
        rc = lib.kylin_det_detect(
            self._handle, _buf(rgb_data, width * height * 3), width, height,
            out, max_boxes, ctypes.byref(count))
        if rc != 0:
            raise RuntimeError("kylin_det_detect failed: %s" % last_det_error())
        results = []
        for i in range(count.value):
            b = out[i]
            results.append({
                "x": [b.x[j] for j in range(4)],
                "y": [b.y[j] for j in range(4)],
                "score": b.score,
            })
        return results

    def __del__(self):
        handle = getattr(self, "_handle", None)
        if handle:
            try:
                _det_lib().kylin_det_destroy(handle)
            except Exception:
                pass


def last_det_error():
    return _det_lib().kylin_det_last_error_message().decode("utf-8", "replace")


# --- text recognition (kylin_rec.h) ---

def _rec_lib():
    lib = _load("kylin_rec")
    if not hasattr(lib, "_wrapped"):
        lib.kylin_rec_create.restype = ctypes.c_void_p
        lib.kylin_rec_create.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        lib.kylin_rec_recognize.restype = ctypes.c_int
        lib.kylin_rec_recognize.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8), ctypes.c_int,
            ctypes.c_int, ctypes.POINTER(ctypes.c_char), ctypes.c_int,
            ctypes.POINTER(ctypes.c_float),
        ]
        lib.kylin_rec_destroy.restype = None
        lib.kylin_rec_destroy.argtypes = [ctypes.c_void_p]
        lib.kylin_rec_last_error_message.restype = ctypes.c_char_p
        lib.kylin_rec_last_error_message.argtypes = []
        lib._wrapped = True
    return lib


class KylinRec:
    """Single-line text recognizer (wraps ``KylinRec*`` from kylin_rec.h)."""

    def __init__(self, model_path, dict_path):
        lib = _rec_lib()
        self._handle = lib.kylin_rec_create(_enc(model_path), _enc(dict_path))
        if not self._handle:
            raise RuntimeError("kylin_rec_create failed: %s" % last_rec_error())

    def recognize(self, rgb_data, width, height, out_text_size=1024):
        """Recognize one line of text in RGB HWC uint8 data.

        Returns ``{"text": str, "confidence": float}``. The rec API has no
        ``text_len``: the caller buffer is NUL-terminated UTF-8, and the text
        is decoded exactly as native wrote it (no padding). `rgb_data` must be
        exactly ``width * height * 3`` bytes.
        """
        lib = _rec_lib()
        out_text = ctypes.create_string_buffer(out_text_size)
        confidence = ctypes.c_float(0.0)
        rc = lib.kylin_rec_recognize(
            self._handle, _buf(rgb_data, width * height * 3), width, height,
            out_text, out_text_size, ctypes.byref(confidence))
        if rc != 0:
            raise RuntimeError("kylin_rec_recognize failed: %s"
                               % last_rec_error())
        return {
            "text": out_text.value.decode("utf-8", "replace"),
            "confidence": confidence.value,
        }

    def __del__(self):
        handle = getattr(self, "_handle", None)
        if handle:
            try:
                _rec_lib().kylin_rec_destroy(handle)
            except Exception:
                pass


def last_rec_error():
    return _rec_lib().kylin_rec_last_error_message().decode("utf-8", "replace")


# --- optional cloud channel (kylin_cloud.h) ---
#
# This is FFI glue only. Profiles, HTTP, limits, audit and trace are owned by
# core/cloud. The Python wrapper never constructs a vendor request itself.

class KylinCloudBlock(ctypes.Structure):
    _fields_ = [
        ("bbox", ctypes.c_float * 4),
        ("confidence", ctypes.c_float),
        ("has_bbox", ctypes.c_int),
        ("has_confidence", ctypes.c_int),
        ("text_len", ctypes.c_int),
        ("text", ctypes.c_char * 1024),
    ]


class KylinCloudUsage(ctypes.Structure):
    _fields_ = [
        ("prompt_tokens", ctypes.c_longlong),
        ("completion_tokens", ctypes.c_longlong),
        ("total_tokens", ctypes.c_longlong),
    ]


class KylinCloudAuditEntry(ctypes.Structure):
    _fields_ = [
        ("provider", ctypes.c_char_p),
        ("timestamp", ctypes.c_char_p),
        ("source_path", ctypes.c_char_p),
        ("trace_id", ctypes.c_char_p),
    ]


class KylinCloudTraceEntry(ctypes.Structure):
    _fields_ = [
        ("step", ctypes.c_char_p),
        ("action", ctypes.c_char_p),
        ("result", ctypes.c_char_p),
        ("trace_id", ctypes.c_char_p),
        ("url", ctypes.c_char_p),
        ("error_type", ctypes.c_char_p),
        ("duration_ms", ctypes.c_int),
        ("status_code", ctypes.c_int),
    ]


_AUDIT_CB = ctypes.CFUNCTYPE(None, ctypes.POINTER(KylinCloudAuditEntry), ctypes.c_void_p)
_TRACE_CB = ctypes.CFUNCTYPE(None, ctypes.POINTER(KylinCloudTraceEntry), ctypes.c_void_p)


def _cloud_lib():
    lib = _load("kylin_cloud")
    if not hasattr(lib, "_wrapped"):
        lib.kylin_cloud_create.restype = ctypes.c_void_p
        lib.kylin_cloud_create.argtypes = [ctypes.c_char_p, ctypes.c_int]
        lib.kylin_cloud_set_audit_sink.restype = ctypes.c_int
        lib.kylin_cloud_set_audit_sink.argtypes = [
            ctypes.c_void_p, _AUDIT_CB, ctypes.c_void_p,
        ]
        lib.kylin_cloud_set_trace_sink.restype = ctypes.c_int
        lib.kylin_cloud_set_trace_sink.argtypes = [
            ctypes.c_void_p, _TRACE_CB, ctypes.c_void_p,
        ]
        lib.kylin_cloud_recognize.restype = ctypes.c_int
        lib.kylin_cloud_recognize.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8), ctypes.c_int,
            ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
            ctypes.c_int, ctypes.POINTER(KylinCloudBlock), ctypes.c_int,
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(KylinCloudUsage),
        ]
        lib.kylin_cloud_destroy.restype = None
        lib.kylin_cloud_destroy.argtypes = [ctypes.c_void_p]
        lib.kylin_cloud_last_error_message.restype = ctypes.c_char_p
        lib.kylin_cloud_last_error_message.argtypes = []
        lib.kylin_cloud_abi_version.restype = ctypes.c_int
        lib.kylin_cloud_abi_version.argtypes = []
        lib.kylin_cloud_reset_last_error.restype = None
        lib.kylin_cloud_reset_last_error.argtypes = []
        lib._wrapped = True
    return lib


def cloud_available():
    """Whether a staged `libkylin_cloud` with the expected ABI is available."""
    try:
        return int(_cloud_lib().kylin_cloud_abi_version()) >= 1
    except Exception:
        return False


def last_cloud_error():
    return _cloud_lib().kylin_cloud_last_error_message().decode("utf-8", "replace")


class KylinCloud:
    """Thin ctypes binding for one `KylinCloud*` profile handle."""

    def __init__(self, profile):
        """Create a profile from a dict of non-secret configuration values."""
        import json

        lib = _cloud_lib()
        encoded = json.dumps(profile, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._handle = lib.kylin_cloud_create(encoded, len(encoded))
        if not self._handle:
            raise RuntimeError("kylin_cloud_create failed: %s" % last_cloud_error())
        self._audit_callback = None
        self._trace_callback = None

    def set_audit_sink(self, callback):
        lib = _cloud_lib()

        def sink(entry, _user_data):
            value = entry.contents
            callback({
                "provider": value.provider.decode("utf-8", "replace"),
                "timestamp": value.timestamp.decode("utf-8", "replace"),
                "source_path": value.source_path.decode("utf-8", "replace"),
                "trace_id": value.trace_id.decode("utf-8", "replace"),
            })

        self._audit_callback = _AUDIT_CB(sink)
        rc = lib.kylin_cloud_set_audit_sink(self._handle, self._audit_callback, None)
        if rc != 0:
            raise RuntimeError("kylin_cloud_set_audit_sink failed: %s"
                               % last_cloud_error())

    def set_trace_sink(self, callback):
        lib = _cloud_lib()

        def sink(entry, _user_data):
            value = entry.contents
            callback({
                "step": value.step.decode("utf-8", "replace") if value.step else "",
                "action": value.action.decode("utf-8", "replace") if value.action else "",
                "result": value.result.decode("utf-8", "replace") if value.result else "",
                "trace_id": value.trace_id.decode("utf-8", "replace"),
                "url": value.url.decode("utf-8", "replace") if value.url else "",
                "error_type": (value.error_type.decode("utf-8", "replace")
                               if value.error_type else ""),
                "duration_ms": value.duration_ms,
                "status_code": value.status_code,
            })

        self._trace_callback = _TRACE_CB(sink)
        rc = lib.kylin_cloud_set_trace_sink(self._handle, self._trace_callback, None)
        if rc != 0:
            raise RuntimeError("kylin_cloud_set_trace_sink failed: %s"
                               % last_cloud_error())

    def recognize(self, image_bytes, mime, source_path, pdf_page_count=-1,
                  max_blocks=256):
        """Recognise one synthetic image through the configured core profile."""
        lib = _cloud_lib()
        data = (ctypes.c_uint8 * max(len(image_bytes), 1)).from_buffer_copy(
            image_bytes or b"\0")
        out = (KylinCloudBlock * max_blocks)()
        count = ctypes.c_int(0)
        usage = KylinCloudUsage(-1, -1, -1)
        rc = lib.kylin_cloud_recognize(
            self._handle, data, len(image_bytes), _enc(mime), len(_enc(mime)),
            _enc(source_path), len(_enc(source_path)), pdf_page_count,
            out, max_blocks, ctypes.byref(count), ctypes.byref(usage))
        if rc != 0:
            raise RuntimeError("kylin_cloud_recognize failed: %s" % last_cloud_error())
        blocks = []
        for i in range(count.value):
            block = out[i]
            text = bytes(block.text[:block.text_len])
            blocks.append({
                "text": text.decode("utf-8", "replace"),
                "bbox": [block.bbox[j] for j in range(4)],
                "confidence": block.confidence,
                "has_bbox": bool(block.has_bbox),
                "has_confidence": bool(block.has_confidence),
            })
        return {
            "blocks": blocks,
            "usage": {
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "total_tokens": usage.total_tokens,
            },
        }

    def close(self):
        handle = getattr(self, "_handle", None)
        if handle:
            _cloud_lib().kylin_cloud_destroy(handle)
            self._handle = None
        self._audit_callback = None
        self._trace_callback = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
