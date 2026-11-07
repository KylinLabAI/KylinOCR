# kylin_ocr

Kylin OCR Engine — Dart/Flutter adapter (thin wrapper).

This package is the **Dart/Flutter language wrapper** for the [KylinOCR SDK](https://gitee.com/KylinLab/KylinOCR).
The engine itself is language-agnostic; this adapter is a thin channel
registration layer that delegates to the native core (VisionKit / ML Kit /
Core Vision) — no heavy OCR computation runs in Dart.

```dart
import 'package:kylin_ocr/kylin_ocr.dart';

final engine = OcrEngine();
final blocks = await engine.recognize('/path/to/image.png');
for (final b in blocks) {
  print('${b.text} (conf=${b.confidence})');
}
```

`OcrEngine` tries the `OcrConfig.preferred` channel first (system OCR, local
AI core, or cloud) and then the channels listed in `OcrConfig.fallback`, in
order. The default `OcrConfig()` is privacy-first — `preferred: system` with an
empty fallback list — so cloud or local-AI is used only when the caller
explicitly opts in. The caller never touches the C ABI — the wrapper delegates
to `core/` internally.

See `examples/` in the SDK repo for `dart_with_core` (direct FFI) and
`dart_with_wrapper` (this facade) runnable demos.
