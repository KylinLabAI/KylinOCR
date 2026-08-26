# examples/dart_with_wrapper

Flutter example using the **high-level `package:kylin_ocr` facade** from
`wrappers/dart`:

```dart
import 'package:kylin_ocr/kylin_ocr.dart';

final engine = OcrEngine();
final blocks = await engine.recognize('/path/to/image.png');
for (final b in blocks) {
  print('${b.text} (conf=${b.confidence})');
}
```

`OcrEngine` selects a provider from `OcrConfig` (system OCR, local AI core, or
cloud) and auto-falls-back on failure. You do not touch the C ABI here — the
wrapper delegates to `core/` internally.

> Stub: this directory is intentionally kept minimal. See
> [wrappers/dart](../../wrappers/dart) for the package source and
> `examples/dart_with_core` for the low-level FFI path.