// Pins the ABI layout and the ONLY logic this package owns: converting raw
// native memory into Dart values. No native library is loaded, so the test runs
// on any host — a structure change in the C core must fail here first.

import 'dart:convert';
import 'dart:ffi';

import 'package:ffi/ffi.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kylin_ocr/src/ffi/kylin_cloud_bindings.dart';
import 'package:kylin_ocr/src/ffi/kylin_ocr_bindings.dart';

void main() {
  group('KylinOcrResult layout', () {
    test('matches the C struct (box, text_len, text[1024], confidence)', () {
      expect(KylinOcrResult.boxOffset, 0);
      expect(KylinOcrResult.textLenOffset, 32);
      expect(KylinOcrResult.textOffset, 36);
      expect(KylinOcrResult.confidenceOffset, 36 + 1024);
      expect(KylinOcrResult.structBytes, 36 + 1024 + 4);
    });

    test('decodes exactly text_len UTF-8 bytes and the trailing fields', () {
      final raw = calloc<Uint8>(KylinOcrResult.structBytes);
      addTearDown(() => calloc.free(raw));
      final box = raw.cast<Float>();
      for (var i = 0; i < 8; i++) {
        box[i] = i * 10.0;
      }
      final textBytes = utf8.encode('中文ok');
      final text = (raw + KylinOcrResult.textOffset).cast<Uint8>();
      for (var i = 0; i < textBytes.length; i++) {
        text[i] = textBytes[i];
      }
      (raw + KylinOcrResult.textLenOffset).cast<Int32>().value = textBytes.length;
      (raw + KylinOcrResult.confidenceOffset).cast<Float>().value = 0.5;

      final result = KylinOcrResult.fromPointer(raw);
      expect(result.text, '中文ok');
      expect(result.box[0], 0.0);
      expect(result.box[7], closeTo(70.0, 1e-6));
      expect(result.confidence, closeTo(0.5, 1e-6));
    });

    test('clamps an out-of-contract text_len instead of reading past the struct',
        () {
      final raw = calloc<Uint8>(KylinOcrResult.structBytes);
      addTearDown(() => calloc.free(raw));
      (raw + KylinOcrResult.textLenOffset).cast<Int32>().value = 4096;

      final result = KylinOcrResult.fromPointer(raw);
      // Clamped to the fixed buffer; the bytes are NUL, decoded as U+0000.
      expect(result.text.length, KylinOcrResult.textBytes);
    });
  });

  group('KylinTextBox layout', () {
    test('matches the C struct (x[4], y[4], score)', () {
      expect(KylinTextBox.xOffset, 0);
      expect(KylinTextBox.yOffset, 16);
      expect(KylinTextBox.scoreOffset, 32);
      expect(KylinTextBox.structBytes, 36);
    });

    test('decodes four corners plus the score', () {
      final raw = calloc<Uint8>(KylinTextBox.structBytes);
      addTearDown(() => calloc.free(raw));
      final floats = raw.cast<Float>();
      for (var i = 0; i < 8; i++) {
        floats[i] = i + 0.5;
      }
      floats[8] = 0.75;

      final box = KylinTextBox.fromPointer(raw);
      expect(box.x, orderedEquals(<double>[0.5, 1.5, 2.5, 3.5]));
      expect(box.y, orderedEquals(<double>[4.5, 5.5, 6.5, 7.5]));
      expect(box.score, closeTo(0.75, 1e-6));
    });
  });

  group('KylinCloud ABI layout', () {
    test('matches the C structs', () {
      expect(KylinCloudBlockLayout.bboxOffset, 0);
      expect(KylinCloudBlockLayout.confidenceOffset, 16);
      expect(KylinCloudBlockLayout.hasBboxOffset, 20);
      expect(KylinCloudBlockLayout.hasConfidenceOffset, 24);
      expect(KylinCloudBlockLayout.textLenOffset, 28);
      expect(KylinCloudBlockLayout.textOffset, 32);
      expect(KylinCloudBlockLayout.structBytes, 1056);
      expect(sizeOf<Int64>() * 3, 24);
    });

    test('keeps capability flags and exact text length', () {
      final raw = calloc<Uint8>(KylinCloudBlockLayout.structBytes);
      addTearDown(() => calloc.free(raw));
      (raw + KylinCloudBlockLayout.hasBboxOffset).cast<Int32>().value = 0;
      (raw + KylinCloudBlockLayout.hasConfidenceOffset).cast<Int32>().value = 0;
      (raw + KylinCloudBlockLayout.textLenOffset).cast<Int32>().value = 3;
      final text = (raw + KylinCloudBlockLayout.textOffset).cast<Uint8>();
      text[0] = 0xE4;
      text[1] = 0xB8;
      text[2] = 0xAD;
      final block = KylinCloudBlock.fromPointer(raw);
      expect(block.text, '中');
      expect(block.hasBbox, isFalse);
      expect(block.hasConfidence, isFalse);
      expect(block.bbox, orderedEquals(<double>[0, 0, 0, 0]));
    });
  });
}
