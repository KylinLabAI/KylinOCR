import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

import '../ocr_config.dart';
import '../ocr_provider.dart';
import '../ocr_text_block.dart';

/// Cloud OCR provider — sends the image to a remote OCR service via HTTP.
///
/// **PRIVACY WARNING**: This provider uploads the original image to a cloud
/// server. Only use when the user explicitly opts in. Medical images should
/// typically NOT use this provider — use [SystemOcrProvider] or
/// [LocalAiOcrProvider] instead.
///
/// HTTP contract (configurable endpoint):
/// ```
/// POST {cloudEndpoint}/recognize
/// Headers: Authorization: Bearer {cloudApiKey}
/// Body (multipart): image file
/// Response JSON: { "blocks": [{ "text", "bbox": [x1,y1,x2,y2], "confidence" }] }
/// ```
class CloudOcrProvider implements OcrProvider {
  final String? endpoint;
  final String? apiKey;

  CloudOcrProvider({this.endpoint, this.apiKey});

  @override
  OcrEngineType get type => OcrEngineType.cloud;

  @override
  Future<bool> isAvailable() async {
    if (endpoint == null || endpoint!.isEmpty) return false;
    try {
      final response = await http
          .get(Uri.parse('$endpoint/health'))
          .timeout(const Duration(seconds: 3));
      return response.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  @override
  Future<List<OcrTextBlock>> recognize(String imagePath) async {
    if (endpoint == null || endpoint!.isEmpty) {
      throw StateError('CloudOcrProvider: endpoint is not configured');
    }

    final file = File(imagePath);
    if (!await file.exists()) {
      throw FileSystemException('Image not found', imagePath);
    }

    final request = http.MultipartRequest(
      'POST',
      Uri.parse('$endpoint/recognize'),
    );

    if (apiKey != null && apiKey!.isNotEmpty) {
      request.headers['Authorization'] = 'Bearer $apiKey';
    }

    request.files.add(await http.MultipartFile.fromPath('image', imagePath));

    final streamedResponse = await request.send().timeout(
      const Duration(seconds: 30),
    );
    final response = await http.Response.fromStream(streamedResponse);

    if (response.statusCode != 200) {
      throw Exception(
        'Cloud OCR failed: ${response.statusCode} ${response.body}',
      );
    }

    final json = jsonDecode(response.body) as Map<String, dynamic>;
    final blocks = json['blocks'] as List? ?? [];
    return blocks
        .map((b) => OcrTextBlock.fromJson(Map<String, dynamic>.from(b as Map)))
        .toList();
  }
}
