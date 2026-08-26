import '../ocr_config.dart';
import '../ocr_provider.dart';
import '../ocr_text_block.dart';

/// Local AI model OCR provider — runs a bundled OCR model on-device.
///
/// This provider delegates to a **C/C++ core** via `dart:ffi`. The core
/// wraps one of:
/// - PP-OCRv6 Slim via NCNN (Chinese-optimized, ~8 MB model)
/// - ONNX Runtime with a quantized OCR model
/// - Paddle Lite
///
/// The C/C++ core (`sancask_ocr_core`) is shared across all language SDKs
/// (Dart/Java/Swift/JS) — only the FFI binding differs per language.
///
/// When implemented, this provider will:
/// 1. `dart:ffi` load the `libsancask_ocr_core.so` / `.dylib` / `.dll`
/// 2. Call `sancask_ocr_recognize(imagePath, &outBlocks)` via FFI
/// 3. Marshal the C structs to [OcrTextBlock]s
///
/// Images stay on-device — this is a fully offline, privacy-preserving provider.
/// Performance is the key reason for C/C++ here (vs. system OCR which is
/// already native on each platform).
class LocalAiOcrProvider implements OcrProvider {
  /// Path to the bundled model file (set when the provider is initialized).
  final String? modelPath;

  LocalAiOcrProvider({this.modelPath});

  @override
  OcrEngineType get type => OcrEngineType.localAi;

  @override
  Future<bool> isAvailable() async {
    // Not yet implemented — no model is bundled.
    return false;
  }

  @override
  Future<List<OcrTextBlock>> recognize(String imagePath) async {
    throw UnimplementedError(
      'LocalAiOcrProvider is not yet implemented. '
      'PP-OCRv6 / ONNX integration is planned for a future release. '
      'Use SystemOcrProvider or CloudOcrProvider instead.',
    );
  }
}
