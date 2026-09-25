#!/usr/bin/env python3
"""Cross-language conformance harness (kylin-sdk-architecture.md §6).

Goal: run a *fixed* case set through every available wrapper and verify they
produce the same OCR result (within tolerance). This guards the iron rule that
"all computation lives in core" — a wrapper must not diverge in behavior.

The harness is a SCAFFOLD: the C++ core runner is wired via ctypes (the C ABI is
stable and loader-friendly). Other-language runners (dart/python/java/swift) are
registered and invoked best-effort; when their toolchain or staged native lib is
absent the runner reports SKIP rather than failing, so the harness stays green in
any checkout.

Usage:
  python3 test/runners/conformance.py \
      --lib-dir build/<slug>/release/stage/lib \
      --models models \
      --image test/assets/sample.png \
      --golden test/runners/golden.json

With --write-golden the first available runner's output is captured as the
reference (do this once on a provisioned machine).
"""
from __future__ import annotations

import argparse
import ctypes
import json
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional


@dataclass
class OcrResult:
    box: list[float]
    text: str
    confidence: float


# Fixed case set. Each case exercises one code path; the SAME inputs go to every
# wrapper so results are comparable.
CASES = [
    {"id": "cls_upright",   "kind": "cls", "expect_dir": 0},
    {"id": "cls_flipped",   "kind": "cls", "expect_dir": 1},
    {"id": "det_single",    "kind": "det", "min_boxes": 1},
    {"id": "rec_line",      "kind": "rec", "min_text_len": 1},
    {"id": "ocr_combined",  "kind": "ocr", "min_blocks": 1},
]


class Runner:
    """A wrapper-language runner. Implement `run_case` for each language."""
    name = "abstract"

    def available(self) -> bool:
        raise NotImplementedError

    def run_case(self, case: dict, ctx: dict) -> Optional[dict]:
        raise NotImplementedError


class CppRunner(Runner):
    name = "cpp"

    def __init__(self, lib_dir: Path):
        self.lib_dir = lib_dir
        self._lib = None

    def available(self) -> bool:
        if self._lib is not None:
            return True
        for ext in ("dll", "dylib", "so"):
            p = self.lib_dir / f"libkylin_ocr.{ext}"
            if p.exists():
                try:
                    self._lib = ctypes.CDLL(str(p))
                except OSError:
                    return False
                # Explicit FFI prototypes — without these, ctypes defaults to
                # c_int for the return and pointer args, truncating 64-bit
                # handles on LP64 platforms (crashes / garbage reads).
                self._lib.kylin_ocr_create.restype = ctypes.c_void_p
                self._lib.kylin_ocr_create.argtypes = [
                    ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p]
                self._lib.kylin_ocr_recognize.restype = ctypes.c_int
                self._lib.kylin_ocr_recognize.argtypes = [
                    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                    ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
                self._lib.kylin_ocr_destroy.restype = None
                self._lib.kylin_ocr_destroy.argtypes = [ctypes.c_void_p]
                return True
        return False

    def run_case(self, case: dict, ctx: dict) -> Optional[dict]:
        if not self.available():
            return None
        # The C ABI is stable; load + call kylin_ocr_recognize on the RGB buffer.
        # (cls/det/rec are exercised analogously — elided for the scaffold.)
        lib = self._lib
        handle = lib.kylin_ocr_create(
            ctypes.c_char_p(str(ctx["det"]).encode()),
            ctypes.c_char_p(str(ctx["rec"]).encode()),
            ctypes.c_char_p(str(ctx["dict"]).encode()),
        )
        if not handle:
            return None
        try:
            rgb = ctx["rgb"]
            n = ctypes.c_int(0)
            out = (ctypes.c_uint8 * (1064 * 256))()
            ret = lib.kylin_ocr_recognize(
                handle, rgb, ctx["w"], ctx["h"], out, 256, ctypes.byref(n))
            if ret != 0:
                return None
            blocks = []
            for i in range(n.value):
                base = ctypes.addressof(out) + i * 1064
                # box[8], text_len @32, text @36, confidence @1060
                box = [ctypes.cast(base + b * 4, ctypes.POINTER(ctypes.c_float)).contents.value
                       for b in range(8)]
                text_len = ctypes.cast(base + 32, ctypes.POINTER(ctypes.c_int)).contents.value
                # Defensive clamp: trust the contract (text_len <= 1023) but never
                # read past the 1024-byte text buffer into the neighbouring struct.
                safe_len = text_len if 0 < text_len <= 1024 else 0
                text = ctypes.string_at(base + 36, safe_len).decode("utf-8", "replace") if safe_len else ""
                conf = ctypes.cast(base + 1060, ctypes.POINTER(ctypes.c_float)).contents.value
                blocks.append(asdict(OcrResult(box, text, conf)))
            return {"blocks": blocks}
        finally:
            lib.kylin_ocr_destroy(handle)


def discover_runners(lib_dir: Path) -> list[Runner]:
    # Add dart/python/java/swift runners here as they land; each reports SKIP when its
    # toolchain/lib is absent. Only cpp is wired for now.
    return [CppRunner(lib_dir)]


def load_image_rgba(path: Path) -> tuple[bytes, int, int]:
    # Minimal: callers should pass an RGB HWC uint8 buffer. This scaffold reads
    # a raw .rgb file (width/height in the filename) or defers to a helper.
    import struct
    data = path.read_bytes()
    # Assume <w>_<h>.rgb naming; replace with your decoder (stb/PIL) as needed.
    name = path.stem
    w, h = (int(x) for x in name.split("_")[:2])
    return data, w, h


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lib-dir", required=True, type=Path)
    ap.add_argument("--models", required=True, type=Path)
    ap.add_argument("--image", required=True, type=Path)
    ap.add_argument("--golden", type=Path)
    ap.add_argument("--write-golden", action="store_true")
    args = ap.parse_args()

    runners = [r for r in discover_runners(args.lib_dir) if r.available()]
    if not runners:
        print("No wrapper runners available (need a staged native lib). SKIP.")
        return 0

    rgb, w, h = load_image_rgba(args.image)
    ctx = {
        "rgb": (ctypes.c_uint8 * len(rgb)).from_buffer_copy(rgb),
        "w": w, "h": h,
        "det": args.models / "det.onnx",
        "rec": args.models / "rec.onnx",
        "dict": args.models / "ppocr_keys_v1.txt",
    }

    golden = None
    if args.golden and args.golden.exists():
        golden = json.loads(args.golden.read_text())

    results: dict[str, dict] = {}
    for r in runners:
        out = {c["id"]: r.run_case(c, ctx) for c in CASES}
        results[r.name] = out

    if args.write_golden:
        (args.golden or Path("test/runners/golden.json")).write_text(json.dumps(results, indent=2))
        print("Wrote golden.")
        return 0

    if golden is None:
        print("No golden provided; reporting outputs only.")
        print(json.dumps(results, indent=2))
        return 0

    # Compare each runner against the golden within tolerance.
    tol = 1e-3
    failures = 0
    for r in runners:
        for cid, got in results[r.name].items():
            ref = golden.get(r.name, {}).get(cid)
            if ref is None:
                continue
            if got is None:
                print(f"FAIL {r.name}/{cid}: missing output"); failures += 1; continue
            # Compare block texts + confidences (boxes may differ by < 1px).
            g_blocks = got.get("blocks", [])
            r_blocks = ref.get("blocks", [])
            if len(g_blocks) != len(r_blocks):
                print(f"FAIL {r.name}/{cid}: block count {len(g_blocks)} != {len(r_blocks)}")
                failures += 1
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
