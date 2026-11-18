import '../model_profile.dart';

/// The shipped PP-OCRv4 det/rec + PP-OCR v2 mobile cls assets, registered as a
/// read-only migration baseline. Digests were computed from the tracked files
/// in `core/local/models/`; constants mirror the C++ sources and are checked by
/// `test/scripts/test_native_model_plugins.py`.
NativeModelPlugin ppocrV4Baseline() {
  return const NativeModelPlugin(
    id: 'ppocr-v4',
    ppOcrMajor: 4,
    generation: 'PP-OCRv4',
    tier: null,
    platformFamilies: <String>['desktop', 'mobile'],
    status: ModelProfileStatus.available,
    assets: <ModelStageAsset>[
      ModelStageAsset(
        id: 'det',
        filename: 'det/ch_PP-OCRv4_det_infer.onnx',
        sha256:
            '69ce850fec741a2a4568c7c924bb025c9d4f1129e5f96ab428c799ccc5ef2275',
        bytes: 4729474,
      ),
      ModelStageAsset(
        id: 'rec',
        filename: 'rec/ch_PP-OCRv4_rec_infer.onnx',
        sha256:
            'ad7dd55f6759fa02333bff6eb179a4f51be5b89cbe6f710249c95f47d0211350',
        bytes: 10812334,
      ),
      ModelStageAsset(
        id: 'cls',
        filename: 'cls/ch_ppocr_mobile_v2.0_cls.onnx',
        sha256:
            'e263cad54b85e6dd6ce5aed66154785682a221be2216300ce321e58a9d022296',
        bytes: 571423,
      ),
      ModelStageAsset(
        id: 'dict',
        filename: 'rec/ppocr_keys_v1.txt',
        sha256:
            'b22996db93ffedffa90abf62009659af14ae22df06a2da5a1ce0e6fb1117af86',
        bytes: 32873,
      ),
    ],
    preprocess: ModelPreprocessConstants('verified-against-core', <String, Object?>{
      'det.threshold': 0.3,
      'det.maxSide': 960,
      'det.minArea': 16,
      'det.unclipRatio': 1.6,
      'det.boxMinScore': 0.5,
      'det.mean': <double>[0.485, 0.456, 0.406],
      'det.std': <double>[0.229, 0.224, 0.225],
      'rec.height': 48,
      'rec.maxWidth': 1600,
      'rec.mean': <double>[0.5, 0.5, 0.5],
      'rec.std': <double>[0.5, 0.5, 0.5],
      'cls.height': 48,
      'cls.width': 192,
      'cls.mean': <double>[0.5, 0.5, 0.5],
      'cls.std': <double>[0.5, 0.5, 0.5],
    }),
    decoder: 'ctc-greedy',
    dictionary: 'ppocr_keys_v1.txt',
    charCount: 6623,
    languageCoverage: 'ppocr_keys_v1 (6623 chars)',
    payloadBytes: 16146104,
    capabilities: ModelCapabilities(
      hasBbox: true,
      hasConfidence: true,
      orientationModes: <String>['0', '180'],
      maxImageSidePx: 960,
      isOffline: true,
      vendorModelId: 'ppocr-v4',
    ),
  );
}
