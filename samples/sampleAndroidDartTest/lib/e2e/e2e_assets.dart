// Stages the bundled E2E assets (models + fixtures) into a writable directory.
//
// Native FFI cannot open a Flutter asset by key, so everything is extracted to
// the app cache dir (`Directory.systemTemp`) before the case engine runs. The
// runner itself only ever sees plain directories, which keeps it identical to
// the desktop samples.
import 'dart:io';

import 'package:flutter/services.dart';

/// Where the staged model/fixture trees live on the device.
class StagedE2EAssets {
  const StagedE2EAssets({required this.fixturesDir, required this.modelsDir});

  final String fixturesDir;
  final String modelsDir;
}

const String _modelPrefix = 'assets/models/';
const String _fixturePrefix = 'assets/fixtures/';

/// Extracts every `assets/models/...` and `assets/fixtures/...` entry to
/// `<cache>/kylinocr-e2e/{models,fixtures}`.
///
/// Returns null when neither tree carries real files (the directories are
/// declared in `pubspec.yaml` but `run.sh`/the build step has not copied the
/// binaries in yet). Nothing is downloaded and nothing is committed.
Future<StagedE2EAssets?> stageBundledE2EAssets({Directory? target}) async {
  final manifest = await AssetManifest.loadFromAssetBundle(rootBundle);
  final models = <String>[];
  final fixtures = <String>[];
  for (final key in manifest.listAssets()) {
    if (key.endsWith('.gitkeep')) continue;
    if (key.startsWith(_modelPrefix)) {
      models.add(key);
    } else if (key.startsWith(_fixturePrefix)) {
      fixtures.add(key);
    }
  }
  if (models.isEmpty || fixtures.isEmpty) return null;

  final root = target ??
      Directory(
          '${Directory.systemTemp.path}${Platform.pathSeparator}kylinocr-e2e');
  final modelsDir = Directory(
      '${root.path}${Platform.pathSeparator}models');
  final fixturesDir = Directory(
      '${root.path}${Platform.pathSeparator}fixtures');

  final modelCount = await _extract(models, _modelPrefix, modelsDir);
  final fixtureCount = await _extract(fixtures, _fixturePrefix, fixturesDir);
  if (modelCount == 0 || fixtureCount == 0) return null;

  return StagedE2EAssets(
    fixturesDir: fixturesDir.path,
    modelsDir: modelsDir.path,
  );
}

Future<int> _extract(
    List<String> keys, String prefix, Directory destination) async {
  var written = 0;
  for (final key in keys) {
    final relative = key.substring(prefix.length);
    if (relative.isEmpty) continue;
    final ByteData data = await rootBundle.load(key);
    final file = File('${destination.path}${Platform.pathSeparator}'
        '${relative.replaceAll('/', Platform.pathSeparator)}');
    await file.parent.create(recursive: true);
    await file.writeAsBytes(
      data.buffer.asUint8List(data.offsetInBytes, data.lengthInBytes),
      flush: false,
    );
    written++;
  }
  return written;
}
