import 'package:flutter_test/flutter_test.dart';
import 'package:kylin_ocr/kylin_ocr.dart';

NativeModelRegistry buildRegistry({String? selectedId}) {
  return NativeModelRegistry(<NativeModelPlugin>[
    ppocrV4Baseline(),
    ...ppocrV6DesktopPlugins(),
    exampleNonPpocrPlugin(),
  ], selectedId: selectedId);
}

void main() {
  group('native model plugin registry', () {
    test('registers the baseline, all three v6 tiers and the example side by side', () {
      final NativeModelRegistry registry = buildRegistry();
      expect(
        registry.plugins.map((NativeModelPlugin p) => p.id).toList(),
        <String>[
          'ppocr-v4',
          'ppocr-v6-tiny',
          'ppocr-v6-small',
          'ppocr-v6-medium',
          'example-non-ppocr',
        ],
      );
      expect(registry.find('ppocr-v6-small'), isNotNull);
    });

    test('build-time default selects the v4 baseline without a runtime call', () {
      expect(
        const String.fromEnvironment(
          NativeModelRegistry.buildTimeSelectionKey,
          defaultValue: NativeModelRegistry.defaultPluginId,
        ),
        'ppocr-v4',
      );
      final ModelResolution resolution = buildRegistry().resolveSelected(
        modelRoot: '/models',
        platformFamily: 'desktop',
      );
      expect(resolution.pluginId, 'ppocr-v4');
      expect(resolution.available, isTrue);
      expect(resolution.assetPaths['det'],
          '/models/det/ch_PP-OCRv4_det_infer.onnx');
      expect(resolution.assetPaths['dict'], '/models/rec/ppocr_keys_v1.txt');
      expect(resolution.assetPaths.length, 4);
    });

    test('v4 baseline stays available on mobile and keeps current capabilities', () {
      final ModelResolution resolution = buildRegistry().resolve(
        'ppocr-v4',
        modelRoot: '/models',
        platformFamily: 'mobile',
      );
      expect(resolution.available, isTrue);
      expect(resolution.capabilities!.orientationModes, <String>['0', '180']);
      expect(resolution.capabilities!.hasBbox, isTrue);
      expect(resolution.capabilities!.hasConfidence, isTrue);
      expect(resolution.capabilities!.isOffline, isTrue);
      expect(ppocrV4Baseline().preprocess.isDerived, isTrue);
      expect(
        ppocrV4Baseline().assets.every((ModelStageAsset a) => a.isPinned),
        isTrue,
      );
    });

    test('new v6 tiers resolve from pinned official assets', () {
      final NativeModelRegistry registry = buildRegistry();
      final Map<String, String> prefixes = <String, String>{
        'ppocr-v6-tiny': 'v6/tiny',
        'ppocr-v6-medium': 'v6/medium',
      };
      prefixes.forEach((String id, String prefix) {
        final ModelResolution resolution = registry.resolve(
          id,
          modelRoot: '/models',
          platformFamily: 'desktop',
        );
        expect(resolution.available, isTrue);
        expect(resolution.reason, isNull);
        expect(resolution.assetPaths, <String, String>{
          'det': '/models/$prefix/det.onnx',
          'rec': '/models/$prefix/rec.onnx',
          'dict': '/models/$prefix/ppocr_keys_v6.txt',
        });
        final NativeModelPlugin plugin = registry.find(id)!;
        expect(plugin.status, ModelProfileStatus.available);
        expect(plugin.preprocess.isDerived, isTrue);
        expect(plugin.assets.every((ModelStageAsset a) => a.isPinned), isTrue);
        // Orientation is explicitly absent, not inherited from v4 cls.
        expect(plugin.capabilities.orientationModes, isEmpty);
      });
    });

    test('v6Small desktop tier resolves from pinned official assets', () {
      final NativeModelRegistry registry = buildRegistry(
        selectedId: 'ppocr-v6-small',
      );
      final ModelResolution resolution = registry.resolveSelected(
        modelRoot: '/models',
        platformFamily: 'desktop',
      );
      expect(resolution.pluginId, 'ppocr-v6-small');
      expect(resolution.available, isTrue);
      expect(resolution.reason, isNull);
      expect(resolution.assetPaths.length, 3);
      expect(resolution.assetPaths['det'], '/models/v6/small/det.onnx');
      expect(resolution.assetPaths['rec'], '/models/v6/small/rec.onnx');
      expect(resolution.assetPaths['dict'],
          '/models/v6/small/ppocr_keys_v6.txt');
      final NativeModelPlugin plugin = registry.find('ppocr-v6-small')!;
      expect(plugin.status, ModelProfileStatus.available);
      expect(plugin.preprocess.isDerived, isTrue);
      expect(plugin.assets.every((ModelStageAsset a) => a.isPinned), isTrue);
      expect(plugin.charCount, 18708);
      expect(plugin.capabilities.orientationModes, isEmpty);
    });

    test('only the tiny tier claims mobile platforms; no fallback', () {
      final NativeModelRegistry registry = buildRegistry(
        selectedId: 'ppocr-v6-tiny',
      );
      for (final String id in <String>[
        'ppocr-v6-small',
        'ppocr-v6-medium',
      ]) {
        final ModelResolution mobile = registry.resolve(
          id,
          modelRoot: '/models',
          platformFamily: 'mobile',
        );
        expect(mobile.available, isFalse);
        expect(mobile.reason, contains('no mobile assets'));
        expect(mobile.assetPaths, isEmpty);
      }

      for (final String family in <String>['mobile', 'ios', 'android', 'ohos']) {
        final ModelResolution tiny = registry.resolve(
          'ppocr-v6-tiny',
          modelRoot: '/app/models',
          platformFamily: family,
        );
        expect(tiny.available, isTrue);
        expect(tiny.reason, isNull);
        expect(tiny.assetPaths, <String, String>{
          'det': '/app/models/v6/tiny/det.onnx',
          'rec': '/app/models/v6/tiny/rec.onnx',
          'dict': '/app/models/v6/tiny/ppocr_keys_v6.txt',
        });
      }

      final ModelResolution selected = registry.resolveSelected(
        modelRoot: '/models',
        platformFamily: 'desktop',
      );
      expect(selected.pluginId, 'ppocr-v6-tiny');
      expect(selected.available, isTrue);
      expect(selected.reason, isNull);
    });

    test('bundled mobile paths match the registry without environment variables', () {
      final NativeModelRegistry registry = buildRegistry();
      for (final String family in <String>['ios', 'android', 'ohos']) {
        final String root = resolveBundledTinyModelRoot('/app', family);
        final ModelResolution resolution = registry.resolve(
          'ppocr-v6-tiny',
          modelRoot: root,
          platformFamily: family,
        );
        expect(resolution.available, isTrue);
        for (final MapEntry<String, String> entry
            in mobileTinyStageFiles.entries) {
          expect(resolveBundledTinyStage('/app', family, entry.key),
              resolution.assetPaths[entry.key]);
        }
      }
      expect(() => resolveBundledTinyModelRoot('/app', 'desktop'),
          throwsArgumentError);
    });

    test('example plugin registers and declares no capability', () {
      final NativeModelRegistry registry = buildRegistry();
      final ModelResolution resolution = registry.resolve(
        'example-non-ppocr',
        modelRoot: '/models',
        platformFamily: 'desktop',
      );
      expect(resolution.available, isFalse);
      expect(resolution.reason, contains('registration example only'));
      final ModelCapabilities c = registry.find('example-non-ppocr')!.capabilities;
      expect(c.hasBbox, isFalse);
      expect(c.hasConfidence, isFalse);
      expect(c.hasReadingOrder, isFalse);
      expect(c.supportsTables, isFalse);
      expect(c.supportsPdf, isFalse);
      expect(c.orientationModes, isEmpty);
    });

    test('unknown plugin is an explicit skip with no silent fallback', () {
      final ModelResolution resolution = buildRegistry().resolveSelected(
        modelRoot: '/models',
        platformFamily: 'desktop',
      );
      expect(resolution.pluginId, 'ppocr-v4');

      final NativeModelRegistry broken = buildRegistry(selectedId: 'not-registered');
      final ModelResolution unknown = broken.resolveSelected(
        modelRoot: '/models',
        platformFamily: 'desktop',
      );
      expect(unknown.pluginId, 'not-registered');
      expect(unknown.available, isFalse);
      expect(unknown.reason, contains('is not registered'));
      expect(unknown.assetPaths, isEmpty);
    });

    test('a malformed digest is never accepted as a SHA-256 pin', () {
      const NativeModelPlugin badPin = NativeModelPlugin(
        id: 'bad-pin',
        ppOcrMajor: 4,
        generation: 'test',
        platformFamilies: <String>['desktop'],
        status: ModelProfileStatus.available,
        assets: <ModelStageAsset>[
          ModelStageAsset(id: 'det', filename: 'det/x.onnx', sha256: 'x'),
        ],
        preprocess: ModelPreprocessConstants('verified-against-core',
            <String, Object?>{}),
        decoder: 'ctc-greedy',
        languageCoverage: 'none',
        capabilities: ModelCapabilities(),
      );
      final NativeModelRegistry registry = NativeModelRegistry(
        <NativeModelPlugin>[badPin],
        selectedId: 'bad-pin',
      );
      final ModelResolution resolution = registry.resolveSelected(
        modelRoot: '/models',
        platformFamily: 'desktop',
      );
      expect(resolution.available, isFalse);
      expect(resolution.reason, contains('unpinned stages [det]'));
      expect(resolution.assetPaths, isEmpty);
    });
  });
}
