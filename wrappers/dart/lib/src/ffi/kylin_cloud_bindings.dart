library;

import 'dart:convert';
import 'dart:ffi';
import 'dart:io';
import 'dart:typed_data';

import 'package:ffi/ffi.dart';
import 'package:path/path.dart' as p;

/// Thin Dart binding for the additive `kylin_cloud_*` C ABI.
///
/// This file is FFI glue only: struct layout, handle lifecycle, type
/// conversion and error mapping. Vendor profiles, HTTP, limits, audit and
/// trace live in `core/cloud`; none of them are duplicated here.

/// Layout of `KylinCloudBlock` from `core/cloud/include/kylin_cloud.h`.
class KylinCloudBlockLayout {
  static const int bboxOffset = 0;
  static final int bboxBytes = 4 * sizeOf<Float>();

  static final int confidenceOffset = bboxOffset + bboxBytes;
  static final int hasBboxOffset = confidenceOffset + sizeOf<Float>();
  static final int hasConfidenceOffset = hasBboxOffset + sizeOf<Int32>();
  static final int textLenOffset = hasConfidenceOffset + sizeOf<Int32>();
  static final int textOffset = textLenOffset + sizeOf<Int32>();
  static const int textBytes = 1024;
  static final int structBytes = textOffset + textBytes;

  const KylinCloudBlockLayout._();
}

/// Decoded canonical cloud block. Geometry/confidence flags come from core.
class KylinCloudBlock {
  const KylinCloudBlock({
    required this.text,
    required this.bbox,
    required this.confidence,
    required this.hasBbox,
    required this.hasConfidence,
  });

  final String text;
  final Float32List bbox;
  final double confidence;
  final bool hasBbox;
  final bool hasConfidence;

  factory KylinCloudBlock.fromPointer(Pointer<Uint8> ptr) {
    final length = (ptr + KylinCloudBlockLayout.textLenOffset).cast<Int32>().value;
    final count = length < 0
        ? 0
        : (length > KylinCloudBlockLayout.textBytes
            ? KylinCloudBlockLayout.textBytes
            : length);
    final bytes = count == 0
        ? const <int>[]
        : (ptr + KylinCloudBlockLayout.textOffset).cast<Uint8>().asTypedList(count);
    return KylinCloudBlock(
      text: bytes.isEmpty ? '' : utf8.decode(bytes),
      bbox: Float32List.fromList(
        (ptr + KylinCloudBlockLayout.bboxOffset).cast<Float>().asTypedList(4),
      ),
      confidence:
          (ptr + KylinCloudBlockLayout.confidenceOffset).cast<Float>().value,
      hasBbox: (ptr + KylinCloudBlockLayout.hasBboxOffset).cast<Int32>().value != 0,
      hasConfidence:
          (ptr + KylinCloudBlockLayout.hasConfidenceOffset).cast<Int32>().value != 0,
    );
  }
}

/// Decoded token usage. `-1` means the vendor did not report the field.
class KylinCloudUsage {
  const KylinCloudUsage({
    required this.promptTokens,
    required this.completionTokens,
    required this.totalTokens,
  });

  final int promptTokens;
  final int completionTokens;
  final int totalTokens;

  factory KylinCloudUsage.fromPointer(Pointer<Uint8> ptr) => KylinCloudUsage(
        promptTokens: ptr.cast<Int64>().value,
        completionTokens: (ptr + sizeOf<Int64>()).cast<Int64>().value,
        totalTokens: (ptr + 2 * sizeOf<Int64>()).cast<Int64>().value,
      );
}

typedef _KylinCloudCreateNative = Pointer<Void> Function(Pointer<Utf8>, Int32);
typedef _KylinCloudCreateDart = Pointer<Void> Function(Pointer<Utf8>, int);
typedef _KylinCloudSetSinkNative = Int32 Function(
  Pointer<Void>,
  Pointer<NativeFunction<Void Function(Pointer<Void>, Pointer<Void>)>>,
  Pointer<Void>,
);
typedef _KylinCloudSetSinkDart = int Function(
  Pointer<Void>,
  Pointer<NativeFunction<Void Function(Pointer<Void>, Pointer<Void>)>>,
  Pointer<Void>,
);
typedef _KylinCloudRecognizeNative = Int32 Function(
  Pointer<Void>, Pointer<Uint8>, Int32, Pointer<Utf8>, Int32, Pointer<Utf8>,
  Int32, Int32, Pointer<Uint8>, Int32, Pointer<Int32>, Pointer<Uint8>);
typedef _KylinCloudRecognizeDart = int Function(
  Pointer<Void>, Pointer<Uint8>, int, Pointer<Utf8>, int, Pointer<Utf8>,
  int, int, Pointer<Uint8>, int, Pointer<Int32>, Pointer<Uint8>);
typedef _KylinCloudDestroyNative = Void Function(Pointer<Void>);
typedef _KylinCloudDestroyDart = void Function(Pointer<Void>);
typedef _KylinCloudLastErrorNative = Pointer<Utf8> Function();
typedef _KylinCloudAbiVersionNative = Int32 Function();
typedef _KylinCloudAbiVersionDart = int Function();
typedef _KylinCloudResetErrorNative = Void Function();
typedef _KylinCloudResetErrorDart = void Function();

typedef KylinCloudAuditCallback = void Function(Pointer<Void> entry, Pointer<Void> userData);
typedef KylinCloudTraceCallback = void Function(Pointer<Void> entry, Pointer<Void> userData);

/// Optional, explicit binding to `libkylin_cloud`.
///
/// A missing library is an explicit `isAvailable == false` result. There is no
/// pure-Dart fallback and no automatic switch to another cloud channel.
class KylinCloudBindings {
  KylinCloudBindings({String? libDir}) : _libDir = libDir;

  final String? _libDir;
  DynamicLibrary? _library;
  _KylinCloudCreateDart? _create;
  _KylinCloudSetSinkDart? _setAuditSink;
  _KylinCloudSetSinkDart? _setTraceSink;
  _KylinCloudRecognizeDart? _recognize;
  _KylinCloudDestroyDart? _destroy;
  _KylinCloudLastErrorNative? _lastError;
  _KylinCloudAbiVersionDart? _abiVersion;
  _KylinCloudResetErrorDart? _resetError;
  String _loadError = 'cloud library not loaded';

  static String _platformLib() => switch (Abi.current()) {
        Abi.macosX64 || Abi.macosArm64 || Abi.iosArm64 || Abi.iosX64 =>
          'libkylin_cloud.dylib',
        Abi.windowsX64 => 'kylin_cloud.dll',
        _ => 'libkylin_cloud.so',
      };

  bool _ensureLoaded() {
    if (_library != null) return true;
    final name = _platformLib();
    try {
      final path = _libDir == null ? name : p.join(_libDir, name);
      final library = File(path).existsSync()
          ? DynamicLibrary.open(path)
          : DynamicLibrary.open(name);
      _create = library.lookupFunction<_KylinCloudCreateNative,
          _KylinCloudCreateDart>('kylin_cloud_create');
      _setAuditSink = library.lookupFunction<_KylinCloudSetSinkNative,
          _KylinCloudSetSinkDart>('kylin_cloud_set_audit_sink');
      _setTraceSink = library.lookupFunction<_KylinCloudSetSinkNative,
          _KylinCloudSetSinkDart>('kylin_cloud_set_trace_sink');
      _recognize = library.lookupFunction<_KylinCloudRecognizeNative,
          _KylinCloudRecognizeDart>('kylin_cloud_recognize');
      _destroy = library.lookupFunction<_KylinCloudDestroyNative,
          _KylinCloudDestroyDart>('kylin_cloud_destroy');
      _lastError = library.lookupFunction<_KylinCloudLastErrorNative,
          _KylinCloudLastErrorNative>('kylin_cloud_last_error_message');
      _abiVersion = library.lookupFunction<_KylinCloudAbiVersionNative,
          _KylinCloudAbiVersionDart>('kylin_cloud_abi_version');
      _resetError = library.lookupFunction<_KylinCloudResetErrorNative,
          _KylinCloudResetErrorDart>('kylin_cloud_reset_last_error');
      _library = library;
      return true;
    } on ArgumentError catch (error) {
      _loadError = 'kylin_cloud_* symbols are missing: $error';
      return false;
    } on OSError catch (error) {
      _loadError = 'cannot load $name: $error';
      return false;
    }
  }

  bool get isAvailable => _ensureLoaded();
  String get lastLoadError => _loadError;

  int get abiVersion {
    if (!_ensureLoaded()) return -1;
    return _abiVersion!();
  }

  Pointer<Void>? createProfile(Map<String, Object?> profile) {
    if (!_ensureLoaded()) return null;
    final encoded = utf8.encode(jsonEncode(profile));
    final pointer = calloc<Uint8>(encoded.length);
    pointer.asTypedList(encoded.length).setAll(0, encoded);
    try {
      final handle = _create!(pointer.cast<Utf8>(), encoded.length);
      return handle.address == 0 ? null : handle;
    } finally {
      calloc.free(pointer);
    }
  }

  int setAuditSink(
    Pointer<Void> handle,
    Pointer<NativeFunction<Void Function(Pointer<Void>, Pointer<Void>)>> callback,
    Pointer<Void> userData,
  ) {
    if (!_ensureLoaded()) return -1;
    return _setAuditSink!(handle, callback, userData);
  }

  int setTraceSink(
    Pointer<Void> handle,
    Pointer<NativeFunction<Void Function(Pointer<Void>, Pointer<Void>)>> callback,
    Pointer<Void> userData,
  ) {
    if (!_ensureLoaded()) return -1;
    return _setTraceSink!(handle, callback, userData);
  }

  ({List<KylinCloudBlock> blocks, KylinCloudUsage? usage}) recognize(
    Pointer<Void> handle, {
    required Uint8List imageBytes,
    required String mime,
    required String sourcePath,
    int pdfPageCount = -1,
    int maxBlocks = 256,
  }) {
    if (!_ensureLoaded()) {
      throw StateError('Kylin cloud core is unavailable: $_loadError');
    }
    final bytes = calloc<Uint8>(imageBytes.isEmpty ? 1 : imageBytes.length);
    final cMime = mime.toNativeUtf8();
    final cPath = sourcePath.toNativeUtf8();
    final outBlocks = calloc<Uint8>(
      maxBlocks * KylinCloudBlockLayout.structBytes);
    final outCount = calloc<Int32>();
    final outUsage = calloc<Uint8>(3 * sizeOf<Int64>());
    try {
      if (imageBytes.isNotEmpty) {
        bytes.asTypedList(imageBytes.length).setAll(0, imageBytes);
      }
      final code = _recognize!(
        handle,
        bytes,
        imageBytes.length,
        cMime,
        utf8.encode(mime).length,
        cPath,
        utf8.encode(sourcePath).length,
        pdfPageCount,
        outBlocks,
        maxBlocks,
        outCount,
        outUsage,
      );
      if (code != 0) throw StateError(lastError());
      final count = outCount.value;
      final blocks = <KylinCloudBlock>[];
      for (var i = 0; i < count; i++) {
        blocks.add(KylinCloudBlock.fromPointer(
          outBlocks + i * KylinCloudBlockLayout.structBytes,
        ));
      }
      return (
        blocks: blocks,
        usage: count == 0 ? null : KylinCloudUsage.fromPointer(outUsage),
      );
    } finally {
      calloc.free(bytes);
      calloc.free(cMime);
      calloc.free(cPath);
      calloc.free(outBlocks);
      calloc.free(outCount);
      calloc.free(outUsage);
    }
  }

  void destroy(Pointer<Void> handle) {
    if (_ensureLoaded()) _destroy!(handle);
  }

  String lastError() {
    if (!_ensureLoaded()) return _loadError;
    return _lastError!().toDartString();
  }

  void resetLastError() {
    if (_ensureLoaded()) _resetError!();
  }
}
