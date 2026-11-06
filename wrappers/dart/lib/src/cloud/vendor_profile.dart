/// Vendor adapter layer for the cloud OCR channel (case #1).
///
/// The SDK has exactly one unified API: [OcrProvider.recognize] returning
/// `List<OcrTextBlock>`. This layer absorbs each vendor's own REST contract
/// (endpoint, auth scheme, request body, response shape) behind that API.
///
/// `POST {endpoint}/recognize` belongs to a future self-hosted service and is
/// deliberately **not** implemented here. No vendor adapter may call it.
library;

import '../ocr_text_block.dart';

/// How a vendor expects the API key in the request header.
enum VendorAuthScheme {
  /// `Authorization: Bearer <key>`.
  bearer,

  /// `Authorization: <key>` with no scheme prefix.
  rawKey,
}

/// Honest capability declaration. Consumers and the conformance harness must
/// branch on these flags instead of trusting absent fields.
class VendorCapabilities {
  const VendorCapabilities({
    required this.hasBbox,
    required this.hasConfidence,
    required this.supportsPdf,
    required this.maxImageBytes,
    this.maxPdfBytes,
    this.maxPages,
    this.requiresPublicUrl = false,
  });

  final bool hasBbox;
  final bool hasConfidence;
  final bool supportsPdf;
  final int maxImageBytes;
  final int? maxPdfBytes;
  final int? maxPages;

  /// True when the vendor can only fetch a public URL (not inline bytes).
  final bool requiresPublicUrl;
}

/// Input handed to a vendor adapter.
class CloudInput {
  const CloudInput({
    required this.sourcePath,
    required this.bytes,
    required this.mimeType,
    this.pageCount,
  });

  /// Original file path (or public URL for URL-only vendors).
  final String sourcePath;

  /// Raw bytes; empty when the vendor fetches a public URL.
  final List<int> bytes;

  final String mimeType;

  /// Page count for PDF inputs; `null` when unknown.
  final int? pageCount;

  bool get isPdf => mimeType == 'application/pdf';

  bool get isUrl =>
      sourcePath.startsWith('http://') || sourcePath.startsWith('https://');
}

/// Fully-built HTTP request. Keeping it a value object lets contract tests
/// assert the exact vendor request without any network traffic.
class VendorHttpRequest {
  const VendorHttpRequest({
    required this.uri,
    required this.headers,
    required this.jsonBody,
  });

  final Uri uri;
  final Map<String, String> headers;
  final String jsonBody;
}

/// One adapter per vendor REST contract.
abstract interface class VendorProfile {
  String get id;

  String get vendorModelId;

  /// Base endpoint without a trailing slash, e.g. `https://api.deepseek.com`.
  String get endpoint;

  VendorAuthScheme get authScheme;

  /// Environment variable read at runtime; never passed via argv or logs.
  String get credentialEnvVar;

  VendorCapabilities get capabilities;

  Map<String, String> authHeaders(String apiKey);

  /// Enforces the vendor's documented limits before any network call.
  void validateInput(CloudInput input);

  VendorHttpRequest buildRequest(CloudInput input);

  /// Maps the vendor response into unified blocks. Vendors that provide no
  /// bbox/confidence must return sentinel values (`[0,0,0,0]`, `0.0`) while
  /// declaring the corresponding capability flag `false`.
  List<OcrTextBlock> parseResponse(Map<String, dynamic> body);
}

/// Local audit entry written before an image leaves the device.
class CloudAuditEntry {
  const CloudAuditEntry({
    required this.providerId,
    required this.timestamp,
    required this.sourcePath,
  });

  final String providerId;
  final DateTime timestamp;
  final String sourcePath;

  Map<String, dynamic> toJson() => <String, dynamic>{
        'provider': providerId,
        'timestamp': timestamp.toUtc().toIso8601String(),
        'source_path': sourcePath,
      };
}

typedef CloudAuditSink = void Function(CloudAuditEntry entry);

/// Refuses to send anything outside an explicit synthetic-fixture allow-list.
/// Medical records under `test/core/testfiles/` must never reach a vendor.
class SyntheticFixtureGuard {
  SyntheticFixtureGuard({required this.allowedPaths});

  final Set<String> allowedPaths;

  void check(String sourcePath) {
    final normalized = sourcePath.replaceAll(r'\', '/');
    final allowed = allowedPaths.any(
      (path) => normalized == path.replaceAll(r'\', '/'),
    );
    if (!allowed) {
      throw StateError(
        'Cloud upload blocked: "$sourcePath" is not an allow-listed synthetic '
        'fixture. Real/medical fixtures must never be sent to a vendor.',
      );
    }
  }
}

const int _sentinelCoordinate = 0;
const double _sentinelConfidence = 0.0;

/// Splits free-form vendor text into blocks.
///
/// The unified [OcrTextBlock] requires bbox/confidence, but these vendors do
/// not supply them. The values below are explicit sentinels; callers must
/// consult [VendorCapabilities.hasBbox] / [VendorCapabilities.hasConfidence]
/// and must not present them as measured values.
List<OcrTextBlock> textToOcrBlocks(String text) {
  return text
      .split('\n')
      .map((line) => line.trim())
      .where((line) => line.isNotEmpty)
      .map(
        (line) => OcrTextBlock(
          text: line,
          bbox: const <int>[
            _sentinelCoordinate,
            _sentinelCoordinate,
            _sentinelCoordinate,
            _sentinelCoordinate,
          ],
          confidence: _sentinelConfidence,
        ),
      )
      .toList(growable: false);
}

/// MIME from a path extension; content sniffing is the vendor's job.
String mimeTypeForPath(String path) {
  final lower = path.toLowerCase();
  if (lower.endsWith('.pdf')) return 'application/pdf';
  if (lower.endsWith('.png')) return 'image/png';
  if (lower.endsWith('.gif')) return 'image/gif';
  if (lower.endsWith('.webp')) return 'image/webp';
  return 'image/jpeg';
}
