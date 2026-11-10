// swift-tools-version:5.9
// Wrapper-driven Swift E2E runner for the KylinOCR SDK (Phase 1).
//
// The platform floor must be >= the wrapper product's (.macOS(.v11)): SwiftPM
// derives the executable's floor from the dependency otherwise and refuses to
// resolve at all.
import PackageDescription

let package = Package(
    name: "SampleMacSwiftTest",
    platforms: [.macOS(.v11)],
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
