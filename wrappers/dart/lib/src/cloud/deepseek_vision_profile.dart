import 'dart:convert';
import 'dart:typed_data';

import 'package:image/image.dart' as img;

import '../ocr_text_block.dart';
import 'vendor_profile.dart';

/// DeepSeek vision adapter (`POST /chat/completions`, model `deepseek-flash`).
///
/// Verified against <https://api-docs.deepseek.com/zh-cn/guides/vision>
/// (re-fetched 2026-11-06): OpenAI-compatible chat completions, Bearer auth,
/// inline base64 `image_url`, free-form text response — no bbox/confidence.
class DeepSeekVisionProfile implements VendorProfile {
  const DeepSeekVisionProfile();

  static const int _maxImageBytes = 32 * 1024 * 1024;
  static const int _maxBodyBytes = 48 * 1024 * 1024;
  static const int _maxSidePixels = 8192;

  @override
  String get id => 'deepseek-vision';

  @override
  String get vendorModelId => 'deepseek-flash';

  @override
  String get endpoint => 'https://api.deepseek.com';

  @override
  VendorAuthScheme get authScheme => VendorAuthScheme.bearer;

  @override
  String get credentialEnvVar => 'DEEPSEEK_API_KEY';

  @override
  VendorCapabilities get capabilities => const VendorCapabilities(
        hasBbox: false,
        hasConfidence: false,
        supportsPdf: false,
        maxImageBytes: _maxImageBytes,
      );

  @override
  Map<String, String> authHeaders(String apiKey) => <String, String>{
        'Authorization': 'Bearer $apiKey',
        'Content-Type': 'application/json',
      };

  @override
  void validateInput(CloudInput input) {
    if (input.isPdf) {
      throw StateError('DeepSeek vision does not accept PDF input');
    }
    if (input.bytes.isEmpty) {
      throw StateError('DeepSeek vision requires inline image bytes');
    }
    if (input.bytes.length > _maxImageBytes) {
      throw StateError(
        'DeepSeek image is ${input.bytes.length} bytes; the limit is '
        '$_maxImageBytes bytes (32 MiB)',
      );
    }

    final decoded = img.decodeImage(Uint8List.fromList(input.bytes));
    if (decoded == null) {
      throw StateError('DeepSeek input is not a decodable image');
    }
    if (decoded.width > _maxSidePixels || decoded.height > _maxSidePixels) {
      throw StateError(
        'DeepSeek image is ${decoded.width}x${decoded.height}px; the limit is '
        '$_maxSidePixels px per side',
      );
    }

    final bodyBytes = utf8.encode(buildRequest(input).jsonBody).length;
    if (bodyBytes > _maxBodyBytes) {
      throw StateError(
        'DeepSeek request body is $bodyBytes bytes; the limit is '
        '$_maxBodyBytes bytes (48 MiB)',
      );
    }
  }

  @override
  VendorHttpRequest buildRequest(CloudInput input) {
    final dataUrl =
        'data:${input.mimeType};base64,${base64Encode(input.bytes)}';
    final body = <String, dynamic>{
      'model': vendorModelId,
      'messages': <Map<String, dynamic>>[
        <String, dynamic>{
          'role': 'user',
          'content': <Map<String, dynamic>>[
            <String, dynamic>{
              'type': 'text',
              'text': 'Extract all visible text from this image. '
                  'Return only the text.',
            },
            <String, dynamic>{
              'type': 'image_url',
              'image_url': <String, dynamic>{'url': dataUrl},
            },
          ],
        },
      ],
    };

    return VendorHttpRequest(
      uri: Uri.parse('$endpoint/chat/completions'),
      headers: <String, String>{'Content-Type': 'application/json'},
      jsonBody: jsonEncode(body),
    );
  }

  @override
  List<OcrTextBlock> parseResponse(Map<String, dynamic> body) {
    final choices = body['choices'];
    if (choices is! List || choices.isEmpty) {
      throw const FormatException(
        'DeepSeek response has no choices[0].message.content',
      );
    }
    final message = (choices.first as Map)['message'];
    final content = message is Map ? message['content'] : null;
    if (content is! String || content.isEmpty) {
      throw const FormatException(
        'DeepSeek response has no choices[0].message.content',
      );
    }

    // The vendor may return a JSON array of {"text": ...} objects; otherwise
    // treat each non-empty line as one block.
    try {
      final decoded = jsonDecode(content);
      if (decoded is List) {
        final texts = <String>[];
        for (final item in decoded) {
          if (item is Map) {
            final text = item['text'] ?? item['content'];
            if (text is String && text.trim().isNotEmpty) texts.add(text.trim());
          } else if (item is String && item.trim().isNotEmpty) {
            texts.add(item.trim());
          }
        }
        if (texts.isNotEmpty) {
          return <OcrTextBlock>[
            for (final text in texts) ...textToOcrBlocks(text),
          ];
        }
      }
    } on FormatException {
      // Plain text is the documented default.
    }

    return textToOcrBlocks(content);
  }
}
