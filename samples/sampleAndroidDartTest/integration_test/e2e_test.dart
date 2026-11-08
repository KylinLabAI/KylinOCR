// On-device integration test: runs all 13 Dart-owned E2E cases and writes the
// `kylinocr-e2e/v1` report into the app cache dir, printing its path.
//
// Prerequisite: `assets/models` and `assets/fixtures` must be staged (run.sh
// copies them) and the arm64 core libraries must be reachable through
// `--dart-define=KYLIN_E2E_LIB_DIR=...` (or the platform loader).
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:sample_android_dart_test/e2e/e2e_assets.dart';
import 'package:sample_android_dart_test/e2e/e2e_cases.dart';
import 'package:sample_android_dart_test/e2e/e2e_report.dart';

const String _libDir = String.fromEnvironment('KYLIN_E2E_LIB_DIR');

const Set<String> _expectedCases = <String>{
  'C01', 'C02', 'C03', 'C04', 'C05', 'C06', 'C07', 'C08',
  'C10', 'C11', 'C12', 'C17', 'C18',
};

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('all 13 Dart E2E cases pass on-device', (tester) async {
    final assets = await stageBundledE2EAssets();
    expect(
      assets,
      isNotNull,
      reason: 'assets/models and assets/fixtures are not staged — run ./run.sh',
    );
    final staged = assets!;

    final report = await runE2ECases(E2EConfig(
      fixturesDir: staged.fixturesDir,
      modelsDir: staged.modelsDir,
      libDir: _libDir,
    ));
    final path = await writeE2EReport(report);
    print('KylinOCR E2E report: $path');
    print(report.encode());

    expect(report.total, 13, reason: 'every Dart-owned case must be reported');
    expect(
      report.cases.map((c) => c.id).toSet(),
      _expectedCases,
      reason: 'C09 is cpp-only and must never be reported by this sample',
    );
    expect(report.skipped, 0);
    expect(
      report.failed,
      0,
      reason: report.cases
          .where((c) => !c.pass)
          .map((c) => '${c.id} ${c.name}: ${c.error}')
          .join('\n'),
    );
  });
}
