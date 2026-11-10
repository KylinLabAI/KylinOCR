#!/usr/bin/env python3
"""Offline C ABI contract tests for the KylinOCR core (TODO-003).

`core/local/common/include/kylin_abi.h` freezes the public contract: the ABI
major version and its breaking-change rule, threading and handle semantics,
NULL-handle behaviour, and the string/byte-length rules. This suite exercises
the contract the way a consumer would — ctypes against the STAGED shared
libraries, no models, no network, no build — so a signature change, a removed
export, or a broken error reset cannot land silently.

What is pinned (the fixed golden expectations):

1. the export set: 25 symbols (4 modules x {create, operate, destroy,
   last_error_message, abi_version, reset_last_error}, plus the ocr library's
   extra rotate180);
2. `kylin_<mod>_abi_version() == 1` (KYLIN_ABI_VERSION_MAJOR) for every
   module — a deliberate signature change must bump this AND this test;
3. the error set/reset round trip: a NULL-path create refuses with a
   non-empty thread-local message, `reset_last_error()` clears it;
4. NULL-handle operate calls return -1 with a non-empty message;
   `destroy(NULL)` is a safe no-op; `kylin_image_rotate180` with invalid
   arguments is the documented silent no-op.

The suite needs a staged core (`build/<platform>/<config>/stage/lib/`, or set
`KYLIN_OCR_LIB_DIR` to a directory holding the four libraries). Without one it
skips loudly rather than failing — a toolchain-less agent still runs the rest
of the gate. The probe runs in a subprocess with the same loader environment
the E2E samples get (a bundled darwin stage resolves through @loader_path on
its own; other platforms need the runtime directory on the loader path).
Stdlib only.

    python3 test/scripts/test_abi_contract.py
"""

import ctypes
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
STAGE_ROOT = REPO_ROOT / "build"

# The frozen contract, single-sourced from core/local/common/include/kylin_abi.h.
EXPECTED_ABI_MAJOR = 1

MODULES = {
    "kylin_cls": (
        ["kylin_cls_create", "kylin_cls_classify", "kylin_cls_destroy",
         "kylin_cls_last_error_message", "kylin_cls_abi_version",
         "kylin_cls_reset_last_error"],
        1,  # create() path arguments
    ),
    "kylin_det": (
        ["kylin_det_create", "kylin_det_detect", "kylin_det_destroy",
         "kylin_det_last_error_message", "kylin_det_abi_version",
         "kylin_det_reset_last_error"],
        1,
    ),
    "kylin_rec": (
        ["kylin_rec_create", "kylin_rec_recognize", "kylin_rec_destroy",
         "kylin_rec_last_error_message", "kylin_rec_abi_version",
         "kylin_rec_reset_last_error"],
        2,
    ),
    "kylin_ocr": (
        ["kylin_ocr_create", "kylin_ocr_recognize", "kylin_ocr_destroy",
         "kylin_ocr_last_error_message", "kylin_image_rotate180",
         "kylin_ocr_abi_version", "kylin_ocr_reset_last_error"],
        3,
    ),
}
TOTAL_SYMBOLS = sum(len(symbols) for symbols, _ in MODULES.values())

# One subprocess run produces every observation; Python asserts on the values.
# Loading happens off-process so the staged core's runtime dependencies
# (ONNX Runtime, KylinMask) resolve through the loader environment the E2E
# harness hands its samples, instead of depending on this process's env.
_DRIVER = r"""
import ctypes
import json
import sys
from pathlib import Path

MODULES = %(modules)s
EXPECTED_ABI_MAJOR = %(major)d


def file_name(module):
    if sys.platform == "win32":
        return module + ".dll"
    if sys.platform == "darwin":
        return "lib" + module + ".dylib"
    return "lib" + module + ".so"


def fail(reason):
    print(json.dumps({"ok": False, "reason": reason}))
    sys.exit(1)


def main():
    lib_dir = Path(sys.argv[1])
    observations = {"symbols": 0, "abiVersions": {}, "reset": {},
                    "nullOperate": {}, "nullMessages": {}}
    libs = {}
    for module, (symbols, _create_paths) in MODULES.items():
        path = lib_dir / file_name(module)
        try:
            lib = ctypes.CDLL(str(path))
        except OSError as error:
            fail("cannot load %%s: %%s" %% (path.name, error))
        for symbol in symbols:
            try:
                getattr(lib, symbol)
            except AttributeError:
                fail("missing symbol %%s in %%s" %% (symbol, module))
            observations["symbols"] += 1
        libs[module] = lib

    for module, lib in libs.items():
        version_fn = getattr(lib, module + "_abi_version")
        version_fn.restype = ctypes.c_int
        version = version_fn()
        observations["abiVersions"][module] = version
        if version != EXPECTED_ABI_MAJOR:
            fail("%%s_abi_version() returned %%d, expected %%d"
                 %% (module, version, EXPECTED_ABI_MAJOR))

    create_arities = {name: spec[1] for name, spec in MODULES.items()}
    for module, lib in libs.items():
        reset_fn = getattr(lib, module + "_reset_last_error")
        reset_fn.argtypes = []
        reset_fn.restype = None
        error_fn = getattr(lib, module + "_last_error_message")
        error_fn.restype = ctypes.c_char_p
        error_fn.argtypes = []
        reset_fn()
        before = error_fn()
        create_fn = getattr(lib, module + "_create")
        create_fn.restype = ctypes.c_void_p
        create_fn.argtypes = [ctypes.c_char_p] * create_arities[module]
        handle = create_fn(*([None] * create_arities[module]))
        after_create = error_fn()
        reset_fn()
        after_reset = error_fn()
        observations["reset"][module] = {
            "beforeEmpty": before == b"",
            "createRefused": handle in (None, 0),
            "afterCreateNonEmpty": bool(after_create),
            "afterResetEmpty": after_reset == b"",
        }
        if handle not in (None, 0):
            destroy_fn = getattr(lib, module + "_destroy")
            destroy_fn.argtypes = [ctypes.c_void_p]
            destroy_fn(handle)
        if not observations["reset"][module]["afterCreateNonEmpty"]:
            fail("%%s: a NULL-path create set no last error" %% module)
        if not observations["reset"][module]["afterResetEmpty"]:
            fail("%%s: reset_last_error() did not clear the last error" %% module)

    def bind(lib, name, restype, argtypes):
        fn = getattr(lib, name)
        fn.restype = restype
        fn.argtypes = argtypes
        return fn

    cls_classify = bind(libs["kylin_cls"], "kylin_cls_classify", ctypes.c_int,
                        [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int])
    det_detect = bind(libs["kylin_det"], "kylin_det_detect", ctypes.c_int,
                      [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                       ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p])
    rec_recognize = bind(libs["kylin_rec"], "kylin_rec_recognize", ctypes.c_int,
                         [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                          ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p])
    ocr_recognize = bind(libs["kylin_ocr"], "kylin_ocr_recognize", ctypes.c_int,
                         [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                          ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p])
    for module, call in (
        ("kylin_cls", lambda: cls_classify(None, None, 0, 0)),
        ("kylin_det", lambda: det_detect(None, None, 0, 0, None, 0, None)),
        ("kylin_rec", lambda: rec_recognize(None, None, 0, 0, None, 0, None)),
        ("kylin_ocr", lambda: ocr_recognize(None, None, 0, 0, None, 0, None)),
    ):
        return_code = call()
        observations["nullOperate"][module] = return_code
        message = getattr(libs[module], module + "_last_error_message")()
        observations["nullMessages"][module] = bool(message)
        if return_code != -1:
            fail("%%s: operate with a NULL handle returned %%d, expected -1"
                 %% (module, return_code))
        if not observations["nullMessages"][module]:
            fail("%%s: operate with a NULL handle set no last error" %% module)

    for module, lib in libs.items():
        destroy_fn = bind(lib, module + "_destroy", None, [ctypes.c_void_p])
        destroy_fn(None)
    observations["destroyNull"] = True

    rotate_fn = bind(libs["kylin_ocr"], "kylin_image_rotate180", None,
                     [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p])
    rotate_fn(None, 0, 0, None)
    observations["rotateInvalid"] = True

    print(json.dumps({"ok": True, **observations}))


if __name__ == "__main__":
    main()
""" % {"modules": repr(MODULES), "major": EXPECTED_ABI_MAJOR}


def _lib_file_name(module):
    if sys.platform == "win32":
        return module + ".dll"
    if sys.platform == "darwin":
        return "lib" + module + ".dylib"
    return "lib" + module + ".so"


def _find_stage_lib_dir():
    """Locate a staged core: $KYLIN_OCR_LIB_DIR, else any build stage with all four libs."""
    explicit = os.environ.get("KYLIN_OCR_LIB_DIR")
    candidates = [Path(explicit)] if explicit else sorted(
        path for path in STAGE_ROOT.glob("*/*/stage/lib") if path.is_dir())
    for candidate in candidates:
        if all((candidate / _lib_file_name(module)).is_file() for module in MODULES):
            return candidate
    return None


def _loader_dirs(lib_dir):
    """Loader-path candidates: the stage lib dir plus the ONNX Runtime dir.

    A darwin stage bundles its dependencies next to the core (F-04 fix), so
    the lib dir alone is enough there; the extra candidate keeps Linux
    (LD_LIBRARY_PATH) and Windows (PATH) probes working the same way.
    """
    directories = [str(lib_dir)]
    onnx_libdir = os.environ.get("ONNXRUNTIME_LIBDIR")
    if onnx_libdir:
        directories.append(str(Path(onnx_libdir)))
    return directories


def _run_probe(lib_dir):
    """Run the probe driver once; return (observations dict, failure string)."""
    # Same environment merge the harness applies for its samples: the loader
    # path is prepended so the core's runtime dependencies resolve.
    env = dict(os.environ)
    value = os.pathsep.join(_loader_dirs(lib_dir))
    if sys.platform == "win32":
        env["PATH"] = value + os.pathsep + env.get("PATH", "")
    elif sys.platform == "darwin":
        env["DYLD_LIBRARY_PATH"] = value + os.pathsep + env.get("DYLD_LIBRARY_PATH", "")
    else:
        env["LD_LIBRARY_PATH"] = value + os.pathsep + env.get("LD_LIBRARY_PATH", "")
    completed = subprocess.run(
        [sys.executable, "-c", _DRIVER, str(lib_dir)],
        env=env, cwd=str(REPO_ROOT), check=False, capture_output=True, text=True,
        timeout=300)
    try:
        verdict = json.loads(completed.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return None, ("the probe produced no verdict (exit %d: %s)"
                      % (completed.returncode,
                         (completed.stderr or "").strip()[:300]))
    if not verdict.get("ok"):
        return None, verdict.get("reason", "unknown probe failure")
    return verdict, None


_LIB_DIR = _find_stage_lib_dir()
_VERDICT = None
_PROBE_ERROR = None
if _LIB_DIR is not None:
    _VERDICT, _PROBE_ERROR = _run_probe(_LIB_DIR)


@unittest.skipUnless(_LIB_DIR, "no staged core found (build --lang cpp first, "
                               "or set KYLIN_OCR_LIB_DIR); the ABI contract is "
                               "unverified in this run")
class TestAbiContract(unittest.TestCase):
    """The frozen C ABI contract, exercised offline against the staged core."""

    def setUp(self):
        if _PROBE_ERROR:
            self.fail(_PROBE_ERROR)

    def test_export_set_is_complete(self):
        """Every module exports the full documented set; none is missing."""
        self.assertEqual(_VERDICT["symbols"], TOTAL_SYMBOLS,
                         "the staged core does not export the documented "
                         "symbol set (%d)" % TOTAL_SYMBOLS)

    def test_abi_version_is_the_frozen_major(self):
        """A signature change must bump KYLIN_ABI_VERSION_MAJOR AND this test."""
        for module in MODULES:
            self.assertEqual(_VERDICT["abiVersions"][module], EXPECTED_ABI_MAJOR,
                             "%s reports ABI v%s, expected v%d"
                             % (module, _VERDICT["abiVersions"][module],
                                EXPECTED_ABI_MAJOR))

    def test_error_reset_round_trip_per_module(self):
        """NULL-path create refuses with a message; reset clears it (per module)."""
        for module in MODULES:
            round_trip = _VERDICT["reset"][module]
            self.assertTrue(round_trip["beforeEmpty"],
                            "%s: the error buffer was not empty after reset" % module)
            self.assertTrue(round_trip["createRefused"],
                            "%s: a NULL-path create did not return NULL" % module)
            self.assertTrue(round_trip["afterCreateNonEmpty"],
                            "%s: a NULL-path create set no last error" % module)
            self.assertTrue(round_trip["afterResetEmpty"],
                            "%s: reset_last_error() did not clear the error" % module)

    def test_null_handle_operate_refused_with_message(self):
        """operate(NULL, ...) returns -1 and sets a non-empty thread-local message."""
        for module in MODULES:
            self.assertEqual(_VERDICT["nullOperate"][module], -1,
                             "%s: operate with a NULL handle returned %r"
                             % (module, _VERDICT["nullOperate"][module]))
            self.assertTrue(_VERDICT["nullMessages"][module],
                            "%s: operate with a NULL handle set no message" % module)

    def test_destroy_null_is_a_safe_noop(self):
        self.assertTrue(_VERDICT["destroyNull"])

    def test_rotate180_invalid_args_are_a_silent_noop(self):
        self.assertTrue(_VERDICT["rotateInvalid"])


if __name__ == "__main__":
    unittest.main()
