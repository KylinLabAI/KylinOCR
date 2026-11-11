## Unreleased

- **Breaking (TODO-013):** this package is now **thin FFI glue only** — type
  conversion, handle lifecycle and error mapping. Removed the `OcrEngine`
  facade, the `System` / `LocalAi` / `Cloud` provider chain and fallback, model
  profiles, prompt building, vendor response parsing, image decoding and model
  asset staging; those are application concerns. The package is no longer a
  Flutter plugin (no MethodChannel, no `android/` / `ios/` sources, no
  `assets:`), and a missing native core is a hard error. Consumers import
  `KylinOcrBindings` from `package:kylin_ocr/kylin_ocr.dart` and point its
  `libDir` at a staged per-platform core asset (`lib/<os>-<arch>/`), with ONNX
  models from `kylinocr-<version>-data-any.tar.gz`. The
  `examples/dart_with_wrapper` demo was removed; `examples/dart_with_core`
  remains the Dart demo.
- Release-process correction (qa-release-manager / app-ci-workflow-creator):
  **one** publish endpoint — `scripts/build.py publish` — for every channel. The
  legacy manual publisher `scripts/publish-kylinocr.py` is retired, and the store
  shape is migrated to the contract: product `kylinocr` with the composite
  **slot** `dart-any` (and `<os>-<arch>` for a native core) instead of the legacy
  separate products `kylinocr-dart` / `kylinocr-models`. Consumers pull with
  `kyart pull --product kylinocr --version <tag> --platform dart-any`.
- The user-facing binary release now lives on the external `KylinLabAI/KylinOCR-SDK`
  repo (mirrored to Gitee `KylinLab/KylinOCR-SDK`) — never on this source repo; the
  consumer tool `scripts/fetch_kylin_ocr.py` targets it.

## 0.1.0

- Release process alignment (qa-release-manager / app-ci-workflow-creator):
  `ci.yml` is the internal-test channel for `v*-rc*` tags — quality gate,
  version gate (tag base == pubspec version), release-shaped package build,
  and publication to **KylinArtifacts** (`kylinocr-dart`, non-official) for
  QA pulls via `kyart pull`. No GitHub prereleases on the source repo.
- `release.yml` (official `v*` tags only, `-rc` excluded via a single
  negative-pattern tag filter) now mirrors every release asset to
  KylinArtifacts by default (`publish-kylinartifacts` job: kylinocr libs ×
  platforms, kylinocr-models, kylinocr-dart).
- `cleanup.yml` prunes old internal test artifacts on KylinArtifacts
  (`clean.py --prune-daily`, keep newest per product, manifest kept in sync).
- `scripts/publish-kylinocr.py`: `--all-platforms` for CI publishing, pinned
  tooling via `--kylinartifacts-dir`, release type derived from the version
  shape (`-rcN` → non-official). *(Retired in Unreleased — superseded by
  `scripts/build.py publish`.)*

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
