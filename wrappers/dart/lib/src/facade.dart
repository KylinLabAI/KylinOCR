library facade;

import 'dart:ffi';
import 'dart:io';
import 'package:ffi/ffi.dart';

import 'ffi/kylin_ocr_bindings.dart' as native_bindings;

/// Thin Dart binding over the core generic OCR facade (TODO-021).
/// No OCR, provider selection or vendor logic lives here.

final class _Capabilities extends Struct {
  @Int32() external int hasBbox;
  @Int32() external int hasConfidence;
  @Int32() external int hasReadingOrder;
  @Int32() external int supportsTables;
  @Int32() external int supportsPdf;
  @Int32() external int hasUsage;
  @Int32() external int maxImageBytes;
  @Int32() external int maxImageSidePx;
  @Uint32() external int orientationModes;
  @Int32() external int isOffline;
  @Array(64) external Array<Uint8> vendorModelId;
  @Array(128) external Array<Uint8> languageCoverage;
}

final class _Descriptor extends Struct {
  @Array(96) external Array<Uint8> id;
  @Array(16) external Array<Uint8> type;
  @Array(96) external Array<Uint8> displayName;
  @Uint32() external int platforms;
  @Int32() external int available;
  @Array(256) external Array<Uint8> skipReason;
  @Int32() external int payloadBytes;
  external _Capabilities capabilities;
}

final class _Policy extends Struct {
  @Uint32() external int structSize;
  @Uint32() external int flags;
  @Int32() external int maxImageBytes;
  @Int32() external int maxImageSidePx;
}

final class _Options extends Struct {
  @Uint32() external int structSize;
  external Pointer<Uint8> languageHint;
  @Int32() external int orientationHint;
}

final class _Block extends Struct {
  @Uint32() external int fields;
  @Array(8) external Array<Float> box;
  @Float() external double confidence;
  @Int32() external int readingOrder;
  @Int32() external int textLen;
  @Array(1024) external Array<Uint8> text;
}

final class _Summary extends Struct {
  @Uint32() external int structSize;
  @Uint32() external int fields;
  @Int64() external int usageTokens;
}

typedef _CountNative = Int32 Function();
typedef _CountDart = int Function();
typedef _DescribeNative = Int32 Function(Int32, Pointer<_Descriptor>);
typedef _DescribeDart = int Function(int, Pointer<_Descriptor>);
typedef _FindNative = Int32 Function(Pointer<Uint8>, Pointer<_Descriptor>);
typedef _FindDart = int Function(Pointer<Uint8>, Pointer<_Descriptor>);
typedef _CreateNative = Int32 Function(Pointer<Uint8>, Pointer<Uint8>, Pointer<_Policy>,
    Pointer<Pointer<Void>>);
typedef _CreateDart = int Function(Pointer<Uint8>, Pointer<Uint8>, Pointer<_Policy>,
    Pointer<Pointer<Void>>);
typedef _RecognizeNative = Int32 Function(Pointer<Void>, Pointer<Uint8>, Int32, Int32,
    Pointer<_Options>, Pointer<_Block>, Int32, Pointer<Int32>, Pointer<_Summary>);
typedef _RecognizeDart = int Function(Pointer<Void>, Pointer<Uint8>, int, int,
    Pointer<_Options>, Pointer<_Block>, int, Pointer<Int32>, Pointer<_Summary>);
typedef _DestroyNative = Void Function(Pointer<Void>);
typedef _DestroyDart = void Function(Pointer<Void>);
typedef _ErrorNative = Pointer<Uint8> Function();
typedef _ErrorDart = Pointer<Uint8> Function();

class OcrException implements Exception {
  OcrException(this.code, this.message);
  final int code;
  final String message;
  @override
  String toString() => '$message (code $code)';
}

class Policy {
  const Policy({this.flags = 0, this.maxImageBytes = 0, this.maxImageSidePx = 0});
  final int flags;
  final int maxImageBytes;
  final int maxImageSidePx;
}

class Options {
  const Options({this.languageHint, this.orientationHint = -1});
  final String? languageHint;
  final int orientationHint;
}

class Capabilities {
  Capabilities(this.hasBbox, this.hasConfidence, this.hasReadingOrder, this.supportsTables,
      this.supportsPdf, this.hasUsage, this.isOffline);
  final bool hasBbox;
  final bool hasConfidence;
  final bool hasReadingOrder;
  final bool supportsTables;
  final bool supportsPdf;
  final bool hasUsage;
  final bool isOffline;
}

class Descriptor {
  Descriptor(this.id, this.type, this.available, this.skipReason, this.capabilities);
  final String id;
  final String type;
  final bool available;
  final String skipReason;
  final Capabilities capabilities;
}

class Block {
  Block(this.fields, this.box, this.confidence, this.text);
  final int fields;
  final List<double> box;
  final double confidence;
  final String text;
}

String _arrayText(Array<Uint8> value, int capacity) {
  final bytes = <int>[];
  for (var i = 0; i < capacity; i++) {
    final byte = value[i];
    if (byte == 0) break;
    bytes.add(byte);
  }
  return String.fromCharCodes(bytes);
}

String _pointerText(Pointer<Uint8> value) {
  if (value == nullptr) return '';
  final bytes = <int>[];
  var index = 0;
  while (value[index] != 0) {
    bytes.add(value[index]);
    index++;
  }
  return String.fromCharCodes(bytes);
}

Descriptor _descriptor(Pointer<_Descriptor> pointer) {
  final raw = pointer.ref;
  return Descriptor(
    _arrayText(raw.id, 96), _arrayText(raw.type, 16), raw.available == 1,
    _arrayText(raw.skipReason, 256),
    Capabilities(raw.capabilities.hasBbox == 1, raw.capabilities.hasConfidence == 1,
        raw.capabilities.hasReadingOrder == 1, raw.capabilities.supportsTables == 1,
        raw.capabilities.supportsPdf == 1, raw.capabilities.hasUsage == 1,
        raw.capabilities.isOffline == 1),
  );
}

/// Core facade entry point; every call delegates to `libkylin_ocr_facade`.
class Facade {
  Facade({String? libDir}) {
    final dir = libDir ?? native_bindings.KylinOcrBindings.resolveLibDirSync() ?? '';
    final name = Platform.isWindows
        ? 'kylin_ocr_facade.dll'
        : Platform.isMacOS
            ? 'libkylin_ocr_facade.dylib'
            : 'libkylin_ocr_facade.so';
    final lib = DynamicLibrary.open(dir.isEmpty ? name : '${dir.replaceAll(r'\', '/')}/$name');
    _count = lib.lookupFunction<_CountNative, _CountDart>('kylin_ocr_catalog_count');
    _describe = lib.lookupFunction<_DescribeNative, _DescribeDart>('kylin_ocr_catalog_describe');
    _find = lib.lookupFunction<_FindNative, _FindDart>('kylin_ocr_catalog_find');
    _create = lib.lookupFunction<_CreateNative, _CreateDart>('kylin_ocr_engine_create');
    _recognize = lib.lookupFunction<_RecognizeNative, _RecognizeDart>('kylin_ocr_engine_recognize');
    _destroy = lib.lookupFunction<_DestroyNative, _DestroyDart>('kylin_ocr_engine_destroy');
    _error = lib.lookupFunction<_ErrorNative, _ErrorDart>('kylin_ocr_engine_last_error_message');
  }

  late final _CountDart _count;
  late final _DescribeDart _describe;
  late final _FindDart _find;
  late final _CreateDart _create;
  late final _RecognizeDart _recognize;
  late final _DestroyDart _destroy;
  late final _ErrorDart _error;

  void check(int code) {
    if (code != 0) throw OcrException(code, _pointerText(_error()));
  }

  Pointer<Uint8> utf8(String value) {
    if (value.isEmpty) return nullptr.cast<Uint8>();
    final units = value.codeUnits..add(0);
    final pointer = calloc<Uint8>(units.length);
    for (var i = 0; i < units.length; i++) {
      pointer[i] = units[i] & 0xff;
    }
    return pointer;
  }

  List<Descriptor> catalog() {
    final result = <Descriptor>[];
    final count = _count();
    for (var index = 0; index < count; index++) {
      final descriptor = calloc<_Descriptor>();
      check(_describe(index, descriptor));
      result.add(_descriptor(descriptor));
      calloc.free(descriptor);
    }
    return result;
  }

  Descriptor find(String id) {
    final descriptor = calloc<_Descriptor>();
    check(_find(utf8(id), descriptor));
    return _descriptor(descriptor);
  }

  Engine create(String type, String implementationId, [Policy policy = const Policy()]) {
    final raw = calloc<_Policy>()
      ..ref.structSize = sizeOf<_Policy>()
      ..ref.flags = policy.flags
      ..ref.maxImageBytes = policy.maxImageBytes
      ..ref.maxImageSidePx = policy.maxImageSidePx;
    final engine = calloc<Pointer<Void>>();
    check(_create(utf8(type), utf8(implementationId), raw, engine));
    return Engine(this, engine.value);
  }
}

class Engine {
  Engine(this.facade, this.handle);

  final Facade facade;
  final Pointer<Void> handle;
  bool _closed = false;

  List<Block> recognize(Pointer<Uint8> rgb, int width, int height,
      [Options options = const Options()]) {
    final count = calloc<Int32>();
    final probe = facade._recognize(
        handle, rgb, width, height, nullptr, nullptr, 0, count, nullptr);
    if (probe != 0 && probe != 7) facade.check(probe);
    if (count.value == 0) return const <Block>[];
    final blocks = calloc<_Block>(count.value);
    final summary = calloc<_Summary>()..ref.structSize = sizeOf<_Summary>();
    final rawOptions = calloc<_Options>()
      ..ref.structSize = sizeOf<_Options>()
      ..ref.languageHint = facade.utf8(options.languageHint ?? '')
      ..ref.orientationHint = options.orientationHint;
    facade.check(facade._recognize(handle, rgb, width, height, rawOptions,
        blocks, count.value, count, summary));
    final result = <Block>[];
    for (var i = 0; i < count.value; i++) {
      final block = blocks[i];
      result.add(Block(block.fields, [for (var j = 0; j < 8; j++) block.box[j]],
          block.confidence, _arrayText(block.text, block.textLen.clamp(0, 1024))));
    }
    return result;
  }

  void close() {
    if (_closed) return;
    facade._destroy(handle);
    _closed = true;
  }
}
