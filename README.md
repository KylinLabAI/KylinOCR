# KylinOCR

KylinOCR is a brand-agnostic, cross-platform OCR SDK. Its C++ core exposes a
stable **C ABI** (cls / det / rec / ocr) that runs identically on iOS, macOS,
Android, Windows and HarmonyOS NEXT via ONNX Runtime, and can be consumed
directly (prebuilt library / FFI) or through thin language wrappers. It is an
SDK, not an app: there is no App System Logger and no bundle id — consumers
integrate the binary/core artifact.

## Features

- **One C ABI, every platform** — the same `kylin_cls_* / kylin_det_* /
  kylin_rec_* / kylin_ocr_*` functions are called via C interop (iOS/macOS),
  JNI (Android), P/Invoke (Windows) and NAPI (HarmonyOS NEXT).
- **On-device PaddleOCR pipeline** — direction classification (cls) → text
  detection (det, DB) → text recognition (rec, SVTR-LCNet), plus the combined
  `kylin_ocr` det+rec pipeline.
- **Offline by default** — ONNX Runtime inference with no network dependency;
  models are ~15.4 MB total (measured: 16,113,231 bytes for det+rec+cls;
  16,139,481 bytes including the dictionary) and distributed separately.
- **Thin wrappers only** — Dart/Python/Java/Swift wrappers just register a channel
  and delegate to the core; no OCR logic is reimplemented. (The ObjC wrapper was
  removed in favor of Swift; see `wrappers/README.md`.) Of these, Dart and Python
  ship as prebuilt `-any` assets today; Java and Swift are consumed from source.
- **Centrally distributed** — `scripts/build.py` is the single build entry point:
  it stages the native core (lib + include) under `build/<platform>/<config>/`
  and collects the delivery-ready assets into `build/dist/`.

## Repository layout

```
KylinOCR/
├── core/            # standalone package (zero wrapper dependency; C ABI / prebuilt lib)
│   ├── native/      #   per-platform system OCR (ios/macos/android/ohos/windows)
│   ├── local/       #   cross-platform C/C++ shared core (cls/det/rec/ocr)
│   └── cloud/       #   optional cloud OCR C ABI (DeepSeek/GLM/Qwen)
├── wrappers/        # thin per-language packages, delegate to core/cpp
├── examples/        # integration demos (core_only_cpp, dart_with_core)
├── test/            # centralized tests (core + wrappers layered)
├── docs/            # architecture + API docs
└── scripts/         # build entry (build.py) / sync / build_docs
```

All build output lands in the single root `build/` (gitignored): the per-platform
working tree `build/<platform>/<config>/` and the delivery staging root
`build/dist/`.

## Which integration path should I use?

Choose how deeply you want to integrate. The core C ABI is always underneath;
wrappers are just convenience bindings over it.

| If you…                                            | Use                            | What you get                                          |
|----------------------------------------------------|--------------------------------|-------------------------------------------------------|
| Control the platform, want zero runtime deps      | `core/` C ABI / prebuilt lib    | Full cls/det/rec/ocr control, no wrapper, staged `build/<platform>/<config>/stage` |
| Use Dart/Flutter                                  | `wrappers/dart` (`package:kylin_ocr`) | Thin FFI binding (type conversion, handle lifecycle, error mapping only) |
| Use Python                                        | `wrappers/python` (import `kylin_ocr`) | Thin `ctypes` binding; resolves the core from the package or app-owned stage |
| Are interop-only from another language            | `wrappers/<lang>/`              | Thin channel + delegation layer, headers included     |
| Don't want on-device inference at all            | `core/cloud` C ABI (optional)   | Core-owned DeepSeek/GLM/Qwen adapters; wrappers only bind `kylin_cloud_*` |

Decision flow:

1. **Need on-device / offline OCR, and can call a C ABI?** → `core/`
   (see `examples/core_only_cpp`).
2. **In a Flutter app?** → `wrappers/dart` — a thin FFI binding over the native
   core (see `examples/dart_with_core` for the direct-FFI path).
3. **Everywhere else (Python/Java/Swift)?** → the matching `wrappers/<lang>/`.
4. **Prefer remote processing?** → opt into `libkylin_cloud` and call the
   `kylin_cloud_*` C ABI directly or through a thin wrapper binding.

## Documentation

Authored documentation lives in the product draft and is surfaced here through the
`docs/engineering` and `docs/production` directories (machine-specific junctions to
`kylin_app/draft/KylinOCR/docs/`). The single entry point is
[docs/references.md](docs/references.md).

- [docs/references.md](docs/references.md) — pointer to all docs (mandatory).
- [docs/engineering/](docs/engineering/) (junction) — architecture, API, PRD,
  module design, binary distribution.
- [docs/production/](docs/production/) (junction) — product introduction,
  release channels, deployment.

## Building & packaging

```bash
# Build a target's native core and collect the delivery-ready assets.
# (Staged: build/<platform>/release/stage/{lib,include}; collected: build/dist/.)
python3 scripts/build.py build --platform darwin-x64 --lang cpp
python3 scripts/build.py package --platform darwin-x64
```

See `scripts/README.md` for the full subcommand/parameter contract and
`core/local/README.md` for the detailed build matrix (Desktop/CI, Android
Gradle, iOS/macOS CocoaPods/SPM, Windows MSBuild).

## Getting Started (for consumers)

Pick an integration path from [Which integration path should I use?](#which-integration-path-should-i-use) above:

- **C/C++ / zero-dependency**: use `core/` (prebuilt lib or FFI over the C ABI `kylin_cls_*` / `kylin_det_*` / `kylin_rec_*` / `kylin_ocr_*`).
- **Flutter / Dart**: depend on `wrappers/dart` (`package:kylin_ocr`).
- **Other languages**: use the matching `wrappers/<lang>/` (Python/Java/Swift) thin binding.

Models (~15.4 MB, measured) are distributed separately and run fully offline via ONNX Runtime.

## Development

```bash
# Materialize the KylinMask binary dependency declared in kylinartifacts.json
# (kyart install -> vendor/kylinmask; the lock file is committed).
python3 scripts/pull-kylinmask.py

# Build / test / package a target (build/<platform>/<config>/, collect into build/dist/)
python3 scripts/build.py build --platform darwin-x64 --lang cpp,dart,python
python3 scripts/build.py test --lang cpp,dart,python
python3 scripts/build.py package --platform darwin-x64

# Run the centralized test suite (core + wrappers)
# see test/ for the layered test layout
```

See `scripts/README.md` for the build-script contract and `core/local/README.md` for the full build matrix (Desktop/CI, Android Gradle, iOS/macOS CocoaPods/SPM, Windows MSBuild).

## Contributing

1. Fork and create a feature branch.
2. Keep the C ABI (`kylin_cls_*` / `kylin_det_*` / `kylin_rec_*` / `kylin_ocr_*`) stable — wrappers only delegate.
3. Run `python3 scripts/build.py build --platform <slug> --lang cpp,dart,python` and the
   relevant `test/` suite before opening a PR.
4. Open a PR describing the change and its platform impact.

## License

Licensed under the KylinLab.tech Commercial License — see [LICENSE](LICENSE).

KylinOCR is a multi-language engine/SDK library, so `dev` uses the `sdk` form: it
builds the engine (debug) and ends at the staged-artifact banner. No runnable
example is shipped in-repo, so `DEV_PLAN.launch` is `None` by declaration (legal
for the `sdk` form). `python3 scripts/build.py dev --dry-run` prints the plan and
executes nothing; a cheap daily check remains
`python3 scripts/build.py test --dry-run` (zero side effects).
