// lib/main.dart — dart_with_wrapper demo.
//
// Demonstrates the high-level `OcrEngine` facade from package:kylin_ocr — the
// opposite of examples/dart_with_core, which drives the C ABI directly.
//
// `OcrEngine` is a black box: it picks a provider from `OcrConfig` and falls
// back automatically when the preferred one fails. The real providers delegate
// to the OS (SystemOcrProvider), a remote endpoint (CloudOcrProvider) or a
// bundled model (LocalAiOcrProvider), so they need a device or network. For a
// self-contained walkthrough that runs anywhere (a device via `flutter run`,
// or headless via `flutter test`) this demo injects deterministic mock
// providers, showing the facade's selection -> fallback -> confidence-filter
// contract without any native platform.
library;

import 'package:flutter/material.dart';
import 'package:kylin_ocr/kylin_ocr.dart';

/// A deterministic [OcrProvider] for the demo. Providers with
/// [succeeds] == false throw, simulating an unavailable provider that the
/// facade must skip via the fallback chain.
class _MockOcrProvider implements OcrProvider {
  _MockOcrProvider({
    required this.type,
    this.succeeds = true,
    this.blocks = const [],
  });

  @override
  final OcrEngineType type;

  final bool succeeds;
  final List<OcrTextBlock> blocks;

  @override
  Future<bool> isAvailable() async => succeeds;

  @override
  Future<List<OcrTextBlock>> recognize(String imagePath) async {
    if (!succeeds) {
      throw StateError('$type unavailable for "$imagePath"');
    }
    return blocks;
  }
}

/// Facade walkthrough shared by the app UI and the headless test.
///
/// - preferred = system, mocked to FAIL (e.g. no native channel registered);
/// - fallback  = local AI, mocked to return two blocks;
/// - minConfidence = 0.5, so the low-confidence "noise" block must be dropped.
///
/// Expected outcome: the facade skips the failed system provider, takes the
/// local-AI fallback, and returns exactly one block ("你好，KylinOCR", 0.92).
Future<List<OcrTextBlock>> runDemo() async {
  final engine = OcrEngine(
    config: const OcrConfig(
      preferred: OcrEngineType.system,
      fallback: [OcrEngineType.localAi],
      minConfidence: 0.5,
    ),
    providers: {
      OcrEngineType.system:
          _MockOcrProvider(type: OcrEngineType.system, succeeds: false),
      OcrEngineType.localAi: _MockOcrProvider(
        type: OcrEngineType.localAi,
        blocks: [
          OcrTextBlock(
            text: '你好，KylinOCR',
            bbox: const [0, 0, 100, 40],
            confidence: 0.92,
          ),
          OcrTextBlock(
            text: 'noise',
            bbox: const [0, 40, 50, 60],
            confidence: 0.30,
          ),
        ],
      ),
      OcrEngineType.cloud:
          _MockOcrProvider(type: OcrEngineType.cloud, succeeds: false),
    },
  );

  debugPrint('[dart_with_wrapper] engine.recognize(...) via OcrEngine facade');
  final blocks = await engine.recognize('demo.png');
  for (final b in blocks) {
    debugPrint('  ${b.text} (conf=${b.confidence.toStringAsFixed(2)})');
  }
  debugPrint('[dart_with_wrapper] ${blocks.length} block(s) after '
      'fallback + minConfidence filter');
  return blocks;
}

void main() => runApp(const DartWithWrapperDemo());

class DartWithWrapperDemo extends StatelessWidget {
  const DartWithWrapperDemo({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'dart_with_wrapper',
      theme: ThemeData(colorSchemeSeed: Colors.indigo),
      home: const _DemoPage(),
    );
  }
}

class _DemoPage extends StatefulWidget {
  const _DemoPage();

  @override
  State<_DemoPage> createState() => _DemoPageState();
}

class _DemoPageState extends State<_DemoPage> {
  List<OcrTextBlock>? _blocks;
  bool _running = false;

  Future<void> _run() async {
    setState(() => _running = true);
    final blocks = await runDemo();
    if (!mounted) return;
    setState(() {
      _blocks = blocks;
      _running = false;
    });
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('dart_with_wrapper — OcrEngine facade')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          const Text(
            'This demo drives package:kylin_ocr\'s OcrEngine facade '
            '(see examples/dart_with_core for the direct C ABI path). '
            'The default providers delegate to the OS / network; mock '
            'providers are injected here so the fallback + confidence filter '
            'is visible on any machine.',
          ),
          const SizedBox(height: 12),
          FilledButton.icon(
            onPressed: _running ? null : _run,
            icon: const Icon(Icons.text_fields),
            label: Text(_running ? 'Recognizing…' : 'Run recognition'),
          ),
          const SizedBox(height: 16),
          if (_blocks != null)
            ..._blocks!.map(
              (b) => Card(
                child: ListTile(
                  title: Text(b.text),
                  subtitle: Text(
                    'confidence ${b.confidence.toStringAsFixed(2)} · '
                    'bbox ${b.bbox.join(', ')}',
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }
}
