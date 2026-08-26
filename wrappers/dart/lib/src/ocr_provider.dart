import 'ocr_text_block.dart';
import 'ocr_config.dart';

/// Abstract OCR provider — the strategy interface.
///
/// Each concrete provider implements one OCR strategy:
/// - [SystemOcrProvider] — OS built-in via MethodChannel
/// - [LocalAiOcrProvider] — local AI model (Paddle Lite / ONNX)
/// - [CloudOcrProvider] — cloud OCR service via HTTP
///
/// The [OcrEngine] facade selects and invokes providers based on [OcrConfig].
/// Callers never interact with providers directly.
abstract class OcrProvider {
  /// Which engine type this provider implements.
  OcrEngineType get type;

  /// Whether this provider is available on the current device/platform.
  ///
  /// - System: true if the native `ocr/system` channel is registered
  /// - LocalAi: true if the bundled model is loaded
  /// - Cloud: true if a network connection is available and endpoint is set
  Future<bool> isAvailable();

  /// Recognize text from an image file.
  ///
  /// [imagePath] — absolute path to the image file on device.
  /// Returns a list of [OcrTextBlock] in reading order (top-to-bottom,
  /// right-to-left for vertical text).
  ///
  /// Throws on unrecoverable failure. The [OcrEngine] facade catches
  /// exceptions and tries the next fallback provider.
  Future<List<OcrTextBlock>> recognize(String imagePath);
}
