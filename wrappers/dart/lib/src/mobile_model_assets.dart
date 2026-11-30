/// Paths of the bundled PP-OCRv6 tiny model assets on mobile platforms.
///
/// Android AAR, iOS core asset and OHOS HAR stage the same pinned files under
/// `models/v6/tiny/`. A caller passes the platform bundle root (for example the
/// app documents directory after copying bundled assets); no environment
/// variable is needed. Resolution is string-only so it works before any native
/// library is loaded.
library;

const String mobileTinyModelRoot = 'models';
const String mobileTinyTierPrefix = 'v6/tiny';

const Map<String, String> mobileTinyStageFiles = <String, String>{
  'det': 'det.onnx',
  'rec': 'rec.onnx',
  'dict': 'ppocr_keys_v6.txt',
};

const Set<String> mobileTinyPlatformFamilies = <String>{
  'mobile',
  'ios',
  'android',
  'ohos',
};

String _join(String base, String suffix) {
  if (base.isEmpty) return suffix;
  if (suffix.isEmpty) return base;
  return base.endsWith('/')
      ? '$base$suffix'
      : '$base/$suffix';
}

/// Returns the model root to pass to `NativeModelRegistry.resolve` for a bundled
/// mobile app. `bundleRoot` is the directory that contains the `models/`
/// subtree; it is never an environment variable.
String resolveBundledTinyModelRoot(String bundleRoot, String platformFamily) {
  if (!mobileTinyPlatformFamilies.contains(platformFamily)) {
    throw ArgumentError.value(
      platformFamily,
      'platformFamily',
      'PP-OCRv6 tiny is bundled only for ${mobileTinyPlatformFamilies.toList()}',
    );
  }
  return _join(bundleRoot, mobileTinyModelRoot);
}

/// Returns the concrete file path of one bundled stage.
String resolveBundledTinyStage(String bundleRoot, String platformFamily,
    String stage) {
  final String? filename = mobileTinyStageFiles[stage];
  if (filename == null) {
    throw ArgumentError.value(stage, 'stage', 'unknown model stage');
  }
  return _join(
    _join(resolveBundledTinyModelRoot(bundleRoot, platformFamily),
        mobileTinyTierPrefix),
    filename,
  );
}
