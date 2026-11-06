/// Kylin OCR Engine — independent OCR SDK, Dart/Flutter adapter.
///
/// This package is the **Dart/Flutter language wrapper** for the Kylin
/// OCR Engine SDK. The engine itself is language-agnostic; sibling wrappers
/// (C++ / Java / Swift / JS) expose the same black-box API to non-Flutter
/// apps. Dart is only used here as a thin adapter — no heavy OCR computation
/// runs in Dart.
///
/// Architecture:
/// ```
///   User App (Flutter / Java / Swift / JS)
///        │
///        ▼
///   Language Wrapper (this package = Dart adapter)
///        │  (FFI / Platform Channel / HTTP)
///        ▼
///   OCR Engine Core (language-agnostic orchestration + provider chain)
///        │
///        ├─► System OCR   — wraps OS built-in (VisionKit / ML Kit / Core Vision)
///        ├─► Local AI     — C/C++ core (NCNN / ONNX Runtime, future)
///        └─► Cloud OCR    — HTTP to remote service (opt-in)
/// ```
///
/// Usage (Dart):
/// ```dart
/// import 'package:kylin_ocr/kylin_ocr.dart';
///
/// final engine = OcrEngine();
/// final blocks = await engine.recognize('/path/to/image.png');
/// for (final b in blocks) {
///   print('${b.text} (conf=${b.confidence})');
/// }
/// ```
///
/// The caller does not know — and does not need to know — which OCR
/// strategy is active. The engine selects a provider based on [OcrConfig]
/// and falls back automatically on failure.
///
/// For non-Flutter apps, use the sibling SDK:
/// - Android: `kylin_ocr_android` (Java/Kotlin SDK, may contain NDK core)
/// - iOS: `kylin_ocr_ios` (Swift `.framework`)
/// - Cross-language: `kylin_ocr_core` (C/C++ core for Local AI model)
library kylin_ocr;

export 'src/ocr_engine.dart';
export 'src/ocr_provider.dart';
export 'src/ocr_config.dart';
export 'src/ocr_text_block.dart';
export 'src/ocr_exceptions.dart';
export 'src/providers/system_ocr_provider.dart';
export 'src/providers/local_ai_ocr_provider.dart';
export 'src/providers/cloud_ocr_provider.dart';
export 'src/kylin_ocr_models.dart';
export 'src/model_profile.dart';
export 'src/cloud/vendor_profile.dart';
export 'src/cloud/deepseek_vision_profile.dart';
export 'src/cloud/glm_ocr_profile.dart';
