/// Kylin OCR Engine — Dart/Flutter adapter.
///
/// This package is the **thin Dart language binding** over the native core
/// (`libkylin_ocr`, `libkylin_det`, `libkylin_rec`, optional `libkylin_cls`)
/// through Dart FFI. It performs type conversion, handle lifecycle and error
/// mapping — nothing else:
///
/// * no runtime engine selection or fallback chain,
/// * no system OCR provider and no automatic cloud fallback,
/// * no vendor logic, HTTP client, prompt building or response parsing,
/// * no model download or asset staging.
///
/// Cloud OCR is an explicit C ABI call into `core/cloud`: the optional
/// [KylinCloudBindings] only marshals profile JSON, image bytes and output
/// structs. All vendor contracts, limits, audit and trace stay in core.
///
/// A build-time-selected native model plugin registry is exported alongside
/// the binding. It resolves asset paths for the caller-supplied `*_create`
/// calls and declares capabilities honestly; it never switches engines at
/// runtime and never changes the C ABI.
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
export 'src/ffi/kylin_cloud_bindings.dart';
export 'src/facade.dart';
export 'src/model_profile.dart';
export 'src/mobile_model_assets.dart';
export 'src/model_profiles/example_plugin.dart';
export 'src/model_profiles/v4_baseline.dart';
export 'src/model_profiles/v6_desktop.dart';
