#!/usr/bin/env python3
"""sampleMacPythonTest — wrapper-driven cross-language E2E sample (plan §4.3).

Mirrors `samples/sampleLinuxCppTest/main.cpp` case-for-case, but drives the
PUBLIC Python wrapper (`wrappers/python/kylin_ocr`) instead of the C ABI:
C01,C02,C03,C04,C05,C06,C07,C08,C10,C11,C12,C17,C18.  C09 (lifecycle/leak) is
cpp-only (`test/e2e/cases.py` `required_for`).

Rules carried over from the reference runner:
  * rotation is NEVER implemented here — C07 calls the wrapper's `rotate180`
    (core compute) and compares against an in-test reference;
  * fixtures come from `--fixtures` (`int32 w`, `int32 h`, RGB HWC), never from
    an in-repo image;
  * the sample is the RUNNER, not the oracle: it reports measured values and the
    harness compares them with golden.json;
  * a failed load is a hard error (exit 2), it never degrades to a skip.

Exit codes: 0 all cases pass, 2 usage/load/infrastructure failure, 3 at least
one case failed (JSON still written).
"""

import argparse
import ctypes
import hashlib
import json
import os
import platform
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
WRAPPER_DIR = os.path.join(REPO_ROOT, "wrappers", "python")
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
if WRAPPER_DIR not in sys.path:
    sys.path.insert(0, WRAPPER_DIR)

import kylin_ocr  # noqa: E402  (local package, loaded after sys.path setup)

SCHEMA = "kylinocr-e2e/v1"
SAMPLE_NAME = "sampleMacPythonTest"

CASE_NAMES = {
    "C01": "load",
    "C02": "cls upright",
    "C03": "cls inverted",
    "C04": "det",
    "C05": "rec",
    "C06": "ocr",
    "C07": "rotate180",
    "C08": "error path",
    "C10": "concurrency",
    "C11": "ABI string",
    "C12": "max bound",
    "C17": "determinism",
    "C18": "caller-buffer ownership",
}
CASE_ORDER = ["C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08",
              "C10", "C11", "C12", "C17", "C18"]

DET_MODEL = "det/ch_PP-OCRv4_det_infer.onnx"
REC_MODEL = "rec/ch_PP-OCRv4_rec_infer.onnx"
DICT_MODEL = "rec/ppocr_keys_v1.txt"
CLS_MODEL = "cls/ch_ppocr_mobile_v2.0_cls.onnx"

MAX_RESULTS = 256

# os.add_dll_directory handles must stay alive: closing/GC'ing the handle
# removes the directory from the loader search path again.
_DLL_DIRECTORY_HANDLES = []


def configure_windows_loader():
    """Make the ONNX Runtime handed over on PATH visible to the loader.

    Windows 11 ships its own `onnxruntime.dll` in System32 (Windows ML, API 17)
    and the loader prefers System32 over PATH, so a 1.28-built core would bind
    the wrong runtime and every engine creation fails. `scripts/build.py` solves
    this for the cpp sample with an app-local copy; the script runner has no
    application directory of its own, so the DLL directories declared on PATH
    are registered explicitly (user dirs are searched before System32).
    """
    if os.name != "nt":
        return
    seen = set()
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if not directory:
            continue
        if not os.path.isfile(os.path.join(directory, "onnxruntime.dll")):
            continue
        if os.path.basename(directory).lower() in ("system32", "syswow64"):
            continue  # the Windows ML runtime, never the one the core targets
        key = os.path.normcase(directory)
        if key in seen:
            continue
        seen.add(key)
        try:
            _DLL_DIRECTORY_HANDLES.append(os.add_dll_directory(directory))
        except OSError:
            pass



# --------------------------------------------------------------------- paths

def join_path(base, name):
    if not base:
        return name
    if base.endswith(("/", "\\")):
        return base + name
    return base + os.sep + name


def model_path(ctx, relative):
    return join_path(ctx.models_dir, relative)


def platform_name():
    system = platform.system().lower()
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
    if system == "windows":
        return "windows-" + arch
    if system == "darwin":
        return "darwin-" + arch
    return "linux-" + arch


def core_library_name():
    if os.name == "nt":
        return "kylin_ocr.dll"
    if sys.platform == "darwin":
        return "libkylin_ocr.dylib"
    return "libkylin_ocr.so"


def library_candidates(base):
    if os.name == "nt":
        return [base + ".dll", "lib" + base + ".dll"]
    if sys.platform == "darwin":
        return ["lib" + base + ".dylib", base + ".dylib"]
    return ["lib" + base + ".so", base + ".so"]


def resolve_library(lib_dir, base):
    names = library_candidates(base)
    for name in names:
        path = join_path(lib_dir, name)
        if os.path.isfile(path):
            return path
    return join_path(lib_dir, names[0])


# ------------------------------------------------------------------ fixtures

class Fixture:
    def __init__(self, width, height, rgb):
        self.width = width
        self.height = height
        self.rgb = rgb


def load_fixture(path):
    with open(path, "rb") as stream:
        header = stream.read(8)
        if len(header) != 8:
            raise RuntimeError("malformed fixture header: " + path)
        width = int.from_bytes(header[0:4], "little", signed=True)
        height = int.from_bytes(header[4:8], "little", signed=True)
        if width <= 0 or height <= 0:
            raise RuntimeError("malformed fixture header: " + path)
        expected = width * height * 3
        rgb = stream.read(expected)
        if len(rgb) != expected:
            raise RuntimeError("truncated fixture: " + path)
    return Fixture(width, height, rgb)


def read_text_file(path):
    try:
        with open(path, "r", encoding="utf-8") as stream:
            return stream.read()
    except OSError:
        return None


# ---------------------------------------------------------------- text metrics

def is_ignorable(cp):
    if cp in (0x20, 0x09, 0x0A, 0x0D):
        return True
    punctuation = (
        0xFF0C, 0x3002, 0xFF1A, 0xFF1B, 0x3001, 0xFF08, 0xFF09,
        ord("("), ord(")"), 0x00B7, 0x2022, 0x25AA, ord("."), ord('"'),
        ord("'"), 0x0060, 0x2026, 0xFF0D, ord("-"), 0x2014,
    )
    return cp in punctuation


def normalize(text):
    return [cp for cp in (ord(ch) for ch in text) if not is_ignorable(cp)]


def char_set_recall(expected, actual):
    if not expected:
        return 1.0
    expected_counts = Counter(expected)
    actual_counts = Counter(actual)
    matched = 0
    for cp, count in expected_counts.items():
        matched += min(count, actual_counts.get(cp, 0))
    return matched / float(len(expected))


def levenshtein_distance(expected, actual):
    n = len(expected)
    m = len(actual)
    if n == 0:
        return m
    if m == 0:
        return n
    previous = list(range(m + 1))
    for i in range(1, n + 1):
        current = [i] + [0] * m
        for j in range(1, m + 1):
            substitution = previous[j - 1] + (0 if expected[i - 1] == actual[j - 1] else 1)
            insertion = current[j - 1] + 1
            deletion = previous[j] + 1
            current[j] = min(substitution, insertion, deletion)
        previous = current
    return previous[m]


# -------------------------------------------------------------------- OCR runs

def run_ocr(engine, fixture, max_results, label_path):
    aggregate = {
        "blocks": 0,
        "text": "",
        "accuracy": 0.0,
        "sequential": 0.0,
        "recall": 0.0,
        "avgConfidence": 0.0,
        "hasLabel": False,
    }
    results = engine.recognize(fixture.rgb, fixture.width, fixture.height, max_results)
    aggregate["blocks"] = len(results)
    actual = []
    parts = []
    confidence_sum = 0.0
    for block in results:
        text = block["text"]
        parts.append(text)
        confidence_sum += block["confidence"]
        actual.extend(normalize(text))
    aggregate["text"] = "\n".join(parts)
    aggregate["avgConfidence"] = (confidence_sum / len(results)) if results else 0.0

    label = read_text_file(label_path) if label_path else None
    if label is not None:
        aggregate["hasLabel"] = True
        expected = normalize(label)
        aggregate["recall"] = char_set_recall(expected, actual)
        max_len = max(len(expected), len(actual))
        aggregate["sequential"] = (
            1.0 - levenshtein_distance(expected, actual) / float(max_len)
            if max_len > 0 else 1.0
        )
        aggregate["accuracy"] = max(aggregate["sequential"], aggregate["recall"])
    else:
        aggregate["accuracy"] = 1.0
        aggregate["sequential"] = 1.0
        aggregate["recall"] = 1.0
    return aggregate


def aggregate_detail(aggregate):
    return {
        "blocks": aggregate["blocks"],
        "text": aggregate["text"],
        "avgConfidence": round(aggregate["avgConfidence"], 4),
        "hasLabel": aggregate["hasLabel"],
        "recall": round(aggregate["recall"], 4),
        "sequential": round(aggregate["sequential"], 4),
        "accuracy": round(aggregate["accuracy"], 4),
    }


# ----------------------------------------------------------------------- cases

def case_c01_load(ctx):
    symbols = {
        "kylin_cls": ["kylin_cls_create", "kylin_cls_classify", "kylin_cls_destroy",
                      "kylin_cls_last_error_message"],
        "kylin_det": ["kylin_det_create", "kylin_det_detect", "kylin_det_destroy",
                      "kylin_det_last_error_message"],
        "kylin_rec": ["kylin_rec_create", "kylin_rec_recognize", "kylin_rec_destroy",
                      "kylin_rec_last_error_message"],
        "kylin_ocr": ["kylin_ocr_create", "kylin_ocr_recognize", "kylin_ocr_destroy",
                      "kylin_ocr_last_error_message", "kylin_image_rotate180"],
    }
    libraries = 0
    resolved = 0
    failures = []
    handles = []
    try:
        for module, names in symbols.items():
            path = resolve_library(ctx.lib_dir, module)
            try:
                handle = ctypes.CDLL(path)
            except OSError:
                failures.append("cannot load " + path)
                continue
            handles.append(handle)
            libraries += 1
            for name in names:
                try:
                    getattr(handle, name)
                    resolved += 1
                except AttributeError:
                    failures.append("missing symbol %s in %s" % (name, module))
    finally:
        # ctypes unloads on garbage collection; keeping the handles alive inside
        # the case is what lets every lookup hit a live image.
        handles.clear()
    detail = {"libraries": libraries, "symbols": resolved, "failures": failures}
    if failures:
        error = failures[0]
    elif libraries != 4:
        error = "only %d libraries loaded" % libraries
    else:
        error = ""
    return detail, bool(libraries == 4 and resolved == 17 and not failures), error


def case_c02_c03_classify(ctx, inverted):
    fixture = ctx.page_cw180 if inverted else ctx.page
    expected = 1 if inverted else 0
    try:
        cls = kylin_ocr.KylinCls(model_path(ctx, CLS_MODEL))
    except Exception as exc:  # noqa: BLE001 - surfaced as the case error
        return ({"orientation": -1, "expected": expected}, False,
                "KylinCls creation failed: %s" % exc)
    try:
        orientation = cls.classify(fixture.rgb, fixture.width, fixture.height)
    except Exception as exc:  # noqa: BLE001
        return ({"orientation": -1, "expected": expected}, False,
                "KylinCls classify failed: %s" % exc)
    finally:
        del cls
    detail = {"orientation": orientation, "expected": expected}
    passed = orientation == expected
    error = "" if passed else (
        "cls reported %d, expected %d" % (orientation, expected))
    return detail, passed, error


def case_c04_det(ctx):
    try:
        det = kylin_ocr.KylinDet(model_path(ctx, DET_MODEL))
    except Exception as exc:  # noqa: BLE001
        return ({"count": -1}, False, "KylinDet creation failed: %s" % exc)
    try:
        boxes = det.detect(ctx.det.rgb, ctx.det.width, ctx.det.height, MAX_RESULTS)
    except Exception as exc:  # noqa: BLE001
        return ({"count": -1}, False, "KylinDet detect failed: %s" % exc)
    finally:
        del det
    count = len(boxes)
    min_score = 1.0
    in_bounds = True
    for box in boxes:
        min_score = min(min_score, float(box["score"]))
        for corner in range(4):
            if (box["x"][corner] < 0 or box["x"][corner] > ctx.det.width
                    or box["y"][corner] < 0 or box["y"][corner] > ctx.det.height):
                in_bounds = False
    detail = {"count": count, "minScore": round(min_score, 4), "inBounds": in_bounds}
    passed = count >= 1 and in_bounds and min_score >= 0.5
    error = "" if passed else (
        "det: count=%d minScore=%.4f inBounds=%s"
        % (count, min_score, str(in_bounds).lower()))
    return detail, passed, error


def case_c05_rec(ctx):
    try:
        rec = kylin_ocr.KylinRec(model_path(ctx, REC_MODEL), model_path(ctx, DICT_MODEL))
    except Exception as exc:  # noqa: BLE001
        return ({"text": "", "confidence": 0.0}, False,
                "KylinRec creation failed: %s" % exc)
    try:
        result = rec.recognize(ctx.line.rgb, ctx.line.width, ctx.line.height)
    except Exception as exc:  # noqa: BLE001
        return ({"text": "", "confidence": 0.0}, False,
                "KylinRec recognize failed: %s" % exc)
    finally:
        del rec
    text = result["text"]
    confidence = float(result["confidence"])
    detail = {"text": text, "confidence": round(confidence, 4),
              "textLength": len(text.encode("utf-8"))}
    passed = bool(text) and confidence >= 0.5
    error = "" if passed else "rec: empty text or low confidence %.4f" % confidence
    return detail, passed, error


def case_c06_ocr(ctx):
    try:
        engine = kylin_ocr.KylinOcr(
            model_path(ctx, DET_MODEL), model_path(ctx, REC_MODEL),
            model_path(ctx, DICT_MODEL))
    except Exception as exc:  # noqa: BLE001
        return ({"fixtures": []}, False, "KylinOcr creation failed: %s" % exc)
    inputs = [("det", ctx.det), ("page", ctx.page), ("mri", ctx.mri)]
    fixtures = []
    ok = True
    first_error = ""
    try:
        for name, fixture in inputs:
            aggregate = run_ocr(
                engine, fixture, MAX_RESULTS,
                join_path(ctx.fixture_dir, name + ".txt"))
            fixtures.append({"name": name, "result": aggregate_detail(aggregate)})
            if (aggregate["blocks"] < 1 or aggregate["blocks"] > MAX_RESULTS
                    or aggregate["recall"] < 0.85
                    or aggregate["sequential"] < 0.85):
                ok = False
                if not first_error:
                    first_error = (
                        "%s: blocks=%d recall=%.4f sequential=%.4f"
                        % (name, aggregate["blocks"], aggregate["recall"],
                           aggregate["sequential"]))
    finally:
        del engine
    return {"fixtures": fixtures}, ok, first_error


def reference_rotate180(src, width, height):
    """Independent reference: out[(h-1-y), (w-1-x)] = in[y, x]."""
    out = bytearray(len(src))
    for y in range(height):
        src_row = y * width * 3
        dst_row = (height - 1 - y) * width * 3
        for x in range(width):
            from_index = src_row + x * 3
            dst_index = dst_row + (width - 1 - x) * 3
            out[dst_index] = src[from_index]
            out[dst_index + 1] = src[from_index + 1]
            out[dst_index + 2] = src[from_index + 2]
    return bytes(out)


def case_c07_rotate(ctx):
    src = ctx.upright
    bytes_count = len(src.rgb)
    rotated = kylin_ocr.rotate180(src.rgb, src.width, src.height)
    expected = reference_rotate180(src.rgb, src.width, src.height)
    matches = rotated == expected
    double = kylin_ocr.rotate180(rotated, src.width, src.height)
    round_trip = double == src.rgb
    detail = {"bytes": bytes_count, "matchesReference": matches,
              "roundTrip": round_trip}
    passed = matches and round_trip
    error = "" if passed else "rotation does not match the reference transform"
    return detail, passed, error


def case_c08_error_path(ctx):
    ocr_error = ""
    ocr_refused = False
    try:
        engine = kylin_ocr.KylinOcr(
            model_path(ctx, "does/not/exist_det.onnx"),
            model_path(ctx, "does/not/exist_rec.onnx"),
            model_path(ctx, "does/not/exist_dict.txt"))
        # A created engine means the invalid paths were accepted: not refused.
        del engine
    except Exception:  # noqa: BLE001 - refusal is the expected path
        ocr_refused = True
    ocr_error = kylin_ocr.last_ocr_error()

    det_error = ""
    det_refused = False
    try:
        det = kylin_ocr.KylinDet(model_path(ctx, "does/not/exist_det.onnx"))
        del det
    except Exception:  # noqa: BLE001
        det_refused = True
    det_error = kylin_ocr.last_det_error()

    detail = {"ocrRefused": ocr_refused, "detRefused": det_refused,
              "ocrError": ocr_error}
    passed = ocr_refused and bool(ocr_error) and det_refused and bool(det_error)
    error = "" if passed else "invalid model paths did not fail with a message"
    return detail, passed, error


def case_c10_concurrency(ctx):
    try:
        reference_engine = kylin_ocr.KylinOcr(
            model_path(ctx, DET_MODEL), model_path(ctx, REC_MODEL),
            model_path(ctx, DICT_MODEL))
    except Exception as exc:  # noqa: BLE001
        return ({"threads": ctx.threads, "iterationsPerThread": 10,
                 "referenceBlocks": 0, "mismatches": 0}, False,
                "reference engine creation failed: %s" % exc)
    try:
        reference = run_ocr(reference_engine, ctx.page, MAX_RESULTS,
                            join_path(ctx.fixture_dir, "page.txt"))
    finally:
        del reference_engine

    def worker(_index):
        outcome = {"ok": True, "mismatches": 0, "error": ""}
        try:
            engine = kylin_ocr.KylinOcr(
                model_path(ctx, DET_MODEL), model_path(ctx, REC_MODEL),
                model_path(ctx, DICT_MODEL))
        except Exception as exc:  # noqa: BLE001
            outcome["ok"] = False
            outcome["error"] = "thread engine creation failed: %s" % exc
            return outcome
        try:
            for _ in range(10):
                sample = run_ocr(engine, ctx.page, MAX_RESULTS,
                                 join_path(ctx.fixture_dir, "page.txt"))
                if (sample["blocks"] != reference["blocks"]
                        or sample["text"] != reference["text"]
                        or abs(sample["accuracy"] - reference["accuracy"]) > 1e-3):
                    outcome["mismatches"] += 1
                    if not outcome["error"]:
                        outcome["error"] = (
                            "thread result differs from the single-thread reference")
        finally:
            del engine
        return outcome

    with ThreadPoolExecutor(max_workers=ctx.threads) as pool:
        outcomes = list(pool.map(worker, range(ctx.threads)))

    ok = reference["blocks"] > 0
    mismatches = 0
    first_error = ""
    for outcome in outcomes:
        if not outcome["ok"]:
            ok = False
            if not first_error:
                first_error = outcome["error"]
        mismatches += outcome["mismatches"]
    if mismatches > 0:
        ok = False
        if not first_error:
            first_error = "concurrent results diverged"
    detail = {"threads": ctx.threads, "iterationsPerThread": 10,
              "referenceBlocks": reference["blocks"], "mismatches": mismatches}
    return detail, ok, first_error


def case_c11_abi_string(ctx):
    truncation_held = True
    truncated_text = ""
    try:
        rec = kylin_ocr.KylinRec(model_path(ctx, REC_MODEL),
                                 model_path(ctx, DICT_MODEL))
    except Exception as exc:  # noqa: BLE001
        return ({"blocks": 0, "maxTextLen": 0, "multibyteBlocks": 0,
                 "truncatedBytes": 0, "truncationHeld": False}, False,
                "KylinRec creation failed: %s" % exc)
    try:
        full = rec.recognize(ctx.line.rgb, ctx.line.width, ctx.line.height)
        full_text = full["text"]
        # The caller window is 16 bytes: the core may write at most 15 plus the
        # terminator. The wrapper allocates exactly that window, so the bytes
        # past `out_text_size` are not observable from Python; the length and
        # prefix checks are the observable half of the contract.
        small = rec.recognize(ctx.line.rgb, ctx.line.width, ctx.line.height, 16)
        truncated_text = small["text"]
        truncated_bytes = len(truncated_text.encode("utf-8"))
        if truncated_bytes < 1 or truncated_bytes > 15:
            truncation_held = False
        if not full_text.startswith(truncated_text):
            truncation_held = False
    except Exception:  # noqa: BLE001
        truncation_held = False
    finally:
        del rec

    try:
        engine = kylin_ocr.KylinOcr(
            model_path(ctx, DET_MODEL), model_path(ctx, REC_MODEL),
            model_path(ctx, DICT_MODEL))
    except Exception as exc:  # noqa: BLE001
        return ({"blocks": 0, "maxTextLen": 0, "multibyteBlocks": 0,
                 "truncatedBytes": 0, "truncationHeld": truncation_held}, False,
                "KylinOcr creation failed: %s" % exc)
    try:
        blocks = engine.recognize(ctx.page.rgb, ctx.page.width, ctx.page.height, 64)
    except Exception as exc:  # noqa: BLE001
        return ({"blocks": 0, "maxTextLen": 0, "multibyteBlocks": 0,
                 "truncatedBytes": 0, "truncationHeld": truncation_held}, False,
                "KylinOcr recognize failed: %s" % exc)
    finally:
        del engine

    max_text_len = 0
    multibyte_blocks = 0
    ok = True
    first_error = ""
    for index, block in enumerate(blocks):
        text = block["text"]
        byte_length = len(text.encode("utf-8"))
        max_text_len = max(max_text_len, byte_length)
        if byte_length > 1023:
            ok = False
            if not first_error:
                first_error = "text beyond the documented 1023-byte cap"
        if any(ord(ch) > 0x7F for ch in text):
            multibyte_blocks += 1
    if not truncation_held:
        ok = False
        if not first_error:
            first_error = "truncation contract violated"
    detail = {"blocks": len(blocks), "maxTextLen": max_text_len,
              "multibyteBlocks": multibyte_blocks,
              "truncatedBytes": len(truncated_text.encode("utf-8")),
              "truncationHeld": truncation_held}
    passed = ok and multibyte_blocks > 0
    if not passed and not first_error:
        first_error = "no multi-byte (CJK) text observed"
    return detail, passed, first_error


def case_c12_max_bound(ctx):
    try:
        det = kylin_ocr.KylinDet(model_path(ctx, DET_MODEL))
    except Exception as exc:  # noqa: BLE001
        return ({"detMax": 1, "detCount": -1, "ocrMax": 1, "ocrCount": -1,
                 "firstText": ""}, False, "KylinDet creation failed: %s" % exc)
    try:
        det_boxes = det.detect(ctx.det.rgb, ctx.det.width, ctx.det.height, 1)
    except Exception as exc:  # noqa: BLE001
        return ({"detMax": 1, "detCount": -1, "ocrMax": 1, "ocrCount": -1,
                 "firstText": ""}, False,
                "det with max_boxes=1 failed: %s" % exc)
    finally:
        del det

    try:
        engine = kylin_ocr.KylinOcr(
            model_path(ctx, DET_MODEL), model_path(ctx, REC_MODEL),
            model_path(ctx, DICT_MODEL))
    except Exception as exc:  # noqa: BLE001
        return ({"detMax": 1, "detCount": len(det_boxes), "ocrMax": 1,
                 "ocrCount": -1, "firstText": ""}, False,
                "KylinOcr creation failed: %s" % exc)
    try:
        blocks = engine.recognize(ctx.det.rgb, ctx.det.width, ctx.det.height, 1)
    except Exception as exc:  # noqa: BLE001
        return ({"detMax": 1, "detCount": len(det_boxes), "ocrMax": 1,
                 "ocrCount": -1, "firstText": ""}, False,
                "ocr with max_results=1 failed: %s" % exc)
    finally:
        del engine

    first_text = blocks[0]["text"] if blocks else ""
    detail = {"detMax": 1, "detCount": len(det_boxes), "ocrMax": 1,
              "ocrCount": len(blocks), "firstText": first_text}
    passed = len(det_boxes) <= 1 and len(blocks) <= 1
    error = "" if passed else "a max_* bound was exceeded"
    return detail, passed, error


def case_c17_determinism(ctx):
    try:
        engine = kylin_ocr.KylinOcr(
            model_path(ctx, DET_MODEL), model_path(ctx, REC_MODEL),
            model_path(ctx, DICT_MODEL))
    except Exception as exc:  # noqa: BLE001
        return ({"repeats": 5, "blocks": 0, "mismatches": 0, "text": ""}, False,
                "KylinOcr creation failed: %s" % exc)
    try:
        reference = engine.recognize(ctx.page.rgb, ctx.page.width,
                                     ctx.page.height, MAX_RESULTS)
        if not reference:
            return ({"repeats": 5, "blocks": 0, "mismatches": 0, "text": ""}, False,
                    "reference recognize produced no blocks")
        reference_text = [block["text"] for block in reference]
        reference_confidence = [float(block["confidence"]) for block in reference]
        joined = "\n".join(reference_text)
        repeats = 5
        mismatches = 0
        for _ in range(repeats):
            sample = engine.recognize(ctx.page.rgb, ctx.page.width,
                                      ctx.page.height, MAX_RESULTS)
            if len(sample) != len(reference):
                mismatches += 1
                continue
            for index, block in enumerate(sample):
                if (block["text"] != reference_text[index]
                        or abs(float(block["confidence"])
                               - reference_confidence[index]) > 1e-3):
                    mismatches += 1
                    break
    finally:
        del engine
    detail = {"repeats": 5, "blocks": len(reference), "mismatches": mismatches,
              "text": joined}
    passed = mismatches == 0 and len(reference) > 0
    error = "" if passed else "repeated runs diverged across blocks"
    return detail, passed, error


def case_c18_buffer(ctx):
    try:
        engine = kylin_ocr.KylinOcr(
            model_path(ctx, DET_MODEL), model_path(ctx, REC_MODEL),
            model_path(ctx, DICT_MODEL))
    except Exception as exc:  # noqa: BLE001
        return ({"count": -1, "capEnforced": False}, False,
                "KylinOcr creation failed: %s" % exc)
    try:
        blocks = engine.recognize(ctx.page.rgb, ctx.page.width, ctx.page.height, 3)
        # The cap is only meaningful if the image actually has more blocks than the
        # cap: without this control, "count <= 3" would pass on an empty result.
        full = engine.recognize(ctx.page.rgb, ctx.page.width, ctx.page.height, 256)
    except Exception as exc:  # noqa: BLE001
        return ({"count": -1, "fullCount": -1, "capEnforced": False},
                False, "KylinOcr recognize failed: %s" % exc)
    finally:
        del engine
    count = len(blocks)
    full_count = len(full)
    filled = count > 0 and all(block["text"] for block in blocks)
    # The wrapper allocates its own result array, so slots past `out_count` are
    # not observable from Python. The observable part of the contract is that the
    # caller's cap TRUNCATES: 3 must be honoured while 256 returns more.
    cap_enforced = 0 < count <= 3 and full_count > count
    detail = {"count": count, "fullCount": full_count,
              "capEnforced": cap_enforced}
    passed = cap_enforced and filled
    error = "" if passed else "max_results=3 did not truncate a larger result set"
    return detail, passed, error


# ------------------------------------------------------------------------- main

class Context:
    def __init__(self):
        self.fixture_dir = ""
        self.models_dir = ""
        self.lib_dir = ""
        self.threads = 4
        self.upright = None
        self.det = None
        self.page = None
        self.page_cw180 = None
        self.line = None
        self.mri = None


def case_selected(selection, case_id):
    if not selection:
        return True
    return any(token.strip() == case_id for token in selection.split(","))


def write_report(path, ctx, cases):
    passed = sum(1 for case in cases if case["status"] == "pass")
    failed = len(cases) - passed
    core_name = core_library_name()
    core_path = resolve_library(ctx.lib_dir, "kylin_ocr")
    try:
        with open(core_path, "rb") as stream:
            core_sha = hashlib.sha256(stream.read()).hexdigest()
    except OSError:
        core_sha = ""
    report = {
        "schema": SCHEMA,
        "lang": "python",
        "sample": SAMPLE_NAME,
        "artifact": {"core": core_name, "sha256": core_sha},
        "platform": platform_name(),
        "cases": cases,
        "summary": {"total": len(cases), "passed": passed, "failed": failed,
                    "skipped": 0},
        "fixtures": ctx.fixture_dir,
        "models": ctx.models_dir,
    }
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    return passed, failed


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="KylinOCR Python-wrapper E2E sample (the runner).")
    parser.add_argument("--fixtures", required=True, help="fixture directory")
    parser.add_argument("--models", required=True, help="model directory")
    parser.add_argument("--lib-dir", required=True, help="staged core lib directory")
    parser.add_argument("--out", required=True, help="JSON report path")
    parser.add_argument("--threads", type=int, default=4, help="C10 worker count")
    parser.add_argument("--case", default="",
                        help="run one id or a comma-separated list (e.g. C01,C11)")
    args = parser.parse_args(argv)
    if args.threads < 1:
        args.threads = 1

    ctx = Context()
    ctx.fixture_dir = args.fixtures
    ctx.models_dir = args.models
    ctx.lib_dir = args.lib_dir
    ctx.threads = args.threads

    # Must happen before ANY engine is created (the loader is cached at first use).
    configure_windows_loader()
    kylin_ocr.set_lib_dir(ctx.lib_dir)

    names = ["upright", "det", "page", "line", "mri", "page_cw180"]
    try:
        for name in names:
            setattr(ctx, name, load_fixture(
                join_path(ctx.fixture_dir, name + ".rgb")))
    except (OSError, RuntimeError) as exc:
        sys.stderr.write("%s: %s\n" % (SAMPLE_NAME, exc))
        return 2

    producers = {
        "C01": lambda: case_c01_load(ctx),
        "C02": lambda: case_c02_c03_classify(ctx, False),
        "C03": lambda: case_c02_c03_classify(ctx, True),
        "C04": lambda: case_c04_det(ctx),
        "C05": lambda: case_c05_rec(ctx),
        "C06": lambda: case_c06_ocr(ctx),
        "C07": lambda: case_c07_rotate(ctx),
        "C08": lambda: case_c08_error_path(ctx),
        "C10": lambda: case_c10_concurrency(ctx),
        "C11": lambda: case_c11_abi_string(ctx),
        "C12": lambda: case_c12_max_bound(ctx),
        "C17": lambda: case_c17_determinism(ctx),
        "C18": lambda: case_c18_buffer(ctx),
    }

    cases = []
    # Selection happens BEFORE the producer runs: `--case C11` must not execute
    # the other cases (C10 alone takes longer than a single-case diagnosis).
    for case_id in CASE_ORDER:
        if not case_selected(args.case, case_id):
            continue
        detail, passed, error = producers[case_id]()
        cases.append({
            "id": case_id,
            "name": CASE_NAMES[case_id],
            "status": "pass" if passed else "fail",
            "detail": detail,
            "error": "" if passed else error,
        })
        sys.stderr.write("[%s] %-22s %s\n" % (
            case_id, CASE_NAMES[case_id], "pass" if passed else "FAIL"))
        if not passed and error:
            sys.stderr.write("      %s\n" % error)

    try:
        passed_count, failed_count = write_report(args.out, ctx, cases)
    except OSError as exc:
        sys.stderr.write("%s: cannot write %s: %s\n" % (SAMPLE_NAME, args.out, exc))
        return 2
    sys.stderr.write("wrote %s (%d/%d cases pass)\n" % (
        args.out, passed_count, len(cases)))
    return 0 if failed_count == 0 else 3


if __name__ == "__main__":
    sys.exit(main())
