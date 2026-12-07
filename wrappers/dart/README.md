# kylin_ocr

Kylin OCR Engine — Dart/Flutter adapter (thin FFI binding).

This package is the **Dart/Flutter language wrapper** for the
[KylinOCR SDK](https://gitee.com/KylinLab/KylinOCR). It is deliberately thin:
it converts Dart values to the C ABI, owns the native handle lifecycle and maps
errors. It contains **no** engine selection, fallback chain, system/cloud
provider, model profile, prompt building, vendor response parsing or model
download — those belong to your application (or to the language-agnostic core).

```dart
import 'dart:ffi';
import 'dart:typed_data';

import 'package:ffi/ffi.dart';
import 'package:kylin_ocr/kylin_ocr.dart';

void runOcr(Uint8List rgb, int width, int height) {
  const detModel = '/path/to/models/det.onnx';
  const recModel = '/path/to/models/rec.onnx';
  const dictPath = '/path/to/models/ppocr_keys_v1.txt';
  final bindings = KylinOcrBindings(
    libDir: '/path/to/kylinocr/lib/darwin-arm64', // lib/<os>-<arch>
  );
  final engine = bindings.createOcr(detModel, recModel, dictPath);
  if (engine == null) throw StateError(bindings.lastError());

  const maxResults = 256;
  final out = calloc<Uint8>(KylinOcrResult.structBytes * maxResults);
  final count = calloc<Int32>();
  try {
    final rc = bindings.recognize(
        engine, rgb, width, height, out.cast<Void>(), maxResults, count);
    if (rc != 0) throw StateError(bindings.lastError());
    for (var i = 0; i < count.value; i++) {
      final block =
          KylinOcrResult.fromPointer(out + i * KylinOcrResult.structBytes);
      print('${block.text} (conf=${block.confidence})');
    }
  } finally {
    calloc.free(out);
    calloc.free(count);
    bindings.destroyOcr(engine);
  }
}
```

Getting the native pieces:

1. **Core** — fetch `kylinocr-<version>-<os>-<arch>.tar.gz` for your target; it
   extracts to `include/` + `lib/<os>-<arch>/`. Point `libDir` at that app-owned
   directory; leaving it null resolves only the package/stage candidates, never
   `PATH` or `DYLD_LIBRARY_PATH`.
2. **Models** — fetch `kylinocr-<version>-data-any.tar.gz`; its `models/`
   directory is the single owner of the ONNX weights.

A missing core library is a hard error — it is never a cue to implement OCR in
Dart. See `examples/dart_with_core` in the SDK repo for a runnable direct-FFI
demo, and `samples/` for the E2E sample apps.

## Optional cloud C ABI

`KylinCloudBindings` is a thin binding over `libkylin_cloud`. It marshals a
non-secret profile JSON, image bytes, MIME/source path and caller-allocated
output structs. The vendor profile, HTTPS request, response parsing, documented
limits, synthetic allow-list, audit and trace all live in `core/cloud`; this
package contains no cloud business logic and performs no automatic fallback.
A cloud call requires an explicitly staged `libkylin_cloud` with a TLS backend.
