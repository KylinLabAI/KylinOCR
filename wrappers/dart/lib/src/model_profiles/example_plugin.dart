import '../model_profile.dart';

/// Minimal non-PP-OCR registrant proving the extension seam is real.
///
/// It deliberately declares no capability and no inference backend: a new
/// native model joins by registering a descriptor and passing the same
/// conformance gate, without touching the consumer interface or the C ABI.
NativeModelPlugin exampleNonPpocrPlugin() {
  return const NativeModelPlugin(
    id: 'example-non-ppocr',
    ppOcrMajor: 0,
    generation: 'example',
    tier: null,
    platformFamilies: <String>['desktop', 'mobile'],
    status: ModelProfileStatus.exampleOnly,
    skipReason:
        'registration example only: no inference backend and no pinned assets',
    assets: <ModelStageAsset>[],
    preprocess: ModelPreprocessConstants('notDerived', <String, Object?>{}),
    decoder: 'none',
    languageCoverage: 'none',
    capabilities: ModelCapabilities(
      isOffline: true,
      vendorModelId: 'example',
    ),
  );
}
