import 'ocr_config.dart';
import 'ocr_provider.dart';
import 'ocr_text_block.dart';
import 'providers/system_ocr_provider.dart';
import 'providers/local_ai_ocr_provider.dart';
import 'providers/cloud_ocr_provider.dart';

/// OCR Engine — the public facade. A black box.
///
/// This is the **Dart/Flutter adapter** for the Kylin OCR Engine SDK.
/// It is intentionally thin: it only orchestrates provider selection and
/// fallback — no OCR computation runs in Dart. Heavy lifting lives in the
/// native layer:
/// - System OCR → OS API via Platform Channel (Swift/Kotlin/ArkTS)
/// - Local AI → C/C++ core via `dart:ffi` (future)
/// - Cloud OCR → HTTP (network I/O only, no CPU concern)
///
/// Sibling SDKs in other languages (Java/Kotlin, Swift, C++, JS) expose
/// the same black-box API for non-Flutter apps.
///
/// Callers interact only with this class:
/// ```dart
/// final engine = OcrEngine();           // uses default config
/// final blocks = await engine.recognize(imagePath);
/// ```
///
/// Internally, the engine selects a provider based on [OcrConfig]:
/// - [SystemOcrProvider] — OS built-in (default, privacy-first)
/// - [LocalAiOcrProvider] — local AI model (future, C/C++ via FFI)
/// - [CloudOcrProvider] — cloud OCR service (opt-in, HTTP)
///
/// If the preferred provider fails or is unavailable, the engine walks the
/// [OcrConfig.fallback] chain. All provider exceptions are caught internally —
/// the caller only sees the final list of [OcrTextBlock] (or an empty list
/// if every provider failed).
class OcrEngine {
  OcrConfig _config;
  final Map<OcrEngineType, OcrProvider> _providers;

  /// Creates an OCR engine with the given [config].
  ///
  /// By default, all three providers are registered. The app can inject
  /// custom providers (e.g. a mock for testing) via [providers].
  factory OcrEngine({
    OcrConfig config = const OcrConfig.privacyFirst(),
    Map<OcrEngineType, OcrProvider>? providers,
  }) {
    final p = providers ??
        {
          OcrEngineType.system: SystemOcrProvider(),
          OcrEngineType.localAi: LocalAiOcrProvider(),
          OcrEngineType.cloud: CloudOcrProvider(
            endpoint: config.cloudEndpoint,
            apiKey: config.cloudApiKey,
            vendorProfile: config.cloudVendorProfile,
            fixtureGuard: config.cloudFixtureGuard,
            auditSink: config.cloudAuditSink,
            pdfPageCount: config.cloudPdfPageCount,
          ),
        };
    return OcrEngine._(config, p);
  }

  OcrEngine._(this._config, this._providers);

  /// Current configuration. Read-only for callers; use [updateConfig] to change.
  OcrConfig get config => _config;

  /// Update the configuration at runtime (e.g. when the user changes
  /// their OCR engine preference in Settings).
  ///
  /// This only changes the preferred/fallback chain and minConfidence.
  /// To change the cloud endpoint, create a new [OcrEngine] with a new
  /// [OcrConfig.cloudEndpoint] (or inject a new [CloudOcrProvider]).
  void updateConfig(OcrConfig config) {
    _config = config;
  }

  /// Check which providers are available on this device.
  ///
  /// Useful for the Settings UI to show enabled/disabled states.
  Future<Map<OcrEngineType, bool>> availability() async {
    final result = <OcrEngineType, bool>{};
    for (final entry in _providers.entries) {
      try {
        result[entry.key] = await entry.value.isAvailable();
      } catch (_) {
        result[entry.key] = false;
      }
    }
    return result;
  }

  /// Recognize text from an image. **The black box entry point.**
  ///
  /// Returns a list of [OcrTextBlock] sorted by reading order. Blocks below
  /// [OcrConfig.minConfidence] are filtered out as noise. The `0.0` sentinel
  /// declared by providers without a confidence capability is kept: it means
  /// "unmeasured", not "very low confidence".
  ///
  /// If the preferred provider fails, the engine tries [OcrConfig.fallback]
  /// in order. If all providers fail, returns an empty list.
  Future<List<OcrTextBlock>> recognize(String imagePath) async {
    final chain = [_config.preferred, ..._config.fallback];
    List<OcrTextBlock> blocks = [];

    for (final type in chain) {
      final provider = _providers[type];
      if (provider == null) continue;

      try {
        blocks = await provider.recognize(imagePath);
        if (blocks.isNotEmpty) break;
      } catch (_) {
        // Provider failed — try next in fallback chain.
        continue;
      }
    }

    // Apply confidence filter (part of the black-box contract). Vendors that
    // cannot measure confidence emit the documented 0.0 sentinel; treat that
    // as "unknown" so a VLM channel is not silently filtered to nothing.
    if (blocks.isNotEmpty) {
      blocks = blocks
          .where(
            (b) =>
                b.confidence == 0.0 ||
                b.confidence >= _config.minConfidence,
          )
          .toList();
    }

    return blocks;
  }
}
