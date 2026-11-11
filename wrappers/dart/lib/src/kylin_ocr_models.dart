import 'dart:io';

import 'package:flutter/services.dart';

/// Helper to make the bundled ONNX models usable from the native FFI core.
///
/// Flutter assets are read-only blobs inside the app bundle and **cannot** be
/// opened directly by `libkylin_ocr` — dart:ffi requires a real file system
/// path. The models declared in `pubspec.yaml` (`assets/models/`) are therefore
/// copied into a writable directory (e.g. `getApplicationSupportDirectory`)
/// and that directory is passed as [LocalAiOcrProvider.modelDir].
class KylinOcrModels {
  /// Model filenames expected under `assets/models/`, kept in sync with the
  /// `models/` payload of the `kylinocr-<ver>-data-any.tar.gz` Release asset.
  /// The models are NOT bundled by the build (one release ships them once in
  /// that package, not once per language); the consuming app stages them into
  /// `assets/models/` itself.
  static const List<String> assetNames = [
    'ch_PP-OCRv4_det_infer.onnx',
    'ch_PP-OCRv4_rec_infer.onnx',
    'ppocr_keys_v1.txt',
    'ch_ppocr_mobile_v2.0_cls.onnx',
  ];

  /// Asset prefix Flutter uses for a package's bundled assets.
  static const String assetBase = 'packages/kylin_ocr/assets/models/';

  /// Copies every bundled model into [targetDir] (idempotent — existing files
  /// are skipped so repeated calls are cheap) and returns [targetDir].
  ///
  /// The returned path can be passed directly to
  /// `LocalAiOcrProvider(modelDir: ...)`. [targetDir] must be a writable
  /// directory the calling app controls (not the read-only asset bundle).
  static Future<String> ensure(String targetDir) async {
    final dir = Directory(targetDir);
    if (!await dir.exists()) {
      await dir.create(recursive: true);
    }
    for (final name in assetNames) {
      final dest = File('$targetDir/$name');
      if (await dest.exists()) continue;
      final data = await rootBundle.load('$assetBase$name');
      await dest.writeAsBytes(
        data.buffer.asUint8List(data.offsetInBytes, data.lengthInBytes),
      );
    }
    return targetDir;
  }
}
