import 'cloud/vendor_profile.dart';

/// OCR engine type — identifies which strategy the engine uses internally.
///
/// The caller should NOT need to know which type is active — [OcrEngine] is
/// a black box. This enum exists only for configuration and diagnostics.
enum OcrEngineType {
  /// OS built-in OCR (iOS VisionKit / Android ML Kit / HarmonyOS Core Vision).
  /// Zero added app size, system-optimized, works fully offline.
  system,

  /// Local AI model OCR (e.g. PP-OCR via Paddle Lite / ONNX Runtime).
  /// Bundled model, works offline, higher accuracy than system OCR for
  /// complex medical documents. Increases app size by ~5-15 MB.
  localAi,

  /// Cloud OCR service (HTTP API). Highest accuracy but sends the image
  /// to a remote server — privacy-sensitive. Only used when the user
  /// explicitly opts in and configures an endpoint.
  cloud,
}

/// OCR configuration — user preference for engine selection.
///
/// The app persists this (e.g. via SharedPreferences) and passes it to
/// [OcrEngine]. The engine package itself has no storage dependency.
class OcrConfig {
  /// Preferred engine. If it fails or is unavailable, [fallback] is tried
  /// in order.
  final OcrEngineType preferred;

  /// Fallback chain — tried in order if [preferred] fails or is unavailable.
  final List<OcrEngineType> fallback;

  /// Cloud OCR endpoint (only used when [preferred] or [fallback] includes
  /// [OcrEngineType.cloud]). Example: `https://ocr.example.com/api/v1`.
  final String? cloudEndpoint;

  /// Cloud OCR API key (sent as `Authorization: Bearer <key>`).
  final String? cloudApiKey;

  /// Vendor adapter used by the cloud channel (case #1). Without it the
  /// cloud provider refuses to run; the self-hosted `/recognize` contract is
  /// deferred. The adapter reads no credential itself — [cloudApiKey] is
  /// passed to it, and the key should come from the process environment.
  final VendorProfile? cloudVendorProfile;

  /// Synthetic-fixture allow-list enforced by the cloud channel. Required
  /// whenever [cloudVendorProfile] is set.
  final SyntheticFixtureGuard? cloudFixtureGuard;

  /// Local audit sink written before every upload. Required whenever
  /// [cloudVendorProfile] is set.
  final CloudAuditSink? cloudAuditSink;

  /// Caller-declared page count for PDF input (the engine does not parse
  /// PDFs). Applies only when the selected vendor profile supports PDF.
  final int? cloudPdfPageCount;

  /// Hard minimum per-block confidence. Blocks below this are dropped as
  /// obvious noise. Default 0.2 — keeps garbled-but-useful 0.3-0.5 blocks
  /// common in real medical records.
  final double minConfidence;

  /// Default config: system OCR first, no cloud/local-AI fallback
  /// (privacy-first, matching [OcrConfig.privacyFirst]). The app can override
  /// to add a fallback chain when the user opts in.
  const OcrConfig({
    this.preferred = OcrEngineType.system,
    this.fallback = const [],
    this.cloudEndpoint,
    this.cloudApiKey,
    this.cloudVendorProfile,
    this.cloudFixtureGuard,
    this.cloudAuditSink,
    this.cloudPdfPageCount,
    this.minConfidence = 0.2,
  });

  /// Explicit privacy-first config: system OCR only, no fallback.
  /// The app can override to add fallback when the user opts in.
  const OcrConfig.privacyFirst()
      : preferred = OcrEngineType.system,
        fallback = const [],
        cloudEndpoint = null,
        cloudApiKey = null,
        cloudVendorProfile = null,
        cloudFixtureGuard = null,
        cloudAuditSink = null,
        cloudPdfPageCount = null,
        minConfidence = 0.2;

  OcrConfig copyWith({
    OcrEngineType? preferred,
    List<OcrEngineType>? fallback,
    String? cloudEndpoint,
    String? cloudApiKey,
    VendorProfile? cloudVendorProfile,
    SyntheticFixtureGuard? cloudFixtureGuard,
    CloudAuditSink? cloudAuditSink,
    int? cloudPdfPageCount,
    double? minConfidence,
  }) {
    return OcrConfig(
      preferred: preferred ?? this.preferred,
      fallback: fallback ?? this.fallback,
      cloudEndpoint: cloudEndpoint ?? this.cloudEndpoint,
      cloudApiKey: cloudApiKey ?? this.cloudApiKey,
      cloudVendorProfile: cloudVendorProfile ?? this.cloudVendorProfile,
      cloudFixtureGuard: cloudFixtureGuard ?? this.cloudFixtureGuard,
      cloudAuditSink: cloudAuditSink ?? this.cloudAuditSink,
      cloudPdfPageCount: cloudPdfPageCount ?? this.cloudPdfPageCount,
      minConfidence: minConfidence ?? this.minConfidence,
    );
  }
}
