import '../model_profile.dart';

/// PP-OCRv6 tiers as declared by the approved design (§4.5/§4.6 of
/// `ocr-channel-benchmark-and-selection.md`).
///
/// Official documentation publishes no ONNX asset or dictionary filename for
/// iOS / Android / ohos, and no obtainable pinned asset for any target in this
/// repository. All three tiers therefore stay `declaredWeightsMissing`: every
/// stage has a null filename and null digest, constants are `notDerived`, and
/// orientation is explicitly empty rather than inherited from the v4 cls
/// model. Desktop is enabled first; mobile deliberately keeps the v4 baseline.
const ModelPreprocessConstants _notDerived =
    ModelPreprocessConstants('notDerived', <String, Object?>{});

const ModelCapabilities _v6Capabilities = ModelCapabilities(
  hasBbox: true,
  hasConfidence: true,
  orientationModes: <String>[],
  isOffline: true,
  vendorModelId: 'pp-ocr-v6',
);

const String _desktopFirstReason =
    'no obtainable pinned PP-OCRv6 ONNX asset or dictionary; constants not '
    'derived; desktop tier disabled until a published asset is SHA-256 pinned';

List<NativeModelPlugin> ppocrV6DesktopPlugins() {
  return const <NativeModelPlugin>[
    NativeModelPlugin(
      id: 'ppocr-v6-tiny',
      ppOcrMajor: 6,
      generation: 'PP-OCRv6',
      tier: 'v6Tiny',
      platformFamilies: <String>['desktop'],
      status: ModelProfileStatus.declaredWeightsMissing,
      skipReason: _desktopFirstReason,
      assets: <ModelStageAsset>[
        ModelStageAsset(id: 'det'),
        ModelStageAsset(id: 'rec'),
        ModelStageAsset(id: 'dict'),
      ],
      preprocess: _notDerived,
      decoder: 'CTCHead',
      languageCoverage: '49 languages (no Japanese)',
      payloadBytes: 1500000,
      capabilities: _v6Capabilities,
    ),
    NativeModelPlugin(
      id: 'ppocr-v6-small',
      ppOcrMajor: 6,
      generation: 'PP-OCRv6',
      tier: 'v6Small',
      platformFamilies: <String>['desktop'],
      status: ModelProfileStatus.declaredWeightsMissing,
      skipReason: _desktopFirstReason,
      assets: <ModelStageAsset>[
        ModelStageAsset(id: 'det'),
        ModelStageAsset(id: 'rec'),
        ModelStageAsset(id: 'dict'),
      ],
      preprocess: _notDerived,
      decoder: 'CTCHead',
      languageCoverage: '50 languages',
      payloadBytes: 7700000,
      capabilities: _v6Capabilities,
    ),
    NativeModelPlugin(
      id: 'ppocr-v6-medium',
      ppOcrMajor: 6,
      generation: 'PP-OCRv6',
      tier: 'v6Medium',
      platformFamilies: <String>['desktop'],
      status: ModelProfileStatus.declaredWeightsMissing,
      skipReason: _desktopFirstReason,
      assets: <ModelStageAsset>[
        ModelStageAsset(id: 'det'),
        ModelStageAsset(id: 'rec'),
        ModelStageAsset(id: 'dict'),
      ],
      preprocess: _notDerived,
      decoder: 'CTCHead',
      languageCoverage: '50 languages',
      payloadBytes: 34500000,
      capabilities: _v6Capabilities,
    ),
  ];
}
