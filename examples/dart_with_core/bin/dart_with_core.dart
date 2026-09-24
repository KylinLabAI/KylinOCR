// dart_with_core — run the Kylin cls engine on a single image from Dart.
//
// Demonstrates the zero-wrapper C ABI path from Dart: instead of going through
// package:kylin_ocr's OcrEngine facade, this demo loads libkylin_cls directly
// via dart:ffi and drives the same create / operate / destroy lifecycle as
// examples/core_only_cpp/main.cpp:
//
//   kylin_cls_create(model_path) -> kylin_cls_classify(handle, rgb, w, h)
//   -> kylin_cls_destroy(handle)
//
// The engine classifies text direction (0 = upright, 1 = upside-down / 180°).
//
// Prerequisites (see README.md):
//   1. python3 scripts/build.py build --platform <slug> --lang cpp
//      -> stages build/<slug>/release/stage/lib/libkylin_cls*
//   2. a cls ONNX model, e.g. core/local/models/cls/ch_ppocr_mobile_v2.0_cls.onnx
//
// Usage:
//   dart run bin/dart_with_core.dart <image> [<cls-model.onnx>]
//
// Exit codes: 0 = ok, 1 = runtime error, 2 = usage error.
library;

import 'dart:ffi';
import 'dart:io';
import 'dart:typed_data';

import 'package:ffi/ffi.dart';

// --- C ABI bindings (kylin_cls.h) -----------------------------------------
typedef _ClsCreateNative = Pointer<Void> Function(Pointer<Utf8> modelPath);
typedef _ClsCreateDart = Pointer<Void> Function(Pointer<Utf8> modelPath);
typedef _ClsClassifyNative = Int32 Function(
    Pointer<Void> handle, Pointer<Uint8> rgb, Int32 width, Int32 height);
typedef _ClsClassifyDart = int Function(
    Pointer<Void> handle, Pointer<Uint8> rgb, int width, int height);
typedef _ClsDestroyNative = Void Function(Pointer<Void> handle);
typedef _ClsDestroyDart = void Function(Pointer<Void> handle);

const int _exitOk = 0;
const int _exitError = 1;
const int _exitUsage = 2;

/// Shared-library filename for the current platform (as staged by
/// scripts/build.py into `build/<slug>/release/stage/lib`).
String? _libFileName(String os) => switch (os) {
      'macos' => 'libkylin_cls.dylib',
      'linux' => 'libkylin_cls.so',
      'windows' => 'kylin_cls.dll',
      _ => null,
    };

/// Platform slugs to probe, in order (Engine §3 matrix naming).
List<String> _hostSlugs(String os) => switch (os) {
      'macos' => const ['darwin-arm64', 'darwin-x64'],
      'linux' => const ['linux-x64', 'linux-arm64'],
      'windows' => const ['windows-x64'],
      _ => const [],
    };

/// Resolve `<repo>/build/<slug>/release/stage/lib/libkylin_cls.*`, or null if missing.
String? _findCoreLibrary(String repoRoot) {
  final name = _libFileName(Platform.operatingSystem);
  final slugs = _hostSlugs(Platform.operatingSystem);
  if (name == null || slugs.isEmpty) {
    stderr.writeln('error: no libkylin_cls variant for ${Platform.operatingSystem}');
    return null;
  }
  for (final slug in slugs) {
    final candidate = File('$repoRoot/build/$slug/release/stage/lib/$name');
    if (candidate.existsSync()) return candidate.path;
  }
  stderr.writeln('error: $name not found. Run '
      '`python3 scripts/build.py build --platform <slug> --lang cpp` first '
      '(see README.md).');
  return null;
}

/// Minimal raw RGB (HWC) holder, mirroring core_only_cpp/main.cpp's RawImage.
class _RawImage {
  int width = 0;
  int height = 0;
  Uint8List rgb = Uint8List(0);
}

/// Load a tiny raw RGB file: width,height as int32 LE, then W*H*3 RGB bytes.
bool _loadRawRgb(String path, _RawImage out) {
  File? file;
  try {
    file = File(path);
    if (!file.existsSync()) return false;
  } on FileSystemException {
    return false;
  }
  final bytes = file.readAsBytesSync();
  if (bytes.length < 8) return false;
  final bd = ByteData.sublistView(bytes);
  out.width = bd.getInt32(0, Endian.little);
  out.height = bd.getInt32(4, Endian.little);
  final n = out.width * out.height * 3;
  if (n <= 0 || bytes.length < 8 + n) return false;
  out.rgb = Uint8List.sublistView(bytes, 8, 8 + n);
  return true;
}

// Async main's returned int is NOT used as the process exit code on all SDK
// versions, so route it through dart:io's exitCode explicitly (0/1/2 contract).
Future<void> main(List<String> args) async {
  exitCode = await _run(args);
}

Future<int> _run(List<String> args) async {
  if (args.length < 1 || args.length > 2) {
    stderr.writeln(
        'usage: dart run bin/dart_with_core.dart <image> [<cls-model.onnx>]');
    return _exitUsage;
  }
  final imagePath = args[0];
  // Default to the SDK-bundled cls model when the caller does not override.
  final modelPath = args.length >= 2
      ? args[1]
      : 'core/local/models/cls/ch_ppocr_mobile_v2.0_cls.onnx';

  // Repo root derived from this script's own location
  // (…/examples/dart_with_core/bin/dart_with_core.dart -> …/KylinOCR), so the
  // demo runs from any CWD.
  final repoRoot = File(Platform.script.toFilePath())
      .parent
      .parent
      .parent
      .parent
      .path;
  final resolvedModel = File(modelPath).isAbsolute
      ? modelPath
      : '$repoRoot/$modelPath';

  final libPath = _findCoreLibrary(repoRoot);
  if (libPath == null) return _exitError;

  final img = _RawImage();
  if (!_loadRawRgb(imagePath, img)) {
    stderr.writeln("error: cannot load raw RGB image '$imagePath'");
    return _exitError;
  }

  if (!File(resolvedModel).existsSync()) {
    stderr.writeln("error: cls model not found: '$resolvedModel'");
    return _exitError;
  }

  // Wrapping the FFI section keeps the 0/1/2 exit-code contract intact: a
  // missing native library, an unresolved symbol, or a failed create/classify
  // is reported as a readable error and exits 1 instead of an unhandled stack.
  late final DynamicLibrary lib;
  try {
    lib = DynamicLibrary.open(libPath);
  } catch (e) {
    stderr.writeln('error: failed to load $libPath ($e). '
        'Check the runtime library lookup note in README.md '
        '(DYLD_LIBRARY_PATH if the ONNX Runtime dependency is unresolved).');
    return _exitError;
  }

  final clsCreate = lib.lookupFunction<_ClsCreateNative, _ClsCreateDart>(
      'kylin_cls_create');
  final clsClassify =
      lib.lookupFunction<_ClsClassifyNative, _ClsClassifyDart>(
          'kylin_cls_classify');
  final clsDestroy = lib.lookupFunction<_ClsDestroyNative, _ClsDestroyDart>(
      'kylin_cls_destroy');

  final modelPtr = resolvedModel.toNativeUtf8();
  final rgbPtr = calloc<Uint8>(img.rgb.length);
  rgbPtr.asTypedList(img.rgb.length).setAll(0, img.rgb);
  try {
    final handle = clsCreate(modelPtr);
    if (handle == nullptr) {
      stderr.writeln("error: kylin_cls_create failed (model '$resolvedModel')");
      return _exitError;
    }
    try {
      final label = clsClassify(handle, rgbPtr, img.width, img.height);
      if (label < 0) {
        stderr.writeln('error: kylin_cls_classify failed');
        return _exitError;
      }
      stdout.writeln(
          'label=$label ${label == 1 ? '(180, rotate before OCR)' : '(0, upright)'}');
      return _exitOk;
    } finally {
      clsDestroy(handle);
    }
  } finally {
    calloc.free(rgbPtr);
    calloc.free(modelPtr);
  }
}
