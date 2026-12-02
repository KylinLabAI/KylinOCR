"""Thin ctypes binding for the core generic OCR facade (TODO-021).

No OCR, provider selection or vendor parsing lives here: every call marshals
arguments to the `kylin_ocr_facade` core library and maps the same POD structs
declared in `core/facade/include/kylin_ocr_facade.h`.
"""

import ctypes
from dataclasses import dataclass

from . import _find_lib

__all__ = [
    "OcrError", "Policy", "Options", "Capabilities", "Descriptor", "Block",
    "Summary", "Engine", "catalog", "find", "create", "facade_version",
]


class OcrError(Exception):
    """Typed facade error; ``code`` is the stable C ABI enum value."""

    OK = 0
    INVALID_ARGUMENT = 1
    NOT_FOUND = 2
    UNAVAILABLE = 3
    POLICY_DENIED = 4
    UNSUPPORTED = 5
    LIMIT_EXCEEDED = 6
    BUFFER_TOO_SMALL = 7
    AUTH = 8
    NETWORK = 9
    IO = 10
    INTERNAL = 11

    _TYPES = {}

    def __init__(self, code, message=""):
        self.code = int(code)
        self.message = message
        super().__init__("%s (code %d)" % (message, self.code) if message else "code %d" % self.code)

    @classmethod
    def wrap(cls, code, message=""):
        return cls._TYPES.get(int(code), cls)(code, message)


for _name, _code in (
    ("InvalidArgument", OcrError.INVALID_ARGUMENT),
    ("NotFound", OcrError.NOT_FOUND),
    ("Unavailable", OcrError.UNAVAILABLE),
    ("PolicyDenied", OcrError.POLICY_DENIED),
    ("Unsupported", OcrError.UNSUPPORTED),
    ("LimitExceeded", OcrError.LIMIT_EXCEEDED),
    ("BufferTooSmall", OcrError.BUFFER_TOO_SMALL),
    ("Auth", OcrError.AUTH),
    ("Network", OcrError.NETWORK),
    ("Io", OcrError.IO),
    ("Internal", OcrError.INTERNAL),
):
    OcrError._TYPES[_code] = type(_name, (OcrError,), {})


# TODO-037: both policy flags are advisory only — the SDK supports all three
# channels and the end user configures which OCR to use at init. They stay
# exported for frozen-ABI compatibility; engines ignore them.
ALLOW_CLOUD = 1 << 0
REQUIRE_OFFLINE = 1 << 1


@dataclass
class Capabilities:
    has_bbox: bool
    has_confidence: bool
    has_reading_order: bool
    supports_tables: bool
    supports_pdf: bool
    has_usage: bool
    max_image_bytes: int
    max_image_side_px: int
    orientation_modes: int
    is_offline: bool
    vendor_model_id: str
    language_coverage: str


@dataclass
class Descriptor:
    id: str
    type: str
    display_name: str
    platforms: int
    available: bool
    skip_reason: str
    payload_bytes: int
    capabilities: Capabilities


@dataclass
class Policy:
    flags: int = 0
    max_image_bytes: int = 0
    max_image_side_px: int = 0


@dataclass
class Options:
    language_hint: str = None
    orientation_hint: int = -1


@dataclass
class Block:
    fields: int
    box: tuple
    confidence: float
    reading_order: int
    text: str


@dataclass
class Summary:
    fields: int
    usage_tokens: int


_VENDOR_MAX = 64
_LANG_MAX = 128
_REASON_MAX = 256
_NAME_MAX = 96
_ID_MAX = 96
_TYPE_MAX = 16
_FACADE_LIBRARY = None


class _Capabilities(ctypes.Structure):
    _fields_ = [
        ("has_bbox", ctypes.c_int), ("has_confidence", ctypes.c_int),
        ("has_reading_order", ctypes.c_int), ("supports_tables", ctypes.c_int),
        ("supports_pdf", ctypes.c_int), ("has_usage", ctypes.c_int),
        ("max_image_bytes", ctypes.c_int), ("max_image_side_px", ctypes.c_int),
        ("orientation_modes", ctypes.c_uint32), ("is_offline", ctypes.c_int),
        ("vendor_model_id", ctypes.c_char * _VENDOR_MAX),
        ("language_coverage", ctypes.c_char * _LANG_MAX),
    ]


class _Descriptor(ctypes.Structure):
    _fields_ = [
        ("id", ctypes.c_char * _ID_MAX), ("type", ctypes.c_char * _TYPE_MAX),
        ("display_name", ctypes.c_char * _NAME_MAX), ("platforms", ctypes.c_uint32),
        ("available", ctypes.c_int), ("skip_reason", ctypes.c_char * _REASON_MAX),
        ("payload_bytes", ctypes.c_int), ("capabilities", _Capabilities),
    ]


class _Policy(ctypes.Structure):
    _fields_ = [("struct_size", ctypes.c_uint32), ("flags", ctypes.c_uint32),
                ("max_image_bytes", ctypes.c_int), ("max_image_side_px", ctypes.c_int)]


class _Options(ctypes.Structure):
    _fields_ = [("struct_size", ctypes.c_uint32), ("language_hint", ctypes.c_char_p),
                ("orientation_hint", ctypes.c_int)]


class _Block(ctypes.Structure):
    _fields_ = [("fields", ctypes.c_uint32), ("box", ctypes.c_float * 8),
                ("confidence", ctypes.c_float), ("reading_order", ctypes.c_int),
                ("text_len", ctypes.c_int), ("text", ctypes.c_char * 1024)]


class _Summary(ctypes.Structure):
    _fields_ = [("struct_size", ctypes.c_uint32), ("fields", ctypes.c_uint32),
                ("usage_tokens", ctypes.c_int64)]


def _lib():
    global _FACADE_LIBRARY
    if _FACADE_LIBRARY is not None:
        return _FACADE_LIBRARY
    library = ctypes.CDLL(_find_lib("kylin_ocr_facade"))
    _FACADE_LIBRARY = library
    library.kylin_ocr_facade_version.restype = ctypes.c_int
    library.kylin_ocr_catalog_count.restype = ctypes.c_int
    library.kylin_ocr_catalog_describe.argtypes = [ctypes.c_int, ctypes.POINTER(_Descriptor)]
    library.kylin_ocr_catalog_describe.restype = ctypes.c_int
    library.kylin_ocr_catalog_find.argtypes = [ctypes.c_char_p, ctypes.POINTER(_Descriptor)]
    library.kylin_ocr_catalog_find.restype = ctypes.c_int
    library.kylin_ocr_engine_create.argtypes = [ctypes.c_char_p, ctypes.c_char_p,
                                                ctypes.POINTER(_Policy), ctypes.POINTER(ctypes.c_void_p)]
    library.kylin_ocr_engine_create.restype = ctypes.c_int
    library.kylin_ocr_engine_recognize.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                   ctypes.c_int, ctypes.c_int,
                                                   ctypes.POINTER(_Options), ctypes.POINTER(_Block),
                                                   ctypes.c_int, ctypes.POINTER(ctypes.c_int),
                                                   ctypes.POINTER(_Summary)]
    library.kylin_ocr_engine_recognize.restype = ctypes.c_int
    library.kylin_ocr_engine_capabilities.argtypes = [ctypes.c_void_p]
    library.kylin_ocr_engine_capabilities.restype = ctypes.POINTER(_Capabilities)
    library.kylin_ocr_engine_destroy.argtypes = [ctypes.c_void_p]
    library.kylin_ocr_engine_last_error_code.restype = ctypes.c_int
    library.kylin_ocr_engine_last_error_message.restype = ctypes.c_char_p
    library.kylin_ocr_engine_reset_last_error.argtypes = []
    return library


def _check(rc):
    if rc != OcrError.OK:
        message = _lib().kylin_ocr_engine_last_error_message()
        raise OcrError.wrap(rc, message.decode("utf-8", "replace") if message else "")


def _text(value):
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else value


def _descriptor(raw):
    caps = raw.capabilities
    return Descriptor(
        id=_text(raw.id), type=_text(raw.type), display_name=_text(raw.display_name),
        platforms=raw.platforms, available=bool(raw.available),
        skip_reason=_text(raw.skip_reason), payload_bytes=raw.payload_bytes,
        capabilities=Capabilities(
            bool(caps.has_bbox), bool(caps.has_confidence), bool(caps.has_reading_order),
            bool(caps.supports_tables), bool(caps.supports_pdf), bool(caps.has_usage),
            caps.max_image_bytes, caps.max_image_side_px, caps.orientation_modes,
            bool(caps.is_offline), _text(caps.vendor_model_id),
            _text(caps.language_coverage)))


def facade_version():
    """Return the facade contract version implemented by the loaded core."""
    return _lib().kylin_ocr_facade_version()


def catalog():
    """Return every descriptor registered in this core build."""
    library = _lib()
    result = []
    for index in range(library.kylin_ocr_catalog_count()):
        raw = _Descriptor()
        _check(library.kylin_ocr_catalog_describe(index, ctypes.byref(raw)))
        result.append(_descriptor(raw))
    return result


def find(descriptor_id):
    """Look up one descriptor by its exact `<type>/<implementation>` id."""
    raw = _Descriptor()
    _check(_lib().kylin_ocr_catalog_find(descriptor_id.encode("utf-8"), ctypes.byref(raw)))
    return _descriptor(raw)


def create(type_, implementation_id, policy=None):
    """Create an engine bound to one descriptor; returns an Engine."""
    policy = policy or Policy()
    raw_policy = _Policy(ctypes.sizeof(_Policy), policy.flags,
                         policy.max_image_bytes, policy.max_image_side_px)
    handle = ctypes.c_void_p()
    _check(_lib().kylin_ocr_engine_create(type_.encode("utf-8"),
                                          implementation_id.encode("utf-8"),
                                          ctypes.byref(raw_policy), ctypes.byref(handle)))
    return Engine(handle)


class Engine:
    """A thin handle over `KylinOcrEngine`; close() is deterministic."""

    def __init__(self, handle):
        self._handle = handle
        self._closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def capabilities(self):
        pointer = _lib().kylin_ocr_engine_capabilities(self._handle)
        if not pointer:
            _check(OcrError.INVALID_ARGUMENT)
        return _descriptor(_Descriptor(capabilities=pointer.contents)).capabilities

    def recognize(self, rgb, width, height, options=None):
        """Recognize RGB HWC uint8 pixels; returns (blocks, summary)."""
        count = ctypes.c_int(0)
        library = _lib()
        probe = library.kylin_ocr_engine_recognize(
            self._handle, rgb, width, height, None, None, 0,
            ctypes.byref(count), None)
        if probe not in (OcrError.OK, OcrError.BUFFER_TOO_SMALL):
            _check(probe)
        if count.value == 0:
            return [], Summary(0, 0)
        blocks = (_Block * count.value)()
        summary = _Summary(struct_size=ctypes.sizeof(_Summary))
        options_struct = None
        if options is not None:
            hint = options.language_hint.encode("utf-8") if options.language_hint else None
            options_struct = _Options(ctypes.sizeof(_Options), hint, options.orientation_hint)
        _check(library.kylin_ocr_engine_recognize(
            self._handle, rgb, width, height, options_struct,
            blocks, count.value, ctypes.byref(count), ctypes.byref(summary)))
        result = [
            Block(fields=block.fields, box=tuple(block.box), confidence=block.confidence,
                  reading_order=block.reading_order,
                  text=ctypes.string_at(block.text, block.text_len).decode("utf-8", "replace"))
            for block in blocks[:count.value]
        ]
        return result, Summary(summary.fields, summary.usage_tokens)

    def close(self):
        if not self._closed:
            _lib().kylin_ocr_engine_destroy(self._handle)
            self._closed = True

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
