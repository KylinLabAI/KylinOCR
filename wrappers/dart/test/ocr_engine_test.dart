import 'package:flutter_test/flutter_test.dart';
import 'package:kylin_ocr/kylin_ocr.dart';

/// A fake provider for testing — returns canned blocks or throws.
class _FakeProvider implements OcrProvider {
  @override
  final OcrEngineType type;
  final List<OcrTextBlock> Function() _body;

  _FakeProvider(this.type, this._body);

  @override
  Future<bool> isAvailable() async => true;

  @override
  Future<List<OcrTextBlock>> recognize(String imagePath) async => _body();
}

void main() {
  group('OcrTextBlock', () {
    test('toJson / fromJson round-trip', () {
      final original = OcrTextBlock(
        text: '血压: 145/95',
        bbox: [50, 260, 300, 290],
        confidence: 0.91,
      );
      final json = original.toJson();
      final restored = OcrTextBlock.fromJson(json);
      expect(restored.text, original.text);
      expect(restored.bbox, original.bbox);
      expect(restored.confidence, original.confidence);
    });
  });

  group('OcrConfig', () {
    test('privacyFirst default has no cloud/local-AI fallback', () {
      const config = OcrConfig.privacyFirst();
      expect(config.preferred, OcrEngineType.system);
      expect(config.fallback, isEmpty);
      expect(config.cloudEndpoint, isNull);
    });

    test('default config is privacy-first: no cloud/local-AI fallback', () {
      const config = OcrConfig();
      expect(config.preferred, OcrEngineType.system);
      expect(config.fallback, isEmpty);
      expect(config.cloudEndpoint, isNull);
      expect(config.cloudApiKey, isNull);
    });

    test('default config never attempts cloud when not opted in', () async {
      var cloudCalls = 0;
      final engine = OcrEngine(
        config: const OcrConfig(), // default: privacy-first
        providers: {
          OcrEngineType.system: _FakeProvider(OcrEngineType.system, () {
            throw Exception('system OCR failed');
          }),
          OcrEngineType.cloud: _FakeProvider(OcrEngineType.cloud, () {
            cloudCalls++;
            return [];
          }),
        },
      );

      final blocks = await engine.recognize('/x.png');
      expect(blocks, isEmpty);
      expect(cloudCalls, 0);
    });

    test('copyWith preserves unmodified fields', () {
      const base = OcrConfig(cloudEndpoint: 'https://ocr.example.com');
      final updated = base.copyWith(preferred: OcrEngineType.cloud);
      expect(updated.preferred, OcrEngineType.cloud);
      expect(updated.cloudEndpoint, 'https://ocr.example.com');
    });
  });

  group('OcrEngine — black box facade', () {
    test('uses preferred provider when available', () async {
      final engine = OcrEngine(
        config: const OcrConfig(preferred: OcrEngineType.system),
        providers: {
          OcrEngineType.system: _FakeProvider(OcrEngineType.system, () => [
            OcrTextBlock(text: 'hello', bbox: [0, 0, 10, 10], confidence: 0.9),
          ]),
        },
      );

      final blocks = await engine.recognize('/fake/path.png');
      expect(blocks, hasLength(1));
      expect(blocks.first.text, 'hello');
    });

    test('falls back to next provider when preferred throws', () async {
      final engine = OcrEngine(
        config: const OcrConfig(
          preferred: OcrEngineType.system,
          fallback: [OcrEngineType.cloud],
        ),
        providers: {
          OcrEngineType.system: _FakeProvider(OcrEngineType.system, () {
            throw Exception('system OCR failed');
          }),
          OcrEngineType.cloud: _FakeProvider(OcrEngineType.cloud, () => [
            OcrTextBlock(text: 'cloud result', bbox: [0, 0, 10, 10], confidence: 0.85),
          ]),
        },
      );

      final blocks = await engine.recognize('/fake/path.png');
      expect(blocks, hasLength(1));
      expect(blocks.first.text, 'cloud result');
    });

    test('falls back when preferred returns empty list', () async {
      final engine = OcrEngine(
        config: const OcrConfig(
          preferred: OcrEngineType.system,
          fallback: [OcrEngineType.localAi],
        ),
        providers: {
          OcrEngineType.system: _FakeProvider(OcrEngineType.system, () => []),
          OcrEngineType.localAi: _FakeProvider(OcrEngineType.localAi, () => [
            OcrTextBlock(text: 'local-ai result', bbox: [0, 0, 10, 10], confidence: 0.8),
          ]),
        },
      );

      final blocks = await engine.recognize('/fake/path.png');
      expect(blocks, hasLength(1));
      expect(blocks.first.text, 'local-ai result');
    });

    test('returns empty list when all providers fail', () async {
      final engine = OcrEngine(
        config: const OcrConfig(
          preferred: OcrEngineType.system,
          fallback: [OcrEngineType.cloud],
        ),
        providers: {
          OcrEngineType.system: _FakeProvider(OcrEngineType.system, () {
            throw Exception('failed');
          }),
          OcrEngineType.cloud: _FakeProvider(OcrEngineType.cloud, () {
            throw Exception('also failed');
          }),
        },
      );

      final blocks = await engine.recognize('/fake/path.png');
      expect(blocks, isEmpty);
    });

    test('filters out blocks below minConfidence', () async {
      final engine = OcrEngine(
        config: const OcrConfig(
          preferred: OcrEngineType.system,
          minConfidence: 0.5,
        ),
        providers: {
          OcrEngineType.system: _FakeProvider(OcrEngineType.system, () => [
            OcrTextBlock(text: 'high', bbox: [0, 0, 1, 1], confidence: 0.9),
            OcrTextBlock(text: 'low', bbox: [0, 0, 1, 1], confidence: 0.3),
            OcrTextBlock(text: 'border', bbox: [0, 0, 1, 1], confidence: 0.5),
          ]),
        },
      );

      final blocks = await engine.recognize('/fake/path.png');
      expect(blocks, hasLength(2)); // 0.9 and 0.5 kept; 0.3 dropped
      expect(blocks.map((b) => b.text).toList(), ['high', 'border']);
    });

    test('updateConfig changes preferred provider at runtime', () async {
      final engine = OcrEngine(
        config: const OcrConfig(preferred: OcrEngineType.system),
        providers: {
          OcrEngineType.system: _FakeProvider(OcrEngineType.system, () => [
            OcrTextBlock(text: 'system', bbox: [0, 0, 1, 1], confidence: 0.9),
          ]),
          OcrEngineType.cloud: _FakeProvider(OcrEngineType.cloud, () => [
            OcrTextBlock(text: 'cloud', bbox: [0, 0, 1, 1], confidence: 0.9),
          ]),
        },
      );

      expect((await engine.recognize('/x.png')).first.text, 'system');

      engine.updateConfig(const OcrConfig(preferred: OcrEngineType.cloud));
      expect((await engine.recognize('/x.png')).first.text, 'cloud');
    });

    test('availability reports registered providers', () async {
      final engine = OcrEngine(
        config: const OcrConfig(preferred: OcrEngineType.system),
        providers: {
          OcrEngineType.system: _FakeProvider(OcrEngineType.system, () => []),
          OcrEngineType.cloud: _FakeProvider(OcrEngineType.cloud, () => []),
        },
      );

      final avail = await engine.availability();
      expect(avail[OcrEngineType.system], true);
      expect(avail[OcrEngineType.cloud], true);
      expect(avail.containsKey(OcrEngineType.localAi), isFalse);
    });
  });

  group('Providers — contract', () {
    test('LocalAiOcrProvider.isAvailable returns false when no modelDir', () async {
      final provider = LocalAiOcrProvider();
      expect(await provider.isAvailable(), false);
    });

    test('LocalAiOcrProvider.recognize throws KylinOcrException without models', () async {
      final provider = LocalAiOcrProvider(modelDir: '/no/such/models');
      expect(
        () => provider.recognize('/x.png'),
        throwsA(isA<KylinOcrException>()),
      );
    });

    test('CloudOcrProvider.isAvailable returns false when endpoint is null', () async {
      final provider = CloudOcrProvider();
      expect(await provider.isAvailable(), false);
    });

    test('CloudOcrProvider.recognize throws when endpoint not configured', () async {
      final provider = CloudOcrProvider();
      expect(
        () => provider.recognize('/x.png'),
        throwsA(isA<StateError>()),
      );
    });

    test('SystemOcrProvider.isAvailable returns false when channel not registered', () async {
      // Under flutter_test, no native channel is registered.
      final provider = SystemOcrProvider();
      expect(await provider.isAvailable(), false);
    });
  });

  group('KylinOcrModels — bundled model contract', () {
    test('asset names match LocalAiOcrProvider model paths', () {
      // LocalAiOcrProvider resolves (from inside kylin_ocr):
      //   _detModel  = <modelDir>/ch_PP-OCRv4_det_infer.onnx
      //   _recModel  = <modelDir>/ch_PP-OCRv4_rec_infer.onnx
      //   _dictPath  = <modelDir>/ppocr_keys_v1.txt
      //   _clsModel  = <modelDir>/ch_ppocr_mobile_v2.0_cls.onnx
      // The bundled asset set MUST line up exactly, otherwise the offline
      // path silently fails to load models.
      const expected = {
        'ch_PP-OCRv4_det_infer.onnx',
        'ch_PP-OCRv4_rec_infer.onnx',
        'ppocr_keys_v1.txt',
        'ch_ppocr_mobile_v2.0_cls.onnx',
      };
      expect(Set<String>.from(KylinOcrModels.assetNames), expected);

      // cls is optional — the three required models must always be present.
      final required = expected.difference({'ch_ppocr_mobile_v2.0_cls.onnx'});
      expect(KylinOcrModels.assetNames.toSet().containsAll(required), isTrue);
    });

    test('asset base targets the package models directory', () {
      expect(
        KylinOcrModels.assetBase,
        'packages/kylin_ocr/assets/models/',
      );
    });
  });
}
