# examples/dart_with_core

Flutter example that calls the **core C ABI directly** — bypassing the
`OcrEngine` facade and driving `package:kylin_ocr` at the lowest level via FFI.

In this example the Dart code imports the core headers/bindings and talks to
`libkylin_cls` / `libkylin_ocr` directly (same create / operate / destroy
lifecycle as `examples/core_only_cpp`), loading the engines it needs itself.

> Stub: this directory is intentionally kept minimal. See
> [wrappers/dart](../../wrappers/dart) for the full `package:kylin_ocr` bindings
> and `examples/dart_with_wrapper` for the high-level facade. Build
> `dist/packages` with `scripts/package.sh` before use.