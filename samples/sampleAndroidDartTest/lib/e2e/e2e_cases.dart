// sampleAndroidDartTest — the on-device E2E case engine.
//
// Ported from `samples/sampleMacDartTest/bin/main.dart` (the canonical Dart
// case producers) with two Android-specific adjustments:
//   * the `detail` objects carry EXACTLY the keys `test/e2e/golden.json`
//     defines — no desktop-only extras;
//   * everything is loaded from explicit directories (fixtures/models/libs)
//     because Flutter assets are not visible to native FFI.
//
// No OCR or rotation logic lives here: cls/det/rec/ocr and rotate180 are all
// wrapper calls that end up in the native core.
import 'dart:convert';
import 'dart:ffi';
import 'dart:io';
import 'dart:isolate';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:ffi/ffi.dart';
import 'package:kylin_ocr/src/ffi/kylin_ocr_bindings.dart';

import 'e2e_report.dart';

const String _detModel = 'det/ch_PP-OCRv4_det_infer.onnx';
const String _recModel = 'rec/ch_PP-OCRv4_rec_infer.onnx';
const String _dictModel = 'rec/ppocr_keys_v1.txt';
const String _clsModel = 'cls/ch_ppocr_mobile_v2.0_cls.onnx';

/// Inputs for one run. All three directories must already exist on the device:
/// the UI/integration test stages bundled assets into the cache dir first.
class E2EConfig {
  const E2EConfig({
    required this.fixturesDir,
    required this.modelsDir,
    this.libDir = '',
    this.threads = 2,
  });

  final String fixturesDir;
  final String modelsDir;

  /// Directory holding `libkylin_ocr.so` and friends. Empty means "let the
  /// platform loader resolve the bare names" — run.sh stages those four
  /// prebuilt core libraries into the APK's lib/arm64-v8a/.
  final String libDir;
  final int threads;
}

class _Fixture {
  _Fixture(this.width, this.height, this.rgb);

  final int width;
  final int height;
  final Uint8List rgb;
}

class _OcrAggregate {
  int blocks = 0;
  String text = '';
  double accuracy = 0.0;
  double sequential = 0.0;
  double recall = 0.0;
  double avgConfidence = 0.0;
  bool hasLabel = false;
}

class _Context {
  _Context(this.config);

  final E2EConfig config;
  final Map<String, _Fixture> _fixtures = <String, _Fixture>{};

  _Fixture fixture(String name) {
    final cached = _fixtures[name];
    if (cached != null) return cached;
    final loaded = _loadFixture(_joinPath(config.fixturesDir, '$name.rgb'));
    _fixtures[name] = loaded;
    return loaded;
  }

  String modelPath(String relative) => _joinPath(config.modelsDir, relative);

  String labelPath(String fixtureName) =>
      _joinPath(config.fixturesDir, '$fixtureName.txt');

  DynamicLibrary openLibrary(String module) {
    final dir = config.libDir;
    if (dir.isNotEmpty) {
      final full = _joinPath(dir, _libraryFileName(module));
      if (File(full).existsSync()) return DynamicLibrary.open(full);
    }
    return DynamicLibrary.open(_libraryFileName(module));
  }

  String coreLibraryPath() =>
      _joinPath(config.libDir, _libraryFileName('kylin_ocr'));
}

// ---------------------------------------------------------------- helpers

String _joinPath(String base, String name) {
  if (base.isEmpty) return name;
  if (base.endsWith('/') || base.endsWith('\\')) return '$base$name';
  return '$base${Platform.pathSeparator}$name';
}

String _libraryFileName(String module) {
  return switch (Abi.current()) {
    Abi.windowsX64 => '$module.dll',
    Abi.macosX64 || Abi.macosArm64 || Abi.iosArm64 || Abi.iosX64 =>
      'lib$module.dylib',
    _ => 'lib$module.so',
  };
}

double _round4(double value) => (value * 10000).roundToDouble() / 10000;

String _sha256File(String path) {
  try {
    return sha256.convert(File(path).readAsBytesSync()).toString();
  } on Object {
    return '';
  }
}

// ---------------------------------------------------------------- UTF-8

bool _isIgnorable(int cp) {
  if (cp == 0x20 || cp == 0x09 || cp == 0x0A || cp == 0x0D) return true;
  const List<int> punctuation = <int>[
    0xFF0C, 0x3002, 0xFF1A, 0xFF1B, 0x3001, 0xFF08, 0xFF09, 0x28, 0x29,
    0x00B7, 0x2022, 0x25AA, 0x2E, 0x22, 0x27, 0x60, 0x2026, 0xFF0D, 0x2D,
    0x2014,
  ];
  for (final p in punctuation) {
    if (cp == p) return true;
  }
  return false;
}

List<int> _normalize(String text) {
  final out = <int>[];
  for (final cp in text.runes) {
    if (!_isIgnorable(cp)) out.add(cp);
  }
  return out;
}

double _charSetRecall(List<int> expected, List<int> actual) {
  if (expected.isEmpty) return 1.0;
  final expectedCounts = <int, int>{};
  final actualCounts = <int, int>{};
  for (final cp in expected) {
    expectedCounts[cp] = (expectedCounts[cp] ?? 0) + 1;
  }
  for (final cp in actual) {
    actualCounts[cp] = (actualCounts[cp] ?? 0) + 1;
  }
  var matched = 0;
  expectedCounts.forEach((cp, count) {
    final other = actualCounts[cp];
    if (other != null) matched += math.min(count, other);
  });
  return matched / expected.length.toDouble();
}

int _levenshtein(List<int> expected, List<int> actual) {
  final n = expected.length;
  final m = actual.length;
  if (n == 0) return m;
  if (m == 0) return n;
  var previous = List<int>.generate(m + 1, (j) => j);
  var current = List<int>.filled(m + 1, 0);
  for (var i = 1; i <= n; i++) {
    current[0] = i;
    for (var j = 1; j <= m; j++) {
      final substitution =
          previous[j - 1] + (expected[i - 1] == actual[j - 1] ? 0 : 1);
      final insertion = current[j - 1] + 1;
      final deletion = previous[j] + 1;
      current[j] = math.min(substitution, math.min(insertion, deletion));
    }
    final swap = previous;
    previous = current;
    current = swap;
  }
  return previous[m];
}

bool _utf8IsValid(Uint8List text) {
  var i = 0;
  while (i < text.length) {
    final lead = text[i];
    int need;
    if (lead < 0x80) {
      need = 0;
    } else if ((lead & 0xE0) == 0xC0) {
      need = 1;
    } else if ((lead & 0xF0) == 0xE0) {
      need = 2;
    } else if ((lead & 0xF8) == 0xF0) {
      need = 3;
    } else {
      return false;
    }
    if (i + need >= text.length && need > 0) return false;
    for (var k = 1; k <= need; k++) {
      if ((text[i + k] & 0xC0) != 0x80) return false;
    }
    i += need + 1;
  }
  return true;
}

// ---------------------------------------------------------------- fixtures

_Fixture _loadFixture(String path) {
  final bytes = File(path).readAsBytesSync();
  if (bytes.length < 8) {
    throw StateError('malformed fixture header: $path');
  }
  final header = ByteData.sublistView(bytes);
  final width = header.getInt32(0, Endian.little);
  final height = header.getInt32(4, Endian.little);
  if (width <= 0 || height <= 0) {
    throw StateError('malformed fixture header: $path');
  }
  final expected = width * height * 3;
  if (bytes.length < 8 + expected) {
    throw StateError('truncated fixture: $path');
  }
  return _Fixture(width, height, Uint8List.fromList(bytes.sublist(8, 8 + expected)));
}

String? _readTextFile(String path) {
  final file = File(path);
  if (!file.existsSync()) return null;
  return file.readAsStringSync();
}

// ---------------------------------------------------------------- native reads

int _int32At(Pointer<Uint8> base, int offset) =>
    (base + offset).cast<Int32>().value;

void _setInt32At(Pointer<Uint8> base, int offset, int value) {
  (base + offset).cast<Int32>().value = value;
}

double _floatAt(Pointer<Uint8> base, int offset) =>
    (base + offset).cast<Float>().value;

void _setFloatAt(Pointer<Uint8> base, int offset, double value) {
  (base + offset).cast<Float>().value = value;
}

Uint8List _readNulBytes(Pointer<Uint8> start, int capacity) {
  var length = 0;
  while (length < capacity && (start + length).value != 0) {
    length++;
  }
  final out = Uint8List(length);
  for (var i = 0; i < length; i++) {
    out[i] = (start + i).value;
  }
  return out;
}

bool _prefixEquals(Uint8List full, Uint8List prefix, int length) {
  if (full.length < length) return false;
  for (var i = 0; i < length; i++) {
    if (full[i] != prefix[i]) return false;
  }
  return true;
}

// ---------------------------------------------------------------- OCR helper

_OcrAggregate _runOcr(
  KylinOcrBindings bindings,
  Pointer<Void> engine,
  _Fixture fixture,
  int maxResults,
  String? labelPath,
) {
  final aggregate = _OcrAggregate();
  final results = calloc<Uint8>(KylinOcrResult.structBytes * maxResults);
  final countPtr = calloc<Int32>();
  try {
    final rc = bindings.recognize(engine, fixture.rgb, fixture.width,
        fixture.height, results.cast<Void>(), maxResults, countPtr);
    if (rc != 0) {
      aggregate.blocks = -1;
      return aggregate;
    }
    final count = countPtr.value;
    aggregate.blocks = count;
    final actual = <int>[];
    final text = StringBuffer();
    var confidenceSum = 0.0;
    for (var i = 0; i < count; i++) {
      final value =
          KylinOcrResult.fromPointer(results + i * KylinOcrResult.structBytes);
      if (text.isNotEmpty) text.write('\n');
      text.write(value.text);
      confidenceSum += value.confidence;
      actual.addAll(_normalize(value.text));
    }
    aggregate.text = text.toString();
    aggregate.avgConfidence = count > 0 ? confidenceSum / count : 0.0;

    final label = labelPath == null ? null : _readTextFile(labelPath);
    if (label != null) {
      aggregate.hasLabel = true;
      final expected = _normalize(label);
      aggregate.recall = _charSetRecall(expected, actual);
      final maxLen = math.max(expected.length, actual.length);
      aggregate.sequential = maxLen > 0
          ? 1.0 - _levenshtein(expected, actual) / maxLen.toDouble()
          : 1.0;
      aggregate.accuracy = math.max(aggregate.sequential, aggregate.recall);
    } else {
      aggregate.accuracy = 1.0;
      aggregate.sequential = 1.0;
      aggregate.recall = 1.0;
    }
    return aggregate;
  } finally {
    calloc.free(results);
    calloc.free(countPtr);
  }
}

// ---------------------------------------------------------------- cases

E2ECaseResult _caseC01(_Context ctx) {
  const id = 'C01';
  const name = 'load';
  final modules = <String, List<String>>{
    'kylin_cls': <String>[
      'kylin_cls_create',
      'kylin_cls_classify',
      'kylin_cls_destroy',
      'kylin_cls_last_error_message',
    ],
    'kylin_det': <String>[
      'kylin_det_create',
      'kylin_det_detect',
      'kylin_det_destroy',
      'kylin_det_last_error_message',
    ],
    'kylin_rec': <String>[
      'kylin_rec_create',
      'kylin_rec_recognize',
      'kylin_rec_destroy',
      'kylin_rec_last_error_message',
    ],
    'kylin_ocr': <String>[
      'kylin_ocr_create',
      'kylin_ocr_recognize',
      'kylin_ocr_destroy',
      'kylin_ocr_last_error_message',
      'kylin_image_rotate180',
    ],
  };

  var libraries = 0;
  var symbols = 0;
  final failures = <String>[];
  modules.forEach((module, names) {
    DynamicLibrary library;
    try {
      library = ctx.openLibrary(module);
    } on Object {
      failures.add('cannot load ${_libraryFileName(module)}');
      return;
    }
    libraries++;
    for (final symbol in names) {
      if (library.providesSymbol(symbol)) {
        symbols++;
      } else {
        failures.add('missing symbol $symbol in $module');
      }
    }
  });

  final pass = failures.isEmpty && libraries == 4;
  return E2ECaseResult(
    id: id,
    name: name,
    pass: pass,
    detail: <String, Object?>{
      'libraries': libraries,
      'symbols': symbols,
      'failures': failures,
    },
    error: pass
        ? ''
        : failures.isEmpty
            ? 'only $libraries libraries loaded'
            : failures.first,
  );
}

E2ECaseResult _caseCls(
  _Context ctx,
  KylinOcrBindings bindings, {
  required bool inverted,
}) {
  final id = inverted ? 'C03' : 'C02';
  final name = inverted ? 'cls inverted (180°)' : 'cls upright (0°)';
  final engine = bindings.createCls(ctx.modelPath(_clsModel));
  if (engine == null) {
    return E2ECaseResult(
      id: id,
      name: name,
      pass: false,
      detail: <String, Object?>{'orientation': -1},
      error: 'kylin_cls_create failed: ${bindings.clsLastError()}',
    );
  }
  try {
    final fixture = ctx.fixture(inverted ? 'page_cw180' : 'page');
    final orientation = bindings.classify(
          engine,
          fixture.rgb,
          fixture.width,
          fixture.height,
        ) ??
        -1;
    final expected = inverted ? 1 : 0;
    final pass = orientation == expected;
    return E2ECaseResult(
      id: id,
      name: name,
      pass: pass,
      detail: <String, Object?>{'orientation': orientation},
      error: pass ? '' : 'cls reported $orientation, expected $expected',
    );
  } finally {
    bindings.destroyCls(engine);
  }
}

E2ECaseResult _caseC04(_Context ctx, KylinOcrBindings bindings) {
  const id = 'C04';
  const name = 'det';
  final engine = bindings.createDet(ctx.modelPath(_detModel));
  if (engine == null) {
    return E2ECaseResult(
      id: id,
      name: name,
      pass: false,
      detail: <String, Object?>{'count': 0, 'minScore': 1.0, 'inBounds': true},
      error: 'kylin_det_create failed: ${bindings.detLastError()}',
    );
  }
  const maxBoxes = 256;
  final boxes = calloc<Uint8>(KylinTextBox.structBytes * maxBoxes);
  final countPtr = calloc<Int32>();
  try {
    final fixture = ctx.fixture('det');
    final rc = bindings.detect(engine, fixture.rgb, fixture.width,
        fixture.height, boxes.cast<Void>(), maxBoxes, countPtr);
    if (rc != 0) {
      return E2ECaseResult(
        id: id,
        name: name,
        pass: false,
        detail: <String, Object?>{'count': 0, 'minScore': 1.0, 'inBounds': true},
        error: 'kylin_det_detect failed: ${bindings.detLastError()}',
      );
    }
    final count = countPtr.value;
    var minScore = 1.0;
    var inBounds = true;
    for (var i = 0; i < count; i++) {
      final box = KylinTextBox.fromPointer(boxes + i * KylinTextBox.structBytes);
      minScore = math.min(minScore, box.score);
      for (var corner = 0; corner < 4; corner++) {
        if (box.x[corner] < 0 ||
            box.x[corner] > fixture.width ||
            box.y[corner] < 0 ||
            box.y[corner] > fixture.height) {
          inBounds = false;
        }
      }
    }
    final pass = count >= 1 && inBounds && minScore >= 0.5;
    return E2ECaseResult(
      id: id,
      name: name,
      pass: pass,
      detail: <String, Object?>{
        'count': count,
        'minScore': _round4(minScore),
        'inBounds': inBounds,
      },
      error: pass
          ? ''
          : 'det: count=$count minScore=${_round4(minScore)} '
              'inBounds=$inBounds',
    );
  } finally {
    bindings.destroyDet(engine);
    calloc.free(boxes);
    calloc.free(countPtr);
  }
}

E2ECaseResult _caseC05(_Context ctx, KylinOcrBindings bindings) {
  const id = 'C05';
  const name = 'rec';
  final engine = bindings.createRec(
      ctx.modelPath(_recModel), ctx.modelPath(_dictModel));
  if (engine == null) {
    return E2ECaseResult(
      id: id,
      name: name,
      pass: false,
      detail: <String, Object?>{'text': '', 'confidence': 0.0},
      error: 'kylin_rec_create failed: ${bindings.recLastError()}',
    );
  }
  const capacity = 1024;
  final buffer = calloc<Uint8>(capacity);
  final confidence = calloc<Float>();
  try {
    final fixture = ctx.fixture('line');
    final rc = bindings.recognizeLine(engine, fixture.rgb, fixture.width,
        fixture.height, buffer, capacity, confidence);
    if (rc != 0) {
      return E2ECaseResult(
        id: id,
        name: name,
        pass: false,
        detail: <String, Object?>{'text': '', 'confidence': 0.0},
        error: 'kylin_rec_recognize failed: ${bindings.recLastError()}',
      );
    }
    final text = utf8.decode(_readNulBytes(buffer, capacity));
    final pass = text.isNotEmpty && confidence.value >= 0.5;
    return E2ECaseResult(
      id: id,
      name: name,
      pass: pass,
      detail: <String, Object?>{
        'text': text,
        'confidence': _round4(confidence.value),
      },
      error: pass
          ? ''
          : 'rec: empty text or low confidence ${_round4(confidence.value)}',
    );
  } finally {
    bindings.destroyRec(engine);
    calloc.free(buffer);
    calloc.free(confidence);
  }
}

E2ECaseResult _caseC06(_Context ctx, KylinOcrBindings bindings) {
  const id = 'C06';
  const name = 'ocr';
  final engine = bindings.createOcr(ctx.modelPath(_detModel),
      ctx.modelPath(_recModel), ctx.modelPath(_dictModel));
  if (engine == null) {
    return E2ECaseResult(
      id: id,
      name: name,
      pass: false,
      detail: <String, Object?>{'fixtures': <Object?>[]},
      error: 'kylin_ocr_create failed: ${bindings.lastError()}',
    );
  }
  const inputs = <String>['det', 'page', 'mri'];
  final fixtures = <Map<String, Object?>>[];
  var ok = true;
  var firstError = '';
  try {
    for (final fixtureName in inputs) {
      final aggregate = _runOcr(bindings, engine, ctx.fixture(fixtureName), 256,
          ctx.labelPath(fixtureName));
      fixtures.add(<String, Object?>{
        'name': fixtureName,
        'result': <String, Object?>{
          'text': aggregate.text,
          'blocks': aggregate.blocks,
          'avgConfidence': _round4(aggregate.avgConfidence),
        },
      });
      if (aggregate.blocks < 1 ||
          aggregate.blocks > 256 ||
          aggregate.recall < 0.85 ||
          aggregate.sequential < 0.85) {
        ok = false;
        if (firstError.isEmpty) {
          firstError = '$fixtureName: blocks=${aggregate.blocks} '
              'recall=${_round4(aggregate.recall)} '
              'sequential=${_round4(aggregate.sequential)}';
        }
      }
    }
    return E2ECaseResult(
      id: id,
      name: name,
      pass: ok,
      detail: <String, Object?>{'fixtures': fixtures},
      error: ok ? '' : firstError,
    );
  } finally {
    bindings.destroyOcr(engine);
  }
}

E2ECaseResult _caseC07(_Context ctx, KylinOcrBindings bindings) {
  const id = 'C07';
  const name = 'rotate180';
  final source = ctx.fixture('upright');
  // Rotation is a wrapper call (backed by kylin_image_rotate180): this file
  // deliberately contains no pixel transform of its own.
  final rotated = bindings.rotate180(source.rgb, source.width, source.height);
  var matches = true;
  for (var y = 0; y < source.height && matches; y++) {
    for (var x = 0; x < source.width; x++) {
      final dst =
          ((source.height - 1 - y) * source.width + (source.width - 1 - x)) * 3;
      final from = (y * source.width + x) * 3;
      if (rotated[dst] != source.rgb[from] ||
          rotated[dst + 1] != source.rgb[from + 1] ||
          rotated[dst + 2] != source.rgb[from + 2]) {
        matches = false;
        break;
      }
    }
  }
  final doubleRotated =
      bindings.rotate180(rotated, source.width, source.height);
  var roundTrip = true;
  for (var i = 0; i < source.rgb.length; i++) {
    if (doubleRotated[i] != source.rgb[i]) {
      roundTrip = false;
      break;
    }
  }
  final pass = matches && roundTrip;
  return E2ECaseResult(
    id: id,
    name: name,
    pass: pass,
    detail: <String, Object?>{'bytes': source.rgb.length},
    error: pass ? '' : 'rotation does not match the reference transform',
  );
}

E2ECaseResult _caseC08(_Context ctx, KylinOcrBindings bindings) {
  const id = 'C08';
  const name = 'error path';
  final badDet = ctx.modelPath('does/not/exist_det.onnx');
  final badRec = ctx.modelPath('does/not/exist_rec.onnx');
  final badDict = ctx.modelPath('does/not/exist_dict.txt');
  final ocr = bindings.createOcr(badDet, badRec, badDict);
  final ocrError = bindings.lastError();
  final det = bindings.createDet(badDet);
  final detError = bindings.detLastError();
  final ocrRefused = ocr == null && ocrError.isNotEmpty;
  final detRefused = det == null && detError.isNotEmpty;
  final pass = ocrRefused && detRefused;
  return E2ECaseResult(
    id: id,
    name: name,
    pass: pass,
    detail: <String, Object?>{
      'ocrRefused': ocrRefused,
      'detRefused': detRefused,
    },
    error: pass ? '' : 'invalid model paths did not fail with a message',
  );
}

Future<E2ECaseResult> _caseC10(
    _Context ctx, KylinOcrBindings bindings) async {
  const id = 'C10';
  const name = 'concurrency';
  final fixture = ctx.fixture('page');
  final labelPath = ctx.labelPath('page');
  final threads = math.max(1, ctx.config.threads);

  final referenceEngine = bindings.createOcr(ctx.modelPath(_detModel),
      ctx.modelPath(_recModel), ctx.modelPath(_dictModel));
  if (referenceEngine == null) {
    return E2ECaseResult(
      id: id,
      name: name,
      pass: false,
      detail: <String, Object?>{'referenceBlocks': 0},
      error: 'reference engine creation failed',
    );
  }
  final reference =
      _runOcr(bindings, referenceEngine, fixture, 256, labelPath);
  bindings.destroyOcr(referenceEngine);

  const iterations = 10;
  final outcomes = await Future.wait(<Future<(bool, int, String)>>[
    for (var t = 0; t < threads; t++)
      Isolate.run(() => _workerBody(
            ctx.config.libDir,
            ctx.modelPath(_detModel),
            ctx.modelPath(_recModel),
            ctx.modelPath(_dictModel),
            _joinPath(ctx.config.fixturesDir, 'page.rgb'),
            labelPath,
            reference.blocks,
            reference.text,
            reference.accuracy,
            iterations,
          )),
  ]);

  var ok = reference.blocks > 0;
  var mismatches = 0;
  var firstError = '';
  for (final worker in outcomes) {
    if (!worker.$1) {
      ok = false;
      if (firstError.isEmpty) firstError = worker.$3;
    }
    mismatches += worker.$2;
  }
  if (mismatches > 0) {
    ok = false;
    if (firstError.isEmpty) firstError = 'concurrent results diverged';
  }
  return E2ECaseResult(
    id: id,
    name: name,
    pass: ok,
    detail: <String, Object?>{'referenceBlocks': reference.blocks},
    error: ok ? '' : firstError,
  );
}

(bool, int, String) _workerBody(
  String libDir,
  String detModel,
  String recModel,
  String dictPath,
  String fixturePath,
  String labelPath,
  int referenceBlocks,
  String referenceText,
  double referenceAccuracy,
  int iterations,
) {
  try {
    final bindings = KylinOcrBindings(libDir: libDir.isEmpty ? null : libDir);
    final fixture = _loadFixture(fixturePath);
    final engine = bindings.createOcr(detModel, recModel, dictPath);
    if (engine == null) {
      return (false, 0, 'thread engine creation failed');
    }
    var mismatches = 0;
    var firstError = '';
    for (var i = 0; i < iterations; i++) {
      final sample = _runOcr(bindings, engine, fixture, 256, labelPath);
      if (sample.blocks != referenceBlocks ||
          sample.text != referenceText ||
          (sample.accuracy - referenceAccuracy).abs() > 1e-3) {
        mismatches++;
        if (firstError.isEmpty) {
          firstError = 'thread result differs from the single-thread reference';
        }
      }
    }
    bindings.destroyOcr(engine);
    return (firstError.isEmpty, mismatches, firstError);
  } on Object catch (error) {
    return (false, 0, 'isolate failed: $error');
  }
}

E2ECaseResult _caseC11(_Context ctx, KylinOcrBindings bindings) {
  const id = 'C11';
  const name = 'ABI string';
  var truncationHeld = true;
  final rec =
      bindings.createRec(ctx.modelPath(_recModel), ctx.modelPath(_dictModel));
  if (rec == null) {
    truncationHeld = false;
  } else {
    const fullCapacity = 1024;
    const smallCapacity = 16;
    final full = calloc<Uint8>(fullCapacity);
    final fullConfidence = calloc<Float>();
    final small = calloc<Uint8>(32);
    final smallConfidence = calloc<Float>();
    try {
      final fixture = ctx.fixture('line');
      Uint8List fullBytes;
      final fullRc = bindings.recognizeLine(rec, fixture.rgb, fixture.width,
          fixture.height, full, fullCapacity, fullConfidence);
      if (fullRc != 0) {
        truncationHeld = false;
        fullBytes = Uint8List(0);
      } else {
        fullBytes = _readNulBytes(full, fullCapacity);
      }
      small.asTypedList(32).fillRange(0, 32, 0x23);
      final smallRc = truncationHeld
          ? bindings.recognizeLine(rec, fixture.rgb, fixture.width,
              fixture.height, small, smallCapacity, smallConfidence)
          : -1;
      if (smallRc != 0) {
        truncationHeld = false;
      } else {
        var length = 0;
        while (length < smallCapacity && (small + length).value != 0) {
          length++;
        }
        for (var i = smallCapacity; i < 32; i++) {
          if ((small + i).value != 0x23) truncationHeld = false;
        }
        if (length >= smallCapacity) truncationHeld = false;
        if (length < 1 ||
            !_prefixEquals(fullBytes, small.asTypedList(32), length)) {
          truncationHeld = false;
        }
      }
    } finally {
      bindings.destroyRec(rec);
      calloc.free(full);
      calloc.free(fullConfidence);
      calloc.free(small);
      calloc.free(smallConfidence);
    }
  }

  final engine = bindings.createOcr(ctx.modelPath(_detModel),
      ctx.modelPath(_recModel), ctx.modelPath(_dictModel));
  if (engine == null) {
    return E2ECaseResult(
      id: id,
      name: name,
      pass: false,
      detail: <String, Object?>{'maxTextLen': 0},
      error: 'engine creation failed',
    );
  }
  const maxResults = 64;
  final results = calloc<Uint8>(KylinOcrResult.structBytes * maxResults);
  final countPtr = calloc<Int32>();
  try {
    final fixture = ctx.fixture('page');
    final rc = bindings.recognize(engine, fixture.rgb, fixture.width,
        fixture.height, results.cast<Void>(), maxResults, countPtr);
    if (rc != 0 || countPtr.value < 1) {
      return E2ECaseResult(
        id: id,
        name: name,
        pass: false,
        detail: <String, Object?>{'maxTextLen': 0},
        error: 'recognize failed or returned no blocks',
      );
    }
    final count = countPtr.value;
    var ok = true;
    var maxTextLen = 0;
    var multibyteBlocks = 0;
    var firstError = '';
    for (var i = 0; i < count; i++) {
      final base = results + i * KylinOcrResult.structBytes;
      final len = _int32At(base, KylinOcrResult.textLenOffset);
      maxTextLen = math.max(maxTextLen, len);
      final inRange = len >= 0 && len <= KylinOcrResult.textBytes - 1;
      final safeLen = inRange
          ? len
          : math.min(math.max(len, 0), KylinOcrResult.textBytes - 1);
      if (!inRange) {
        ok = false;
        if (firstError.isEmpty) firstError = 'text_len out of range: $len';
      }
      var nulIndex = 0;
      while (nulIndex < KylinOcrResult.textBytes &&
          (base + KylinOcrResult.textOffset + nulIndex).value != 0) {
        nulIndex++;
      }
      if (inRange && nulIndex != len) {
        ok = false;
        if (firstError.isEmpty) {
          firstError = 'text_len disagrees with strlen on block $i';
        }
      }
      var hasMultibyte = false;
      for (var byte = 0; byte < safeLen; byte++) {
        if ((base + KylinOcrResult.textOffset + byte).value >= 0x80) {
          hasMultibyte = true;
          break;
        }
      }
      if (hasMultibyte) multibyteBlocks++;
      final blockBytes = Uint8List(safeLen);
      for (var byte = 0; byte < safeLen; byte++) {
        blockBytes[byte] = (base + KylinOcrResult.textOffset + byte).value;
      }
      if (!_utf8IsValid(blockBytes)) {
        ok = false;
        if (firstError.isEmpty) firstError = 'block $i is not valid UTF-8';
      }
    }
    if (!truncationHeld) {
      ok = false;
      if (firstError.isEmpty) firstError = 'truncation contract violated';
    }
    final pass = ok && multibyteBlocks > 0;
    return E2ECaseResult(
      id: id,
      name: name,
      pass: pass,
      detail: <String, Object?>{'maxTextLen': maxTextLen},
      error: pass
          ? ''
          : firstError.isEmpty
              ? 'no multi-byte (CJK) text observed'
              : firstError,
    );
  } finally {
    bindings.destroyOcr(engine);
    calloc.free(results);
    calloc.free(countPtr);
  }
}

E2ECaseResult _caseC12(_Context ctx, KylinOcrBindings bindings) {
  const id = 'C12';
  const name = 'max bound';
  final det = bindings.createDet(ctx.modelPath(_detModel));
  if (det == null) {
    return E2ECaseResult(
      id: id,
      name: name,
      pass: false,
      detail: <String, Object?>{'detCount': 0, 'firstText': ''},
      error: 'det creation failed',
    );
  }
  final box = calloc<Uint8>(KylinTextBox.structBytes);
  final countPtr = calloc<Int32>();
  var detCount = 0;
  var detRc = -1;
  try {
    final fixture = ctx.fixture('det');
    detRc = bindings.detect(det, fixture.rgb, fixture.width, fixture.height,
        box.cast<Void>(), 1, countPtr);
    detCount = detRc == 0 ? countPtr.value : 0;
  } finally {
    bindings.destroyDet(det);
    calloc.free(box);
    calloc.free(countPtr);
  }
  if (detRc != 0) {
    return E2ECaseResult(
      id: id,
      name: name,
      pass: false,
      detail: <String, Object?>{'detCount': detCount, 'firstText': ''},
      error: 'det with max_boxes=1 failed',
    );
  }

  final engine = bindings.createOcr(ctx.modelPath(_detModel),
      ctx.modelPath(_recModel), ctx.modelPath(_dictModel));
  if (engine == null) {
    return E2ECaseResult(
      id: id,
      name: name,
      pass: false,
      detail: <String, Object?>{'detCount': detCount, 'firstText': ''},
      error: 'engine creation failed',
    );
  }
  final results = calloc<Uint8>(KylinOcrResult.structBytes);
  final ocrCountPtr = calloc<Int32>();
  var ocrCount = 0;
  var firstText = '';
  var ocrRc = -1;
  try {
    final fixture = ctx.fixture('det');
    ocrRc = bindings.recognize(engine, fixture.rgb, fixture.width,
        fixture.height, results.cast<Void>(), 1, ocrCountPtr);
    if (ocrRc == 0) {
      ocrCount = ocrCountPtr.value;
      if (ocrCount > 0) {
        firstText = KylinOcrResult.fromPointer(results).text;
      }
    }
  } finally {
    bindings.destroyOcr(engine);
    calloc.free(results);
    calloc.free(ocrCountPtr);
  }
  final pass = detRc == 0 && detCount <= 1 && ocrRc == 0 && ocrCount <= 1;
  return E2ECaseResult(
    id: id,
    name: name,
    pass: pass,
    detail: <String, Object?>{'detCount': detCount, 'firstText': firstText},
    error: pass ? '' : 'a max_* bound was exceeded',
  );
}

E2ECaseResult _caseC17(_Context ctx, KylinOcrBindings bindings) {
  const id = 'C17';
  const name = 'determinism';
  final engine = bindings.createOcr(ctx.modelPath(_detModel),
      ctx.modelPath(_recModel), ctx.modelPath(_dictModel));
  if (engine == null) {
    return E2ECaseResult(
      id: id,
      name: name,
      pass: false,
      detail: <String, Object?>{'text': ''},
      error: 'engine creation failed',
    );
  }
  const maxBlocks = 256;
  const repeats = 5;
  final reference = calloc<Uint8>(KylinOcrResult.structBytes * maxBlocks);
  final referenceCountPtr = calloc<Int32>();
  try {
    final fixture = ctx.fixture('page');
    final rc = bindings.recognize(engine, fixture.rgb, fixture.width,
        fixture.height, reference.cast<Void>(), maxBlocks, referenceCountPtr);
    if (rc != 0 || referenceCountPtr.value < 1) {
      return E2ECaseResult(
        id: id,
        name: name,
        pass: false,
        detail: <String, Object?>{'text': ''},
        error: 'reference recognize failed or produced no blocks',
      );
    }
    final referenceCount = referenceCountPtr.value;
    final referenceText = <String>[];
    final referenceConfidence = <double>[];
    final joined = StringBuffer();
    for (var b = 0; b < referenceCount; b++) {
      final value = KylinOcrResult.fromPointer(
          reference + b * KylinOcrResult.structBytes);
      referenceText.add(value.text);
      referenceConfidence.add(value.confidence);
      if (joined.isNotEmpty) joined.write('\n');
      joined.write(value.text);
    }
    final results = calloc<Uint8>(KylinOcrResult.structBytes * maxBlocks);
    final countPtr = calloc<Int32>();
    var mismatches = 0;
    try {
      for (var i = 0; i < repeats; i++) {
        countPtr.value = 0;
        final run = bindings.recognize(engine, fixture.rgb, fixture.width,
            fixture.height, results.cast<Void>(), maxBlocks, countPtr);
        final count = countPtr.value;
        if (run != 0 || count != referenceCount) {
          mismatches++;
          continue;
        }
        for (var b = 0; b < count; b++) {
          final value = KylinOcrResult.fromPointer(
              results + b * KylinOcrResult.structBytes);
          if (value.text != referenceText[b] ||
              (value.confidence - referenceConfidence[b]).abs() > 1e-3) {
            mismatches++;
            break;
          }
        }
      }
    } finally {
      calloc.free(results);
      calloc.free(countPtr);
    }
    final pass = mismatches == 0 && referenceCount > 0;
    return E2ECaseResult(
      id: id,
      name: name,
      pass: pass,
      detail: <String, Object?>{'text': joined.toString()},
      error: pass ? '' : 'repeated runs diverged across blocks',
    );
  } finally {
    bindings.destroyOcr(engine);
    calloc.free(reference);
    calloc.free(referenceCountPtr);
  }
}

E2ECaseResult _caseC18(_Context ctx, KylinOcrBindings bindings) {
  const id = 'C18';
  const name = 'caller-buffer ownership';
  final engine = bindings.createOcr(ctx.modelPath(_detModel),
      ctx.modelPath(_recModel), ctx.modelPath(_dictModel));
  if (engine == null) {
    return E2ECaseResult(
      id: id,
      name: name,
      pass: false,
      detail: <String, Object?>{'count': 0},
      error: 'engine creation failed',
    );
  }
  const slots = 8;
  const fullSlots = 256;
  final results = calloc<Uint8>(KylinOcrResult.structBytes * slots);
  final full = calloc<Uint8>(KylinOcrResult.structBytes * fullSlots);
  final countPtr = calloc<Int32>();
  final fullCountPtr = calloc<Int32>();
  try {
    for (var i = 0; i < slots; i++) {
      final base = results + i * KylinOcrResult.structBytes;
      _setInt32At(base, KylinOcrResult.textLenOffset, -999);
      _setFloatAt(base, KylinOcrResult.confidenceOffset, -999.0);
      (base + KylinOcrResult.textOffset).value = 0;
    }
    final fixture = ctx.fixture('page');
    final rc = bindings.recognize(engine, fixture.rgb, fixture.width,
        fixture.height, results.cast<Void>(), 3, countPtr);
    final count = countPtr.value;
    var untouched = true;
    for (var i = count; i < slots; i++) {
      final base = results + i * KylinOcrResult.structBytes;
      if (_int32At(base, KylinOcrResult.textLenOffset) != -999 ||
          _floatAt(base, KylinOcrResult.confidenceOffset) != -999.0) {
        untouched = false;
      }
    }
    var filled = count > 0;
    for (var i = 0; i < count; i++) {
      final base = results + i * KylinOcrResult.structBytes;
      if (_int32At(base, KylinOcrResult.textLenOffset) < 0) filled = false;
    }
    // Without the full-capacity control, "count <= 3" would also pass on a
    // fixture that only contains one block.
    final fullRc = bindings.recognize(engine, fixture.rgb, fixture.width,
        fixture.height, full.cast<Void>(), fullSlots, fullCountPtr);
    final fullCount = fullCountPtr.value;
    final capEnforced = fullRc == 0 && fullCount > count && count > 0 && count <= 3;
    final pass = rc == 0 && filled && untouched && capEnforced;
    return E2ECaseResult(
      id: id,
      name: name,
      pass: pass,
      detail: <String, Object?>{'count': count},
      error: pass
          ? ''
          : 'caller buffer outside [0,count) was modified or the cap was not '
              'enforced',
    );
  } finally {
    bindings.destroyOcr(engine);
    calloc.free(results);
    calloc.free(full);
    calloc.free(countPtr);
    calloc.free(fullCountPtr);
  }
}

// ---------------------------------------------------------------- driver

E2ECaseResult _guarded(
  String id,
  String name,
  E2ECaseResult Function() producer,
) {
  try {
    return producer();
  } on Object catch (error) {
    return E2ECaseResult(
      id: id,
      name: name,
      pass: false,
      detail: <String, Object?>{},
      error: '$error',
    );
  }
}

/// Runs the 13 cases this sample owns (C01–C08, C10, C11, C12, C17, C18).
/// C09 stays with the cpp sample and is never reported here.
Future<E2EReport> runE2ECases(E2EConfig config) async {
  final ctx = _Context(config);
  final cases = <E2ECaseResult>[];
  void add(String id, String name, E2ECaseResult Function() producer) {
    cases.add(_guarded(id, name, producer));
  }

  add('C01', 'load', () => _caseC01(ctx));

  KylinOcrBindings? bindings;
  String loadError = '';
  try {
    bindings = KylinOcrBindings(
        libDir: config.libDir.isEmpty ? null : config.libDir);
  } on Object catch (error) {
    loadError = 'cannot load the native libraries: $error';
  }

  if (bindings == null) {
    const failed = <String, String>{
      'C02': 'cls upright (0°)',
      'C03': 'cls inverted (180°)',
      'C04': 'det',
      'C05': 'rec',
      'C06': 'ocr',
      'C07': 'rotate180',
      'C08': 'error path',
      'C10': 'concurrency',
      'C11': 'ABI string',
      'C12': 'max bound',
      'C17': 'determinism',
      'C18': 'caller-buffer ownership',
    };
    failed.forEach((id, name) {
      cases.add(E2ECaseResult(
        id: id,
        name: name,
        pass: false,
        detail: <String, Object?>{},
        error: loadError,
      ));
    });
  } else {
    final loaded = bindings;
    add('C02', 'cls upright (0°)',
        () => _caseCls(ctx, loaded, inverted: false));
    add('C03', 'cls inverted (180°)',
        () => _caseCls(ctx, loaded, inverted: true));
    add('C04', 'det', () => _caseC04(ctx, loaded));
    add('C05', 'rec', () => _caseC05(ctx, loaded));
    add('C06', 'ocr', () => _caseC06(ctx, loaded));
    add('C07', 'rotate180', () => _caseC07(ctx, loaded));
    add('C08', 'error path', () => _caseC08(ctx, loaded));
    cases.add(await _guardedAsync(
        'C10', 'concurrency', () => _caseC10(ctx, loaded)));
    add('C11', 'ABI string', () => _caseC11(ctx, loaded));
    add('C12', 'max bound', () => _caseC12(ctx, loaded));
    add('C17', 'determinism', () => _caseC17(ctx, loaded));
    add('C18', 'caller-buffer ownership', () => _caseC18(ctx, loaded));
  }

  return E2EReport(
    cases: cases,
    coreSha256: _sha256File(ctx.coreLibraryPath()),
  );
}

Future<E2ECaseResult> _guardedAsync(
  String id,
  String name,
  Future<E2ECaseResult> Function() producer,
) async {
  try {
    return await producer();
  } on Object catch (error) {
    return E2ECaseResult(
      id: id,
      name: name,
      pass: false,
      detail: <String, Object?>{},
      error: '$error',
    );
  }
}
