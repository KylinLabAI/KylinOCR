# core/local — PaddleOCR local inference (cls + det + rec + ocr)

Phase 1 implementation. Provides on-device PaddleOCR inference for:
- **cls** — direction classification (0° vs 180°), used by ALL platforms
  for consistent rotation detection before OCR. Lives under
  `RotationDetect/PaddleDetect/cls/` (separated from OCR because it is a
  generic image-rotation detector, not OCR-specific).
- **det** — text detection (DB — Differentiable Binarization). Detects
  text regions and returns quadrilateral bounding boxes. Lives under
  `OCR/PaddleOCR/det/`.
- **rec** — text recognition (SVTR-LCNet / PP-LCNetV3). Recognizes text
  from single-line text crops produced by det. Lives under
  `OCR/PaddleOCR/rec/`.
- **ocr** — combined det + rec pipeline. Orchestrates det → crop → rec
  and returns combined results (text + 4-point box + confidence per text
  block). Lives under `OCR/PaddleOCR/`.

The PaddleOCR fallback engine (for Xiaomi / OPPO / vivo and other devices
without HMS Core or Google Play Services) uses the combined `ocr` pipeline.

## Architecture

```
core/local/
├── common/include/
│   ├── sancask_image.h              ← Header-only: bilinear resize, upsample,
│   │                                   CHW tensor, rotate_180, crop_text_region
│   └── sancask_geometry.h           ← Header-only: convex hull, minAreaRect,
│                                       unclip_box, order_points (DB postprocessing)
│
├── RotationDetect/
│   └── PaddleDetect/
│       └── cls/                     ← Direction classification (0°/180°)
│           ├── include/sancask_cls.h   ← Public C API (stable ABI)
│           └── src/sancask_cls.cpp     ← ONNX Runtime inference (48×192 input)
│
├── OCR/
│   └── PaddleOCR/
│       ├── det/                      ← Text detection (DB algorithm)
│       │   ├── include/sancask_det.h   ← Public C API (4-point boxes)
│       │   └── src/sancask_det.cpp     ← ONNX Runtime + DB postprocessing
│       ├── rec/                      ← Text recognition (SVTR-LCNet)
│       │   ├── include/sancask_rec.h   ← Public C API (CTC decode)
│       │   └── src/sancask_rec.cpp    ← ONNX Runtime + CTC greedy decode (48×W)
│       ├── include/sancask_ocr.h    ← Combined det+rec C API
│       └── src/sancask_ocr.cpp      ← Orchestrates det → crop → rec
│
├── models/                          ← Model assets (downloaded separately)
│   ├── cls/README.md
│   ├── det/README.md
│   └── rec/README.md
├── CMakeLists.txt                   ← Builds libsancask_cls + _det + _rec + _ocr
└── README.md                        ← This file
```

## Why the split between RotationDetect and OCR?

- **RotationDetect** holds models that detect/correct image rotation. cls is
  the first one; future additions may include a full 4-angle classifier
  (0°/90°/180°/270°) and document layout analysis (PP-DocLayout).
- **OCR** holds models that recognize text. det detects text regions, rec
  recognizes text content, and `sancask_ocr` combines them into a single
  pipeline.

This separation keeps the door open for future AI model integrations (e.g.
PP-DocLayout for medical ultrasound/CT picture cropping, self-trained models
for specific medical document types) without disturbing existing modules.

## Why C/C++ shared core?

All platforms (Android JNI, iOS/macOS C interop, Windows P/Invoke, HarmonyOS
NAPI) call the **same** C API. This guarantees identical OCR behavior across
platforms and avoids maintaining 5 separate implementations. The inference
engine is ONNX Runtime (cross-platform, CPU + NNAPI/CoreML/DirectML acceleration).

## OCR pipeline (standard PaddleOCR flow)

```
Original image
  → cls (180° rotation detection)              [if 180°, rotate the whole image]
  → det (text region detection)                [returns 4-point boxes]
  → crop each text region from the upright image
  → rec (text recognition on each crop)         [returns text + confidence]
  → combine: {box + text + confidence}
```

Key point: rec is never designed to parse multi-line full images; it can only
work normally with cropped single-line text fragments provided by det. det is
an essential link and cannot be omitted.

## Building

### Desktop / CI (macOS, Linux, Windows)

```bash
cd core/local
mkdir build && cd build
cmake .. \
  -DONNXRUNTIME_LIBDIR=/path/to/onnxruntime/lib \
  -DONNXRUNTIME_INCLUDE_DIR=/path/to/onnxruntime/include
cmake --build . --config Release
```

Produces four shared libraries:
- `libsancask_cls.{so,dylib,dll}` — direction classification
- `libsancask_det.{so,dylib,dll}` — text detection
- `libsancask_rec.{so,dylib,dll}` — text recognition
- `libsancask_ocr.{so,dylib,dll}` — combined det+rec pipeline (links det + rec)

### Android (via Gradle)

The JNI bridge is built by Gradle's `externalNativeBuild`. See
`wrappers/dart/android/build.gradle` and
`wrappers/dart/android/src/main/cpp/CMakeLists.txt`.

The JNI library compiles cls + det + rec + ocr sources directly into a single
`libsancask_ocr_jni.so` (avoids packaging multiple .so files).

### iOS / macOS (via CocoaPods / Swift Package)

Add the C++ sources to the podspec / SPM target and link ONNX Runtime
(static library or framework). The Swift plugin calls the C API via a
bridging header.

### Windows (via MSBuild)

Compile the C++ sources into a DLL and link ONNX Runtime. The C# plugin
calls the C API via P/Invoke (`[DllImport("sancask_cls")]`).

## Model files

Model assets are NOT committed to git (too large). Download from the
[PaddleOCR model zoo](https://github.com/PaddlePaddle/PaddleOCR/blob/main/doc/doc_ch/PP-OCRv4/PP-OCRv4_introduction.md)
and convert to ONNX format. See:
- [models/cls/README.md](models/cls/README.md) — cls model (~1.2 MB)
- [models/det/README.md](models/det/README.md) — det model (~4.5 MB)
- [models/rec/README.md](models/rec/README.md) — rec model + dictionary (~5.5 MB + 80 KB)

Total quantized size for the minimal free-tier fallback (cls + det + rec) is
~9 MB, dynamically downloaded instead of being built into the initial
installation package.

## Engine parameters

### cls (direction classification)

| Parameter | Value |
|-----------|-------|
| Model | ch_ppocr_mobile_v2.0_cls.onnx |
| Input shape | [1, 3, 48, 192] |
| Output shape | [1, 2] |
| Normalization mean | [0.5, 0.5, 0.5] |
| Normalization std | [0.5, 0.5, 0.5] |
| Output mapping | 0 = 0° (upright), 1 = 180° (upside-down) |
| Model size | ~1.2 MB |

### det (text detection, DB)

| Parameter | Value |
|-----------|-------|
| Model | ch_PP-OCRv4_det_infer.onnx |
| Input shape | [1, 3, H, W] (long side ≤ 960, padded to multiple of 32) |
| Output shape | [1, 1, H/4, W/4] (segmentation map) |
| Normalization mean | [0.485, 0.456, 0.406] (ImageNet) |
| Normalization std | [0.229, 0.224, 0.225] |
| Threshold | 0.3 (sigmoid output) |
| Unclip ratio | 1.6 |
| Min box area | 16 px |
| Model size | ~4.5 MB |

### rec (text recognition, SVTR-LCNet)

| Parameter | Value |
|-----------|-------|
| Model | ch_PP-OCRv4_rec_infer.onnx |
| Input shape | [1, 3, 48, W] (W = dynamic, max 320) |
| Output shape | [1, seq_len, num_classes] (~6624 classes) |
| Dictionary | ppocr_keys_v1.txt (6623 chars, UTF-8) |
| Normalization mean | [0.5, 0.5, 0.5] |
| Normalization std | [0.5, 0.5, 0.5] |
| Decoding | CTC greedy (skip blanks + consecutive duplicates) |
| Model size | ~5.5 MB |

## Integration with native cores

| Platform | File | Integration |
|----------|------|-------------|
| Android | `core/native/android/.../SanCaskOcrCore.kt` | JNI → `sancask_cls_classify` + `sancask_ocr_recognize` (combined det+rec) |
| iOS | `core/native/ios/SanCaskOcrCore.swift` | C interop → `sancask_cls_classify` (rotation before Vision) |
| macOS | `core/native/macos/SanCaskOcrCore.swift` | C interop → `sancask_cls_classify` (rotation before Vision) |
| Windows | `core/native/windows/SanCaskOcrCore.cs` | P/Invoke → `sancask_cls_classify` (rotation before WinRT) |
| HarmonyOS NEXT | `core/native/ohos/.../SanCaskOcrCore.ets` | NAPI → `sancask_cls_classify` (rotation before Core Vision) |

On Android, the PaddleOCR `ocr` (combined det + rec) pipeline is used as the
terminal fallback engine when neither HMS ML Kit nor Google ML Kit is
available. On iOS/macOS/Windows/HarmonyOS NEXT, the system OCR engine
(Vision / WinRT / Core Vision) handles detection internally and only cls is
used for rotation correction. Future versions may integrate the full
PaddleOCR pipeline on those platforms as well.

## Future: integrating other AI models

The folder structure is designed to accommodate additional AI models:
- New rotation-detection models → `RotationDetect/<framework>/<model>/`
- New OCR components → `OCR/<framework>/<component>/`
- Document layout analysis (e.g. PP-DocLayout) → `RotationDetect/` or a new
  top-level directory under `core/local/`
- Self-trained models for specific medical document types → drop into the
  appropriate framework subdirectory and expose via a C API following the
  same pattern.
