/// OCR text block — the universal output unit of all OCR providers.
///
/// Every provider (system / local-AI / cloud) must produce a list of these.
/// The [bbox] uses image pixel coordinates: [x1, y1, x2, y2] with origin
/// at the top-left corner.
class OcrTextBlock {
  final String text;
  final List<int> bbox;
  final double confidence;

  OcrTextBlock({
    required this.text,
    required this.bbox,
    required this.confidence,
  });

  Map<String, dynamic> toJson() => {
        'text': text,
        'bbox': bbox,
        'confidence': confidence,
      };

  factory OcrTextBlock.fromJson(Map<String, dynamic> json) => OcrTextBlock(
        text: json['text'] as String,
        bbox: (json['bbox'] as List).map((e) => (e as num).toInt()).toList(),
        confidence: (json['confidence'] as num).toDouble(),
      );

  @override
  String toString() => 'OcrTextBlock("$text", conf=${confidence.toStringAsFixed(2)})';
}
