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

`OcrEngine` selects a provider from `OcrConfig` (system OCR, local AI core,
or cloud) and falls back automatically on failure. The caller never touches
the C ABI — the wrapper delegates to `core/` internally.

See `examples/` in the SDK repo for `dart_with_core` (direct FFI) and
`dart_with_wrapper` (this facade) runnable demos.
