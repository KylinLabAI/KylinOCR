// swift-tools-version:5.9
// KylinOCR Swift wrapper — a THIN binding over the C ABI core
// (libkylin_ocr / libkylin_cls). It performs NO OCR computation; it only loads
// the prebuilt native library, marshals Swift types to/from C, and surfaces the
// core's `kylin_*` API. This mirrors the other KylinOCR thin wrappers
// (Dart FFI, Java Panama FFI, JNI).
import PackageDescription

let package = Package(
    name: "KylinOCR",
    platforms: [.iOS(.v13), .macOS(.v11)],
    products: [
        .library(name: "KylinOCR", targets: ["KylinOCR"]),
    ],
    targets: [
        .target(
            name: "KylinOCR",
            path: "Sources/KylinOCR"
        ),
    ]
)
