// sampleMacDartTest — the Dart wrapper-driven E2E runner (Phase 1).
//
// Mirrors sampleLinuxCppTest's case semantics EXACTLY, but drives the SDK
// through the public `KylinOcrBindings` Dart wrapper instead of the C ABI
// directly. It is the RUNNER, not the oracle: it reports measured values and
// the harness compares them with golden.json.
//
// Exit codes: 0 all cases pass, 3 at least one case failed (JSON still written),
// 2 usage/load/infrastructure failure.
import 'dart:convert';
import 'dart:ffi';
import 'dart:io';
import 'dart:isolate';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:ffi/ffi.dart';
import 'package:kylin_ocr/src/ffi/kylin_ocr_bindings.dart';

const String _schema = 'kylinocr-e2e/v1';
const String _sampleName = 'sampleMacDartTest';

const String _detModel = 'det/ch_PP-OCRv4_det_infer.onnx';
const String _recModel = 'rec/ch_PP-OCRv4_rec_infer.onnx';
const String _dictModel = 'rec/ppocr_keys_v1.txt';
const String _clsModel = 'cls/ch_ppocr_mobile_v2.0_cls.onnx';

class _Fixture {
  _Fixture(this.width, this.height, this.rgb);
  final int width;
  final int height;
  final Uint8List rgb;
}

class _CaseResult {
  _CaseResult(this.id, this.name);
  final String id;
  final String name;
  bool pass = false;
  String detail = '{}';
  String error = '';
}

class _Context {
  _Context(this.fixtureDir, this.modelsDir, this.libDir, this.onlyCase,
      this.threads);
  final String fixtureDir;
  final String modelsDir;
  final String libDir;
  final String onlyCase;
  final int threads;
  final Map<String, _Fixture> fixtures = <String, _Fixture>{};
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

// ---------------------------------------------------------------- loader

// The Dart VM's `DynamicLibrary.open` uses a restricted Windows DLL search
// order, so a dependency such as `onnxruntime.dll` that only lives on PATH is
// not resolved for the core DLL. Pre-loading it by its full path registers the
// module in the process, after which the core's import resolves normally.
final List<DynamicLibrary> _preloaded = <DynamicLibrary>[];

void _preloadRuntimeDependencies(String libDir) {
  if (!Platform.isWindows) return;
  // 1) ONNX Runtime: the core DLLs import it by bare name, and the Dart VM
  // does not search PATH for such imports.
  final candidates = <String>[if (libDir.isNotEmpty) _joinPath(libDir, 'onnxruntime.dll')];
  final path = Platform.environment['PATH'] ?? '';
  for (final directory in path.split(';')) {
    if (directory.isNotEmpty) {
      candidates.add(_joinPath(directory, 'onnxruntime.dll'));
    }
  }
  for (final candidate in candidates) {
    if (!File(candidate).existsSync()) continue;
    try {
      _preloaded.add(DynamicLibrary.open(candidate));
      break;
    } on Object {
      continue;
    }
  }
  // 2) The core modules themselves import each other by bare name (kylin_ocr
  // imports kylin_det/kylin_rec), which the restricted search also misses
  // unless they are already resident. Load them in dependency order.
  for (final module in <String>[
    'kylin_cls',
    'kylin_det',
    'kylin_rec',
    'kylin_ocr',
  ]) {
    final full = _joinPath(libDir, '$module.dll');
    if (!File(full).existsSync()) continue;
    try {
      _preloaded.add(DynamicLibrary.open(full));
    } on Object {
      // Leave the real error to the wrapper's load path.
    }
  }
}

// ---------------------------------------------------------------- helpers

String _joinPath(String base, String name) {
  if (base.isEmpty) return name;
  if (base.endsWith('/') || base.endsWith('\\')) return '$base$name';
  return '$base${Platform.pathSeparator}$name';
}

String _modelPath(_Context ctx, String relative) =>
    _joinPath(ctx.modelsDir, relative);

String _coreLibraryName() {
  return switch (Abi.current()) {
    Abi.windowsX64 => 'kylin_ocr.dll',
    Abi.macosX64 || Abi.macosArm64 => 'libkylin_ocr.dylib',
    _ => 'libkylin_ocr.so',
  };
}

String _libFileName(String module) {
  return switch (Abi.current()) {
    Abi.windowsX64 => '$module.dll',
    Abi.macosX64 || Abi.macosArm64 => 'lib$module.dylib',
    _ => 'lib$module.so',
  };
}

String _platformName() {
  return switch (Abi.current()) {
    Abi.windowsX64 => 'windows-x64',
    Abi.macosX64 => 'darwin-x64',
    Abi.macosArm64 => 'darwin-arm64',
    Abi.linuxX64 => 'linux-x64',
    _ => '${Platform.operatingSystem}-unknown',
  };
}

bool _caseSelected(String selection, String id) {
  if (selection.isEmpty) return true;
  for (final token in selection.split(',')) {
    if (token.trim() == id) return true;
  }
  return false;
}

String _jsonEscape(String raw) {
  final out = StringBuffer();
  for (final unit in raw.codeUnits) {
    switch (unit) {
      case 0x22:
        out.write(r'\"');
      case 0x5C:
        out.write(r'\\');
      case 0x08:
        out.write(r'\b');
      case 0x0C:
        out.write(r'\f');
      case 0x0A:
        out.write(r'\n');
      case 0x0D:
        out.write(r'\r');
      case 0x09:
        out.write(r'\t');
      default:
        if (unit < 0x20) {
          out.write('\\u${unit.toRadixString(16).padLeft(4, '0')}');
        } else {
          out.writeCharCode(unit);
        }
    }
  }
  return out.toString();
}

String _jstr(String raw) => '"${_jsonEscape(raw)}"';

String _num(double value) => value.toStringAsFixed(4);

String _bool(bool value) => value ? 'true' : 'false';

// ---------------------------------------------------------------- SHA-256

int _rotr(int value, int bits) =>
    ((value >> bits) | (value << (32 - bits))) & 0xFFFFFFFF;

String _sha256Hex(Uint8List input) {
  const List<int> k = <int>[
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
    0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
    0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
    0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
    0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
    0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
    0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
    0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
  ];
  int h0 = 0x6a09e667, h1 = 0xbb67ae85, h2 = 0x3c6ef372, h3 = 0xa54ff53a;
  int h4 = 0x510e527f, h5 = 0x9b05688c, h6 = 0x1f83d9ab, h7 = 0x5be0cd19;

  final message = <int>[...input];
  final bitLength = input.length * 8;
  message.add(0x80);
  while (message.length % 64 != 56) {
    message.add(0x00);
  }
  for (var shift = 56; shift >= 0; shift -= 8) {
    message.add((bitLength >> shift) & 0xFF);
  }

  for (var offset = 0; offset < message.length; offset += 64) {
    final w = List<int>.filled(64, 0);
    for (var i = 0; i < 16; i++) {
      w[i] = (message[offset + i * 4] << 24) |
          (message[offset + i * 4 + 1] << 16) |
          (message[offset + i * 4 + 2] << 8) |
          message[offset + i * 4 + 3];
    }
    for (var i = 16; i < 64; i++) {
      final s0 = _rotr(w[i - 15], 7) ^ _rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
      final s1 = _rotr(w[i - 2], 17) ^ _rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) & 0xFFFFFFFF;
    }
    var a = h0, b = h1, c = h2, d = h3, e = h4, f = h5, g = h6, i = h7;
    for (var round = 0; round < 64; round++) {
      final s1 = _rotr(e, 6) ^ _rotr(e, 11) ^ _rotr(e, 25);
      final choice = (e & f) ^ ((~e & 0xFFFFFFFF) & g);
      final temp1 = (i + s1 + choice + k[round] + w[round]) & 0xFFFFFFFF;
      final s0 = _rotr(a, 2) ^ _rotr(a, 13) ^ _rotr(a, 22);
      final majority = (a & b) ^ (a & c) ^ (b & c);
      final temp2 = (s0 + majority) & 0xFFFFFFFF;
      i = g;
      g = f;
      f = e;
      e = (d + temp1) & 0xFFFFFFFF;
      d = c;
      c = b;
      b = a;
      a = (temp1 + temp2) & 0xFFFFFFFF;
    }
    h0 = (h0 + a) & 0xFFFFFFFF;
    h1 = (h1 + b) & 0xFFFFFFFF;
    h2 = (h2 + c) & 0xFFFFFFFF;
    h3 = (h3 + d) & 0xFFFFFFFF;
    h4 = (h4 + e) & 0xFFFFFFFF;
    h5 = (h5 + f) & 0xFFFFFFFF;
    h6 = (h6 + g) & 0xFFFFFFFF;
    h7 = (h7 + i) & 0xFFFFFFFF;
  }

  final out = StringBuffer();
  for (final value in <int>[h0, h1, h2, h3, h4, h5, h6, h7]) {
    out.write(value.toRadixString(16).padLeft(8, '0'));
  }
  return out.toString();
}

String _sha256File(String path) {
  try {
    return _sha256Hex(File(path).readAsBytesSync());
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
  final rgb = Uint8List.fromList(bytes.sublist(8, 8 + expected));
  return _Fixture(width, height, rgb);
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

_OcrAggregate _runOcr(KylinOcrBindings bindings, Pointer<Void> engine,
    _Fixture fixture, int maxResults, String? labelPath) {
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
      final base = results + i * KylinOcrResult.structBytes;
      final value = KylinOcrResult.fromPointer(base);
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

String _aggregateJson(_OcrAggregate aggregate) {
  return '{"blocks":${aggregate.blocks},'
      '"hasLabel":${_bool(aggregate.hasLabel)},'
      '"accuracy":${_num(aggregate.accuracy)},'
      '"sequential":${_num(aggregate.sequential)},'
      '"recall":${_num(aggregate.recall)},'
      '"avgConfidence":${_num(aggregate.avgConfidence)},'
      '"text":${_jstr(aggregate.text)}}';
}

// ---------------------------------------------------------------- cases

_CaseResult _caseC01(_Context ctx) {
  final result = _CaseResult('C01', 'load');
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
    final path = _joinPath(ctx.libDir, _libFileName(module));
    DynamicLibrary? library;
    try {
      library = DynamicLibrary.open(path);
    } on Object {
      failures.add('cannot load $path');
      return;
    }
    libraries++;
    for (final name in names) {
      if (library.providesSymbol(name)) {
        symbols++;
      } else {
        failures.add('missing symbol $name in $module');
      }
    }
  });
  result.detail = '{"libraries":$libraries,"symbols":$symbols,'
      '"failures":[${failures.map(_jstr).join(',')}]}';
  result.pass = failures.isEmpty && libraries == 4;
  if (!result.pass) {
    result.error = failures.isEmpty
        ? 'only $libraries libraries loaded'
        : failures.first;
  }
  return result;
}

_CaseResult _caseCls(
    _Context ctx, KylinOcrBindings bindings, bool inverted) {
  final result = _CaseResult(inverted ? 'C03' : 'C02',
      inverted ? 'cls inverted' : 'cls upright');
  final engine = bindings.createCls(_modelPath(ctx, _clsModel));
  if (engine == null) {
    result.error = 'kylin_cls_create failed: ${bindings.clsLastError()}';
    return result;
  }
  final fixture = ctx.fixtures[inverted ? 'page_cw180' : 'page']!;
  final orientation =
      bindings.classify(engine, fixture.rgb, fixture.width, fixture.height);
  bindings.destroyCls(engine);
  final expected = inverted ? 1 : 0;
  result.detail = '{"orientation":${orientation ?? -1},"expected":$expected}';
  result.pass = orientation == expected;
  if (!result.pass) {
    result.error =
        'cls reported ${orientation ?? -1}, expected $expected';
  }
  return result;
}

_CaseResult _caseC04(_Context ctx, KylinOcrBindings bindings) {
  final result = _CaseResult('C04', 'det');
  final engine = bindings.createDet(_modelPath(ctx, _detModel));
  if (engine == null) {
    result.error = 'kylin_det_create failed: ${bindings.detLastError()}';
    return result;
  }
  const maxBoxes = 256;
  final boxes = calloc<Uint8>(KylinTextBox.structBytes * maxBoxes);
  final countPtr = calloc<Int32>();
  var rc = -1;
  try {
    final fixture = ctx.fixtures['det']!;
    rc = bindings.detect(engine, fixture.rgb, fixture.width, fixture.height,
        boxes.cast<Void>(), maxBoxes, countPtr);
    if (rc != 0) {
      result.error =
          'kylin_det_detect failed: ${bindings.detLastError()}';
      return result;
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
    result.detail = '{"count":$count,"minScore":${_num(minScore)},'
        '"inBounds":${_bool(inBounds)}}';
    result.pass = count >= 1 && inBounds && minScore >= 0.5;
    if (!result.pass) {
      result.error = 'det: count=$count minScore=${_num(minScore)} '
          'inBounds=${_bool(inBounds)}';
    }
  } finally {
    bindings.destroyDet(engine);
    calloc.free(boxes);
    calloc.free(countPtr);
  }
  return result;
}

_CaseResult _caseC05(_Context ctx, KylinOcrBindings bindings) {
  final result = _CaseResult('C05', 'rec');
  final engine = bindings.createRec(
      _modelPath(ctx, _recModel), _modelPath(ctx, _dictModel));
  if (engine == null) {
    result.error = 'kylin_rec_create failed: ${bindings.recLastError()}';
    return result;
  }
  final buffer = calloc<Uint8>(1024);
  final confidence = calloc<Float>();
  try {
    final fixture = ctx.fixtures['line']!;
    final rc = bindings.recognizeLine(engine, fixture.rgb, fixture.width,
        fixture.height, buffer, 1024, confidence);
    if (rc != 0) {
      result.error =
          'kylin_rec_recognize failed: ${bindings.recLastError()}';
      return result;
    }
    final bytes = _readNulBytes(buffer, 1024);
    final text = utf8.decode(bytes);
    result.detail = '{"text":${_jstr(text)},'
        '"confidence":${_num(confidence.value)},'
        '"textLength":${bytes.length}}';
    result.pass = text.isNotEmpty && confidence.value >= 0.5;
    if (!result.pass) {
      result.error = 'rec: empty text or low confidence '
          '${_num(confidence.value)}';
    }
  } finally {
    bindings.destroyRec(engine);
    calloc.free(buffer);
    calloc.free(confidence);
  }
  return result;
}

_CaseResult _caseC06(_Context ctx, KylinOcrBindings bindings) {
  final result = _CaseResult('C06', 'ocr');
  final engine = bindings.createOcr(_modelPath(ctx, _detModel),
      _modelPath(ctx, _recModel), _modelPath(ctx, _dictModel));
  if (engine == null) {
    result.error = 'kylin_ocr_create failed: ${bindings.lastError()}';
    return result;
  }
  final inputs = <String>['det', 'page', 'mri'];
  final out = StringBuffer('{"fixtures":[');
  var ok = true;
  var firstError = '';
  try {
    for (var i = 0; i < inputs.length; i++) {
      final name = inputs[i];
      final aggregate = _runOcr(bindings, engine, ctx.fixtures[name]!, 256,
          _joinPath(ctx.fixtureDir, '$name.txt'));
      if (i > 0) out.write(',');
      out.write('{"name":${_jstr(name)},'
          '"result":${_aggregateJson(aggregate)}}');
      if (aggregate.blocks < 1 ||
          aggregate.blocks > 256 ||
          aggregate.recall < 0.85 ||
          aggregate.sequential < 0.85) {
        ok = false;
        if (firstError.isEmpty) {
          firstError = '$name: blocks=${aggregate.blocks} '
              'recall=${_num(aggregate.recall)} '
              'sequential=${_num(aggregate.sequential)}';
        }
      }
    }
    out.write(']}');
    result.detail = out.toString();
    result.pass = ok;
    if (!ok) result.error = firstError;
  } finally {
    bindings.destroyOcr(engine);
  }
  return result;
}

_CaseResult _caseC07(_Context ctx, KylinOcrBindings bindings) {
  final result = _CaseResult('C07', 'rotate180');
  final source = ctx.fixtures['upright']!;
  final bytes = source.rgb.length;
  final rotated = bindings.rotate180(source.rgb, source.width, source.height);
  var matches = true;
  for (var y = 0; y < source.height && matches; y++) {
    for (var x = 0; x < source.width; x++) {
      final dst = ((source.height - 1 - y) * source.width +
              (source.width - 1 - x)) *
          3;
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
  for (var i = 0; i < bytes; i++) {
    if (doubleRotated[i] != source.rgb[i]) {
      roundTrip = false;
      break;
    }
  }
  result.detail = '{"bytes":$bytes,'
      '"matchesReference":${_bool(matches)},'
      '"roundTrip":${_bool(roundTrip)}}';
  result.pass = matches && roundTrip;
  if (!result.pass) {
    result.error = 'rotation does not match the reference transform';
  }
  return result;
}

_CaseResult _caseC08(_Context ctx, KylinOcrBindings bindings) {
  final result = _CaseResult('C08', 'error path');
  final badDet = _modelPath(ctx, 'does/not/exist_det.onnx');
  final badRec = _modelPath(ctx, 'does/not/exist_rec.onnx');
  final badDict = _modelPath(ctx, 'does/not/exist_dict.txt');
  final ocr = bindings.createOcr(badDet, badRec, badDict);
  final ocrError = bindings.lastError();
  final det = bindings.createDet(badDet);
  final detError = bindings.detLastError();
  final ocrRefused = ocr == null && ocrError.isNotEmpty;
  final detRefused = det == null && detError.isNotEmpty;
  result.detail = '{"ocrRefused":${_bool(ocrRefused)},'
      '"detRefused":${_bool(detRefused)},'
      '"ocrError":${_jstr(ocrError)}}';
  result.pass = ocrRefused && detRefused;
  if (!result.pass) {
    result.error = 'invalid model paths did not fail with a message';
  }
  return result;
}

Future<_CaseResult> _caseC10(
    _Context ctx, KylinOcrBindings bindings) async {
  final result = _CaseResult('C10', 'concurrency');
  final fixture = ctx.fixtures['page']!;
  final labelPath = _joinPath(ctx.fixtureDir, 'page.txt');

  // Reference from a single thread, on the same fixture.
  final referenceEngine = bindings.createOcr(_modelPath(ctx, _detModel),
      _modelPath(ctx, _recModel), _modelPath(ctx, _dictModel));
  if (referenceEngine == null) {
    result.error = 'reference engine creation failed';
    return result;
  }
  final reference =
      _runOcr(bindings, referenceEngine, fixture, 256, labelPath);
  bindings.destroyOcr(referenceEngine);

  const iterations = 10;
  final outcomes = await Future.wait(<Future<(bool, int, String)>>[
    for (var t = 0; t < ctx.threads; t++)
      Isolate.run(() => _workerBody(
            ctx.libDir,
            _modelPath(ctx, _detModel),
            _modelPath(ctx, _recModel),
            _modelPath(ctx, _dictModel),
            _joinPath(ctx.fixtureDir, 'page.rgb'),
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
  result.detail = '{"threads":${ctx.threads},'
      '"iterationsPerThread":$iterations,'
      '"referenceBlocks":${reference.blocks},'
      '"mismatches":$mismatches}';
  result.pass = ok;
  if (!ok) result.error = firstError;
  return result;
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
    _preloadRuntimeDependencies(libDir);
    final bindings = KylinOcrBindings(libDir: libDir);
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

_CaseResult _caseC11(_Context ctx, KylinOcrBindings bindings) {
  final result = _CaseResult('C11', 'ABI string');
  var truncationHeld = true;
  var truncatedBytes = 0;
  final rec = bindings.createRec(
      _modelPath(ctx, _recModel), _modelPath(ctx, _dictModel));
  if (rec == null) {
    truncationHeld = false;
  } else {
    final full = calloc<Uint8>(1024);
    final fullConfidence = calloc<Float>();
    final small = calloc<Uint8>(32);
    final smallConfidence = calloc<Float>();
    try {
      final fixture = ctx.fixtures['line']!;
      Uint8List fullBytes;
      final fullRc = bindings.recognizeLine(rec, fixture.rgb, fixture.width,
          fixture.height, full, 1024, fullConfidence);
      if (fullRc != 0) {
        truncationHeld = false;
        fullBytes = Uint8List(0);
      } else {
        fullBytes = _readNulBytes(full, 1024);
      }
      small.asTypedList(32).fillRange(0, 32, 0x23);
      const kSmall = 16;
      final smallRc = truncationHeld
          ? bindings.recognizeLine(rec, fixture.rgb, fixture.width,
              fixture.height, small, kSmall, smallConfidence)
          : -1;
      if (smallRc != 0) {
        truncationHeld = false;
      } else {
        var length = 0;
        while (length < kSmall && (small + length).value != 0) {
          length++;
        }
        for (var i = kSmall; i < 32; i++) {
          if ((small + i).value != 0x23) truncationHeld = false;
        }
        truncatedBytes = length;
        if (length >= kSmall) truncationHeld = false;
        if (length < 1 || !_prefixEquals(fullBytes, small.asTypedList(32), length)) {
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

  final engine = bindings.createOcr(_modelPath(ctx, _detModel),
      _modelPath(ctx, _recModel), _modelPath(ctx, _dictModel));
  if (engine == null) {
    result.error = 'engine creation failed';
    return result;
  }
  const maxResults = 64;
  final results = calloc<Uint8>(KylinOcrResult.structBytes * maxResults);
  final countPtr = calloc<Int32>();
  var ok = true;
  var maxTextLen = 0;
  var multibyteBlocks = 0;
  var firstError = '';
  try {
    final fixture = ctx.fixtures['page']!;
    final rc = bindings.recognize(engine, fixture.rgb, fixture.width,
        fixture.height, results.cast<Void>(), maxResults, countPtr);
    if (rc != 0 || countPtr.value < 1) {
      result.error = 'recognize failed or returned no blocks';
      return result;
    }
    final count = countPtr.value;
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
        if (firstError.isEmpty) {
          firstError = 'block $i is not valid UTF-8';
        }
      }
    }
    if (!truncationHeld) {
      ok = false;
      if (firstError.isEmpty) firstError = 'truncation contract violated';
    }
    result.detail = '{"blocks":$count,"maxTextLen":$maxTextLen,'
        '"multibyteBlocks":$multibyteBlocks,'
        '"truncatedBytes":$truncatedBytes,'
        '"truncationHeld":${_bool(truncationHeld)}}';
    result.pass = ok && multibyteBlocks > 0;
    if (!result.pass) {
      result.error = firstError.isEmpty
          ? 'no multi-byte (CJK) text observed'
          : firstError;
    }
  } finally {
    bindings.destroyOcr(engine);
    calloc.free(results);
    calloc.free(countPtr);
  }
  return result;
}

_CaseResult _caseC12(_Context ctx, KylinOcrBindings bindings) {
  final result = _CaseResult('C12', 'max bound');
  final det = bindings.createDet(_modelPath(ctx, _detModel));
  if (det == null) {
    result.error = 'det creation failed';
    return result;
  }
  final box = calloc<Uint8>(KylinTextBox.structBytes);
  final countPtr = calloc<Int32>();
  var detCount = 0;
  var detRc = -1;
  try {
    final fixture = ctx.fixtures['det']!;
    detRc = bindings.detect(det, fixture.rgb, fixture.width, fixture.height,
        box.cast<Void>(), 1, countPtr);
    detCount = detRc == 0 ? countPtr.value : 0;
  } finally {
    bindings.destroyDet(det);
    calloc.free(box);
    calloc.free(countPtr);
  }
  if (detRc != 0) {
    result.error = 'det with max_boxes=1 failed';
    return result;
  }

  final engine = bindings.createOcr(_modelPath(ctx, _detModel),
      _modelPath(ctx, _recModel), _modelPath(ctx, _dictModel));
  if (engine == null) {
    result.error = 'engine creation failed';
    return result;
  }
  final results = calloc<Uint8>(KylinOcrResult.structBytes);
  final ocrCountPtr = calloc<Int32>();
  var ocrCount = 0;
  var firstText = '';
  var ocrRc = -1;
  try {
    final fixture = ctx.fixtures['det']!;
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
  result.detail = '{"detMax":1,"detCount":$detCount,'
      '"ocrMax":1,"ocrCount":$ocrCount,'
      '"firstText":${_jstr(firstText)}}';
  result.pass = detRc == 0 && detCount <= 1 && ocrRc == 0 && ocrCount <= 1;
  if (!result.pass) result.error = 'a max_* bound was exceeded';
  return result;
}

_CaseResult _caseC17(_Context ctx, KylinOcrBindings bindings) {
  final result = _CaseResult('C17', 'determinism');
  final engine = bindings.createOcr(_modelPath(ctx, _detModel),
      _modelPath(ctx, _recModel), _modelPath(ctx, _dictModel));
  if (engine == null) {
    result.error = 'engine creation failed';
    return result;
  }
  const maxBlocks = 256;
  const repeats = 5;
  final reference = calloc<Uint8>(KylinOcrResult.structBytes * maxBlocks);
  final referenceCountPtr = calloc<Int32>();
  try {
    final fixture = ctx.fixtures['page']!;
    final rc = bindings.recognize(engine, fixture.rgb, fixture.width,
        fixture.height, reference.cast<Void>(), maxBlocks, referenceCountPtr);
    if (rc != 0 || referenceCountPtr.value < 1) {
      result.error = 'reference recognize failed or produced no blocks';
      return result;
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
    result.detail = '{"repeats":$repeats,"blocks":$referenceCount,'
        '"mismatches":$mismatches,"text":${_jstr(joined.toString())}}';
    result.pass = mismatches == 0 && referenceCount > 0;
    if (!result.pass) result.error = 'repeated runs diverged across blocks';
  } finally {
    bindings.destroyOcr(engine);
    calloc.free(reference);
    calloc.free(referenceCountPtr);
  }
  return result;
}

_CaseResult _caseC18(_Context ctx, KylinOcrBindings bindings) {
  final result = _CaseResult('C18', 'caller-buffer ownership');
  final engine = bindings.createOcr(_modelPath(ctx, _detModel),
      _modelPath(ctx, _recModel), _modelPath(ctx, _dictModel));
  if (engine == null) {
    result.error = 'engine creation failed';
    return result;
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
    final fixture = ctx.fixtures['page']!;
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
    // The cap is only meaningful if the fixture really has more blocks than the
    // cap: without this control, "count <= 3" would pass on a one-block result.
    final fullRc = bindings.recognize(engine, fixture.rgb, fixture.width,
        fixture.height, full.cast<Void>(), fullSlots, fullCountPtr);
    final fullCount = fullCountPtr.value;
    final capEnforced = fullRc == 0 && fullCount > count && count > 0 && count <= 3;
    result.detail = '{"count":$count,"fullCount":$fullCount,'
        '"slotsBeyondCountUntouched":${_bool(untouched)}}';
    result.pass = rc == 0 && filled && untouched && capEnforced;
    if (!result.pass) {
      result.error =
          'caller buffer outside [0,count) was modified or the cap was not '
          'enforced';
    }
  } finally {
    bindings.destroyOcr(engine);
    calloc.free(results);
    calloc.free(full);
    calloc.free(countPtr);
    calloc.free(fullCountPtr);
  }
  return result;
}

// ---------------------------------------------------------------- main

void _usage() {
  stderr.writeln('usage: sampleMacDartTest --fixtures DIR --models DIR '
      '--lib-dir DIR --out FILE [--threads N] [--case ID]');
}

Never _die(String message) {
  stderr.writeln('sampleMacDartTest: $message');
  exit(2);
}

Future<void> main(List<String> argv) async {
  final args = <String, String>{};
  for (var i = 0; i < argv.length; i++) {
    final arg = argv[i];
    String value(String name) {
      if (i + 1 >= argv.length) _die('missing value for $name');
      return argv[++i];
    }

    if (arg == '--fixtures') {
      args['fixtures'] = value(arg);
    } else if (arg == '--models') {
      args['models'] = value(arg);
    } else if (arg == '--lib-dir') {
      args['lib-dir'] = value(arg);
    } else if (arg == '--out') {
      args['out'] = value(arg);
    } else if (arg == '--case') {
      args['case'] = value(arg);
    } else if (arg == '--threads') {
      args['threads'] = value(arg);
    } else if (arg == '--help' || arg == '-h') {
      _usage();
      exit(0);
    } else {
      _die('unknown argument: $arg');
    }
  }
  final fixtureDir = args['fixtures'] ?? '';
  final modelsDir = args['models'] ?? '';
  final libDir = args['lib-dir'] ?? '';
  final outPath = args['out'] ?? '';
  if (fixtureDir.isEmpty || modelsDir.isEmpty || libDir.isEmpty ||
      outPath.isEmpty) {
    _usage();
    exit(2);
  }
  var threads = int.tryParse(args['threads'] ?? '4') ?? 4;
  if (threads < 1) threads = 1;
  final context = _Context(fixtureDir, modelsDir, libDir,
      args['case'] ?? '', threads);
  _preloadRuntimeDependencies(libDir);

  const fixtureNames = <String>[
    'upright',
    'det',
    'page',
    'line',
    'mri',
    'page_cw180',
  ];
  for (final name in fixtureNames) {
    try {
      context.fixtures[name] =
          _loadFixture(_joinPath(fixtureDir, '$name.rgb'));
    } on Object catch (error) {
      _die('$error');
    }
  }

  KylinOcrBindings bindings;
  try {
    bindings = KylinOcrBindings(libDir: libDir);
  } on Object catch (error) {
    _die('cannot load the native libraries: $error');
  }

  final cases = <_CaseResult>[];
  void add(String id, _CaseResult Function() producer) {
    if (!_caseSelected(context.onlyCase, id)) return;
    final result = producer();
    cases.add(result);
    stderr.writeln('[${result.id}] ${result.name.padRight(22)} '
        '${result.pass ? 'pass' : 'FAIL'}');
    if (!result.pass && result.error.isNotEmpty) {
      stderr.writeln('      ${result.error}');
    }
  }

  add('C01', () => _caseC01(context));
  add('C02', () => _caseCls(context, bindings, false));
  add('C03', () => _caseCls(context, bindings, true));
  add('C04', () => _caseC04(context, bindings));
  add('C05', () => _caseC05(context, bindings));
  add('C06', () => _caseC06(context, bindings));
  add('C07', () => _caseC07(context, bindings));
  add('C08', () => _caseC08(context, bindings));
  if (_caseSelected(context.onlyCase, 'C10')) {
    final result = await _caseC10(context, bindings);
    cases.add(result);
    stderr.writeln('[${result.id}] ${result.name.padRight(22)} '
        '${result.pass ? 'pass' : 'FAIL'}');
    if (!result.pass && result.error.isNotEmpty) {
      stderr.writeln('      ${result.error}');
    }
  }
  add('C11', () => _caseC11(context, bindings));
  add('C12', () => _caseC12(context, bindings));
  add('C17', () => _caseC17(context, bindings));
  add('C18', () => _caseC18(context, bindings));

  var passed = 0;
  var failed = 0;
  for (final result in cases) {
    if (result.pass) {
      passed++;
    } else {
      failed++;
    }
  }

  final coreName = _coreLibraryName();
  final coreSha = _sha256File(_joinPath(libDir, coreName));

  final json = StringBuffer()
    ..writeln('{')
    ..writeln('  "schema": ${_jstr(_schema)},')
    ..writeln('  "lang": "dart",')
    ..writeln('  "sample": ${_jstr(_sampleName)},')
    ..writeln('  "artifact": {"core": ${_jstr(coreName)}, '
        '"sha256": ${_jstr(coreSha)}},')
    ..writeln('  "platform": ${_jstr(_platformName())},')
    ..writeln('  "cases": [');
  for (var i = 0; i < cases.length; i++) {
    final result = cases[i];
    json.write('    {"id": ${_jstr(result.id)}, '
        '"name": ${_jstr(result.name)}, '
        '"status": ${_jstr(result.pass ? 'pass' : 'fail')}, '
        '"detail": ${result.detail}, '
        '"error": ${_jstr(result.error)}}');
    json.write(i + 1 == cases.length ? '\n' : ',\n');
  }
  json
    ..writeln('  ],')
    ..writeln('  "summary": {"total": ${cases.length}, "passed": $passed, '
        '"failed": $failed, "skipped": 0},')
    ..writeln('  "fixtures": ${_jstr(fixtureDir)},')
    ..writeln('  "models": ${_jstr(modelsDir)}')
    ..writeln('}');

  try {
    final file = File(outPath);
    file.parent.createSync(recursive: true);
    file.writeAsStringSync(json.toString(), encoding: utf8);
  } on Object catch (error) {
    _die('cannot write $outPath: $error');
  }
  stderr.writeln('wrote $outPath ($passed/${cases.length} cases pass)');
  exit(failed == 0 ? 0 : 3);
}
