/// Native model plugin contract for the wrapper / native-core boundary.
///
/// The public C ABI is unchanged: `kylin_*_create` keeps taking caller-supplied
/// asset paths and `kylin_ocr_recognize` keeps taking only a handle, pixels and
/// an output buffer. A [NativeModelPlugin] describes those assets, the
/// preprocessing constants the native core must apply to them, and the
/// capabilities the resulting recognizer honestly declares. Resolution happens
/// here, outside the ABI, and is selected at build time only — never switched
/// at runtime and never silently replaced by another plugin.
library;

/// Lifecycle status declared by a plugin, independent of its resolved result.
enum ModelProfileStatus {
  /// Assets are pinned and the plugin can be resolved.
  available,

  /// The generation is declared, but no obtainable/pinned assets exist yet.
  declaredWeightsMissing,

  /// Registration example only; it owns no inference backend.
  exampleOnly,
}

/// Capability declaration for one plugin. Undocumented capabilities are
/// `false` / empty — they are never inherited from another plugin and never
/// inferred from a model name.
class ModelCapabilities {
  final bool hasBbox;
  final bool hasConfidence;
  final bool hasReadingOrder;
  final bool supportsTables;
  final bool supportsPdf;
  final int maxImageBytes;
  final int maxImageSidePx;
  final List<String> orientationModes;
  final bool isOffline;
  final String vendorModelId;

  const ModelCapabilities({
    this.hasBbox = false,
    this.hasConfidence = false,
    this.hasReadingOrder = false,
    this.supportsTables = false,
    this.supportsPdf = false,
    this.maxImageBytes = 0,
    this.maxImageSidePx = 0,
    this.orientationModes = const <String>[],
    this.isOffline = true,
    this.vendorModelId = '',
  });

  Map<String, Object?> toJson() => <String, Object?>{
        'hasBbox': hasBbox,
        'hasConfidence': hasConfidence,
        'hasReadingOrder': hasReadingOrder,
        'supportsTables': supportsTables,
        'supportsPdf': supportsPdf,
        'maxImageBytes': maxImageBytes,
        'maxImageSidePx': maxImageSidePx,
        'orientationModes': orientationModes,
        'isOffline': isOffline,
        'vendorModelId': vendorModelId,
      };
}

/// One stage asset (`det`, `rec`, `cls` or `dict`). `filename` is relative to
/// the model root; `sha256` is the build-time pin. Both stay nullable so an
/// unobtainable tier can be declared without a fake hash or a placeholder file.
class ModelStageAsset {
  final String id;
  final String? filename;
  final String? sha256;
  final int? bytes;

  const ModelStageAsset({
    required this.id,
    this.filename,
    this.sha256,
    this.bytes,
  });

  static final RegExp _sha256Pattern = RegExp(r'^[0-9a-fA-F]{64}$');

  bool get isPinned =>
      filename != null &&
      filename!.isNotEmpty &&
      sha256 != null &&
      _sha256Pattern.hasMatch(sha256!);

  Map<String, Object?> toJson() => <String, Object?>{
        'id': id,
        'filename': filename,
        'sha256': sha256,
        'bytes': bytes,
      };
}

/// Preprocessing / postprocessing constants the native core applies to a
/// plugin's assets. `status` is `verified-against-core` only when the values
/// were derived and checked against the C++ sources; otherwise it is
/// `notDerived` and `values` is empty.
class ModelPreprocessConstants {
  final String status;
  final Map<String, Object?> values;

  const ModelPreprocessConstants(this.status, this.values);

  bool get isDerived =>
      status == 'verified-against-core' ||
      status == 'verified-against-official-config';

  Map<String, Object?> toJson() => <String, Object?>{
        'status': status,
        'values': values,
      };
}

/// A registered native OCR model, one independent plugin per generation/tier.
class NativeModelPlugin {
  final String id;
  final int ppOcrMajor;
  final String generation;
  final String? tier;
  final List<String> platformFamilies;
  final ModelProfileStatus status;
  final String? skipReason;
  final List<ModelStageAsset> assets;
  final ModelPreprocessConstants preprocess;
  final String decoder;
  final String? dictionary;
  final int? charCount;
  final String languageCoverage;
  final int? payloadBytes;
  final ModelCapabilities capabilities;

  const NativeModelPlugin({
    required this.id,
    required this.ppOcrMajor,
    required this.generation,
    this.tier,
    required this.platformFamilies,
    required this.status,
    this.skipReason,
    required this.assets,
    required this.preprocess,
    required this.decoder,
    this.dictionary,
    this.charCount,
    required this.languageCoverage,
    this.payloadBytes,
    required this.capabilities,
  });

  bool supportsPlatform(String family) => platformFamilies.contains(family);

  Map<String, Object?> toJson() => <String, Object?>{
        'id': id,
        'ppOcrMajor': ppOcrMajor,
        'generation': generation,
        'tier': tier,
        'platformFamilies': platformFamilies,
        'status': status.name,
        'skipReason': skipReason,
        'assets': assets.map((ModelStageAsset a) => a.toJson()).toList(),
        'preprocess': preprocess.toJson(),
        'decoder': decoder,
        'dictionary': dictionary,
        'charCount': charCount,
        'languageCoverage': languageCoverage,
        'payloadBytes': payloadBytes,
        'capabilities': capabilities.toJson(),
      };
}

/// The outcome of resolving one plugin for one model root and platform family.
/// An unavailable result always carries a `SKIP-with-reason:` string and an
/// empty [assetPaths]; it never falls back to another plugin.
class ModelResolution {
  final String pluginId;
  final bool available;
  final String? reason;
  final Map<String, String> assetPaths;
  final ModelCapabilities? capabilities;

  const ModelResolution._({
    required this.pluginId,
    required this.available,
    this.reason,
    this.assetPaths = const <String, String>{},
    this.capabilities,
  });

  factory ModelResolution.unavailable(String pluginId, String reason) {
    return ModelResolution._(
      pluginId: pluginId,
      available: false,
      reason: reason.startsWith('SKIP-with-reason: ')
          ? reason
          : 'SKIP-with-reason: $reason',
    );
  }

  factory ModelResolution.ready(NativeModelPlugin plugin, String modelRoot) {
    return ModelResolution._(
      pluginId: plugin.id,
      available: true,
      assetPaths: <String, String>{
        for (final ModelStageAsset asset in plugin.assets)
          asset.id: '$modelRoot/${asset.filename}',
      },
      capabilities: plugin.capabilities,
    );
  }

  Map<String, Object?> toJson() => <String, Object?>{
        'pluginId': pluginId,
        'available': available,
        'reason': reason,
        'assetPaths': assetPaths,
        'capabilities': capabilities?.toJson(),
      };
}

/// Registry of independent native model plugins.
///
/// Selection is fixed for the whole build by the `KYLIN_NATIVE_MODEL_PLUGIN`
/// Dart environment constant; `resolveSelected` is the only entry point a
/// consumer needs. Adding a model means registering another descriptor — no
/// consumer-facing interface and no C ABI change.
class NativeModelRegistry {
  static const String buildTimeSelectionKey = 'KYLIN_NATIVE_MODEL_PLUGIN';
  static const String defaultPluginId = 'ppocr-v6-small';

  final Map<String, NativeModelPlugin> _plugins;
  final String selectedId;

  NativeModelRegistry(
    Iterable<NativeModelPlugin> plugins, {
    String? selectedId,
  })  : _plugins = <String, NativeModelPlugin>{
          for (final NativeModelPlugin plugin in plugins) plugin.id: plugin,
        },
        selectedId = selectedId ??
            const String.fromEnvironment(
              buildTimeSelectionKey,
              defaultValue: defaultPluginId,
            );

  List<NativeModelPlugin> get plugins =>
      List<NativeModelPlugin>.unmodifiable(_plugins.values);

  NativeModelPlugin? find(String id) => _plugins[id];

  /// Resolve one plugin explicitly. Unknown ids, unsupported platform
  /// families, unpinned assets and declared-but-missing weights all produce
  /// an explicit skip; none is replaced by another plugin.
  ModelResolution resolve(
    String id, {
    required String modelRoot,
    required String platformFamily,
  }) {
    final NativeModelPlugin? plugin = _plugins[id];
    if (plugin == null) {
      return ModelResolution.unavailable(id, "plugin '$id' is not registered");
    }
    if (!plugin.supportsPlatform(platformFamily)) {
      return ModelResolution.unavailable(
        id,
        "plugin '$id' has no $platformFamily assets; it is ${plugin.generation}-first",
      );
    }
    switch (plugin.status) {
      case ModelProfileStatus.declaredWeightsMissing:
        return ModelResolution.unavailable(
          id,
          plugin.skipReason ?? "plugin '$id' has no pinned assets",
        );
      case ModelProfileStatus.exampleOnly:
        return ModelResolution.unavailable(
          id,
          plugin.skipReason ?? "plugin '$id' is an example, not an engine",
        );
      case ModelProfileStatus.available:
        break;
    }
    if (!plugin.preprocess.isDerived) {
      return ModelResolution.unavailable(
        id,
        "plugin '$id' preprocessing constants are not derived",
      );
    }
    final List<String> unpinned = plugin.assets
        .where((ModelStageAsset asset) => !asset.isPinned)
        .map((ModelStageAsset asset) => asset.id)
        .toList();
    if (unpinned.isNotEmpty) {
      return ModelResolution.unavailable(
        id,
        "plugin '$id' has unpinned stages $unpinned",
      );
    }
    return ModelResolution.ready(plugin, modelRoot);
  }

  /// Resolve the build-time-selected plugin. This never consults another
  /// plugin when the selected one is unavailable.
  ModelResolution resolveSelected({
    required String modelRoot,
    required String platformFamily,
  }) =>
      resolve(
        selectedId,
        modelRoot: modelRoot,
        platformFamily: platformFamily,
      );
}
