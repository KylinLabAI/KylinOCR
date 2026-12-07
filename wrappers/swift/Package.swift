// swift-tools-version:5.9
// KylinOCR Swift wrapper — a THIN binding over the C ABI core
// (libkylin_ocr / libkylin_cls / libkylin_det / libkylin_rec). It performs NO
// OCR computation; it only loads the prebuilt native library, marshals Swift
// types to/from C, and surfaces the core's `kylin_*` API. This mirrors the
// other KylinOCR thin wrappers (Dart FFI, Java Panama FFI, JNI).
//
// The ABI surface itself (struct layouts, function signatures) resolves through
// the CKylinOCR clang module over the public C headers — no hand-written mirror
// can drift from the core. See Sources/CKylinOCR/module.modulemap.
import PackageDescription

let package = Package(
    name: "KylinOCR",
    platforms: [.iOS(.v13), .macOS(.v11)],
    products: [
        .library(name: "KylinOCR", targets: ["KylinOCR"]),
    ],
    targets: [
        // The clang module over the public C headers. Its publicHeadersPath is
        // the tree `scripts/build.py` stages from the built core; the module
        // map at the target root declares it.
        .target(
            name: "CKylinOCR",
            path: "Sources/CKylinOCR",
            publicHeadersPath: "include"
        ),
        .target(
            name: "KylinOCR",
            dependencies: ["CKylinOCR"],
            path: "Sources/KylinOCR",
            linkerSettings: [
                // Facade.swift calls the `kylin_ocr_*` facade C ABI directly
                // (compile-time linking), unlike KylinOCR.swift which dlopens
                // the core libs at runtime. The search path (-L) for the staged
                // core libs is supplied by the consumer's build (see
                // samples/sampleMacSwiftTest/run.sh) via -L/-rpath into the
                // app-owned stage; no loader-path environment variable is used.
                .linkedLibrary("kylin_ocr_facade"),
            ]
        ),
    ]
)
