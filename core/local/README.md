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
│   ├── kylin_image.h              ← Header-only: bilinear resize, upsample,
│   │                                   CHW tensor, rotate_180, crop_text_region
│   └── kylin_geometry.h           ← Header-only: convex hull, minAreaRect,
│                                       unclip_box, order_points (DB postprocessing)
│
├── RotationDetect/
│   └── PaddleDetect/
│       └── cls/                     ← Direction classification (0°/180°)
│           ├── include/kylin_cls.h   ← Public C API (stable ABI)
│           └── src/kylin_cls.cpp     ← ONNX Runtime inference (48×192 input)
│
├── OCR/
│   └── PaddleOCR/
│       ├── det/                      ← Text detection (DB algorithm)
│       │   ├── include/kylin_det.h   ← Public C API (4-point boxes)
│       │   └── src/kylin_det.cpp     ← ONNX Runtime + DB postprocessing
│       ├── rec/                      ← Text recognition (SVTR-LCNet)
│       │   ├── include/kylin_rec.h   ← Public C API (CTC decode)
│       │   └── src/kylin_rec.cpp    ← ONNX Runtime + CTC greedy decode (48×W)
│       ├── include/kylin_ocr.h    ← Combined det+rec C API
│       └── src/kylin_ocr.cpp      ← Orchestrates det → crop → rec
│
├── models/                          ← Model assets (downloaded separately)
│   ├── cls/README.md
│   ├── det/README.md
│   └── rec/README.md
├── CMakeLists.txt                   ← Builds libkylin_cls + _det + _rec + _ocr
└── README.md                        ← This file
```

## Why the split between RotationDetect and OCR?

- **RotationDetect** holds models that detect/correct image rotation. cls is
  the first one; future additions may include a full 4-angle classifier
  (0°/90°/180°/270°) and document layout analysis (PP-DocLayout).
- **OCR** holds models that recognize text. det detects text regions, rec
  recognizes text content, and `kylin_ocr` combines them into a single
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
  -DONNXRUNTIME_INCLUDE_DIR=/path/to/onnxruntime/include \
  -DKYLINMASK_ROOT=/path/to/kylinmask-sdk
cmake --build . --config Release
```

`KYLINMASK_ROOT` is a CMake cache variable pointing at a KylinMask C SDK root
with `include/kylinmask.h` + `include/kylinmask.hpp` and `lib/` containing the
kylinmask library. Fetch the published artifact from KylinArtifacts instead of
building a sibling KylinMask checkout (sha256-verified by `kyart` against the
store manifest). The package root holds `include/kylinmask.h` +
`include/kylinmask.hpp` and the library under `lib/`, in this build's layout
`lib/<os>-<arch>/` (e.g. `lib/darwin-x64/libkylinmask.dylib`):

```bash
python3 scripts/pull-kylinmask.py    # -> vendor/kylinmask/ (no version field in
                                    #    kylinartifacts.json => latest published,
                                    #    resolved by kyart and recorded in the lock)
```

then pass `--kylinmask-dir <repo>/vendor/kylinmask` to `scripts/build.py` (or
use the default `vendor/kylinmask` link). The script forwards the resolved
root to CMake as `-DKYLINMASK_ROOT=`; no module-location environment variable
is consulted. KylinMask is the only external Kylin dependency of the C++ core.
The store is private, so the pull itself needs credentials: the tooling reads
`GITHUB_TOKEN` (GitHub-mirror release assets) and `GITEE_TOKEN` (Gitee primary manifest);
the workflows map their declared `GH_CI_PUBLIC_TOKEN` / `GITEE_RELEASE_TOKEN` onto those
names in the step that runs the pull.

The logger redaction can be tested standalone (no ONNX Runtime needed):

```bash
cmake -S core/local/common/tests -B build/redact-test -DKYLINMASK_ROOT=/path/to/kylinmask-sdk
cmake --build build/redact-test --config Release
cd build/redact-test && ctest -C Release
```

Produces four shared libraries:
- `libkylin_cls.{so,dylib,dll}` — direction classification
- `libkylin_det.{so,dylib,dll}` — text detection
- `libkylin_rec.{so,dylib,dll}` — text recognition
- `libkylin_ocr.{so,dylib,dll}` — combined det+rec pipeline (links det + rec)

### Android (via Gradle)

The JNI bridge is built by Gradle's `externalNativeBuild`. See
`wrappers/kotlin/build.gradle` and
`wrappers/kotlin/src/main/cpp/CMakeLists.txt`.

The JNI library compiles cls + det + rec + ocr sources directly into a single
`libkylin_ocr_jni.so` (avoids packaging multiple .so files).

### iOS / macOS (via CocoaPods / Swift Package)

Add the C++ sources to the podspec / SPM target and link ONNX Runtime
(static library or framework). The Swift plugin calls the C API via a
bridging header.

### Windows (via MSBuild)

Compile the C++ sources into a DLL and link ONNX Runtime. The C# plugin
calls the C API via P/Invoke (`[DllImport("kylin_cls")]`).

## Model files

Model binaries **ARE committed to this repository** (git tracks the four files
below; the whole set measures 16,139,481 B) and are also distributed separately
from the SDK core. The earlier "NOT committed / too large" note was wrong: each
file is single-digit MB. To regenerate them, download from the
[PaddleOCR model zoo](https://github.com/PaddlePaddle/PaddleOCR/blob/main/doc/doc_ch/PP-OCRv4/PP-OCRv4_introduction.md)
and convert to ONNX, pinning the release archive you actually convert. See:
- [models/cls/README.md](models/cls/README.md) — cls model (~0.6 MB; measured 571,423 B)
- [models/det/README.md](models/det/README.md) — det model (~4.7 MB; measured 4,729,474 B)
- [models/rec/README.md](models/rec/README.md) — rec model (~10.8 MB; measured 10,812,334 B) + dictionary (~26 KB; measured 26,250 B)

The det + rec + cls set measures 16,113,231 B (~15.4 MB); including the
dictionary it is 16,139,481 B. It is distributed separately from the SDK core
rather than built into the initial installation package. SHA-256 pins for all
four files are recorded in [`models/models.manifest`](models/models.manifest)
and verified by `python3 test/scripts/test_native_model_plugins.py`.

## Native model plugin registry

`wrappers/dart/lib/src/model_profile.dart` defines the plugin seam: a descriptor
carries a stable id, `pp_ocr_major`, per-stage asset names plus SHA-256 pins,
preprocessing constants, a decoder and explicit capability flags; the registry
resolves exactly one plugin for the whole build. Selection is fixed by the
`KYLIN_NATIVE_MODEL_PLUGIN` Dart environment constant (`--dart-define`), default
`ppocr-v6-small`. There is no runtime engine switching and no C ABI change:
`kylin_*_create` still takes caller-supplied paths and `kylin_ocr_recognize` is
unchanged.

- ~~`ppocr-v4`~~ — retired 2026-12-02 (TODO-037): weights excluded from every SDK package and dropped from the facade catalog; the in-repo assets remain only for the legacy dart sample E2E goldens
  verified against the C++ sources; available on desktop and mobile.
- `ppocr-v6-small` — first enabled desktop tier. Official PaddlePaddle ONNX
  assets, Apache-2.0 source, SHA-256 pins and constants derived from the
  official `inference.yml` live under [`models/v6/small/`](models/v6/small/).
  The descriptor's constants are *declared* from that official config; the
  native core still applies its shared v4 det post-processing values, which
  were validated against this tier by E2E but are not yet caller-configurable
  per plugin. Orientation is explicitly absent, never inherited from the v2
  cls model. Mobile keeps v4; there is no runtime switching.
- `ppocr-v6-{tiny,medium}` — registered desktop-first tiers whose assets are not
  provisioned/pinned in this release, so each resolves to `SKIP-with-reason`.
- `example-non-ppocr` — registration example with no capabilities and no engine.

A new native model joins by registering a descriptor, pinning its assets in
`models/models.manifest` and passing the same conformance gate; consumers and
the C ABI stay untouched.

## Engine parameters

### cls (direction classification)

| Parameter | Value |
|-----------|-------|
| Model | ch_ppocr_mobile_v2.0_cls.onnx（retired 2026-12-02: the ppocr-v6 pipeline uses no cls model; weights stay in-repo for the legacy sample E2E only） |
| Input shape | [1, 3, 48, 192] |
| Output shape | [1, 2] |
| Normalization mean | [0.5, 0.5, 0.5] |
| Normalization std | [0.5, 0.5, 0.5] |
| Output mapping | 0 = 0° (upright), 1 = 180° (upside-down) |
| Model size | ~0.6 MB (measured 571,423 B) |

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
| Model size | ~4.7 MB (measured 4,729,474 B) |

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
| Model size | ~10.8 MB (measured 10,812,334 B) |

## Integration with native cores

| Platform | File | Integration |
|----------|------|-------------|
| Android | `core/native/android/.../KylinOcrCore.kt` | JNI → `kylin_cls_classify` + `kylin_ocr_recognize` (combined det+rec) |
| iOS | `core/native/ios/KylinOcrCore.swift` | C interop → `kylin_cls_classify` (rotation before Vision) |
| macOS | `core/native/macos/KylinOcrCore.swift` | C interop → `kylin_cls_classify` (rotation before Vision) |
| Windows | `core/native/windows/KylinOcrCore.cs` | P/Invoke → `kylin_cls_classify` (rotation before WinRT) |
| HarmonyOS NEXT | `core/native/ohos/.../KylinOcrCore.ets` | NAPI → `kylin_cls_classify` (rotation before Core Vision) |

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

## SDK architecture compliance (kylin-sdk-architecture refactor, 2026-09)

These changes align the C ABI with `kylin-sdk-architecture.md`:

- **C ABI string contract (§2.2).** `KylinOcrResult` gained `int text_len`
  (authoritative UTF-8 byte length). Consumers MUST read exactly `text_len`
  bytes and MUST NOT rely on NUL termination. This is a **breaking** change
  (struct layout shifted) → product version bumped to **v1.0.0**. The fixed
  1024-byte `text` field caps single-line block length at 1023 bytes (documented
  limit, not silent data loss of box/confidence).
- **Error detail (§2.2).** Every module now exposes `kylin_*_last_error_message()`
  (thread-local) so wrappers can surface detailed error text beyond the `int`
  return code.
- **ABI contract frozen (§2.2, TODO-003).** `core/local/common/include/kylin_abi.h`
  single-sources `KYLIN_ABI_VERSION_MAJOR` (1) and the full contract: versioning
  (a signature change is a breaking change and bumps the major), threading
  (independent handles are concurrent; same-handle operate calls are serialized),
  NULL-handle semantics (an operate call with a NULL handle returns `-1` plus a
  message; `destroy(NULL)` is a no-op), and the string rules (paths
  NUL-terminated UTF-8; text outputs UTF-8 with an authoritative length). Every
  module also exports `kylin_*_abi_version()` (wrong-version core detection at
  load time) and `kylin_*_reset_last_error()` (bracket a call, test whether it
  failed). Exercised by `test/scripts/test_abi_contract.py` and the E2E
  pipeline case C19.
- **All compute in core.** `kylin_image_rotate180()` was added so wrappers
  delegate 180° rotation to the native core instead of reimplementing it. The
  Dart wrapper's `_rotate180` was removed in favor of this call.
- **Platform publish scope (§3 / P0-3 follow-up).** The iOS / Android / OHOS
  native **cores** ARE now published centrally (cross-compiled from this shared
  source by `scripts/build.py` via the agent's NDK / Xcode / OHOS SDK); the
  corresponding `core/native/{ios,android,ohos}` wrappers (SPM / Gradle / ohpm)
  remain **per-consumer** and consume these published core slices. Cross-build
  toolchains resolve per ABI (`cpp_mobile_toolchain` in `scripts/build.py`);
  `darwin/linux/windows/android/ios/ohos` cores are all published centrally. The
  published core slice is `<product>-<version>-<platform>.tar.gz` (e.g.
  `kylinocr-<ver>-android-arm64.tar.gz`), containing `lib/` (the shared core) +
  `include/` (the C ABI headers) the wrappers link against.
