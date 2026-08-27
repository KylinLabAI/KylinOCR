// Headless verification of the dart_with_wrapper demo.
//
// Exercises the same facade walkthrough as the app UI (lib/main.dart's
// runDemo) without a device: the OcrEngine facade must skip the failed system
// provider, take the local-AI fallback, and drop blocks below minConfidence.
import 'package:dart_with_wrapper/main.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('OcrEngine facade: fallback + minConfidence filter', () async {
    final blocks = await runDemo();

    // The low-confidence "noise" block (0.30 < 0.5) must be filtered out.
    expect(blocks, hasLength(1));
    expect(blocks.single.text, '你好，KylinOCR');
    expect(blocks.single.confidence, 0.92);
  });
}
