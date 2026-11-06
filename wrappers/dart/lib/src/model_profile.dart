/// Version-aware on-device model profiles (PP-OCRv6 tiers).
///
/// The C ABI (`kylin_*_create(model_path)`) is intentionally unchanged: model
/// version resolution lives in the wrapper layer, outside the C ABI. A caller
/// points the resolver at a model directory that contains a JSON
/// `models.manifest` naming the profile:
///
/// ```json
/// {
///   "profile_id": "v6_small",
///   "files": {"det": "det.onnx", "rec": "rec.onnx", "dict": "dict.txt"}
/// }
/// ```
///
/// Resolution is fail-fast and never falls back to another tier or to the
/// legacy PP-OCRv4 baseline: unknown profiles, unavailable tiers, missing
/// files and SHA-256 mismatches all throw [ModelProfileException].
library;

import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart' as crypto;

/// Whether a declared tier can actually be loaded on the SDK target platforms.
enum ModelProfileAvailability { available, skipWithReason }

/// Whether the per-tier pre/post-processing constants have been derived from
/// official documentation and verified against the C++ implementation.
enum ModelConstantsStatus { derived, notDerived }

/// One expected model file for a stage (`det`, `rec`, `dict`).
///
/// [fileName] and [sha256] are `null` when the official documentation does not
/// publish (or the SDK has not pinned) that asset. An `available` profile must
/// have every stage pinned; a `skipWithReason` profile records the gap instead
/// of inventing values.
class ModelAssetPin {
  const ModelAssetPin({
    required this.stage,
    this.fileName,
    this.sha256,
    this.inputShape,
    this.mean,
    this.std,
  });

  final String stage;
  final String? fileName;
  final String? sha256;
  final List<int>? inputShape;
  final List<double>? mean;
  final List<double>? std;

  bool get pinned => fileName != null && sha256 != null;
}

/// DB post-processing constants. `null` fields mean "not derived yet".
class DetPostprocessConstants {
  const DetPostprocessConstants({
    this.threshold,
    this.maxSide,
    this.minArea,
    this.unclipRatio,
    this.boxMinScore,
  });

  final double? threshold;
  final int? maxSide;
  final int? minArea;
  final double? unclipRatio;
  final double? boxMinScore;

  bool get isDerived =>
      threshold != null &&
      maxSide != null &&
      minArea != null &&
      unclipRatio != null &&
      boxMinScore != null;
}

/// Explicit orientation decision for a tier. Never implicitly inherited from
/// `kylin_cls`.
class OrientationCapability {
  const OrientationCapability({
    required this.capability,
    this.module,
    this.reason,
  });

  final bool capability;
  final String? module;
  final String? reason;
}

/// A registered on-device model generation/tier.
class ModelProfile {
  const ModelProfile({
    required this.profileId,
    required this.ppOcrMajor,
    required this.tier,
    required this.paramsMillions,
    required this.languageCount,
    required this.supportsJapanese,
    required this.decoder,
    required this.trainingDecoder,
    required this.det,
    required this.rec,
    required this.dictionary,
    required this.dictionaryCharCount,
    required this.detPostprocess,
    required this.orientation,
    required this.availability,
    required this.constantsStatus,
    required this.constantsReason,
    this.skipReason,
  });

  final String profileId;
  final String ppOcrMajor;
  final String tier;
  final double paramsMillions;
  final int languageCount;
  final bool supportsJapanese;
  final String decoder;
  final String trainingDecoder;
  final ModelAssetPin det;
  final ModelAssetPin rec;
  final ModelAssetPin dictionary;
  final int? dictionaryCharCount;
  final DetPostprocessConstants detPostprocess;
  final OrientationCapability orientation;
  final ModelProfileAvailability availability;
  final ModelConstantsStatus constantsStatus;
  final String constantsReason;
  final String? skipReason;

  List<ModelAssetPin> get assetPins => <ModelAssetPin>[det, rec, dictionary];
}

/// Reason shared by all three tiers: the official PP-OCRv6 documentation does
/// not publish ONNX artifacts for the SDK's mobile targets, and the documented
/// deployment path is PaddleX/Paddle inference on desktop.
const String v6AssetGapReason =
    'The official PP-OCRv6 documentation does not list ONNX artifacts for iOS, '
    'Android or HarmonyOS, and publishes no ONNX asset or dictionary filename '
    'for any tier; the documented deployment path is PaddleX/Paddle inference '
    '(Windows/Linux/macOS). The tier is declared SKIP-with-reason rather than '
    'assumed, and there is no silent fallback to another tier or to v4.';

const String _v6ConstantsReason =
    'No obtainable v6 ONNX asset exists to derive or verify per-tier constants. '
    'The shipped C++ constants remain PP-OCRv4-specific and are kept read-only '
    'as the legacy migration baseline.';

const OrientationCapability _v6Orientation = OrientationCapability(
  capability: false,
  reason:
      'Orientation is a separate optional module in v6 (PP-LCNet_x1_0_doc_ori for '
      '0/90/180/270, PP-LCNet_x0_25/x1_0_textline_ori for 0/180, and UVDoc), '
      'default OFF, and no v6 orientation module is documented as an obtainable '
      'asset for the SDK targets. The v2.0-mobile kylin_cls model is not inherited.',
);

const ModelProfile v6Tiny = ModelProfile(
  profileId: 'v6_tiny',
  ppOcrMajor: 'v6',
  tier: 'tiny',
  paramsMillions: 1.5,
  languageCount: 49,
  supportsJapanese: false,
  decoder: 'CTCHead',
  trainingDecoder: 'NRTRHead',
  det: ModelAssetPin(stage: 'det'),
  rec: ModelAssetPin(stage: 'rec'),
  dictionary: ModelAssetPin(stage: 'dict'),
  dictionaryCharCount: null,
  detPostprocess: DetPostprocessConstants(),
  orientation: _v6Orientation,
  availability: ModelProfileAvailability.skipWithReason,
  constantsStatus: ModelConstantsStatus.notDerived,
  constantsReason: _v6ConstantsReason,
  skipReason: v6AssetGapReason,
);

const ModelProfile v6Small = ModelProfile(
  profileId: 'v6_small',
  ppOcrMajor: 'v6',
  tier: 'small',
  paramsMillions: 7.7,
  languageCount: 50,
  supportsJapanese: true,
  decoder: 'CTCHead',
  trainingDecoder: 'NRTRHead',
  det: ModelAssetPin(stage: 'det'),
  rec: ModelAssetPin(stage: 'rec'),
  dictionary: ModelAssetPin(stage: 'dict'),
  dictionaryCharCount: null,
  detPostprocess: DetPostprocessConstants(),
  orientation: _v6Orientation,
  availability: ModelProfileAvailability.skipWithReason,
  constantsStatus: ModelConstantsStatus.notDerived,
  constantsReason: _v6ConstantsReason,
  skipReason: v6AssetGapReason,
);

const ModelProfile v6Medium = ModelProfile(
  profileId: 'v6_medium',
  ppOcrMajor: 'v6',
  tier: 'medium',
  paramsMillions: 34.5,
  languageCount: 50,
  supportsJapanese: true,
  decoder: 'CTCHead',
  trainingDecoder: 'NRTRHead',
  det: ModelAssetPin(stage: 'det'),
  rec: ModelAssetPin(stage: 'rec'),
  dictionary: ModelAssetPin(stage: 'dict'),
  dictionaryCharCount: null,
  detPostprocess: DetPostprocessConstants(),
  orientation: _v6Orientation,
  availability: ModelProfileAvailability.skipWithReason,
  constantsStatus: ModelConstantsStatus.notDerived,
  constantsReason: _v6ConstantsReason,
  skipReason: v6AssetGapReason,
);

/// The exact set of registered profiles: three PP-OCRv6 tiers, no v5 slot and
/// no v4 slim/lite profile.
class ModelProfileRegistry {
  const ModelProfileRegistry(this.profiles);

  final List<ModelProfile> profiles;

  static const ModelProfileRegistry standard = ModelProfileRegistry(
    <ModelProfile>[v6Tiny, v6Small, v6Medium],
  );

  ModelProfile? byId(String profileId) {
    for (final profile in profiles) {
      if (profile.profileId == profileId) return profile;
    }
    return null;
  }
}

/// Thrown when a model directory cannot be resolved to a loadable profile.
class ModelProfileException implements Exception {
  ModelProfileException(this.message);

  final String message;

  @override
  String toString() => 'ModelProfileException: $message';
}

class ResolvedModelProfile {
  const ResolvedModelProfile({
    required this.profile,
    required this.modelDir,
    required this.filePaths,
  });

  final ModelProfile profile;
  final String modelDir;

  /// Stage (`det`, `rec`, `dict`) to absolute file path.
  final Map<String, String> filePaths;
}

/// Resolves a `models.manifest` in a model directory to one registered profile.
class ModelProfileResolver {
  ModelProfileResolver({
    this.registry = ModelProfileRegistry.standard,
    this.manifestFileName = 'models.manifest',
  });

  final ModelProfileRegistry registry;
  final String manifestFileName;

  Future<ResolvedModelProfile> resolve(String modelDir) async {
    final manifestFile = File('$modelDir/$manifestFileName');
    if (!await manifestFile.exists()) {
      throw ModelProfileException(
        'no $manifestFileName in "$modelDir"; a model profile cannot be '
        'resolved and the legacy PP-OCRv4 baseline is not used as a fallback',
      );
    }

    Map<String, dynamic> manifest;
    try {
      final decoded = jsonDecode(await manifestFile.readAsString());
      if (decoded is! Map<String, dynamic>) {
        throw const FormatException('top-level JSON value must be an object');
      }
      manifest = decoded;
    } on FormatException catch (error) {
      throw ModelProfileException(
        'invalid $manifestFileName in "$modelDir": ${error.message}',
      );
    }

    final profileId = manifest['profile_id'];
    if (profileId is! String || profileId.isEmpty) {
      throw ModelProfileException(
        '$manifestFileName in "$modelDir" has no "profile_id"',
      );
    }

    final profile = registry.byId(profileId);
    if (profile == null) {
      final known = registry.profiles.map((p) => p.profileId).join(', ');
      throw ModelProfileException(
        'unknown model profile "$profileId"; registered profiles: $known',
      );
    }

    if (profile.availability == ModelProfileAvailability.skipWithReason) {
      throw ModelProfileException(
        'model profile "$profileId" is SKIP-with-reason: ${profile.skipReason}',
      );
    }

    for (final pin in profile.assetPins) {
      if (!pin.pinned) {
        throw ModelProfileException(
          'model profile "$profileId" is available but its ${pin.stage} '
          'asset is not pinned (file name and SHA-256 are required)',
        );
      }
    }

    if (profile.constantsStatus != ModelConstantsStatus.derived ||
        !profile.detPostprocess.isDerived ||
        profile.dictionaryCharCount == null) {
      throw ModelProfileException(
        'model profile "$profileId" is available but its per-tier preprocessing '
        'constants and dictionary are not derived; refusing to apply '
        'PP-OCRv4-derived defaults',
      );
    }

    final manifestFiles = manifest['files'];
    final filePaths = <String, String>{};
    for (final pin in profile.assetPins) {
      final name = manifestFiles is Map && manifestFiles[pin.stage] is String
          ? manifestFiles[pin.stage] as String
          : pin.fileName!;
      final path = '$modelDir/$name';
      final file = File(path);
      if (!await file.exists()) {
        throw ModelProfileException(
          'model profile "$profileId" expects ${pin.stage} asset "$path"',
        );
      }
      final digest = crypto.sha256.convert(await file.readAsBytes()).toString();
      if (digest != pin.sha256) {
        throw ModelProfileException(
          'model profile "$profileId" ${pin.stage} SHA-256 mismatch: '
          'expected ${pin.sha256}, got $digest',
        );
      }
      filePaths[pin.stage] = path;
    }

    return ResolvedModelProfile(
      profile: profile,
      modelDir: modelDir,
      filePaths: filePaths,
    );
  }
}
