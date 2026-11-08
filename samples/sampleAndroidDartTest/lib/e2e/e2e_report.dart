// The cross-language E2E report contract (`kylinocr-e2e/v1`).
//
// Every language sample writes the same JSON shape so the Python harness can
// compare measurements against `test/e2e/golden.json` without knowing the
// language. The sample is the RUNNER, not the oracle: it reports what it
// measured.
import 'dart:convert';
import 'dart:io';

/// One case outcome. [detail] keys are fixed by `golden.json` and must stay
/// aligned with the cpp sample — do not add language-specific extras.
class E2ECaseResult {
  E2ECaseResult({
    required this.id,
    required this.name,
    required this.pass,
    required this.detail,
    this.error = '',
  });

  final String id;
  final String name;
  final bool pass;
  final Map<String, Object?> detail;
  final String error;

  String get status => pass ? 'pass' : 'fail';

  Map<String, Object?> toJson() => <String, Object?>{
        'id': id,
        'name': name,
        'status': status,
        'detail': detail,
        'error': error,
      };
}

/// The whole report. `skipped` is always 0: this sample reports every case it
/// owns with a measured pass/fail, never `na`.
class E2EReport {
  E2EReport({
    required this.cases,
    required this.coreSha256,
    this.coreName = 'libkylin_ocr.so',
    this.platform = 'android-arm64',
  });

  final List<E2ECaseResult> cases;
  final String coreName;
  final String coreSha256;

  /// The Android sample is an arm64-v8a-only build (see
  /// `android/app/build.gradle.kts`), so the platform label is fixed.
  final String platform;

  int get total => cases.length;
  int get passed => cases.where((c) => c.pass).length;
  int get failed => total - passed;
  int get skipped => 0;

  Map<String, Object?> toJson() => <String, Object?>{
        'schema': 'kylinocr-e2e/v1',
        'lang': 'dart',
        'sample': 'sampleAndroidDartTest',
        'artifact': <String, Object?>{
          'core': coreName,
          'sha256': coreSha256,
        },
        'platform': platform,
        'cases': <Object?>[for (final c in cases) c.toJson()],
        'summary': <String, Object?>{
          'total': total,
          'passed': passed,
          'failed': failed,
          'skipped': skipped,
        },
      };

  String encode() => const JsonEncoder.withIndent('  ').convert(toJson());
}

/// Writes the report into the app's cache directory and returns its path.
Future<String> writeE2EReport(
  E2EReport report, {
  Directory? directory,
  String fileName = 'kylinocr-e2e-dart-android.json',
}) async {
  final dir = directory ?? Directory.systemTemp;
  final file = File('${dir.path}${Platform.pathSeparator}$fileName');
  await file.parent.create(recursive: true);
  await file.writeAsString(report.encode(), encoding: utf8, flush: true);
  return file.path;
}
