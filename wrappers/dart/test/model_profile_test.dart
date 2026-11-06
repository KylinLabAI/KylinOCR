import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kylin_ocr/kylin_ocr.dart';

void main() {
  group('ModelProfileRegistry', () {
    test('registers exactly the three v6 tiers', () {
      final profiles = ModelProfileRegistry.standard.profiles;

      expect(profiles, hasLength(3));
      expect(
        profiles.map((profile) => profile.profileId),
        <String>['v6_tiny', 'v6_small', 'v6_medium'],
      );
      expect(profiles.every((profile) => profile.ppOcrMajor == 'v6'), isTrue);
      expect(
        profiles.any(
          (profile) =>
              profile.ppOcrMajor == 'v5' ||
              profile.tier.contains('slim') ||
              profile.tier.contains('lite'),
        ),
        isFalse,
      );
    });

    test('records the official tier facts', () {
      final tiny = ModelProfileRegistry.standard.byId('v6_tiny')!;
      expect(tiny.paramsMillions, 1.5);
      expect(tiny.languageCount, 49);
      expect(tiny.supportsJapanese, isFalse);

      final small = ModelProfileRegistry.standard.byId('v6_small')!;
      expect(small.paramsMillions, 7.7);
      expect(small.languageCount, 50);
      expect(small.supportsJapanese, isTrue);

      final medium = ModelProfileRegistry.standard.byId('v6_medium')!;
      expect(medium.paramsMillions, 34.5);
      expect(medium.languageCount, 50);
      expect(medium.supportsJapanese, isTrue);

      for (final profile in <ModelProfile>[tiny, small, medium]) {
        expect(profile.decoder, 'CTCHead');
        expect(profile.trainingDecoder, 'NRTRHead');
      }
    });

    test('reports every tier SKIP-with-reason and pins nothing', () {
      for (final profile in ModelProfileRegistry.standard.profiles) {
        expect(profile.availability, ModelProfileAvailability.skipWithReason);
        expect(profile.skipReason, isNotNull);
        expect(profile.skipReason, contains('ONNX'));
        expect(profile.skipReason, contains('SKIP-with-reason'));

        for (final pin in profile.assetPins) {
          expect(pin.pinned, isFalse, reason: '${profile.profileId}/${pin.stage}');
          expect(pin.fileName, isNull);
          expect(pin.sha256, isNull);
        }
        expect(profile.dictionaryCharCount, isNull);
        expect(profile.detPostprocess.isDerived, isFalse);
        expect(profile.constantsStatus, ModelConstantsStatus.notDerived);
      }
    });

    test('orientation is explicitly unsupported and never inherited', () {
      for (final profile in ModelProfileRegistry.standard.profiles) {
        expect(profile.orientation.capability, isFalse);
        expect(profile.orientation.module, isNull);
        expect(profile.orientation.reason, contains('kylin_cls'));
        expect(profile.orientation.reason, contains('default OFF'));
      }
    });
  });

  group('ModelProfileResolver', () {
    late Directory modelDir;

    setUp(() {
      modelDir = Directory.systemTemp.createTempSync('kylin_model_profile_');
    });

    tearDown(() {
      if (modelDir.existsSync()) modelDir.deleteSync(recursive: true);
    });

    void writeManifest(String profileId) {
      File('${modelDir.path}/models.manifest').writeAsStringSync(
        jsonEncode(<String, dynamic>{
          'profile_id': profileId,
          'files': <String, String>{
            'det': 'det.onnx',
            'rec': 'rec.onnx',
            'dict': 'dict.txt',
          },
        }),
      );
    }

    ModelProfile availableProfile(
      Map<String, String> hashes, {
      bool constantsDerived = true,
    }) {
      return ModelProfile(
        profileId: 'test_v6',
        ppOcrMajor: 'v6',
        tier: 'test',
        paramsMillions: 7.7,
        languageCount: 50,
        supportsJapanese: true,
        decoder: 'CTCHead',
        trainingDecoder: 'NRTRHead',
        det: ModelAssetPin(
          stage: 'det',
          fileName: 'det.onnx',
          sha256: hashes['det'],
        ),
        rec: ModelAssetPin(
          stage: 'rec',
          fileName: 'rec.onnx',
          sha256: hashes['rec'],
        ),
        dictionary: ModelAssetPin(
          stage: 'dict',
          fileName: 'dict.txt',
          sha256: hashes['dict'],
        ),
        dictionaryCharCount: constantsDerived ? 6823 : null,
        detPostprocess: constantsDerived
            ? const DetPostprocessConstants(
                threshold: 0.3,
                maxSide: 960,
                minArea: 16,
                unclipRatio: 1.6,
                boxMinScore: 0.3,
              )
            : const DetPostprocessConstants(),
        orientation: const OrientationCapability(
          capability: false,
          reason: 'test profile',
        ),
        availability: ModelProfileAvailability.available,
        constantsStatus: constantsDerived
            ? ModelConstantsStatus.derived
            : ModelConstantsStatus.notDerived,
        constantsReason: 'test profile',
      );
    }

    Map<String, String> writeAssets() {
      const bytesByStage = <String, List<int>>{
        'det': <int>[1, 2, 3],
        'rec': <int>[4, 5, 6],
        'dict': <int>[7, 8, 9],
      };
      final hashes = <String, String>{};
      bytesByStage.forEach((stage, bytes) {
        final name = stage == 'dict' ? 'dict.txt' : '$stage.onnx';
        File('${modelDir.path}/$name').writeAsBytesSync(bytes);
        hashes[stage] = sha256.convert(bytes).toString();
      });
      return hashes;
    }

    test('fails fast when the manifest is missing (no v4 fallback)', () async {
      final resolver = ModelProfileResolver();
      await expectLater(
        () => resolver.resolve(modelDir.path),
        throwsA(
          isA<ModelProfileException>().having(
            (error) => error.message,
            'message',
            allOf(contains('no models.manifest'), contains('not used as a fallback')),
          ),
        ),
      );
    });

    test('fails fast on an unknown profile', () async {
      writeManifest('v5_mobile');
      final resolver = ModelProfileResolver();
      await expectLater(
        () => resolver.resolve(modelDir.path),
        throwsA(
          isA<ModelProfileException>().having(
            (error) => error.message,
            'message',
            allOf(contains('unknown model profile'), contains('v6_tiny')),
          ),
        ),
      );
    });

    test('reports SKIP-with-reason instead of falling back', () async {
      writeManifest('v6_tiny');
      final resolver = ModelProfileResolver();
      await expectLater(
        () => resolver.resolve(modelDir.path),
        throwsA(
          isA<ModelProfileException>().having(
            (error) => error.message,
            'message',
            allOf(contains('SKIP-with-reason'), contains('v6_tiny')),
          ),
        ),
      );
    });

    test('resolves an available pinned profile', () async {
      final hashes = writeAssets();
      writeManifest('test_v6');
      final resolver = ModelProfileResolver(
        registry: ModelProfileRegistry(<ModelProfile>[availableProfile(hashes)]),
      );

      final resolved = await resolver.resolve(modelDir.path);

      expect(resolved.profile.profileId, 'test_v6');
      expect(resolved.filePaths.keys, containsAll(<String>['det', 'rec', 'dict']));
      expect(resolved.filePaths['det'], '${modelDir.path}/det.onnx');
    });

    test('fails fast on a SHA-256 mismatch', () async {
      final hashes = writeAssets();
      writeManifest('test_v6');
      File('${modelDir.path}/rec.onnx').writeAsBytesSync(<int>[9, 9, 9]);
      final resolver = ModelProfileResolver(
        registry: ModelProfileRegistry(<ModelProfile>[availableProfile(hashes)]),
      );

      await expectLater(
        () => resolver.resolve(modelDir.path),
        throwsA(
          isA<ModelProfileException>().having(
            (error) => error.message,
            'message',
            allOf(contains('SHA-256 mismatch'), contains('rec')),
          ),
        ),
      );
    });

    test('fails fast when an available tier has no derived constants', () async {
      final hashes = writeAssets();
      writeManifest('test_v6');
      final resolver = ModelProfileResolver(
        registry: ModelProfileRegistry(
          <ModelProfile>[availableProfile(hashes, constantsDerived: false)],
        ),
      );

      await expectLater(
        () => resolver.resolve(modelDir.path),
        throwsA(
          isA<ModelProfileException>().having(
            (error) => error.message,
            'message',
            allOf(
              contains('not derived'),
              contains('PP-OCRv4-derived defaults'),
            ),
          ),
        ),
      );
    });

    test('fails fast when a pinned asset is missing', () async {
      final hashes = writeAssets();
      writeManifest('test_v6');
      File('${modelDir.path}/dict.txt').deleteSync();
      final resolver = ModelProfileResolver(
        registry: ModelProfileRegistry(<ModelProfile>[availableProfile(hashes)]),
      );

      await expectLater(
        () => resolver.resolve(modelDir.path),
        throwsA(
          isA<ModelProfileException>().having(
            (error) => error.message,
            'message',
            allOf(contains('expects dict asset'), contains('dict.txt')),
          ),
        ),
      );
    });
  });
}
