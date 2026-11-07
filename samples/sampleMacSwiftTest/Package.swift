// swift-tools-version:5.9
// Wrapper-driven Swift E2E runner for the KylinOCR SDK (Phase 1).
//
// NOTE: authored without a Swift toolchain on this host — compile/run is
// unverified. The code intentionally mirrors the Dart sample mechanically.
import PackageDescription

let package = Package(
    name: "SampleMacSwiftTest",
    dependencies: [
        // For path dependencies SwiftPM derives the identity from the last
        // path component, hence the product reference uses `package: "swift"`.
        .package(path: "../../wrappers/swift"),
    ],
    targets: [
        .executableTarget(
            name: "SampleMacSwiftTest",
            dependencies: [
                .product(name: "KylinOCR", package: "swift"),
            ],
            path: "Sources/SampleMacSwiftTest"
        ),
    ]
)
