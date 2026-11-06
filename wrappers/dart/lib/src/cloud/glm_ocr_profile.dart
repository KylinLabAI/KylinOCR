import 'dart:convert';

import '../ocr_text_block.dart';
import 'vendor_profile.dart';

/// GLM-OCR adapter (`POST /api/paas/v4/layout_parsing`, model `glm-ocr`).
///
/// Verified against the linked API reference
/// <https://docs.bigmodel.cn/api-reference/模型-api/文档解析> (re-fetched
/// 2026-11-06):
/// - `file` accepts **both a URL and base64**, so private fixtures can be sent
///   inline (no public URL required).
/// - The API reference documents HTTP **Bearer** auth, while the model guide's
///   cURL snippet shows a raw key. Bearer is the default here; [authScheme] can
///   be set to [VendorAuthScheme.rawKey] for the guide's form.
/// - The response carries `md_results` and `layout_details` (with `bbox_2d`).
///   The coordinate space of `bbox_2d` is not documented, so it is **not**
///   converted into pixel coordinates and `hasBbox` stays `false`.
class GlmOcrProfile implements VendorProfile {
  const GlmOcrProfile({this.authScheme = VendorAuthScheme.bearer});

  static const int _maxImageBytes = 10 * 1024 * 1024;
  static const int _maxPdfBytes = 50 * 1024 * 1024;
  static const int _maxPages = 100;

  /// Bearer by default per the API reference; `rawKey` matches the guide's
  /// `Authorization: YOUR_API_KEY` form.
  @override
  final VendorAuthScheme authScheme;

  @override
  String get id => 'glm-ocr';

  @override
  String get vendorModelId => 'glm-ocr';

  @override
  String get endpoint => 'https://open.bigmodel.cn';

  @override
  String get credentialEnvVar => 'GLM_API_KEY';

  @override
  VendorCapabilities get capabilities => const VendorCapabilities(
        hasBbox: false,
        hasConfidence: false,
        supportsPdf: true,
        maxImageBytes: _maxImageBytes,
        maxPdfBytes: _maxPdfBytes,
        maxPages: _maxPages,
      );

  @override
  Map<String, String> authHeaders(String apiKey) => <String, String>{
        'Authorization': authScheme == VendorAuthScheme.bearer
            ? 'Bearer $apiKey'
            : apiKey,
        'Content-Type': 'application/json',
      };

  @override
  void validateInput(CloudInput input) {
    if (input.bytes.isEmpty && !input.isUrl) {
      throw StateError('GLM-OCR requires file bytes or a public URL');
    }

    if (input.isPdf) {
      final bytes = input.bytes.length;
      if (bytes > _maxPdfBytes) {
        throw StateError(
          'GLM-OCR PDF is $bytes bytes; the limit is $_maxPdfBytes bytes '
          '(50 MB)',
        );
      }
      final pages = input.pageCount;
      if (pages == null) {
        throw StateError(
          'GLM-OCR PDF page count is required to enforce the $_maxPages-page '
          'limit',
        );
      }
      if (pages > _maxPages) {
        throw StateError(
          'GLM-OCR PDF has $pages pages; the limit is $_maxPages pages',
        );
      }
      return;
    }

    if (input.mimeType != 'image/jpeg' && input.mimeType != 'image/png') {
      throw StateError(
        'GLM-OCR accepts PDF, JPG or PNG only; got ${input.mimeType}',
      );
    }
    if (input.bytes.length > _maxImageBytes) {
      throw StateError(
        'GLM-OCR image is ${input.bytes.length} bytes; the limit is '
        '$_maxImageBytes bytes (10 MB)',
      );
    }
  }

  @override
  VendorHttpRequest buildRequest(CloudInput input) {
    final fileValue = input.isUrl
        ? input.sourcePath
        : 'data:${input.mimeType};base64,${base64Encode(input.bytes)}';
    final body = <String, dynamic>{
      'model': vendorModelId,
      'file': fileValue,
    };

    return VendorHttpRequest(
      uri: Uri.parse('$endpoint/api/paas/v4/layout_parsing'),
      headers: <String, String>{'Content-Type': 'application/json'},
      jsonBody: jsonEncode(body),
    );
  }

  @override
  List<OcrTextBlock> parseResponse(Map<String, dynamic> body) {
    final layoutDetails = body['layout_details'];
    if (layoutDetails is List && layoutDetails.isNotEmpty) {
      final blocks = <OcrTextBlock>[];
      for (final page in layoutDetails) {
        if (page is! List) continue;
        for (final item in page) {
          if (item is! Map) continue;
          final content = item['content'];
          if (content is String && content.trim().isNotEmpty) {
            blocks.addAll(textToOcrBlocks(content.trim()));
          }
        }
      }
      if (blocks.isNotEmpty) return blocks;
    }

    final markdown = body['md_results'];
    if (markdown is String && markdown.trim().isNotEmpty) {
      return textToOcrBlocks(markdown);
    }

    throw const FormatException(
      'GLM-OCR response has neither layout_details content nor md_results',
    );
  }
}
