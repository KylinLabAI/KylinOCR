import 'dart:ffi';
import 'dart:io';
import 'dart:typed_data';

import 'package:ffi/ffi.dart';
import 'package:image/image.dart' as img;

import '../ffi/kylin_ocr_bindings.dart';
import '../ocr_exceptions.dart';
import '../ocr_config.dart';
import '../ocr_provider.dart';
import '../ocr_text_block.dart';

/// Local AI model OCR provider — runs a bundled OCR model fully on-device.
///
/// This provider delegates to the **C/C++ core** (`libkylin_ocr`) via
/// `dart:ffi`. The core links det + rec (PP-OCR style) and is shared across
/// all language SDKs; only the FFI binding differs per language.
///
/// Direction handling matches the 5 native bridges: `libkylin_ocr` is
/// **upright-only**, so when `libkylin_cls` + its model are present the
/// image is rotated 180° before recognition if the classifier reports
/// upside-down. If cls is unavailable the rotation is skipped gracefully
/// (exactly like `kylin_cls_classify` returning -1 on a native bridge).
///
/// Images never leave the device — this is a fully offline,
/// privacy-preserving provider.
class LocalAiOcrProvider implements OcrProvider {
  /// Directory containing the ONNX models:
  /// `ch_PP-OCRv4_det_infer.onnx`, `ch_PP-OCRv4_rec_infer.onnx`,
  /// `ppocr_keys_v1.txt`, and optionally `ch_ppocr_mobile_v2.0_cls.onnx`.
  ///
  /// Must be supplied by the app. The SDK bundles the models under
  /// `assets/models/`; copy them to a writable dir via
  /// `KylinOcrModels.ensure(getApplicationSupportDirectory())` and pass the
  /// returned path here. When `null` the provider reports itself unavailable.
  final String? modelDir;

  /// Optional explicit path to the cls (rotation) model. Defaults to
  /// `<modelDir>/ch_ppocr_mobile_v2.0_cls.onnx`.
  final String? clsModelPath;

  /// Max number of text blocks returned per image.
  final int maxResults;

  KylinOcrBindings? _bindings;
  String? _libDir;

  // Cache a positive availability probe so repeated checks (e.g. a UI provider
  // list polling `OcrEngine.availability()`) don't re-open the native lib and
  // rebuild the engine every call. Only the success path is cached — a false
  // result is recomputed next time in case models/libs appear later.
  bool? _availabilityCache;

  LocalAiOcrProvider({
    this.modelDir,
    this.clsModelPath,
    this.maxResults = 256,
  });

  Future<KylinOcrBindings> _ensureBindings() async {
    if (_bindings != null) return _bindings!;
    // Resolve the Option-B vendored native lib dir (kylin_ocr/lib/<os>/<arch>).
    _libDir ??= await KylinOcrBindings.resolveLibDir();
    _bindings = KylinOcrBindings(enableCls: true, libDir: _libDir);
    return _bindings!;
  }

  @override
  OcrEngineType get type => OcrEngineType.localAi;

  String get _detModel =>
      _join(modelDir, 'ch_PP-OCRv4_det_infer.onnx');
  String get _recModel =>
      _join(modelDir, 'ch_PP-OCRv4_rec_infer.onnx');
  String get _dictPath => _join(modelDir, 'ppocr_keys_v1.txt');
  String get _clsModel =>
      clsModelPath ?? _join(modelDir, 'ch_ppocr_mobile_v2.0_cls.onnx');

  static String _join(String? dir, String name) =>
      dir == null ? name : '$dir/$name';

  bool _modelsPresent() {
    if (modelDir == null) return false;
    return File(_detModel).existsSync() &&
        File(_recModel).existsSync() &&
        File(_dictPath).existsSync();
  }

  @override
  Future<bool> isAvailable() async {
    if (_availabilityCache != null) return _availabilityCache!;
    if (!_modelsPresent()) return false;
    var ok = false;
    try {
      // Probe: can we open the native lib and create the engine?
      _bindings ??= await _ensureBindings();
      final handle = _bindings!.createOcr(_detModel, _recModel, _dictPath);
      if (handle == null) return false;
      _bindings!.destroyOcr(handle);
      ok = true;
    } on Object {
      return false;
    }
    // Only cache success; a false probe is recomputed if conditions change.
    if (ok) _availabilityCache = true;
    return ok;
  }

  @override
  Future<List<OcrTextBlock>> recognize(String imagePath) async {
    if (modelDir == null || !_modelsPresent()) {
      throw KylinOcrException(
        'LocalAiOcrProvider: model directory not configured or models '
        'missing. Set LocalAiOcrProvider(modelDir: ...) with det/rec/dict '
        'ONNX models.',
      );
    }

    final file = File(imagePath);
    if (!await file.exists()) {
      throw KylinOcrException('Image not found', FileSystemException(imagePath));
    }

    final bytes = await file.readAsBytes();
    final decoded = img.decodeImage(bytes);
    if (decoded == null) {
      throw KylinOcrException('Unsupported or corrupt image: $imagePath');
    }

    // RGB, HWC layout, uint8 — the exact pixel format the C ABI expects.
    final Uint8List rgb = Uint8List(decoded.width * decoded.height * 3);
    var i = 0;
    for (var y = 0; y < decoded.height; y++) {
      for (var x = 0; x < decoded.width; x++) {
        final p = decoded.getPixel(x, y);
        rgb[i++] = p.r.toInt();
        rgb[i++] = p.g.toInt();
        rgb[i++] = p.b.toInt();
      }
    }
    final width = decoded.width;
    final height = decoded.height;

    try {
      _bindings ??= await _ensureBindings();
    } on Object catch (e) {
      throw KylinOcrException(
        'Failed to load native OCR library (libkylin_ocr).',
        e,
      );
    }
    final b = _bindings!;

    // Optional rotation: cls before pipeline (matches native bridges).
    Uint8List working = rgb;
    Pointer<Void>? clsHandle;
    if (b.clsAvailable && File(_clsModel).existsSync()) {
      clsHandle = b.createCls(_clsModel);
      if (clsHandle != null) {
        try {
          final dir = b.classify(clsHandle, working, width, height);
          if (dir == 1) {
            working = _rotate180(working, width, height);
          }
          // dir == 0 (upright) or -1 (error) → no rotation.
        } finally {
          b.destroyCls(clsHandle);
        }
      }
    }

    final handle = b.createOcr(_detModel, _recModel, _dictPath);
    if (handle == null) {
      throw KylinOcrException(
        'Failed to create OCR engine (missing/invalid ONNX models).',
      );
    }

    try {
      final outBuffer = calloc<Uint8>(
        maxResults * KylinOcrResult.structBytes,
      );
      final countPtr = calloc<Int32>();
      try {
        final ret = b.recognize(
          handle,
          working,
          width,
          height,
          outBuffer.cast<Void>(),
          maxResults,
          countPtr,
        );
        if (ret < 0) {
          throw KylinOcrException('kylin_ocr_recognize failed (ret=$ret).');
        }
        final count = countPtr.value;
        final blocks = <OcrTextBlock>[];
        final structPtr = outBuffer.cast<Uint8>();
        for (var k = 0; k < count; k++) {
          final r = KylinOcrResult.fromPointer(
            structPtr + (k * KylinOcrResult.structBytes),
          );
          if (r.text.isEmpty) continue;
          blocks.add(_toBlock(r));
        }
        return blocks;
      } finally {
        calloc.free(outBuffer);
        calloc.free(countPtr);
      }
    } finally {
      b.destroyOcr(handle);
    }
  }

  /// Rotates an RGB HWC buffer 180° (used when cls reports upside-down).
  Uint8List _rotate180(Uint8List src, int w, int h) {
    final dst = Uint8List(src.length);
    const c = 3;
    for (var y = 0; y < h; y++) {
      for (var x = 0; x < w; x++) {
        final si = (y * w + x) * c;
        final di = ((h - 1 - y) * w + (w - 1 - x)) * c;
        dst[di] = src[si];
        dst[di + 1] = src[si + 1];
        dst[di + 2] = src[si + 2];
      }
    }
    return dst;
  }

  /// Convert a native [KylinOcrResult] to the universal [OcrTextBlock].
  ///
  /// `box[8]` is 4 corner points (x0,y0,x1,y1,x2,y2,x3,y3) clockwise from
  /// top-left. We derive an axis-aligned [x1,y1,x2,y2] bounding box for the
  /// UI (consistent with [OcrTextBlock]'s pixel-coordinate contract).
  OcrTextBlock _toBlock(KylinOcrResult r) {
    final xs = [r.box[0], r.box[2], r.box[4], r.box[6]];
    final ys = [r.box[1], r.box[3], r.box[5], r.box[7]];
    final x1 = xs.reduce((a, b) => a < b ? a : b).toInt();
    final y1 = ys.reduce((a, b) => a < b ? a : b).toInt();
    final x2 = xs.reduce((a, b) => a > b ? a : b).toInt();
    final y2 = ys.reduce((a, b) => a > b ? a : b).toInt();
    return OcrTextBlock(
      text: r.text,
      bbox: [x1, y1, x2, y2],
      confidence: r.confidence,
    );
  }
}
