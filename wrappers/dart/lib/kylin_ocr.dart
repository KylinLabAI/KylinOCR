/// Kylin OCR Engine — Dart/Flutter adapter.
///
/// This package is the **thin Dart language binding** over the native core
/// (`libkylin_ocr`, `libkylin_det`, `libkylin_rec`, optional `libkylin_cls`)
/// through Dart FFI. It performs type conversion, handle lifecycle and error
/// mapping — nothing else:
///
/// * no engine selection or fallback chain,
/// * no system/cloud OCR providers,
/// * no model profiles, prompt building or vendor response parsing,
/// * no model download or asset staging.
///
/// Those belong to the application or to the language-agnostic core. A missing
/// native library is a hard error, never a cue to reimplement OCR in Dart.
///
/// ```dart
/// import 'package:kylin_ocr/kylin_ocr.dart';
///
/// final bindings = KylinOcrBindings(libDir: '/path/to/lib/<os>-<arch>');
/// final engine = bindings.createOcr(detModel, recModel, dictPath);
/// // `recognize` fills a caller-allocated KylinOcrResult buffer; see
/// // wrappers/dart/README.md for the full call.
/// ```
///
/// The native core is published per platform as
/// `kylinocr-<version>-<os>-<arch>.tar.gz` and extracts to
/// `lib/<os>-<arch>/`; point the `libDir` constructor argument (or the process
/// loader search path) at it. ONNX models ship once in
/// `kylinocr-<version>-data-any.tar.gz` (`models/`).
library kylin_ocr;

export 'src/ffi/kylin_ocr_bindings.dart';
