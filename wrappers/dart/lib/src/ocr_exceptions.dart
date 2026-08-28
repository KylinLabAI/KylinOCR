/// Exception thrown by the local-AI (C/C++ core) provider when the native
/// library or model files cannot be loaded, or recognition fails.
///
/// This is the surface-level error the [OcrEngine] facade catches and routes
/// to the next fallback provider — never a raw FFI crash / segfault.
class KylinOcrException implements Exception {
  final String message;
  final Object? cause;

  KylinOcrException(this.message, [this.cause]);

  @override
  String toString() =>
      'KylinOcrException: $message${cause != null ? ' ($cause)' : ''}';
}
