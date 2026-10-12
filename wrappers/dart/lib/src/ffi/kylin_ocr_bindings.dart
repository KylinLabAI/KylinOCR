import 'dart:convert';
import 'dart:ffi';
import 'dart:io';
import 'dart:isolate';
import 'dart:typed_data';

import 'package:ffi/ffi.dart';
import 'package:path/path.dart' as p;

/// Memory layout of the C `KylinOcrResult` struct (from `core/local/.../kylin_ocr.h`):
//
// ```c
// typedef struct {
//   float box[8];       // 4 corner points, clockwise from top-left
//   int   text_len;     // UTF-8 byte length of `text` (authoritative)
//   char  text[1024];   // recognized UTF-8 text
//   float confidence;   // 0.0 – 1.0
// } KylinOcrResult;
// ```
//
// `float`/`int` are 4-byte aligned; the struct has **no internal padding**.
// We read fields by fixed byte offsets rather than relying on a generated
// `@Packed()` struct to avoid padding surprises. `text` is read via the
// authoritative `text_len` (UTF-8 bytes), not NUL termination.
class KylinOcrResult {
  /// box: 8 floats × 4 bytes = 32 bytes, starting at offset 0.
  static const int boxOffset = 0;
  static const int boxBytes = 32;

  /// text_len: 1 int = 4 bytes, starting at offset 32.
  static const int textLenOffset = 32;

  /// text: 1024 bytes, starting at offset 36.
  static const int textOffset = 36;
  static const int textBytes = 1024;

  /// confidence: 1 float = 4 bytes, starting at offset 1060.
  static const int confidenceOffset = 1060;
  static const int structBytes = 1064;

  final Float32List box;
  final String text;
  final double confidence;

  KylinOcrResult(this.box, this.text, this.confidence);

  /// Marshals one `KylinOcrResult` out of a raw native buffer. The text is
  /// decoded from exactly `text_len` UTF-8 bytes (authoritative), so embedded
  /// NULs or absence of NUL are handled correctly.
  factory KylinOcrResult.fromPointer(Pointer<Uint8> ptr) {
    final box = (ptr + boxOffset).cast<Float>().asTypedList(8);
    final textLen = (ptr + textLenOffset).cast<Int32>().value;
    // Defensive clamp: trust the contract (text_len <= 1023) but never read
    // past the 1024-byte text buffer into the neighbouring struct.
    final len = textLen > 0 ? (textLen < textBytes ? textLen : textBytes) : 0;
    final textData = len > 0
        ? (ptr + textOffset).cast<Uint8>().asTypedList(len)
        : const <int>[];
    final text = textData.isEmpty ? '' : utf8.decode(textData);
    final confidence = (ptr + confidenceOffset).cast<Float>().value;
    return KylinOcrResult(
      Float32List.fromList(box),
      text,
      confidence,
    );
  }
}

/// Native function signatures.
typedef _KylinOcrCreateNative = Pointer<Void> Function(
  Pointer<Utf8> det,
  Pointer<Utf8> rec,
  Pointer<Utf8> dict,
);
typedef _KylinOcrCreate = Pointer<Void> Function(
  Pointer<Utf8> det,
  Pointer<Utf8> rec,
  Pointer<Utf8> dict,
);

typedef _KylinOcrRecognizeNative = Int32 Function(
  Pointer<Void> handle,
  Pointer<Uint8> rgb,
  Int32 width,
  Int32 height,
  Pointer<Void> outResults,
  Int32 maxResults,
  Pointer<Int32> outCount,
);
typedef _KylinOcrRecognize = int Function(
  Pointer<Void> handle,
  Pointer<Uint8> rgb,
  int width,
  int height,
  Pointer<Void> outResults,
  int maxResults,
  Pointer<Int32> outCount,
);

typedef _KylinOcrDestroyNative = Void Function(Pointer<Void> handle);
typedef _KylinOcrDestroy = void Function(Pointer<Void> handle);

typedef _KylinImageRotate180Native = Void Function(
  Pointer<Uint8> src,
  Int32 width,
  Int32 height,
  Pointer<Uint8> out,
);
typedef _KylinImageRotate180 = void Function(
  Pointer<Uint8> src,
  int width,
  int height,
  Pointer<Uint8> out,
);

typedef _KylinOcrLastErrorNative = Pointer<Utf8> Function();
typedef _KylinOcrLastError = Pointer<Utf8> Function();

typedef _KylinClsCreateNative = Pointer<Void> Function(Pointer<Utf8> modelPath);
typedef _KylinClsCreate = Pointer<Void> Function(Pointer<Utf8> modelPath);

typedef _KylinClsClassifyNative = Int32 Function(
  Pointer<Void> handle,
  Pointer<Uint8> rgb,
  Int32 width,
  Int32 height,
);
typedef _KylinClsClassify = int Function(
  Pointer<Void> handle,
  Pointer<Uint8> rgb,
  int width,
  int height,
);

typedef _KylinClsDestroyNative = Void Function(Pointer<Void> handle);
typedef _KylinClsDestroy = void Function(Pointer<Void> handle);

/// Platform-aware loader for the Kylin OCR shared libraries.
///
/// The combined `libkylin_ocr` is required; `libkylin_cls` (rotation) is
/// optional — if it (or its model) is missing the rotation step is skipped
/// gracefully (matches the 5 native bridges' behaviour).
class KylinOcrBindings {
  /// Maps a logical library name (`kylin_ocr`, `kylin_cls`) to the platform
  /// shared-object filename.
  static String _platformLib(String name) {
    assert(
      name == 'kylin_ocr' || name == 'kylin_cls',
      'unknown lib $name',
    );
    if (name == 'kylin_ocr') {
      return switch (Abi.current()) {
        // iOS / macOS use the framework-less dylib produced by build-core.
        Abi.macosX64 || Abi.macosArm64 => 'libkylin_ocr.dylib',
        Abi.iosArm64 || Abi.iosX64 => 'libkylin_ocr.dylib',
        Abi.linuxX64 || Abi.linuxArm64 => 'libkylin_ocr.so',
        Abi.androidArm64 ||
        Abi.androidX64 ||
        Abi.androidArm => 'libkylin_ocr.so',
        Abi.windowsX64 => 'kylin_ocr.dll',
        _ => 'libkylin_ocr.so',
      };
    } else {
      return switch (Abi.current()) {
        Abi.macosX64 || Abi.macosArm64 => 'libkylin_cls.dylib',
        Abi.iosArm64 || Abi.iosX64 => 'libkylin_cls.dylib',
        Abi.linuxX64 || Abi.linuxArm64 => 'libkylin_cls.so',
        Abi.androidArm64 ||
        Abi.androidX64 ||
        Abi.androidArm => 'libkylin_cls.so',
        Abi.windowsX64 => 'kylin_cls.dll',
        _ => 'libkylin_cls.so',
      };
    }
  }

  late final DynamicLibrary _ocrLib;
  DynamicLibrary? _clsLib;
  String? _libDir;

  late final _KylinOcrCreate _create;
  late final _KylinOcrRecognize _recognize;
  late final _KylinOcrDestroy _destroy;
  late final _KylinImageRotate180 _rotate180;
  late final _KylinOcrLastError _ocrLastError;

  _KylinClsCreate? _clsCreate;
  _KylinClsClassify? _clsClassify;
  _KylinClsDestroy? _clsDestroy;

  /// Loads `libkylin_ocr` (required). `libkylin_cls` is loaded only when
  /// [enableCls] is true; failure is non-fatal (rotation simply disabled).
  ///
  /// [libDir] lets the caller point at the directory where the native
  /// libraries were staged (e.g. `kylin_ocr/lib/<os>/<arch>` populated by the
  /// Option-B fetch script). When null, the bare library name is opened and
  /// resolved via the platform loader search path (PATH / dyld).
  KylinOcrBindings({bool enableCls = true, String? libDir}) {
    _libDir = libDir;
    _ocrLib = _open(_platformLib('kylin_ocr'));
    _create = _ocrLib.lookupFunction<_KylinOcrCreateNative, _KylinOcrCreate>(
      'kylin_ocr_create',
    );
    _recognize = _ocrLib.lookupFunction<_KylinOcrRecognizeNative,
        _KylinOcrRecognize>('kylin_ocr_recognize');
    _destroy = _ocrLib.lookupFunction<_KylinOcrDestroyNative, _KylinOcrDestroy>(
      'kylin_ocr_destroy',
    );
    _rotate180 = _ocrLib.lookupFunction<_KylinImageRotate180Native,
        _KylinImageRotate180>('kylin_image_rotate180');
    _ocrLastError = _ocrLib.lookupFunction<_KylinOcrLastErrorNative,
        _KylinOcrLastError>('kylin_ocr_last_error_message');

    if (enableCls) {
      try {
        _clsLib = _open(_platformLib('kylin_cls'));
        _clsCreate = _clsLib!
            .lookupFunction<_KylinClsCreateNative, _KylinClsCreate>(
          'kylin_cls_create',
        );
        _clsClassify = _clsLib!
            .lookupFunction<_KylinClsClassifyNative, _KylinClsClassify>(
          'kylin_cls_classify',
        );
        _clsDestroy = _clsLib!
            .lookupFunction<_KylinClsDestroyNative, _KylinClsDestroy>(
          'kylin_cls_destroy',
        );
      } on Object {
        // Rotation disabled — graceful, exactly like the native bridges.
        _clsLib = null;
        _clsCreate = null;
        _clsClassify = null;
        _clsDestroy = null;
      }
    }
  }

  /// Resolves the directory holding the native core for THIS host.
  ///
  /// Under the layered model the core is published as its own `<os>-<arch>`
  /// slice and `kyart` assembles it into the VERSION directory beside the
  /// language views. This package is published at `<version>/dart/`, so the core
  /// lands at `<version>/lib/<slug>/` — two levels up from this package's `lib/`
  /// root. The slug is the STORE convention (`darwin-x64`), NOT the old Option-B
  /// `macos/x86_64`: the slot is materialized under the store name.
  ///
  /// Falls back to the legacy in-package staging (`<pkg>/lib/<os>/<arch>`, the
  /// shape the legacy Option-B vendored layout produced) so a fat package still works,
  /// and returns null when the package root cannot be resolved (the platform
  /// loader search path is then used).
  static Future<String?> resolveLibDir() async {
    try {
      final uri = await Isolate.resolvePackageUri(Uri.parse('package:kylin_ocr/'));
      if (uri == null) return null;
      final root = uri.toFilePath();
      // 1) assembled version root (A′)
      final assembled =
          p.normalize(p.join(root, '..', '..', 'lib', _storeSlug()));
      if (Directory(assembled).existsSync()) return assembled;
      // 2) legacy Option-B staging inside the package
      final osKey = switch (Abi.current()) {
        Abi.macosX64 || Abi.macosArm64 || Abi.iosArm64 || Abi.iosX64 => 'macos',
        // Both desktop Linux and Android ship .so and are staged under `linux`
        // by the legacy Option-B staging step (Python reports "Linux" on Android), so
        // they share the same subdirectory to keep the staged path aligned.
        Abi.linuxX64 ||
        Abi.linuxArm64 ||
        Abi.androidArm64 ||
        Abi.androidX64 ||
        Abi.androidArm =>
          'linux',
        Abi.windowsX64 => 'windows',
        _ => 'linux',
      };
      final archKey = switch (Abi.current()) {
        Abi.macosX64 ||
        Abi.linuxX64 ||
        Abi.windowsX64 ||
        Abi.androidX64 ||
        Abi.iosX64 =>
          'x86_64',
        _ => 'arm64',
      };
      return p.join(root, 'lib', osKey, archKey);
    } on Object {
      return null;
    }
  }

  /// The store's `<os>-<arch>` slug for the current ABI — the same words
  /// `publish.py` / `dedup.py` use (`darwin`, `linux`, `windows`, `android`,
  /// `ios`, `ohos`; `x64`, `arm64`). The core slot is materialized under this
  /// exact name, so the binding must look for this directory (NOT `macos/x86_64`).
  static String _storeSlug() {
    final os = switch (Abi.current()) {
      Abi.macosX64 || Abi.macosArm64 => 'darwin',
      Abi.iosArm64 || Abi.iosX64 => 'ios',
      Abi.windowsX64 => 'windows',
      Abi.androidArm64 || Abi.androidX64 || Abi.androidArm => 'android',
      _ => 'linux',
    };
    final arch = switch (Abi.current()) {
      Abi.macosX64 ||
      Abi.linuxX64 ||
      Abi.windowsX64 ||
      Abi.androidX64 ||
      Abi.iosX64 =>
        'x64',
      _ => 'arm64',
    };
    return '$os-$arch';
  }

  DynamicLibrary _open(String name) {
    if (_libDir != null) {
      final full = p.join(_libDir!, name);
      if (File(full).existsSync()) {
        return DynamicLibrary.open(full);
      }
    }
    // Not staged locally: let the platform loader resolve it via its search
    // path (LD_LIBRARY_PATH / dyld / PATH). A failure propagates as the
    // ArgumentError DynamicLibrary.open throws — the optional cls load treats
    // that as "unavailable", while for kylin_ocr it is a real misconfiguration
    // the caller must see. (Retrying the same name here was a no-op, and its
    // assert tripped on Windows where the file is `kylin_ocr.dll`.)
    return DynamicLibrary.open(name);
  }

  /// Creates the combined det+rec engine. Returns `null` on failure
  /// (e.g. missing ONNX model / directory).
  Pointer<Void>? createOcr(
    String detModel,
    String recModel,
    String dictPath,
  ) {
    final det = detModel.toNativeUtf8();
    final rec = recModel.toNativeUtf8();
    final dict = dictPath.toNativeUtf8();
    try {
      final handle = _create(det, rec, dict);
      return handle.address == 0 ? null : handle;
    } finally {
      calloc.free(det);
      calloc.free(rec);
      calloc.free(dict);
    }
  }

  /// Runs the full det → crop → rec pipeline.
  ///
  /// [rgb] must be RGB, HWC layout, uint8, length == [width] * [height] * 3.
  /// [outResults] is a caller-allocated buffer of [maxResults] ×
  /// [KylinOcrResult.structBytes] bytes. Returns the result count, or -1 on
  /// error.
  int recognize(
    Pointer<Void> handle,
    Uint8List rgb,
    int width,
    int height,
    Pointer<Void> outResults,
    int maxResults,
    Pointer<Int32> outCount,
  ) {
    final nativeRgb = calloc<Uint8>(rgb.length);
    nativeRgb.asTypedList(rgb.length).setAll(0, rgb);
    try {
      return _recognize(
        handle,
        nativeRgb,
        width,
        height,
        outResults,
        maxResults,
        outCount,
      );
    } finally {
      calloc.free(nativeRgb);
    }
  }

  void destroyOcr(Pointer<Void> handle) => _destroy(handle);

  /// Rotates an RGB HWC image 180° using the **native core** (keeps all
  /// pixel computation in core per kylin-sdk-architecture.md). Returns a new
  /// buffer of [rgb.length] bytes.
  Uint8List rotate180(Uint8List rgb, int width, int height) {
    final src = calloc<Uint8>(rgb.length);
    src.asTypedList(rgb.length).setAll(0, rgb);
    final out = calloc<Uint8>(rgb.length);
    try {
      _rotate180(src, width, height, out);
      return Uint8List.fromList(out.asTypedList(rgb.length));
    } finally {
      calloc.free(src);
      calloc.free(out);
    }
  }

  /// Last error message from the native ocr module (thread-local).
  String lastError() => _ocrLastError().toDartString();

  /// Creates the cls (rotation) engine, or `null` if cls is unavailable.
  Pointer<Void>? createCls(String clsModel) {
    if (_clsCreate == null) return null;
    final model = clsModel.toNativeUtf8();
    try {
      final handle = _clsCreate!(model);
      return handle.address == 0 ? null : handle;
    } finally {
      calloc.free(model);
    }
  }

  /// Classifies text direction: 0 = upright, 1 = upside-down (180°),
  /// -1 = error. Returns `null` when cls is unavailable.
  int? classify(Pointer<Void> handle, Uint8List rgb, int width, int height) {
    if (_clsClassify == null) return null;
    final nativeRgb = calloc<Uint8>(rgb.length);
    nativeRgb.asTypedList(rgb.length).setAll(0, rgb);
    try {
      return _clsClassify!(handle, nativeRgb, width, height);
    } finally {
      calloc.free(nativeRgb);
    }
  }

  void destroyCls(Pointer<Void> handle) => _clsDestroy?.call(handle);

  /// Whether rotation classification is available in this build.
  bool get clsAvailable => _clsClassify != null;
}
