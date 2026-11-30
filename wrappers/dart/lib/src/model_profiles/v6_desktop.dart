import '../model_profile.dart';

/// PP-OCRv6 tiers as declared by the approved design (§4.5/§4.6 of
/// `ocr-channel-benchmark-and-selection.md`).
///
/// All three desktop tiers now have official PaddlePaddle ONNX assets and
/// derived constants pinned under `core/local/models/v6/`. Mobile keeps the v4
/// baseline. Orientation is never inherited from the v4 cls model — PP-OCRv6
/// uses separate optional orientation modules.
const ModelCapabilities _v6Capabilities = ModelCapabilities(
  hasBbox: true,
  hasConfidence: true,
  orientationModes: <String>[],
  isOffline: true,
  vendorModelId: 'pp-ocr-v6',
);

/// Derived from the official `det.inference.yml` / `rec.inference.yml` shipped
/// with each upstream PaddlePaddle model card. `verified-against-official-config`
/// is distinct from the v4 `verified-against-core` status: the native core's
/// shared det post-processing values were validated by E2E, but are not yet
/// caller-configurable per plugin.
const ModelPreprocessConstants _v6TinyPreprocess =
    ModelPreprocessConstants('verified-against-official-config',
        <String, Object?>{
      'det.threshold': 0.2,
      'det.boxThresh': 0.4,
      'det.unclipRatio': 1.4,
      'det.maxCandidates': 3000,
      'det.mean': <double>[0.485, 0.456, 0.406],
      'det.std': <double>[0.229, 0.224, 0.225],
      'rec.height': 48,
      'rec.maxWidth': 320,
      'rec.classes': 6906,
      'decoder': 'CTCHead',
    });

const ModelPreprocessConstants _v6SmallPreprocess =
    ModelPreprocessConstants('verified-against-official-config',
        <String, Object?>{
      'det.threshold': 0.2,
      'det.boxThresh': 0.45,
      'det.unclipRatio': 1.4,
      'det.maxCandidates': 3000,
      'det.mean': <double>[0.485, 0.456, 0.406],
      'det.std': <double>[0.229, 0.224, 0.225],
      'rec.height': 48,
      'rec.maxWidth': 320,
      'rec.classes': 18710,
      'decoder': 'CTCHead',
    });

const ModelPreprocessConstants _v6MediumPreprocess =
    ModelPreprocessConstants('verified-against-official-config',
        <String, Object?>{
      'det.threshold': 0.2,
      'det.boxThresh': 0.45,
      'det.unclipRatio': 1.4,
      'det.maxCandidates': 3000,
      'det.mean': <double>[0.485, 0.456, 0.406],
      'det.std': <double>[0.229, 0.224, 0.225],
      'rec.height': 48,
      'rec.maxWidth': 320,
      'rec.classes': 18710,
      'decoder': 'CTCHead',
    });

List<NativeModelPlugin> ppocrV6DesktopPlugins() {
  return const <NativeModelPlugin>[
    NativeModelPlugin(
      id: 'ppocr-v6-tiny',
      ppOcrMajor: 6,
      generation: 'PP-OCRv6',
      tier: 'v6Tiny',
      platformFamilies: <String>['desktop', 'mobile', 'ios', 'android', 'ohos'],
      status: ModelProfileStatus.available,
      assets: <ModelStageAsset>[
        ModelStageAsset(
          id: 'det',
          filename: 'v6/tiny/det.onnx',
          sha256:
              '193bab7a04fca699a6c82e6abb5b81bdb28177f0abd4062552b04908dafb19f8',
          bytes: 1780590,
        ),
        ModelStageAsset(
          id: 'rec',
          filename: 'v6/tiny/rec.onnx',
          sha256:
              '9ef676d6ed3c88256a2d92c640c44f25b0c40947e111b14b8be8f594091563e6',
          bytes: 4462639,
        ),
        ModelStageAsset(
          id: 'dict',
          filename: 'v6/tiny/ppocr_keys_v6.txt',
          sha256:
              'c5cbe34ef40c29c4df07ed012bf96569cb69a2d2a01a07027e9f13cb832bd9cd',
          bytes: 27156,
        ),
      ],
      preprocess: _v6TinyPreprocess,
      decoder: 'CTCHead',
      dictionary: 'ppocr_keys_v6.txt',
      charCount: 6904,
      languageCoverage: '49 languages (no Japanese)',
      payloadBytes: 6270385,
      capabilities: _v6Capabilities,
    ),
    NativeModelPlugin(
      id: 'ppocr-v6-small',
      ppOcrMajor: 6,
      generation: 'PP-OCRv6',
      tier: 'v6Small',
      platformFamilies: <String>['desktop'],
      status: ModelProfileStatus.available,
      assets: <ModelStageAsset>[
        ModelStageAsset(
          id: 'det',
          filename: 'v6/small/det.onnx',
          sha256:
              'd73e0058b7a8086bbd57f3d10b8bcd4ff95363f67e06e2762b5e814fe9c9410e',
          bytes: 9880512,
        ),
        ModelStageAsset(
          id: 'rec',
          filename: 'v6/small/rec.onnx',
          sha256:
              '5435fd747c9e0efe15a96d0b378d5bd157e9492ed8fd80edf08f30d02fa24634',
          bytes: 21159378,
        ),
        ModelStageAsset(
          id: 'dict',
          filename: 'v6/small/ppocr_keys_v6.txt',
          sha256:
              'b5f2bfe2bdd9448429e3e82b51c789775d9b42f2403d082b00662eb77e401c5d',
          bytes: 74947,
        ),
      ],
      preprocess: _v6SmallPreprocess,
      decoder: 'CTCHead',
      dictionary: 'ppocr_keys_v6.txt',
      charCount: 18708,
      languageCoverage: '50 languages',
      payloadBytes: 31133545,
      capabilities: _v6Capabilities,
    ),
    NativeModelPlugin(
      id: 'ppocr-v6-medium',
      ppOcrMajor: 6,
      generation: 'PP-OCRv6',
      tier: 'v6Medium',
      platformFamilies: <String>['desktop'],
      status: ModelProfileStatus.available,
      assets: <ModelStageAsset>[
        ModelStageAsset(
          id: 'det',
          filename: 'v6/medium/det.onnx',
          sha256:
              'eb13b44b25bb36f89528b68720af8a61d9cf381176107f465db1757b65d086e1',
          bytes: 62032837,
        ),
        ModelStageAsset(
          id: 'rec',
          filename: 'v6/medium/rec.onnx',
          sha256:
              '9c09abf0957f7968c7586464b7397b84ad2387a0497a351af40e9acc71b673ba',
          bytes: 76554979,
        ),
        ModelStageAsset(
          id: 'dict',
          filename: 'v6/medium/ppocr_keys_v6.txt',
          sha256:
              'b5f2bfe2bdd9448429e3e82b51c789775d9b42f2403d082b00662eb77e401c5d',
          bytes: 74947,
        ),
      ],
      preprocess: _v6MediumPreprocess,
      decoder: 'CTCHead',
      dictionary: 'ppocr_keys_v6.txt',
      charCount: 18708,
      languageCoverage: '50 languages',
      payloadBytes: 138662763,
      capabilities: _v6Capabilities,
    ),
  ];
}
