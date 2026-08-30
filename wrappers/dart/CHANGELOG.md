## 0.0.2

- Distribute the ONNX models as a new Release asset `kylin_models-<ver>.tar.gz`
  (flattened det/rec/cls + ppocr_keys_v1.txt). `scripts/fetch_kylin_ocr.py`
  downloads + sha256-verifies it into `vendor/kylin_ocr/assets/models/`
  (optional / backward-compatible for older releases). The offline
  `LocalAiOcrProvider` now has models to load — `recognize` can return real
  blocks instead of always reporting "models missing".
- Declare `assets/models/` in pubspec; add `KylinOcrModels.ensure` to copy the
  bundled models to a writable dir (FFI needs real file paths) and return the
  `modelDir` to pass to `LocalAiOcrProvider`.
- Build arm64 native libs: `kylin_core-macos-arm64` and `kylin_core-linux-arm64`
  are now produced (Apple-Silicon macOS, Linux aarch64). Windows arm64 pending
  a GA GitHub-hosted arm runner.
- `.gitignore` now excludes Python caches (`__pycache__/`, `*.pyc`).

## 0.0.1

- Initial release of the `kylin_ocr` Dart/Flutter adapter.
- Thin wrapper over the KylinOCR native core (system OCR via Platform
  Channel; local AI and cloud providers pluggable).
- `LocalAiOcrProvider` binds `libkylin_ocr` via `dart:ffi`, with optional
  `libkylin_cls` direction handling (rotate 180° before recognize; skipped
  gracefully when the cls model is absent).
- Option B distribution: the package + native libs are published as GitHub
  Release assets and consumed via `scripts/fetch_kylin_ocr.py`
  (sha256-verified) — no pub registry required.
- Distributed via GitHub Release (see `docs/binary-distribution.md` for the
  binary consumption chain).

## 0.1.0

- Initial release of the `kylin_ocr` Dart/Flutter adapter.
- Thin wrapper over the KylinOCR native core (system OCR via Platform
  Channel; local AI and cloud providers pluggable).
- Distributed as a hosted pub package (see the SDK repo
  `docs/binary-distribution.md` for the binary consumption chain).
