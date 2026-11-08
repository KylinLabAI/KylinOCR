// sampleAndroidDartTest — minimal Flutter UI for the on-device E2E run.
//
// The UI is deliberately thin: it stages the bundled models/fixtures into the
// app cache dir, runs the case engine off the UI isolate, writes the
// `kylinocr-e2e/v1` report and prints it on stdout, then lists every case.
import 'dart:isolate';

import 'package:flutter/material.dart';

import 'e2e/e2e_assets.dart';
import 'e2e/e2e_cases.dart';
import 'e2e/e2e_report.dart';

/// Optional directory holding the arm64 core libraries (`libkylin_ocr.so` …).
/// Pass it with `--dart-define=KYLIN_E2E_LIB_DIR=/path/on/device`.
const String _libDir = String.fromEnvironment('KYLIN_E2E_LIB_DIR');

void main() {
  runApp(const E2ESampleApp());
}

class E2ESampleApp extends StatelessWidget {
  const E2ESampleApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'KylinOCR E2E',
      theme: ThemeData(colorSchemeSeed: Colors.teal, useMaterial3: true),
      home: const E2EHomePage(),
    );
  }
}

class E2EHomePage extends StatefulWidget {
  const E2EHomePage({super.key});

  @override
  State<E2EHomePage> createState() => _E2EHomePageState();
}

class _E2EHomePageState extends State<E2EHomePage> {
  bool _running = false;
  List<E2ECaseResult> _cases = const <E2ECaseResult>[];
  String? _reportPath;
  String? _error;

  Future<void> _run() async {
    setState(() {
      _running = true;
      _cases = const <E2ECaseResult>[];
      _reportPath = null;
      _error = null;
    });
    try {
      final assets = await stageBundledE2EAssets();
      if (assets == null) {
        throw StateError('assets/models and assets/fixtures are not staged — '
            'run ./run.sh (or copy the models/fixtures into assets/)');
      }
      final config = E2EConfig(
        fixturesDir: assets.fixturesDir,
        modelsDir: assets.modelsDir,
        libDir: _libDir,
      );
      final report = await Isolate.run(() => runE2ECases(config));
      final path = await writeE2EReport(report);
      // The harness reads stdout; the JSON is also written to the cache dir.
      print(report.encode());
      if (!mounted) return;
      setState(() {
        _cases = report.cases;
        _reportPath = path;
      });
    } on Object catch (error) {
      if (!mounted) return;
      setState(() {
        _error = '$error';
      });
    } finally {
      if (mounted) {
        setState(() {
          _running = false;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final passed = _cases.where((c) => c.pass).length;
    return Scaffold(
      appBar: AppBar(title: const Text('KylinOCR Android E2E')),
      body: SafeArea(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            Padding(
              padding: const EdgeInsets.all(16),
              child: Row(
                children: <Widget>[
                  FilledButton.icon(
                    onPressed: _running ? null : _run,
                    icon: const Icon(Icons.play_arrow),
                    label: Text(_running ? 'Running…' : 'Run E2E'),
                  ),
                  const SizedBox(width: 12),
                  if (_running) const SizedBox(
                    width: 18,
                    height: 18,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  ),
                ],
              ),
            ),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 16),
                child: Text(
                  _error!,
                  style: TextStyle(color: theme.colorScheme.error),
                ),
              ),
            if (_cases.isNotEmpty)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 16),
                child: Text(
                  '$passed/${_cases.length} cases passed'
                  '${_reportPath == null ? '' : ' · report: $_reportPath'}',
                  style: theme.textTheme.titleSmall,
                ),
              ),
            const Divider(height: 24),
            Expanded(
              child: _cases.isEmpty
                  ? Center(
                      child: Padding(
                        padding: const EdgeInsets.all(24),
                        child: Text(
                          _running
                              ? 'Running the 13 Dart E2E cases…'
                              : 'Tap "Run E2E" to exercise the Dart wrapper '
                                  'against the local core.',
                          textAlign: TextAlign.center,
                          style: theme.textTheme.bodyMedium,
                        ),
                      ),
                    )
                  : ListView.separated(
                      itemCount: _cases.length,
                      separatorBuilder: (_, __) => const Divider(height: 1),
                      itemBuilder: (context, index) {
                        final result = _cases[index];
                        final colour = result.pass
                            ? Colors.green.shade700
                            : Colors.red.shade700;
                        return ListTile(
                          leading: Text(
                            result.id,
                            style: theme.textTheme.labelLarge
                                ?.copyWith(fontWeight: FontWeight.bold),
                          ),
                          title: Text(result.name),
                          subtitle: result.error.isEmpty
                              ? null
                              : Text(
                                  result.error,
                                  style: TextStyle(color: colour),
                                ),
                          trailing: Text(
                            result.status.toUpperCase(),
                            style: theme.textTheme.labelLarge?.copyWith(
                              color: colour,
                              fontWeight: FontWeight.bold,
                            ),
                          ),
                        );
                      },
                    ),
            ),
          ],
        ),
      ),
    );
  }
}
