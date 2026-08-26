# Architecture

KylinOCR is organized around a **standalone C/C++ core** with thin,
per-language bindings and a **centralized distribution root**. The SDK rules
(below) constrain how these pieces fit together.

## Repository layout

```
KylinOCR/
├── core/            # standalone package (zero wrapper dependency; C ABI / prebuilt lib)
│   ├── native/      #   per-platform system OCR (ios/macos/android/ohos/windows)
│   ├── local/       #   cross-platform C/C++ shared core (cls/det/rec/ocr)
│   └── cloud/       #   cloud OCR (placeholder)
├── wrappers/        # thin per-language packages, delegate to core/cpp
├── examples/        # integration demos (core_only_cpp, dart_with_core, dart_with_wrapper)
├── test/            # centralized tests (core + wrappers layered)
├── docs/            # architecture + API docs
├── dist/            # centralized distribution (gitignored except .gitkeep + README)
└── scripts/         # build / sync / package -> dist / build_docs
```

## Core is standalone

`core/` is the source of truth and is **fully self-contained** — it must not
import or depend on any wrapper framework (lint + AGENTS constraint). It comes
in three flavors:

- **`core/local`** — the cross-platform C/C++ shared core (`cls` / `det` /
  `rec` / `ocr`) built with ONNX Runtime. This is the workhorse.
- **`core/native`** — per-platform system OCR (iOS Vision, macOS Vision,
  Android ML Kit, Windows WinRT, HarmonyOS Core Vision), plus the C interop
  glue.
- **`core/cloud`** — cloud OCR (placeholder).

Consumers can take `core/` as-is (C ABI / prebuilt library) with **zero**
wrapper dependency. Nothing downstream is required to build or run the core.

## Wrappers are thin bindings

`wrappers/<lang>/` (dart, java, swift, objc) are **thin bindings only**: they
register a channel and delegate to `core/`. No OCR logic is reimplemented in a
wrapper. For example, `wrappers/dart` exposes `OcrEngine`, which mostly maps to
`kylin_ocr_*`/`kylin_cls_*` calls through FFI / platform channels and forwards
to system/cloud providers where configured. The wrapper never owns the OCR
pipeline.

## Centralized dist and test

- **`dist/`** is the single distribution root. All build outputs redirect here:
  `dist/packages/{lib,include}`, `dist/build/`, `dist/out/`. Build output is not
  scattered across source directories. See `scripts/package.sh`, which stages a
  CMake build of `core/local` into `dist/packages/`.
- **`test/`** is centralized (core + wrappers layered) rather than scattered
  per wrapper.

## Module mapping (libkylin_*)

`core/local/CMakeLists.txt` builds four shared libraries, each exposing a
stable C ABI (see `docs/api.md`):

| Library       | Source dir                              | What it does                                            |
|---------------|-----------------------------------------|---------------------------------------------------------|
| `libkylin_cls`| `RotationDetect/PaddleDetect/cls/`      | Direction classification: 0° upright vs 180° upside-down |
| `libkylin_det`| `OCR/PaddleOCR/det/`                    | Text detection (DB — Differentiable Binarization), returns 4-point boxes |
| `libkylin_rec`| `OCR/PaddleOCR/rec/`                    | Text recognition (SVTR-LCNet) via CTC greedy decode     |
| `libkylin_ocr`| `OCR/PaddleOCR/` (src/kylin_ocr.cpp)   | Combined det + rec pipeline: det → crop → rec → merged results |

`libkylin_ocr` links `kylin_det` + `kylin_rec` and is self-contained, so a
consumer only needs `libkylin_ocr` (plus `libkylin_cls`) for the full flow.

## OCR flow

```
Original image
  → cls (180° rotation detection)              [if 180°, rotate the whole image]
  → det (text region detection)                [returns 4-point boxes]
  → crop each text region from the upright image
  → rec (text recognition on each crop)         [returns text + confidence]
  → combine: {box + text + confidence}
```

## Platform integration

All platforms call the same C ABI: C interop (iOS/macOS), JNI (Android),
P/Invoke (Windows), NAPI (HarmonyOS NEXT). Identical OCR behavior across
platforms is guaranteed by reusing one implementation.