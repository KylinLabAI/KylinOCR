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
