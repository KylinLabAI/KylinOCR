import 'package:flutter/services.dart';

import '../ocr_config.dart';
import '../ocr_provider.dart';
import '../ocr_text_block.dart';

/// System OCR provider — uses the OS built-in OCR engine via MethodChannel.
///
/// Native side (registered by the host app) implements channel `ocr/system`:
/// ```
/// MethodChannel('ocr/system').invokeMethod('recognize', {'path': imagePath})
///   → List<{text: String, bbox: [Int], confidence: Double}>
/// ```
///
/// Platform implementations:
/// - iOS: VisionKit `VNRecognizeTextRequest` (zh-Hans/zh-Hant/en-US, .accurate)
/// - Android: ML Kit `ChineseTextRecognizerOptions`
/// - HarmonyOS: Core Vision (textRecognitionBase) — currently stub
///
/// Original images NEVER leave the device. This is the default and most
/// privacy-preserving provider.
class SystemOcrProvider implements OcrProvider {
  static const MethodChannel _channel = MethodChannel('ocr/system');

  @override
  OcrEngineType get type => OcrEngineType.system;

  @override
  Future<bool> isAvailable() async {
    try {
      // Ping the channel with a lightweight method. If the host has not
      // registered `ocr/system`, this throws MissingPluginException.
      await _channel.invokeMethod<bool>('isAvailable');
      return true;
    } on MissingPluginException {
      return false;
    } catch (_) {
      return false;
    }
  }

  @override
  Future<List<OcrTextBlock>> recognize(String imagePath) async {
    final result = await _channel.invokeMethod<List>('recognize', {
      'path': imagePath,
    });
    if (result == null) return [];
    return result
        .map((j) => OcrTextBlock.fromJson(Map<String, dynamic>.from(j as Map)))
        .toList();
  }
}
