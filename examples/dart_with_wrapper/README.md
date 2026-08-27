# examples/dart_with_wrapper

Integration demo for the **high-level facade**: `OcrEngine` from
`package:kylin_ocr`, the opposite of `examples/dart_with_core` which drives the
C ABI directly.

`OcrEngine` is a black box — the caller never touches the C ABI. The engine
picks a provider from `OcrConfig` (system OCR, local AI core, or cloud) and
falls back automatically when the preferred one fails:

```dart
import 'package:kylin_ocr/kylin_ocr.dart';

final engine = OcrEngine();
final blocks = await engine.recognize('/path/to/image.png');
for (final b in blocks) {
  print('${b.text} (conf=${b.confidence})');
}
```

## Why mocks

The real providers need a platform: `SystemOcrProvider` talks to the OS via a
MethodChannel, `CloudOcrProvider` needs a reachable endpoint, and
`LocalAiOcrProvider` is not yet implemented. To make the demo self-contained
and runnable on any machine, [lib/main.dart](lib/main.dart) injects
deterministic mock providers and demonstrates the facade's **selection ->
fallback -> confidence-filter** contract: the preferred system provider throws,
the local-AI fallback returns two blocks, and the block below `minConfidence`
(0.5) is dropped.

## Run

On a device / simulator (shows the app UI):

```bash
cd examples/dart_with_wrapper
flutter pub get
flutter run
```

Headless (CI-friendly, runs the same walkthrough):

```bash
cd examples/dart_with_wrapper
flutter test
```

## Consuming the published package

This demo depends on `kylin_ocr` via a `path:` source for local development.
A real app consumes the **binary** package from a hosted / private pub registry
instead (`kylin_ocr: ^0.1.0`) — see [docs/binary-distribution.md](../../docs/binary-distribution.md).

## API

The facade API (`OcrEngine`, `OcrConfig`, `OcrTextBlock`, providers) is
documented in [docs/api.md](../../docs/api.md).
