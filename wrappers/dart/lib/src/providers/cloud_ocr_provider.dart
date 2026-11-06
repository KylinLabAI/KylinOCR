import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

import '../cloud/vendor_profile.dart';
import '../ocr_config.dart';
import '../ocr_provider.dart';
import '../ocr_text_block.dart';

/// Cloud OCR provider — dispatches to a selected [VendorProfile] (case #1).
///
/// **PRIVACY WARNING**: this provider uploads the original image to a third
/// party. Callers must opt in explicitly and must only send allow-listed
/// synthetic fixtures (see [SyntheticFixtureGuard] and [auditSink]).
///
/// `POST {endpoint}/recognize` belongs to a future self-hosted service and is
/// intentionally not implemented here. Each vendor gets its own REST contract
/// (DeepSeek `/chat/completions`, GLM-OCR `/api/paas/v4/layout_parsing`).
class CloudOcrProvider implements OcrProvider {
  final String? endpoint;
  final String? apiKey;
  final VendorProfile? vendorProfile;

  /// Written before every upload; the harness wires a local audit log.
  final CloudAuditSink? auditSink;

  /// When a [vendorProfile] is selected this guard is **required**, so nothing
  /// outside the synthetic allow-list can ever leave the device.
  final SyntheticFixtureGuard? fixtureGuard;

  /// Page count for PDF inputs. The facade does not parse PDFs, so the caller
  /// declares it; without it PDF input is refused before any upload.
  final int? pdfPageCount;

  /// Injectable for tests; the default is a real client.
  final http.Client? httpClient;

  /// Injectable environment lookup; defaults to the process environment.
  /// Used to resolve [VendorProfile.credentialEnvVar] at runtime.
  final String? Function(String name)? envReader;

  CloudOcrProvider({
    this.endpoint,
    this.apiKey,
    this.vendorProfile,
    this.auditSink,
    this.fixtureGuard,
    this.pdfPageCount,
    this.httpClient,
    this.envReader,
  });

  @override
  OcrEngineType get type => OcrEngineType.cloud;

  String get _endpointOverride {
    final value = endpoint?.trim() ?? '';
    return value.isEmpty ? '' : value.replaceAll(RegExp(r'/+$'), '');
  }

  String get _baseEndpoint =>
      _endpointOverride.isNotEmpty
          ? _endpointOverride
          : vendorProfile?.endpoint ?? '';

  /// Explicit key first, then the profile's env var at runtime. Never argv.
  String? get _resolvedApiKey {
    final provided = apiKey?.trim();
    if (provided != null && provided.isNotEmpty) return provided;
    final profile = vendorProfile;
    if (profile == null) return null;
    final value = (envReader ?? _processEnvironment)(profile.credentialEnvVar);
    final trimmed = value?.trim();
    return (trimmed == null || trimmed.isEmpty) ? null : trimmed;
  }

  static String? _processEnvironment(String name) =>
      Platform.environment[name];

  @override
  Future<bool> isAvailable() async {
    return _baseEndpoint.isNotEmpty &&
        vendorProfile != null &&
        _resolvedApiKey != null &&
        fixtureGuard != null &&
        auditSink != null;
  }

  @override
  Future<List<OcrTextBlock>> recognize(String imagePath) async {
    if (_baseEndpoint.isEmpty) {
      throw StateError('CloudOcrProvider: endpoint is not configured');
    }

    final profile = vendorProfile;
    if (profile == null) {
      throw StateError(
        'CloudOcrProvider: no VendorProfile selected; the self-hosted '
        '/recognize contract is not implemented',
      );
    }
    final key = _resolvedApiKey;
    if (key == null) {
      throw StateError(
        'CloudOcrProvider: no API key; pass one or set '
        '${profile.credentialEnvVar} in the process environment',
      );
    }
    final guard = fixtureGuard;
    if (guard == null) {
      throw StateError(
        'CloudOcrProvider: a SyntheticFixtureGuard is required; cloud images '
        'must come from an allow-listed synthetic fixture',
      );
    }
    final sink = auditSink;
    if (sink == null) {
      throw StateError(
        'CloudOcrProvider: an auditSink is required; every upload must be '
        'recorded locally before it leaves the device',
      );
    }

    final file = File(imagePath);
    if (!await file.exists()) {
      throw FileSystemException('Image not found', imagePath);
    }

    guard.check(imagePath);

    final mimeType = mimeTypeForPath(imagePath);
    final input = CloudInput(
      sourcePath: imagePath,
      bytes: await file.readAsBytes(),
      mimeType: mimeType,
      pageCount: mimeType == 'application/pdf' ? pdfPageCount : null,
    );
    profile.validateInput(input);

    sink(
      CloudAuditEntry(
        providerId: profile.id,
        timestamp: DateTime.now().toUtc(),
        sourcePath: imagePath,
      ),
    );

    final request = profile.buildRequest(input);
    final uri = _endpointOverride.isEmpty
        ? request.uri
        : Uri.parse('$_endpointOverride${request.uri.path}');
    final headers = <String, String>{
      ...profile.authHeaders(key),
      ...request.headers,
    };

    final client = httpClient ?? http.Client();
    final ownsClient = httpClient == null;
    http.Response response;
    try {
      response = await client
          .post(uri, headers: headers, body: request.jsonBody)
          .timeout(const Duration(seconds: 60));
    } finally {
      if (ownsClient) client.close();
    }

    if (response.statusCode != 200) {
      // Deliberately excludes the body: vendor output may contain the image's
      // text, and callers may log exception messages.
      throw Exception(
        'Cloud OCR failed: HTTP ${response.statusCode} '
        '(${response.bodyBytes.length} bytes received)',
      );
    }

    final decoded = jsonDecode(response.body);
    if (decoded is! Map<String, dynamic>) {
      throw const FormatException('Cloud OCR response is not a JSON object');
    }
    return profile.parseResponse(decoded);
  }
}
